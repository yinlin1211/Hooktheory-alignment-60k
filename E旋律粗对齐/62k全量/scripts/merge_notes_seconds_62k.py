"""合并旋律标注 + 最终 chroma 对齐 → 官方 hooktheory.json 格式标准的最终数据集
输入:
  - melodies_62k.jsonl (乐谱拍音符: onset/offset/octave/pitch_class, 57,920 首)
  - processed_hooktheory.jsonl (和弦: 官方 harmony 格式, 68,123 首)
  - aligned_62k.jsonl  (最终对齐: 乐谱拍→音频秒映射 alignment.beats/times, 54,873 首)
输出 (jsonl, 每首一行, 结构对齐官方 hooktheory.json 的 schema):
  hooktheory_aligned_62k.jsonl:
    {"song_id", "alignment": {"refined": {"beats":[...], "times":[...]}},
     "annotations": {"num_beats", "meters", "keys", "melody": [...], "harmony": []}}
  melody_notes_aligned_62k.jsonl (同数据, 扁平 notes 形式, 旧格式保留):
    {"song_id", "num_beats", "keys", "meters", "notes": [...]}

与官方格式的对应:
  - 官方 alignment.refined.times[k] = 乐谱拍 beats[k] 的音频秒 → 我们同样
    (官方有 user/refined 两级, 我们只有最终 chroma 对齐一级, 归入 refined)
  - 官方 melody 音符 {onset, offset, octave, pitch_class} 用乐谱拍(0 起) → 我们一致
  - 扩展字段(官方没有, 见 README):
      melody[i].onset_seconds / offset_seconds = 对齐后音频秒
        (拍范围内相邻对齐拍线性插值; 范围外按边缘拍速外推)
      melody[i].extrapolated = true 表示该音符起/止有外推(建议过滤或谨慎使用)
  - harmony 从 processed_hooktheory.jsonl 取(官方格式, 与 melody 同拍网格)

时间坐标系: cropped_seconds(对齐裁剪视频; 原曲秒 = 加裁剪偏移)
"""
import json, sys
import numpy as np

ALIGNED = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/aligned_62k.jsonl'
MELODIES = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl'
PROCESSED = '/home/eoin/scraper/hooktheory-scraper/data/processed_hooktheory.jsonl'
OUT_OFFICIAL = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/hooktheory_aligned_62k.jsonl'
OUT_NOTES = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melody_notes_aligned_62k.jsonl'

def load_harmony(ids: set) -> dict:
    """processed_hooktheory.jsonl → {id: harmony 列表}, 只保留 ids 中出现的"""
    out = {}
    with open(PROCESSED) as f:
        for l in f:
            d = json.loads(l)
            if d['id'] in ids:
                h = (d.get('annotations') or {}).get('harmony') or []
                if h:
                    out[d['id']] = h
    return out

def beat_to_seconds(note_beats, align_beats, align_times):
    """乐谱拍 → 音频秒: 拍范围内线性插值, 范围外边缘拍速外推.
    返回 (seconds 数组, 是否需外推的布尔数组)"""
    b = np.asarray(align_beats, dtype=np.float64)
    t = np.asarray(align_times, dtype=np.float64)
    x = np.asarray(note_beats, dtype=np.float64)
    # 范围内: np.interp 已覆盖 (b[0], b[-1]); 边界点直接给 t[0]/t[-1]
    out = np.interp(x, b, t, left=t[0], right=t[-1])
    lo, hi = b[0], b[-1]
    extrap = (x < lo) | (x > hi)
    # 外推: 左端用 (b[0],t[0])-(b[1],t[1]) 斜率, 右端用 (b[-2],t[-2])-(b[-1],t[-1]) 斜率
    if np.any(x < lo) and len(b) >= 2:
        slope_l = (t[1] - t[0]) / (b[1] - b[0])
        out[x < lo] = t[0] + (x[x < lo] - b[0]) * slope_l
    if np.any(x > hi) and len(b) >= 2:
        slope_r = (t[-1] - t[-2]) / (b[-1] - b[-2])
        out[x > hi] = t[-1] + (x[x > hi] - b[-1]) * slope_r
    return out, extrap

