#!/usr/bin/env python3
"""Select and evaluate 50 other SheetSage clips with the current madmom code.

The launcher runs the actual tracker in the SheetSage Docker image.  All
generated artifacts, including predictions, remain under /tmp by default.
"""

import argparse
import json
import os
import random
import subprocess
import sys
from datetime import datetime
from pathlib import Path


DEFAULT_CLIP_DIR = Path("/mnt/ssd/datasets/SheetSageAudio/clips_madmom_sheetsage")
DEFAULT_FULL_AUDIO_DIR = Path("/mnt/ssd/datasets/SheetSageAudio/full")
DEFAULT_METADATA = Path("/mnt/ssd/datasets/SheetSageJSON/OriginalSHEETSAGE.json")
DEFAULT_EXCLUSIONS = Path(
    "/mnt/ssd/lian/Hooktheory-all/full_eoin_madmom_50_handoff/"
    "hooktheory_metadata_50.json"
)
DEFAULT_RAW_METADATA = Path("/home/eoin/sheetsage-data/hooktheory/Hooktheory_Raw.json")


def ordered_match(reference, prediction):
    """Maximize ordered matches, then minimize their total absolute error."""
    n, m = len(reference), len(prediction)
    dp = [[(0, 0.0) for _ in range(m + 1)] for _ in range(n + 1)]
    choice = [[None for _ in range(m + 1)] for _ in range(n + 1)]

    def better(left, right):
        return left[0] > right[0] or (
            left[0] == right[0] and left[1] < right[1] - 1e-12
        )

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best, action = dp[i - 1][j], "skip_reference"
            if better(dp[i][j - 1], best):
                best, action = dp[i][j - 1], "skip_prediction"
            candidate = (
                dp[i - 1][j - 1][0] + 1,
                dp[i - 1][j - 1][1] + abs(reference[i - 1] - prediction[j - 1]),
            )
            if better(candidate, best):
                best, action = candidate, "match"
            dp[i][j], choice[i][j] = best, action

    errors = []
    i, j = n, m
    while i and j:
        action = choice[i][j]
        if action == "match":
            errors.append(abs(reference[i - 1] - prediction[j - 1]))
            i, j = i - 1, j - 1
        elif action == "skip_reference":
            i -= 1
        else:
            j -= 1
    return list(reversed(errors)), i, j


def load_exclusions(path):
    if path is None or not path.exists():
        return set()
    return set(json.loads(path.read_text()).keys())


def full_audio_index(full_audio_dir):
    index = {}
    for path in full_audio_dir.rglob("*.mp3"):
        if path.name in index:
            raise ValueError("duplicate full-audio filename: {}".format(path.name))
        index[path.name] = path.relative_to(full_audio_dir).as_posix()
    return index


def load_raw_hints(path, wanted_ids):
    """Stream the raw JSON through jq and retain first usable BPM/meter values."""
    jq_filter = (
        'select((.[0] | length) == 5 and .[0][1] == "json" '
        'and ((.[0][2] == "tempos" and .[0][4] == "bpm") '
        'or (.[0][2] == "meters" and .[0][4] == "numBeats")) '
        'and (.[1] | type) == "number" and .[1] > 0) '
        '| {song_id: .[0][0], field: .[0][2], value: .[1]}'
    )
    command = ["jq", "--stream", "-c", jq_filter, str(path)]
    hints = {}
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        for line in process.stdout:
            row = json.loads(line)
            song_id = row["song_id"]
            if song_id not in wanted_ids:
                continue
            entry = hints.setdefault(song_id, {})
            if row["field"] == "tempos" and "bpm" not in entry:
                entry["bpm"] = float(row["value"])
            if (
                row["field"] == "meters"
                and row["value"] in (3, 4)
                and "beats_per_measure" not in entry
            ):
                entry["beats_per_measure"] = int(row["value"])
        if process.wait() != 0:
            raise RuntimeError("failed to stream raw HookTheory metadata")
    return hints


