"""RMVPE-assisted best-octave selection (per song, single global octave).

Coarse alignment is already done (SOLEA aligned jsons give note onset/offset in the
clip-vocal timeline). Here we pick the octave shift whose transposed score melody
best agrees with the vocal RMVPE f0, and compare it to the old mix-based
octave_information.shift.

Score note absolute MIDI = 12*octave + pitch_class + SHIFT (SHIFT a multiple of 12).
We search SHIFT and keep the one maximizing agreement with the f0-derived MIDI.
"""
import os, sys, glob, json, argparse, math
for _v in ("OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMBA_NUM_THREADS"):
    os.environ.setdefault(_v,"1")
import numpy as np
from multiprocessing import Pool
import statistics as stx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import score_utils as su

B_PATH="/mnt/ssd/lian/hooktheory_beatthis/kbeatthis2alex/second_stage/merged/HooktheoryFinal_k_split_strict_merged.json"
ALIGNED="/mnt/ssd/lian/ds/SOLEA_hooktheory/aligned"
RMVPE_DIR="/mnt/ssd/lian/ds/rmvpe_hooktheory_f0"
F0_STEP=0.01           # RMVPE 10 ms/frame
TOL=1.5               # semitone tolerance for octave-agreement voting
_B=None

def hz_to_midi(hz):
    return 69.0 + 12.0*np.log2(hz/440.0)

def process(js):
    try:
        d=json.load(open(js))
        ytid=d["ytid"]; key=os.path.basename(d["vocal"])[:-len("_vocals.flac")]
        f0p=os.path.join(RMVPE_DIR,key[:2],f"{key}_f0.npy")
        if not os.path.exists(f0p):
            return dict(ytid=ytid,status="no_f0")
        f0=np.load(f0p); nf=len(f0)
        # per note: (base_midi, median f0-midi over its aligned voiced window)
        recs=[]
        for on,off,pc,oc,matched in d["aligned_notes"]:
            i0=int(round(on/F0_STEP)); i1=int(round(off/F0_STEP))
            i0=max(0,min(nf,i0)); i1=max(i0+1,min(nf,i1))
            seg=f0[i0:i1]; v=seg[seg>0]
            if len(v)<1: continue
            fm=float(np.median(hz_to_midi(v)))
            recs.append((12*(int(oc)+1)+int(pc), fm))   # MIDI = 12*(octave+1)+pitch_class (standard numbering)
        if len(recs)<5:
            return dict(ytid=ytid,status="too_few_notes",n=len(recs))
        bases=np.array([r[0] for r in recs]); fms=np.array([r[1] for r in recs])
        # candidate shifts: multiples of 12 covering plausible vocal range + old shift
        old=_B[ytid].get("octave_information",{}).get("shift")
        cands=sorted(set([12*k for k in range(0,9)] + ([int(round(old/12))*12] if old is not None else [])))
        best_sh=None; best_ag=-1; best_dev=None
        for sh in cands:
            dev=np.abs(fms-(bases+sh))
            ag=float(np.mean(dev<TOL))
            if ag>best_ag:
                best_ag=ag; best_sh=sh; best_dev=float(np.median(dev[dev<TOL])) if np.any(dev<TOL) else None
        return dict(ytid=ytid,status="ok",key=key,n_notes=len(recs),
                    rmvpe_shift=int(best_sh),rmvpe_conf=round(best_ag,3),
                    old_shift=(int(old) if old is not None else None),
                    agree_old=(int(best_sh)==int(old)) if old is not None else None,
                    old_conf=(round(float(np.mean(np.abs(fms-(bases+old))<TOL)),3) if old is not None else None))
    except Exception as e:
        return dict(status="error",error=repr(e),js=js)

def main():
    global _B
    ap=argparse.ArgumentParser()
    ap.add_argument("--workers",type=int,default=48)
    ap.add_argument("--out",default="/mnt/ssd/lian/ds/SOLEA_hooktheory/octave_rmvpe.jsonl")
    args=ap.parse_args()
    _B=su.load_B(B_PATH)
    jss=glob.glob(os.path.join(ALIGNED,"*","*.json"))
    print("aligned songs:",len(jss),flush=True)
    with Pool(args.workers) as p:
        res=p.map(process,jss,chunksize=8)
    with open(args.out,"w") as f:
        for r in res: f.write(json.dumps(r,ensure_ascii=False)+"\n")
    ok=[r for r in res if r.get("status")=="ok"]
    with_old=[r for r in ok if r.get("old_shift") is not None]
    agree=[r for r in with_old if r["agree_old"]]
    print(f"\n==== OCTAVE (RMVPE best) ====")
    print(f"processed {len(res)} | ok {len(ok)} | no_f0 {sum(r.get('status')=='no_f0' for r in res)} | few {sum(r.get('status')=='too_few_notes' for r in res)}")
    if ok:
        conf=[r["rmvpe_conf"] for r in ok]
        print(f"rmvpe octave confidence: mean {stx.mean(conf):.3f} median {stx.median(conf):.3f} | >=0.8: {100*sum(c>=0.8 for c in conf)/len(conf):.0f}%")
    if with_old:
        print(f"vs old (mix-based) shift: 一致 {len(agree)}/{len(with_old)} ({100*len(agree)/len(with_old):.0f}%)  → {len(with_old)-len(agree)} 首 RMVPE 改了八度")
        oc=[r["old_conf"] for r in with_old if r["old_conf"] is not None]
        nc=[r["rmvpe_conf"] for r in with_old]
        print(f"   old-shift f0-agreement mean {stx.mean(oc):.3f} vs rmvpe-shift {stx.mean(nc):.3f}")

if __name__=="__main__":
    main()
