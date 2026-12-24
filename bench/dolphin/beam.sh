#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export TMPDIR="$PWD/build/tmp" UV_CACHE_DIR="$PWD/build/uv"
export PYTHONPATH="$PWD/../../src:$PWD/build/target/beam:$PWD/.." XDG_CACHE_HOME="$PWD/build/memory/cache"
export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false LC_TIME=C
mkdir -p build/target/beam "$TMPDIR"
uv pip install --python build/memory/venv/bin/python --target build/target/beam duckdb==2.0.1
build/memory/venv/bin/python "${@:-beam.py}"