def build_tasks(
    clip_dir, full_index, metadata, raw_hints, use_raw_bpm, excluded_ids, count, seed
):
    candidates = []
    required_tags = {"AUDIO_AVAILABLE", "USER_ALIGNMENT", "REFINED_ALIGNMENT"}
    for clip_path in sorted(clip_dir.glob("*.mp3")):
        audio_file = full_index.get(clip_path.name)
        if audio_file is None:
            continue
        song_id = clip_path.stem.rsplit("_", 1)[-1]
        entry = metadata.get(song_id)
        if entry is None or song_id in excluded_ids:
            continue
        if not required_tags.issubset(set(entry.get("tags", []))):
            continue
        alignment = entry.get("alignment", {})
        user = alignment.get("user", {})
        refined = alignment.get("refined", {})
        meters = entry.get("annotations", {}).get("meters", [])
        if len(user.get("times", [])) != 2 or not refined.get("times") or not meters:
            continue
        meter = meters[0]
        if meter.get("beat") != 0 or meter.get("beats_per_bar") not in (3, 4):
            continue
        beats = user.get("beats", [])
        if len(beats) != 2 or beats[1] < beats[0]:
            continue
        raw_hint = raw_hints.get(song_id, {})
        raw_meter = raw_hint.get("beats_per_measure")
        bpm_hint = raw_hint.get("bpm") if use_raw_bpm else None
        if bpm_hint is None:
            bpm_hint = 60.0 * (beats[1] - beats[0]) / (
                float(user["times"][1]) - float(user["times"][0])
            )
            bpm_hint_source = "derived_from_user_alignment"
        else:
            bpm_hint_source = "Hooktheory_Raw.json:json.tempos[0].bpm"
        candidates.append(
            {
                "song_id": song_id,
                "audio_file": audio_file,
                "clip_start_seconds": 0.0,
                "segment_start_hint": float(user["times"][0]),
                "segment_end_hint": float(user["times"][1]),
                "beats_per_measure_hint": raw_meter
                if raw_meter is not None
                else int(meter["beats_per_bar"]),
                "beats_per_measure_hint_source": "Hooktheory_Raw.json:json.meters[0].numBeats"
                if raw_meter is not None
                else "OriginalSHEETSAGE.json:annotations.meters[0]",
                "target_beat_count": int(beats[1] - beats[0] + 1),
                "bpm_hint": bpm_hint,
                "bpm_hint_source": bpm_hint_source,
                "reference_times_seconds": [float(value) for value in refined["times"]],
            }
        )
    if len(candidates) < count:
        raise ValueError("only {} eligible clips found".format(len(candidates)))
    random.Random(seed).shuffle(candidates)
    return sorted(candidates[:count], key=lambda task: task["song_id"])


