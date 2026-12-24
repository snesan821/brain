#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"
export TMPDIR="$PWD/build/tmp" UV_CACHE_DIR="$PWD/build/uv"
export PYTHONPATH="$PWD/../../src" XDG_CACHE_HOME="$PWD/build/memory/cache"
export HF_HUB_OFFLINE=1 TIKTOKEN_CACHE_DIR="$PWD/build/token-cache"
export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false LC_TIME=C
mkdir -p build/target "$TMPDIR"
bash gbrain.sh
uv pip install --python build/memory/venv/bin/python tiktoken==0.14.0
build/memory/venv/bin/python retrieval.py
