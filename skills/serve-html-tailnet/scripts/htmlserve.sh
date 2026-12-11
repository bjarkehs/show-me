#!/usr/bin/env bash
# htmlserve.sh — control the shared ~/served-html web app (one server, every page).
#
# Usage:
#   htmlserve.sh ensure [SLUG] [--label T]   start the server, save a version, print URLs
#   htmlserve.sh url [SLUG]        print URLs for the index or for /files/SLUG/
#   htmlserve.sh status
#   htmlserve.sh stop              stop it (launchd will NOT restart it until `ensure`)
#   htmlserve.sh install           (re)install the launchd agent; stops any server of ours on the port first
#   htmlserve.sh tailnet [on|off]  show or change who can open pages: the user's tailnet, or this computer only
#   htmlserve.sh uninstall         stop it for good and remove its service; pages and comments stay
#   htmlserve.sh pair|devices|revoke ID          pair a browser so it can comment
#   htmlserve.sh pending|comments SLUG|wait SLUG|read SLUG [ID...]|reply SLUG ID TEXT|ack SLUG ID...
#                                  read and answer artifact-style comments
#   htmlserve.sh claim|brief|done|release SLUG   hand a page between agents
#   htmlserve.sh archive|unarchive SLUG          take a finished page off Home's open list, or back
#   htmlserve.sh versions SLUG | label SLUG [N] TEXT   saved versions of a page
#   htmlserve.sh help              every comment and agent command in full
#
# Prints KEY=VALUE lines. Exit: 0 ok · 1 not running, or (ensure) up but not answering · 2 preflight failed ·
# 3 wait timed out. ensure starts the server only when nothing listens on the port; it never restarts one, even one
# that does not answer. On the tailnet, a Tailscale that does not work is exit 2: the page is live on this computer,
# but there is no link to hand over.
set -uo pipefail

PORT="${SERVED_HTML_PORT:-8799}"
ROOT="${SERVED_HTML_ROOT:-$HOME/served-html}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER="$HERE/served_html_server.py"
# An update gives a plugin a new folder and later deletes the old one, so from there the server runs out of a copy.
APP="$HOME/.local/share/show-me/app"
case "$HERE" in */cache/*/show-me/*/skills/serve-html-tailnet/scripts) IN_PLUGIN=1 SERVER="$APP/served_html_server.py" ;; *) IN_PLUGIN="" ;; esac
SERVICE_LABEL="local.served-html"
PLIST="$HOME/Library/LaunchAgents/$SERVICE_LABEL.plist"
LOG="$HOME/.cache/served-html.log"
HTTPS_PATH="/html"
# Homebrew's versionless keg path survives Python upgrades, which would strand a plist pointing at a
# versioned binary; macOS's own python3 is the last resort.
PY=/opt/homebrew/opt/python@3/libexec/bin/python3
[ -x "$PY" ] || PY="$(command -v python3 || echo /usr/bin/python3)"

# The server an existing service runs, where that is a checkout's.
checkouts() {
  "$PY" -c '
import os, plistlib, sys
try: server = plistlib.load(open(sys.argv[1], "rb"))["ProgramArguments"][1]
except Exception: sys.exit()
if server != sys.argv[2] and os.path.isfile(server): print(server)
' "$PLIST" "$APP/served_html_server.py"
}

# The CLI's global options may come before or after the command. Find the command word and slug,
# and keep --as so ensure can record who published the page.
CMD="" SLUG="" AS=() VERSION_LABEL=() STATE="" want=""
for arg in "$@"; do
  if [ -n "$want" ]; then
    case "$want" in --as) AS=(--as "$arg") ;; --label) VERSION_LABEL=(--label "$arg") ;; *) STATE=1 ;; esac
    want=""; continue
  fi
  case "$arg" in
    --) break ;;
    --as|--state|--label) want="$arg" ;;
    --as=*) AS=("$arg") ;;
    --label=*) VERSION_LABEL=("$arg") ;;
    --state=*) STATE=1 ;;
    --json) ;;
    *) if [ -z "$CMD" ]; then CMD="$arg"; elif [ -z "$SLUG" ]; then SLUG="$arg"; fi ;;
  esac
done
# Only install takes a checkout's service over; a plugin otherwise just uses it.
if [ -n "$IN_PLUGIN" ] && [ "$CMD" != install ]; then
  found="$(checkouts)"
  [ -z "$found" ] || IN_PLUGIN="" SERVER="$found"
