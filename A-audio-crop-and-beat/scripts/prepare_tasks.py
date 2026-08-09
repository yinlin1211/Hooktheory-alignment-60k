#!/usr/bin/env python3
"""Build a deterministic one-task-per-audio JSONL manifest.

The source metadata and audio directories are read-only inputs. Duplicate
metadata rows are retained as provenance references, while the first row in
source-file order supplies the driver values.
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path


def sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()


def sha256_file(path, chunk_size=1024 * 1024):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def driver_signature(record):
    json_data = record.get("jsonData") or {}
    youtube = json_data.get("youtube") or {}
    tempos = json_data.get("tempos") or []
    meters = json_data.get("meters") or []
    first_tempo = tempos[0] if tempos and isinstance(tempos[0], dict) else {}
    first_meter = meters[0] if meters and isinstance(meters[0], dict) else {}
    value = {
        "id": record.get("id"),
        "song": record.get("song"),
        "syncStart": youtube.get("syncStart"),
        "syncEnd": youtube.get("syncEnd"),
        "syncMode": youtube.get("syncMode"),
        "isRealTimes": youtube.get("isRealTimes"),
        "tempo": {
            "bpm": first_tempo.get("bpm"),
            "beat": first_tempo.get("beat"),
        },
        "meter": {
            "numBeats": first_meter.get("numBeats"),
            "beatUnit": first_meter.get("beatUnit"),
            "beat": first_meter.get("beat"),
        },
    }
    encoded = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return sha256_bytes(encoded), value


def make_task(record, audio_path, line_number, line_hash):
    json_data = record.get("jsonData") or {}
    youtube = json_data.get("youtube") or {}
    tempos = json_data.get("tempos") or []
    meters = json_data.get("meters") or []
    first_tempo = tempos[0] if tempos and isinstance(tempos[0], dict) else {}
    first_meter = meters[0] if meters and isinstance(meters[0], dict) else {}
    raw_bpm = first_tempo.get("bpm")
    raw_meter = first_meter.get("numBeats")
    bpm_hint = raw_bpm if is_number(raw_bpm) and raw_bpm > 0 else None
    meter_hint = raw_meter if isinstance(raw_meter, int) and raw_meter in (3, 4) else None
    raw_start = youtube.get("syncStart")
    raw_end = youtube.get("syncEnd")
    raw_sync_valid = (
        is_number(raw_start)
        and is_number(raw_end)
        and raw_start >= 0
        and raw_end > raw_start
    )
    return {
        "task_id": record["id"],
        "audio_file": audio_path.name,
        "audio_stem": audio_path.stem,
        "song": record.get("song"),
        "hooktheory_id": record.get("ID"),
        "metadata_source_line_numbers": [line_number],
        "metadata_source_line_sha256": [line_hash],
        "metadata_duplicate_count": 1,
        "metadata_driver_signature_sha256": driver_signature(record)[0],
        "raw_sync_start": raw_start,
        "raw_sync_end": raw_end,
        "sync_is_real_times_field_present": "isRealTimes" in youtube,
        "sync_is_real_times": youtube.get("isRealTimes"),
        "sync_mode": youtube.get("syncMode"),
        "raw_bpm_hint": raw_bpm,
        "bpm_hint": bpm_hint,
        "bpm_hint_source": (
            "unprocessed_hooktheory.jsonl:jsonData.tempos[0].bpm"
            if bpm_hint is not None
            else None
        ),
        "raw_meter_hint": raw_meter,
        "meter_hint": meter_hint,
        "meter_hint_source": (
            "unprocessed_hooktheory.jsonl:jsonData.meters[0].numBeats"
            if meter_hint is not None
            else None
        ),
        "raw_sync_valid": raw_sync_valid,
        "metadata_record": driver_signature(record)[1],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--audio-dir", type=Path, required=True)
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    args = parser.parse_args()

    audio_paths = sorted(
        [path for path in args.audio_dir.iterdir() if path.is_file()],
        key=lambda path: path.name,
    )
    audio_by_stem = {path.stem: path for path in audio_paths}
    if len(audio_by_stem) != len(audio_paths):
        raise RuntimeError("audio directory contains duplicate stems")

    records = {}
    source_refs = {}
    signatures = {}
    counts = Counter()
    with args.metadata.open("r", encoding="utf-8") as handle:
        for line_number, raw_line in enumerate(handle, 1):
            if not raw_line.strip():
                continue
            counts["metadata_lines"] += 1
            record = json.loads(raw_line)
            task_id = record.get("id")
            if task_id not in audio_by_stem:
                continue
            line_hash = sha256_bytes(raw_line.rstrip("\n").encode("utf-8"))
            signature_hash, _ = driver_signature(record)
            counts["metadata_audio_matches"] += 1
            source_refs.setdefault(task_id, []).append(
                {"line_number": line_number, "line_sha256": line_hash}
            )
            signatures.setdefault(task_id, set()).add(signature_hash)
            if task_id not in records:
                records[task_id] = make_task(
                    record, audio_by_stem[task_id], line_number, line_hash
                )

    args.tasks.parent.mkdir(parents=True, exist_ok=True)
    args.audit.parent.mkdir(parents=True, exist_ok=True)
    missing_metadata = []
    conflicts = []
    task_count = 0
    valid_sync_count = 0
    with args.tasks.open("w", encoding="utf-8") as output:
        for task_id in sorted(audio_by_stem):
            task = records.get(task_id)
            if task is None:
                missing_metadata.append(task_id)
                task = {
                    "task_id": task_id,
                    "audio_file": audio_by_stem[task_id].name,
                    "audio_stem": audio_by_stem[task_id].stem,
                    "metadata_source_line_numbers": [],
                    "metadata_source_line_sha256": [],
                    "metadata_duplicate_count": 0,
                    "metadata_driver_signature_sha256": None,
                    "raw_sync_start": None,
                    "raw_sync_end": None,
                    "sync_is_real_times_field_present": False,
                    "sync_is_real_times": None,
                    "sync_mode": None,
                    "raw_bpm_hint": None,
                    "bpm_hint": None,
                    "bpm_hint_source": None,
                    "raw_meter_hint": None,
                    "meter_hint": None,
                    "meter_hint_source": None,
                    "raw_sync_valid": False,
                }
            task["metadata_source_line_numbers"] = [
                ref["line_number"] for ref in source_refs.get(task_id, [])
            ]
            task["metadata_source_line_sha256"] = [
                ref["line_sha256"] for ref in source_refs.get(task_id, [])
            ]
            task["metadata_duplicate_count"] = len(
                source_refs.get(task_id, [])
            )
            task["metadata_conflict"] = len(signatures.get(task_id, set())) > 1
            if task["metadata_conflict"]:
                conflicts.append(task_id)
            if task.get("raw_sync_valid"):
                valid_sync_count += 1
            output.write(
                json.dumps(task, ensure_ascii=False, sort_keys=True)
                + "\n"
            )
            task_count += 1

    audit = {
        "metadata_path": str(args.metadata),
        "metadata_sha256": sha256_file(args.metadata),
        "audio_dir": str(args.audio_dir),
        "audio_file_count": len(audio_paths),
        "metadata_line_count": counts["metadata_lines"],
        "metadata_audio_match_count": counts["metadata_audio_matches"],
        "unique_task_count": task_count,
        "valid_raw_sync_count": valid_sync_count,
        "missing_metadata_count": len(missing_metadata),
        "metadata_conflict_count": len(conflicts),
        "missing_metadata_ids": missing_metadata,
        "metadata_conflict_ids": conflicts,
        "deduplication": "first source row drives values; all matching source refs are recorded",
        "source_sync_rule": (
            "if isRealTimes is absent or false, raw sync values are fractions "
            "of full-audio duration; otherwise they are seconds"
        ),
    }
    args.audit.write_text(
        json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(audit, ensure_ascii=False, sort_keys=True))
    if missing_metadata or conflicts:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
