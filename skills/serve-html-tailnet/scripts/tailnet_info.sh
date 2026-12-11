#!/usr/bin/env bash
# Discover the Tailscale tailnet address + a free port for serving a static
# directory. Prints KEY=VALUE lines and ready-to-use URLs. Does NOT start a
# server — keep serving as a separate, harness-tracked background step so it
# can be stopped cleanly.
#
# Usage:  tailnet_info.sh [preferred_port]
set -euo pipefail

# Find the tailscale CLI (Homebrew on PATH, or the macOS app bundle).
TS_BIN="$(command -v tailscale || true)"
if [ -z "$TS_BIN" ] && [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
  TS_BIN=/Applications/Tailscale.app/Contents/MacOS/Tailscale
fi
if [ -z "$TS_BIN" ]; then
  echo "ERROR: tailscale CLI not found (install Tailscale, or it's not on PATH)" >&2
  exit 1
fi

# IPv4 in the CGNAT range (100.64.0.0/10). 2>/dev/null drops the harmless
# client/daemon version-skew warning; the grep isolates the address either way.
IP="$("$TS_BIN" ip -4 2>/dev/null | grep -m1 -E '^100\.' || true)"
if [ -z "$IP" ]; then
  echo "ERROR: no Tailscale IPv4 found — is the tailnet up? (try: tailscale status)" >&2
  exit 1
fi

# MagicDNS names from status JSON. Short name (HostName) usually resolves on the
# tailnet too, and is the nicest URL to hand a human.
SHORT=""; FULL=""
if read -r SHORT FULL < <("$TS_BIN" status --json 2>/dev/null | python3 -c '
import json, sys
try:
    s = json.load(sys.stdin).get("Self", {})
    full = (s.get("DNSName") or "").rstrip(".")
    short = s.get("HostName") or (full.split(".")[0] if full else "")
    print(short, full)
except Exception:
    print("", "")
'); then :; fi

# Pick a free port: start at the preferred one (default 8799), step up until
# nothing is already listening on it.
PORT="${1:-8799}"
is_free() { ! lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }
tries=0
while ! is_free "$PORT"; do
  PORT=$((PORT + 1)); tries=$((tries + 1))
  if [ "$tries" -ge 50 ]; then
    echo "ERROR: no free port found near ${1:-8799}" >&2; exit 1
  fi
done

echo "IP=$IP"
echo "PORT=$PORT"
[ -n "$SHORT" ] && echo "HOST=$SHORT"
[ -n "$FULL" ]  && echo "DNSNAME=$FULL"
echo "URL_IP=http://$IP:$PORT"
[ -n "$SHORT" ] && echo "URL_SHORT=http://$SHORT:$PORT"
[ -n "$FULL" ]  && echo "URL_FULL=http://$FULL:$PORT"
echo "SERVE_CMD=python3 -m http.server $PORT --bind $IP --directory <DIR>"
echo "STOP_CMD=lsof -nP -iTCP:$PORT -sTCP:LISTEN -t | xargs kill"