fi
[ -n "$want" ] && { echo "ERROR=$want needs a value"; exit 2; }
# A bare option must never fall through to starting the server.
[ -z "$CMD" ] && [ $# -gt 0 ] && { sed -n '2,18p' "$0"; exit 2; }

case "$CMD" in
  # Comment and pairing commands work without Tailscale; they only touch local state.
  pair|devices|revoke|pending|comments|wait|read|reply|ack|claim|release|done|archive|unarchive|brief|record|versions|label) exec "$PY" "$HERE/served_html_cli.py" "$@" ;;
  help) exec "$PY" "$HERE/served_html_cli.py" --help ;;
esac
# The server keeps its own state file, so a per-call --state would split the record from comments.
[ -n "$STATE" ] && { echo "ERROR=--state only applies to comment and agent commands"; exit 2; }

command -v curl >/dev/null || { echo "ERROR=curl is needed to check on the server"; exit 2; }

# Runs a command for at most $1 seconds (exit 124 after that): tailscale hangs when its service is stuck, and while it
# waits for an approval in the admin console.
limited() {
  "$PY" -c '
import subprocess, sys
try: sys.exit(subprocess.run(sys.argv[2:], stdin=subprocess.DEVNULL, timeout=float(sys.argv[1])).returncode)
except subprocess.TimeoutExpired: sys.exit(124)
except OSError: sys.exit(127)' "$@"
}

# No fault in Tailscale keeps a page from this computer: NO_TAILNET says why there is no link for other devices.
TS=() IP="" FULL="" NO_TAILNET=""
TS_SOCKET=/var/run/tailscaled.socket
find_tailnet() {
  local bin
  bin="$(command -v tailscale)" || bin=/Applications/Tailscale.app/Contents/MacOS/Tailscale
  [ -x "$bin" ] || { NO_TAILNET="Tailscale is not installed"; return; }
  TS=("$bin")
  # An app that was removed can leave files that make the command look in the wrong place; naming the socket helps.
  while :; do
    IP="$(limited 5 "${TS[@]}" ip -4 2>/dev/null | grep -m1 -E '^100\.')"
    [ -n "$IP" ] && break
    [ "${#TS[@]}" = 1 ] && [ -S "$TS_SOCKET" ] || { NO_TAILNET="Tailscale is not connected (see: tailscale status)"; return; }
    TS+=(--socket "$TS_SOCKET")
  done
  FULL="$(limited 5 "${TS[@]}" status --json 2>/dev/null | "$PY" -c '
import json,sys
try: print((json.load(sys.stdin)["Self"]["DNSName"] or "").rstrip("."))
except Exception: pass')"
  [ -n "$FULL" ] || NO_TAILNET="Tailscale gives this machine no name; turn on MagicDNS in its admin console"
}

listeners() { lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null; }
listening() { listeners | head -1; }

# The server is up when its own API answers. lsof can't see other processes inside an agent's sandbox, so it only
# names the pid. Proxy settings are ignored: the question is about this machine's port. Prints the HTTP status,
# 200 only for this server's answer, 000 when nothing answered.
health() {
  local out code
  out="$(curl -q --noproxy '*' --silent --max-time "${1:-5}" --write-out '\n%{http_code}' \
    "http://127.0.0.1:$PORT$HTTPS_PATH/api/me" 2>/dev/null)"
  code="${out##*$'\n'}"
  [ "$code" = 200 ] && ! printf '%s' "$out" | grep -q '"paired"' && code="200, not this server"
  echo "${code:-000}"
}

# Why nothing answered. curl fails the same way for a free port and a blocked one, but the errno differs:
# refused = nothing listens, so starting is safe; blocked = a sandbox denied the connection; open = something
# listens and did not answer. The tailnet address counts too, once it answers: an old server may listen only there
# ("open tailnet"). Nothing else about it matters, since it can be out of reach while this computer is fine.
port_state() {
  "$PY" -c '
import socket, sys
port = int(sys.argv[1])
def state(host):
    with socket.socket() as s:
        s.settimeout(3)
        try: s.connect((host, port)); return "open"
        except ConnectionRefusedError: return "refused"
        except PermissionError: return "blocked"
        except socket.timeout: return "open"
        except OSError as e: return "error %s" % e
def answers(host):
    try: socket.create_connection((host, port), 1).close(); return True
    except OSError: return False
here = state("127.0.0.1")
print("open tailnet" if here == "refused" and any(map(answers, sys.argv[2:])) else here)
' "$PORT" ${IP:+"$IP"}
}

