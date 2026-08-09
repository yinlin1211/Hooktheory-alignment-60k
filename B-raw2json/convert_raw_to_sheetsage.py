"""raw jsonl (unprocessed_hooktheory.jsonl) → sheetsage 格式 (annotations) 转换器。
验证目标：与 Hooktheory_with_added_refinements.json 重合的歌逐音符对比，
pitch_class / onset / offset 一致率尽量 100%。
octave：保留 raw 值（八度判定留给音频 CQT 阶段）。
"""
from __future__ import annotations
import math
import json
from typing import Any
NOTE_TO_PC = {
    'C': 0, 'B#': 0, 'C#': 1, 'Db': 1, 'D': 2, 'D#': 3, 'Eb': 3, 'E': 4,
    'Fb': 4, 'E#': 5, 'F': 5, 'F#': 6, 'Gb': 6, 'G': 7, 'G#': 8, 'Ab': 8,
    'A': 9, 'A#': 10, 'Bb': 10, 'B': 11, 'Cb': 11,
}
SCALE_INTERVALS = {
    'major': [2, 2, 1, 2, 2, 2],
    'minor': [2, 1, 2, 2, 1, 2],
    'dorian': [2, 1, 2, 2, 2, 1],
    'phrygian': [1, 2, 2, 2, 1, 2],
    'lydian': [2, 2, 2, 1, 2, 2],
    'mixolydian': [2, 2, 1, 2, 2, 1],
    'locrian': [1, 2, 2, 1, 2, 2],
    'harmonicMinor': [2, 1, 2, 2, 1, 3, 1],
    'phrygianDominant': [1, 3, 1, 2, 1, 2, 2],
}
def tonic_to_pc(tonic: str) -> int | None:
    return NOTE_TO_PC.get(str(tonic).strip())
def sd_offset(sd: Any, intervals: list[int]) -> int:
    """sd("1"~"7" + #/b 变音) → 相对主音的半音偏移"""
    s = str(sd)
    acc = 0
    while s.startswith('#'):
        acc += 1; s = s[1:]
    while s.startswith('b'):
        acc -= 1; s = s[1:]
    deg = int(s)
    off = 0 if deg == 1 else sum(intervals[:deg - 1])
    return off + acc
def convert_keys(raw_keys: list[dict]) -> list[dict]:
    out = []
    for k in raw_keys or []:
        pc = tonic_to_pc(k.get('tonic'))
        intervals = SCALE_INTERVALS.get(k.get('scale'))
        if pc is None or intervals is None:
            continue
        out.append({
            'beat': float(k.get('beat', 1)) - 1,  # 0-indexed
            'tonic_pitch_class': pc,
            'scale_degree_intervals': intervals,
        })
    return out
def convert_meters(raw_meters: list[dict]) -> list[dict]:
    out = []
    for m in raw_meters or []:
        out.append({
            'beat': float(m.get('beat', 1)) - 1,
            'beats_per_bar': int(m.get('numBeats', 4)),
            'beat_unit': int(m.get('beatUnit', 4)),
        })
    return out
def key_at(keys: list[dict], beat: float) -> dict | None:
    """转调处理：按音符 beat 选对应 key 段（keys 按 beat 升序分段）"""
    if not keys:
        return None
    cur = keys[0]
    for k in keys:
        if beat >= k['beat']:
            cur = k
        else:
            break
    return cur
def convert_melody(raw_notes: list[dict], keys: list[dict]) -> list[dict]:
    """处理 beat 轴回绕（段落重复时 raw beat 重置），按段落拼接为连续 onset"""
    segments: list[tuple[float, float]] = []  # (min_beat, max_end)
    if raw_notes:
        valid_notes = [nt for nt in raw_notes if nt.get('beat') is not None]
        if not valid_notes:
            return []
        raw_notes = valid_notes
        seg_min = float(raw_notes[0].get('beat', 0))
        seg_max = seg_min
        last = None
        for nt in raw_notes or []:
            b = float(nt.get('beat', 0)); e = b + float(nt.get('duration', 0))
            if last is not None and b < last - 1e-9:  # beat 回绕
                segments.append((seg_min, seg_max))
                seg_min, seg_max = b, e
            else:
                seg_min = min(seg_min, b)
                seg_max = max(seg_max, e)
            last = b
        segments.append((seg_min, seg_max))
    seg_offsets = [0.0]
    for smin, smax in segments[:-1]:
        seg_offsets.append(seg_offsets[-1] + (math.floor(smax) - 1.0))
    out = []
    seg_idx = 0
    last_beat = None
    for nt in raw_notes or []:
        if nt.get('beat') is None:
            continue
        beat = float(nt.get('beat', 0))
        if last_beat is not None and beat < last_beat - 1e-9:
            seg_idx += 1  # beat 回绕 → 下一段
        last_beat = beat
        if nt.get('isRest'):
            continue
        duration = float(nt.get('duration', 0))
        k = key_at(keys, beat - 1.0)
        if k is None:
            continue
        acc = 0
        s = str(nt['sd'])
        while s.startswith('#'):
            acc += 1; s = s[1:]
        while s.startswith('b'):
            acc -= 1; s = s[1:]
        pitch = 12 * int(nt.get('octave', 0)) + k['tonic_pitch_class'] + sd_offset(nt['sd'], k['scale_degree_intervals'])
        onset = seg_offsets[seg_idx] + (beat - 1.0)
        out.append({
            'onset': round(onset, 6),
            'offset': round(onset + duration, 6),
            'octave': int(pitch) // 12,
            'pitch_class': int(pitch) % 12,
        })
    return out
def convert_record(d: dict) -> dict:
    """raw 记录 → sheetsage annotations 结构"""
    jd = d.get('jsonData') or {}
    keys = convert_keys(jd.get('keys') or [])
    meters = convert_meters(jd.get('meters') or [])
    melody = convert_melody(jd.get('notes') or [], keys)
    end_beat = jd.get('endBeat')
    num_beats = (int(end_beat) - 1) if isinstance(end_beat, (int, float)) else None
    return {
        'num_beats': num_beats,
        'meters': meters,
        'keys': keys,
        'melody': melody,
    }
