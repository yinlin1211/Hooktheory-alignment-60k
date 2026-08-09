"""组装 62k alignment（乐谱拍 → 音频秒完整映射，hooktheory.json 风格）
输入:
  - start_beats_62k.jsonl (起拍结果)
  - results.jsonl (final_beats cropped_seconds)
输出:
  - aligned_62k.jsonl: {"song_id", "alignment": {"beats":[...], "times":[...]},
                        "beat_offset", "start_sec", "margin", "used_ratio", "n_notes"}
"""
import json, sys, argparse
P='/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/results.jsonl'
SB='/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/start_beats_62k.jsonl'
OUT='/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/aligned_62k.jsonl'
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--out',default=OUT)
    ap.add_argument('--limit',type=int,default=0)
    args=ap.parse_args()
    beats_map={}
    with open(P) as f:
        for l in f:
            d=json.loads(l)
            if d.get('status')!='ok': continue
            beats_map[d['task_id']]=sorted(x['cropped_seconds'] for x in d.get('final_beats') or [])
    n=0; n_ok=0; n_skip=0
    with open(SB) as f, open(args.out,'w') as out:
        for l in f:
            r=json.loads(l)
            if r['status']!='ok':
                n_skip+=1; continue
            tid=r['song_id']
            fb=beats_map.get(tid,[])
            bo=r['beat_offset']
            if not fb:
                n_skip+=1; continue
            times=[]
            i=0
            while True:
                idx=bo+i
                if idx<0: times.append(fb[0]+(fb[1]-fb[0])*idx if len(fb)>1 else fb[0])
                elif idx>=len(fb): times.append(fb[-1]+(fb[-1]-fb[-2])*(idx-len(fb)+1) if len(fb)>1 else fb[-1])
                else: times.append(fb[idx])
                i+=1
                if i>=len(fb)-bo+8: break  # 覆盖节拍范围 + 少量外推
            n_beats=len(fb)-bo if bo<len(fb) else 1
            rec={'song_id':tid,
                 'alignment':{'beats':list(range(max(0,-bo), max(0,-bo)+n_beats)),
                              'times':[round(t,4) for t in times[:n_beats]]},
                 'beat_offset':bo,'start_sec':r['start_sec'],
                 'margin':r['margin'],'used_ratio':r['used_ratio'],'n_notes':r['n_notes']}
            out.write(json.dumps(rec, ensure_ascii=False)+'\n')
            n_ok+=1; n+=1
            if args.limit and n_ok>=args.limit: break
    print(f"组装 {n_ok} 首 | 跳过 {n_skip} | → {args.out}")
if __name__=='__main__':
    main()