# Agents an earlier version installed for this port under another name, as "label<TAB>plist" lines. Left in place,
# one would fight the new agent for the port, now or at the next login.
OLD_AGENTS="$("$PY" -c '
import os, pathlib, plistlib, sys
folder, current, port = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
for path in sorted(folder.glob("*.plist")):
    try:
        job = plistlib.loads(path.read_bytes())
        label, args = job["Label"], job["ProgramArguments"]
        ours = os.path.basename(args[1]) == "served_html_server.py" and args[args.index("--port") + 1] == port
    except Exception: continue
    if ours and label != current: print(label, path, sep="\t")
' "$HOME/Library/LaunchAgents" "$SERVICE_LABEL" "$PORT")"
OLD_LABELS="$(printf '%s' "$OLD_AGENTS" | cut -f1)"

# Whether pages go on the tailnet, which others may share. Only someone who said yes gets that, or who installed when
# every install did: that one has an agent whose file does not mention Tailscale.
before_the_choice() {
  local path
  while IFS=$'\t' read -r _ path; do
    [ -f "$path" ] && ! grep -q SERVED_HTML_TAILSCALE "$path" && return 0
  done <<< "$SERVICE_LABEL"$'\t'"$PLIST"$'\n'"$OLD_AGENTS"
  return 1
}
choice() { [ "$(cat "$CHOICE_FILE")" = on ] && echo on || echo off; }
STATE_DB="${SERVED_HTML_STATE:-$HOME/.local/share/served-html/state.db}"
CHOICE_FILE="$(dirname "${STATE_DB/#\~/$HOME}")/tailnet"
FORCED="${SERVED_HTML_TAILSCALE:-}"
if [ "$FORCED" = off ]; then TAILNET=off
elif [ -f "$CHOICE_FILE" ]; then TAILNET="$(choice)"
elif before_the_choice; then TAILNET=on
else TAILNET=off; fi
ASKED=""
# Another command may change the choice while this one runs, and must not have it undone.
chosen_meanwhile() {
  [ -z "$ASKED" ] && [ "$FORCED" != off ] && [ -f "$CHOICE_FILE" ] && [ "$(choice)" != "$TAILNET" ] || return 1
  echo "ERROR=the tailnet setting was changed while this ran; run it again"
}
if [ "$CMD" = tailnet ]; then
  case "$SLUG" in
    "") echo "TAILNET=$TAILNET"; exit 0 ;;
    on|off) TAILNET="$SLUG" ASKED="$SLUG" ;;
    *) echo "ERROR=tailnet takes on or off"; exit 2 ;;
  esac
  CMD=install
fi
# Also for off, whatever the choice was, and where an earlier off found Tailscale down and left the address there.
left() { [ -f "$CHOICE_FILE" ] && [ "$(cat "$CHOICE_FILE")" = left ]; }
[ "$TAILNET" = on ] || [ -n "$ASKED" ] || { left && case "$CMD" in stop|uninstall) ;; *) false ;; esac; } && find_tailnet
if [ "$TAILNET" = off ]; then
  NO_TAILNET="show-me is set up for this computer only"
  # The server reads this too.
  export SERVED_HTML_TAILSCALE=off
fi

loaded() { launchctl print "gui/$(id -u)/$1" >/dev/null 2>&1; }
any_loaded() { local l; for l in "$SERVICE_LABEL" $OLD_LABELS; do loaded "$l" && return 0; done; return 1; }

# Unloads the agent under every name. Succeeds if there was one to unload.
bootout() {
  local l rc=1
  for l in "$SERVICE_LABEL" $OLD_LABELS; do launchctl bootout "gui/$(id -u)/$l" >/dev/null 2>&1 && rc=0; done
  return $rc
}

# launchd may finish a bootout after the command returns, and an agent still loaded would restart its server.
wait_unloaded() {
  local end=$(( SECONDS + 10 ))
  while any_loaded; do
    [ "$SECONDS" -ge "$end" ] && { echo "ERROR=launchd did not unload the server's agent within 10 s; nothing was started. Run install again."; return 1; }
    sleep 0.2
  done
}

remove_old_plists() {
  local label path
  [ -z "$OLD_AGENTS" ] && return
  printf '%s\n' "$OLD_AGENTS" | while IFS=$'\t' read -r label path; do
    if rm -f "$path"; then echo "RENAMED=$label -> $SERVICE_LABEL"
    else echo "WARNING=could not remove $path; delete it, or it starts a second server at the next login"; fi
  done
}

