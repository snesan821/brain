#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export HOME="$PWD/build/gb-home" TMPDIR="$PWD/build/tmp"
mkdir -p "$HOME" "$TMPDIR"
pin=3ea8190929d1f83f6acae76b472099d510378aeb
if [[ ! -d build/gbrain ]]; then
    git init -q build/gbrain
    git -C build/gbrain fetch --depth=1 https://github.com/garrytan/gbrain.git "$pin"
    git -C build/gbrain checkout --detach -q "$pin"
fi
test "$(git -C build/gbrain rev-parse HEAD)" = "$pin"
if [[ ! -x "$HOME/package/bin/bun" ]]; then
    curl -fsSL https://registry.npmjs.org/@oven/bun-linux-x64/-/bun-linux-x64-1.4.4.tgz |
        tar -xzC "$HOME" package/bin/bun
fi
cd build/gbrain
"$HOME/package/bin/bun" install --production --ignore-scripts --frozen-lockfile
