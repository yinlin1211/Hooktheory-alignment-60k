#!/usr/bin/env bash

source env.sh

docker rm --force ${DOCKER_NAME} 2>/dev/null || true