# launchd has started the server and it may not be listening yet; starting again would boot it out.
launchd_running() {
  local l
  for l in "$SERVICE_LABEL" $OLD_LABELS; do
    launchctl print "gui/$(id -u)/$l" 2>/dev/null | grep -q 'state = running' && return 0
  done
  return 1
}

print_urls() {
  local path="${1:-/}" here="http://127.0.0.1:$PORT$HTTPS_PATH" base="https://$FULL$HTTPS_PATH"
  if [ "$TAILNET" = on ] && [ -n "$NO_TAILNET" ]; then
    # No URL= line: the user opens pages on other devices, where this computer's link leads nowhere.
    echo "ERROR=there is no link to hand over, only $here$path on this computer itself. Why: $NO_TAILNET"
    return 2
  fi
  [ -n "$NO_TAILNET" ] && base="$here"
  [ -n "$IP" ] && echo "IP=$IP"
  echo "PORT=$PORT"; echo "ROOT=$ROOT"
  echo "URL=$base$path"
  if [ -z "$NO_TAILNET" ]; then
    echo "URL_HTTPS=$base$path"; echo "URL_SHORT=$base$path"; echo "URL_FULL=$base$path"
    # The IP URL is only for diagnostics and existing bookmarks.
    echo "URL_IP=http://$IP:$PORT$path"
  fi
  echo "URL_INDEX=$base/"
  echo "URL_LOCAL=$here$path"
  [ -z "$NO_TAILNET" ] || echo "THIS_COMPUTER_ONLY=$NO_TAILNET"
}

# Where the tailnet address leads. With "public", says "public" instead where Funnel puts it on the open internet,
# which it does for every path under a name and port at once, whichever program asked for it.
https_target() {
  local config
  config="$(limited 10 "${TS[@]}" serve status --json 2>/dev/null)" || return 1
  printf '%s' "$config" | "$PY" -c '
import json,sys
config=json.load(sys.stdin) or {}
here=sys.argv[1]+":443"
if sys.argv[3] and any((c.get("AllowFunnel") or {}).get(here) for c in [config, *(config.get("Foreground") or {}).values()]):
    sys.exit(print("public"))
handler=config.get("Web",{}).get(here,{}).get("Handlers",{}).get(sys.argv[2])
print("" if handler is None else handler.get("Proxy", "occupied"))
' "$FULL" "$HTTPS_PATH" "${1:-}" 2>/dev/null
}

# Sends the tailnet address here if $1 is "set", or says in NO_TAILNET why it does not lead here.
check_https() {
  local expected="http://127.0.0.1:$PORT$HTTPS_PATH" current said rc
  [ -z "$NO_TAILNET" ] || return
  if ! current="$(https_target public)"; then NO_TAILNET="cannot read Tailscale Serve's settings (see: tailscale serve status)"
  elif [ "$current" = public ]; then
    NO_TAILNET="Tailscale Funnel puts https://$FULL on the open internet, and show-me's pages are private. Whoever turned it on can turn it off (see: tailscale funnel status)"
  elif [ -n "$current" ] && [ "$current" != "$expected" ]; then
    NO_TAILNET="Tailscale's address $HTTPS_PATH already belongs to $current"
  elif [ -z "$current" ] && [ "${1:-}" != set ]; then
    NO_TAILNET="Tailscale does not send $HTTPS_PATH here yet; run ensure"
  elif [ -z "$current" ]; then
    chosen_meanwhile && exit 2
    said="$(limited 10 "${TS[@]}" serve --bg --https=443 --set-path "$HTTPS_PATH" "$expected" 2>&1)"; rc=$?
    [ "$rc" = 0 ] || NO_TAILNET="Tailscale Serve $([ "$rc" = 124 ] && echo "is waiting" || echo "refused"): $(printf '%s' "$said" | tr -s '[:space:]' ' ')"
  fi
}
# Takes this server's address off the tailnet.
leave_https() {
  local target
  [ "${#TS[@]}" -gt 0 ] || return
  if [ -n "$FULL" ] && target="$(https_target)"; then
    [ "$target" != "http://127.0.0.1:$PORT$HTTPS_PATH" ] ||
      limited 10 "${TS[@]}" serve --bg --https=443 --set-path "$HTTPS_PATH" off >/dev/null 2>&1 || target=left
  else target=left; fi
  # Remembered, so that stop and uninstall try again.
  [ "$TAILNET" = on ] || { [ "$target" = left ] && echo left || echo off; } > "$CHOICE_FILE"
  [ "$target" != left ] || echo "WARNING=Tailscale may still have its $HTTPS_PATH address for this server. When it works again, remove it with: tailscale serve --https=443 --set-path $HTTPS_PATH off"
}
ensure_https() { check_https set; [ -n "$NO_TAILNET" ] || echo "HTTPS=enabled"; }

