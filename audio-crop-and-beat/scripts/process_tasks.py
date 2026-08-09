#!/usr/bin/env python3
"""Run sync-bounded crop and context beat detection inside SheetSage Docker."""

from __future__ import print_function

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import traceback
import wave
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from scipy.io.wavfile import write as wavwrite

OUTPUT_SR = 44100
PADDING_SECONDS = 2.0
NATIVE_DETECTOR_HZ = 100


class CanonicalContextTooShort(Exception):
    def __init__(self, actual_samples, required_samples):
        self.actual_samples = actual_samples
        self.required_samples = required_samples
        super(CanonicalContextTooShort, self).__init__(
            "canonical context has {} samples but {} are required".format(
                actual_samples, required_samples
            )
        )


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def round_sample(seconds):
    # All times are non-negative after validation.
    return int(math.floor(seconds * OUTPUT_SR + 0.5))


def sha256_file(path, chunk_size=1024 * 1024):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()


def probe_source(path):
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=index,codec_name,sample_fmt,sample_rate,channels,channel_layout",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "ffprobe failed: {}".format(result.stderr.strip()[:1000])
        )
    data = json.loads(result.stdout)
    duration = float(data["format"]["duration"])
    streams = data.get("streams") or []
    audio_streams = [
        stream
        for stream in streams
        if stream.get("codec_name") not in (None, "mjpeg", "h264", "hevc")
    ]
    return duration, audio_streams


def parse_detector_output(stdout, context_start_sample):
    beats = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        fields = line.split()
        if len(fields) != 2:
            raise RuntimeError("unexpected detector output line: {}".format(line))
        relative_seconds = float(fields[0])
        detector_relative_sample = round_sample(relative_seconds)
        position_in_bar = int(fields[1])
        source_sample = context_start_sample + detector_relative_sample
        source_seconds = source_sample / float(OUTPUT_SR)
        beats.append(
            {
                "detector_relative_seconds": relative_seconds,
                "detector_relative_sample_44100": detector_relative_sample,
                "source_seconds": source_seconds,
                "source_sample_44100": source_sample,
                "position_in_bar": position_in_bar,
                "is_downbeat": position_in_bar == 1,
            }
        )
    return beats


def run_detector(audio, context_start_sample, bpm_hint, meter_hint):
    beats_per_bar = meter_hint if meter_hint in (3, 4) else [3, 4]
    command = [
        "DBNDownBeatTracker",
        "--beats_per_bar",
        ",".join(str(value) for value in beats_per_bar)
        if isinstance(beats_per_bar, list)
        else str(beats_per_bar),
    ]
    if bpm_hint is not None:
        min_bpm = bpm_hint * math.pow(2, -0.5)
        max_bpm = bpm_hint * math.pow(2, 0.5)
        command.extend(["--min_bpm", str(min_bpm), "--max_bpm", str(max_bpm)])
    with tempfile.NamedTemporaryFile(suffix=".wav") as temporary:
        wavwrite(temporary.name, OUTPUT_SR, audio)
        command.extend(["single", "-j", "1", temporary.name])
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )
    if result.returncode != 0:
        raise RuntimeError(
            "DBNDownBeatTracker failed: {}".format(result.stderr.strip()[:2000])
        )
    return (
        command,
        result.stdout,
        result.stderr,
        parse_detector_output(result.stdout, context_start_sample),
    )


def write_float_context(path, audio):
    temporary_path = path.parent / (
        "{}.part.{}.{}.wav".format(
            path.stem, os.getpid(), int(time.time() * 1000000)
        )
    )
    try:
        wavwrite(str(temporary_path), OUTPUT_SR, audio.astype(np.float32))
        os.replace(str(temporary_path), str(path))
    finally:
        try:
            if temporary_path.exists():
                temporary_path.unlink()
        except OSError:
            pass


