"""Demucs vocals → RMVPE 音高 f0 (Hz, 10ms/frame, 0 = unvoiced)。

复用已验证的 RMVPE 代码(RMVPE_fork 模型,4/28 跑过 17k 首的模型;
输出口径与 7/7 的 rmvpe_extract.py 一致:直接输出 f0 而非概率):
- RMVPE_fork.infer_from_audio(return_probs=False) → f0 (Hz)
- 频率裁剪 fmin=50 / fmax=1100(与 7/7 批次一致)
- 能量门控(整曲 RMS 低于阈值 → 全零),断点续跑(输出存在跳过)

用法(每 GPU 一个进程,4 卡):
  CUDA_VISIBLE_DEVICES=0 python run_rmvpe_demucs.py --shard 0 --num-shards 4
"""
import os, sys, glob, argparse, time

import numpy as np
import librosa

sys.path.insert(0, "/home/zyhuang/hooktheory-scraper")
from external.RMVPE_fork.src import RMVPE

MODEL = "/home/zyhuang/hooktheory-scraper/external/RMVPE_fork/model.pt"
ENERGY_THRESHOLD = 0.0005
FMIN, FMAX = 50.0, 1100.0
DEFAULT_IN = "/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/stems/vocals"
DEFAULT_OUT = "/mnt/ssd/lian/ds/rmvpe_demucs_f0"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default=DEFAULT_IN)
    ap.add_argument("--output-dir", default=DEFAULT_OUT)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--num-shards", type=int, default=1)
    ap.add_argument("--suffix", default=".mp3", help="输入文件后缀")
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.input_dir, f"*{args.suffix}")))
    files = files[args.shard::args.num_shards]
    print(f"[shard {args.shard}/{args.num_shards}] files: {len(files)}", flush=True)

    print("loading model", flush=True)
    rmvpe = RMVPE(MODEL)
    os.makedirs(args.output_dir, exist_ok=True)

    done = skip = gated = err = 0
    t0 = time.time()
    errlog = os.path.join(args.output_dir, f"errors_shard{args.shard}.jsonl")
    for i, f in enumerate(files):
        key = os.path.basename(f)[: -len(args.suffix)]
        out = os.path.join(args.output_dir, f"{key}_f0.npy")
        if os.path.exists(out):
            skip += 1
            continue
        try:
            audio, sr = librosa.load(f, sr=None)
            audio = np.asarray(audio, dtype=np.float32)
            whole_energy = np.sqrt(np.mean(audio**2))
            if whole_energy > ENERGY_THRESHOLD:
                f0 = rmvpe.infer_from_audio(
                    audio, sr, device="cuda", use_viterbi=False, return_probs=False
                )
                f0 = np.asarray(f0, dtype=np.float32)
                f0[f0 < FMIN] = 0.0
                f0[f0 > FMAX] = 0.0
                np.save(out, f0)
                done += 1
            else:
                # 能量过低:静音 → 全零 f0
                f0 = np.zeros(max(1, int(len(audio) / sr * 100)), dtype=np.float32)
                np.save(out, f0)
                gated += 1
        except Exception as e:
            err += 1
            with open(errlog, "a") as ef:
                ef.write(f'{{"file": "{f}", "error": "{repr(e)}"}}\n')
        if (i + 1) % 500 == 0 or i == len(files) - 1:
            el = time.time() - t0
            print(f"[shard {args.shard}] {i+1}/{len(files)} done={done} skip={skip} "
                  f"gated={gated} err={err} ({(i+1)/max(1e-9,el):.1f}/s)", flush=True)
    print(f"[shard {args.shard}] FINISHED done={done} skip={skip} gated={gated} err={err} "
          f"in {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
