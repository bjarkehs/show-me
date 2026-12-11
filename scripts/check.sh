#!/usr/bin/env bash
set -euo pipefail

SHOW_ME_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v python3 >/dev/null || { echo "Python 3 is required." >&2; exit 1; }
command -v node >/dev/null || { echo "Node.js is required to check the page scripts." >&2; exit 1; }

for script in bin/htmlserve scripts/check.sh scripts/make-zip.sh \
  skills/serve-html-tailnet/scripts/htmlserve.sh \
  skills/serve-html-tailnet/scripts/tailnet_info.sh; do
  bash -n "$SHOW_ME_ROOT/$script"
done
node --check "$SHOW_ME_ROOT/skills/serve-html-tailnet/scripts/assets/comments.js"
node --check "$SHOW_ME_ROOT/skills/show-me/scripts/frames.mjs"
python3 "$SHOW_ME_ROOT/scripts/test_packaging.py" -v
python3 "$SHOW_ME_ROOT/scripts/test_frames.py" -v
python3 "$SHOW_ME_ROOT/scripts/test_show_me.py" -v
python3 "$SHOW_ME_ROOT/scripts/test_plugin.py" -v
cd "$SHOW_ME_ROOT/skills/serve-html-tailnet/scripts"
# Tests must never open the real comments database, whatever a test forgets to set up.
SERVED_HTML_STATE="$(mktemp -d)/state.db"
export SERVED_HTML_STATE
python3 -m unittest -v test_served_html_server.py test_served_html_comments.py test_served_html_search.py test_served_html_changes.py \
  test_served_html_skills.py