def decode_canonical_context(
    source_path, context_start_sample, context_end_sample, context_path
):
    if context_start_sample < 0 or context_end_sample <= context_start_sample:
        raise ValueError("invalid canonical context sample interval")
    audio_filter = (
        "aresample={}:first_pts=0,"
        "atrim=start_sample={}:end_sample={},"
        "asetpts=PTS-STARTPTS"
    ).format(OUTPUT_SR, context_start_sample, context_end_sample)
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source_path),
        "-map",
        "0:a:0",
        "-vn",
        "-af",
        audio_filter,
        "-ac",
        "1",
        "-ar",
        str(OUTPUT_SR),
        "-c:a",
        "pcm_f32le",
        "-f",
        "f32le",
        "pipe:1",
    ]
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "canonical ffmpeg decode failed: {}".format(
                result.stderr.decode("utf-8", "replace").strip()[:2000]
            )
        )
    if len(result.stdout) % 4 != 0:
        raise RuntimeError("canonical float32 byte count is not divisible by 4")
    audio = np.frombuffer(result.stdout, dtype="<f4").copy()
    if not np.all(np.isfinite(audio)):
        raise RuntimeError("canonical context contains non-finite samples")
    context_path.parent.mkdir(parents=True, exist_ok=True)
    write_float_context(context_path, audio)
    raw_pcm = np.ascontiguousarray(audio).tobytes()
    context_info = {
        "sample_rate": OUTPUT_SR,
        "channels": 1,
        "dtype": "float32_le",
        "requested_start_sample_44100": context_start_sample,
        "requested_end_sample_44100": context_end_sample,
        "requested_samples": context_end_sample - context_start_sample,
        "actual_samples": int(audio.shape[0]),
        "raw_pcm_sha256": sha256_bytes(raw_pcm),
        "wav_sha256": sha256_file(context_path),
        "path": str(Path("context", context_path.name)),
    }
    return audio, command, context_info


def float_to_pcm16(audio):
    clipped = np.clip(audio.astype(np.float64), -1.0, 1.0)
    return np.clip(np.rint(clipped * 32768.0), -32768, 32767).astype("<i2")


