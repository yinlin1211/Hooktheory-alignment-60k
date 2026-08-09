#!/usr/bin/env python3
"""Build the fixed 10-song beat visualization package."""

import base64
import copy
import html
import json
import subprocess
from pathlib import Path


PACKAGE_DIR = Path(__file__).resolve().parent
OUTPUT_ROOT = PACKAGE_DIR.parent
RUN_DIR = OUTPUT_ROOT / "runs" / "canonical_full_20260806"
RESULTS_PATH = RUN_DIR / "results.jsonl"
SAMPLE_RATE = 44100

SELECTED_TASK_IDS = [
    "'39_AQodlrjYoDl",
    " Dicke Titten Kartoffelsalat_nZgWOyKrgry",
    "'70 They're Killing Children Over There_yvmrrLyJmOW",
    "'74-'75__Ngb_OMYxQA",
    "'81_eWxLLArMxaK",
    "10von10_AQodeyyqmDl",
    "1901_nZgWrAXwmry",
    "(Keep Feeling) Fascination_zngRGOYDxJj",
    "(Gimme Some of That) Ol' Atonal Music_ROmNeQp_oNw",
    "12 Days of Christmas_NlamkDKegDM",
]


def read_selected_rows():
    requested = set(SELECTED_TASK_IDS)
    rows = {}
    with RESULTS_PATH.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            task_id = row.get("task_id")
            if task_id in requested:
                if task_id in rows:
                    raise ValueError(f"duplicate result row for {task_id!r}")
                rows[task_id] = row

    missing = requested.difference(rows)
    if missing:
        raise ValueError(f"missing selected rows: {sorted(missing)!r}")
    return [rows[task_id] for task_id in SELECTED_TASK_IDS]


def point_lines(beats, sample_key):
    lines = []
    for index, beat in enumerate(beats, start=1):
        frame = int(beat[sample_key])
        position = int(beat["position_in_bar"])
        label = f"{position} ({'downbeat' if beat['is_downbeat'] else 'beat'})"
        lines.append(
            '      <point frame="{}" label="{}" />'.format(
                frame, html.escape(label, quote=True)
            )
        )
    return lines


def svl_text(title, beats, sample_key, end_frame):
    escaped_title = html.escape(title, quote=True)
    downbeats = [beat for beat in beats if beat["is_downbeat"]]
    regular_beats = [beat for beat in beats if not beat["is_downbeat"]]
    lines = [
        "<?xml version='1.0' encoding='UTF-8'?>",
        "<!DOCTYPE sonic-visualiser>",
        "<sv>",
        "  <data>",
        (
            '    <model id="1" name="Beats" sampleRate="{}" start="0" '
            'end="{}" type="sparse" dimensions="1" resolution="1" '
            'notifyOnAdd="true" dataset="0" />'
        ).format(SAMPLE_RATE, end_frame),
        '    <dataset id="0" dimensions="1">',
        *point_lines(regular_beats, sample_key),
        "    </dataset>",
        (
            '    <model id="3" name="Downbeats" sampleRate="{}" start="0" '
            'end="{}" type="sparse" dimensions="1" resolution="1" '
            'notifyOnAdd="true" dataset="2" />'
        ).format(SAMPLE_RATE, end_frame),
        '    <dataset id="2" dimensions="1">',
        *point_lines(downbeats, sample_key),
        "    </dataset>",
        "  </data>",
        "  <display>",
        (
            '    <layer id="4" type="timeinstants" name="{} - Beats" model="1" '
            'plotStyle="0" colourName="Cyan" colour="#42d6c5" '
            'darkBackground="true" />'
        ).format(escaped_title),
        (
            '    <layer id="5" type="timeinstants" name="{} - Downbeats" '
            'model="3" plotStyle="0" colourName="Orange" colour="#ffad66" '
            'darkBackground="true" />'
        ).format(escaped_title),
        "  </display>",
        "</sv>",
        "",
    ]
    return "\n".join(lines)


