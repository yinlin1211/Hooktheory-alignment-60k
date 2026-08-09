#!/usr/bin/env python3
"""Run the SheetSage/madmom beat tracker for a prepared clip batch.

This module runs inside the SheetSage Docker image.  Its input and output are
JSON files supplied by ``beat_track_random_50.py`` on a mounted /tmp path.
"""

import argparse
import json
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path


def run_one(task, audio_dir, padding):
    started = time.time()
    result = {
        "song_id": task["song_id"],
        "audio_file": task["audio_file"],
        "clip_start_seconds": task["clip_start_seconds"],
        "segment_start_hint": task["segment_start_hint"],
        "segment_end_hint": task["segment_end_hint"],
        "beats_per_measure_hint": task["beats_per_measure_hint"],
        "target_beat_count": task["target_beat_count"],
        "bpm_hint_source": task["bpm_hint_source"],
        "beats_per_measure_hint_source": task["beats_per_measure_hint_source"],
        "padding_seconds": padding,
        "segment_hints_are_downbeats": False,
        "legacy_behavior": False,
        "bpm_hint": task["bpm_hint"],
    }
    try:
        from sheetsage.infer import _beat_tracking_with_hints

        tracked = _beat_tracking_with_hints(
            Path(audio_dir, task["audio_file"]),
            task["segment_start_hint"],
            task["segment_end_hint"],
            False,
            task["beats_per_measure_hint"],
            task["bpm_hint"],
            padding,
            False,
        )
        (
            detected_meter,
            _all_beats,
            all_beat_times,
            _tertiaries,
            _tertiary_times,
            segment_start_downbeat,
            _segment_end_beat,
        ) = tracked

        # This mirrors the paper's start-anchor behavior.  The symbolic count
        # comes from the user alignment, never from refined reference times.
        segment_times = all_beat_times[
            segment_start_downbeat : segment_start_downbeat
            + task["target_beat_count"]
        ]
        source_times = [float(value) + task["clip_start_seconds"] for value in segment_times]
        result.update(
            {
                "status": "ok",
                "detected_beats_per_measure": int(detected_meter),
                "segment_start_downbeat": int(segment_start_downbeat),
                "segment_times_seconds": source_times,
                # Madmom's activations are 100 Hz.  This is a 1 ms serialization,
                # not a claim of 1 ms detector precision.
                "segment_times_ms": [int(round(value * 1000)) for value in source_times],
                "native_detector_resolution_ms": 10,
            }
        )
    except Exception as exc:
        result.update(
            {
                "status": "error",
                "error": "{}: {}".format(type(exc).__name__, exc),
                "traceback": traceback.format_exc(limit=8),
            }
        )
    result["elapsed_seconds"] = time.time() - started
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--padding", type=float, default=2.0)
    args = parser.parse_args()

    tasks = json.loads(Path(args.tasks).read_text())
    if not tasks:
        raise ValueError("tasks must not be empty")
    output = Path(args.output)
    if output.exists():
        raise FileExistsError(output)

    started = time.time()
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(run_one, task, args.audio_dir, args.padding): task["song_id"]
            for task in tasks
        }
        for index, future in enumerate(as_completed(futures), 1):
            rows.append(future.result())
            print("[{}/{}]".format(index, len(futures)), flush=True)
    rows.sort(key=lambda row: row["song_id"])
    payload = {
        "padding_seconds": args.padding,
        "workers": args.workers,
        "segment_hints_are_downbeats": False,
        "legacy_behavior": False,
        "native_detector_resolution_ms": 10,
        "elapsed_seconds": time.time() - started,
        "results": rows,
    }
    output.write_text(json.dumps(payload, indent=2) + "\n")
    errors = [row for row in rows if row["status"] != "ok"]
    print(json.dumps({"ok": len(rows) - len(errors), "errors": len(errors)}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