def write_final_audio(context_audio, output_path, start_index, end_index):
    if start_index < 0 or end_index <= start_index:
        raise ValueError("invalid final crop indices")
    if end_index > context_audio.shape[0]:
        raise CanonicalContextTooShort(context_audio.shape[0], end_index)
    final_float = np.ascontiguousarray(context_audio[start_index:end_index])
    final_pcm16 = float_to_pcm16(final_float)
    temporary_path = output_path.parent / (
        "{}.part.{}.{}.wav".format(
            output_path.stem, os.getpid(), int(time.time() * 1000000)
        )
    )
    try:
        with wave.open(str(temporary_path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(OUTPUT_SR)
            handle.writeframes(final_pcm16.tobytes())
        os.replace(str(temporary_path), str(output_path))
    finally:
        try:
            if temporary_path.exists():
                temporary_path.unlink()
        except OSError:
            pass
    return {
        "sample_rate": OUTPUT_SR,
        "channels": 1,
        "sample_width_bytes": 2,
        "samples": int(final_pcm16.shape[0]),
        "float_slice_sha256": sha256_bytes(final_float.tobytes()),
        "pcm16_sha256": sha256_bytes(final_pcm16.tobytes()),
        "sha256": sha256_file(output_path),
    }


def make_base_result(task, source_path, started):
    return {
        "task_id": task["task_id"],
        "audio_file": task["audio_file"],
        "song": task.get("song"),
        "hooktheory_id": task.get("hooktheory_id"),
        "metadata_source_line_numbers": task.get(
            "metadata_source_line_numbers", []
        ),
        "metadata_source_line_sha256": task.get(
            "metadata_source_line_sha256", []
        ),
        "metadata_duplicate_count": task.get("metadata_duplicate_count", 0),
        "metadata_driver_signature_sha256": task.get(
            "metadata_driver_signature_sha256"
        ),
        "raw_sync_start": task.get("raw_sync_start"),
        "raw_sync_end": task.get("raw_sync_end"),
        "sync_is_real_times_field_present": task.get(
            "sync_is_real_times_field_present"
        ),
        "sync_is_real_times": task.get("sync_is_real_times"),
        "sync_mode": task.get("sync_mode"),
        "raw_bpm_hint": task.get("raw_bpm_hint"),
        "bpm_hint": task.get("bpm_hint"),
        "bpm_hint_source": task.get("bpm_hint_source"),
        "raw_meter_hint": task.get("raw_meter_hint"),
        "meter_hint": task.get("meter_hint"),
        "meter_hint_source": task.get("meter_hint_source"),
        "source_audio_path": task["audio_file"],
        "source_audio_root": "audio_full",
        "started_unix": started,
        "output_sample_rate": OUTPUT_SR,
        "output_channels": 1,
        "output_codec": "pcm_s16le",
        "padding_seconds": PADDING_SECONDS,
        "canonical_timeline": "ffmpeg 44100 Hz mono float32 from source PTS zero",
        "final_selection_rule": (
            "sync sample interval [start_sample_44100, end_sample_44100); "
            "context detector beats are filtered into this interval"
        ),
    }


def finish_result(result, started):
    result["finished_unix"] = time.time()
    result["elapsed_seconds"] = result["finished_unix"] - started
    return result


def process_one(task, audio_dir, output_audio_dir, output_context_dir):
    started = time.time()
    source_path = Path(audio_dir, task["audio_file"])
    output_path = Path(output_audio_dir, task["audio_file"])
    context_path = Path(output_context_dir, task["audio_file"])
    result = make_base_result(task, source_path, started)
    try:
        if not source_path.is_file():
            result["status"] = "source_missing"
            result["error"] = "source audio does not exist"
            return finish_result(result, started)
        if task.get("metadata_conflict"):
            result["status"] = "metadata_conflict"
            result["error"] = "duplicate metadata has conflicting driver values"
            return finish_result(result, started)
        if not task.get("raw_sync_valid"):
            result["status"] = "invalid_raw_sync"
            result["error"] = "syncStart/syncEnd missing or non-increasing"
            return finish_result(result, started)

        duration, audio_streams = probe_source(source_path)
        raw_start = task["raw_sync_start"]
        raw_end = task["raw_sync_end"]
        is_real_times = bool(task.get("sync_is_real_times"))
        if is_real_times:
            sync_start = float(raw_start)
            sync_end = float(raw_end)
        else:
            sync_start = float(raw_start) * duration
            sync_end = float(raw_end) * duration
        if not (0.0 <= sync_start < sync_end <= duration):
            result.update(
                {
                    "status": "sync_out_of_source_range",
                    "error": "resolved sync interval is outside source duration",
                    "source_duration_seconds": duration,
                    "resolved_sync_start_seconds": sync_start,
                    "resolved_sync_end_seconds": sync_end,
                }
            )
            return finish_result(result, started)

        start_sample = round_sample(sync_start)
        end_sample = round_sample(sync_end)
        padding_samples = round_sample(PADDING_SECONDS)
        context_start_sample = max(0, start_sample - padding_samples)
        context_end_sample = end_sample + padding_samples
        if context_end_sample <= context_start_sample:
            raise ValueError("empty canonical context interval")
        final_start_index = start_sample - context_start_sample
        final_end_index = end_sample - context_start_sample

        result.update(
            {
                "status": "processing",
                "source_duration_seconds": duration,
                "source_streams": audio_streams,
                "resolved_sync_start_seconds": sync_start,
                "resolved_sync_end_seconds": sync_end,
                "crop_start_sample_44100": start_sample,
                "crop_end_sample_44100": end_sample,
                "crop_samples": end_sample - start_sample,
                "detection_context_start_sample_44100": context_start_sample,
                "detection_context_end_sample_44100": context_end_sample,
                "detection_context_start_seconds": (
                    context_start_sample / float(OUTPUT_SR)
                ),
                "detection_context_end_seconds": (
                    context_end_sample / float(OUTPUT_SR)
                ),
                "detection_context_start_clamped": (
                    context_start_sample == 0
                    and start_sample < padding_samples
                ),
                "final_start_index_in_context": final_start_index,
                "final_end_index_in_context": final_end_index,
                "source_audio_sha256": sha256_file(source_path),
            }
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        context_path.parent.mkdir(parents=True, exist_ok=True)
        (
            context_audio,
            canonical_decode_command,
            context_info,
        ) = decode_canonical_context(
            source_path,
            context_start_sample,
            context_end_sample,
            context_path,
        )
        result["canonical_decode_command"] = canonical_decode_command
        result["context_audio"] = context_info
        result["detection_context_actual_end_sample_44100"] = (
            context_start_sample + context_info["actual_samples"]
        )
        result["detection_context_actual_end_seconds"] = (
            result["detection_context_actual_end_sample_44100"]
            / float(OUTPUT_SR)
        )
        result["detection_context_end_clamped"] = (
            context_info["actual_samples"] < context_info["requested_samples"]
        )
        output_info = write_final_audio(
            context_audio,
            output_path,
            final_start_index,
            final_end_index,
        )
        result["output_audio"] = output_info
        result["output_audio_path"] = str(
            Path("audio", task["audio_file"])
        )

        detector_error = None
        try:
            (
                detector_command,
                raw_stdout,
                raw_stderr,
                context_beats,
            ) = run_detector(
                context_audio,
                context_start_sample,
                task.get("bpm_hint"),
                task.get("meter_hint"),
            )
            result.update(
                {
                    "detector_status": "ok",
                    "detector_command": detector_command,
                    "detector_stderr": raw_stderr,
                    "detector_raw_stdout_sha256": sha256_bytes(
                        raw_stdout.encode("utf-8")
                    ),
                    "detector_native_resolution_ms": 10,
                    "context_beats": context_beats,
                }
            )
        except Exception as exc:
            detector_error = "{}: {}".format(type(exc).__name__, exc)
            result.update(
                {
                    "detector_status": "error",
                    "detector_error": detector_error,
                    "context_beats": [],
                }
            )

        final_beats = []
        for beat in result["context_beats"]:
            source_sample = beat["source_sample_44100"]
            if start_sample <= source_sample < end_sample:
                item = dict(beat)
                item["cropped_sample_44100"] = source_sample - start_sample
                item["cropped_seconds"] = (
                    item["cropped_sample_44100"] / float(OUTPUT_SR)
                )
                item["cropped_float_seconds"] = (
                    beat["source_seconds"] - sync_start
                )
                final_beats.append(item)
        result["final_beats"] = final_beats
        result["context_beat_count"] = len(result["context_beats"])
        result["final_beat_count"] = len(final_beats)

        if detector_error is None:
            result["status"] = "ok"
        else:
            result["status"] = "crop_ok_detector_error"
    except CanonicalContextTooShort as exc:
        result["status"] = "skipped_source_too_short"
        result["error"] = "{}: {}".format(type(exc).__name__, exc)
        result["actual_context_samples"] = exc.actual_samples
        result["required_context_samples_for_final"] = exc.required_samples
        result["source_shortfall_samples"] = (
            exc.required_samples - exc.actual_samples
        )
        result["source_shortfall_ms"] = (
            result["source_shortfall_samples"] * 1000.0 / OUTPUT_SR
        )
        result["detector_status"] = "not_run"
        result["context_beats"] = []
        result["final_beats"] = []
        result["context_beat_count"] = 0
        result["final_beat_count"] = 0
    except Exception as exc:
        result["status"] = "error"
        result["error"] = "{}: {}".format(type(exc).__name__, exc)
        result["traceback"] = traceback.format_exc(limit=12)
    return finish_result(result, started)


def load_tasks(path):
    tasks = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                tasks.append(json.loads(line))
    return tasks


def load_done(path):
    done = {}
    if not Path(path).exists():
        return done
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                task_id = record.get("task_id")
                terminal_statuses = {
                    "ok",
                    "crop_ok_detector_error",
                    "skipped_source_too_short",
                    "invalid_raw_sync",
                    "metadata_conflict",
                    "source_missing",
                    "sync_out_of_source_range",
                }
                if task_id and record.get("status") in terminal_statuses:
                    done[task_id] = {
                        "line_number": line_number,
                        "status": record.get("status"),
                    }
            except Exception:
                # A truncated final line is ignored and will be recomputed.
                continue
    return done


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--audio-dir", type=Path, required=True)
    parser.add_argument("--output-audio-dir", type=Path, required=True)
    parser.add_argument("--output-context-dir", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=80)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.workers < 1:
        raise ValueError("workers must be positive")

    tasks = load_tasks(args.tasks)
    done = load_done(args.results)
    pending = [task for task in tasks if task["task_id"] not in done]
    if args.limit is not None:
        pending = pending[: args.limit]
    total = len(tasks)
    print(
        "tasks={} done={} pending={} workers={}".format(
            total, len(done), len(pending), args.workers
        ),
        flush=True,
    )
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.output_audio_dir.mkdir(parents=True, exist_ok=True)
    args.output_context_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    completed = 0
    counts = {}
    with args.results.open("a", encoding="utf-8") as output:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(
                    process_one,
                    task,
                    str(args.audio_dir),
                    str(args.output_audio_dir),
                    str(args.output_context_dir),
                ): task["task_id"]
                for task in pending
            }
            for future in as_completed(futures):
                record = future.result()
                output.write(
                    json.dumps(record, ensure_ascii=False, sort_keys=True)
                    + "\n"
                )
                output.flush()
                completed += 1
                status = record.get("status", "unknown")
                counts[status] = counts.get(status, 0) + 1
                if completed % 100 == 0 or completed == len(futures):
                    print(
                        "completed={}/{} total_done={} status_counts={}".format(
                            completed,
                            len(futures),
                            len(done) + completed,
                            counts,
                        ),
                        flush=True,
                    )
    print(
        json.dumps(
            {
                "total_tasks": total,
                "existing_done": len(done),
                "processed_this_run": completed,
                "status_counts": counts,
                "elapsed_seconds": time.time() - started,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
