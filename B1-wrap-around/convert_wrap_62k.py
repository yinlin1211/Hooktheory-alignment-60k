"""62k 回绕歌特别转换: 用验证过的回绕分段逻辑处理被跳过的 4,129 首
输出: wrap_melodies_62k.jsonl(与 melodies_62k.jsonl 同格式,可合并)

用法: python3 convert_wrap_62k.py [--limit N]
说明: 与 convert_melody_62k.py 的区别 = 不跳过回绕歌,并输出边界案例诊断
"""
import json, sys, os, math
# 核心转换器在 ../B-raw2json/convert_raw_to_sheetsage.py
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'B-raw2json'))
from convert_raw_to_sheetsage import convert_record

RAW = '/home/eoin/scraper/hooktheory-scraper/data/unprocessed_hooktheory.jsonl'
P = '/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/results.jsonl'
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wrap_melodies_62k.jsonl')

def main():
    limit = 0
    if len(sys.argv) > 2 and sys.argv[1] == '--limit':
        limit = int(sys.argv[2])
    # 1. ok 任务集合(只转有检测结果的)
    ok_tasks = set()
    with open(P) as f:
        for l in f:
            d = json.loads(l)
            if d.get('status') == 'ok':
                ok_tasks.add(d.get('task_id', ''))
    # 2. 扫描 raw,识别并转换回绕歌
    done = converted = 0
    diag = {'non44': 0, 'anacrusis': 0, 'grid_rem': 0}  # 边界案例诊断
    seen = set()
    with open(RAW) as f, open(OUT, 'w') as out:
        for l in f:
            i = l.find('"id": "')
            if i < 0: continue
            j = l.find('"', i + 7)
            rid = l[i+7:j]
            if rid not in ok_tasks or rid in seen: continue
            seen.add(rid)
            d = json.loads(l)
            notes = d['jsonData']['notes']
            beats = [nt['beat'] for nt in notes if nt.get('beat') is not None]
            is_wrap = any(beats[k] < beats[k-1] for k in range(1, len(beats)))
            if not is_wrap: continue
            done += 1
            # 边界案例诊断
            meters = d['jsonData'].get('meters') or []
            if meters and meters[0].get('numBeats') != 4:
                diag['non44'] += 1
            conv = convert_record(d)
            melody = conv['melody']
            if melody and melody[0]['onset'] != 0.0:
                diag['anacrusis'] += 1
            # 末音符 offset 的小数余量(>0 且 <1 说明跨网格)
            if melody:
                last = melody[-1]
                rem = (last['offset'] - math.floor(last['offset']))
                if 1e-6 < rem < 1 - 1e-6:
                    diag['grid_rem'] += 1
            rec = {'id': rid, 'melody': melody, 'keys': conv['keys'],
                   'meters': conv['meters'], 'num_beats': conv['num_beats']}
            out.write(json.dumps(rec, ensure_ascii=False) + '\n')
            converted += 1
            if limit and converted >= limit: break
    print(f"完成: 转换回绕歌 {converted} 首(处理 {done} 首)")
    print(f"诊断: 非4/4拍 {diag['non44']} | 弱起(首onset≠0) {diag['anacrusis']} | 末音符跨网格 {diag['grid_rem']}")
    print(f"→ {OUT}")

if __name__ == '__main__':
    main()
