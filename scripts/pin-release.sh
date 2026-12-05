#!/bin/sh
# Pin the Claude Code plugin, the Codex plugin and brain setup to one commit:
#
#   scripts/pin-release.sh FULL_40_CHARACTER_COMMIT_SHA
#
# A commit cannot name its own SHA, so a release is two commits: the code, then a commit that
# runs this script with the code commit's SHA. uvx starts the server from its cache only when the
# source is a full commit SHA; a branch or tag makes it reach GitHub on every start.
# BRAIN_PIN_SKIP_VERIFY=1 skips the check that the SHA is a commit in this repository.
# All three files change, or none do.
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

# Write every new file beside its original first. The trap removes them if anything fails or a
# signal arrives before the last one is written.
plugin= servers= agents=
trap 'rm -f -- "$plugin" "$servers" "$agents"' EXIT
trap 'exit 1' HUP INT TERM
plugin=$(mktemp "$root/.claude-plugin/plugin.json.XXXXXX")
servers=$(mktemp "$root/mcp.json.XXXXXX")
agents=$(mktemp "$root/src/brain_cli/agents.py.XXXXXX")
stage() {
  cp -p -- "$root/$1" "$2"
  sed -E "$3" "$root/$1" > "$2"
}
stage .claude-plugin/plugin.json "$plugin" 's#('"$repository"')(@[^"]*)?"#\1@'"$sha"'"#g'
stage mcp.json "$servers" 's#('"$repository"')(@[^"]*)?"#\1@'"$sha"'"#g'
stage src/brain_cli/agents.py "$agents" 's#^RELEASE = "[^"]*"$#RELEASE = "'"$sha"'"#'

# All three are ready: ignore signals while the renames put them in place.
trap '' HUP INT TERM
mv -f -- "$plugin" "$root/.claude-plugin/plugin.json"
mv -f -- "$servers" "$root/mcp.json"
mv -f -- "$agents" "$root/src/brain_cli/agents.py"
echo "pinned to $sha"
