#!/usr/bin/env bash
set -euo pipefail

ROOT="/mnt/ssd/lian/Hooktheory-all/裁剪输出"
RUN_DIR="${ROOT}/runs/canonical_full_20260806"
SCRIPT_DIR="${ROOT}/scripts"
METADATA="/home/eoin/scraper/hooktheory-scraper/data/unprocessed_hooktheory.jsonl"
AUDIO_DIR="/mnt/ssd/eoin/audio_full"
SHEETSAGE="/mnt/ssd/lian/Hooktheory-all/dhooge/sheetsage"
IMAGE="chrisdonahue/sheetsage:latest"
WORKERS="${WORKERS:-80}"
CONTAINER_NAME="canonical_full_20260806"

mkdir -p "${RUN_DIR}/audio" "${RUN_DIR}/context" "${RUN_DIR}/logs"
exec 9>"${RUN_DIR}/run.lock"
flock -n 9 || {
  echo "another run is already active: ${RUN_DIR}" >&2
  exit 1
}

TASKS="${RUN_DIR}/tasks.jsonl"
AUDIT="${RUN_DIR}/input_audit.json"
if [[ ! -s "${TASKS}" || ! -s "${AUDIT}" ]]; then
  python3 "${SCRIPT_DIR}/prepare_tasks.py" \
    --metadata "${METADATA}" \
    --audio-dir "${AUDIO_DIR}" \
    --tasks "${TASKS}" \
    --audit "${AUDIT}"
fi

IMAGE_ID="$(docker image inspect "${IMAGE}" --format '{{.Id}}')"
METADATA_SHA256="$(sha256sum "${METADATA}" | awk '{print $1}')"
CODE_SHA256="$(
  sha256sum \
    "${SHEETSAGE}/sheetsage/beat_track.py" \
    "${SHEETSAGE}/sheetsage/utils.py" \
    "${SCRIPT_DIR}/prepare_tasks.py" \
    "${SCRIPT_DIR}/process_tasks.py" \
  | sha256sum | awk '{print $1}'
)"
cat > "${RUN_DIR}/run_config.json" <<EOF
{
  "run_id": "canonical_full_20260806",
  "metadata": "${METADATA}",
  "metadata_sha256": "${METADATA_SHA256}",
  "audio_dir": "${AUDIO_DIR}",
  "output_dir": "${RUN_DIR}",
  "dhooge_sheetsage_dir": "${SHEETSAGE}",
  "docker_image": "${IMAGE}",
  "docker_image_id": "${IMAGE_ID}",
  "code_bundle_sha256": "${CODE_SHA256}",
  "workers": ${WORKERS},
  "gpu": false,
  "cpu_thread_env": {
    "SHEETSAGE_MADMOM_NUM_THREADS": "1",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMBA_NUM_THREADS": "1"
  },
  "padding_seconds": 2.0,
  "output_sample_rate": 44100,
  "output_channels": 1,
  "output_codec": "pcm_s16le",
  "final_boundary_rule": "syncStart/syncEnd converted to 44100 Hz integer samples",
  "final_beat_rule": "filter context beats by [crop_start_sample, crop_end_sample), then subtract crop_start_sample",
  "write_rule": "append one JSONL record and flush after every completed task"
}
EOF

CPUS="$(python3 - <<'PY'
import os
cpus=sorted(os.sched_getaffinity(0))[:80]
print(",".join(str(cpu) for cpu in cpus))
PY
)"

echo "Launching ${WORKERS} CPU workers on CPUs: ${CPUS}"
echo "Results: ${RUN_DIR}/results.jsonl"
echo "Log: ${RUN_DIR}/logs/full.log"

docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
CONTAINER_ID="$(docker run -d --name "${CONTAINER_NAME}" \
  --user "$(id -u):$(id -g)" \
  --cpuset-cpus "${CPUS}" \
  --ipc=host \
  -e SHEETSAGE_MADMOM_NUM_THREADS=1 \
  -e OMP_NUM_THREADS=1 \
  -e OPENBLAS_NUM_THREADS=1 \
  -e MKL_NUM_THREADS=1 \
  -e NUMBA_NUM_THREADS=1 \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -v "${SHEETSAGE}:/worktree:ro" \
  -v "${AUDIO_DIR}:/input:ro" \
  -v "${SCRIPT_DIR}:/job:ro" \
  -v "${RUN_DIR}:/output" \
  "${IMAGE}" \
  bash -lc \
  "PYTHONPATH=/worktree python3 /job/process_tasks.py \
    --tasks /output/tasks.jsonl \
    --audio-dir /input \
    --output-audio-dir /output/audio \
    --output-context-dir /output/context \
    --results /output/results.jsonl \
    --workers ${WORKERS} > /output/logs/full.log 2>&1")"
echo "Container: ${CONTAINER_NAME} (${CONTAINER_ID})"
