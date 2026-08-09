#!/usr/bin/env python3
"""Precompute reusable base-CQT caches for MIR-ST500 mix audio."""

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
FMIN_MIDI = 5
BINS_PER_OCTAVE = 12
CHUNK_SECONDS = 20.0
CONTEXT_FRAMES = 512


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
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--progress-every", type=int, default=10)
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


def compute_chunked_base_cqt(audio: np.ndarray) -> np.ndarray:
    """Compute the full-song CQT in bounded-memory, context-aware chunks."""
    n_bins = max_valid_cqt_bins()
    total_frames = 1 + audio.size // HOP_LENGTH
    core_frames = max(1, int(round(CHUNK_SECONDS * SR / HOP_LENGTH)))
    output = np.empty((n_bins, total_frames), dtype=np.float16)
    fmin_hz = float(librosa.midi_to_hz(FMIN_MIDI))

    for core_start in range(0, total_frames, core_frames):
        core_end = min(total_frames, core_start + core_frames)
        context_start = max(0, core_start - CONTEXT_FRAMES)
        context_end = min(total_frames, core_end + CONTEXT_FRAMES)

        sample_start = context_start * HOP_LENGTH
        sample_end = min(audio.size, context_end * HOP_LENGTH)
        chunk = audio[sample_start:sample_end]
        target_samples = (context_end - context_start) * HOP_LENGTH
        if chunk.size < target_samples:
            chunk = np.pad(chunk, (0, target_samples - chunk.size))

        cqt = librosa.cqt(
            y=chunk,
            sr=SR,
            hop_length=HOP_LENGTH,
            fmin=fmin_hz,
            n_bins=n_bins,
            bins_per_octave=BINS_PER_OCTAVE,
        )
        log_cqt = np.log1p(np.abs(cqt)).astype(np.float32)
        local_start = core_start - context_start
        local_end = local_start + (core_end - core_start)
        if local_end > log_cqt.shape[1]:
            raise RuntimeError(
                f"Chunk CQT too short: requested [{local_start}:{local_end}], "
                f"shape={log_cqt.shape}, core=[{core_start}:{core_end}]"
            )
        output[:, core_start:core_end] = log_cqt[:, local_start:local_end]
        del cqt, log_cqt, chunk

    return output


def cache_one(
    song_id: str,
    audio_path: str,
    cache_dir: str,
    resume: bool,
) -> dict[str, Any]:
    started = time.time()
    cache_root = Path(cache_dir)
    npy_path = cache_root / f"{song_id}.npy"
    meta_path = cache_root / "meta" / f"{song_id}.json"
    if resume and npy_path.is_file() and meta_path.is_file():
        try:
            with meta_path.open(encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("status") == "computed":
                return cached
        except Exception:
            pass

    try:
        audio = load_mix_audio(Path(audio_path))
        # Store the same log-magnitude representation used by the HCQT scorer,
        # but compute it in bounded-memory chunks.
        base_cqt = compute_chunked_base_cqt(audio)
        cache_root.mkdir(parents=True, exist_ok=True)
        tmp_npy = cache_root / f".{song_id}.{os.getpid()}.tmp.npy"
        np.save(tmp_npy, base_cqt, allow_pickle=False)
        tmp_npy.replace(npy_path)
        result = {
            "song_id": song_id,
            "status": "computed",
            "audio_path": audio_path,
            "cache_path": str(npy_path),
            "shape": list(base_cqt.shape),
            "dtype": str(base_cqt.dtype),
            "audio_samples": int(audio.size),
            "audio_duration_sec": float(audio.size / SR),
            "chunk_seconds": CHUNK_SECONDS,
            "context_frames": CONTEXT_FRAMES,
            "cache_mode": "chunked_full_song",
            "elapsed_seconds": time.time() - started,
        }
    except Exception as exc:
        result = {
            "song_id": song_id,
            "status": "error",
            "audio_path": audio_path,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=10),
            "elapsed_seconds": time.time() - started,
        }
    atomic_write_json(meta_path, result)
    return result


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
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


def main() -> None:
    args = parse_args()
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    (args.cache_dir / "meta").mkdir(parents=True, exist_ok=True)

    with args.labels.open(encoding="utf-8") as f:
        labels = json.load(f)
    song_ids = sorted(labels.keys(), key=lambda value: int(value))
    if args.limit:
        song_ids = song_ids[: args.limit]

    samples: list[tuple[str, str]] = []
    missing: list[str] = []
    for song_id in song_ids:
        audio_path = args.audio_root / song_id / "Mixture.m4a"
        if audio_path.is_file():
            samples.append((song_id, str(audio_path)))
        else:
            missing.append(song_id)

    config = {
        "audio_root": str(args.audio_root),
        "labels": str(args.labels),
        "cache_dir": str(args.cache_dir),
        "sr": SR,
        "hop_length": HOP_LENGTH,
        "fmin_midi": FMIN_MIDI,
        "bins_per_octave": BINS_PER_OCTAVE,
        "n_cqt_bins": max_valid_cqt_bins(),
        "cache_representation": "log1p(abs(CQT))",
        "cache_dtype": "float16",
        "cache_mode": "chunked_full_song",
        "chunk_seconds": CHUNK_SECONDS,
        "context_frames": CONTEXT_FRAMES,
        "songs_requested": len(song_ids),
        "songs_with_audio": len(samples),
        "missing_audio_ids": missing,
    }
    atomic_write_json(args.cache_dir / "cache_config.json", config)
    if missing:
        print(f"missing_audio={len(missing)} ids={missing[:10]}", flush=True)

    started = time.time()
    results: list[dict[str, Any]] = []
    context = mp.get_context("fork")
    max_workers = max(1, min(args.workers, len(samples)))
    print(
        f"songs={len(samples)} workers={max_workers} cache_dir={args.cache_dir}",
        flush=True,
    )
    with ProcessPoolExecutor(
        max_workers=max_workers,
        mp_context=context,
    ) as executor:
        futures = {
            executor.submit(
                cache_one,
                song_id,
                audio_path,
                str(args.cache_dir),
                args.resume,
            ): song_id
            for song_id, audio_path in samples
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
    write_csv(args.cache_dir / "cache_results.csv", results)
    summary = {
        "status": "complete"
        if all(row.get("status") == "computed" for row in results)
        else "incomplete",
        "total_samples": len(song_ids),
        "finished_results": len(results),
        "status_counts": dict(Counter(row.get("status") for row in results)),
        "cache_config": config,
        "elapsed_seconds": time.time() - started,
    }
    atomic_write_json(args.cache_dir / "cache_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
