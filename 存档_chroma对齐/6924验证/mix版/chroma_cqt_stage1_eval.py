#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import multiprocessing as mp
import os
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
HOP_LENGTH = 110  # ~5ms
N_FFT = 4096
CHROMA_BEAT_OFFSETS = tuple(range(-8, 9))
OCTAVE_ANCHORS = (3, 4, 5, 6)
FMIN_MIDI = 21
N_CQT_BINS = 96  # A0..G#8 with 12 bins/octave
BINS_PER_OCTAVE = 12

DEFAULT_ANNOTATION_PATH = Path(
    "/mnt/ssd/lian/dataset相关/以前处理hooktheory数据集的过程/eoin/"
    "sheetsage-data/hooktheory/Hooktheory_with_added_refinements.json"
)
DEFAULT_MADMOM_BEAT_PATH = Path(
    "/mnt/ssd/lian/hooktheory_beatthis/madmon_melody/outputs/"
    "madmom_clip0_eoin_priors_19451/refined_by_song_id.json"
)
DEFAULT_MANIFEST_CSV = Path(
    "/mnt/ssd/lian/hooktheory_beatthis/madmom/dataset/"
    "mirst500_matchrate90_notesgt10_top20_random_8_1_1/manifest.csv"
)

ANNOTATIONS: dict[str, Any] = {}
MADMOM_BEATS: dict[str, Any] = {}
RELEASE_ROWS: list[dict[str, Any]] = []


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate chroma start-beat + CQT octave correction on the 6924 release."
    )
    parser.add_argument("--out-dir", type=Path, default=Path.cwd())
    parser.add_argument("--workers", type=int, default=80)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="0 means all rows.")
    parser.add_argument("--progress-every", type=int, default=50)
    parser.add_argument("--annotation-path", type=Path, default=DEFAULT_ANNOTATION_PATH)
    parser.add_argument("--madmom-beat-path", type=Path, default=DEFAULT_MADMOM_BEAT_PATH)
    parser.add_argument("--manifest-csv", type=Path, default=DEFAULT_MANIFEST_CSV)
    return parser.parse_args()


def finite_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if np.isfinite(result) else None


def load_inputs(annotation_path: Path, madmom_beat_path: Path, manifest_csv: Path) -> None:
    global ANNOTATIONS, MADMOM_BEATS, RELEASE_ROWS
    with annotation_path.open() as f:
        ANNOTATIONS = json.load(f)
    with madmom_beat_path.open() as f:
        MADMOM_BEATS = json.load(f)
    with manifest_csv.open(newline="") as f:
        RELEASE_ROWS = list(csv.DictReader(f))


def normalize_columns(mat: np.ndarray) -> np.ndarray:
    norm = np.linalg.norm(mat, axis=0, keepdims=True)
    norm[norm == 0] = 1.0
    return mat / norm