slug_path() {
  [ -z "${1:-}" ] && { echo "/"; return; }
  local s="${1%/}"; s="${s#/}"; s="${s#files/}"
  local enc; enc="$(printf '%s' "$s" | "$PY" -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.stdin.read()))')"
  if [ -d "$ROOT/$s" ]; then echo "/files/$enc/"; else echo "/files/$enc"; fi
}

write_plist() {
  local choice=""
  [ "$TAILNET" = on ] || choice="
    <key>SERVED_HTML_TAILSCALE</key><string>off</string>"
  mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$SERVICE_LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>$SERVER</string>
    <string>--bind</string><string>auto</string>
    <string>--loopback</string>
    <string>--port</string><string>$PORT</string>
    <string>--root</string><string>$ROOT</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>$choice
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
EOF
}

# Whether the plugin this runs from is newer than the copy of the server ("newer"), older ("older") or neither.
plugin_is() {
  "$PY" -c '
import json, sys
def version(path, read):
    try: return [int(n) for n in read(open(path)).split(".")]
    except Exception: return []
mine, copied = version(sys.argv[1], lambda f: json.load(f)["version"]), version(sys.argv[2], lambda f: f.read())
print("newer" if mine > copied else "older" if mine < copied else "same")
' "$HERE/../../../.claude-plugin/plugin.json" "$APP/version"
}
# Copies the server out of the plugin, beside the copy in use; start swaps them. An old session must not bring an
# old version back, since the pages' state may be newer than it can read.
stage_app() {
  rm -rf "$APP.new"
  [ -n "$IN_PLUGIN" ] || return 0
  [ "$(plugin_is)" != older ] || return 0
  mkdir -p "$APP.new" && cp "$HERE"/served_html_*.py "$HERE/htmlserve.sh" "$APP.new/" && cp -R "$HERE/assets" "$APP.new/" &&
    "$PY" -c 'import json, sys; print(json.load(open(sys.argv[1]))["version"])' "$HERE/../../../.claude-plugin/plugin.json" > "$APP.new/version" ||
    { rm -rf "$APP.new"; echo "ERROR=cannot copy the server to $APP; nothing was changed"; return 2; }
}
swap_app() {
  [ -d "$APP.new" ] || return 0
  rm -rf "$APP" && mv "$APP.new" "$APP" || { echo "ERROR=cannot replace $APP; nothing was started"; return 2; }
}

# Waits up to $1 seconds (default 10) of wall time for the health check to pass.
wait_up() {
  local end=$(( SECONDS + ${1:-10} ))
  while [ "$SECONDS" -lt "$end" ]; do [ "$(health 1)" = 200 ] && return 0; sleep 0.2; done
  return 1
}

start() {
  chosen_meanwhile && exit 2
  if { [ ! -f "$CHOICE_FILE" ] || [ "$(choice)" != "$TAILNET" ]; } &&
      ! { mkdir -p "$(dirname "$CHOICE_FILE")" && echo "$TAILNET" > "$CHOICE_FILE"; } 2>/dev/null; then
    echo "ERROR=cannot write $CHOICE_FILE; nothing was started"; exit 2
  fi
  bootout
  wait_unloaded || exit 1
  swap_app || exit
  # The old one goes only once this one is in place: otherwise nothing might start at the next login.
  if ! command -v launchctl >/dev/null; then :
  elif write_plist; then remove_old_plists; else echo "WARNING=could not write $PLIST; the server may not start at the next login"; fi
  if launchctl bootstrap "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 9>&-; then
    STARTED=launchd; echo "STARTED=launchd"
  else
    # Not a launchd-managed login session (ssh without a GUI bootstrap); fall back.
    nohup "$PY" "$SERVER" --bind auto --loopback --port "$PORT" --root "$ROOT" >>"$LOG" 2>&1 9>&- &
    disown
    STARTED=nohup; echo "STARTED=nohup"
  fi
  wait_up || { echo "ERROR=server did not start; see $LOG"; tail -5 "$LOG" | sed 's/^/LOG=/'; exit 1; }
}

