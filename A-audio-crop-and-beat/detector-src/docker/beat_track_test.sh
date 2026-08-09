#!/usr/bin/env bash

set -euo pipefail

source env.sh

# beat_track_test.py only calls retrieve_asset("TEST_WAV").
docker exec -it ${DOCKER_NAME} python -m sheetsage.assets TEST_WAV
docker exec -it ${DOCKER_NAME} python -m unittest sheetsage.beat_track_test -v