def interp_with_extrap(x: np.ndarray, xp: np.ndarray, fp: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    out = np.interp(x, xp, fp)
    lo = x < xp[0]
    hi = x > xp[-1]
    if np.any(lo):
        out[lo] = fp[0] + (x[lo] - xp[0]) * (fp[1] - fp[0]) / (xp[1] - xp[0])
    if np.any(hi):
        out[hi] = fp[-1] + (x[hi] - xp[-1]) * (fp[-1] - fp[-2]) / (xp[-1] - xp[-2])
    return out


def extract_notes(song: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    melody = (song.get("annotations") or {}).get("melody") or []
    onsets: list[float] = []
    offsets: list[float] = []
    pitch_classes: list[int] = []
    relative_octaves: list[int] = []
    for note in melody:
        if not isinstance(note, dict):
            continue
        onset = finite_float(note.get("onset"))
        offset = finite_float(note.get("offset"))
        pitch_class = finite_float(note.get("pitch_class"))
        octave = finite_float(note.get("octave"))
        if (
            onset is None
            or offset is None
            or pitch_class is None
            or octave is None
            or offset <= onset
        ):
            continue
        onsets.append(onset)
        offsets.append(offset)
        pitch_classes.append(int(round(pitch_class)) % 12)
        relative_octaves.append(int(round(octave)))
    return (
        np.asarray(onsets, dtype=np.float64),
        np.asarray(offsets, dtype=np.float64),
        np.asarray(pitch_classes, dtype=np.int64),
        np.asarray(relative_octaves, dtype=np.int64),
    )


def score_chroma_offset(
    *,
    audio_chroma: np.ndarray,
    note_onsets: np.ndarray,
    note_offsets: np.ndarray,
    pitch_classes: np.ndarray,
    beat_numbers: np.ndarray,
    beat_times: np.ndarray,
    beat_offset: int,
    frame_step: float,
    duration: float,
) -> tuple[float, int, int]:
    starts = interp_with_extrap(note_onsets + beat_offset, beat_numbers, beat_times)
    ends = interp_with_extrap(note_offsets + beat_offset, beat_numbers, beat_times)
    valid = (ends > 0.0) & (starts < duration)
    if not np.any(valid):
        return np.nan, 0, 0
    starts = np.maximum(starts, 0.0)
    ends = np.minimum(ends, duration)
    f0 = np.floor(starts / frame_step).astype(np.int64)
    f1 = np.ceil(ends / frame_step).astype(np.int64)
    f0 = np.clip(f0, 0, audio_chroma.shape[1])
    f1 = np.clip(f1, 0, audio_chroma.shape[1])
    valid &= f1 > f0
    if not np.any(valid):
        return np.nan, 0, 0

    total = 0.0
    frames = 0
    used_notes = 0
    for pc, s, e in zip(pitch_classes[valid], f0[valid], f1[valid]):
        total += float(audio_chroma[int(pc), s:e].sum())
        frames += int(e - s)
        used_notes += 1
    if frames == 0:
        return np.nan, used_notes, frames
    return total / frames, used_notes, frames


def choose_chroma_beat_offset(
    *,
    audio_chroma: np.ndarray,
    note_onsets: np.ndarray,
    note_offsets: np.ndarray,
    pitch_classes: np.ndarray,
    beat_numbers: np.ndarray,
    beat_times: np.ndarray,
    frame_step: float,
    duration: float,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    candidates: list[dict[str, Any]] = []
    for beat_offset in CHROMA_BEAT_OFFSETS:
        score, used_notes, frames = score_chroma_offset(
            audio_chroma=audio_chroma,
            note_onsets=note_onsets,
            note_offsets=note_offsets,
            pitch_classes=pitch_classes,
            beat_numbers=beat_numbers,
            beat_times=beat_times,
            beat_offset=beat_offset,
            frame_step=frame_step,
            duration=duration,
        )
        if not np.isfinite(score):
            continue
        candidates.append(
            {
                "beat_offset": beat_offset,
                "score": float(score),
                "used_notes": int(used_notes),
                "frames": int(frames),
            }
        )
    if not candidates:
        raise RuntimeError("No valid chroma beat-offset candidates")
    candidates.sort(key=lambda row: (row["score"], -abs(int(row["beat_offset"]))), reverse=True)
    best = candidates[0]
    second = candidates[1] if len(candidates) > 1 else None
    return (
        {
            **best,
            "second_score": None if second is None else second["score"],
            "margin": None if second is None else best["score"] - second["score"],
        },
        candidates,
    )


def build_midi_roll(
    *,
    note_onsets: np.ndarray,
    note_offsets: np.ndarray,
    pitch_classes: np.ndarray,
    relative_octaves: np.ndarray,
    beat_numbers: np.ndarray,
    beat_times: np.ndarray,
    beat_offset: int,
    anchor: int,
    frame_step: float,
    n_frames: int,
) -> np.ndarray:
    roll = np.zeros((N_CQT_BINS, n_frames), dtype=np.float64)
    starts = interp_with_extrap(note_onsets + beat_offset, beat_numbers, beat_times)
    ends = interp_with_extrap(note_offsets + beat_offset, beat_numbers, beat_times)
    for start, end, pc, rel_octave in zip(starts, ends, pitch_classes, relative_octaves):
        if end <= 0.0 or start >= n_frames * frame_step:
            continue
        s = max(0.0, float(start))
        e = min(float(end), n_frames * frame_step)
        f0 = max(0, int(np.floor(s / frame_step)))
        f1 = min(n_frames, int(np.ceil(e / frame_step)))
        if f1 <= f0:
            continue
        midi = (int(rel_octave) + anchor) * 12 + int(pc)
        bin_idx = midi - FMIN_MIDI
        if 0 <= bin_idx < N_CQT_BINS:
            roll[bin_idx, f0:f1] += 1.0
    return roll


def score_roll(audio_cqt_norm: np.ndarray, midi_roll: np.ndarray, active_mask: np.ndarray) -> float:
    midi_norm = normalize_columns(midi_roll)
    frame_scores = np.sum(audio_cqt_norm * midi_norm, axis=0)
    if not np.any(active_mask):
        return float("nan")
    return float(frame_scores[active_mask].mean())


def choose_anchor(
    *,
    audio_cqt_norm: np.ndarray,
    note_onsets: np.ndarray,
    note_offsets: np.ndarray,
    pitch_classes: np.ndarray,
    relative_octaves: np.ndarray,
    beat_numbers: np.ndarray,
    beat_times: np.ndarray,
    beat_offset: int,
    frame_step: float,
    n_frames: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    candidates: list[dict[str, Any]] = []
    for anchor in OCTAVE_ANCHORS:
        roll = build_midi_roll(
            note_onsets=note_onsets,
            note_offsets=note_offsets,
            pitch_classes=pitch_classes,
            relative_octaves=relative_octaves,
            beat_numbers=beat_numbers,
            beat_times=beat_times,
            beat_offset=beat_offset,
            anchor=anchor,
            frame_step=frame_step,
            n_frames=n_frames,
        )
        active_mask = np.sum(roll, axis=0) > 0
        score = score_roll(audio_cqt_norm, roll, active_mask)
        if not np.isfinite(score):
            continue
        candidates.append(
            {
                "anchor": anchor,
                "score": float(score),
                "active_frames": int(active_mask.sum()),
            }
        )
    if not candidates:
        raise RuntimeError("No valid octave candidates")
    candidates.sort(key=lambda row: (row["score"], -int(row["anchor"])), reverse=True)
    best = candidates[0]
    second = candidates[1] if len(candidates) > 1 else None
    return (
        {
            **best,
            "second_score": None if second is None else second["score"],
            "margin": None if second is None else best["score"] - second["score"],
        },
        candidates,
    )


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def numeric_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "count": int(arr.size),
        "mean": float(arr.mean()),
        "median": float(np.median(arr)),
        "min": float(arr.min()),
        "max": float(arr.max()),
        "p10": float(np.percentile(arr, 10)),
        "p25": float(np.percentile(arr, 25)),
        "p75": float(np.percentile(arr, 75)),
        "p90": float(np.percentile(arr, 90)),
    }


def row_for_csv(result: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    return {field: result.get(field, "") for field in fields}


def load_existing_results(out_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    results: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    for row in RELEASE_ROWS:
        meta_path = out_dir / "meta" / f"{row['song_id']}.json"
        if meta_path.is_file():
            try:
                with meta_path.open() as f:
                    results.append(json.load(f))
                continue
            except json.JSONDecodeError:
                pass
        remaining.append(row)
    return results, remaining


def evaluate_one(sample: dict[str, Any], out_dir: str) -> dict[str, Any]:
    started = time.time()
    meta_dir = Path(out_dir) / "meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    meta_path = meta_dir / f"{sample['song_id']}.json"

    try:
        song_id = sample["song_id"]
        song = ANNOTATIONS.get(song_id)
        if not isinstance(song, dict):
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "missing_annotation",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        beats = MADMOM_BEATS.get(song_id)
        if not isinstance(beats, dict):
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "missing_madmom_beats",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        mixture_path = Path(sample["source_mixture_path"])
        if not mixture_path.is_file():
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "missing_mixture_audio",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        note_onsets, note_offsets, pitch_classes, relative_octaves = extract_notes(song)
        if len(note_onsets) == 0:
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "missing_or_empty_melody",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        beat_numbers = np.asarray(beats.get("beats") or [], dtype=np.float64)
        beat_times = np.asarray(beats.get("times") or [], dtype=np.float64)
        if len(beat_numbers) < 2 or len(beat_times) < 2 or len(beat_numbers) != len(beat_times):
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "bad_madmom_beats",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        y, sr = librosa.load(str(mixture_path), sr=SR, mono=True)
        duration = len(y) / sr
        frame_step = HOP_LENGTH / sr

        chroma = librosa.feature.chroma_stft(
            y=y,
            sr=sr,
            hop_length=HOP_LENGTH,
            n_fft=N_FFT,
            tuning=0.0,
        ).astype(np.float64)
        chroma = normalize_columns(chroma)
        beat_best, beat_candidates = choose_chroma_beat_offset(
            audio_chroma=chroma,
            note_onsets=note_onsets,
            note_offsets=note_offsets,
            pitch_classes=pitch_classes,
            beat_numbers=beat_numbers,
            beat_times=beat_times,
            frame_step=frame_step,
            duration=duration,
        )

        cqt = librosa.cqt(
            y=y,
            sr=sr,
            hop_length=HOP_LENGTH,
            fmin=librosa.midi_to_hz(FMIN_MIDI),
            n_bins=N_CQT_BINS,
            bins_per_octave=BINS_PER_OCTAVE,
        )
        cqt = np.log1p(np.abs(cqt)).astype(np.float64)
        cqt = normalize_columns(cqt)
        anchor_best, anchor_candidates = choose_anchor(
            audio_cqt_norm=cqt,
            note_onsets=note_onsets,
            note_offsets=note_offsets,
            pitch_classes=pitch_classes,
            relative_octaves=relative_octaves,
            beat_numbers=beat_numbers,
            beat_times=beat_times,
            beat_offset=int(beat_best["beat_offset"]),
            frame_step=frame_step,
            n_frames=cqt.shape[1],
        )

        release_beat_offset = int(sample["beat_offset"])
        release_anchor = int(sample["chosen_anchor"])
        result = {
            **sample,
            "status": "ok",
            "skip_reason": "",
            "pred_beat_offset": int(beat_best["beat_offset"]),
            "pred_beat_score": beat_best["score"],
            "pred_beat_second_score": beat_best["second_score"],
            "pred_beat_margin": beat_best["margin"],
            "pred_anchor": int(anchor_best["anchor"]),
            "pred_anchor_score": anchor_best["score"],
            "pred_anchor_second_score": anchor_best["second_score"],
            "pred_anchor_margin": anchor_best["margin"],
            "release_beat_offset": release_beat_offset,
            "release_anchor": release_anchor,
            "beat_offset_match": int(beat_best["beat_offset"]) == release_beat_offset,
            "anchor_match": int(anchor_best["anchor"]) == release_anchor,
            "joint_match": (
                int(beat_best["beat_offset"]) == release_beat_offset
                and int(anchor_best["anchor"]) == release_anchor
            ),
            "beat_offset_error": int(beat_best["beat_offset"]) - release_beat_offset,
            "anchor_error": int(anchor_best["anchor"]) - release_anchor,
            "beat_candidates_top10": beat_candidates[:10],
            "anchor_candidates_top10": anchor_candidates[:10],
            "audio_duration_sec": duration,
            "beat_count": int(len(beat_numbers)),
            "elapsed_seconds": time.time() - started,
        }
        atomic_write_json(meta_path, result)
        return result
    except Exception as exc:
        result = {
            **sample,
            "status": "error",
            "skip_reason": "",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=8),
            "elapsed_seconds": time.time() - started,
        }
        atomic_write_json(meta_path, result)
        return result


def summarize(
    results: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    elapsed: float,
    args: argparse.Namespace,
) -> dict[str, Any]:
    ok = [row for row in results if row.get("status") == "ok"]
    beat_errors = [int(row["beat_offset_error"]) for row in ok if row.get("beat_offset_error") is not None]
    anchor_errors = [int(row["anchor_error"]) for row in ok if row.get("anchor_error") is not None]
    beat_matches = [bool(row["beat_offset_match"]) for row in ok]
    anchor_matches = [bool(row["anchor_match"]) for row in ok]
    joint_matches = [bool(row["joint_match"]) for row in ok]

    by_split: dict[str, dict[str, Any]] = {}
    for split in sorted({row["split"] for row in samples}):
        split_rows = [row for row in results if row.get("split") == split]
        split_ok = [row for row in split_rows if row.get("status") == "ok"]
        split_beat_errors = [int(row["beat_offset_error"]) for row in split_ok if row.get("beat_offset_error") is not None]
        split_anchor_errors = [int(row["anchor_error"]) for row in split_ok if row.get("anchor_error") is not None]
        by_split[split] = {
            "total": sum(1 for row in samples if row["split"] == split),
            "status_counts": dict(Counter(row.get("status", "missing") for row in split_rows)),
            "skip_reason_counts": dict(Counter(row.get("skip_reason") for row in split_rows if row.get("skip_reason"))),
            "beat_match_fraction": sum(bool(row.get("beat_offset_match")) for row in split_ok) / len(split_ok) if split_ok else 0.0,
            "anchor_match_fraction": sum(bool(row.get("anchor_match")) for row in split_ok) / len(split_ok) if split_ok else 0.0,
            "joint_match_fraction": sum(bool(row.get("joint_match")) for row in split_ok) / len(split_ok) if split_ok else 0.0,
            "beat_error_stats": numeric_stats(split_beat_errors),
            "anchor_error_stats": numeric_stats(split_anchor_errors),
        }

    return {
        "status": "complete" if len(results) == len(samples) else "partial",
        "total_samples": len(samples),
        "finished_results": len(results),
        "status_counts": dict(Counter(row.get("status", "missing") for row in results)),
        "skip_reason_counts": dict(Counter(row.get("skip_reason") for row in results if row.get("skip_reason"))),
        "beat_match_count": sum(beat_matches),
        "beat_match_fraction": sum(beat_matches) / len(beat_matches) if beat_matches else 0.0,
        "anchor_match_count": sum(anchor_matches),
        "anchor_match_fraction": sum(anchor_matches) / len(anchor_matches) if anchor_matches else 0.0,
        "joint_match_count": sum(joint_matches),
        "joint_match_fraction": sum(joint_matches) / len(joint_matches) if joint_matches else 0.0,
        "beat_error_stats": numeric_stats(beat_errors),
        "anchor_error_stats": numeric_stats(anchor_errors),
        "beat_error_counts": {str(k): v for k, v in sorted(Counter(beat_errors).items())},
        "anchor_error_counts": {str(k): v for k, v in sorted(Counter(anchor_errors).items())},
        "beat_offset_match_counts": {
            "true": sum(beat_matches),
            "false": len(beat_matches) - sum(beat_matches),
        },
        "anchor_match_counts": {
            "true": sum(anchor_matches),
            "false": len(anchor_matches) - sum(anchor_matches),
        },
        "joint_match_counts": {
            "true": sum(joint_matches),
            "false": len(joint_matches) - sum(joint_matches),
        },
        "by_split": by_split,
        "parameters": {
            "sr": SR,
            "hop_length": HOP_LENGTH,
            "n_fft": N_FFT,
            "beat_offsets": list(CHROMA_BEAT_OFFSETS),
            "octave_anchors": list(OCTAVE_ANCHORS),
            "workers_requested": args.workers,
        },
        "elapsed_seconds": elapsed,
        "manifest_csv": str(args.manifest_csv),
    }


def main() -> int:
    args = parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "meta").mkdir(exist_ok=True)
    load_inputs(args.annotation_path, args.madmom_beat_path, args.manifest_csv)
    samples = RELEASE_ROWS[: args.limit] if args.limit else list(RELEASE_ROWS)
    atomic_write_json(args.out_dir / "selected_samples.json", samples)

    existing: list[dict[str, Any]] = []
    if args.resume:
        existing, samples_to_run = load_existing_results(args.out_dir)
    else:
        samples_to_run = samples

    results = existing
    started = time.time()
    print(
        f"total={len(samples)} existing={len(existing)} to_run={len(samples_to_run)} "
        f"workers={args.workers}",
        flush=True,
    )
    if samples_to_run:
        context = mp.get_context("fork")
        max_workers = max(1, min(args.workers, len(samples_to_run)))
        with ProcessPoolExecutor(max_workers=max_workers, mp_context=context) as executor:
            futures = {
                executor.submit(evaluate_one, sample, str(args.out_dir)): sample
                for sample in samples_to_run
            }
            for index, future in enumerate(as_completed(futures), start=1):
                result = future.result()
                results.append(result)
                if index == 1 or index % args.progress_every == 0 or index == len(futures):
                    ok_count = sum(row.get("status") == "ok" for row in results)
                    skipped_count = sum(row.get("status") == "skipped" for row in results)
                    error_count = sum(row.get("status") == "error" for row in results)
                    print(
                        f"[{index}/{len(futures)}] total_done={len(results)}/{len(samples)} "
                        f"ok={ok_count} skipped={skipped_count} error={error_count} "
                        f"last={result.get('status')} {result.get('song_id')}",
                        flush=True,
                    )

    results.sort(key=lambda row: row.get("song_id", ""))
    elapsed = time.time() - started

    csv_fields = [
        "split",
        "key",
        "song_id",
        "status",
        "skip_reason",
        "beat_offset_match",
        "anchor_match",
        "joint_match",
        "pred_beat_offset",
        "release_beat_offset",
        "beat_offset_error",
        "pred_anchor",
        "release_anchor",
        "anchor_error",
        "pred_beat_score",
        "pred_beat_margin",
        "pred_anchor_score",
        "pred_anchor_margin",
        "audio_duration_sec",
        "beat_count",
        "elapsed_seconds",
        "source_mixture_path",
        "source_mixture_path",
    ]
    with (args.out_dir / "alignment_results.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        for row in results:
            writer.writerow(row_for_csv(row, csv_fields))

    summary = summarize(results, samples, elapsed, args)
    atomic_write_json(args.out_dir / "summary.json", summary)
    print(
        f"wrote {args.out_dir / 'alignment_results.csv'} and {args.out_dir / 'summary.json'}",
        flush=True,
    )
    return 0 if summary["status"] == "complete" and summary["status_counts"].get("error", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
