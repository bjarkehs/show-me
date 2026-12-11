#!/usr/bin/env python3
"""Shared tailnet web app for ~/served-html.

Routes:
  /                 index of every page under the root, newest first
  /files/<path>     static files; a directory serves its index.html, or a listing
  /_vendor/<file>   exact, hash-checked copies of outside code pages may load (Mermaid), cached for a year
  /api/pages        the index as JSON
  /api/search       words inside pages and comments, from a derived index beside the state file
  /api/comments     artifact-style comments on a page, and a DECIDE page's answers (writes need a paired browser)
  /api/read         a paired browser read the agent's replies: the comments they answer are complete
  /api/seen         a paired browser opened a version of a page; Home says New or Updated
  /api/archive      whether a page is archived; a paired browser archives or unarchives it
  /api/changes      what changed between two saved versions, as blocks of text and pictures
  /changes/<slug>/  the newer version with what changed marked on it
  /api/pair, /api/me  pair this browser with a code from `htmlserve.sh pair`
  /api/skills       the skills installed here, for the composer's $name chips (paired browsers only)

Bind address `auto` listens on this computer at once, and on the Tailscale 100.x IPv4 when there is one, so
neither a missing Tailscale nor one that starts later holds anything up.
"""
import argparse
import collections
import gzip
import hashlib
import html
import http.cookies
import ipaddress
import itertools
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import served_html_diff
import served_html_search
import served_html_skills
import served_html_store
import served_html_versions

