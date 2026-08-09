#!/usr/bin/env python3
"""Package SheetSage beat predictions and refined references for Sonic Visualiser."""

import argparse
import html
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path


def audio_info(path):
    command = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=sample_rate",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    output = json.loads(subprocess.check_output(command, text=True))
    sample_rate = int(output["streams"][0]["sample_rate"])
    duration = float(output["format"]["duration"])
    return sample_rate, int(round(sample_rate * duration))


def svl_text(name, colour_name, colour, sample_rate, end_frame, beat_times):
    points = []
    for index, timestamp in enumerate(beat_times):
        frame = int(round(timestamp * sample_rate))
        points.append('      <point frame="{}" label="{}" />'.format(frame, index))
    escaped_name = html.escape(name, quote=True)
    return "\n".join(
        [
            "<?xml version='1.0' encoding='UTF-8'?>",
            "<!DOCTYPE sonic-visualiser>",
            "<sv>",
            "  <data>",
            '    <model id="1" name="{}" sampleRate="{}" start="0" end="{}" type="sparse" dimensions="1" resolution="1" notifyOnAdd="true" dataset="0" />'.format(
                escaped_name, sample_rate, end_frame
            ),
            '    <dataset id="0" dimensions="1">',
            *points,
            "    </dataset>",
            "  </data>",
            "  <display>",
            '    <layer id="2" type="timeinstants" name="{}" model="1" plotStyle="0" colourName="{}" colour="{}" darkBackground="false" />'.format(
                escaped_name, colour_name, colour
            ),
            "  </display>",
            "</sv>",
            "",
        ]
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--mae", type=Path, required=True)
    parser.add_argument("--audio-root", type=Path, required=True)
    parser.add_argument("--zip", dest="zip_path", type=Path, required=True)
    parser.add_argument("--archive-root", default="sheetsage_madmom_raw_prior_50")
    parser.add_argument(
        "--song-id",
        action="append",
        help="Restrict the package to this song ID; repeat for multiple songs.",
    )
    args = parser.parse_args()

    if args.zip_path.exists():
        raise FileExistsError(args.zip_path)
    tasks = {task["song_id"]: task for task in json.loads(args.tasks.read_text())}
    predictions = json.loads(args.predictions.read_text())["results"]
    if args.song_id:
        requested = set(args.song_id)
        missing = requested.difference(tasks)
        if missing:
            raise ValueError("unknown song IDs: {}".format(", ".join(sorted(missing))))
        tasks = {song_id: task for song_id, task in tasks.items() if song_id in requested}
        predictions = [row for row in predictions if row["song_id"] in requested]
    if not tasks or len(tasks) != len(predictions):
        raise ValueError("tasks and predictions must contain the same nonzero song IDs")
    if any(row["status"] != "ok" for row in predictions):
        raise ValueError("all predictions must succeed before packaging")

    args.zip_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sheetsage_svl_") as temporary:
        temporary = Path(temporary)
        svl_dir = temporary / "svl"
        svl_dir.mkdir()
        readme_lines = [
            "SheetSage madmom beat comparison package",
            "",
            "Load one MP3 from audio/ in Sonic Visualiser, then import either",
            "corresponding file from svl/. All timestamps are absolute positions",
            "in the included full audio, not clip-relative positions.",
            "",
            "*_refined.svl: OriginalSHEETSAGE refined reference beats (red)",
            "*_madmom_raw_prior.svl: SheetSage/madmom predicted beats (blue)",
            "",
        ]
        generated = []
        for row in sorted(predictions, key=lambda item: item["song_id"]):
            task = tasks[row["song_id"]]
            audio_path = args.audio_root / task["audio_file"]
            if not audio_path.is_file():
                raise FileNotFoundError(audio_path)
            sample_rate, end_frame = audio_info(audio_path)
            stem = Path(task["audio_file"]).stem
            refined_path = svl_dir / "{}_refined.svl".format(stem)
            predicted_path = svl_dir / "{}_madmom_raw_prior.svl".format(stem)
            refined_path.write_text(
                svl_text(
                    "Refined beats",
                    "Red",
                    "#ff0000",
                    sample_rate,
                    end_frame,
                    task["reference_times_seconds"],
                )
            )
            predicted_path.write_text(
                svl_text(
                    "Madmom beats (raw prior)",
                    "Blue",
                    "#0000ff",
                    sample_rate,
                    end_frame,
                    row["segment_times_seconds"],
                )
            )
            generated.extend((refined_path, predicted_path))
            readme_lines.append(
                "{}\taudio/{}\tsvl/{}_refined.svl\tsvl/{}_madmom_raw_prior.svl".format(
                    row["song_id"], Path(task["audio_file"]).name, stem, stem
                )
            )
        (temporary / "README.txt").write_text("\n".join(readme_lines) + "\n")
        shutil.copy2(args.tasks, temporary / "tasks.json")
        shutil.copy2(args.predictions, temporary / "predictions.json")
        shutil.copy2(args.mae, temporary / "mae.json")

        with zipfile.ZipFile(args.zip_path, "w", allowZip64=True) as archive:
            for path in generated:
                archive.write(
                    path,
                    "{}/svl/{}".format(args.archive_root, path.name),
                    compress_type=zipfile.ZIP_DEFLATED,
                )
            for filename in ("README.txt", "tasks.json", "predictions.json", "mae.json"):
                path = temporary / filename
                archive.write(
                    path,
                    "{}/{}".format(args.archive_root, filename),
                    compress_type=zipfile.ZIP_DEFLATED,
                )
            for task in sorted(tasks.values(), key=lambda item: item["song_id"]):
                audio_path = args.audio_root / task["audio_file"]
                archive.write(
                    audio_path,
                    "{}/audio/{}".format(args.archive_root, audio_path.name),
                    compress_type=zipfile.ZIP_STORED,
                )
    print(args.zip_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
