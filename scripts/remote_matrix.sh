#!/bin/sh
# Runs the EnvLens test suite and real-environment scenarios inside Linux containers
# (SRS §10.1 "Remote": dev containers / Codespaces / glibc + musl).
# Usage: sh scripts/remote_matrix.sh [image ...]
# The repository is mounted read-only and copied, so nothing is written back to it.
set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
IMAGES="${*:-debian:bookworm python:3.12-alpine}"
status=0
for image in $IMAGES; do
  echo "=== $image"
  if ! docker run --rm -v "$REPO:/repo:ro" "$image" sh -ec '
      if command -v apt-get >/dev/null; then
        apt-get update -qq >/dev/null && apt-get install -y -qq python3 python3-venv python3-pip >/dev/null
      elif command -v apk >/dev/null; then
        apk add --no-cache -q bash >/dev/null
      fi
      PY=$(command -v python3 || command -v python)
      mkdir /work && cp -r /repo/src /repo/tests /repo/scripts /repo/pyproject.toml /work/ && cd /work
      echo "python: $($PY --version)  libc: $(ldd --version 2>&1 | head -1)"
      $PY -m unittest discover -s tests -t . 2>&1 | tail -3
      $PY scripts/real_env_checks.py 2>&1 | grep -v "notice"
    '; then
    status=1
  fi
done
exit $status
