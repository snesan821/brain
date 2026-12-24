#!/usr/bin/env bash
# Keep a blind set unreadable until its scored run. seal.sh close|open SET
set -euo pipefail
umask 077
cd "$(dirname "$0")/build"
key=blind.key
[[ -f $key ]] || head -c 32 /dev/urandom | base64 > "$key"
case $1 in
close) tar cf - "$2" | openssl enc -aes-256-ctr -pbkdf2 -pass "file:$key" -out "$2.sealed" && rm -rf "$2" && sha256sum "$2.sealed" ;;
open) openssl enc -d -aes-256-ctr -pbkdf2 -pass "file:$key" -in "$2.sealed" | tar xf - ;;
esac
