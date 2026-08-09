"""Apply the RMVPE-selected octave to write absolute MIDI into the SOLEA labels.

MIDI = 12*(octave+1) + pitch_class + shift, where shift is the RMVPE-selected
octave shift (octave_rmvpe.jsonl, ok songs) or, as fallback, the old mix-based
octave_information.shift from B. Augments each aligned json with `notes_final`
([onset, offset, midi, matched]) + octave metadata.
"""
import os, sys, glob, json, argparse
for _v in ("OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMBA_NUM_THREADS"):
    os.environ.setdefault(_v,"1")
from multiprocessing import Pool
import collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import score_utils as su

B_PATH="/mnt/ssd/lian/hooktheory_beatthis/kbeatthis2alex/second_stage/merged/HooktheoryFinal_k_split_strict_merged.json"
ALIGNED="/mnt/ssd/lian/ds/SOLEA_hooktheory/aligned"
OCT="/mnt/ssd/lian/ds/SOLEA_hooktheory/octave_rmvpe.jsonl"
_OCT=None; _B=None

def process(js):
    try:
        d=json.load(open(js)); ytid=d["ytid"]
        o=_OCT.get(ytid)
        if o and o.get("status")=="ok":
            shift=int(o["rmvpe_shift"]); conf=o.get("rmvpe_conf"); src="rmvpe"
        else:
            oi=_B[ytid].get("octave_information",{}) if ytid in _B else {}
            s=oi.get("shift")
            shift=int(s) if s is not None else 0; conf=None; src="old" if s is not None else "none"
        nf=[[on,off,12*(int(oc)+1)+int(pc)+shift,bool(m)] for on,off,pc,oc,m in d["aligned_notes"]]
        d["notes_final"]=nf
        d["note_final_fields"]="onset_sec,offset_sec,midi,matched"
        d["octave_shift"]=shift; d["octave_conf"]=conf; d["octave_source"]=src
        json.dump(d, open(js,"w"), ensure_ascii=False)
        return src
    except Exception as e:
        return f"err:{e}"

def main():
    global _OCT,_B
    ap=argparse.ArgumentParser(); ap.add_argument("--workers",type=int,default=48); a=ap.parse_args()
    _OCT={}
    for l in open(OCT):
        if l.strip():
            r=json.loads(l)
            if r.get("ytid"): _OCT[r["ytid"]]=r
    _B=su.load_B(B_PATH)
    jss=glob.glob(os.path.join(ALIGNED,"*","*.json"))
    print("aligned songs:",len(jss),flush=True)
    with Pool(a.workers) as p:
        res=p.map(process,jss,chunksize=16)
    c=collections.Counter(res)
    print("octave source:",dict(c))
    # sample
    import random
    s=json.load(open(random.choice(jss)))
    print("样例",s["ytid"],"shift",s["octave_shift"],"src",s["octave_source"],"conf",s.get("octave_conf"))
    print("  notes_final 前3:",s["notes_final"][:3])

if __name__=="__main__":
    main()
