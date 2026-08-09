#!/usr/bin/env python3
"""Explore absolute-octave recovery from MIR-ST500 mix audio.

The corrected MIDI labels define the reference octave.  Each candidate is a
uniform shift of every labeled MIDI note by -2..+2 octaves.  Audio is scored
with the same HCQT harmonic-overlap rule used in the selected 6924 experiment:
harmonics 1..6 with sqrt-inverse weighting.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import multiprocessing as mp
import os
import subprocess
import time
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

for _name in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "NUMBA_NUM_THREADS",
):
    os.environ.setdefault(_name, "1")

import librosa
import numpy as np


SR = 22050
HOP_LENGTH = 110
FRAME_STEP = HOP_LENGTH / SR
FMIN_MIDI = 5
BINS_PER_OCTAVE = 12
HARMONICS = (1, 2, 3, 4, 5, 6)
SETTINGS: tuple[tuple[str, float | None], ...] = (
    ("full", None),
    ("120s", 120.0),
    ("60s", 60.0),
    ("40s", 40.0),
    ("30s", 30.0),
    ("20s", 20.0),
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--audio-root",
        type=Path,
        default=Path(
            "/mnt/ssd/lian/给claudecode/论文复现/benchmark/MIR-ST500_cache"
        ),
    )
    parser.add_argument(
        "--labels",
        type=Path,
        default=Path("/mnt/ssd/lian/给claudecode/论文复现/MIR-ST500_corrected.json"),
    )
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--progress-every", type=int, default=10)
    parser.add_argument("--seed", type=int, default=20260801)
    parser.add_argument("--min-shift", type=int, default=-2)
    parser.add_argument("--max-shift", type=int, default=2)
    return parser.parse_args()


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def max_valid_cqt_bins() -> int:
    fmin_hz = float(librosa.midi_to_hz(FMIN_MIDI))
    return int(math.floor(BINS_PER_OCTAVE * math.log2((SR / 2.0) / fmin_hz))) + 1


def normalize_columns(mat: np.ndarray) -> np.ndarray:
    norm = np.sqrt(np.sum(mat * mat, axis=0, keepdims=True))
    norm[norm == 0] = 1.0
    return mat / norm


def shifted_channel(base_cqt: np.ndarray, shift_bins: float) -> np.ndarray:
    n_bins, n_frames = base_cqt.shape
    positions = np.arange(n_bins, dtype=np.float64) + shift_bins
    lo = np.floor(positions).astype(np.int64)
    hi = lo + 1
    frac = positions - lo
    valid = (positions >= 0.0) & (positions <= n_bins - 1)
    hi_clipped = np.clip(hi, 0, n_bins - 1)

    out = np.zeros((n_bins, n_frames), dtype=np.float32)
    if np.any(valid):
        lo_v = lo[valid]
        hi_v = hi_clipped[valid]
        frac_v = frac[valid, None].astype(np.float32)
        out[valid] = (
            (1.0 - frac_v) * base_cqt[lo_v]
            + frac_v * base_cqt[hi_v]
        )
    return out


def load_mix_audio(path: Path) -> np.ndarray:
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        str(SR),
        "-f",
        "f32le",
        "pipe:1",
    ]
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    audio = np.frombuffer(completed.stdout, dtype=np.float32).copy()
    if audio.size == 0:
        raise RuntimeError(f"Decoded audio is empty: {path}")
    return audio


def build_audio_hcqt(audio: np.ndarray) -> np.ndarray:
    n_bins = max_valid_cqt_bins()
    cqt = librosa.cqt(
        y=audio,
        sr=SR,
        hop_length=HOP_LENGTH,
        fmin=float(librosa.midi_to_hz(FMIN_MIDI)),
        n_bins=n_bins,
        bins_per_octave=BINS_PER_OCTAVE,
    )
    base = np.log1p(np.abs(cqt)).astype(np.float32)
    channels = [
        shifted_channel(
            base,
            BINS_PER_OCTAVE * math.log2(harmonic),
        )
        for harmonic in HARMONICS
    ]
    return normalize_columns(np.concatenate(channels, axis=0)).astype(np.float32)


def extract_notes(raw_notes: list[list[float]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    onsets: list[float] = []
    offsets: list[float] = []
    midis: list[int] = []
    for note in raw_notes:
        if not isinstance(note, list) or len(note) < 3:
            continue
        onset, offset, midi = float(note[0]), float(note[1]), int(round(note[2]))
        if not np.isfinite(onset) or not np.isfinite(offset):
            continue
        if offset <= onset:
            continue
        onsets.append(onset)
        offsets.append(offset)
        midis.append(midi)
    return (
        np.asarray(onsets, dtype=np.float64),
        np.asarray(offsets, dtype=np.float64),
        np.asarray(midis, dtype=np.int64),
    )


def make_windows(
    duration: float,
    window_seconds: float | None,
    rng: np.random.Generator,
) -> list[tuple[float, float]]:
    if window_seconds is None or duration <= window_seconds:
        return [(0.0, float(duration))]

    count = int(math.ceil(duration / window_seconds))
    if count <= 1:
        return [(0.0, float(duration))]

    # Use the minimum number of fixed-length windows.  Randomly distribute the
    # required overlap while forcing the first and last windows to touch the
    # audio boundaries.
    total_overlap = count * window_seconds - duration
    gap_count = count - 1
    overlap_parts = rng.dirichlet(np.ones(gap_count)) * total_overlap
    gaps = window_seconds - overlap_parts

    starts = [0.0]
    for gap in gaps[:-1]:
        starts.append(starts[-1] + float(gap))
    starts.append(float(duration - window_seconds))

    windows = [
        (float(start), float(min(start + window_seconds, duration)))
        for start in starts
    ]
    windows[0] = (0.0, windows[0][1])
    windows[-1] = (windows[-1][0], float(duration))
    return windows


def build_base_roll(
    onsets: np.ndarray,
    offsets: np.ndarray,
    midis: np.ndarray,
    shift: int,
    n_frames: int,
) -> np.ndarray:
    roll = np.zeros((max_valid_cqt_bins(), n_frames), dtype=np.float32)
    for onset, offset, midi in zip(onsets, offsets, midis):
        shifted_midi = int(midi) + 12 * shift
        row = shifted_midi - FMIN_MIDI
        if row < 0 or row >= roll.shape[0]:
            continue
        f0 = max(0, int(math.floor(float(onset) / FRAME_STEP)))
        f1 = min(n_frames, int(math.ceil(float(offset) / FRAME_STEP)))
        if f1 > f0:
            roll[row, f0:f1] += 1.0
    return roll


def build_harmonic_template(base_roll: np.ndarray) -> np.ndarray:
    bins = np.arange(base_roll.shape[0], dtype=np.float64)
    weights = np.asarray(
        [1.0 / math.sqrt(harmonic) for harmonic in HARMONICS],
        dtype=np.float32,
    )
    channels: list[np.ndarray] = []
    for harmonic, weight in zip(HARMONICS, weights):
        shift_bins = BINS_PER_OCTAVE * math.log2(harmonic)
        valid = (bins + shift_bins) <= (base_roll.shape[0] - 1)
        channel = base_roll.copy()
        channel[~valid, :] = 0.0
        channel *= weight
        channels.append(channel)
    return np.concatenate(channels, axis=0)


def frame_bounds(start: float, end: float, n_frames: int) -> tuple[int, int]:
    f0 = max(0, int(math.floor(start / FRAME_STEP)))
    f1 = min(n_frames, int(math.ceil(end / FRAME_STEP)))
    return f0, f1


def score_windows(
    frame_scores: np.ndarray,
    active_frames: np.ndarray,
    windows: list[tuple[float, float]],
) -> tuple[list[float | None], list[int]]:
    scores: list[float | None] = []
    counts: list[int] = []
    for start, end in windows:
        f0, f1 = frame_bounds(start, end, len(frame_scores))
        if f1 <= f0:
            scores.append(None)
            counts.append(0)
            continue
        active = active_frames[f0:f1]
        count = int(active.sum())
        counts.append(count)
        if count == 0:
            scores.append(None)
        else:
            scores.append(float(frame_scores[f0:f1][active].mean()))
    return scores, counts


def choose_prediction(
    shifts: list[int],
    scores: list[float | None],
) -> dict[str, Any]:
    valid = [
        (shift, float(score))
        for shift, score in zip(shifts, scores)
        if score is not None and np.isfinite(score)
    ]
    if not valid:
        return {
            "pred_shift": None,
            "best_score": None,
            "zero_score": None,
            "zero_rank": None,
            "tie_count": 0,
        }
    valid.sort(key=lambda item: (-item[1], abs(item[0]), item[0]))
    best_shift, best_score = valid[0]
    ordered_scores = sorted((score for _, score in valid), reverse=True)
    tolerance = 1e-7
    tie_count = sum(abs(score - best_score) <= tolerance for score in ordered_scores)
    zero_score = next((score for shift, score in valid if shift == 0), None)
    zero_rank = (
        1
        + sum(score > zero_score + tolerance for _, score in valid)
        if zero_score is not None
        else None
    )
    return {
        "pred_shift": int(best_shift),
        "best_score": float(best_score),
        "zero_score": None if zero_score is None else float(zero_score),
        "zero_rank": zero_rank,
        "tie_count": int(tie_count),
    }


def aggregate_scores(
    shifts: list[int],
    window_scores: dict[int, list[float | None]],
    window_active_counts: dict[int, list[int]],
) -> dict[str, Any]:
    mean_scores: list[float | None] = []
    weighted_scores: list[float | None] = []
    for shift in shifts:
        pairs = [
            (score, count)
            for score, count in zip(
                window_scores[shift],
                window_active_counts[shift],
            )
            if score is not None and count > 0
        ]
        if not pairs:
            mean_scores.append(None)
            weighted_scores.append(None)
            continue
        mean_scores.append(float(np.mean([score for score, _ in pairs])))
        total_frames = sum(count for _, count in pairs)
        weighted_scores.append(
            float(sum(score * count for score, count in pairs) / total_frames)
        )
    mean_pred = choose_prediction(shifts, mean_scores)
    weighted_pred = choose_prediction(shifts, weighted_scores)
    return {
        "mean_scores": mean_scores,
        "weighted_scores": weighted_scores,
        "mean_prediction": mean_pred,
        "weighted_prediction": weighted_pred,
    }


def evaluate_song(
    song_id: str,
    raw_notes: list[list[float]],
    audio_path: str,
    out_dir: str,
    shifts: list[int],
    seed: int,
    resume: bool,
) -> dict[str, Any]:
    started = time.time()
    out_path = Path(out_dir) / "per_song" / f"{song_id}.json"
    if resume and out_path.is_file():
        try:
            with out_path.open(encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("status") == "ok":
                return cached
        except Exception:
            pass

    try:
        onsets, offsets, midis = extract_notes(raw_notes)
        if len(onsets) == 0:
            raise RuntimeError("No valid notes in corrected label")

        audio = load_mix_audio(Path(audio_path))
        duration = len(audio) / SR
        audio_hcqt = build_audio_hcqt(audio)
        n_frames = audio_hcqt.shape[1]

        # Build the candidate score curves once.  All six settings then reuse
        # the same full-song audio representation.
        candidate_curves: dict[int, np.ndarray] = {}
        candidate_active: dict[int, np.ndarray] = {}
        for shift in shifts:
            base_roll = build_base_roll(
                onsets, offsets, midis, shift, n_frames
            )
            template = build_harmonic_template(base_roll)
            template_norm = normalize_columns(template)
            frame_scores = np.sum(audio_hcqt * template_norm, axis=0)
            candidate_curves[shift] = frame_scores.astype(np.float32)
            candidate_active[shift] = np.sum(base_roll, axis=0) > 0
            del base_roll, template, template_norm

        settings_output: dict[str, Any] = {}
        all_segment_rows: list[dict[str, Any]] = []
        for setting_index, (setting, window_seconds) in enumerate(SETTINGS):
            rng = np.random.default_rng(
                seed + int(song_id) * 1009 + setting_index * 9176
            )
            windows = make_windows(duration, window_seconds, rng)
            window_scores: dict[int, list[float | None]] = {}
            window_active_counts: dict[int, list[int]] = {}
            for shift in shifts:
                scores, active_counts = score_windows(
                    candidate_curves[shift],
                    candidate_active[shift],
                    windows,
                )
                window_scores[shift] = scores
                window_active_counts[shift] = active_counts

            aggregate = aggregate_scores(
                shifts,
                window_scores,
                window_active_counts,
            )
            valid_segment_count = 0
            segment_correct_count = 0
            segment_unique_correct_count = 0
            setting_segment_rows: list[dict[str, Any]] = []
            for window_index, (start, end) in enumerate(windows):
                scores = [
                    window_scores[shift][window_index]
                    for shift in shifts
                ]
                counts = [
                    window_active_counts[shift][window_index]
                    for shift in shifts
                ]
                prediction = choose_prediction(shifts, scores)
                valid = prediction["pred_shift"] is not None
                if valid:
                    valid_segment_count += 1
                    segment_correct_count += int(prediction["pred_shift"] == 0)
                    segment_unique_correct_count += int(
                        prediction["pred_shift"] == 0
                        and prediction["tie_count"] == 1
                    )
                row = {
                    "song_id": song_id,
                    "setting": setting,
                    "window_index": window_index,
                    "start_sec": start,
                    "end_sec": end,
                    "duration_sec": end - start,
                    "active_frames_at_zero_shift": counts[shifts.index(0)]
                    if 0 in shifts
                    else 0,
                    "pred_shift": prediction["pred_shift"],
                    "best_score": prediction["best_score"],
                    "zero_score": prediction["zero_score"],
                    "zero_rank": prediction["zero_rank"],
                    "tie_count": prediction["tie_count"],
                    "valid": valid,
                }
                for shift, score in zip(shifts, scores):
                    row[f"score_shift_{shift:+d}"] = score
                setting_segment_rows.append(row)
                all_segment_rows.append(row)

            valid_counts = [
                count
                for count in window_active_counts[0]
                if count > 0
            ] if 0 in window_active_counts else []
            settings_output[setting] = {
                "window_seconds": window_seconds,
                "windows": [
                    {"start_sec": start, "end_sec": end}
                    for start, end in windows
                ],
                "window_count": len(windows),
                "valid_segment_count": valid_segment_count,
                "segment_exact_count": segment_correct_count,
                "segment_unique_exact_count": segment_unique_correct_count,
                "segment_exact_fraction": (
                    segment_correct_count / valid_segment_count
                    if valid_segment_count
                    else None
                ),
                "segment_unique_exact_fraction": (
                    segment_unique_correct_count / valid_segment_count
                    if valid_segment_count
                    else None
                ),
                "zero_shift_active_frames_total": sum(valid_counts),
                "aggregate": aggregate,
                "mean_prediction": aggregate["mean_prediction"],
                "weighted_prediction": aggregate["weighted_prediction"],
                "mean_exact": aggregate["mean_prediction"]["pred_shift"] == 0,
                "weighted_exact": aggregate["weighted_prediction"]["pred_shift"] == 0,
                "all_segments_exact": (
                    valid_segment_count > 0
                    and segment_correct_count == valid_segment_count
                ),
                "segments": setting_segment_rows,
            }

        result = {
            "song_id": song_id,
            "status": "ok",
            "audio_path": audio_path,
            "audio_duration_sec": duration,
            "note_count": int(len(onsets)),
            "reference_shift": 0,
            "candidate_shifts": shifts,
            "harmonics": list(HARMONICS),
            "harmonic_weighting": "sqrt_inv",
            "sr": SR,
            "hop_length": HOP_LENGTH,
            "random_seed": seed,
            "settings": settings_output,
            "elapsed_seconds": time.time() - started,
        }
    except Exception as exc:
        result = {
            "song_id": song_id,
            "status": "error",
            "audio_path": audio_path,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=12),
            "elapsed_seconds": time.time() - started,
        }

    atomic_write_json(out_path, result)
    return result


def flatten_rows(results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    song_rows: list[dict[str, Any]] = []
    segment_rows: list[dict[str, Any]] = []
    for result in results:
        if result.get("status") != "ok":
            song_rows.append(
                {
                    "song_id": result.get("song_id"),
                    "status": result.get("status"),
                    "error": result.get("error", ""),
                }
            )
            continue
        for setting, info in result["settings"].items():
            mean_pred = info["mean_prediction"]
            weighted_pred = info["weighted_prediction"]
            row = {
                "song_id": result["song_id"],
                "status": "ok",
                "setting": setting,
                "audio_duration_sec": result["audio_duration_sec"],
                "note_count": result["note_count"],
                "window_count": info["window_count"],
                "valid_segment_count": info["valid_segment_count"],
                "segment_exact_fraction": info["segment_exact_fraction"],
                "segment_unique_exact_fraction": info[
                    "segment_unique_exact_fraction"
                ],
                "all_segments_exact": info["all_segments_exact"],
                "mean_pred_shift": mean_pred["pred_shift"],
                "mean_best_score": mean_pred["best_score"],
                "mean_zero_score": mean_pred["zero_score"],
                "mean_zero_rank": mean_pred["zero_rank"],
                "mean_tie_count": mean_pred["tie_count"],
                "mean_exact": info["mean_exact"],
                "weighted_pred_shift": weighted_pred["pred_shift"],
                "weighted_best_score": weighted_pred["best_score"],
                "weighted_zero_score": weighted_pred["zero_score"],
                "weighted_zero_rank": weighted_pred["zero_rank"],
                "weighted_tie_count": weighted_pred["tie_count"],
                "weighted_exact": info["weighted_exact"],
            }
            for shift, score in zip(
                result["candidate_shifts"],
                info["aggregate"]["mean_scores"],
            ):
                row[f"mean_score_shift_{shift:+d}"] = score
            for shift, score in zip(
                result["candidate_shifts"],
                info["aggregate"]["weighted_scores"],
            ):
                row[f"weighted_score_shift_{shift:+d}"] = score
            song_rows.append(row)
            segment_rows.extend(info["segments"])
    return song_rows, segment_rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for field in row:
            if field not in seen:
                seen.add(field)
                fields.append(field)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def error_counts(values: list[Any]) -> dict[str, int]:
    return {
        str(key): int(value)
        for key, value in sorted(Counter(values).items(), key=lambda item: item[0])
    }


def summarize(
    results: list[dict[str, Any]],
    song_rows: list[dict[str, Any]],
    segment_rows: list[dict[str, Any]],
    args: argparse.Namespace,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "status_counts": dict(Counter(result.get("status") for result in results)),
        "total_songs": len(results),
        "candidate_shifts": list(range(args.min_shift, args.max_shift + 1)),
        "reference_shift": 0,
        "harmonics": list(HARMONICS),
        "harmonic_weighting": "sqrt_inv",
        "random_seed": args.seed,
        "settings": {},
    }
    for setting, window_seconds in SETTINGS:
        setting_songs = [
            row for row in song_rows
            if row.get("setting") == setting and row.get("status") == "ok"
        ]
        setting_segments = [
            row for row in segment_rows
            if row.get("setting") == setting and row.get("valid") is True
        ]
        segment_preds = [
            int(row["pred_shift"])
            for row in setting_segments
            if row.get("pred_shift") is not None
        ]
        mean_preds = [
            int(row["mean_pred_shift"])
            for row in setting_songs
            if row.get("mean_pred_shift") is not None
        ]
        weighted_preds = [
            int(row["weighted_pred_shift"])
            for row in setting_songs
            if row.get("weighted_pred_shift") is not None
        ]
        summary["settings"][setting] = {
            "window_seconds": window_seconds,
            "songs": len(setting_songs),
            "segments_total": sum(
                int(row.get("window_count", 0)) for row in setting_songs
            ),
            "segments_valid": len(setting_segments),
            "segment_exact_count": sum(pred == 0 for pred in segment_preds),
            "segment_exact_fraction": (
                sum(pred == 0 for pred in segment_preds) / len(segment_preds)
                if segment_preds
                else None
            ),
            "segment_error_counts": error_counts(segment_preds),
            "song_mean_exact_count": sum(pred == 0 for pred in mean_preds),
            "song_mean_exact_fraction": (
                sum(pred == 0 for pred in mean_preds) / len(mean_preds)
                if mean_preds
                else None
            ),
            "song_mean_error_counts": error_counts(mean_preds),
            "song_weighted_exact_count": sum(pred == 0 for pred in weighted_preds),
            "song_weighted_exact_fraction": (
                sum(pred == 0 for pred in weighted_preds) / len(weighted_preds)
                if weighted_preds
                else None
            ),
            "song_weighted_error_counts": error_counts(weighted_preds),
            "all_segments_exact_count": sum(
                bool(row.get("all_segments_exact")) for row in setting_songs
            ),
            "all_segments_exact_fraction": (
                sum(bool(row.get("all_segments_exact")) for row in setting_songs)
                / len(setting_songs)
                if setting_songs
                else None
            ),
        }
    return summary


def main() -> None:
    args = parse_args()
    if args.min_shift > args.max_shift:
        raise SystemExit("--min-shift must be <= --max-shift")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "per_song").mkdir(parents=True, exist_ok=True)

    with args.labels.open(encoding="utf-8") as f:
        labels = json.load(f)
    if not isinstance(labels, dict):
        raise SystemExit("Corrected labels must be a JSON object keyed by song ID")

    song_ids = sorted(labels.keys(), key=lambda value: int(value))
    if args.limit:
        song_ids = song_ids[: args.limit]

    samples: list[tuple[str, list[list[float]], str]] = []
    missing: list[str] = []
    for song_id in song_ids:
        audio_path = args.audio_root / song_id / "Mixture.m4a"
        if not audio_path.is_file():
            missing.append(song_id)
            continue
        samples.append((song_id, labels[song_id], str(audio_path)))
    if missing:
        print(f"missing_audio={len(missing)} ids={missing[:10]}", flush=True)
    if not samples:
        raise SystemExit("No valid label/audio pairs found")

    shifts = list(range(args.min_shift, args.max_shift + 1))
    config = {
        "audio_root": str(args.audio_root),
        "labels": str(args.labels),
        "candidate_shifts": shifts,
        "reference_shift": 0,
        "settings": [
            {"name": name, "window_seconds": seconds}
            for name, seconds in SETTINGS
        ],
        "window_policy": (
            "minimum number of windows; fixed-length windows for finite settings; "
            "randomly distribute required overlap; first and last touch boundaries"
        ),
        "random_seed": args.seed,
        "sr": SR,
        "hop_length": HOP_LENGTH,
        "fmin_midi": FMIN_MIDI,
        "bins_per_octave": BINS_PER_OCTAVE,
        "harmonics": list(HARMONICS),
        "harmonic_weighting": "sqrt_inv",
        "songs_requested": len(song_ids),
        "songs_with_audio": len(samples),
    }
    atomic_write_json(args.out_dir / "config.json", config)

    started = time.time()
    results: list[dict[str, Any]] = []
    context = mp.get_context("fork")
    max_workers = max(1, min(args.workers, len(samples)))
    print(
        f"songs={len(samples)} workers={max_workers} shifts={shifts} "
        f"out={args.out_dir}",
        flush=True,
    )
    with ProcessPoolExecutor(
        max_workers=max_workers,
        mp_context=context,
    ) as executor:
        futures = {
            executor.submit(
                evaluate_song,
                song_id,
                raw_notes,
                audio_path,
                str(args.out_dir),
                shifts,
                args.seed,
                args.resume,
            ): song_id
            for song_id, raw_notes, audio_path in samples
        }
        for index, future in enumerate(as_completed(futures), start=1):
            result = future.result()
            results.append(result)
            if (
                index == 1
                or index % args.progress_every == 0
                or index == len(futures)
            ):
                counts = Counter(row.get("status") for row in results)
                print(
                    f"[{index}/{len(futures)}] {dict(counts)} "
                    f"last={result.get('song_id')} "
                    f"elapsed={time.time() - started:.1f}s",
                    flush=True,
                )

    results.sort(key=lambda row: int(row["song_id"]))
    song_rows, segment_rows = flatten_rows(results)
    write_csv(args.out_dir / "song_results.csv", song_rows)
    write_csv(args.out_dir / "segment_results.csv", segment_rows)
    summary = summarize(results, song_rows, segment_rows, args)
    summary["elapsed_seconds"] = time.time() - started
    atomic_write_json(args.out_dir / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