def source_summary(row):
    stream = (row.get("source_streams") or [{}])[0]
    return {
        "codec": stream.get("codec_name", "unknown"),
        "sample_rate": int(stream["sample_rate"]) if stream.get("sample_rate") else None,
        "channels": stream.get("channels"),
    }


def browser_path(path):
    return "../runs/canonical_full_20260806/" + path


def data_url(path, media_type):
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{media_type};base64,{encoded}"


def write_standalone(payload):
    embedded = copy.deepcopy(payload)
    for clip in embedded["clips"]:
        clip["modes"] = {"final": clip["modes"]["final"]}
        clip.pop("context_clamped", None)
        clip.pop("final_window_in_context", None)
        for mode in clip["modes"].values():
            audio_path = (PACKAGE_DIR / mode["audio"]).resolve()
            spectrum_path = PACKAGE_DIR / mode["spectrum"]
            svl_path = PACKAGE_DIR / mode["svl"]
            mode["audio"] = data_url(audio_path, "audio/wav")
            mode["spectrum"] = data_url(spectrum_path, "image/png")
            mode["svl"] = data_url(svl_path, "application/xml")

    document = (PACKAGE_DIR / "index.html").read_text(encoding="utf-8")
    styles = (PACKAGE_DIR / "styles.css").read_text(encoding="utf-8")
    script = (PACKAGE_DIR / "app.js").read_text(encoding="utf-8")
    embedded_json = json.dumps(embedded, ensure_ascii=False).replace("</", "<\\/")
    document = document.replace(
        '<link rel="stylesheet" href="styles.css">',
        f"<style>\n{styles}\n</style>",
    )
    document = document.replace(
        "<h1>Inspect the crop.<br><em>Hear the context.</em></h1>",
        "<h1>Inspect the crop.<br><em>See every beat.</em></h1>",
    )
    document = document.replace(
        """        Ten canonical examples. Switch between the final sync crop and the
        madmom detection context, including the available audio before and
        after the sync interval.""",
        """        Ten canonical final crops with their detected beats and downbeats.
        Every marker uses the exact 44.1 kHz sample position recorded by the
        reproducible cropping run.""",
    )
    document = document.replace(
        """          <button class="mode-button active" data-mode="final">Final crop</button>
          <button class="mode-button" data-mode="context">2s context</button>
          <span id="context-note" class="context-note"></span>""",
        """          <button class="mode-button active" data-mode="final">Final crop</button>
          <span id="context-note" class="context-note"></span>""",
    )
    document = document.replace(
        '            <span><i class="legend-mark window"></i>final sync window</span>\n',
        "",
    )
    document = document.replace(
        """          Context mode shows every beat detected in the available extended
          window. The brighter center region is the final sync-defined crop;
          shaded audio is context only. If the source begins or ends too close
          to the sync interval, that side is clamped to the maximum available
          source audio.""",
        """          This standalone file contains only the final sync-defined crops.
          Cyan markers are beats, orange markers are downbeats, and all marker
          positions come directly from the canonical per-sample result data.""",
    )
    document = document.replace(
        '<script src="app.js"></script>',
        (
            "<script>\n"
            f"window.EMBEDDED_CLIPS = {embedded_json};\n"
            "</script>\n"
            f"<script>\n{script}\n</script>"
        ),
    )
    output_path = PACKAGE_DIR / "viz.html"
    output_path.write_text(document, encoding="utf-8")
    return output_path


def write_spectrogram(audio_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(audio_path),
            "-lavfi",
            (
                "showspectrumpic=s=1600x512:legend=disabled:color=fiery:"
                "scale=log:fscale=log:gain=2:drange=92"
            ),
            "-frames:v",
            "1",
            str(output_path),
        ],
        check=True,
    )


