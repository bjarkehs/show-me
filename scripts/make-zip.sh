#!/usr/bin/env bash
# Build a zip of show-me to give to someone else. It holds committed files only, so no caches, local settings or
# uncommitted edits.
#
# Usage: scripts/make-zip.sh [OUTPUT.zip] [GIT-REF]     (default: ~/Desktop/show-me.zip, main)
set -euo pipefail

SHOW_ME_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$HOME/Desktop/show-me.zip}"
REF="${2:-main}"

# An unpacked zip has no history of its own, and may sit inside some other repository.
PREFIX="$(git -C "$SHOW_ME_ROOT" rev-parse --show-prefix 2>/dev/null)" && [ -z "$PREFIX" ] ||
  { echo "ERROR=$SHOW_ME_ROOT is not a git checkout of show-me; pass on the zip it came from instead." >&2; exit 1; }
COMMIT="$(git -C "$SHOW_ME_ROOT" rev-parse --short --verify --quiet "$REF^{commit}")" ||
  { echo "ERROR=no branch or commit named $REF" >&2; exit 1; }

mkdir -p "$(dirname "$OUT")"
git -C "$SHOW_ME_ROOT" archive --format=zip --prefix=show-me/ "$COMMIT" > "$OUT"
echo "ZIP=$OUT"
echo "COMMIT=$(git -C "$SHOW_ME_ROOT" log -1 --format='%h %s' "$COMMIT")"
