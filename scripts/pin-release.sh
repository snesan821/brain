#!/bin/sh
# Pin the Claude Code plugin, the Codex plugin and brain setup to one commit:
#
#   scripts/pin-release.sh FULL_40_CHARACTER_COMMIT_SHA
#
# A commit cannot name its own SHA, so a release is two commits: the code, then a commit that
# runs this script with the code commit's SHA. uvx starts the server from its cache only when the
# source is a full commit SHA; a branch or tag makes it reach GitHub on every start.
# BRAIN_PIN_SKIP_VERIFY=1 skips the check that the SHA is a commit in this repository.
set -eu

sha=${1:-}
case $sha in
  '' | *[!0-9a-f]*)
    echo "usage: scripts/pin-release.sh FULL_40_CHARACTER_COMMIT_SHA (lowercase hex)" >&2
    exit 2 ;;
esac
if [ ${#sha} -ne 40 ]; then
  echo "pin-release: need the full 40-character commit SHA, got ${#sha} characters" >&2
  exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "${BRAIN_PIN_SKIP_VERIFY:-0}" != 1 ] && ! git -C "$root" cat-file -e "$sha^{commit}" 2>/dev/null; then
  echo "pin-release: $sha is not a commit in this repository" >&2
  exit 1
fi

repository='git\+https://github\.com/snesan821/brain'
release='^RELEASE = "[^"]*"$'
# Check every file before changing any, so a missing pin leaves all of them as they were.
for name in .claude-plugin/plugin.json mcp.json src/brain_cli/agents.py; do
  case $name in
    *.json) pattern=$repository ;;
    *) pattern=$release ;;
  esac
  if ! grep -Eq "$pattern" "$root/$name"; then
    echo "pin-release: found no pin to rewrite in $name" >&2
    exit 1
  fi
done

# Rewrite through a temporary file, then copy back so the file keeps its mode. The trap removes
# the temporary file when sed or the copy fails.
temporary=
trap 'rm -f -- "$temporary"' EXIT
trap 'exit 1' HUP INT TERM
rewrite() {
  temporary=$(mktemp "$root/$1.XXXXXX")
  sed -E "$2" "$root/$1" > "$temporary"
  cat "$temporary" > "$root/$1"
  rm -f -- "$temporary"
  temporary=
}

rewrite .claude-plugin/plugin.json 's#('"$repository"')(@[^"]*)?"#\1@'"$sha"'"#g'
rewrite mcp.json 's#('"$repository"')(@[^"]*)?"#\1@'"$sha"'"#g'
rewrite src/brain_cli/agents.py 's#^RELEASE = "[^"]*"$#RELEASE = "'"$sha"'"#'
echo "pinned to $sha"
