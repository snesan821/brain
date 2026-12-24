#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"
export TMPDIR="$PWD/build/tmp" UV_CACHE_DIR="$PWD/build/uv" XDG_CACHE_HOME="$PWD/build/memory/cache"
mkdir -p "$TMPDIR"
pin=81cb6f8405b40a9e76089cef650806a80af06ea2
if [[ ! -d build/upstream ]]; then
    git init -q build/upstream
    git -C build/upstream fetch --depth=1 https://github.com/mem0ai/dolphinbench.git "$pin"
    git -C build/upstream checkout -q --detach "$pin"
    git -C build/upstream sparse-checkout set --no-cone '/*' '!/website/'
fi
if [[ ! -x build/env312/bin/python ]]; then
    uv venv --python 3.12 build/env312
fi
uv pip install --python build/env312/bin/python -r build/upstream/requirements.txt \
    numpy onnxruntime huggingface-hub 'tokenizers>=0.22,<1'
exec build/env312/bin/python run.py "$@"