launchd_pid() { launchctl print "gui/$(id -u)/${1:-$SERVICE_LABEL}" 2>/dev/null | sed -n 's/^[[:space:]]*pid = \([0-9][0-9]*\)$/\1/p' | head -1; }

# An exited process its parent has not collected yet (a zombie) is gone.
alive() { case "$(ps -o stat= -p "$1" 2>/dev/null)" in ""|Z*) return 1 ;; esac; }

agent_state() { any_loaded && echo "launchd still has its agent loaded" || echo "launchd's agent is unloaded"; }

# This server: a process launchd ran for it (LAUNCHD_PIDS, read before the bootout); a Python command line that
# names this checkout's own server script, whose path may hold spaces; or Python running a script named
# served_html_server.py as its first argument after any options, where that name as a later argument never counts.
launchds() { case " ${LAUNCHD_PIDS:-} " in *" $1 "*) return 0 ;; esac; return 1; }
ours() {
  local cmd
  launchds "$1" && return 0
  cmd="$(ps -o command= -p "$1" 2>/dev/null)"
  case "$cmd" in *[Pp]ython*" $SERVER"|*[Pp]ython*" $SERVER "*) return 0 ;; esac
  printf '%s\n' "$cmd" | grep -Eq '^[^ ]*[Pp]ython[^ ]*( -[^ ]+)* ([^ ]*/)?served_html_server\.py( |$)'
}

# install restarts the server, so any of ours on the port goes, launchd's or not. One launchd does not own (a nohup
# fallback, one started by hand) would otherwise keep the port: launchd's could not bind, and the health check would
# pass on the old one. Another program's listener, or a port this shell cannot check or cannot see the owner of,
# stops the install before anything changes.
free_port_for_install() {
  local state pids pid l end kill_at sig=TERM stopped=" "
  state="$(port_state)"
  case "$state" in
    refused|open|"open tailnet") ;;
    blocked) echo "ERROR=cannot reach port $PORT from here (a sandbox?); nothing was changed. Run install outside the sandbox."; return 2 ;;
    *) echo "ERROR=cannot check port $PORT: $state; nothing was changed"; return 2 ;;
  esac
  pids="$(listeners)"
  if [ -z "$pids" ] && [ "$state" != refused ]; then
    echo "ERROR=port $PORT is in use or did not answer, but this shell cannot see a process listening on it; nothing was changed. Run install from a shell that can see it (not a sandbox, and as the user who runs the server)."
    return 2
  fi
  LAUNCHD_PIDS=""
  for l in "$SERVICE_LABEL" $OLD_LABELS; do LAUNCHD_PIDS="$LAUNCHD_PIDS $(launchd_pid "$l")"; done
  # Every listener, on any address. A pid that is already gone is no holder: it may exit between lsof and ps.
  for pid in $pids; do
    if ! ours "$pid" && alive "$pid"; then
      echo "ERROR=port $PORT held by another process (pid $pid)"; ps -o command= -p "$pid" | sed 's/^/HOLDER=/'; return 2
    fi
  done
  bootout
  end=$(( SECONDS + 15 )) kill_at=$(( SECONDS + 5 ))
  # Until nothing listens on the port, on any address.
  while pid="$(listening)"; [ -n "$pid" ] || [ "$(port_state)" != refused ]; do
    if [ -n "$pid" ]; then
      if ours "$pid"; then
        # A stopped or stuck server never acts on TERM.
        [ "$SECONDS" -ge "$kill_at" ] && sig=KILL
        # The bootout stopped launchd's own; only the others are reported.
        if kill -s "$sig" "$pid" 2>/dev/null && ! launchds "$pid"; then
          case "$stopped" in *" $pid "*) ;; *) stopped="$stopped$pid "; echo "STOPPED=pid $pid" ;; esac
        fi
      elif alive "$pid"; then
        echo "ERROR=port $PORT taken by another process (pid $pid) during the install. $(agent_state) and nothing was started: stop that process, then run install again."
        return 2
      fi
    fi
    [ "$SECONDS" -ge "$end" ] && { echo "ERROR=port $PORT is still taken${pid:+ (pid $pid)} after 15 s. $(agent_state) and nothing was started: run install again. Log: $LOG"; return 1; }
    sleep 0.2
  done
}

