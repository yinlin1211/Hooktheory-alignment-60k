"""Chroma 起拍选取核心（含 used_notes 禁止越界规则）
方法：
1. chroma_stft(hop=110≈5ms, n_fft=4096) 从音频提取音级能量
2. 固定检测节拍（beat_times），melody 音符 onset+beat_offset 映射到秒
3. beat_offset ∈ -8..+8 打分：音符时段内对应 pitch_class 的 chroma 能量均值
4. 【禁止越界】used_notes / 总音符 < 0.8 的候选直接排除
   （大偏移把音符推出音频边界 → used_notes 骤降 → 分数虚高不可信）
5. 剩余候选中选分数最高 → 起拍 = beat_times[best_offset]
"""
import numpy as np
import librosa
SR = 22050
HOP = 110      # ~4.99ms
N_FFT = 4096
BEAT_OFFSETS = tuple(range(-8, 9))
MIN_USED_RATIO = 0.8   # 禁止越界阈值
def extract_chroma(audio_path, sr=SR):
    y, _ = librosa.load(audio_path, sr=sr, mono=True)
    chroma = librosa.feature.chroma_stft(y=y, sr=sr, hop_length=HOP, n_fft=N_FFT,
                                         tuning=0.0).astype(np.float64)
    norm = np.linalg.norm(chroma, axis=0, keepdims=True)
    norm[norm == 0] = 1.0
    return chroma / norm, y.shape[0] / sr
def score_offset(chroma, onsets, offsets, pitch_classes,
                 beat_numbers, beat_times, beat_offset, frame_step, duration):
    """对单个 offset 打分；返回 (score, used_notes)"""
    starts = np.interp(onsets + beat_offset, beat_numbers, beat_times,
                       left=beat_times[0], right=beat_times[-1])
    ends = np.interp(offsets + beat_offset, beat_numbers, beat_times,
                     left=beat_times[0], right=beat_times[-1])
    valid = (ends > 0.0) & (starts < duration)
    if not np.any(valid):
        return np.nan, 0
    f0 = np.floor(np.maximum(starts, 0.0) / frame_step).astype(np.int64)
    f1 = np.ceil(np.minimum(ends, duration) / frame_step).astype(np.int64)
    f0 = np.clip(f0, 0, chroma.shape[1])
    f1 = np.clip(f1, 0, chroma.shape[1])
    valid &= f1 > f0
    if not np.any(valid):
        return np.nan, 0
    total = 0.0
    frames = 0
    for pc, s, e in zip(pitch_classes[valid], f0[valid], f1[valid]):
        total += float(chroma[int(pc), s:e].sum())
        frames += int(e - s)
    return (total / frames if frames else np.nan), int(valid.sum())
def choose_beat_offset(chroma, onsets, offsets, pitch_classes, beat_times,
                       duration, min_used_ratio=MIN_USED_RATIO):
    """选择起拍 offset（含禁止越界规则）。返回 (offset, score, margin, used_notes)"""
    n_total = len(onsets)
    frame_step = HOP / SR
    beat_numbers = np.arange(len(beat_times), dtype=np.float64)
    cands = []
    for bo in BEAT_OFFSETS:
        score, used = score_offset(chroma, onsets, offsets, pitch_classes,
                                   beat_numbers, beat_times, bo, frame_step, duration)
        if np.isfinite(score):
            cands.append({"beat_offset": bo, "score": float(score),
                          "used_notes": int(used),
                          "used_ratio": used / n_total if n_total else 0.0})
    if not cands:
        return None
    valid = [c for c in cands if c["used_ratio"] >= min_used_ratio]
    pool = valid if valid else cands  # 无合格候选时退回全候选（不应发生）
    pool_sorted = sorted(pool, key=lambda c: (c["score"], -abs(c["beat_offset"])), reverse=True)
    best = pool_sorted[0]
    second = pool_sorted[1] if len(pool_sorted) > 1 else None
    return {
        "beat_offset": best["beat_offset"],
        "score": best["score"],
        "margin": None if second is None else best["score"] - second["score"],
        "used_notes": best["used_notes"],
        "used_ratio": best["used_ratio"],
        "start_sec": beat_times[np.clip(best["beat_offset"], 0, len(beat_times) - 1)],
    }
