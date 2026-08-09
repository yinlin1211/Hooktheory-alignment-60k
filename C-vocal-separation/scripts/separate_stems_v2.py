"""Demucs 2-stem 分离 v2: vocals + 伴奏(no vocals)双输出,批量推理加速。

与 v1 的差异:
- 伴奏也落盘(mp3 192k),供人声/伴奏 chroma 混合打分实验
- 批量推理(apply_model batch):一次打包多首,GPU 利用率拉满
- 断点续跑(vocals 与伴奏任一缺失都补跑)
- 每 GPU 一个进程(任务清单分片),日志落盘

用法: CUDA_VISIBLE_DEVICES=1 python separate_stems_v2.py --shard 0 --num-shards 3
"""
import argparse, os, sys, time, glob
import numpy as np
import torch

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input-dir', required=True, help='裁剪 wav 目录')
    ap.add_argument('--out-dir', required=True, help='输出根目录: <out>/vocals, <out>/novocals')
    ap.add_argument('--shard', type=int, default=0)
    ap.add_argument('--num-shards', type=int, default=1)
    ap.add_argument('--batch-size', type=int, default=4)
    ap.add_argument('--model', default='htdemucs')
    ap.add_argument('--segment', type=float, default=7.4)
    args = ap.parse_args()

    from demucs.pretrained import get_model
    from demucs.apply import apply_model
    from demucs.audio import AudioFile

    model = get_model(args.model)
    model.cuda(); model.eval()
    voc_dir = os.path.join(args.out_dir, 'vocals')
    nov_dir = os.path.join(args.out_dir, 'novocals')
    os.makedirs(voc_dir, exist_ok=True); os.makedirs(nov_dir, exist_ok=True)

    files = sorted(glob.glob(os.path.join(args.input_dir, '*.wav')))
    files = files[args.shard::args.num_shards]
    print(f"[shard {args.shard}/{args.num_shards}] files: {len(files)}", flush=True)

    def need(f):
        stem = os.path.splitext(os.path.basename(f))[0]
        return not (os.path.exists(os.path.join(voc_dir, stem + '.mp3'))
                    and os.path.exists(os.path.join(nov_dir, stem + '.mp3')))

    def load_one(wav):
        wav_obj = AudioFile(wav).read(streams=0, samplerate=model.samplerate,
                                      channels=model.audio_channels)
        ref = wav_obj.mean(0)
        return (wav_obj - ref.mean()).float(), ref

    def write_mp3(audio, path):
        pcm = audio.cpu().numpy().T.astype('<f4').tobytes()
        import subprocess
        subprocess.run(['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
            '-f', 'f32le', '-ar', str(model.samplerate), '-ac', '2', '-i', 'pipe:0',
            '-b:a', '192k', path], input=pcm, check=True)

    done = skip = err = 0
    t0 = time.time()
    errlog = os.path.join(args.out_dir, f'errors_shard{args.shard}.jsonl')
    pend_files, pend_wavs, pend_refs = [], [], []
    B = args.batch_size

    def flush():
        nonlocal done
        if not pend_files:
            return
        # 批量: pad 到 batch 内最长
        max_len = max(w.shape[1] for w in pend_wavs)
        batch = torch.zeros(len(pend_wavs), pend_wavs[0].shape[0], max_len)
        for i, w in enumerate(pend_wavs):
            batch[i, :, :w.shape[1]] = w
        batch = batch.cuda()
        with torch.no_grad():
            sources = apply_model(model, batch, device='cuda', shifts=0,
                                  split=True, overlap=0.25, segment=args.segment)
        sources = sources.float()
        for i, f in enumerate(pend_files):
            stem = os.path.splitext(os.path.basename(f))[0]
            out_v = os.path.join(voc_dir, stem + '.mp3')
            out_n = os.path.join(nov_dir, stem + '.mp3')
            try:
                vocals = sources[i, 3]
                novocals = sources[i, :3].sum(0)
                write_mp3(vocals, out_v)
                write_mp3(novocals, out_n)
                done += 1
            except Exception as e:
                err += 1
                with open(errlog, 'a') as ef:
                    ef.write(f'{{"file": "{f}", "error": "{repr(e)}"}}\n')
        pend_files.clear(); pend_wavs.clear()

    for i, f in enumerate(files):
        if not need(f):
            skip += 1
            continue
        try:
            wav_obj, _ = load_one(f)
            pend_files.append(f); pend_wavs.append(wav_obj)
            if len(pend_files) >= B:
                flush()
        except Exception as e:
            err += 1
            with open(errlog, 'a') as ef:
                ef.write(f'{{"file": "{f}", "error": "{repr(e)}"}}\n')
        if (i + 1) % 1000 == 0 or i == len(files) - 1:
            el = time.time() - t0
            print(f"[shard {args.shard}] {i+1}/{len(files)} done={done} skip={skip} err={err} "
                  f"({done/max(1e-9,el):.2f} 首/s)", flush=True)
    flush()
    el = time.time() - t0
    print(f"[shard {args.shard}] FINISHED done={done} skip={skip} err={err} in {el:.0f}s "
          f"({done/max(1e-9,el):.2f} 首/s)", flush=True)

if __name__ == '__main__':
    main()