def main():
    align = {}
    with open(ALIGNED) as f:
        for l in f:
            d = json.loads(l)
            align[d['song_id']] = d
    print(f"对齐表: {len(align)} 首", flush=True)
    harm = load_harmony(set(align))
    print(f"和弦表: {len(harm)} 首", flush=True)

    n_song = 0; n_skip_no_align = 0; n_notes = 0; n_chords = 0; n_extra_songs = 0
    with open(MELODIES) as f, open(OUT_OFFICIAL, 'w') as out_o, open(OUT_NOTES, 'w') as out_n:
        for l in f:
            d = json.loads(l)
            a = align.get(d['id'])
            if a is None:
                n_skip_no_align += 1
                continue
            notes = d.get('melody') or []
            if not notes:
                continue
            ons = [m['onset'] for m in notes]
            offs = [m['offset'] for m in notes]
            b = a['alignment']['beats']; t = a['alignment']['times']
            ons_s, ex_o = beat_to_seconds(ons, b, t)
            off_s, ex_f = beat_to_seconds(offs, b, t)
            notes_out = []
            song_extra = False
            for k, m in enumerate(notes):
                ex = bool(ex_o[k] or ex_f[k])
                song_extra = song_extra or ex
                rec = {
                    'onset': m['onset'],
                    'offset': m['offset'],
                    'octave': m['octave'],
                    'pitch_class': m['pitch_class'],
                    # 扩展字段(官方 schema 没有): 对齐后音频秒
                    'onset_seconds': round(float(ons_s[k]), 4),
                    'offset_seconds': round(float(off_s[k]), 4),
                }
                if ex:
                    rec['extrapolated'] = True
                notes_out.append(rec)
            # 和弦(官方格式 + 扩展秒字段)
            harmony_out = []
            for h in harm.get(d['id']) or []:
                h_ons_s, ex_ho = beat_to_seconds([h['onset']], b, t)
                h_off_s, ex_hf = beat_to_seconds([h['offset']], b, t)
                rec = {
                    'onset': h['onset'],
                    'offset': h['offset'],
                    'root_pitch_class': h['root_pitch_class'],
                    'root_position_intervals': h.get('root_position_intervals'),
                    'inversion': h.get('inversion'),
                    'onset_seconds': round(float(h_ons_s[0]), 4),
                    'offset_seconds': round(float(h_off_s[0]), 4),
                }
                if bool(ex_ho[0] or ex_hf[0]):
                    rec['extrapolated'] = True
                    song_extra = True
                harmony_out.append(rec)
            # 官方 schema 形式
            rec_o = {
                'song_id': d['id'],
                'alignment': {'refined': a['alignment']},
                'annotations': {
                    'num_beats': d.get('num_beats'),
                    'meters': d.get('meters'),
                    'keys': d.get('keys'),
                    'melody': notes_out,
                    'harmony': harmony_out,
                },
            }
            # 扁平 notes 形式(旧)
            rec_n = {
                'song_id': d['id'],
                'num_beats': d.get('num_beats'),
                'keys': d.get('keys'),
                'meters': d.get('meters'),
                'notes': notes_out,
                'harmony': harmony_out,
            }
            out_o.write(json.dumps(rec_o, ensure_ascii=False) + '\n')
            out_n.write(json.dumps(rec_n, ensure_ascii=False) + '\n')
            n_song += 1; n_notes += len(notes_out); n_chords += len(harmony_out)
            if song_extra:
                n_extra_songs += 1
            if n_song % 10000 == 0:
                print(f"  已处理 {n_song}", flush=True)
    print(f"完成: 输出 {n_song} 首 | 音符 {n_notes} 个 | 和弦 {n_chords} 个 | 含外推的歌 {n_extra_songs} 首"
          f"({n_extra_songs/max(n_song,1)*100:.2f}%) | 无对齐跳过 {n_skip_no_align} 首"
          f" | → {OUT_OFFICIAL} + {OUT_NOTES}", flush=True)

if __name__ == '__main__':
    sys.exit(main())
