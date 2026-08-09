# Canonical Beat Visualization: 10 Clips

This package is a read-only inspection view for ten successful rows from:

`../runs/canonical_full_20260806/results.jsonl`

It does not run beat detection or audio cropping. The web page references the
canonical final and context WAV files directly.

## Contents

- `data/clips.json`: selected metadata, exact sample positions, and beat labels
- `svl/*_final.svl`: final-crop beats at 44.1 kHz
- `svl/*_context.svl`: all detection-context beats at 44.1 kHz
- `spectrogram/*.png`: deterministic FFmpeg spectrograms for browser display
- `index.html`, `styles.css`, `app.js`: browser viewer
- `build_viz.py`: deterministic metadata and SVL generator
- `viz.html`: fully standalone handoff file with the 10 final WAVs embedded

## Rebuild

```bash
python3 build_viz.py
```

## View

From `/mnt/ssd/lian/Hooktheory-all/裁剪输出`:

```bash
python3 -m http.server 8901 --bind 0.0.0.0
```

Open `/visualization_10/` through the forwarded port.