# One start at a time: an ensure that finds another one starting the server waits for it instead of booting it
# out. The lock is the kernel's (flock on fd 9), so a start that dies releases it and there is no stale lock to clear.
START_LOCK="$HOME/.cache/served-html.start.flock"
start_once() {
  mkdir -p "$(dirname "$START_LOCK")"
  exec 9>>"$START_LOCK" || { echo "ERROR=cannot open the start lock $START_LOCK"; exit 2; }
  # The child takes the lock on bash's own open file, so it stays held after the child exits, until fd 9 closes.
  # Exit 0: taken; 1: another ensure holds it; anything else: the lock itself failed.
  "$PY" -c '
import fcntl, sys
try: fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError: sys.exit(1)
except OSError as e: print("ERROR=cannot take the start lock: %s" % e); sys.exit(3)'
  case $? in 0) ;; 1) exec 9>&-
      wait_up 30 && { code=200; return; }
      echo "ERROR=another ensure is starting the server and it has not answered for 30 s; try again in a minute. Log: $LOG"; exit 1 ;;
    *) exit 2 ;;
  esac
  # Another ensure may have started it between our checks and the lock: look again before starting.
  if [ "$(health 2)" = 200 ]; then code=200
  elif [ "$(port_state)" = refused ] && ! launchd_running; then stage_app || exit; start
  elif wait_up 30; then code=200
  else exec 9>&-
    launchd_running && { echo "ERROR=launchd says the server is running, but nothing answered on port $PORT for 30 s. It was left alone; try ensure again in a minute, and if it stays down, ask the user before restarting it. Log: $LOG"; exit 1; }
    echo "ERROR=something took port $PORT while this ensure waited to start the server, and it has not answered for 30 s; it was left alone. Try ensure again in a minute, and if it stays down, ask the user before restarting it. Log: $LOG"; exit 1
  fi
  exec 9>&-
}

