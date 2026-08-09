"""62k 旋律转换（跳过回绕歌）：raw → melody (pitch_class/octave/onset/offset)
输出: /mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl
"""
import json, sys
sys.path.insert(0, '/mnt/ssd/lian/Hooktheory-all/音符粗对齐')
from convert_raw_to_sheetsage import convert_record
RAW='/home/eoin/scraper/hooktheory-scraper/data/unprocessed_hooktheory.jsonl'
P='/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/results.jsonl'
OUT='/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl'
ok_tasks=set()
with open(P) as f:
    for l in f:
        d=json.loads(l)
        if d.get('status')=='ok': ok_tasks.add(d.get('task_id',''))
print(f"62k ok 任务: {len(ok_tasks)}", flush=True)
done=0; skipped=0; nowrap=0; wrap=0
seen=set()
with open(RAW) as f, open(OUT,'w') as out:
    for l in f:
        i=l.find('"id": "')
        if i<0: continue
        j=l.find('"', i+7)
        rid=l[i+7:j]
        if rid not in ok_tasks or rid in seen: continue
        seen.add(rid)
        done+=1
        d=json.loads(l)
        notes=d['jsonData']['notes']
        beats=[nt['beat'] for nt in notes if nt.get('beat') is not None]
        is_wrap=any(beats[k]<beats[k-1] for k in range(1,len(beats)))
        if is_wrap:
            wrap+=1; skipped+=1
            continue
        nowrap+=1
        conv=convert_record(d)
        rec={'id':rid,'melody':conv['melody'],'keys':conv['keys'],'meters':conv['meters'],
             'num_beats':conv['num_beats']}
        out.write(json.dumps(rec, ensure_ascii=False)+'\n')
        if nowrap%5000==0: print(f"  已转 {nowrap} (跳过回绕 {wrap})", flush=True)
print(f"完成: 转换 {nowrap} 首 | 跳过回绕 {wrap} 首 | 总处理 {done}", flush=True)
