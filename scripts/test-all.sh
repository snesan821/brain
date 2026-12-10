#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PATH="$HOME/.cargo/bin:$PATH"
(cd "$root/rust" && cargo test)
cd "$root"
uv run --extra test --extra mcp pytest -q "$@"
