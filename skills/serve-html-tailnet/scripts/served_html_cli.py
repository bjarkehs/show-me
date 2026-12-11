#!/usr/bin/env python3
"""Agent and owner commands for served-html comments, pairing and page handling.

  pair                      mint a 10-minute code for pairing a browser
  devices | revoke ID       list or revoke paired browsers
  pending [--all]           pages with open comments (this repo's pages unless --all)
  comments SLUG [--all]     the page's state and open comments (with replies)
  wait SLUG [--after ID] [--timeout 30m]
                            block until the page has an open comment; exit 3 on timeout.
                            The page shows the comment as delivered to you.
  read SLUG [ID...]         mark comments read (all open ones without IDs): you are looking at them
  claim SLUG... [--takeover --because WHY]
                            take a page (all or nothing), then print its brief and open comments
  reply SLUG ID TEXT|-      answer a comment (- reads stdin); shows in the page's thread
  ack SLUG ID... [--note T] mark comments handled, with what you did
  brief SLUG [TEXT|-]       print the handoff brief, or replace it
  done SLUG WHY|-           close the page; refused while comments are open
  release SLUG              give the page back without closing it
  archive SLUG              move a finished page off Home's open list (refused while comments are open
                            or another agent holds it); anything new on the page brings it back
  unarchive SLUG            put it back on Home's open list
  record SLUG [--label T]   save a version and note who published it from which repo (ensure does this)
  versions SLUG             the page's saved versions, newest first
  label SLUG [N] TEXT       name the latest version, or version N

Answers sent from a DECIDE page show as comments tagged [answers]; newer answers replace
older ones no agent has handled ([answers, replaced by #N]), so only the newest set is open.

A comment is open until an agent acks it or the user reads a reply to it on the page.

The page shows the user how far each comment got, like a messenger's read receipts: Sent,
Delivered (a wait handed it to you), Read, Replied, Done. claim, comments, read, reply and ack
mark comments read, so run one of them as soon as you take a comment in. A wait only delivers.

A comment can ask for skills the user picked in the composer. Its `skills:` line names them in your
agent's spelling, checked against the saved request; load each and take its input from the comment.

Writes need the claim. An unclaimed page is claimed on first write. The agent is
identified by --as, SERVED_HTML_AGENT, CLAUDE_CODE_SESSION_ID or CODEX_THREAD_ID.
"""
import argparse
import functools
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime

import served_html_skills
import served_html_store
import served_html_versions
from served_html_store import Store, StoreError

ROOT = os.path.expanduser(os.environ.get("SERVED_HTML_ROOT", "~/served-html"))


def when(ts):
    d = datetime.fromtimestamp(ts)
    return d.strftime("%H:%M") if d.date() == datetime.now().date() else d.strftime("%Y-%m-%d %H:%M")


def duration(value):
    m = re.fullmatch(r"(\d+)([smh]?)", value.strip())
    if not m:
        raise argparse.ArgumentTypeError("use e.g. 90s, 30m or 2h")
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[m.group(2)]


def title(slug):
    path = os.path.join(ROOT, slug)
    path = os.path.join(path, "index.html") if os.path.isdir(path) else path
    try:
        with open(path, "rb") as f:
            head = f.read(16384).decode("utf-8", "replace")
    except OSError:
        return slug
    m = re.search(r"<title[^>]*>(.*?)</title>", head, re.I | re.S)
    return " ".join(m.group(1).split()) if m and m.group(1).strip() else slug


def agent_id(explicit=None):
    if explicit:
        return explicit
    if os.environ.get("SERVED_HTML_AGENT"):
        return os.environ["SERVED_HTML_AGENT"]
    for var, kind in (("CLAUDE_CODE_SESSION_ID", "claude"), ("CODEX_THREAD_ID", "codex"), ("CODEX_SESSION_ID", "codex")):
        if os.environ.get(var):
            return f"{kind}:{os.environ[var]}"
    return None


def who(holder):
    kind, _, session = (holder or "").partition(":")
    return f"{kind}:{session[:8]}" if session else kind


def resume_hint(holder):
    kind, _, session = (holder or "").partition(":")
    return {"claude": f"claude --resume {session}", "codex": f"codex resume {session}"}.get(kind) if session else None


