# Reproducible sync-bounded audio crop

This directory contains the new independent crop run. Original audio and
metadata are read-only inputs and are not overwritten.

The final audio boundary is always the Hooktheory `syncStart`/`syncEnd`
interval. The detector receives a context window expanded by 2 seconds on each
side, clamped to the source duration. Detector beats are stored in both source
time and crop-relative time. The context padding never enters the final WAV.

Outputs for the canonical full run are under:

```text
runs/canonical_full_20260806/
  tasks.jsonl
  input_audit.json
  run_config.json
  results.jsonl
  audio/
  context/
  logs/
```

Each completed task appends one JSON object to `results.jsonl` immediately and
flushes it. The processing command skips task IDs already present in the
results file, so an interrupted run can be resumed.

The processing image is `chrisdonahue/sheetsage:latest` without GPU exposure.
FFmpeg creates one canonical 44.1 kHz mono float32 context timeline per task.
Both the final PCM16 crop and `DBNDownBeatTracker` input come from that same
context, with one CPU thread per detector task.