ROOT = os.path.expanduser("~/served-html")
HOME = "Home"  # what the gallery is called, wherever it is named
HTTPS_PATH = "/html"
HIDDEN_PREFIXES = (".",)
NOISE_SUFFIXES = (".tgz", ".tar.gz", ".zip", ".log", ".lock", ".pid")
OPT_OUT = ".htmlserve-ignore"  # a dir with this marker has its own server and is never exposed
FILE_CHUNK_SIZE = 64 * 1024
MAX_BODY = 512 * 1024  # a DECIDE page's answers carry their Markdown and every note twice
WRITE_HEADER = "X-Served-Html"
KEY_HEADER = "X-Served-Html-Key"
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
# Each name carries its version, so its bytes never change: browsers may keep it a year without asking.
VENDOR_FILES = {
    "mermaid-11.17.2.min.js": "581ed7d74bd9048d0e3a91363927d72ef22942d7722546b27f7cc29e35390eb8",
}
MERMAID = "mermaid-11.17.2.min.js"  # the one the skills tell new pages to load
IMMUTABLE = "public, max-age=31536000, immutable"
# The public HTTPS origin (Tailscale Serve), once it is known.
PUBLIC_ORIGIN = None
ORIGIN_GIVEN = False  # --origin: never replaced by what Tailscale says
STORE = None
SEARCH = None
SKILLS = None
CHANGES = served_html_diff.Cache()
_names_checked = float("-inf")
_names_lock = threading.Lock()
TAILSCALE = ("tailscale", "/opt/homebrew/bin/tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
TAILSCALE_SOCKET = "/var/run/tailscaled.socket"
HOST = re.compile(r"(\[[0-9a-f:.]+\]|[a-z0-9_.-]+)(?::([0-9]{1,5}))?", re.IGNORECASE | re.ASCII)
LOCAL_NAMES = ("localhost", "127.0.0.1", "::1")
FOREIGN_HOST = ("This page server does not answer under this address.\n"
                "On the machine that runs it, `htmlserve.sh url` prints the right one.\n")
FROM_THE_INTERNET = "This page server does not answer to the open internet.\n"


def store():
    global STORE
    if STORE is None:
        STORE = served_html_store.Store()
    return STORE


def skills():
    global SKILLS
    if SKILLS is None:
        SKILLS = served_html_skills.Catalogue(os.path.expanduser("~"))
    return SKILLS.get()


def versions():
    return served_html_versions.Versions(store(), ROOT)


def search_index():
    """The search index that belongs to the current state file, beside it."""
    global SEARCH
    if SEARCH is None or SEARCH.store is not store() or SEARCH.root != ROOT:
        path = os.path.join(os.path.dirname(os.path.abspath(store().path)), "search.db")
        SEARCH = served_html_search.Index(path, ROOT, store())
    return SEARCH


def cookie_name(origin):
    # __Host- needs Secure, which a plain-HTTP address cannot offer.
    return "__Host-served_html_device" if origin.startswith("https://") else "served_html_device"


def ask_tailscale(*args):
    """What each Tailscale command found here prints for `args`, one by one until the caller has what it needs."""
    if os.environ.get("SERVED_HTML_TAILSCALE") == "off":
        return
    for command in TAILSCALE:
        # An app that was removed can leave files that make the command look in the wrong place; naming the socket helps.
        for socket in ([], ["--socket", TAILSCALE_SOCKET]):
            if socket and not os.path.exists(TAILSCALE_SOCKET):
                continue
            try:
                yield subprocess.run([command, *socket, *args], capture_output=True, text=True, timeout=10).stdout
            except OSError:
                break
            except (subprocess.SubprocessError, ValueError):
                continue


def detect_public_origin():
    for out in ask_tailscale("status", "--json"):
        try:
            # Self is null while Tailscale is signed out.
            name = (json.loads(out)["Self"]["DNSName"] or "").rstrip(".")
        except (ValueError, LookupError, TypeError):
            continue
        if name:
            return "https://" + name
    return None


def recheck_public_origin(every, wait):
    """Asks Tailscale for this machine's name, unless that was done in the last `every` seconds or someone else's
    asking takes longer than `wait`. A failed lookup never forgets a name."""
    global PUBLIC_ORIGIN, _names_checked
    if ORIGIN_GIVEN or not _names_lock.acquire(timeout=wait):
        return
    try:
        if time.monotonic() - _names_checked > every:
            _names_checked = time.monotonic()
            found = detect_public_origin()
            if found:
                PUBLIC_ORIGIN = found
    finally:
        _names_lock.release()


def is_public_host(name, port, own_port):
    origin = urllib.parse.urlsplit(PUBLIC_ORIGIN or "")
    full, default = origin.hostname, 443 if origin.scheme == "https" else 80
    if not full:
        return False
    if name == full:
        return port == own_port or (port or default) == (origin.port or default)
    # MagicDNS also resolves the machine's bare name, which reaches the plain-HTTP listener.
    return full.endswith(".ts.net") and name == full.split(".")[0] and port == own_port


def named_host(value):
    """A Host header's name and port, or None when it is not one."""
    found = HOST.fullmatch(value.strip())
    return found and (found[1].strip("[]").rstrip(".").lower(), int(found[2]) if found[2] else None)


def own_host(values, own_port, local_ip):
    """Whether a request's Host headers name this server. A website that points its own name at this machine (DNS
    rebinding) gets a browser here to send it requests, reads included, but they still carry the website's name."""
    found = named_host(values[0]) if len(values) == 1 else None
    if not found:
        return False
    name, port = found
    if is_public_host(name, port, own_port):
        return True
    if name in LOCAL_NAMES or name == local_ip:
        return (port or 80) == own_port
    # The machine may have been renamed. Not on every request: any website can cause this one.
    recheck_public_origin(every=10, wait=3)
    return is_public_host(name, port, own_port)


def page_slug(slug):
    """The top-level page a comment belongs to, or None when it is not a served page."""
    if not isinstance(slug, str) or not slug or slug.startswith(".") or "/" in slug or "\\" in slug:
        return None
    full = os.path.join(ROOT, slug)
    if os.path.isdir(full):
        return None if os.path.exists(os.path.join(full, OPT_OUT)) else slug
    return slug if os.path.isfile(full) and slug.lower().endswith((".html", ".htm")) else None


def tailnet_ip():
    for out in ask_tailscale("ip", "-4"):
        for line in out.splitlines():
            if line.startswith("100."):
                return line.strip()
    return None


def serve_tailnet(port):
    """Listens on the tailnet address once there is one, however long that takes."""
    pause, said = 5, None
    while True:
        ip = tailnet_ip()
        problem = "no tailnet address yet; serving this computer only"
        if ip:
            try:
                server = Server((ip, port), Handler)
            except OSError as e:
                problem = f"cannot listen on {ip}:{port} ({e})"
            else:
                print(f"serving {ROOT} on http://{ip}:{port}/", file=sys.stderr, flush=True)
                return server.serve_forever()
        if problem != said:
            said = problem
            print(problem, file=sys.stderr, flush=True)
        time.sleep(pause)
        pause = min(pause * 2, 60)


def fmt_ts(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def relative_day(ts, today=None):
    """A time for today, else the day: Active rows are out of their day groups, so a bare time would mislead."""
    when = datetime.fromtimestamp(ts)
    days = ((today or datetime.now().date()) - when.date()).days
    if days <= 0:
        return when.strftime("%H:%M")
    if days == 1:
        return "Yesterday"
    if days < 7:
        return when.strftime("%a")
    return f"{when.day} {when.strftime('%b')}"


AGENT_NAMES = {"claude": "Claude", "codex": "Codex"}


def agent_name(kind):
    return AGENT_NAMES.get(kind, kind)


def shown_holder(kind, open_count, asked):
    """The agent to name on a page, if any: claims never expire, so only while there is something left to do.

    It is a fact about the claim, never a promise that the agent's session is still there.
    """
    return kind if kind and (open_count or not asked) else None


def fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def page_title(path):
    try:
        with open(path, "rb") as f:
            head = f.read(16384).decode("utf-8", "replace")
    except OSError:
        return None
    lo = head.lower()
    i = lo.find("<title")
    if i < 0:
        return None
    j = lo.find(">", i)
    k = lo.find("</title>", j)
    if j < 0 or k < 0:
        return None
    t = html.unescape(head[j + 1:k]).strip()
    return " ".join(t.split()) or None


def list_pages(base_path="", paired=False):
    """One entry per top-level directory or loose .html file, newest first.

    For a paired browser each page also says whether it is new or updated since you last opened it.
    """
    pages = []
    try:
        names = os.listdir(ROOT)
    except OSError:
        return pages
    for name in names:
        if name.startswith(HIDDEN_PREFIXES) or name.endswith(NOISE_SUFFIXES):
            continue
        full = os.path.join(ROOT, name)
        try:
            st = os.stat(full)
        except OSError:  # a dangling symlink must not take the whole index down
            continue
        if os.path.isdir(full):
            if os.path.exists(os.path.join(full, OPT_OUT)):
                continue
            index = os.path.join(full, "index.html")
            if os.path.isfile(index):
                ist = os.stat(index)
                pages.append({
                    "slug": name, "kind": "page",
                    "url": f"{base_path}/files/{urllib.parse.quote(name)}/",
                    "title": page_title(index) or name,
                    "updated": ist.st_mtime, "created": getattr(st, "st_birthtime", st.st_mtime),
                    "size": ist.st_size,
                })
            else:
                htmls = [f for f in os.listdir(full) if f.lower().endswith((".html", ".htm"))]
                newest = max((os.stat(os.path.join(full, f)).st_mtime for f in htmls), default=st.st_mtime)
                pages.append({
                    "slug": name, "kind": "dir",
                    "url": f"{base_path}/files/{urllib.parse.quote(name)}/",
                    "title": name, "updated": newest,
                    "created": getattr(st, "st_birthtime", st.st_mtime),
                    "size": None, "count": len(htmls),
                })
        elif name.lower().endswith((".html", ".htm")):
            pages.append({
                "slug": name, "kind": "file",
                "url": f"{base_path}/files/{urllib.parse.quote(name)}",
                "title": page_title(full) or name,
                "updated": st.st_mtime, "created": getattr(st, "st_birthtime", st.st_mtime),
                "size": st.st_size,
            })
    pages.sort(key=lambda p: p["updated"], reverse=True)
    try:
        states = store().page_states()
        fresh, since = (store().freshness(), store().seen_since()) if paired else ({}, 0)
    except Exception:  # the gallery must still list pages when the state file is unreadable
        states, fresh, since = {}, {}, 0
    for p in pages:
        updated = datetime.fromtimestamp(p["updated"])
        p["updated_date"] = updated.strftime("%Y-%m-%d")
        p["updated_time"] = updated.strftime("%H:%M")
        p["state"] = gallery_state(states.get(p["slug"]))
        p["seen"] = seen_state(fresh.get(p["slug"]), p["created"], since)
    return pages


def seen_state(fresh, created, since):
    """New for a page you never opened, Updated for one with a version newer than the last you opened."""
    if not fresh:
        return None
    latest, seen = fresh
    if seen is None:
        # A page from before last seen was kept may well have been read; only a later one is surely new.
        return "new" if created >= since else None
    return "updated" if latest > seen else None


def gallery_state(s):
    if not s:
        return None
    kind = s.get("claimed_by") and s["claimed_by"].partition(":")[0]
    unhandled = s.get("unhandled") or 0
    # A reply read on any device is not new on another.
    last_agent = s.get("last_agent") if (s.get("last_agent") or 0) > (s.get("read_upto") or 0) else None
    return {"open": s.get("open") or 0, "last_agent": last_agent, "claimed_by": kind,
            "holder": shown_holder(kind, unhandled, s.get("asked")),
            "done": bool(s.get("done_at")) and not kind and not unhandled,
            "active": max(filter(None, (s.get("active"), s.get("claimed_at"))), default=None),
            "archived": bool(s.get("archived_at"))}


def needs_attention(p):
    # Claims never expire, so a claim alone would keep a page at the top forever, and so would a reply
    # the agent never acked: once answered, a page is lifted again only by an unseen reply.
    s = p.get("state")
    return bool(s and s["open"]) and not archived(p)


def archived(p):
    return bool(p.get("state") and p["state"]["archived"])


INDEX_CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#14171a;--mut:#5d6b7a;--line:#e3e8ef;--hover:#f3f5f8;--accent:#c2410c;--chip:#eef2f6;--bar:#ffffffe6;
--wait:#a16207;--wait-bg:#fdf3dc;--done:#15803d;--done-bg:#e6f4ea;--new-bg:#fdeee4}
@media (prefers-color-scheme:dark){:root{--bg:#0f1418;--fg:#eef2f6;--mut:#9aa8b6;--line:#243039;--hover:#161d23;--accent:#fb923c;--chip:#1f2a33;--bar:#0f1418e6;
--wait:#fbbf24;--wait-bg:#2c2410;--done:#4ade80;--done-bg:#112a1b;--new-bg:#2e1c10}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:900px;margin:0 auto;padding:28px 16px 72px}
h1{font-size:24px;line-height:1.2;letter-spacing:-.01em;margin:0 0 4px;overflow-wrap:anywhere}
a{color:var(--accent)}
code,.s{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:12.5px}
.lede{margin:0;color:var(--mut)}
.lede code{overflow-wrap:anywhere}
.find{position:sticky;top:0;z-index:2;display:flex;align-items:center;gap:12px;margin:14px -16px 0;padding:10px 16px;background:var(--bar);-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px)}
.find input{flex:1;min-width:0;height:44px;padding:0 12px;-webkit-appearance:none;appearance:none;font:inherit;font-size:16px;color:var(--fg);background:var(--hover);border:1px solid var(--line);border-radius:10px}
#n{color:var(--mut);font-size:13px;white-space:nowrap;font-variant-numeric:tabular-nums}
.day{position:sticky;top:64px;z-index:1;display:flex;align-items:baseline;gap:8px;margin:0;padding:16px 0 6px;background:var(--bg);font-size:14px;font-weight:600}
.day span{color:var(--mut);font-weight:400;font-variant-numeric:tabular-nums}
.day small{margin-left:auto;color:var(--mut);font-size:13px;font-weight:400}
ul{list-style:none;margin:0;padding:0}
li+li{border-top:1px solid var(--line)}
li a{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"t d" "s z";column-gap:12px;align-items:baseline;min-height:44px;margin:0 -10px;padding:10px;border-radius:8px;color:inherit;text-decoration:none}
li a:hover{background:var(--hover)}
a:focus-visible,input:focus-visible,button:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
.t{grid-area:t;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden;overflow-wrap:anywhere;font-weight:500}
.s{grid-area:s;min-width:0;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--mut)}
time,.z{grid-area:d;color:var(--mut);font-size:13px;white-space:nowrap;font-variant-numeric:tabular-nums}
.z{grid-area:z;justify-self:end;margin-top:2px}
.k{display:inline-block;padding:0 8px;border-radius:99px;background:var(--chip);color:var(--mut);font-size:12px;font-weight:400;line-height:1.6;white-space:nowrap}
.st{display:inline-flex;align-items:center;gap:5px;padding:0 8px;border-radius:99px;font-size:12px;font-weight:600;line-height:1.6;white-space:nowrap;vertical-align:1px}
.st::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.st.wait{color:var(--wait);background:var(--wait-bg)}
.st.done{color:var(--done);background:var(--done-bg)}.st.new{color:var(--accent);background:var(--new-bg)}
.st.new[hidden]{display:none}
.vs{display:inline-block;padding:0 6px;border-radius:99px;font-size:11px;font-weight:600;line-height:1.5;white-space:nowrap;vertical-align:1px}
.vs.updated{color:var(--mut);background:var(--chip)}.vs.new{color:var(--accent);background:var(--new-bg)}
.vs.arch{color:var(--mut);background:none;box-shadow:inset 0 0 0 1px var(--line)}
section[data-view=archived] .vs.arch{display:none}
.view{display:flex;align-items:baseline;gap:16px}
.view a{flex:none;white-space:nowrap;margin:-12px 0;padding:12px 0;color:var(--mut);text-decoration:underline;text-decoration-color:var(--line);text-decoration-thickness:1px;text-underline-offset:4px}
.view a span{font-variant-numeric:tabular-nums}
.view a[aria-current]{color:var(--fg);font-weight:600;text-decoration:none}
.view a[aria-current] span{color:var(--mut);font-weight:400}
.view code{margin-left:auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media (hover:hover){.view a:hover{color:var(--fg);text-decoration-color:currentColor}}
.st.new:not([hidden])~.st{display:none}
ul.pages .t{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 8px;overflow:visible}
.tt{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden;min-width:0}
ul.pages .s{display:flex;flex-wrap:wrap;gap:0 10px;font-family:inherit;font-size:13px;white-space:normal}
.active .day{color:var(--accent)}
#results[hidden]{display:none}
ul.hits a{grid-template-areas:"t d" "s s"}
ul.hits .t{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 8px;overflow:visible}
ul.hits .s{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;margin-top:3px;white-space:normal;font-family:inherit;font-size:13.5px;line-height:1.4}
mark{background:none;color:var(--fg);font-weight:650}
.src{display:inline-block;margin-right:6px;padding:0 7px;border-radius:99px;background:var(--chip);color:var(--mut);font-size:11.5px;font-weight:650;line-height:1.6;vertical-align:1px}
.note{margin:10px 0 0;color:var(--mut);font-size:13px}
.note button{min-height:44px;margin-left:6px;padding:0 12px;font:inherit;font-weight:600;color:var(--accent);background:none;border:1px solid var(--line);border-radius:8px;cursor:pointer}
ul.files{margin-top:12px}
.crumbs{display:flex;flex-wrap:wrap;margin:-12px 0 0}
.crumbs a{display:inline-flex;align-items:center;min-height:44px;padding-right:6px;color:var(--mut);text-decoration:none}
.crumbs a+a::before{content:"/";padding-right:6px}
.crumbs a:hover{color:var(--accent)}
.empty{margin:32px 0;color:var(--mut)}
.empty strong{display:block;margin-bottom:4px;color:var(--fg);font-size:17px;font-weight:600;overflow-wrap:anywhere}
.empty button{min-height:44px;margin-top:8px;padding:0 14px;font:inherit;color:var(--fg);background:var(--hover);border:1px solid var(--line);border-radius:10px;cursor:pointer}
@media (min-width:720px){
 main{padding:40px 24px 80px}
 .find{margin:16px -24px 0;padding:10px 24px}
 ul.pages a{grid-template-columns:minmax(0,1fr) minmax(0,max-content) auto;grid-template-areas:"t s d"}
 ul.pages .s{max-width:32ch;margin:0}
 ul.pages .tt{-webkit-line-clamp:2}
}
"""

INDEX_JS = r"""
const q=document.getElementById('q'),n=document.getElementById('n'),none=document.getElementById('none');
const main=document.querySelector('main'),base=main.dataset.base||'',results=document.getElementById('results');
const gPages=document.getElementById('gPages'),gMent=document.getElementById('gMent');
// Open or Archived: which day groups show while the search box is empty. Typing searches both.
let view=main.dataset.view==='archived'?'archived':'open';
const nothing=document.getElementById('nothing');
const total=()=>document.querySelectorAll('main>section[data-view="'+view+'"] li[data-s]').length;
const plural=(c,w)=>c+' '+w+(c===1?'':'s');
const esc=t=>String(t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
// Document order, not load order: a lifted row is first wherever it came from.
const rows=()=>[...document.querySelectorAll('main>section li[data-s]')];
function visible(){return [...document.querySelectorAll('main section li>a')].filter(a=>!a.closest('[hidden]'))}
// Typing filters titles, slugs, dates and states at once (Pages); the server adds the words inside
// pages and comments (Mentions) a moment later.
let lastQ=null,mentions=null,searchTimer=0,searchId=0,tries=0;
function f(){
  const raw=q.value.trim(),terms=raw.toLowerCase().split(/\s+/).filter(Boolean),groups=document.querySelectorAll('main>section');
  if(!terms.length){
    clearTimeout(searchTimer);searchId++;lastQ=null;mentions=null;results.hidden=true;none.hidden=true;
    for(const s of groups){const c=s.querySelectorAll('li').length;s.hidden=!c||s.dataset.view!==view;s.querySelector('small').textContent=plural(c,'page')}
    nothing.hidden=!(view==='archived'&&!total());
    n.textContent=plural(total(),'page');return}
  nothing.hidden=true;
  const matched=rows().filter(r=>terms.every(t=>r.dataset.s.includes(t)));
  for(const s of groups)s.hidden=true;
  gPages.querySelector('ul').replaceChildren(...matched.map(r=>r.cloneNode(true)));
  gPages.hidden=!matched.length;gPages.querySelector('small').textContent=plural(matched.length,'page');
  results.hidden=false;
  if(raw!==lastQ){lastQ=raw;mentions=null;tries=0;clearTimeout(searchTimer);searchId++;searchTimer=setTimeout(search,200)}
  showMentions();
}
async function search(){
  const asked=lastQ,id=++searchId;
  try{
    const r=await fetch(base+'/api/search?q='+encodeURIComponent(asked),{cache:'no-store'});
    if(!r.ok)throw new Error(r.status);const data=await r.json();if(id!==searchId)return;
    mentions={data,stale:mentions&&mentions.data&&data.updating};
    // The index is catching up (just started, or a page was just published): look again shortly.
    if(data.updating&&tries++<10)searchTimer=setTimeout(search,tries===1?500:1500);
  }catch(e){if(id!==searchId)return;mentions={error:true}}
  showMentions();
}
const agentName=k=>k==='claude'?'Claude':k==='codex'?'Codex':k||'the agent';
const clock=d=>d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
function when(ts){const d=new Date(ts*1000),now=new Date(),days=Math.round((new Date(now.getFullYear(),now.getMonth(),now.getDate())-new Date(d.getFullYear(),d.getMonth(),d.getDate()))/864e5);
  return days<=0?clock(d):days===1?'Yesterday':days<7?d.toLocaleDateString([],{weekday:'short'}):d.toLocaleDateString([],{day:'numeric',month:'short'})}
function source(h){
  if(h.kind==='reply')return 'Reply from '+agentName(h.agent);
  if(h.kind==='answers')return 'Your answers'+(h.replaced?' · replaced':'');
  if(h.kind==='comment')return 'Your comment';
  return h.main?'':h.path;
}
function hitRow(h){
  const li=document.createElement('li'),a=document.createElement('a'),ts=h.created||h.updated,src=source(h),d=new Date(ts*1000);
  a.href=h.href;a.dataset.kind=h.kind||'page';
  a.innerHTML='<span class="t"><span class="tt">'+esc(h.title)+'</span>'+'</span><time datetime="'+d.toISOString()+'">'+when(ts)+'</time>'
    +'<span class="s">'+(src?'<span class="src">'+esc(src)+'</span>':'')+h.snippet+'</span>';
  if(h.archived){const tag=document.createElement('span');tag.className='vs arch';tag.textContent='Archived';a.querySelector('.t').append(tag)}
  li.append(a);return li;
}
const WORDS={page:'page',reply:['reply','replies'],comment:'comment',answers:'answer'};
function word(kind,c){const w=WORDS[kind];return Array.isArray(w)?c+' '+(c===1?w[0]:w[1]):plural(c,w)}
function showMentions(){
  const ul=gMent.querySelector('ul'),small=gMent.querySelector('small'),note=gMent.querySelector('.note'),m=mentions;
  const titled=gPages.querySelectorAll('li').length;
  note.hidden=true;gMent.hidden=false;
  if(!m){ul.replaceChildren();small.textContent='Searching…';n.textContent=plural(titled,'page');none.hidden=true;return}
  if(m.error){ul.replaceChildren();small.textContent='';note.hidden=false;
    note.innerHTML='Could not search inside pages.<button type="button">Retry</button>';
    note.querySelector('button').onclick=()=>{mentions=null;tries=0;showMentions();search()};
    n.textContent=plural(titled,'page');none.hidden=true;return}
  const data=m.data;
  if(!data.available){gMent.hidden=true;n.textContent=plural(titled,'page');none.hidden=!!titled;none.querySelector('b').textContent=lastQ;return}
  // A page already listed above by its title is not repeated, but its comments and other files are.
  const listed=new Set([...gPages.querySelectorAll('li')].map(li=>li.dataset.slug));
  const hits=[...data.pages.hits.filter(h=>!(h.main&&listed.has(h.slug))),...data.comments.hits.map(h=>({...h}))]
    .sort((a,b)=>a.rank-b.rank||(b.created||b.updated)-(a.created||a.updated));
  // Results arrive while someone may be arrowing through them: focus follows the rebuilt row.
  const was=document.activeElement,old=ul.contains(was)?[...ul.querySelectorAll('a')]:null;
  ul.replaceChildren(...hits.map(hitRow));
  if(old){const now=[...ul.querySelectorAll('a')];(now.find(a=>a.getAttribute('href')===was.getAttribute('href'))||now[Math.min(old.indexOf(was),now.length-1)]||q).focus({preventScroll:true})}
  const counts={};for(const h of hits){const k=h.kind||'page';counts[k]=(counts[k]||0)+1}
  small.textContent=Object.keys(WORDS).filter(k=>counts[k]).map(k=>word(k,counts[k])).join(' · ');
  const more=data.pages.total-data.pages.hits.length+data.comments.total-data.comments.hits.length;
  if(more>0){note.hidden=false;note.textContent=more+' more not shown. Add a word to narrow it.'}
  else if(data.updating&&m.stale){note.hidden=false;note.textContent='Search is updating.'}
  gMent.hidden=!hits.length;
  n.textContent=plural(titled+hits.length,'result');
  none.hidden=!!(titled||hits.length);none.querySelector('b').textContent=lastQ;
}
q.addEventListener('input',f);
q.addEventListener('keydown',e=>{
  const first=visible()[0];
  if(e.key==='Enter'&&q.value.trim()&&first){e.preventDefault();first.click()}
  else if(e.key==='ArrowDown'&&first){e.preventDefault();first.focus()}
});
document.addEventListener('keydown',e=>{
  if(e.defaultPrevented)return;  // the search box already moved focus for this key
  const links=visible(),i=links.indexOf(document.activeElement);
  if(e.key==='/'&&document.activeElement!==q&&!e.metaKey&&!e.ctrlKey&&!e.altKey){e.preventDefault();q.focus();q.select()}
  else if(i>=0&&(e.key==='ArrowDown'||e.key==='ArrowUp')){
    e.preventDefault();const next=links[i+(e.key==='ArrowDown'?1:-1)];(next||(e.key==='ArrowUp'?q:links[i])).focus()}
});
none.querySelector('button').addEventListener('click',()=>{q.value='';f();q.focus()});
// The switch's links reload Home with or without ?archived; in place it is the same, without the reload.
function mark(){for(const a of main.querySelectorAll('.view a[data-v]')){if(a.dataset.v===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')}}
function show(v){
  view=v;main.dataset.view=v;mark();
  history.replaceState(history.state,'',v==='archived'?'?archived':location.pathname);
  if(q.value.trim()){q.value='';lastQ=null}
  f();
}
main.addEventListener('click',e=>{const a=e.target.closest('.view a[data-v]');
  if(!a||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey||e.button)return;e.preventDefault();show(a.dataset.v)});
// An agent reply this browser hasn't opened lifts the page into Active, like the Comment button's dot.
// A page this browser never opened has no mark, so its old replies are not news.
// Back from a page restores this one from cache, so it is worked out again on every show.
let activeList=document.querySelector('#active ul');
function lift(){
  for(const r of document.querySelectorAll('main>section li[data-agent]')){
    let seen=null;try{seen=localStorage.getItem('served-html:seen:'+r.dataset.slug)}catch(e){}
    const fresh=seen!==null&&Number(r.dataset.agent)>Number(seen);
    r.querySelector('.st.new').hidden=!fresh;
    r.dataset.s=r.dataset.s.replace(/ new reply$/,'')+(fresh?' new reply':'');
    if(fresh&&r.parentNode!==activeList){r.home=document.createComment('');r.replaceWith(r.home);activeList.prepend(r)}
    else if(!fresh&&r.home){r.home.replaceWith(r);r.home=null}
  }
  times();
}
// The server's wall-clock times (days are grouped by its clock) in this device's 12- or 24-hour format,
// like the comment sheet. Active rows have left their day group, so they say the day unless it is today.
const today=main.dataset.today;
function day(t,d){
  const days=Math.round((Date.parse(today)-Date.parse(t.dateTime.slice(0,10)))/864e5);
  return days<=0?clock(d):days===1?'Yesterday':days<7?d.toLocaleDateString([],{weekday:'short'}):d.toLocaleDateString([],{day:'numeric',month:'short'});
}
function times(){
  for(const t of document.querySelectorAll('main>section li[data-s] time')){
    const d=new Date(t.dateTime);if(!isNaN(d))t.textContent=activeList&&activeList.contains(t)?day(t,d):clock(d)}
}
// Like a query refetched on window focus: coming back to Home shows what was published meanwhile.
// The server's markup is compared, since the script reshapes the rows it shows.
const served=m=>[...m.querySelectorAll(':scope>section')].map(s=>s.outerHTML).join('')+m.dataset.today;
let shown=served(main),loadedAt=performance.now(),loading=false;
async function refresh(){
  if(document.hidden||loading||performance.now()-loadedAt<1000)return;
  loading=true;loadedAt=performance.now();
  // A switch of view while this loads asks again for the new view, or its answer could drop the way back.
  const asked=view;let stale=false;
  try{
    // The view shown, so the switch comes back with a way out even when its last archived page has left.
    const r=await fetch(base+'/'+(view==='archived'?'?archived':''),{cache:'no-store'});if(!r.ok)return;
    const next=new DOMParser().parseFromString(await r.text(),'text/html').querySelector('main');
    if(view!==asked){stale=true;return}
    if(!next||served(next)===shown)return;
    // Going from no pages to some, or back, changes the whole page around the search box.
    if(!next.querySelector('#q'))return location.reload();
    shown=served(next);
    const was=document.activeElement,href=was&&was.closest('main>section')&&was.getAttribute('href');
    for(const s of main.querySelectorAll(':scope>section'))s.remove();
    none.before(...next.querySelectorAll(':scope>section'));
    main.querySelector('.lede').replaceWith(next.querySelector('.lede'));
    mark();
    main.dataset.today=next.dataset.today;activeList=document.querySelector('#active ul');
    lift();f();if(lastQ)search();
    if(href){const a=[...document.querySelectorAll('main>section li>a')].find(a=>a.getAttribute('href')===href&&!a.closest('[hidden]'));if(a)a.focus({preventScroll:true})}
  }catch(e){}finally{loading=false;if(stale){loadedAt=0;refresh()}}
}
window.addEventListener('focus',refresh);
document.addEventListener('visibilitychange',refresh);
// The browser can also restore the typed search on Back without firing input.
window.addEventListener('pageshow',e=>{lift();f();if(e.persisted)refresh()});
lift();f();
"""


def page_head(title):
    with open(os.path.join(os.path.dirname(__file__), "assets", "favicon.html")) as file:
        favicon = file.read()
    return ('<!doctype html><html lang="en"><meta charset="utf-8">'
            f'<title>{html.escape(title)}</title>{favicon}'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<style>{INDEX_CSS}</style>")


def display_root():
    home = os.path.expanduser("~")
    return "~" + ROOT[len(home):] if ROOT == home or ROOT.startswith(home + os.sep) else ROOT


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def index_row(p, active=False, shared_title=False):
    title, slug = p["title"], p["slug"]
    notes = []
    if p["kind"] == "dir":
        notes.append(f'folder · {plural(p["count"], "page")}')
    if p["size"] and p["size"] >= 1 << 20:
        notes.append(fmt_size(p["size"]))
    chips = "".join(f'<span class="k">{html.escape(note)}</span>' for note in notes)
    state, words, agent = p.get("state"), "", ""
    # The title names the page; the slug only tells apart two pages that share one.
    lines = [slug] if shared_title and slug != title else []
    if state:
        label, cls = state_label(state)
        if label:
            chips = f'<span class="st {cls}">{html.escape(label)}</span>' + chips
            words += " " + label.lower()
        if state["holder"]:
            lines.append(f"Picked up by {agent_name(state['holder'])}")
            words += " " + lines[-1].lower()
        if state["archived"]:
            chips += '<span class="vs arch">Archived</span>'
            words += " archived"
        elif state["last_agent"]:
            # Whether a reply is new depends on this browser, so the script decides.
            agent = f' data-agent="{state["last_agent"]}"'
            chips = '<span class="st new" hidden>New reply</span>' + chips
    if p.get("seen"):
        # After the comment chips, and quieter: a new version is news, but not a request.
        label = SEEN_LABELS[p["seen"]]
        at = chips.find('<span class="k">')
        at = len(chips) if at < 0 else at
        chips = chips[:at] + f'<span class="vs {p["seen"]}">{label}</span>' + chips[at:]
        words += " " + label.lower()
    sub = '<span class="s">' + "".join(f"<span>{html.escape(line)}</span>" for line in lines) + "</span>" if lines else ""
    stamp = fmt_ts(p["updated"])
    search = html.escape(f'{slug} {title} {p["updated_date"]}{words}'.lower())
    # The script rewrites the time in this device's 12- or 24-hour format; the server's text is the fallback.
    return (f'<li data-s="{search}" data-slug="{html.escape(slug)}"{agent}><a href="{html.escape(p["url"])}">'
            f'<span class="t"><span class="tt">{html.escape(title)}</span>{chips}</span>'
            f'<time datetime="{stamp.replace(" ", "T")}" title="{stamp}">'
            f'{relative_day(p["updated"]) if active else p["updated_time"]}</time>{sub}</a></li>')


SEEN_LABELS = {"new": "New", "updated": "Updated"}


def state_label(s):
    # One chip per row; who holds the page is a quieter line, and a new reply (decided per browser) wins.
    if s["open"]:
        return f"{s['open']} open", "wait"
    if s["done"]:
        return "Done", "done"
    return None, None


def render_index(pages, base_path="", view="open"):
    """Home. Every row is on the page, so typing finds archived pages too; the switch only says which
    day groups show when the search box is empty. view is where a link (?archived) asked to start."""
    shelved = [p for p in pages if archived(p)]
    view = "archived" if view == "archived" else "open"
    # The server's date, so Active rows count days on the same clock as the day groups.
    parts = [page_head(HOME), f'<main data-today="{datetime.now():%Y-%m-%d}" data-base="{html.escape(base_path)}"'
             f' data-view="{view}"><h1>{HOME}</h1>' + lede(len(pages), len(shelved), view)]
    if not pages:
        parts.append('<div class="empty"><strong>No pages yet</strong>'
                     f'Write a page to <code>{html.escape(display_root())}/&lt;slug&gt;/index.html</code> '
                     "and it shows up here, newest first.</div></main>")
        return "".join(parts)
    parts.append('<div class="find"><input id="q" type="search" placeholder="Search pages and comments" '
                 'aria-label="Search pages and comments" autocomplete="off" autocapitalize="off" spellcheck="false" '
                 f'enterkeyhint="go" autofocus><span id="n" aria-live="polite">'
                 f'{plural(len(shelved) if view == "archived" else len(pages) - len(shelved), "page")}</span></div>'
                 '<div id="results" hidden><section id="gPages" hidden><h2 class="day">Pages<small></small></h2>'
                 '<ul class="pages"></ul></section><section id="gMent" hidden><h2 class="day">Mentions<small></small></h2>'
                 '<ul class="hits"></ul><p class="note" hidden></p></section></div>')
    # Pages waiting on an agent come first, out of the day groups; the script adds unseen replies.
    titles = collections.Counter(p["title"] for p in pages)
    row = lambda p, active=False: index_row(p, active, titles[p["title"]] > 1)
    active = sorted((p for p in pages if needs_attention(p)),
                    key=lambda p: p["state"]["active"] or p["updated"], reverse=True)
    parts.append(f'<section class="active" id="active" data-view="open"{"" if active and view == "open" else " hidden"}>'
                 '<h2 class="day">Active'
                 f'<small>{plural(len(active), "page")}</small></h2><ul class="pages">'
                 + "".join(row(p, True) for p in active) + "</ul></section>")
    today = datetime.now().date()
    for kind, listed in (("open", [p for p in pages if not needs_attention(p) and not archived(p)]), ("archived", shelved)):
        for date, group in itertools.groupby(listed, key=lambda p: p["updated_date"]):
            group = list(group)
            day = datetime.fromtimestamp(group[0]["updated"]).date()
            label = {0: "Today", 1: "Yesterday"}.get((today - day).days, day.strftime("%A"))
            # The other view's groups are on the page too, for search, but start hidden.
            parts.append(f'<section data-view="{kind}"{"" if kind == view else " hidden"}><h2 class="day">{label} <span>{date}</span>'
                         f'<small>{plural(len(group), "page")}</small></h2>'
                         '<ul class="pages">' + "".join(row(p) for p in group) + "</ul></section>")
    parts.append(f'<div id="nothing" class="empty"{"" if view == "archived" and not shelved else " hidden"}><strong>Nothing archived yet</strong>'
                 'Archive a page with the box button in its header. It stays searchable here, and anything'
                 ' new on it brings it back.</div>')
    parts.append('<div id="none" class="empty" hidden><strong>Nothing matches “<b></b>”</strong>'
                 'Try fewer words, or the start of a word.<br><button type="button">Clear search</button></div>'
                 f"</main><script>{INDEX_JS}</script>")
    return "".join(parts)


def lede(total, archived_count, view):
    """The line under the title. Once a page is archived it becomes the switch: the view shown in dark
    text, the other one a quiet link. Plain links, so reload and Back keep the view; the script switches
    in place."""
    root = f"<code>{html.escape(display_root())}</code>"
    if not archived_count and view != "archived":
        return f'<p class="lede">{plural(total, "page")} in {root}</p>'
    current = ' aria-current="page"'
    links = "".join(f'<a href="{href}" data-v="{v}"{current if v == view else ""}>{label} <span>{count}</span></a>'
                    for v, href, label, count in (("open", "./", "Open", total - archived_count),
                                                  ("archived", "?archived", "Archived", archived_count)))
    return f'<p class="lede view">{links}{root}</p>'


def render_listing(rel, full, base_path="", folder_url=None):
    folder_url = folder_url or (lambda path: f"{base_path}/files/{urllib.parse.quote(path)}/")
    entries = []
    for name in os.listdir(full):
        if name.startswith("."):
            continue
        path = os.path.join(full, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        isdir = os.path.isdir(path)
        title = page_title(path) if not isdir and name.lower().endswith((".html", ".htm")) else None
        entries.append((not isdir, name.lower(), name, isdir, st, title))
    entries.sort()
    rows = []
    for _, _, name, isdir, st, title in entries:
        shown = name + "/" if isdir else name
        label = title if title and title != name else shown
        sub = f'<span class="s">{html.escape(shown)}</span>' if label != shown else ""
        size = "" if isdir else f'<span class="z">{fmt_size(st.st_size)}</span>'
        stamp = fmt_ts(st.st_mtime)
        rows.append(f'<li><a href="{urllib.parse.quote(name)}{"/" if isdir else ""}"><span class="t">{html.escape(label)}</span>'
                    f'<time datetime="{stamp.replace(" ", "T")}">{stamp}</time>{sub}{size}</a></li>')
    segments = rel.split("/")
    crumbs = [f'<a href="{base_path}/">{HOME}</a>'] + [
        f'<a href="{folder_url("/".join(segments[:i + 1]))}">{html.escape(segment)}</a>'
        for i, segment in enumerate(segments[:-1])]
    body = ('<ul class="files">' + "".join(rows) + "</ul>" if rows
            else '<p class="empty">This folder is empty.</p>')
    return (page_head(rel) + f'<main><nav class="crumbs" aria-label="Breadcrumb">{"".join(crumbs)}</nav>'
            f'<h1>{html.escape(segments[-1])}/</h1><p class="lede">{plural(len(rows), "item")}</p>'
            + body + "</main>")


SHELL_JS = r"""
// Links that leave show-me open in a new tab, so the page stays where it is. This is decided at click time,
// so links a page adds later count too, and it runs in framed pages as well.
(function(){
if(window.__servedHtmlLinks)return;window.__servedHtmlLinks=1;
const base=new URL(document.currentScript.src).pathname.replace(/\/_shell\.js$/,'');
const ours=u=>u.origin===location.origin&&(!base||u.pathname===base||u.pathname.startsWith(base+'/'));
// nodeType, not instanceof Element: a page may declare its own Element, or move in a link from another frame.
const hrefOf=n=>n&&n.nodeType===1&&(n.localName==='a'||n.localName==='area')&&
  (n.getAttribute('href')??n.getAttributeNS('http://www.w3.org/1999/xlink','href'));
// A frame sandboxed without popups would swallow the new tab, so its links keep navigating the frame. A sandbox
// can sit on any frame up the chain, and one this page cannot look at counts as one.
let noPopups=false;
try{for(let w=window;w!==w.top;w=w.parent){const f=w.frameElement;
  if(!f||f.hasAttribute('sandbox')&&!f.sandbox.contains('allow-popups')){noPopups=true;break}}}catch{noPopups=true}
const active=()=>!navigator.userActivation||navigator.userActivation.isActive;
// download works on the page's own origin only; elsewhere the browser ignores it and navigates.
const leaves=a=>{if(a.hasAttribute('target')||document.querySelector('base[target]'))return false;
  let u;try{u=new URL(hrefOf(a),a.baseURI)}catch{return false}
  return /^https?:$/.test(u.protocol)&&!ours(u)&&!(a.hasAttribute('download')&&u.origin===location.origin)};
// Capture on window sees the click first, even one the page stops, but only picks the link. The target goes on
// as the click ends, after the page's own handlers: they never see it, and a click they cancel, or hold past the
// reader's gesture (a confirm dialog), navigates in place as it would without show-me.
addEventListener('click',e=>{
if(noPopups||e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
// Without the reader's gesture the browser blocks a new tab, so a page navigating by itself keeps doing so.
if(!active())return;
const path=e.composedPath(),a=path.find(hrefOf);
if(!a||!leaves(a))return;
const done=new AbortController();let set=null;
// Added now, this listener runs last on every node of the path, and stopPropagation still runs the rest of the
// node it is called on, so the copy on the last node the click reaches acts.
const last=()=>{
  if(!(e.cancelBubble||e.currentTarget===window||!e.bubbles)||e.defaultPrevented||!active()||!leaves(a))return;
  const rel=a.getAttribute('rel'),tokens=new Set((rel||'').split(/\s+/).filter(Boolean));
  tokens.add('noopener');tokens.add('noreferrer');
  set={rel,merged:[...tokens].join(' ')};
  a.setAttribute('target','_blank');a.setAttribute('rel',set.merged);
};
for(const n of path)n.addEventListener('click',last,{signal:done.signal});
// The browser reads the target as the click ends. Putting back only what is still the shell's keeps the link
// plain for later clicks or a new href, and keeps whatever the page wrote since.
setTimeout(()=>{done.abort();if(!set)return;
  if(a.getAttribute('target')==='_blank')a.removeAttribute('target');
  if(a.getAttribute('rel')===set.merged)set.rel===null?a.removeAttribute('rel'):a.setAttribute('rel',set.rel)});
},true);
})();
(function(){
const HOME=__HOME__;
// A served page shown inside another page's frame is part of that page: it gets no header of its own.
if(window.__servedHtmlShell||window.top!==window)return;window.__servedHtmlShell=1;
const base=new URL(document.currentScript.src).pathname.replace(/\/_shell\.js$/,''),servedVersion=Number(document.currentScript.dataset.version)||null;
const host=document.createElement('div');host.id='served-html-shell';
const root=host.attachShadow({mode:'open'});
root.innerHTML=`<style>
:host{all:initial;position:fixed;top:0;left:0;z-index:2147483000;color-scheme:light;
--bg:#fff;--fg:#14171a;--mut:#5d6b7a;--line:#e3e8ef;--hover:#f3f5f8;--cur:#fdf0e8;--accent:#c2410c;--glass:#fffffffa;
font:14px/1.4 ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--fg)}
:host([data-scheme=dark]){color-scheme:dark;--bg:#0f1418;--fg:#eef2f6;--mut:#9aa8b6;--line:#2c3944;--hover:#18212a;--cur:#2b1f17;--accent:#fb923c;--glass:#11181dfa}
*{box-sizing:border-box}
button{all:unset;box-sizing:border-box;cursor:pointer}
svg{display:block;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
#bar{position:fixed;top:0;left:0;width:var(--vw,100vw);padding-top:env(safe-area-inset-top);background:var(--glass);border-bottom:1px solid var(--line);
-webkit-backdrop-filter:saturate(1.5) blur(14px);backdrop-filter:saturate(1.5) blur(14px)}
#row{display:flex;align-items:center;gap:4px;height:48px;padding:0 max(6px,env(safe-area-inset-right)) 0 max(4px,env(safe-area-inset-left))}
#back{flex:none;display:flex;align-items:center;gap:1px;height:40px;padding:0 10px 0 4px;border-radius:10px;color:var(--accent);font-weight:600;font-size:15px;text-decoration:none}
#back svg{width:20px;height:20px;stroke-width:2.2}
#title{flex:1;min-width:0;display:flex;align-items:center;justify-content:center;gap:5px;height:40px;padding:0 8px;border-radius:10px;font-size:15px;font-weight:650;color:var(--fg)}
#title span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#title svg{flex:none;width:12px;height:12px;color:var(--mut);stroke-width:2.4;transition:transform .2s ease}
#title:not([aria-haspopup]){cursor:default}#title:not([aria-haspopup]) svg{display:none}
#title[aria-expanded=true] svg{transform:rotate(180deg)}
#tab{flex:none;display:flex;align-items:center;gap:5px;min-width:40px;height:40px;padding:0 9px;border-radius:10px;color:var(--fg);font-size:13.5px;font-weight:600;font-variant-numeric:tabular-nums}
#tab[hidden]{display:none}
#tab svg{width:17px;height:17px}
#vh{padding-left:10px;font-size:16px;font-weight:650}
#arc{flex:none;display:flex;align-items:center;justify-content:center;gap:6px;min-width:40px;height:40px;padding:0 9px;border-radius:10px;color:var(--mut);font-size:13.5px;font-weight:600}
#arc[hidden],#note[hidden]{display:none}
#arc svg{width:17px;height:17px;stroke-width:1.6;stroke-linejoin:round}
#arc span{display:none}
#arc[data-archived]{color:var(--fg);background:var(--hover)}
#arc[data-archived] #lid{fill:currentColor}
#arc[aria-busy=true]{opacity:.5;pointer-events:none}
@media (min-width:760px){#arc span{display:inline}#arc{padding:0 11px 0 9px}}
#note{position:fixed;top:calc(var(--top,48px) + 8px);right:max(8px,env(safe-area-inset-right));display:flex;align-items:center;gap:2px;min-height:44px;padding:0 4px 0 14px;
background:var(--bg);border:1px solid var(--line);border-radius:12px;box-shadow:0 8px 28px #00000026;font-size:14px;font-weight:550;animation:drop .18s ease-out}
#note:not(:has(button)){padding-right:14px}
#note button{height:36px;padding:0 10px;border-radius:8px;color:var(--accent);font-weight:600}

@media (min-width:760px){#title{justify-content:flex-start;padding-left:10px}#row{gap:8px;padding-left:max(10px,env(safe-area-inset-left))}}
#toc{position:relative;display:flex;gap:2px;overflow-x:auto;overscroll-behavior-x:contain;scrollbar-width:none;height:38px;margin-top:-4px;
padding:0 max(10px,env(safe-area-inset-right)) 0 max(10px,env(safe-area-inset-left));scroll-padding:0 48px}
#toc::-webkit-scrollbar{display:none}
#toc[hidden],.rail[hidden]{display:none}
#toc a{flex:none;display:flex;align-items:center;gap:6px;max-width:16em;height:38px;padding:0 10px;color:var(--mut);font-size:14px;font-weight:500;text-decoration:none;white-space:nowrap;border-radius:8px}
#toc a span{overflow:hidden;text-overflow:ellipsis}
#toc a[aria-current]{color:var(--fg)}
#toc a.l3{display:none}
#ink{position:absolute;left:0;bottom:0;width:100px;height:2.5px;border-radius:2px 2px 0 0;background:var(--accent);transform-origin:0 0;opacity:0;pointer-events:none;
transition:transform .28s cubic-bezier(.2,.7,.2,1),opacity .2s}
.rail{position:fixed;left:max(16px,env(safe-area-inset-left));width:var(--rail-w,220px);max-height:calc(100vh - var(--top) - 40px);max-height:calc(100dvh - var(--top) - 40px);overflow:auto;overscroll-behavior:contain;
top:calc(var(--top) + 28px);padding:0 0 0 2px;scrollbar-width:thin}
.rail a{position:relative;display:flex;gap:7px;padding:5px 10px 5px 14px;color:var(--mut);font-size:13.5px;line-height:1.35;text-decoration:none;border-radius:6px}
.rail a.l3{display:none;padding-left:28px;font-size:13px}.rail a.l3.kid{display:flex}
.rail a::before{content:"";position:absolute;left:0;top:4px;bottom:4px;width:2px;border-radius:2px;background:var(--line)}
.rail a[aria-current]{color:var(--fg);font-weight:550}
.rail a[aria-current]::before{background:var(--accent)}
.rail a.on-path:not([aria-current]){color:var(--fg)}
#out{position:fixed;inset:0 auto 0 0;width:var(--vw,100%);height:100%;max-width:none;max-height:none;margin:0;padding:0;border:0;background:transparent;color:inherit;overflow:hidden;overflow:clip}
#out::backdrop{background:transparent}
#oscrim{position:absolute;inset:0;background:#0b0f1340;touch-action:none;animation:fade .15s ease-out}
#opanel{position:absolute;top:calc(var(--top) - 2px);left:max(8px,env(safe-area-inset-left));right:max(8px,env(safe-area-inset-right));max-height:min(70vh,calc(100vh - var(--top) - 24px));max-height:min(70dvh,calc(100dvh - var(--top) - 24px));
overflow:auto;overscroll-behavior:contain;padding:6px;background:var(--bg);border:1px solid var(--line);border-radius:14px;box-shadow:0 12px 40px #00000033;animation:drop .18s ease-out}
@media (min-width:760px){#opanel{left:50%;right:auto;width:440px;transform:translateX(-50%)}}
@keyframes drop{from{opacity:0;translate:0 -6px}}
#opanel a{display:flex;gap:8px;min-height:42px;align-items:center;padding:6px 12px;border-radius:9px;color:var(--fg);font-size:15px;font-weight:550;text-decoration:none}
#opanel a.l3{padding-left:30px;color:var(--mut);font-size:14px;font-weight:450;min-height:38px}
#opanel a[aria-current]{background:var(--cur);box-shadow:inset 3px 0 var(--accent)}
dialog{position:fixed;inset:0;width:100%;height:100%;max-width:none;max-height:none;margin:0;padding:0;border:0;background:transparent;color:inherit;overflow:hidden;overflow:clip}
dialog::backdrop{background:transparent}
#scrim{position:absolute;inset:0;background:#0b0f1366;touch-action:none;animation:fade .2s ease-out}
#panel{position:absolute;top:0;bottom:0;right:0;overscroll-behavior:contain;width:calc(min(340px,86vw) + env(safe-area-inset-right));display:flex;flex-direction:column;
padding:env(safe-area-inset-top) env(safe-area-inset-right) 0 0;background:var(--bg);border-left:1px solid var(--line);box-shadow:0 0 40px #00000040;animation:slide .22s ease-out}
@keyframes slide{from{transform:translateX(100%)}}
@keyframes fade{from{opacity:0}}
#top{display:flex;align-items:center;justify-content:space-between;gap:4px;padding:6px 6px 0 8px}
#ttl{margin:0;padding:0 16px 6px;font-size:15px;font-weight:650;line-height:1.35;overflow-wrap:anywhere}
#x{display:grid;place-items:center;width:44px;height:44px;border-radius:10px;color:var(--mut)}
#x svg{width:18px;height:18px}
@media (hover:hover){#arc:hover,#note button:hover,#tab:hover,#back:hover,#title[aria-haspopup]:hover,#toc a:hover,.rail a:hover,#opanel a:hover{background:var(--hover)}#x:hover,a.v:hover{background:var(--hover)}a.v[aria-current]:hover{background:var(--cur)}}
#arc:focus-visible,#note button:focus-visible,#back:focus-visible,#title:focus-visible,#toc a:focus-visible,.rail a:focus-visible,#opanel a:focus-visible,#tab:focus-visible,#x:focus-visible,a.v:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
@media (prefers-reduced-motion:reduce){#ink,#title svg{transition:none}#panel,#scrim,#opanel,#oscrim,#note{animation:none}}
#vers{flex:1;overflow:auto;overscroll-behavior:contain;padding:0 8px calc(16px + env(safe-area-inset-bottom))}
#vers[hidden]{display:none}
a.v{display:grid;grid-template-columns:28px minmax(0,1fr) auto;column-gap:10px;align-items:baseline;min-height:44px;padding:8px 10px;border-radius:8px;color:var(--fg);text-decoration:none}
a.v b{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;overflow-wrap:anywhere;font-weight:500}
a.v .n{color:var(--mut);font-size:12.5px;font-variant-numeric:tabular-nums}
a.v small{grid-column:2;margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--mut);font-size:12.5px}
a.v .cm{grid-column:3;grid-row:1;color:var(--mut);font-size:12.5px;white-space:nowrap;font-variant-numeric:tabular-nums}
a.v .tag{margin-left:6px;color:var(--mut);font-size:12px;font-weight:600}
a.v[aria-current]{background:var(--cur);box-shadow:inset 3px 0 var(--accent)}
#wc{flex:none;display:flex;align-items:center;justify-content:space-between;gap:10px;min-height:44px;margin:0 8px 6px;padding:0 12px;border-radius:10px;background:var(--hover);color:var(--accent);font-weight:600;text-decoration:none}
#wc[hidden]{display:none}
#wc small{color:var(--mut);font-size:12.5px;font-weight:500;white-space:nowrap}
#wc:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
@media print{#bar,.rail,#note{display:none}}
</style>
<header id="bar"><div id="row">
<a id="back" href="${base}/" title="All pages"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3.5 5.5 8l4.5 4.5"/></svg>${HOME}</a>
<button id="title" type="button"><span></span><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6.5 8 10.5l4-4"/></svg></button>
<button id="arc" type="button" title="Archive" aria-label="Archive" hidden><svg viewBox="0 0 16 16" aria-hidden="true"><path id="lid" d="M2.5 3.5h11v3h-11z"/><path d="M3.5 6.5v6h9v-6"/><path d="M6.6 9.3h2.8"/></svg><span>Archive</span></button>
<button id="tab" type="button" title="Versions" aria-label="Versions" aria-haspopup="dialog" aria-expanded="false" hidden><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.6 8a5.4 5.4 0 1 0 1.6-3.8"/><path d="M2.5 2.5v2.6h2.6"/><path d="M8 5v3.2l2.2 1.4"/></svg><span id="vn"></span></button></div>
<nav id="toc" aria-label="Sections" hidden><span id="ink"></span></nav></header>
<div id="note" role="status" hidden></div>
<nav class="rail" id="rail" aria-label="Sections" hidden></nav>
<dialog id="out" aria-label="Sections" autofocus><div id="oscrim"></div><div id="opanel"></div></dialog>
<dialog id="d" aria-label="Versions" autofocus><div id="scrim"></div>
<div id="panel"><div id="top"><span id="vh">Versions</span><button id="x" type="button" aria-label="Close"><svg viewBox="0 0 16 16"><path d="M3.5 3.5l9 9M12.5 3.5l-9 9"/></svg></button></div>
<h2 id="ttl"></h2>
<a id="wc" hidden></a>
<div id="vers"></div></div></dialog>`;
const $=s=>root.querySelector(s);const dialog=$('#d'),tab=$('#tab');
let versions=[];
// The page this header sits on, and the saved version it shows (n is null on the live page).
const here=(()=>{const p=location.pathname;
for(const [pre,saved] of [[base+'/files/',false],[base+'/v/',true]]){if(!p.startsWith(pre))continue;
const parts=p.slice(pre.length).split('/'),slug=decodeURIComponent(parts[0]||''),n=saved?Number(parts.splice(1,1)[0])||null:null;
return slug&&!slug.startsWith('.')?{slug,n,live:base+'/files/'+encodeURIComponent(slug)+(slug.endsWith('.html')?'':'/')}:null}
return null})();
const clock=d=>d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
// "Today 22:23", "Mon 09:10", "12 Oct 09:10": a version list is mostly one day, so the date need not repeat.
function stamp(ts){const d=new Date(ts*1000),now=new Date(),days=Math.round((new Date(now.getFullYear(),now.getMonth(),now.getDate())-new Date(d.getFullYear(),d.getMonth(),d.getDate()))/864e5);
return (days<=0?'Today':days===1?'Yesterday':days<7?d.toLocaleDateString([],{weekday:'short'}):d.toLocaleDateString([],{day:'numeric',month:'short'}))+' '+clock(d)}
function esc(t){return String(t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
let loadedAt=0;
async function loadVersions(){
if(!here)return;loadedAt=performance.now();
try{const r=await fetch(base+'/api/versions?page='+encodeURIComponent(here.slug),{cache:'no-store'});
if(!r.ok)return;versions=(await r.json()).versions||[];renderVersions()}catch(error){}}
// Like an artifact's version picker: the newest is the live page, older ones open their saved copy.
// The label names a version when it has one; otherwise its time does, and the newest is Latest.
// What changed in the version on screen, against the one saved before it; other pairs are picked there.
function renderVersions(){
const at=here&&(here.n||servedVersion),prev=at&&versions.find(v=>v.n<at),wc=$('#wc');
if(prev){wc.href=base+'/changes/'+encodeURIComponent(here.slug)+'/?from='+prev.n+'&to='+at;
wc.innerHTML='<span>What changed in v'+at+' ›</span><small>since v'+prev.n+'</small>'}
wc.hidden=!prev;
// One version has nothing to pick between, so the button only shows from two.
tab.hidden=versions.length<2;
if(versions.length){const n='v'+(at||versions[0].n);$('#vn').textContent=n;tab.setAttribute('aria-label','Versions, '+n)}
$('#vers').innerHTML=versions.map((v,i)=>{const cur=at===v.n?' aria-current="page"':'';
const name=v.label?esc(v.label)+(i===0?'<span class="tag">latest</span>':''):i===0?'Latest':stamp(v.created);
return '<a class="v" href="'+esc(i===0?here.live:v.url)+'"'+cur+'><span class="n">v'+v.n+'</span><b>'+name+'</b>'
+(v.comments?'<span class="cm">'+v.comments+(v.comments>1?' comments':' comment')+'</span>':'')
+(v.label||i===0?'<small>'+stamp(v.created)+'</small>':'')+'</a>'}).join('')}
// Panels open with focus on the dialog itself and scroll only their own list. Focusing or scrolling to
// something still off screen mid-slide makes the browser scroll to it, and Safari pans the whole page.
function centre(box,el){box.scrollTop+=el.getBoundingClientRect().top-box.getBoundingClientRect().top-(box.clientHeight-el.offsetHeight)/2}
function settled(el,then){const a=el.getAnimations?el.getAnimations():[];Promise.all(a.map(x=>x.finished)).then(then,then)}
function open(){
// Inert while it slides, so Safari before 18.2, which ignores autofocus on a dialog, has nothing off screen to focus.
if(!dialog.open){const p=$('#panel');p.inert=true;try{dialog.showModal()}catch(error){dialog.setAttribute('open','')}
settled(p,()=>{p.inert=false;if(dialog.open&&(!root.activeElement||root.activeElement===dialog))$('#x').focus({preventScroll:true})})}
tab.setAttribute('aria-expanded','true');
const cur=$('#vers [aria-current]');if(cur)centre($('#vers'),cur);
return loadVersions()}
function close(){if(dialog.open)dialog.close()}
dialog.addEventListener('close',()=>{tab.setAttribute('aria-expanded','false');tab.focus({preventScroll:true})});
tab.onclick=open;$('#x').onclick=close;$('#scrim').onclick=close;
document.addEventListener('keydown',e=>{if(e.key==='Escape')close()});
// Coming back to the window looks again, so a version saved meanwhile shows up.
// Archive: only a browser that may comment sees it, and only on a page. Archiving deletes nothing,
// so there is no confirm; the note offers Undo, and after it goes the button itself undoes.
// gen goes up when a press starts and when it ends, so a state read that started before or during it can
// never undo what it did.
const arc=$('#arc'),note=$('#note');let archived=false,noteTimer=0,gen=0;
function setArc(on){archived=on;arc.toggleAttribute('data-archived',on);const w=on?'Unarchive':'Archive';
arc.title=w;arc.setAttribute('aria-label',w);arc.querySelector('span').textContent=w}
const writeKey=()=>{try{return localStorage.getItem('served-html-key')||''}catch(e){return ''}};
async function loadArchive(){if(!here)return;const g=gen;
try{const r=await fetch(base+'/api/archive?page='+encodeURIComponent(here.slug),{cache:'no-store',headers:{'X-Served-Html-Key':writeKey()}});if(!r.ok)return;
const s=await r.json();if(!s.paired||!s.writable)return;if(g===gen)setArc(s.archived);arc.hidden=false}catch(e){}}
function noteLater(){clearTimeout(noteTimer);noteTimer=setTimeout(()=>{if(note.matches(':hover')||note.contains(root.activeElement))return noteLater();note.hidden=true},6000)}
// undo is the state to go back to, fixed now: a refresh meanwhile may have changed the button's state.
function say(text,undo){note.replaceChildren(text);
if(undo!=null){const b=document.createElement('button');b.type='button';b.textContent='Undo';b.addEventListener('click',()=>archive(undo,true));note.append(b)}
note.hidden=false;noteLater()}
async function archive(on,undoing){if(arc.getAttribute('aria-busy')==='true')return;gen++;arc.setAttribute('aria-busy','true');
try{const r=await fetch(base+'/api/archive',{method:'POST',headers:{'Content-Type':'application/json','X-Served-Html':'1','X-Served-Html-Key':writeKey()},body:JSON.stringify({page:here.slug,archived:on})});
if(!r.ok)throw new Error(r.status);setArc((await r.json()).archived);
// Something new can land between the archive and the answer, and then the page is open after all.
if(archived!==on)say('Not archived: something new just came in.',null);else say(on?'Archived':'Unarchived',undoing?null:!on)}
catch(e){say(on?'Could not archive. Try again.':'Could not unarchive. Try again.',null)}
finally{gen++;arc.removeAttribute('aria-busy')}}
arc.addEventListener('click',()=>archive(!archived,false));
function refocused(){if(!document.hidden&&performance.now()-loadedAt>1000){loadVersions();loadArchive()}}
window.addEventListener('focus',refocused);
document.addEventListener('visibilitychange',refocused);
// The header: a way home, the page's title, and the page's sections built from its own headings.
const bar=$('#bar'),toc=$('#toc'),rail=$('#rail'),out=$('#out'),opanel=$('#opanel'),titleBtn=$('#title'),docEl=document.documentElement;
let ink=$('#ink');
const reduced=()=>!!(window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches);
const pageTitle=(document.title||'').trim()||(here?here.slug:HOME);
$('#ttl').textContent=pageTitle;titleBtn.firstChild.textContent=pageTitle;
// The page's own spacing, read once before the header adds to it.
const cs0=getComputedStyle(docEl),pad0=parseFloat(cs0.paddingTop)||0,sp0=parseFloat(cs0.scrollPaddingTop)||0;
const sheet=document.createElement('style');sheet.id='served-html-shell-style';
// A page that fills the window itself and scrolls inside (an app or slide layout) is fitted below the
// header instead of pushed down, or its bottom edge would fall off screen where nothing can scroll to it.
const bs0=document.body?getComputedStyle(document.body):null,fills=/hidden|clip/.test(cs0.overflowY+' '+(bs0?bs0.overflowY:''));
sheet.textContent='html{padding-top:calc('+pad0+'px + var(--served-html-top,0px))!important;scroll-padding-top:calc('+sp0+'px + var(--served-html-top,0px) + 12px)!important}'
+(fills?'html{box-sizing:border-box!important;height:100%!important}body{max-height:100%!important}':'')
+'@media print{html{padding-top:'+pad0+'px!important}}';
(document.head||docEl).appendChild(sheet);
const ours=e=>!!(e&&e.closest&&e.closest('[id^="served-html-"]'));
// Fixed and sticky bars the page pins to the top would sit under the header: they move down by its height.
// Only elements a rule or inline style pins are looked at, so this stays cheap on large pages.
let H=0,ownNav=false,pinSels=null,sheetCount=-1;
const shifted=new Map();
function pinCandidates(){
if(document.styleSheets.length!==sheetCount){sheetCount=document.styleSheets.length;pinSels=new Set();
const walk=rules=>{for(const r of rules){try{if(r.style&&/^(fixed|sticky|-webkit-sticky)$/.test(r.style.position)&&r.selectorText)pinSels.add(r.selectorText);if(r.cssRules)walk(r.cssRules)}catch(e){}}};
for(const sh of document.styleSheets){if(sh.ownerNode===sheet)continue;try{walk(sh.cssRules)}catch(e){}}}
const found=new Set(document.querySelectorAll('[style*="fixed"],[style*="sticky"]'));
for(const sel of pinSels){try{document.querySelectorAll(sel).forEach(e=>found.add(e))}catch(e){}}
return found}
// The top the page asked for, or null for auto, a percentage or anything not in pixels.
function askedTop(el){
if(el.computedStyleMap){try{const v=el.computedStyleMap().get('top');return v&&v.unit==='px'?v.value:null}catch(e){return null}}
const r=el.getBoundingClientRect();return r.top>innerHeight/2?null:parseFloat(getComputedStyle(el).top)}
function insideScroller(el){for(let a=el.parentElement;a&&a!==document.body&&a!==docEl;a=a.parentElement){const s=getComputedStyle(a);if(!/^(visible|clip)$/.test(s.overflowY)||!/^(visible|clip)$/.test(s.overflowX))return true}return false}
function boxedFixed(el){for(let a=el.parentElement;a&&a!==docEl;a=a.parentElement){const s=getComputedStyle(a);if(s.transform!=='none'||s.filter!=='none'||s.perspective!=='none'||/paint|layout|strict|content/.test(s.contain||'')||/transform|filter/.test(s.willChange))return true}return false}
function offsetPage(){
const seen=new Set();let nav=false;
for(const el of pinCandidates()){
if(ours(el))continue;const pos=getComputedStyle(el).position;if(!/fixed|sticky/.test(pos))continue;
const rec=shifted.get(el),t=askedTop(el);if(t===null)continue;
const orig=rec&&Math.abs(t-rec.set)<.5?rec.orig:t;
if(orig>=120||(pos==='fixed'?boxedFixed(el):insideScroller(el)))continue;
const set=orig+H,inline=rec?rec.inline:el.style.getPropertyValue('top');if(!rec||rec.set!==set)el.style.setProperty('top',set+'px');
shifted.set(el,{orig,set,inline});seen.add(el);
if(el.querySelectorAll('a[href^="#"]').length>=3)nav=true}
for(const [el,rec] of shifted)if(!seen.has(el)){if(el.isConnected&&el.style.getPropertyValue('top')===rec.set+'px')el.style.setProperty('top',rec.inline);shifted.delete(el)}
ownNav=nav}
// Sections: the page's h2s (or h3s, or several h1s), each with the level below it for the outline.
let secs=[],mode='none',active=-1,lock=null;
const label=h=>((h.dataset&&h.dataset.toc)||h.innerText||h.textContent||'').replace(/\s+/g,' ').trim().replace(/[.:]$/,'');
function pinned(h){for(let a=h;a&&a!==document.body;a=a.parentElement)if(/fixed|sticky/.test(getComputedStyle(a).position))return true;return false}
function collect(){
const all=[...document.querySelectorAll('h1,h2,h3')].filter(h=>!h.closest('[id^="served-html-"],dialog,template,[hidden],[aria-hidden="true"],[inert]')&&h.getClientRects().length&&label(h)&&!pinned(h));
const n=t=>all.filter(h=>h.tagName===t).length,top=n('H2')>=2?'H2':n('H3')>=2?'H3':n('H1')>=3?'H1':'';
if(!top)return [];
const sub={H1:'H2',H2:'H3'}[top];let started=false;
return all.filter(h=>{if(h.tagName===top)started=true;return started&&(h.tagName===top||h.tagName===sub)}).map(h=>({h,l:h.tagName===top?2:3,text:label(h)}))}
function railWidth(){
if(innerWidth<1100||!secs.length||ownNav)return 0;
const left=Math.min(...secs.slice(0,8).map(s=>s.h.getBoundingClientRect().left)),w=Math.min(240,left-48);
if(w<170)return 0;
// The column must be the page's margin, not something it draws there.
for(const f of [.3,.5,.7]){const e=document.elementFromPoint(16+w/2,innerHeight*f);
if(e&&e!==document.body&&e!==docEl&&!ours(e)&&e.getBoundingClientRect().width<innerWidth*.9)return 0}
return w}
const link=(s,i)=>'<a href="#" data-i="'+i+'" class="l'+s.l+'"><span>'+esc(s.text)+'</span></a>';
let built='';
function build(){
host.style.setProperty('--vw',docEl.clientWidth+'px');
const next=collect(),key=next.map(s=>s.l+s.text).join('\n');
const same=key===built&&next.every((s,i)=>secs[i]&&secs[i].h===s.h);secs=next;
const want=!secs.length||ownNav?'none':railWidth()?'rail':'tabs';
if(!same||want!==mode){built=key;mode=want;
toc.innerHTML='<span id="ink"></span>'+(mode==='tabs'?secs.map(link).join(''):'');ink=$('#ink');
rail.innerHTML=mode==='rail'?secs.map(link).join(''):'';
toc.hidden=mode!=='tabs';rail.hidden=mode!=='rail';
if(secs.length){titleBtn.setAttribute('aria-haspopup','dialog');titleBtn.setAttribute('aria-expanded',String(out.open));titleBtn.tabIndex=0}
else{titleBtn.removeAttribute('aria-haspopup');titleBtn.removeAttribute('aria-expanded');titleBtn.tabIndex=-1}
active=-1}
if(mode==='rail')rail.style.setProperty('--rail-w',railWidth()+'px');
measure();spy()}
// The header matches the page under it: a light page keeps a light header on a phone set to dark.
// A canvas reads any colour syntax the browser knows.
const ink1=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
function pageScheme(){
for(const e of [document.body,docEl]){if(!e||!ink1)continue;
ink1.clearRect(0,0,1,1);ink1.fillStyle='#0000';ink1.fillStyle=getComputedStyle(e).backgroundColor;ink1.fillRect(0,0,1,1);
const [r,g,b,a]=ink1.getImageData(0,0,1,1).data;if(a>128)return (.2126*r+.7152*g+.0722*b)/255<.5?'dark':'light'}
// No background of its own: the browser paints white unless the page allows dark and the device asks for it.
return /dark/.test(getComputedStyle(docEl).colorScheme||'')&&!!(window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches)?'dark':'light'}
function measure(){
host.dataset.scheme=pageScheme();
const h=Math.round(bar.getBoundingClientRect().height);
if(h!==H){H=h;host.style.setProperty('--top',H+'px');docEl.style.setProperty('--served-html-top',H+'px')}
// A page wider than the screen widens the phone's fixed layer too; the header keeps to the screen.
host.style.setProperty('--vw',docEl.clientWidth+'px');
offsetPage()}
// Where you are: the last section whose heading has passed under the header.
let spyFrame=0;
function spy(){spyFrame=0;if(!secs.length)return;
const line=H+28;let i=-1;
for(let k=0;k<secs.length;k++){if(secs[k].h.getBoundingClientRect().top<=line)i=k;else break}
// At the very end the last headings may never reach the line: the lowest one on screen counts.
if(innerHeight+scrollY>=docEl.scrollHeight-4)for(let k=secs.length-1;k>i;k--)if(secs[k].h.getBoundingClientRect().top<innerHeight){i=k;break}
setActive(lock!==null?lock:Math.max(i,0))}
function setActive(i){if(i===active)return;active=i;
let top=i;while(top>0&&secs[top].l===3)top--;
for(const box of [toc,rail,opanel])box.querySelectorAll('a[data-i]').forEach(a=>{const k=Number(a.dataset.i);
if(k===i||(box===toc&&k===top))a.setAttribute('aria-current','location');else a.removeAttribute('aria-current');
a.classList.toggle('on-path',k===top&&k!==i);
if(box===rail&&a.classList.contains('l3')){let t=k;while(t>0&&secs[t].l===3)t--;a.classList.toggle('kid',t===top)}});
if(mode==='tabs'){const a=toc.querySelector('a[aria-current]');if(!a)return;
const pad=10;ink.style.opacity='1';ink.style.transform='translateX('+(a.offsetLeft+pad)+'px) scaleX('+Math.max(.01,(a.offsetWidth-2*pad)/100)+')';
if(a.offsetLeft<toc.scrollLeft+40||a.offsetLeft+a.offsetWidth>toc.scrollLeft+toc.clientWidth-40)
toc.scrollTo({left:a.offsetLeft-(toc.clientWidth-a.offsetWidth)/2,behavior:reduced()?'auto':'smooth'})}
if(mode==='rail'){const a=rail.querySelector('a[aria-current]');if(a&&(a.offsetTop<rail.scrollTop||a.offsetTop>rail.scrollTop+rail.clientHeight-30))rail.scrollTop=a.offsetTop-rail.clientHeight/3}}
// A jump is a step in history, so the back button or swipe returns to where you were.
let unlock=0;
function jump(i){const s=secs[i];if(!s)return;
if(out.open)out.close();
for(let e=s.h.parentElement;e;e=e.parentElement)if(e.tagName==='DETAILS')e.open=true;
const y=Math.max(0,Math.round(s.h.getBoundingClientRect().top+scrollY-H-12));
try{history.pushState({servedHtmlJump:1},'',location.href)}catch(e){}
lock=i;setActive(i);clearTimeout(unlock);unlock=setTimeout(()=>{lock=null;spy()},reduced()?50:900);
scrollTo({top:y,behavior:reduced()?'auto':'smooth'})}
for(const box of [toc,rail,opanel])box.addEventListener('click',e=>{const a=e.target.closest&&e.target.closest('a[data-i]');if(!a)return;e.preventDefault();jump(Number(a.dataset.i))});
function openOutline(){if(!secs.length)return;
opanel.innerHTML=secs.map(link).join('');const cur=active;active=-1;setActive(cur);
try{out.showModal()}catch(e){out.setAttribute('open','')}titleBtn.setAttribute('aria-expanded','true');
const a=opanel.querySelector('a[aria-current]');if(a)centre(opanel,a);const f=a||opanel.querySelector('a');if(f)f.focus({preventScroll:true})}
titleBtn.onclick=()=>out.open?out.close():openOutline();
$('#oscrim').onclick=()=>out.close();
out.addEventListener('close',()=>{if(secs.length)titleBtn.setAttribute('aria-expanded','false');titleBtn.focus({preventScroll:true})});
addEventListener('scroll',()=>{if(!spyFrame)spyFrame=requestAnimationFrame(spy)},{passive:true});
let sizeFrame=0;addEventListener('resize',()=>{if(!sizeFrame)sizeFrame=requestAnimationFrame(()=>{sizeFrame=0;build()})});
document.addEventListener('toggle',()=>build(),true);
if(window.matchMedia)matchMedia('(prefers-color-scheme: dark)').addEventListener('change',build);
// A mouse wheel scrolls the row of sections across, as a trackpad already does.
toc.addEventListener('wheel',e=>{if(Math.abs(e.deltaY)>Math.abs(e.deltaX)&&toc.scrollWidth>toc.clientWidth){toc.scrollLeft+=e.deltaY;e.preventDefault()}},{passive:false});
// Pages that draw or reveal content later get their sections and pinned bars looked at again,
// but not for every frame of an animated drawing.
let againTimer=0;
// A style or class change matters only on a heading, on something holding headings, or on a pinned bar;
// an animation restyling one box every frame does not.
const matters=m=>{const t=m.target;if(ours(t)||t instanceof SVGElement)return false;
if(m.type!=='attributes'||m.attributeName==='hidden'||m.attributeName==='open')return true;
return /^H[1-3]$/.test(t.tagName)||shifted.has(t)||!!t.querySelector('h1,h2,h3')||/fixed|sticky/.test(getComputedStyle(t).position)};
new MutationObserver(list=>{if(againTimer||!list.some(matters))return;
againTimer=setTimeout(()=>{againTimer=0;build()},400)}).observe(docEl,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden','open']});
(document.body||document.documentElement).appendChild(host);
measure();build();addEventListener("load",build);loadVersions();loadArchive();
})();
""".replace("__HOME__", json.dumps(HOME))


def read_stamped(read, stamp):
    """The body with what it is: a rewrite during the read keeps the older revision and claims no version."""
    if stamp is None:
        return read(), None
    before = stamp()
    body = read()
    if stamp()["revision"] != before["revision"]:
        before = dict(before, version=None)
    return body, before


def inject_shell(body, base_path="", stamp=None):
    """Append the header and comments scripts to a served HTML page without touching its content.

    stamp says what the live page was when served (its revision, and the version it matches), so a
    rewrite before the first poll still shows and a comment is pinned to what the reader saw.
    """
    lo = body.lower()
    i = lo.rfind(b"</body>")
    attrs = "".join(f' data-{k}="{html.escape(str(v))}"' for k, v in (stamp or {}).items() if v is not None)
    tag = (f'<script src="{base_path}/_shell.js"{attrs} defer></script>'
           f'<script src="{base_path}/_comments.js"{attrs} defer></script>').encode()
    return body[:i] + tag + body[i:] if i >= 0 else body + tag


def parse_byte_range(value, size):
    """Return inclusive bounds, None to ignore Range, or raise for no overlap."""
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", value.strip(), re.IGNORECASE)
    if not match or not any(match.groups()):
        return None
    first, last = [part.lstrip("0") or "0" if part else "" for part in match.groups()]
    if first and last and (len(last), last) < (len(first), first):
        return None
    if size == 0 and not first and last != "0":
        return None

    def bounded_int(part):
        # Huge offsets must not hit Python's integer conversion limit.
        return min(int(part), size) if len(part) <= len(str(size)) else size

    if first:
        start = bounded_int(first)
        end = min(bounded_int(last), size - 1) if last else size - 1
    else:
        start = size - bounded_int(last)
        end = size - 1
    if start > end:
        raise ValueError("unsatisfiable range")
    return start, end


def parse_http_date(value):
    if not value or not re.fullmatch(
        r"(?:[A-Za-z]{3}, [0-9]{2} [A-Za-z]{3} [0-9]{4} [0-9:]{8} GMT|"
        r"[A-Za-z]+, [0-9]{2}-[A-Za-z]{3}-[0-9]{2} [0-9:]{8} GMT|"
        r"[A-Za-z]{3} [A-Za-z]{3} [ 0-9][0-9] [0-9:]{8} [0-9]{4})", value.strip()
    ):
        return None
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


VENDOR_LOADED = {}  # only good loads, keyed by listed names, so a fixed file is picked up without a restart


def vendor_file(name):
    """(bytes, gzipped bytes, sha256) of a vendored file, or None if it is unknown, missing or not the checked copy."""
    expected = VENDOR_FILES.get(name)
    if expected is None:
        return None
    if name in VENDOR_LOADED:
        return VENDOR_LOADED[name]
    try:
        with open(os.path.join(ASSETS, "vendor", name), "rb") as f:
            body = f.read()
    except OSError:
        return None
    digest = hashlib.sha256(body).hexdigest()
    if digest != expected:
        sys.stderr.write(f"vendor: {name} has sha256 {digest}, expected {expected}; not serving it\n")
        return None
    # Two threads may both load it the first time; they store the same bytes.
    VENDOR_LOADED[name] = body, gzip.compress(body, 9, mtime=0), digest
    return VENDOR_LOADED[name]


def etag_matches(values, etag):
    """If-None-Match: * or any listed tag, weak or strong, equal to etag."""
    tags = ",".join(values)
    return tags.strip() == "*" or any(tag.strip().removeprefix("W/") == etag for tag in tags.split(","))


def accepts_gzip(values):
    """Whether Accept-Encoding allows gzip: named with q > 0, or covered by * when gzip is not named."""
    weights = {}
    for part in ",".join(values).split(","):
        coding, *params = (p.strip() for p in part.split(";"))
        q = 1.0
        for param in params:
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    q = float(value)
                except ValueError:
                    q = 0.0
        if coding:
            weights[coding.lower()] = q
    return weights.get("gzip", weights.get("*", 0.0)) > 0


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True

    @property
    def https_backend(self):
        # Tailscale Serve terminates HTTPS and proxies to loopback; the tailnet-IP listener is plain HTTP.
        try:
            return ipaddress.ip_address(self.server_address[0]).is_loopback
        except ValueError:
            return False


class Handler(BaseHTTPRequestHandler):
    server_version = "served-html/1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def parse_request(self):
        # Before any method runs, so no route can forget it.
        if not super().parse_request():
            return False
        # Tailscale sets this itself, and removes a visitor's own copy.
        if "Tailscale-Funnel-Request" in self.headers:
            self.close_connection = True
            self.log_message("refused a request from the open internet (Tailscale Funnel)")
            self._send(403, FROM_THE_INTERNET, "text/plain; charset=utf-8")
            return False
        hosts = self.headers.get_all("Host", [])
        if own_host(hosts, self.server.server_address[1], self.connection.getsockname()[0]):
            return True
        self.close_connection = True
        self.log_message("refused Host %.200r", hosts)
        self._send(403, FOREIGN_HOST, "text/plain; charset=utf-8")
        return False

    def _send_headers(self, code, length=None, ctype=None, extra=None, cache="no-cache"):
        self.send_response(code)
        if ctype is not None:
            self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=None, cache="no-cache"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self._send_headers(code, len(body), ctype, extra, cache)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _vendor(self, name):
        found = vendor_file(name)
        if found is None:
            return self._send(404, "not found", "text/plain")
        body, packed, digest = found
        zipped = accepts_gzip(self.headers.get_all("Accept-Encoding", []))
        etag = f'"{digest[:32]}{"-gz" if zipped else ""}"'
        headers = {"ETag": etag, "Vary": "Accept-Encoding"}
        if zipped:
            headers["Content-Encoding"] = "gzip"
        if etag_matches(self.headers.get_all("If-None-Match", []), etag):
            return self._send_headers(304, extra=headers, cache=IMMUTABLE)
        return self._send(200, packed if zipped else body, "application/javascript; charset=utf-8", headers, IMMUTABLE)

    def _script(self, body):
        """An injected script: still checked on every load (no-cache), but a slow phone link revalidates with a
        304 instead of downloading it again, and gets it gzipped when it does."""
        zipped = accepts_gzip(self.headers.get_all("Accept-Encoding", []))
        etag = f'"{hashlib.sha256(body).hexdigest()[:32]}{"-gz" if zipped else ""}"'
        headers = {"ETag": etag, "Vary": "Accept-Encoding"}
        if zipped:
            headers["Content-Encoding"] = "gzip"
        if etag_matches(self.headers.get_all("If-None-Match", []), etag):
            return self._send_headers(304, extra=headers)
        return self._send(200, gzip.compress(body, mtime=0) if zipped else body,
                          "application/javascript; charset=utf-8", headers)

    def _send_file(self, file, ctype):
        stat = os.fstat(file.fileno())
        size = stat.st_size
        modified = min(int(stat.st_mtime), int(time.time()))
        etag = f'"{stat.st_dev:x}-{stat.st_ino:x}-{stat.st_mtime_ns:x}-{stat.st_ctime_ns:x}-{size:x}"'
        headers = {"Accept-Ranges": "bytes", "ETag": etag,
                   "Last-Modified": self.date_time_string(modified)}
        matches = self.headers.get_all("If-None-Match")
        if matches is not None:
            not_modified = etag_matches(matches, etag)
        else:
            dates = self.headers.get_all("If-Modified-Since", [])
            since = parse_http_date(dates[0]) if len(dates) == 1 else None
            not_modified = since is not None and modified <= since
        if not_modified:
            return self._send_headers(304, extra=headers)

        value = ",".join(self.headers.get_all("Range", []))
        if_ranges = self.headers.get_all("If-Range", [])
        if if_ranges:
            validator = if_ranges[0].strip()
            # Files can be replaced with preserved mtimes, so dates are not strong validators.
            if len(if_ranges) != 1 or validator != etag:
                value = ""
        try:
            byte_range = parse_byte_range(value, size)
        except ValueError:
            headers["Content-Range"] = f"bytes */{size}"
            return self._send(416, b"", ctype, headers)

        start, end = byte_range if byte_range is not None else (0, size - 1)
        remaining = end - start + 1
        if byte_range is not None:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        self._send_headers(206 if byte_range is not None else 200, remaining, ctype, headers)
        if self.command == "HEAD":
            return
        file.seek(start)
        while remaining:
            chunk = file.read(min(FILE_CHUNK_SIZE, remaining))
            if not chunk:
                break
            self.wfile.write(chunk)
            remaining -= len(chunk)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(u.path)
        base_path = ""
        if path == HTTPS_PATH:
            return self._send(301, "", extra={"Location": HTTPS_PATH + "/"})
        if path.startswith(HTTPS_PATH + "/"):
            base_path = HTTPS_PATH
            path = path[len(base_path):]
        if path == "/":
            view = "archived" if "archived" in urllib.parse.parse_qs(u.query, keep_blank_values=True) else "open"
            return self._send(200, render_index(list_pages(base_path, self._device() is not None), base_path, view))
        if path == "/_shell.js":
            return self._script(SHELL_JS.encode("utf-8"))
        if path == "/_comments.js":
            with open(os.path.join(ASSETS, "comments.js"), "rb") as f:
                return self._script(f.read())
        if path.startswith("/_vendor/"):
            return self._vendor(path[len("/_vendor/"):])
        if path == "/api/me":
            device = self._device()
            return self._json(200, {"paired": device is not None, "label": device and device["label"],
                                    "writable": self._write_problem(base_path, check_origin=False) is None})
        if path == "/api/comments":
            slug = page_slug(urllib.parse.parse_qs(u.query).get("page", [""])[0])
            if slug is None:
                return self._json(404, {"error": "not_found", "message": "No such page."})
            latest, thread = store().latest_version(slug), store().thread(slug)
            receipts = store().receipts(slug)
            return self._json(200, {"page": slug, "comments": [comment_view(c, receipts.get(c["id"])) for c in thread],
                                    "state": dict(page_view(store().page(slug), thread), listening=store().listening(slug)),
                                    # revision lets an open page notice that the agent rewrote it
                                    "version": {"latest": latest and latest["n"], "revision": page_revision(slug)},
                                    "seen": seen_view(slug) if self._device() else None})
        if path == "/api/skills":
            if self._device() is None:
                return self._json(401, {"error": "pairing_required", "message": "Pair this browser to see skills."})
            return self._json(200, {"skills": [{"name": k, **v} for k, v in sorted(skills().items())]})
        if path == "/api/archive":
            slug = page_slug(urllib.parse.parse_qs(u.query).get("page", [""])[0])
            if slug is None:
                return self._json(404, {"error": "not_found", "message": "No such page."})
            return self._json(200, dict(store().archived(slug), page=slug, paired=self._device() is not None,
                                        writable=self._write_problem(base_path, check_origin=False) is None))
        if path == "/api/versions":
            slug = page_slug(urllib.parse.parse_qs(u.query).get("page", [""])[0])
            if slug is None:
                return self._json(404, {"error": "not_found", "message": "No such page."})
            return self._json(200, {"page": slug, "versions": [version_view(v, slug, base_path) for v in store().versions(slug)]})
        if path.startswith("/v/"):
            return self._serve_version(path[len("/v/"):], u, base_path)
        if path == "/api/changes":
            return self._changes(urllib.parse.parse_qs(u.query), base_path)
        if path.startswith("/changes/"):
            slug = path[len("/changes/"):]
            if slug.endswith("/"):
                slug = slug[:-1]
            if page_slug(slug) is None:
                return self._send(404, "not found", "text/plain")
            if not path.endswith("/"):
                return self._send(301, "", extra={"Location": u.path + "/" + (("?" + u.query) if u.query else "")})
            with open(os.path.join(ASSETS, "changes.html"), "rb") as f:
                page = f.read().replace(b"__BASE__", html.escape(base_path).encode())
            with open(os.path.join(ASSETS, "favicon.html"), "rb") as f:
                page = page.replace(b"<!--favicon-->", f.read())
            return self._send(200, page)
        if path == "/api/pages":
            return self._send(200, json.dumps(list_pages(base_path, self._device() is not None), indent=1),
                              "application/json")
        if path == "/api/search":
            query = urllib.parse.parse_qs(u.query).get("q", [""])[0][:200]
            try:
                return self._json(200, search_view(query, base_path))
            except Exception as error:  # search is a convenience; it must answer, never take the server down
                self.log_message("search failed: %r", error)
                return self._json(500, {"error": "internal", "message": "Search failed."})
        if path == "/files" or path == "/files/":
            return self._send(302, "", extra={"Location": base_path + "/"})
        if not path.startswith("/files/"):
            return self._send(404, "not found", "text/plain")
        rel = path[len("/files/"):]
        if any(part.startswith(".") and part not in (".", "..") for part in rel.split("/")):
            # Dot paths hold state, markers and tooling; they are never pages.
            return self._send(404, "not found", "text/plain")
        full = os.path.realpath(os.path.join(ROOT, rel))
        root = os.path.realpath(ROOT)
        if full != root and not full.startswith(root + os.sep):
            return self._send(403, "forbidden", "text/plain")
        if any(part.startswith(".") for part in full[len(root):].split(os.sep) if part):
            # A symlink must not expose a hidden directory under another name.
            return self._send(404, "not found", "text/plain")
        top = full[len(root):].split(os.sep)[1:2]
        if top and os.path.exists(os.path.join(root, top[0], OPT_OUT)):
            return self._send(404, "not found", "text/plain")
        slug = page_slug(rel.split("/")[0])
        stamp = slug and (lambda: live_stamp(slug))
        if os.path.isdir(full):
            if not path.endswith("/"):
                return self._send(301, "", extra={"Location": u.path + "/"})
            index = os.path.realpath(os.path.join(full, "index.html"))
            if os.path.isfile(index):
                if not index.startswith(root + os.sep) or any(
                        part.startswith(".") for part in index[len(root):].split(os.sep) if part):
                    return self._send(404, "not found", "text/plain")
                full = index
            else:
                body, served = read_stamped(lambda: render_listing(rel.rstrip("/"), full, base_path).encode(), stamp)
                return self._send(200, inject_shell(body, base_path, served))
        return self._serve_file(full, base_path, stamp)

    def _changes(self, query, base_path):
        slug = page_slug(query.get("page", [""])[0])
        if slug is None or versions().source(slug) is None:
            return self._json(404, {"error": "not_found", "message": "No such page."})
        saved = store().versions(slug)
        ns = [v["n"] for v in saved]
        number = lambda key: int(query[key][0]) if query.get(key, [""])[0].isdigit() else None
        to, frm = number("to"), number("from")
        # Without a pair, the newest version against the one before it.
        to = to if to is not None else (ns[0] if ns else None)
        frm = frm if frm is not None else next((n for n in ns if to is not None and n < to), None)
        if to not in ns or frm not in ns or frm >= to:
            return self._json(404, {"error": "no_pair", "message": "Pick two saved versions, the older one first.",
                                    "versions": [version_view(v, slug, base_path) for v in saved]})
        old, new = (store().version(slug, n) for n in (frm, to))
        try:
            result = CHANGES.get((slug, frm, old["fingerprint"], to, new["fingerprint"]),
                                 lambda: served_html_diff.diff(main_text(slug, frm), main_text(slug, to),
                                                              *(served_html_diff.file_pictures(versions().path(slug, n))
                                                                for n in (frm, to))))
        except OSError:  # pruned or moved while this was asked
            return self._json(404, {"error": "not_found", "message": "That version is gone."})
        loose = not os.path.isdir(versions().source(slug))
        return self._json(200, {"page": slug, "title": page_title(main_path(slug, to)) or slug, "from": frm, "to": to,
                                "live": f"{base_path}/files/{urllib.parse.quote(slug)}{'' if loose else '/'}",
                                "versions": [version_view(v, slug, base_path) for v in saved], **result})

    def _serve_version(self, rest, u, base_path):
        """/v/<slug>/<n>/<path>: a saved version, served from its snapshot like a live page."""
        parts = rest.split("/", 2)
        if len(parts) < 2 or not parts[1].isdigit() or not parts[0] or parts[0].startswith("."):
            return self._send(404, "not found", "text/plain")
        slug, n = parts[0], int(parts[1])
        if len(parts) == 2:
            return self._send(301, "", extra={"Location": u.path + "/"})
        if versions().source(slug) is None or store().version(slug, n) is None:
            # An opted-out or vanished page takes its history with it.
            return self._send(404, "no such version", "text/plain")
        tree = os.path.realpath(versions().path(slug, n))
        rel = parts[2]
        if any(part.startswith(".") and part not in (".", "..") for part in rel.split("/")):
            return self._send(404, "not found", "text/plain")
        full = os.path.realpath(os.path.join(tree, rel))
        if full != tree and not full.startswith(tree + os.sep):
            return self._send(403, "forbidden", "text/plain")
        if os.path.isdir(full):
            if not u.path.endswith("/"):
                return self._send(301, "", extra={"Location": u.path + "/"})
            # A loose page is saved as the one file named like its slug.
            index = os.path.join(full, "index.html") if full != tree or not os.path.isfile(os.path.join(tree, slug)) \
                else os.path.join(tree, slug)
            if not os.path.isfile(index):
                inner = rel.strip("/")
                at = f"{base_path}/v/{urllib.parse.quote(slug)}/{n}/"
                listing = render_listing("/".join(filter(None, (slug, inner))), full, base_path,
                                         lambda path: at + "".join(urllib.parse.quote(p) + "/" for p in path.split("/")[1:]))
                return self._send(200, inject_shell(listing.encode(), base_path))
            full = index
        return self._serve_file(full, base_path)

    def _serve_file(self, full, base_path, stamp=None):
        if not os.path.isfile(full):
            return self._send(404, "not found", "text/plain")
        ctype, _ = mimetypes.guess_type(full)
        ctype = ctype or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        try:
            f = open(full, "rb")
        except FileNotFoundError:  # removed between the lookup and here, by a rewrite or a prune
            return self._send(404, "not found", "text/plain")
        with f:
            if ctype.startswith("text/html"):
                body, served = read_stamped(f.read, stamp)
                return self._send(200, inject_shell(body, base_path, served), ctype)
            self._send_file(f, ctype)

    def _pin(self, slug, asked, seen):
        """The version a comment is about, or None when that is not known.

        asked is the version the page showed (a saved one, or the one the live page matched when served);
        seen is the live page's revision when served. A page that moved on since then is never guessed.
        """
        if asked is not None:
            return asked if version_number(asked) else None
        if not isinstance(seen, str):
            return None
        try:
            return versions().current(slug, expect=seen)["n"]
        except served_html_store.StoreError:
            return None  # changed since it was shown, or would not hold still
        except Exception as error:  # a failed snapshot must never lose the comment
            self.log_message("version snapshot failed: %r", error)
            return None

    def _json(self, code, obj, extra=None):
        return self._send(code, json.dumps(obj), "application/json", extra)

    def _device(self):
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return None
        for origin in self._origins():
            morsel, plain = jar.get(cookie_name(origin)), not origin.startswith("https://")
            # A browser sends a plain-HTTP cookie to every port of this computer, so that one holds only the hash of
            # a key, good for reading. The page keeps the key itself in storage that other ports cannot read.
            if plain and (self.command == "POST" or KEY_HEADER in self.headers):
                device = store().device(self.headers.get(KEY_HEADER))
            else:
                device = morsel and store().device(morsel.value, hashed=plain)
            if device:
                return device
        return None

    def _origins(self):
        """Where this request may write from: the public address and, on this computer, the local one it used."""
        host = self.headers.get("Host", "").strip().lower()
        local = named_host(host)[0] in LOCAL_NAMES
        return ([PUBLIC_ORIGIN] if PUBLIC_ORIGIN else []) + (["http://" + host] if local else [])

    def _write_problem(self, base_path, check_origin=True):
        """Why this request may not write, or None. Guards against accidents and other sites, not the tailnet."""
        if not self.server.https_backend or base_path != HTTPS_PATH:
            return "This address is read-only. Open the one `htmlserve.sh url` prints to comment."
        origins = self._origins()
        if not origins:
            return "Open the address `htmlserve.sh url` prints to comment."
        if check_origin:
            if self.headers.get("Origin") not in origins:
                return "Writes must come from " + origins[-1] + "."
            if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                return "Writes must come from a served page."
            if self.headers.get(WRITE_HEADER) != "1":
                return "Missing " + WRITE_HEADER + " header."
        return None

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return None, "Content-Length is required."
        if not 0 < length <= MAX_BODY:
            # Read what was sent, within reason, so the client gets this answer instead of a reset.
            self.close_connection = True
            if MAX_BODY < length <= 4 * MAX_BODY:
                while length > 0:
                    chunk = self.rfile.read(min(length, 64 * 1024))
                    if not chunk:
                        break
                    length -= len(chunk)
            return None, "Body too large."
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return None, "Send JSON."
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            return None, "Invalid JSON."
        return (body, None) if isinstance(body, dict) else (None, "Send a JSON object.")

    def do_POST(self):
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        base_path = HTTPS_PATH if path.startswith(HTTPS_PATH + "/") else ""
        path = path[len(base_path):]
        if path not in ("/api/pair", "/api/comments", "/api/read", "/api/seen", "/api/archive"):
            return self._json(404, {"error": "not_found", "message": "No such endpoint."})
        problem = self._write_problem(base_path)
        if problem:
            return self._json(403, {"error": "forbidden", "message": problem})
        body, problem = self._read_json()
        if problem:
            return self._json(400, {"error": "bad_request", "message": problem})
        try:
            if path == "/api/pair":
                device = store().redeem(body.get("code"), body.get("label"))
                origin, value, key = self.headers["Origin"], device["credential"], {}
                if not origin.startswith("https://"):
                    value, key = served_html_store.digest(value), {"key": value}
                cookie = (f"{cookie_name(origin)}={value}; Path=/; Max-Age=34560000; HttpOnly; SameSite=Strict"
                          + ("; Secure" if origin.startswith("https://") else ""))
                return self._json(200, {"paired": True, "label": device["label"], **key},
                                  {"Set-Cookie": cookie})
            device = self._device()
            if device is None:
                return self._json(401, {"error": "pairing_required", "message": "Pair this browser to comment."})
            slug = page_slug(body.get("page"))
            if slug is None:
                return self._json(404, {"error": "not_found", "message": "No such page."})
            if path == "/api/seen":
                if not version_number(body.get("version")) or store().version(slug, body["version"]) is None:
                    return self._json(400, {"error": "bad_request", "message": "Say which saved version was seen."})
                return self._json(200, {"seen": store().mark_seen(slug, body["version"])})
            if path == "/api/archive":
                if not isinstance(body.get("archived"), bool):
                    return self._json(400, {"error": "bad_request", "message": "Say archived: true or false."})
                state = store().archive(slug, "you") if body["archived"] else store().unarchive(slug)
                return self._json(200, state)
            if path == "/api/read":
                if not version_number(body.get("upto")):
                    return self._json(400, {"error": "bad_request", "message": "Say which reply was read."})
                return self._json(200, {"completed": store().mark_read(slug, body["upto"])})
            page_path = body.get("path")
            page_path = served_html_store.clean_text(page_path, 300, "path") or None if isinstance(page_path, str) else None
            if body.get("answers") is not None:
                return self._answers(slug, page_path, body, device)
            served_html_store.comment_text(body.get("text"))  # refuse bad input before any snapshot work
            # Only the skill-aware composer sends this; anything else stays plain text forever.
            asked = body.get("skills")
            if asked is not None and not (isinstance(asked, dict) and isinstance(body.get("text"), str)):
                return self._json(400, {"error": "bad_request", "message": "Reload the page to send this comment."})
            comment = store().add_comment(
                slug, body.get("text"), device_id=device["id"], quote=body.get("quote"), path=page_path,
                client_id=body.get("client_id"), version=self._pin(slug, body.get("version"), body.get("seen")),
                skills=asked)
            search_index().kick()
            return self._json(201, {"comment": comment_view(comment)})
        except served_html_store.StoreError as error:
            return self._json(error.status, {"error": error.code, "message": error.message})
        except Exception as error:  # A store failure must answer, not drop the connection.
            self.log_message("comment write failed: %r", error)
            return self._json(500, {"error": "internal", "message": "Could not save. Your text is kept; try again."})

    def _answers(self, slug, page_path, body, device):
        """A DECIDE page's answers. Only from the page as it is now, so a tab left open on an
        older version can never replace answers to the questions the page asks today."""
        data = served_html_store.answers_data({"response": body.get("response"), "answers": body.get("answers")})
        served_html_store.comment_text(body.get("text"), served_html_store.MAX_ANSWERS_TEXT)
        seen = body.get("seen")
        if not isinstance(seen, str):
            return self._json(409, {"error": "not_live", "message": "Answers are sent from the live page. Open the latest version to answer."})
        if store().sent(body.get("client_id")):
            # A retry of a saved send gets that comment back (or a conflict), even after a rewrite,
            # so a browser that lost the receipt can still learn what happened.
            comment = store().add_comment(slug, body.get("text"), device_id=device["id"], path=page_path,
                                          client_id=body.get("client_id"), data=data)
            return self._json(201, {"comment": comment_view(comment)})
        stale = {"error": "stale_page", "message": served_html_store.STALE_PAGE}
        if page_revision(slug) != seen:
            return self._json(409, stale)
        try:
            version = versions().current(slug, expect=seen)["n"]
        except served_html_store.StoreError as error:
            if error.code == "changed":
                return self._json(409, stale)
            raise
        except Exception as error:  # a failed snapshot must never lose the answers
            self.log_message("version snapshot failed: %r", error)
            version = None
        comment = store().add_comment(slug, body.get("text"), device_id=device["id"], path=page_path,
                                      client_id=body.get("client_id"), version=version, data=data,
                                      still_current=lambda: page_revision(slug) == seen)
        search_index().kick()
        return self._json(201, {"comment": comment_view(comment)})


def page_view(page, thread=()):
    # Facts only, and only the agent's kind: session ids stay in the terminal.
    kind = page["claimed_by"] and page["claimed_by"].partition(":")[0]
    asked = [c for c in thread if c["author"] == "you"]
    return {"claimed_by": kind, "claimed_at": page["claimed_at"],
            "holder": shown_holder(kind, sum(is_open(c) for c in asked), len(asked)),
            "done_at": page["done_at"], "done_reason": page["done_reason"], "read_upto": page.get("read_upto")}


def is_open(c):
    return c["handled_at"] is None and c.get("superseded_by") is None


def receipt_view(r):
    # Only the agent's kind, as replies are signed: session ids stay in the terminal.
    if not r:
        return None
    kind = lambda agent: (agent or "").partition(":")[0] or None
    return {"delivered": r["delivered_at"], "delivered_by": kind(r["delivered_by"]),
            "read": r["read_at"], "read_by": kind(r["read_by"])}


def comment_view(row, receipt=None):
    data = row.get("data") or {}
    return {"id": row["id"], "author": row["author"], "agent": row.get("agent"), "text": row["text"],
            "quote": row["quote"], "path": row["path"], "reply_to": row["reply_to"], "created": row["created_at"],
            "handled": row["handled_at"] is not None, "handled_at": row["handled_at"], "outcome": row["outcome"],
            "version": row.get("version"), "receipt": receipt_view(receipt),
            "answers": data.get("answers"), "response": data.get("response"), "superseded_by": row.get("superseded_by"),
            "skills": served_html_skills.check(row["text"], row["skills"])[0] if row.get("skills") else None,
            "tokens": served_html_skills.tokens(row["text"], row["skills"]) if row.get("skills") else None}


def version_number(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2 ** 31


def page_revision(slug):
    try:
        return versions().revision(slug)
    except OSError:  # an advisory signal; a page mid-rewrite must still serve
        return None


def live_stamp(slug):
    revision = page_revision(slug)
    try:
        latest = store().latest_version(slug)
    except Exception:
        latest = None
    return {"revision": revision,
            "version": latest["n"] if latest and revision and latest["revision"] == revision else None}


def file_url(slug, main, path, base_path):
    """The live URL of a file in a page; its main file is the page itself."""
    at = f"{base_path}/files/{urllib.parse.quote(slug)}"
    if main == slug == path:
        return at  # a loose page
    return at + "/" + ("" if path == main else urllib.parse.quote(path))


def text_fragment(find):
    """#:~:text= for the matched word, after the word before it when that is known, so the browser
    scrolls to that very place; the bare word follows as a fallback."""
    enc = lambda t: urllib.parse.quote(t, safe="").replace("-", "%2D")
    word = enc(find["text"])
    return "#:~:text=" + (f"{enc(find['before'])}-,{word}&text={word}" if find.get("before") else word)


def search_view(query, base_path):
    index = search_index()
    index.kick_if_stale()
    # The index lags behind the folder: a page or file hidden, opted out, gone or moved outside its page
    # since the last pass stays out, by the live server's own rules, before anything is counted.
    sources = {}
    def served(slug, path):
        if slug not in sources:
            sources[slug] = versions().source(slug)
        top = sources[slug]
        if path is None or top is None:
            return top is not None
        if not os.path.isdir(top):
            return path == slug
        real = os.path.realpath(os.path.join(top, path))
        return not served_html_versions.hidden(real, top) and os.path.isfile(real)
    # A pass that runs or ends while this reads may have left these results behind: ask for another look.
    passes, updating = index.passes, index.updating
    found = index.search(query, served=served)
    shelved = store().archived_slugs()
    updating = updating or index.updating or index.passes != passes
    if found["hidden"]:
        index.kick()  # the next pass drops them for good
    pages = []
    for r in found["pages"]:
        snippet, find = served_html_search.snippet_html(r["snippet"])
        url = file_url(r["slug"], r["main"], r["path"], base_path)
        # A match only in the title has no words to show or land on.
        pages.append({"slug": r["slug"], "path": r["path"], "main": r["path"] == r["main"], "title": r["title"],
                      "page_title": r["page_title"], "updated": r["updated"], "url": url, "rank": r["rank"],
                      "archived": r["slug"] in shelved,
                      "href": url + text_fragment(find) if find else url, "find": find, "snippet": snippet if find else ""})
    rows = store().comments_by_id(r["id"] for r in found["comments"])
    # A comment row from a replaced state file waits for the next pass, which starts the comments over.
    comments, stale = [], 0
    for r in found["comments"]:
        c = rows.get(r["id"])
        if c is None or c["slug"] != r["slug"] or c["created_at"] != r["at"]:
            stale += 1
            continue
        snippet, find = served_html_search.snippet_html(r["snippet"])
        url = file_url(r["slug"], r["main"], r["main"] or "", base_path)
        at = {"served-html-comment": c["id"], **({"served-html-find": find["text"]} if find else {})}
        comments.append({"id": c["id"], "slug": r["slug"], "title": r["page_title"],
                         "kind": "answers" if c["answers"] else "reply" if c["author"] == "agent" else "comment",
                         "archived": r["slug"] in shelved,
                         "agent": c["agent"], "created": c["created_at"], "replaced": c["superseded_by"] is not None,
                         "url": url, "href": url + "?" + urllib.parse.urlencode(at), "find": find and find["text"], "rank": r["rank"],
                         "snippet": snippet})
    if stale:
        index.kick()
    return {"q": query, "updating": updating or bool(stale), "available": index.available,
            "pages": {"total": found["pages_total"], "hits": pages},
            "comments": {"total": found["comments_total"] - stale, "hits": comments}}


def main_path(slug, n):
    """A saved version's page file: a folder's index.html, or a loose page's one file."""
    tree = versions().path(slug, n)
    loose = os.path.join(tree, slug)
    return loose if os.path.isfile(loose) and not os.path.isdir(loose) else os.path.join(tree, "index.html")


def main_text(slug, n):
    with open(main_path(slug, n), encoding="utf-8", errors="replace") as f:
        return f.read()


def seen_view(slug):
    """The saved version to compare with, from the last one you opened: the newest kept at or before it."""
    n = store().seen_version(slug)
    if not n:
        return {"n": n, "since": None}
    kept = [v["n"] for v in store().versions(slug)]
    return {"n": n, "since": next((k for k in kept if k <= n), kept[-1] if kept else None)}


def version_view(v, slug, base_path):
    return {"n": v["n"], "created": v["created_at"], "label": v["label"], "comments": v["comments"],
            "files": v["files"], "url": f"{base_path}/v/{urllib.parse.quote(slug)}/{v['n']}/"}


def main():
    global ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", default="auto", help="IP to bind, or 'auto' for this computer and, when there is one, the tailnet IPv4")
    ap.add_argument("--loopback", action="store_true", help="Also listen on 127.0.0.1 for Tailscale Serve")
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--origin", help="Public HTTPS origin for writes; detected from Tailscale when omitted")
    ap.add_argument("--state", default=served_html_store.DEFAULT_PATH, help="SQLite file for pairing and comments")
    a = ap.parse_args()
    ROOT = os.path.expanduser(a.root)
    state = os.path.realpath(os.path.expanduser(a.state))
    if state.startswith(os.path.realpath(ROOT) + os.sep):
        ap.error("--state must live outside the served root")
    global PUBLIC_ORIGIN, ORIGIN_GIVEN, STORE
    STORE = served_html_store.Store(state)
    os.makedirs(ROOT, exist_ok=True)
    ORIGIN_GIVEN = bool(a.origin)
    PUBLIC_ORIGIN = a.origin.rstrip("/") if a.origin else None
    search_index().start()
    auto = a.bind == "auto"
    ip = "127.0.0.1" if auto else a.bind
    srv = Server((ip, a.port), Handler)
    background = [(recheck_public_origin, (0, 0))]
    if auto:
        background.append((serve_tailnet, (a.port,)))
    elif a.loopback and ip != "127.0.0.1":
        background.append((Server(("127.0.0.1", a.port), Handler).serve_forever, ()))
        print(f"HTTPS backend on http://127.0.0.1:{a.port}{HTTPS_PATH}/", file=sys.stderr, flush=True)
    for target, args in background:
        threading.Thread(target=target, args=args, daemon=True).start()
    print(f"serving {ROOT} on http://{ip}:{a.port}{HTTPS_PATH}/", file=sys.stderr, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
