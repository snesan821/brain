#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 || ( "${2-}" == --headlines && $# -ne 3 ) ]]; then
    echo "Usage: $0 WORK_DIRECTORY [--headlines RUST_BINARY | BENCHMARK_OPTIONS]" >&2
    exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
directory="$(mkdir -p -- "$1" && cd -- "$1" && pwd -P)"
shift

export XDG_CACHE_HOME="$directory/cache"
export HF_HOME="$XDG_CACHE_HOME/huggingface"
export HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_TELEMETRY=1
export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export LC_TIME=C
export PYTHONPATH="$root/src"
if [[ ! -x "$directory/venv/bin/python" ]]; then
    uv --no-cache venv --python 3.12 "$directory/venv"
fi
uv --no-cache pip install --python "$directory/venv/bin/python" \
    fastembed==0.9.1 numpy==2.5.5 onnxruntime==1.32.0 huggingface-hub==1.33.0 tokenizers==0.23.3
runner=("$directory/venv/bin/python" "$root/bench/memory.py" "$directory" --fetch --split test)
if [[ "${1-}" != --headlines ]]; then
    exec "${runner[@]}" "$@"
fi

longmemeval=$("${runner[@]}" --benchmark longmemeval-s --rust-bin "$2" \
    --config bm25 --config rust-hybrid --config rust-rerank)
locomo=$("${runner[@]}" --benchmark locomo)
"$directory/venv/bin/python" - "$longmemeval" "$locomo" <<'PY'
import json
import sys

print(json.dumps(json.loads(sys.argv[1]) | json.loads(sys.argv[2]), indent=2, sort_keys=True))
PY