def git(*args):
    try:
        done = subprocess.run(["git", *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def current_repo():
    """The git common dir, so every worktree of a repo matches the same pages."""
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.realpath(common) if common else None


def repo_name(repo):
    return os.path.basename(os.path.dirname(repo)) if os.path.basename(repo) == ".git" else os.path.basename(repo)


def page_slug(value):
    s = str(value).strip().strip("/")
    s = s[len("files/"):] if s.startswith("files/") else s
    slug = s.split("/", 1)[0]
    if not slug or slug.startswith("."):
        raise StoreError("not_found", f"{value!r} is not a page slug.", 404)
    return slug


def existing(slug, store=None):
    # A typo would otherwise leave a lock, or a release, on a page nobody can see. A deleted page
    # with saved state still counts, so it can be closed.
    if not os.path.exists(os.path.join(ROOT, slug)) and not (store and store.known(slug)):
        raise StoreError("not_found", f"No page {slug} in {ROOT}.", 404)
    return slug


def print_state(page):
    parts = []
    if page["done_at"]:
        parts.append(f"done {when(page['done_at'])} by {who(page['done_by'])}: {page['done_reason']}")
    # Resuming the creator's session gives its context; only the holder's session has the claim.
    if page["claimed_by"]:
        reason = f" ({page['claim_reason']})" if page["claim_reason"] else ""
        hint = resume_hint(page["claimed_by"])
        parts.append(f"claimed by {page['claimed_by']} since {when(page['claimed_at'])}{reason}"
                     + (f"; resume the holder: {hint}" if hint else ""))
    if page["creator"]:
        hint = resume_hint(page["creator"])
        parts.append(f"created by {who(page['creator'])}" + (f"; its context: {hint}" if hint else ""))
    for r in page["repos"]:
        at = " @ ".join(x for x in (r["branch"], (r["commit_sha"] or "")[:9]) if x)
        parts.append(f"repo {repo_name(r['repo'])}" + (f" ({at})" if at else ""))
    print(f"{page['slug']}: {title(page['slug'])}")
    for part in parts:
        print("  " + part)


def print_brief(page):
    if page["brief"]:
        print(f"\nBrief (updated {when(page['brief_at'])} by {who(page['brief_by'])}):")
        print("  " + page["brief"].replace("\n", "\n  "))
    else:
        print(f"\nNo brief yet. Write one a fresh agent could resume from: htmlserve.sh brief {page['slug']} -")


def latest_n(store, slug):
    latest = store.latest_version(slug)
    return latest and latest["n"]


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def fmt_bytes(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


@functools.lru_cache(maxsize=1)
def installed():
    return served_html_skills.catalogue(os.path.expanduser("~"))


def skill_request(row, kind):
    """The skills a comment asks for, checked against its message: the saved names must be what the
    message says, so a request is never re-read from text it was not saved with."""
    if row["author"] != "you" or not row.get("skills"):
        return None
    names, problem = served_html_skills.check(row["text"], row["skills"])
    if problem:
        return {"verified": False, "error": problem, "names": [], "spelled": [], "missing": []}
    if not names:
        return None
    missing = [n for n in names if kind not in installed().get(n, {}).get("providers", [])] if kind else \
        [n for n in names if n not in installed()]
    return {"verified": True, "names": names, "missing": missing,
            "spelled": [{"claude": "/", "codex": "$"}.get(kind, "") + n for n in names]}


def print_skills(request, kind):
    # Fixed wording first: the agent reads the names from here, its input from the user's message.
    if not request["verified"]:
        print(f"  skills: not verified. {request['error']} Use no skill for it; ask the user which they meant.")
        return
    print(f"  skills: The user asks you to use {' and '.join(request['spelled'])} for this comment. Load each"
          " one and take its input from the user's message above; any other $word in it is plain text, not a"
          " request. If one will not load, say so in your reply; never use another skill in its place.")
    if request["missing"]:
        where = f" for {kind.capitalize()}" if kind else ""
        print(f"  skills: not found on this machine{where}: {' '.join(request['missing'])}. Try loading it anyway.")


def print_thread(rows, open_only, only_ids=None, latest=None, kind=None):
    by_id = {r["id"]: r for r in rows}
    replies = {}
    for r in rows:
        if r["reply_to"] is not None:
            root, seen = r["reply_to"], set()
            while by_id.get(root, {}).get("reply_to") is not None and root not in seen:
                seen.add(root)
                root = by_id[root]["reply_to"]
            replies.setdefault(root, []).append(r)
    shown = 0
    for r in rows:
        if r["reply_to"] is not None or (open_only and not is_open(r)):
            continue
        if only_ids is not None and r["id"] not in only_ids:
            continue
        shown += 1
        state = "handled" if r["handled_at"] else ("replied" if r["id"] in replies else "open")
        # Answers from a DECIDE page; only the newest set that is not handled counts.
        tag = ""
        if r.get("data"):
            tag = f"[answers, replaced by #{r['superseded_by']}]" if r.get("superseded_by") else "[answers] "
        state = "" if r.get("superseded_by") else f"[{state}]"
        where = f"  ({r['path']})" if r["path"] and r["path"] != "index.html" else ""
        # A comment made on an older version may be about something the page no longer says.
        if latest and r.get("version") and r["version"] != latest:
            where += f"  (on v{r['version']}; latest is v{latest})"
        print(f"#{r['id']}  {when(r['created_at'])}  {r['author']}  {tag}{state}{where}")
        if r["quote"]:
            print("  > " + r["quote"].replace("\n", "\n  > "))
        print("  " + r["text"].replace("\n", "\n  "))
        request = skill_request(r, kind)
        if request:
            print_skills(request, kind)
        if r["outcome"]:
            print(f"  outcome: {r['outcome']}")
        if r.get("read_at"):
            print(f"  complete: the user read the reply ({when(r['read_at'])})")
        for reply in replies.get(r["id"], []):
            print(f"  ↳ #{reply['id']} {reply['author']} {when(reply['created_at'])}: " + reply["text"].replace("\n", "\n    "))
    return shown


def is_open(r):
    return r["author"] == "you" and not r["handled_at"] and not r.get("superseded_by")


def page_arg(value):
    try:
        return page_slug(value)
    except StoreError as error:
        raise argparse.ArgumentTypeError(error.message)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="htmlserve.sh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", default=served_html_store.DEFAULT_PATH)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--as", dest="agent", help="who is acting, e.g. claude:<session id>")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pair")
    sub.add_parser("devices")
    p = sub.add_parser("revoke"); p.add_argument("device")
    p = sub.add_parser("pending"); p.add_argument("--all", action="store_true")
    p = sub.add_parser("comments"); p.add_argument("slug", type=page_arg); p.add_argument("--all", action="store_true")
    p = sub.add_parser("wait"); p.add_argument("slug", type=page_arg); p.add_argument("--after", type=int, default=0)
    p.add_argument("--timeout", type=duration, default=duration("30m"))
    p = sub.add_parser("read"); p.add_argument("slug", type=page_arg); p.add_argument("ids", type=int, nargs="*")
    p = sub.add_parser("reply"); p.add_argument("slug", type=page_arg); p.add_argument("id", type=int); p.add_argument("text")
    p = sub.add_parser("ack"); p.add_argument("slug", type=page_arg); p.add_argument("ids", type=int, nargs="+"); p.add_argument("--note")
    p = sub.add_parser("claim"); p.add_argument("slugs", type=page_arg, nargs="+")
    p.add_argument("--takeover", action="store_true"); p.add_argument("--because")
    p = sub.add_parser("release"); p.add_argument("slug", type=page_arg)
    p = sub.add_parser("done"); p.add_argument("slug", type=page_arg); p.add_argument("reason")
    p = sub.add_parser("archive"); p.add_argument("slug", type=page_arg)
    p = sub.add_parser("unarchive"); p.add_argument("slug", type=page_arg)
    p = sub.add_parser("brief"); p.add_argument("slug", type=page_arg); p.add_argument("text", nargs="?")
    p = sub.add_parser("record"); p.add_argument("slug", type=page_arg); p.add_argument("--label")
    p = sub.add_parser("versions"); p.add_argument("slug", type=page_arg)
    p = sub.add_parser("label"); p.add_argument("slug", type=page_arg); p.add_argument("words", nargs="+")
    # Global options may follow the subcommand too, so `htmlserve.sh comments SLUG --json` works.
    argv = list(sys.argv[1:] if argv is None else argv)
    tail = argv[argv.index("--"):] if "--" in argv else []
    argv = argv[:len(argv) - len(tail)]  # Everything after -- is literal text.
    # One left-to-right pass keeps repeated options in order, so the last one still wins.
    front, rest, i = [], [], 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--state", "--as") and i + 1 < len(argv):
            front += argv[i:i + 2]
            i += 2
            continue
        (front if arg == "--json" or arg.startswith(("--state=", "--as=")) else rest).append(arg)
        i += 1
    a = ap.parse_args(front + rest + tail)
    store = Store(os.path.expanduser(a.state))
    out = (lambda obj: print(json.dumps(obj, indent=1))) if a.json else None
    me = agent_id(a.agent)
    kind = me and me.partition(":")[0]
    kind = kind if kind in ("claude", "codex") else None
    # A comment that asks for skills carries them, checked, for whoever reads the JSON.
    checked = lambda rows: [dict(r, skill_request=skill_request(r, kind)) for r in rows]
    stdin_or = lambda value: sys.stdin.read() if value == "-" else value

    try:
        if a.cmd == "pair":
            code = store.mint_code()
            if out:
                return out({"code": code, "expires_in": served_html_store.CODE_TTL})
            print(f"CODE={code}")
            print("Open any served page at its URL, tap Comment, and enter the code. Valid 10 minutes.")
        elif a.cmd == "devices":
            rows = store.devices()
            if out:
                return out(rows)
            for d in rows:
                state = "revoked " + when(d["revoked_at"]) if d["revoked_at"] else "active"
                seen = when(d["last_seen_at"]) if d["last_seen_at"] else "-"
                print(f"{d['id']}  {d['label']:<20}  paired {when(d['created_at'])}  last seen {seen}  {state}")
            if not rows:
                print("No paired browsers. Run: htmlserve.sh pair")
        elif a.cmd == "revoke":
            store.revoke(a.device)
            print(f"REVOKED={a.device}")
        elif a.cmd == "pending":
            rows = store.pending()
            repo = None if a.all else current_repo()
            # Outside a repo every page is relevant; inside one, other repos' pages are only counted.
            shown = [r for r in rows if repo is None or repo in r["repos"]]
            if out:
                return out([dict(r, title=title(r["slug"])) for r in shown])
            for r in shown:
                held = f"  claimed by {who(r['claimed_by'])}" if r["claimed_by"] else ""
                print(f"{r['slug']}  {r['open']} open  newest {when(r['newest'])}{held}  {title(r['slug'])}")
            if not shown:
                print("Nothing pending." if not rows else f"Nothing pending for {repo_name(repo)}.")
            if len(rows) > len(shown):
                print(f"(+{len(rows) - len(shown)} more in other repos or with none: htmlserve.sh pending --all)")
        elif a.cmd == "comments":
            rows = store.thread(a.slug)
            # What this prints is in front of the agent now, so its open comments count as read.
            # Without an identity there is no one to name, so nothing is marked.
            if me:
                store.mark_agent_read(a.slug, [r["id"] for r in rows if is_open(r)], me)
            if out:
                return out(checked(rows if a.all else [r for r in rows if is_open(r)]))
            print_state(store.page(a.slug))
            print()
            if not print_thread(rows, open_only=not a.all, latest=latest_n(store, a.slug), kind=kind):
                print("No open comments." if not a.all else "No comments.")
            elif not a.all:
                print(f'\nReply: htmlserve.sh reply {a.slug} ID "…"   Done: htmlserve.sh ack {a.slug} ID --note "what you did"')
        elif a.cmd == "wait":
            deadline = time.monotonic() + a.timeout
            beat, pid = 0, os.getpid()
            # A background wait usually ends by signal; exiting through SystemExit runs the cleanup below.
            # A signal the caller ignores (nohup) stays ignored. Only the main thread may set handlers,
            # and the old ones come back for in-process callers.
            handlers = {}
            if threading.current_thread() is threading.main_thread():
                for sig in (signal.SIGTERM, signal.SIGHUP):
                    if signal.getsignal(sig) is not signal.SIG_IGN:
                        handlers[sig] = signal.signal(sig, lambda signum, frame: sys.exit(128 + signum))
            try:
                while True:
                    rows = store.open_comments(a.slug, a.after)
                    if rows:
                        # Handed over, not yet read: the agent may be busy with something else.
                        if me:
                            store.mark_delivered(a.slug, [r["id"] for r in rows], me)
                        if out:
                            return out(checked(rows))
                        print_thread(store.thread(a.slug), open_only=True, only_ids={r["id"] for r in rows},
                                     latest=latest_n(store, a.slug), kind=kind)
                        page = store.page(a.slug)
                        if page["claimed_by"] and page["claimed_by"] != me:
                            # Another agent took the page while this one waited; acting now would duplicate work.
                            print(f"\nCLAIMED_BY={page['claimed_by']} since {when(page['claimed_at'])}. Not yours:"
                                  " leave it unless the user asks you to take it over.")
                        else:
                            # Claiming also shows the user the comment was read.
                            print(f"\nClaim it before you act: htmlserve.sh claim {a.slug}   then reply and ack.")
                        return 0
                    if time.monotonic() >= deadline:
                        print("NOTHING_NEW")
                        return 3
                    # The page tells the user when no agent is waiting, so a running wait checks in.
                    if me and time.monotonic() >= beat:
                        beat = time.monotonic() + served_html_store.LISTEN_BEAT
                        try:
                            store.listen(a.slug, me, pid)
                        except sqlite3.Error:
                            pass  # only the page's "no agent waiting" line depends on it; keep waiting
                    time.sleep(1)
            finally:
                try:
                    if me:
                        store.unlisten(a.slug, me, pid)
                except Exception:
                    pass  # best effort: an old check-in expires on its own
                for sig, handler in handlers.items():
                    if handler is not None:  # set outside Python: nothing to restore
                        signal.signal(sig, handler)
        elif a.cmd == "read":
            if not me:
                raise StoreError("no_identity", "Can't tell which agent this is. Pass --as NAME or set SERVED_HTML_AGENT.")
            rows = store.thread(existing(a.slug, store))
            ids = a.ids or [r["id"] for r in rows if is_open(r)]
            marked = store.mark_agent_read(a.slug, ids, me, strict=True)
            print("READ=" + ",".join(f"#{i}" for i in marked) if marked else "No open comments.")
        elif a.cmd == "reply":
            row = store.add_comment(a.slug, stdin_or(a.text), author="agent", reply_to=a.id, holder=me)
            if out:
                return out(row)
            print(f"REPLIED=#{row['id']} to #{row['reply_to']}")
        elif a.cmd == "ack":
            done = store.ack(a.slug, a.ids, a.note, holder=me)
            print("HANDLED=" + ",".join(f"#{i}" for i in done))
        elif a.cmd == "claim":
            pages = store.claim([existing(s, store) for s in a.slugs], me, takeover=a.takeover, reason=a.because)
            for page in pages:
                store.mark_agent_read(page["slug"], [r["id"] for r in store.open_comments(page["slug"])], me)
            if out:
                return out([dict(p, comments=checked(store.open_comments(p["slug"]))) for p in pages])
            for page in pages:
                print(f"CLAIMED={page['slug']}")
                print_state(page)
                print_brief(page)
                print()
                if not print_thread(store.thread(page["slug"]), open_only=True, latest=latest_n(store, page["slug"]),
                                    kind=kind):
                    print("No open comments.")
        elif a.cmd == "release":
            store.release(existing(a.slug, store), me)
            print(f"RELEASED={a.slug}")
        elif a.cmd == "done":
            store.done(existing(a.slug, store), me, stdin_or(a.reason))
            print(f"DONE={a.slug}")
        elif a.cmd in ("archive", "unarchive"):
            slug = existing(a.slug, store)
            state = store.archive(slug, me, agent=True) if a.cmd == "archive" else store.unarchive(slug)
            if out:
                return out(state)
            print(f"{a.cmd.upper()}D={slug}")
        elif a.cmd == "brief":
            if a.text is not None:
                store.set_brief(existing(a.slug, store), me, stdin_or(a.text))
                print(f"BRIEF={a.slug}")
            else:
                page = store.page(a.slug)
                if out:
                    return out(page)
                print_state(page)
                print_brief(page)
        elif a.cmd == "record":
            repo = current_repo()
            page = store.record_page(existing(a.slug), creator=me, repo=repo,
                                     branch=repo and git("symbolic-ref", "--short", "-q", "HEAD"),
                                     commit=repo and git("rev-parse", "HEAD"))
            version, created = served_html_versions.Versions(store, ROOT).publish(a.slug, a.label)
            if out:
                return out(dict(page, version=version, created=created))
            print(f"RECORDED={a.slug}")
            print(f"VERSION={version['n']}" + ("" if created else " (unchanged)"))
        elif a.cmd == "versions":
            rows = store.versions(a.slug)
            if out:
                return out(rows)
            for i, v in enumerate(rows):
                notes = [plural(v["files"], "file"), fmt_bytes(v["bytes"])]
                if v["comments"]:
                    notes.append(plural(v["comments"], "comment"))
                label = f"  “{v['label']}”" if v["label"] else ""
                print(f"v{v['n']}  {when(v['created_at'])}{label}  {', '.join(notes)}{'  (latest)' if i == 0 else ''}")
            if not rows:
                print(f"No versions yet. Publishing saves one: htmlserve.sh ensure {a.slug}")
        elif a.cmd == "label":
            words = a.words
            n = int(words.pop(0)) if len(words) > 1 and words[0].isdigit() else None
            latest = store.latest_version(a.slug)
            if n is None and latest is None:
                raise StoreError("not_found", f"{a.slug} has no versions yet.", 404)
            store.label_version(a.slug, n or latest["n"], " ".join(words))
            print(f"LABELLED=v{n or latest['n']}")
    except StoreError as error:
        print(f"ERROR={error.message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
