"""合并旋律标注 + 最终 chroma 对齐 → 逐音符秒级标注
输入:
  - melodies_62k.jsonl (乐谱拍音符: onset/offset/octave/pitch_class, 57,920 首)
  - aligned_62k.jsonl  (最终对齐: 乐谱拍→音频秒映射 alignment.beats/times, 54,873 首)
输出 (jsonl, 每首一行):
  {"song_id", "num_beats", "keys", "meters",
   "notes": [{"onset", "offset", "onset_seconds", "offset_seconds", "octave", "pitch_class", "extrapolated"?}]}

时间语义:
  - onset/offset      = 乐谱拍 (与 melodies_62k.jsonl 一致, 0 起)
  - onset/offset_seconds = 最终 chroma 对齐后的音频秒 (cropped_seconds 坐标系,
    与 aligned_62k.jsonl alignment.times 同坐标系, 对齐视频; 原曲秒=加裁剪偏移)
  - 拍范围内用相邻对齐拍线性插值; 范围外按边缘拍速外推,
    并打 extrapolated 标记(建议过滤或谨慎使用)
"""
import json, sys
import numpy as np

ALIGNED = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/aligned_62k.jsonl'
MELODIES = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl'
OUT = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melody_notes_aligned_62k.jsonl'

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

    n_song = 0; n_skip_no_align = 0; n_notes = 0; n_extra_notes = 0; n_extra_songs = 0
    with open(MELODIES) as f, open(OUT, 'w') as out:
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
                    'onset_seconds': round(float(ons_s[k]), 4),
                    'offset_seconds': round(float(off_s[k]), 4),
                    'octave': m['octave'],
                    'pitch_class': m['pitch_class'],
                }
                if ex:
                    rec['extrapolated'] = True
                notes_out.append(rec)
            rec = {
                'song_id': d['id'],
                'num_beats': d.get('num_beats'),
                'keys': d.get('keys'),
                'meters': d.get('meters'),
                'notes': notes_out,
            }
            out.write(json.dumps(rec, ensure_ascii=False) + '\n')
            n_song += 1; n_notes += len(notes_out); n_extra_notes += int(song_extra)
            if song_extra:
                n_extra_songs += 1
            if n_song % 10000 == 0:
                print(f"  已处理 {n_song}", flush=True)
    print(f"完成: 输出 {n_song} 首 | 音符 {n_notes} 个 | 含外推音符的歌 {n_extra_songs} 首"
          f"({n_extra_songs/max(n_song,1)*100:.2f}%) | 无对齐跳过 {n_skip_no_align} 首"
          f" | → {OUT}", flush=True)

if __name__ == '__main__':
    sys.exit(main())