def build_clip(index, row):
    if row.get("status") != "ok":
        raise ValueError(f"selected row is not successful: {row['task_id']!r}")

    final_audio = RUN_DIR / row["output_audio_path"]
    context_audio = RUN_DIR / row["context_audio"]["path"]
    for audio_path in (final_audio, context_audio):
        if not audio_path.is_file():
            raise FileNotFoundError(audio_path)

    stem = Path(row["audio_file"]).stem
    final_svl_name = f"{stem}_final.svl"
    context_svl_name = f"{stem}_context.svl"
    final_spectrum_name = f"{stem}_final.png"
    context_spectrum_name = f"{stem}_context.png"
    final_beats = row["final_beats"]
    context_beats = row["context_beats"]
    final_samples = int(row["crop_samples"])
    context_samples = int(row["context_audio"]["actual_samples"])

    (PACKAGE_DIR / "svl" / final_svl_name).write_text(
        svl_text(row["song"], final_beats, "cropped_sample_44100", final_samples),
        encoding="utf-8",
    )
    (PACKAGE_DIR / "svl" / context_svl_name).write_text(
        svl_text(
            row["song"],
            context_beats,
            "detector_relative_sample_44100",
            context_samples,
        ),
        encoding="utf-8",
    )
    write_spectrogram(
        final_audio, PACKAGE_DIR / "spectrogram" / final_spectrum_name
    )
    write_spectrogram(
        context_audio, PACKAGE_DIR / "spectrogram" / context_spectrum_name
    )

    return {
        "index": index,
        "task_id": row["task_id"],
        "song": row["song"].strip() or row["song"],
        "hooktheory_id": row.get("hooktheory_id"),
        "bpm": row.get("bpm_hint"),
        "meter": row.get("meter_hint"),
        "sample_rate": SAMPLE_RATE,
        "padding_seconds": row.get("padding_seconds"),
        "source": source_summary(row),
        "context_clamped": {
            "start": bool(row.get("detection_context_start_clamped")),
            "end": bool(row.get("detection_context_end_clamped")),
        },
        "final_window_in_context": {
            "start_sample": int(row["final_start_index_in_context"]),
            "end_sample": int(row["final_end_index_in_context"]),
        },
        "modes": {
            "final": {
                "label": "Final crop",
                "audio": browser_path(row["output_audio_path"]),
                "svl": "svl/" + final_svl_name,
                "spectrum": "spectrogram/" + final_spectrum_name,
                "samples": final_samples,
                "beats": [
                    {
                        "sample": int(beat["cropped_sample_44100"]),
                        "position": int(beat["position_in_bar"]),
                        "downbeat": bool(beat["is_downbeat"]),
                    }
                    for beat in final_beats
                ],
            },
            "context": {
                "label": "Detection context",
                "audio": browser_path(row["context_audio"]["path"]),
                "svl": "svl/" + context_svl_name,
                "spectrum": "spectrogram/" + context_spectrum_name,
                "samples": context_samples,
                "beats": [
                    {
                        "sample": int(beat["detector_relative_sample_44100"]),
                        "position": int(beat["position_in_bar"]),
                        "downbeat": bool(beat["is_downbeat"]),
                    }
                    for beat in context_beats
                ],
            },
        },
    }


def main():
    (PACKAGE_DIR / "data").mkdir(parents=True, exist_ok=True)
    (PACKAGE_DIR / "svl").mkdir(parents=True, exist_ok=True)
    (PACKAGE_DIR / "spectrogram").mkdir(parents=True, exist_ok=True)
    clips = [
        build_clip(index, row)
        for index, row in enumerate(read_selected_rows(), start=1)
    ]
    payload = {
        "generated_from": str(RESULTS_PATH),
        "run": "canonical_full_20260806",
        "sample_rate": SAMPLE_RATE,
        "clips": clips,
    }
    output_path = PACKAGE_DIR / "data" / "clips.json"
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    standalone_path = write_standalone(payload)
    print(f"wrote {output_path}")
    print(f"wrote {standalone_path}")
    print(
        "clips={} svl={} spectrograms={}".format(
            len(clips),
            len(list((PACKAGE_DIR / "svl").glob("*.svl"))),
            len(list((PACKAGE_DIR / "spectrogram").glob("*.png"))),
        )
    )


if __name__ == "__main__":
    main()
