"""合并完整自包含记录: 每首 = 元数据/路径/音频 + 打分 + 裁剪节拍检测(final_beats)
                    + 对齐(官方格式 alignment.refined) + 音符(annotations)
输入:
  - melodies_62k.jsonl          (音符: onset/offset/octave/pitch_class, keys/meters/num_beats)
  - processed_hooktheory.jsonl  (和弦: 官方 harmony 格式)
  - aligned_62k.jsonl           (对齐映射 + 打分: beat_offset/start_sec/margin/used_ratio/n_notes/score)
  - results.jsonl (1.7GB)       (final_beats 裁剪检测拍 + 路径 + 音频信息)
输出 (jsonl, 每首一行):
  hooktheory_full_62k.jsonl:
    {"song_id", "hooktheory_id", "song", "audio_file", "source_audio_path",
     "output_audio_path", "bpm_hint", "source_duration_seconds",
     "sync_start_seconds", "sync_end_seconds",   # 裁剪区间(原曲坐标)
     "final_beats": [{"cropped_seconds","source_seconds","detector_relative_seconds",
                      "is_downbeat","position_in_bar"}],   # madmom 在裁剪音频上的检测拍
     "alignment": {"refined": {"beats","times"}},  # 乐谱拍→对齐秒(cropped_seconds)
     "beat_offset", "start_sec", "margin", "used_ratio", "n_notes", "score",
     "annotations": {"num_beats","meters","keys","melody","harmony"}}

时间坐标系(见 A-audio-crop-and-beat/README.md):
  - cropped_seconds    = 裁剪音频/视频时间轴(对齐用)
  - source_seconds     = 原曲时间轴(final_beats 原生携带)
  - detector_relative  = 检测器窗口时间轴(排查用)
"""
import json, sys
import numpy as np
from merge_notes_seconds_62k import beat_to_seconds, load_harmony

ALIGNED = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/aligned_62k.jsonl'
MELODIES = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/melodies_62k.jsonl'
RESULTS = '/mnt/ssd/lian/Hooktheory-all/裁剪输出/runs/canonical_full_20260806/results.jsonl'
OUT = '/mnt/ssd/lian/Hooktheory-all/chroma对齐报告/hooktheory_full_62k.jsonl'

def main():
    # 1) 对齐 + 打分表
    align = {}
    with open(ALIGNED) as f:
        for l in f:
            d = json.loads(l)
            align[d['song_id']] = d
    print(f"对齐表: {len(align)} 首", flush=True)

    # 2) 音符表 + 和弦表
    mel = {}
    with open(MELODIES) as f:
        for l in f:
            d = json.loads(l)
            mel[d['id']] = d
    print(f"音符表: {len(mel)} 首", flush=True)
    harm = load_harmony(set(align))
    print(f"和弦表: {len(harm)} 首", flush=True)

    # 3) 检测结果表(仅保留需要的字段, 压缩内存)
    res = {}
    n_ok = 0
    with open(RESULTS) as f:
        for l in f:
            d = json.loads(l)
            tid = d.get('task_id', '')
            if tid not in align:
                continue
            if d.get('status') != 'ok':
                continue
            beats = []
            for b in sorted(d.get('final_beats') or [], key=lambda x: x.get('cropped_seconds', 0)):
                beats.append({
                    'cropped_seconds': round(float(b['cropped_seconds']), 4),
                    'source_seconds': round(float(b['source_seconds']), 4),
                    'detector_relative_seconds': round(float(b['detector_relative_seconds']), 4),
                    'is_downbeat': bool(b.get('is_downbeat')),
                    'position_in_bar': b.get('position_in_bar'),
                })
            res[tid] = {
                'hooktheory_id': d.get('hooktheory_id'),
                'song': d.get('song'),
                'audio_file': d.get('audio_file'),
                'source_audio_path': d.get('source_audio_path'),
                'output_audio_path': d.get('output_audio_path'),
                'bpm_hint': d.get('bpm_hint'),
                'source_duration_seconds': d.get('source_duration_seconds'),
                'sync_start_seconds': d.get('resolved_sync_start_seconds'),
                'sync_end_seconds': d.get('resolved_sync_end_seconds'),
                'final_beats': beats,
            }
            n_ok += 1
            if n_ok % 10000 == 0:
                print(f"  检测表 {n_ok}", flush=True)
    print(f"检测表: {len(res)} 首", flush=True)

    # 4) 合并输出
    n = 0; n_missing_res = 0
    with open(OUT, 'w') as out:
        for song_id, a in align.items():
            m = mel.get(song_id)
            r = res.get(song_id)
            if m is None:
                continue
            if r is None:
                n_missing_res += 1
                continue
            notes = m.get('melody') or []
            if not notes:
                continue
            b = a['alignment']['beats']; t = a['alignment']['times']
            ons_s, ex_o = beat_to_seconds([x['onset'] for x in notes], b, t)
            off_s, ex_f = beat_to_seconds([x['offset'] for x in notes], b, t)
            melody = []
            for k, nt in enumerate(notes):
                rec = {
                    'onset': nt['onset'], 'offset': nt['offset'],
                    'octave': nt['octave'], 'pitch_class': nt['pitch_class'],
                    'onset_seconds': round(float(ons_s[k]), 4),
                    'offset_seconds': round(float(off_s[k]), 4),
                }
                if bool(ex_o[k] or ex_f[k]):
                    rec['extrapolated'] = True
                melody.append(rec)
            # 和弦(官方格式 + 扩展秒字段)
            harmony = []
            for h in harm.get(song_id) or []:
                h_ons_s, ex_ho = beat_to_seconds([h['onset']], b, t)
                h_off_s, ex_hf = beat_to_seconds([h['offset']], b, t)
                crec = {
                    'onset': h['onset'],
                    'offset': h['offset'],
                    'root_pitch_class': h['root_pitch_class'],
                    'root_position_intervals': h.get('root_position_intervals'),
                    'inversion': h.get('inversion'),
                    'onset_seconds': round(float(h_ons_s[0]), 4),
                    'offset_seconds': round(float(h_off_s[0]), 4),
                }
                if bool(ex_ho[0] or ex_hf[0]):
                    crec['extrapolated'] = True
                harmony.append(crec)
            rec = {
                'song_id': song_id,
                'hooktheory_id': r['hooktheory_id'],
                'song': r['song'],
                'audio_file': r['audio_file'],
                'source_audio_path': r['source_audio_path'],
                'output_audio_path': r['output_audio_path'],
                'bpm_hint': r['bpm_hint'],
                'source_duration_seconds': r['source_duration_seconds'],
                'sync_start_seconds': r['sync_start_seconds'],
                'sync_end_seconds': r['sync_end_seconds'],
                'final_beats': r['final_beats'],
                'alignment': {'refined': a['alignment']},
                'beat_offset': a['beat_offset'],
                'start_sec': a['start_sec'],
                'margin': a['margin'],
                'used_ratio': a['used_ratio'],
                'n_notes': a['n_notes'],
                'score': a['score'],
                'annotations': {
                    'num_beats': m.get('num_beats'),
                    'meters': m.get('meters'),
                    'keys': m.get('keys'),
                    'melody': melody,
                    'harmony': harmony,
                },
            }
            out.write(json.dumps(rec, ensure_ascii=False) + '\n')
            n += 1
            if n % 10000 == 0:
                print(f"  已输出 {n}", flush=True)
    print(f"完成: {n} 首 | 缺检测结果 {n_missing_res} | → {OUT}", flush=True)

if __name__ == '__main__':
    sys.exit(main())
