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
BINS_PER_OCTAVE = 12
FMIN_MIDI = 21  # A0
N_BINS = 96  # A0..G#8
DELTA_MIN = -4
DELTA_MAX = 4

DEFAULT_BASELINE_CSV = Path(
    "/mnt/ssd/lian/ds/chroma对齐实验/4185-chroma-beat-offset-5ms/alignment_results.csv"
)
DEFAULT_ANNOTATION_PATH = Path(
    "/mnt/ssd/lian/hooktheory_beatthis/madmon_melody/"
    "Hooktheory_with_added_refinements.json"
)
DEFAULT_MADMOM_BEAT_PATH = Path(
    "/mnt/ssd/lian/hooktheory_beatthis/madmon_melody/outputs/"
    "madmom_clip0_eoin_priors_19451/refined_by_song_id.json"
)

ANNOTATIONS: dict[str, Any] = {}
MADMOM_BEATS: dict[str, Any] = {}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Select global octave shift using audio CQT vs MIDI CQT overlap."
    )
    parser.add_argument("--out-dir", type=Path, default=Path.cwd())
    parser.add_argument("--baseline-csv", type=Path, default=DEFAULT_BASELINE_CSV)
    parser.add_argument("--annotation-path", type=Path, default=DEFAULT_ANNOTATION_PATH)
    parser.add_argument("--madmom-beat-path", type=Path, default=DEFAULT_MADMOM_BEAT_PATH)
    parser.add_argument("--workers", type=int, default=80)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="0 means all rows.")
    parser.add_argument("--delta-min", type=int, default=DELTA_MIN)
    parser.add_argument("--delta-max", type=int, default=DELTA_MAX)
    parser.add_argument("--progress-every", type=int, default=50)
    return parser.parse_args()


def finite_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if np.isfinite(result) else None


def load_inputs(annotation_path: Path, madmom_beat_path: Path) -> None:
    global ANNOTATIONS, MADMOM_BEATS
    with annotation_path.open() as f:
        ANNOTATIONS = json.load(f)
    with madmom_beat_path.open() as f:
        MADMOM_BEATS = json.load(f)