def evaluate(predictions, tasks):
    task_by_id = {task["song_id"]: task for task in tasks}
    all_errors = []
    rows = []
    reference_total = prediction_total = 0
    for prediction in predictions["results"]:
        task = task_by_id[prediction["song_id"]]
        reference = task["reference_times_seconds"]
        predicted = prediction.get("segment_times_seconds", [])
        reference_total += len(reference)
        prediction_total += len(predicted)
        if prediction["status"] == "ok":
            errors, unmatched_reference, unmatched_prediction = ordered_match(
                reference, predicted
            )
        else:
            errors = []
            unmatched_reference, unmatched_prediction = len(reference), 0
        all_errors.extend(errors)
        rows.append(
            {
                "song_id": prediction["song_id"],
                "status": prediction["status"],
                "reference_count": len(reference),
                "prediction_count": len(predicted),
                "matched_count": len(errors),
                "reference_unmatched": unmatched_reference,
                "prediction_unmatched": unmatched_prediction,
                "mae_ms": None if not errors else 1000.0 * sum(errors) / len(errors),
            }
        )
    return {
        "metric": "ordered raw MAE; no identity-aware remapping",
        "reference_total": reference_total,
        "prediction_total": prediction_total,
        "matched_count": len(all_errors),
        "mae_ms": None if not all_errors else 1000.0 * sum(all_errors) / len(all_errors),
        "median_ae_ms": None
        if not all_errors
        else 1000.0 * sorted(all_errors)[len(all_errors) // 2],
        "max_ae_ms": None if not all_errors else 1000.0 * max(all_errors),
        "per_song": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--clip-dir", type=Path, default=DEFAULT_CLIP_DIR)
    parser.add_argument("--full-audio-dir", type=Path, default=DEFAULT_FULL_AUDIO_DIR)
    parser.add_argument("--metadata", type=Path, default=DEFAULT_METADATA)
    parser.add_argument("--raw-metadata", type=Path, default=DEFAULT_RAW_METADATA)
    parser.add_argument("--bpm-source", choices=("raw", "derived"), default="raw")
    parser.add_argument("--exclude-metadata", type=Path, default=DEFAULT_EXCLUSIONS)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--seed", type=int, default=20260805)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--image", default="chrisdonahue/sheetsage")
    parser.add_argument("--cache-dir", type=Path, default=Path.home() / ".sheetsage")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.count < 1 or args.workers < 1:
        raise ValueError("count and workers must be positive")
    metadata = json.loads(args.metadata.read_text())
    full_index = full_audio_index(args.full_audio_dir)
    excluded_ids = load_exclusions(args.exclude_metadata)
    raw_hints = (
        load_raw_hints(args.raw_metadata, set(metadata))
        if args.bpm_source == "raw"
        else {}
    )
    tasks = build_tasks(
        args.clip_dir,
        full_index,
        metadata,
        raw_hints,
        args.bpm_source == "raw",
        excluded_ids,
        args.count,
        args.seed,
    )
    output_dir = args.output_dir or Path(
        "/tmp/sheetsage_madmom_random_50_{}".format(
            datetime.now().strftime("%Y%m%d_%H%M%S")
        )
    )
    output_dir.mkdir(parents=True, exist_ok=False)
    tasks_path = output_dir / "tasks.json"
    tasks_path.write_text(json.dumps(tasks, indent=2) + "\n")
    print("selected {} clips in {}".format(len(tasks), output_dir))
    if args.dry_run:
        return 0

    workspace = Path(__file__).resolve().parents[1]
    predictions_path = output_dir / "predictions.json"
    command = [
        "docker",
        "run",
        "--rm",
        "--user",
        "{}:{}".format(os.getuid(), os.getgid()),
        "--ipc=host",
        "-e",
        "SHEETSAGE_MADMOM_NUM_THREADS=1",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-v",
        "{}:/worktree:ro".format(workspace),
        "-v",
        "{}:/sheetsage/cache".format(args.cache_dir.resolve()),
        "-v",
        "{}:/input:ro".format(args.full_audio_dir.resolve()),
        "-v",
        "{}:{}".format(output_dir.resolve(), output_dir.resolve()),
        args.image,
        "bash",
        "-lc",
        "cd /worktree && python3 docker/beat_track_batch_runner.py "
        "--tasks {0}/tasks.json --audio-dir /input --output {0}/predictions.json "
        "--padding 2.0 --workers {1}".format(output_dir.resolve(), args.workers),
    ]
    subprocess.run(command, check=True)
    predictions = json.loads(predictions_path.read_text())
    evaluation = evaluate(predictions, tasks)
    evaluation.update(
        {
            "seed": args.seed,
            "padding_seconds": 2.0,
            "segment_hints_are_downbeats": False,
            "bpm_hint_sources": {
                source: sum(task["bpm_hint_source"] == source for task in tasks)
                for source in sorted(set(task["bpm_hint_source"] for task in tasks))
            },
            "native_detector_resolution_ms": 10,
        }
    )
    (output_dir / "mae.json").write_text(json.dumps(evaluation, indent=2) + "\n")
    print(
        "raw ordered MAE: {0:.3f} ms ({1}/{2} reference beats matched; "
        "{3} predictions)".format(
            evaluation["mae_ms"],
            evaluation["matched_count"],
            evaluation["reference_total"],
            evaluation["prediction_total"],
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
