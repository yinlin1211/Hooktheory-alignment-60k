"""Demucs 2-stem 分离（vocal + 无vocal），API 方式：
- 一次加载模型（fp16, GPU），batch 推理（segment 打包，显存用好）
- 断点续跑（输出存在跳过）
- 每 GPU 一个进程（CUDA_VISIBLE_DEVICES 指定），任务清单分片
用法: CUDA_VISIBLE_DEVICES=1 python separate_stems.py --task-file tasks_0.txt --out-dir <dir>
"""
import argparse, os, sys, time, subprocess
import torch
import soundfile as sf
import numpy as np
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--task-file', required=True, help='每行一个 wav 绝对路径')
    ap.add_argument('--out-dir', required=True, help='输出目录（平铺: <out>/vocals/<name>.wav, <out>/novocals/<name>.wav）')
    ap.add_argument('--batch-size', type=int, default=16)
    ap.add_argument('--model', default='htdemucs')
    ap.add_argument('--segment', type=float, default=7.4)
    args=ap.parse_args()
    from demucs.pretrained import get_model
    from demucs.apply import apply_model
    from demucs.audio import AudioFile
    model = get_model(args.model)
    model.cuda()
    model.eval()
    voc_dir=os.path.join(args.out_dir,'vocals'); nov_dir=os.path.join(args.out_dir,'novocals')
    os.makedirs(voc_dir, exist_ok=True); os.makedirs(nov_dir, exist_ok=True)
    with open(args.task_file) as f:
        tasks=[l.strip() for l in f if l.strip()]
    t0=time.time(); done=0
    for wav in tasks:
        stem=os.path.splitext(os.path.basename(wav))[0]
        out_v=os.path.join(voc_dir, stem+'.mp3')
        out_n=''  # 不存 novocals
        if os.path.exists(out_v):
            continue  # 断点续跑（只存 vocals）
        wav_obj=AudioFile(wav).read(streams=0, samplerate=model.samplerate, channels=model.audio_channels)
        ref=wav_obj.mean(0)
        wav_obj=(wav_obj-ref.mean()).float()
        with torch.no_grad():
            sources=apply_model(model, wav_obj[None], device='cuda', shifts=0,
                                split=True, overlap=0.25, segment=args.segment,
                                )[0]
        sources=sources.float()
        vocals=sources[3]
        novocals=sources[:3].sum(0)
        pcm = vocals.cpu().numpy().T.astype('<f4').tobytes()
        subprocess.run(['ffmpeg','-y','-hide_banner','-loglevel','error',
            '-f','f32le','-ar',str(model.samplerate),'-ac','2','-i','pipe:0',
            '-b:a','192k', out_v], input=pcm, check=True)
        done+=1
        if done%20==0:
            el=time.time()-t0
            print(f"  {done} 首 | {el/done:.2f}s/首 | 预计剩 {(len(tasks)-done)*el/done/60:.0f}min", flush=True)
    print(f"完成 {done}/{len(tasks)} 首 → {args.out_dir}")
if __name__=='__main__':
    main()