def load_baseline_rows(baseline_csv: Path, limit: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with baseline_csv.open(newline="") as f:
        for row in csv.DictReader(f):
            rows.append(row)
            if limit and len(rows) >= limit:
                break
    return rows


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


def extract_notes(song: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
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


def shift_frequency(mat: np.ndarray, bins: int) -> np.ndarray:
    if bins == 0:
        return mat.copy()
    out = np.zeros_like(mat)
    if bins > 0:
        if bins < mat.shape[0]:
            out[bins:, :] = mat[: mat.shape[0] - bins, :]
    else:
        bins = -bins
        if bins < mat.shape[0]:
            out[: mat.shape[0] - bins, :] = mat[bins:, :]
    return out


def build_midi_roll(
    *,
    onsets: np.ndarray,
    offsets: np.ndarray,
    pitch_classes: np.ndarray,
    relative_octaves: np.ndarray,
    anchor: int,
    beat_numbers: np.ndarray,
    beat_times: np.ndarray,
    beat_offset: int,
    sec_shift: float,
    frame_step: float,
    n_frames: int,
) -> np.ndarray:
    roll = np.zeros((N_BINS, n_frames), dtype=np.float64)
    if len(onsets) == 0:
        return roll
    start_seconds = interp_with_extrap(onsets + beat_offset, beat_numbers, beat_times) + sec_shift
    end_seconds = interp_with_extrap(offsets + beat_offset, beat_numbers, beat_times) + sec_shift
    for onset, offset, pc, rel_octave in zip(
        start_seconds, end_seconds, pitch_classes, relative_octaves
    ):
        if offset <= 0 or onset >= n_frames * frame_step:
            continue
        f0 = max(0, int(np.floor(max(onset, 0.0) / frame_step)))
        f1 = min(n_frames, int(np.ceil(max(0.0, min(offset, n_frames * frame_step)) / frame_step)))
        if f1 <= f0:
            continue
        midi = (int(rel_octave) + anchor) * 12 + int(pc)
        bin_idx = midi - FMIN_MIDI
        if 0 <= bin_idx < N_BINS:
            roll[bin_idx, f0:f1] += 1.0
    return roll


def score_roll(audio_cqt_norm: np.ndarray, midi_roll: np.ndarray, active_mask: np.ndarray) -> float:
    midi_norm = normalize_columns(midi_roll)
    frame_scores = np.sum(audio_cqt_norm * midi_norm, axis=0)
    if not np.any(active_mask):
        return float("nan")
    return float(frame_scores[active_mask].mean())


def score_candidates(
    *,
    audio_cqt_norm: np.ndarray,
    base_roll: np.ndarray,
    active_mask: np.ndarray,
    delta_min: int,
    delta_max: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    for delta in range(delta_min, delta_max + 1):
        shifted = shift_frequency(base_roll, delta * 12)
        score = score_roll(audio_cqt_norm, shifted, active_mask)
        if not np.isfinite(score):
            continue
        rows.append(
            {
                "octave_delta": delta,
                "octave_shift_semitones": delta * 12,
                "selected_anchor": None,
                "score": score,
            }
        )
    rows.sort(key=lambda row: row["score"], reverse=True)
    if not rows:
        raise RuntimeError("No valid octave candidates")
    best = rows[0]
    second = rows[1] if len(rows) > 1 else None
    delta0 = next((row for row in rows if int(row["octave_delta"]) == 0), None)
    return (
        {
            **best,
            "second_score": None if second is None else second["score"],
            "margin": None if second is None else best["score"] - second["score"],
            "delta0_score": None if delta0 is None else delta0["score"],
            "gain_vs_delta0_score": (
                None
                if delta0 is None
                else best["score"] - float(delta0["score"])
            ),
        },
        rows,
    )


def confidence_band(margin: float | None) -> str:
    if margin is None or not np.isfinite(margin):
        return "unknown"
    if margin >= 0.10:
        return "high"
    if margin >= 0.05:
        return "medium"
    if margin >= 0.02:
        return "low"
    return "ambiguous"


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def row_for_csv(result: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    return {field: result.get(field, "") for field in fields}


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


def score_one(sample: dict[str, Any], out_dir: str, opts: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    meta_root = Path(out_dir) / "meta" / sample["folder"]
    meta_root.mkdir(parents=True, exist_ok=True)
    meta_path = meta_root / f"{sample['stem']}.json"
    try:
        if sample.get("status") != "ok":
            result = {
                **sample,
                "status": sample.get("status") or "skipped",
                "skip_reason": sample.get("skip_reason") or "",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        song_id = sample["song_id"]
        song = ANNOTATIONS.get(song_id)
        if not isinstance(song, dict):
            result = {
                **sample,
                "status": "error",
                "skip_reason": "missing_annotation",
                "error": "missing annotation",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result
        madmom = MADMOM_BEATS.get(song_id)
        if not isinstance(madmom, dict):
            result = {
                **sample,
                "status": "error",
                "skip_reason": "missing_madmom_beats",
                "error": "missing madmom beats",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        onsets, offsets, pitch_classes, relative_octaves = extract_notes(song)
        if len(onsets) == 0:
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "missing_or_empty_melody",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        beat_numbers = np.asarray(madmom.get("beats") or [], dtype=np.float64)
        beat_times = np.asarray(madmom.get("times") or [], dtype=np.float64)
        if len(beat_numbers) < 2 or len(beat_times) < 2 or len(beat_numbers) != len(beat_times):
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "bad_madmom_beats",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        y, sr = librosa.load(sample["mix_mp3"], sr=SR, mono=True)
        duration = len(y) / sr
        audio_cqt = librosa.cqt(
            y=y,
            sr=sr,
            hop_length=HOP_LENGTH,
            fmin=librosa.midi_to_hz(FMIN_MIDI),
            n_bins=N_BINS,
            bins_per_octave=BINS_PER_OCTAVE,
        )
        audio_cqt = np.log1p(np.abs(audio_cqt)).astype(np.float64)
        audio_cqt_norm = normalize_columns(audio_cqt)
        frame_step = HOP_LENGTH / sr
        n_frames = audio_cqt.shape[1]

        baseline_anchor = int(finite_float(sample.get("fixed_anchor")) or 0)
        beat_offset = int(finite_float(sample.get("chosen_beat_offset")) or 0)
        sec_shift = float(finite_float(sample.get("sec_shift")) or 0.0)
        baseline_score = finite_float(sample.get("score"))

        base_roll = build_midi_roll(
            onsets=onsets,
            offsets=offsets,
            pitch_classes=pitch_classes,
            relative_octaves=relative_octaves,
            anchor=baseline_anchor,
            beat_numbers=beat_numbers,
            beat_times=beat_times,
            beat_offset=beat_offset,
            sec_shift=sec_shift,
            frame_step=frame_step,
            n_frames=n_frames,
        )
        active_mask = np.sum(base_roll, axis=0) > 0
        if not np.any(active_mask):
            result = {
                **sample,
                "status": "skipped",
                "skip_reason": "no_active_midi_frames",
                "elapsed_seconds": time.time() - started,
            }
            atomic_write_json(meta_path, result)
            return result

        best, candidates = score_candidates(
            audio_cqt_norm=audio_cqt_norm,
            base_roll=base_roll,
            active_mask=active_mask,
            delta_min=int(opts["delta_min"]),
            delta_max=int(opts["delta_max"]),
        )
        chosen_delta = int(best["octave_delta"])
        chosen_anchor = baseline_anchor + chosen_delta
        selected_score = float(best["score"])
        second_score = best["second_score"]
        margin = best["margin"]
        result = {
            **sample,
            "status": "ok",
            "skip_reason": "",
            "baseline_anchor": baseline_anchor,
            "baseline_c_octave": baseline_anchor - 1,
            "baseline_octave_shift": (baseline_anchor - 1) * 12,
            "chosen_octave_delta": chosen_delta,
            "chosen_anchor": chosen_anchor,
            "chosen_c_octave": chosen_anchor - 1,
            "chosen_octave_shift": (chosen_anchor - 1) * 12,
            "baseline_score": baseline_score,
            "selected_score": selected_score,
            "second_score": second_score,
            "delta0_score": best.get("delta0_score"),
            "margin": margin,
            "relative_margin": None
            if second_score is None or abs(float(second_score)) < 1e-12
            else float(margin) / abs(float(second_score)),
            "gain_vs_baseline_score": None
            if baseline_score is None
            else selected_score - baseline_score,
            "gain_vs_delta0_score": best.get("gain_vs_delta0_score"),
            "confidence_band": confidence_band(margin),
            "active_frames": int(active_mask.sum()),
            "audio_cqt_frames": int(n_frames),
            "audio_duration_sec": duration,
            "beat_count": int(len(beat_numbers)),
            "octave_candidates": candidates[:10],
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


def summarize(results: list[dict[str, Any]], samples: list[dict[str, Any]], args: argparse.Namespace, elapsed: float) -> dict[str, Any]:
    ok = [row for row in results if row.get("status") == "ok"]
    scores = [float(row["selected_score"]) for row in ok if row.get("selected_score") is not None]
    baseline_scores = [float(row["baseline_score"]) for row in ok if row.get("baseline_score") is not None]
    gains = [float(row["gain_vs_baseline_score"]) for row in ok if row.get("gain_vs_baseline_score") is not None]
    delta0_gains = [float(row["gain_vs_delta0_score"]) for row in ok if row.get("gain_vs_delta0_score") is not None]
    margins = [float(row["margin"]) for row in ok if row.get("margin") is not None]
    deltas = [int(row["chosen_octave_delta"]) for row in ok if row.get("chosen_octave_delta") is not None]
    baseline_anchors = [int(row["baseline_anchor"]) for row in ok if row.get("baseline_anchor") is not None]
    chosen_anchors = [int(row["chosen_anchor"]) for row in ok if row.get("chosen_anchor") is not None]

    by_folder: dict[str, dict[str, Any]] = {}
    for folder in sorted({row["folder"] for row in samples}):
        folder_rows = [row for row in results if row.get("folder") == folder]
        folder_ok = [row for row in folder_rows if row.get("status") == "ok"]
        folder_scores = [float(row["selected_score"]) for row in folder_ok if row.get("selected_score") is not None]
        folder_gains = [float(row["gain_vs_baseline_score"]) for row in folder_ok if row.get("gain_vs_baseline_score") is not None]
        folder_delta0_gains = [float(row["gain_vs_delta0_score"]) for row in folder_ok if row.get("gain_vs_delta0_score") is not None]
        folder_margins = [float(row["margin"]) for row in folder_ok if row.get("margin") is not None]
        by_folder[folder] = {
            "total": sum(1 for row in samples if row["folder"] == folder),
            "status_counts": dict(Counter(row.get("status", "missing") for row in folder_rows)),
            "skip_reason_counts": dict(Counter(row.get("skip_reason") for row in folder_rows if row.get("skip_reason"))),
            "score_stats": numeric_stats(folder_scores),
            "gain_stats": numeric_stats(folder_gains),
            "gain_vs_delta0_stats": numeric_stats(folder_delta0_gains),
            "margin_stats": numeric_stats(folder_margins),
        }

    delta_counts = {str(k): v for k, v in sorted(Counter(deltas).items())}
    anchor_counts = {str(k): v for k, v in sorted(Counter(chosen_anchors).items())}
    baseline_anchor_counts = {str(k): v for k, v in sorted(Counter(baseline_anchors).items())}

    return {
        "status": "complete" if len(results) == len(samples) else "partial",
        "total_samples": len(samples),
        "finished_results": len(results),
        "baseline_ok": len(ok),
        "refined_ok": len(ok),
        "status_counts": dict(Counter(row.get("status", "missing") for row in results)),
        "skip_reason_counts": dict(Counter(row.get("skip_reason") for row in results if row.get("skip_reason"))),
        "baseline_score_stats": numeric_stats(baseline_scores),
        "selected_score_stats": numeric_stats(scores),
        "gain_vs_baseline_score_stats": numeric_stats(gains),
        "gain_vs_delta0_score_stats": numeric_stats(delta0_gains),
        "margin_stats": numeric_stats(margins),
        "delta_counts": delta_counts,
        "baseline_anchor_counts": baseline_anchor_counts,
        "chosen_anchor_counts": anchor_counts,
        "chosen_anchor_changed_count": sum(
            1 for row in ok if row.get("baseline_anchor") != row.get("chosen_anchor")
        ),
        "chosen_anchor_changed_fraction": (
            sum(1 for row in ok if row.get("baseline_anchor") != row.get("chosen_anchor")) / len(ok)
            if ok
            else 0.0
        ),
        "improved_over_baseline_count": sum(1 for x in gains if x > 0),
        "improved_over_baseline_fraction": sum(1 for x in gains if x > 0) / len(gains) if gains else 0.0,
        "improved_over_delta0_count": sum(1 for x in delta0_gains if x > 0),
        "improved_over_delta0_fraction": sum(1 for x in delta0_gains if x > 0) / len(delta0_gains) if delta0_gains else 0.0,
        "margin_bins": {
            ">=0.30": sum(1 for x in margins if x >= 0.30),
            "0.20-0.30": sum(1 for x in margins if 0.20 <= x < 0.30),
            "0.10-0.20": sum(1 for x in margins if 0.10 <= x < 0.20),
            "0.05-0.10": sum(1 for x in margins if 0.05 <= x < 0.10),
            "0.02-0.05": sum(1 for x in margins if 0.02 <= x < 0.05),
            "<0.02": sum(1 for x in margins if x < 0.02),
        },
        "confidence_band_counts": dict(Counter(row.get("confidence_band", "") for row in ok)),
        "by_folder": by_folder,
        "parameters": {
            "sr": SR,
            "hop_length": HOP_LENGTH,
            "fmin_midi": FMIN_MIDI,
            "n_bins": N_BINS,
            "bins_per_octave": BINS_PER_OCTAVE,
            "delta_min": args.delta_min,
            "delta_max": args.delta_max,
            "workers_requested": args.workers,
        },
        "elapsed_seconds": elapsed,
        "baseline_csv": str(args.baseline_csv),
    }


def main() -> int:
    args = parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "meta").mkdir(exist_ok=True)
    load_inputs(args.annotation_path, args.madmom_beat_path)
    samples = load_baseline_rows(args.baseline_csv, args.limit)
    atomic_write_json(args.out_dir / "selected_samples.json", samples)

    existing: list[dict[str, Any]] = []
    if args.resume:
        remaining: list[dict[str, Any]] = []
        for sample in samples:
            meta_path = args.out_dir / "meta" / sample["folder"] / f"{sample['stem']}.json"
            if meta_path.is_file():
                try:
                    with meta_path.open() as f:
                        existing.append(json.load(f))
                    continue
                except json.JSONDecodeError:
                    pass
            remaining.append(sample)
        samples_to_run = remaining
    else:
        samples_to_run = samples

    results = existing
    started = time.time()
    print(
        f"total={len(samples)} existing={len(existing)} to_run={len(samples_to_run)} "
        f"workers={args.workers}",
        flush=True,
    )
    opts = {
        "delta_min": args.delta_min,
        "delta_max": args.delta_max,
    }
    if samples_to_run:
        context = mp.get_context("fork")
        max_workers = max(1, min(args.workers, len(samples_to_run)))
        with ProcessPoolExecutor(max_workers=max_workers, mp_context=context) as executor:
            futures = {
                executor.submit(score_one, sample, str(args.out_dir), opts): sample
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
                        f"last={result.get('status')} {result.get('stem')}",
                        flush=True,
                    )

    results.sort(key=lambda row: (row.get("folder", ""), row.get("stem", "")))
    elapsed = time.time() - started

    csv_fields = [
        "folder",
        "stem",
        "song_id",
        "status",
        "skip_reason",
        "baseline_anchor",
        "baseline_c_octave",
        "baseline_octave_shift",
        "chosen_octave_delta",
        "chosen_anchor",
        "chosen_c_octave",
        "chosen_octave_shift",
        "baseline_score",
        "selected_score",
        "second_score",
        "delta0_score",
        "margin",
        "relative_margin",
        "gain_vs_baseline_score",
        "gain_vs_delta0_score",
        "confidence_band",
        "active_frames",
        "audio_cqt_frames",
        "audio_duration_sec",
        "beat_count",
        "elapsed_seconds",
        "mix_mp3",
        "detail_dir",
    ]
    with (args.out_dir / "alignment_results.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        for row in results:
            writer.writerow(row_for_csv(row, csv_fields))

    summary = summarize(results, samples, args, elapsed)
    atomic_write_json(args.out_dir / "summary.json", summary)
    print(
        f"wrote {args.out_dir / 'alignment_results.csv'} and {args.out_dir / 'summary.json'}",
        flush=True,
    )
    return 0 if summary["status"] == "complete" and summary["status_counts"].get("error", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
