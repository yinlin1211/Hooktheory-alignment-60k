"""Demucs vocals → RMVPE 音高 f0(批量加速版)。
批量推理(batch 16)+ 时长排序分组,单进程 ~30 首/s;多进程每卡并行。
用法: CUDA_VISIBLE_DEVICES=1 python run_rmvpe_demucs_batch.py --shard 0 --num-shards 12 --batch-size 16
"""
import os, sys, glob, argparse, time
import numpy as np
import librosa
import torch, torch.nn.functional as F
from torchaudio.transforms import Resample
sys.path.insert(0, "/home/zyhuang/hooktheory-scraper")
from external.RMVPE_fork.src import RMVPE
MODEL = "/home/zyhuang/hooktheory-scraper/external/RMVPE_fork/model.pt"
ENERGY_THRESHOLD = 0.0005
FMIN, FMAX = 50.0, 1100.0
DEFAULT_IN = "/mnt/ssd/lian/Hooktheory-all/Hooktheory-alignment-60k/C-vocal-separation/out/vocals"
DEFAULT_OUT = "/mnt/ssd/lian/ds/rmvpe_demucs_f0"
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default=DEFAULT_IN)
    ap.add_argument("--output-dir", default=DEFAULT_OUT)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--num-shards", type=int, default=1)
    ap.add_argument("--batch-size", type=int, default=16)
    ap.add_argument("--suffix", default=".mp3")
    args = ap.parse_args()
    files = sorted(glob.glob(os.path.join(args.input_dir, f"*{args.suffix}")))
    files.sort(key=lambda f: os.path.getsize(f))  # 大小∝时长(CBR mp3),减少 batch 内 padding
    files = files[args.shard::args.num_shards]
    print(f"[shard {args.shard}/{args.num_shards}] files: {len(files)}", flush=True)
    rmvpe = RMVPE(MODEL)
    rmvpe.model.cuda(); rmvpe.mel_extractor.cuda(); rmvpe.model.eval()
    rs = Resample(44100, 16000, lowpass_filter_width=128).cuda()
    os.makedirs(args.output_dir, exist_ok=True)
    def infer_batch(batch):
        xs = [rs(torch.from_numpy(a).float().unsqueeze(0).cuda()) for a in batch]
        maxT = max(x.shape[1] for x in xs)
        xb = torch.cat([F.pad(x, (0, maxT - x.shape[1])) for x in xs], 0)
        T1 = maxT + rmvpe.hop_length
        T_pad = rmvpe.seg_length * ((T1 - 1) // rmvpe.seg_length + 1) - T1
        xb = F.pad(xb, (0, T_pad))
        mel = rmvpe.mel_extractor(xb, center=True)
        with torch.no_grad():
            hidden = rmvpe.model(mel)
        n_frames = maxT // rmvpe.hop_length + 1
        return hidden[:, :n_frames]
    def decode_f0(hidden_single):
        return rmvpe.decode(hidden_single.unsqueeze(0), thred=0.03, use_viterbi=False)
    done = skip = err = 0
    t0 = time.time()
    errlog = os.path.join(args.output_dir, f"errors_shard{args.shard}.jsonl")
    pend_files, pend_audio = [], []
    B = args.batch_size
    def flush():
        nonlocal done, err
        if not pend_files:
            return
        hiddens = infer_batch(pend_audio)
        for j, f in enumerate(pend_files):
            key = os.path.basename(f)[: -len(args.suffix)]
            out = os.path.join(args.output_dir, f"{key}_f0.npy")
            try:
                f0 = decode_f0(hiddens[j])
                f0 = np.asarray(f0, dtype=np.float32)
                f0[f0 < FMIN] = 0.0
                f0[f0 > FMAX] = 0.0
                np.save(out, f0)
                done += 1
            except Exception as e:
                err += 1
                with open(errlog, "a") as ef:
                    ef.write(f'{{"file": "{f}", "error": "{repr(e)}"}}\n')
        pend_files.clear(); pend_audio.clear()
    for i, f in enumerate(files):
        key = os.path.basename(f)[: -len(args.suffix)]
        out = os.path.join(args.output_dir, f"{key}_f0.npy")
        if os.path.exists(out):
            skip += 1
            continue
        try:
            a, sr = librosa.load(f, sr=None)
            a = np.asarray(a, dtype=np.float32)
            if np.sqrt(np.mean(a**2)) <= ENERGY_THRESHOLD:
                np.save(out, np.zeros(max(1, int(len(a) / sr * 100)), dtype=np.float32))
                done += 1
                continue
            pend_files.append(f); pend_audio.append(a)
            if len(pend_files) >= B:
                flush()
        except Exception as e:
            err += 1
            with open(errlog, "a") as ef:
                ef.write(f'{{"file": "{f}", "error": "{repr(e)}"}}\n')
        if (i + 1) % 2000 == 0 or i == len(files) - 1:
            el = time.time() - t0
            print(f"[shard {args.shard}] {i+1}/{len(files)} done={done} skip={skip} err={err} "
                  f"({done/max(1e-9,el):.1f} 首/s 产出)", flush=True)
    flush()
    el = time.time() - t0
    print(f"[shard {args.shard}] FINISHED done={done} skip={skip} err={err} in {el:.0f}s "
          f"({done/max(1e-9,el):.1f} 首/s)", flush=True)
if __name__ == "__main__":
    main()
