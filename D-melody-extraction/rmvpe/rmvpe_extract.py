"""Re-extract RMVPE f0 for all clip vocals, reusing STARS's RMVPE model.
f0 at RMVPE native 10 ms/frame (Hz, 0 = unvoiced). Sharded for multi-GPU.

Usage (one process per GPU):
  CUDA_VISIBLE_DEVICES=0 python rmvpe_extract.py --shard 0 --num-shards 4
"""
import os, sys, glob, argparse, time, json
os.environ.setdefault("OMP_NUM_THREADS", "4")
import numpy as np
import soundfile as sf

sys.path.insert(0, "/mnt/ssd/lian/ds/STARS-main")
from modules.pe.rmvpe import RMVPE

CKPT = "/mnt/ssd/lian/ds/STARS-main/checkpoints/rmvpe/model.pt"
UC = "/mnt/ssd/zyhuang/Hooktheory_stems_melband_roformer_userclip"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default=UC)
    ap.add_argument("--output-dir", default="/mnt/ssd/lian/ds/rmvpe_hooktheory_f0")
    ap.add_argument("--pattern", default="*_vocals.flac")
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--num-shards", type=int, default=1)
    ap.add_argument("--fmin", type=float, default=50.0)
    ap.add_argument("--fmax", type=float, default=1100.0)
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.input_dir, args.pattern)))
    files = files[args.shard::args.num_shards]
    print(f"[shard {args.shard}/{args.num_shards}] files: {len(files)}", flush=True)

    rmvpe = RMVPE(CKPT, device="cuda")
    done = skip = err = 0
    t0 = time.time()
    errlog = os.path.join(args.output_dir, f"errors_shard{args.shard}.jsonl")
    for i, f in enumerate(files):
        key = os.path.basename(f)[: -len("_vocals.flac")]
        od = os.path.join(args.output_dir, key[:2])
        out = os.path.join(od, f"{key}_f0.npy")
        if os.path.exists(out):
            skip += 1
            continue
        try:
            y, sr = sf.read(f)
            if y.ndim > 1:
                y = y.mean(axis=1)
            y = np.asarray(y, dtype=np.float32)
            if len(y) < sr * 0.1 or not np.any(np.abs(y) > 1e-4):
                f0 = np.zeros(max(1, int(len(y) / sr * 100)), dtype=np.float32)  # silent -> zeros @10ms
            else:
                f0 = np.asarray(rmvpe.infer_from_audio(y, sample_rate=sr), dtype=np.float32)
                f0 = rmvpe.postprocess(f0, args.fmin, args.fmax).astype(np.float32)
            os.makedirs(od, exist_ok=True)
            np.save(out, f0)
            done += 1
        except Exception as e:
            err += 1
            os.makedirs(args.output_dir, exist_ok=True)
            with open(errlog, "a") as ef:
                ef.write(json.dumps({"file": f, "error": repr(e)}) + "\n")
        if i % 500 == 0:
            el = time.time() - t0
            print(f"[shard {args.shard}] {i}/{len(files)} done={done} skip={skip} err={err} "
                  f"({(i+1)/max(1e-9,el):.1f}/s)", flush=True)
    print(f"[shard {args.shard}] FINISHED done={done} skip={skip} err={err} in {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