case "${CMD:-ensure}" in
  ensure)
    code="$(health)"
    if [ "$code" != 200 ]; then
      state="$(port_state)"
      case "$state" in
        refused)
          if launchd_running; then
            # launchd is starting it; booting it out half-way would only make it start again.
            if wait_up 30; then code=200
            else echo "ERROR=launchd says the server is running, but nothing answered on port $PORT for 30 s. It was left alone; try ensure again in a minute, and if it stays down, ask the user before restarting it. Log: $LOG"; exit 1
            fi
          else start_once
          fi ;;
        blocked) echo "ERROR=cannot reach port $PORT from here (a sandbox?); the server was left alone. Run ensure outside the sandbox."; exit 2 ;;
        open|"open tailnet")
          # A loaded machine can be slow to answer: give it longer before reporting it.
          code="$(health 10)"
          if [ "$code" != 200 ]; then
            pid="$(listening)"
            if [ -n "$pid" ] && ! ps -o command= -p "$pid" | grep -q served_html_server; then
              echo "ERROR=port $PORT held by another process (pid $pid)"; ps -o command= -p "$pid" | sed 's/^/HOLDER=/'; exit 2
            fi
            # Other agents' readers use it, so a restart is the user's call, never a side effect of ensure.
            if [ "$state" = "open tailnet" ]; then
              echo "ERROR=the server on port $PORT ${pid:+(pid $pid) }listens only on $IP, so HTTPS cannot reach it. It was left running; ask the user before restarting it with htmlserve.sh install. Log: $LOG"
              exit 1
            fi
            echo "ERROR=the server on port $PORT ${pid:+(pid $pid) }did not pass the health check (HTTP $code). It was left running: don't restart it from here. Try ensure again in a minute; if it stays stuck, ask the user before restarting it. Log: $LOG"
            exit 1
          fi ;;
        *) echo "ERROR=cannot check port $PORT: $state"; exit 2 ;;
      esac
    fi
    [ "$code" = 200 ] && { pid="$(listening)"; echo "RUNNING=${pid:-yes}"; }
    # The running server keeps its version until someone lets it restart.
    if [ -n "$IN_PLUGIN" ] && [ -f "$APP/version" ] && [ "$(plugin_is)" = newer ] &&
        { [ -z "$pid" ] || ps -ww -o command= -p "$pid" | grep -qF "$APP/"; }; then
      echo "UPDATE_READY=the plugin has a newer page server; with the user's OK, restart it with: htmlserve.sh install"
    fi
    ensure_https
    # Save this publish as a version and remember who made it from which repo. Never fails the publish.
    if [ -n "$SLUG" ]; then
      saved=$("$PY" "$HERE/served_html_cli.py" ${AS[@]+"${AS[@]}"} record "$SLUG" ${VERSION_LABEL[@]+"${VERSION_LABEL[@]}"} 2>&1)
      rc=$?
      printf '%s\n' "$saved" | sed -n -e '/^VERSION=/p' -e 's/^ERROR=/VERSION_ERROR=/p'
      # A crash (permissions, a full disk) has no ERROR= line of its own; say so rather than nothing.
      if [ "$rc" -ne 0 ] && ! printf '%s\n' "$saved" | grep -q '^ERROR='; then
        echo "VERSION_ERROR=not saved: $(printf '%s\n' "$saved" | tail -n 1)"
      fi
    fi
    print_urls "$(slug_path "$SLUG")" || exit ;;
  url)    check_https; print_urls "$(slug_path "$SLUG")" || exit ;;
  status)
    rc=0
    check_https
    code="$(health)"
    if [ "$code" = 200 ]; then pid="$(listening)"; echo "RUNNING=${pid:-yes}"; print_urls || rc=$?
    else
      case "$(port_state)" in
        blocked) echo "ERROR=cannot reach port $PORT from here (a sandbox?)"; exit 2 ;;
        # Up but not answering is still up: saying "not running" would invite a restart.
        open|"open tailnet") pid="$(listening)"; echo "RUNNING=${pid:-yes}"; echo "HEALTH=failed (HTTP $code)"; print_urls || rc=$? ;;
        *) echo "RUNNING="; exit 1 ;;
      esac
    fi
    any_loaded && echo "LAUNCHD=loaded" || echo "LAUNCHD=not-loaded"
    exit "$rc" ;;
  stop|uninstall)
    leave_https
    bootout && echo "STOPPED=launchd"
    for pid in $(listeners); do ours "$pid" && kill "$pid" 2>/dev/null && echo "STOPPED=pid $pid"; done
    end=$(( SECONDS + 5 ))
    while [ "$(health 1)" = 200 ]; do
      [ "$SECONDS" -lt "$end" ] || { echo "ERROR=the server still answers on port $PORT, and this shell cannot see its process to stop it. Run this outside a sandbox, with lsof installed."; exit 1; }
      sleep 0.2
    done
    if [ "$CMD" = uninstall ]; then
      wait_unloaded || exit 1
      printf '%s\n' "$OLD_AGENTS" | cut -f2 | while read -r path; do [ -z "$path" ] || rm -f "$path"; done
      # Without the choice, so that installing it again asks again.
      rm -f "$PLIST" "$CHOICE_FILE" "$LOG" "$START_LOCK"
      rm -rf "$APP" "$APP.new"
      rmdir "$(dirname "$APP")" 2>/dev/null
    fi
    exit 0 ;;
  install)
    # Holds the start lock from before the port is freed until launchd's server is checked, so neither an ensure
    # nor another install can start a server in between; an ensure waits and then finds launchd's server.
    mkdir -p "$(dirname "$START_LOCK")"
    exec 9>>"$START_LOCK" || { echo "ERROR=cannot open the start lock $START_LOCK"; exit 2; }
    "$PY" -c 'import fcntl, signal, sys; signal.signal(signal.SIGALRM, lambda *a: sys.exit(1)); signal.alarm(60); fcntl.flock(9, fcntl.LOCK_EX)' 2>/dev/null ||
      { echo "ERROR=could not take the start lock within 60 s (an ensure starting the server?); try install again"; exit 2; }
    stage_app || exit
    free_port_for_install || exit $?
    start
    # A server started by hand meanwhile would pass the health check in place of launchd's.
    if [ "$STARTED" = launchd ]; then
      pid="$(listening)" lpid="$(launchd_pid)"
      if [ -z "$pid" ]; then
        echo "ERROR=this shell cannot see which process listens on port $PORT, so install cannot tell that launchd's server${lpid:+ (pid $lpid)} is the one answering. Check with htmlserve.sh status from a shell that can see it."; exit 1
      elif [ "$pid" != "$lpid" ]; then
        echo "ERROR=pid $pid answers on port $PORT, not launchd's server${lpid:+ (pid $lpid)}. Run install again. Log: $LOG"; exit 1
      fi
    fi
    exec 9>&-
    [ "$ASKED" = off ] && leave_https
    ensure_https; print_urls || exit ;;
  *) sed -n '2,18p' "$0"; exit 2 ;;
esac
