"""62k 起拍提取批量 runner（50 核并行，跳过回绕歌）
输入:
  - melodies_62k.jsonl (57,920 首已转换旋律)
  - results.jsonl (final_beats + audio_file)
  - 裁剪 WAV 目录
输出:
  - start_beats_62k.jsonl: {song_id, beat_offset, start_sec, margin, score, used_ratio}
"""
import json, os, sys, argparse, multiprocessing as mp
sys.path.insert(0, '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告')
from extract_start_beat_62k import process
AUDIO='/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/audio'
P='/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/results.jsonl'
MEL='/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl'
OUT='/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/start_beats_62k.jsonl'
def _run_one(t):
    tid,wav,beats,mel = t
    return process(tid,wav,beats,mel)
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--limit',type=int,default=0)
    ap.add_argument('--workers',type=int,default=50)
    ap.add_argument('--out',default=OUT)
    args=ap.parse_args()
    det={}
    with open(P) as f:
        for l in f:
            d=json.loads(l)
            if d.get('status')!='ok': continue
            tid=d.get('task_id','')
            det[tid]=(sorted(x['cropped_seconds'] for x in d.get('final_beats') or []), d.get('audio_file'))
    tasks=[]
    with open(MEL) as f:
        for l in f:
            m=json.loads(l)
            tid=m['id']
            if tid not in det: continue
            if not m['melody']: continue
            beats,af=det[tid]
            tasks.append((tid, os.path.join(AUDIO, af), beats, m['melody']))
            if args.limit and len(tasks)>=args.limit: break
    print(f"任务: {len(tasks)}", flush=True)
    results=[]
    with mp.Pool(args.workers) as pool:
        for i,r in enumerate(pool.imap(_run_one, tasks, chunksize=20)):
            results.append(r)
            if (i+1)%2000==0: print(f"  完成 {i+1}", flush=True)
    with open(args.out,'w') as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False)+'\n')
    from collections import Counter
    print("状态:", dict(Counter(r['status'] for r in results)), flush=True)
    print(f"完成 → {args.out}")
if __name__=='__main__':
    main()
