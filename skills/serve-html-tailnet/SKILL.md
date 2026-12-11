---
name: serve-html-tailnet
description: >-
  Serve an HTML page from this machine on the user's Tailscale tailnet, so they
  can open it on their phone, laptop or any other device they own, or on this
  computer alone when that is how they set it up. One shared
  server already serves everything under ~/served-html; this skill makes sure it
  is up and hands over the URL for a given page. Use when the user asks to serve,
  host, publish or "put up" a page, a report or a directory — "serve this on the
  tailnet", "host it so I can see it on my phone", "give me a link to that page",
  "what pages have I got served" — and use it as the delivery step whenever
  another skill has produced an HTML file the user has to look at. This skill owns
  the transport only. To decide WHAT to render and how the page should look, use
  the `show-me` skill, which calls this one. NOT for sending a file to a device,
  and NOT for public hosting.
---

# Serve HTML on the tailnet

The user may be at another device, where a file on this machine's disk is invisible. One shared web
app puts every page under `~/served-html` behind a URL: on the user's tailnet, or on this computer alone.
Which one is the user's choice (`htmlserve.sh tailnet` shows it); a new install is on this computer alone.

**Scope: transport only.** If you are still deciding what to render, read `show-me` first.

## The shared server

One process, one port, every page. **Never start a `python3 -m http.server` per page.**

| What | Where |
|---|---|
| Root directory | `~/served-html/` |
| Home: every page, newest first, and search | `https://<tailscale-dns-name>/html/` |
| A page | `https://<tailscale-dns-name>/html/files/<slug>/` |
| JSON index | `https://<tailscale-dns-name>/html/api/pages` |
| Search inside pages and comments | `https://<tailscale-dns-name>/html/api/search?q=<words>` |
| Server | `<skill-dir>/scripts/served_html_server.py` |
| Control | `<skill-dir>/scripts/htmlserve.sh` |
| launchd agent | `~/Library/LaunchAgents/local.served-html.plist` (KeepAlive, survives reboot); an older install has another name until `htmlserve.sh install` renames it |
| Log | `~/.cache/served-html.log` |

Tailscale Serve provides HTTPS on port 443 under `/html/`, proxying to
`http://127.0.0.1:8799/html`. It is tailnet-only: never Tailscale Funnel, and where Funnel already makes this
machine's name public, the helper refuses to use it. The server also
listens on its Tailscale `100.x` IPv4 for existing HTTP bookmarks. Neither listener
binds to the LAN. Set up for this computer alone, everything is at `http://127.0.0.1:8799/html/` instead,
comments included, and Tailscale is never asked. The backend is kept alive by launchd; the HTTPS proxy uses `--bg`
and survives Tailscale restarts. Other Serve routes, including `/`, belong to other services.

`/files/<slug>/` serves `<slug>/index.html`; a directory without one gets a listing. Every served
HTML page gets one header script appended (`/html/_shell.js` on HTTPS): a header fixed to the top
with ‹ Home, the page's title and, once a page has two saved versions, a Versions button. The
page's `h2` headings (or `h3`s, or several `h1`s) become its sections: a row of tabs under the
header on a phone, or a list down the left on a computer when the page leaves room, with the
current one marked as you read. The title opens all sections with their sub-sections. A tap jumps
there as a step in history, so Back returns. The header is rendered in a shadow DOM. It moves the
page down by its height (`--served-html-top` on `<html>`), and bars the page pins near the top (a
pixel `top` under 120px, from its own stylesheet or inline style, not inside a transformed box)
move below it. A page that fills the window and scrolls inside is fitted below the header instead.
A page that pins its own row of section links keeps it and gets no second row. The header takes
its light or dark look from the page's background, and a page shown inside a frame gets none. Pages need
nothing for it. The same script opens links that leave show-me (another origin, or this origin outside
`/html/`) in a new tab when clicked; show-me links, `#anchors`, `mailto:`/`tel:`, links with their own
`target`, modifier clicks, clicks without the reader's gesture, links in a frame whose sandbox the
page cannot check (or that forbids popups), links inside closed shadow roots or inline `srcdoc` frames,
clicks a page stops with `stopImmediatePropagation()` or in the capture phase, and a show-me link a page
points elsewhere during the click behave as before. Siblings
(images, CSS) resolve relative to the page as usual. Responses are `no-cache`, so a rewritten
file shows on refresh with no restart.

Static assets (including videos and ZIPs) stream in chunks, support single byte-range requests
and send `ETag`/`Last-Modified` validators, so unchanged assets can revalidate with `304`.
Malformed or multiple ranges get the full file; unsatisfiable ranges get `416`. A positive
suffix range on an empty file gets an empty `200`. `If-Range` requires an exact strong ETag;
date validators get the full file because file timestamps can be preserved across replacements.
HTML pages still get a full `200` response with the header injected, without ranges or validators.
The injected `_shell.js` and `_comments.js` carry a content `ETag` (gzipped when the browser accepts it), so a phone on a slow
link revalidates them with a `304` instead of downloading them again.

## Workflow

**Step 1 — put the file in place.**

```
~/served-html/<short-slug>/index.html
```

(or under the `ROOT=` that `htmlserve.sh status` prints, if the user keeps pages elsewhere).

Self-contained apart from Mermaid, which the server itself serves at
`/html/_vendor/mermaid-11.17.2.min.js` (load it with `<script src>`; no CDN); `<meta charset="utf-8">`
and a viewport meta. A `<title>` is what the index lists, so give it a real one.

**Step 2 — ensure the server and get the URL.**

```bash
bash <skill-dir>/scripts/htmlserve.sh ensure <slug> [--label "what changed"]
```

Idempotent. It also saves the page as a new **version** when it changed (`VERSION=<n>`), so run
it again after every rewrite; see *Versions*. `VERSION_ERROR=` means the page is served but this
state was not saved: if it kept changing while it was copied, run `ensure` again once your edits
are done; otherwise the line says what failed. Starts the server only when nothing listens on the port (via launchd,
`nohup` fallback); a server that is there is never restarted, so other agents' readers and waits keep going.
ensures the HTTPS route, then prints `KEY=VALUE` lines: `URL` for the page and `URL_INDEX` for the
list of everything. Hand over `URL`; on the tailnet it uses the full Tailscale DNS
name required by the certificate. `URL_SHORT` and `URL_FULL` are compatibility aliases for
the same HTTPS URL. `URL_IP` is an HTTP diagnostic fallback, not the default to share.
`URL_LOCAL` opens on this computer only. `UPDATE_READY=` means the show-me plugin was updated and its page server
still runs the version before: the page is fine, so hand it over, and mention that a restart (`htmlserve.sh install`,
a second or two) brings the update. Run it only when the user says yes.

**`THIS_COMPUTER_ONLY=`** means the user set show-me up for this computer alone: give them `URL` and say
it opens here only. If they want it on their phone, they need Tailscale and `htmlserve.sh tailnet on`. That
shows their pages to everyone who can reach this computer on their tailnet, at a workplace that may be
colleagues, so say so and run it only when they have said yes. It restarts the server.

**`ERROR=there is no link to hand over`** (exit 2) means show-me is on the tailnet and Tailscale doesn't
work. The page is saved and live on this computer, where the user probably isn't: don't hand that address over
as the link. Tell them the reason; if it names an approval link, pass that on. Run `ensure` again once it works.

If it reports the port is held by another process, that is an old per-page server or
something else on 8799: show the `HOLDER=` line and stop it (`kill <pid>`) before retrying.
`ERROR=cannot reach port … from here` means your shell is sandboxed: run `ensure` again outside the sandbox.
A server that is up but does not pass the health check is left running and reported (exit 1): try again in
a minute, and ask the user before restarting it, since other agents' pages and waits use it.

**Step 3 — confirm, then hand off.**

```bash
curl --fail --silent --show-error --resolve '<tailscale-dns-name>:443:<IP>' \
  -o /dev/null -w '%{http_code}\n' '<URL from ensure>'  # expect 200; drop --resolve for a 127.0.0.1 URL
```

Use `--resolve` when this machine cannot resolve its own MagicDNS name; it still validates
the real HTTPS certificate. Do not use `-k`. Give the HTTPS URL and say it is tailnet-only:

Home searches the words inside pages and
their comments, replies and answers, not just titles. The index is `search.db` beside `state.db`:
derived, rebuilt in the background, safe to delete. Nothing scans on a timer: the index is brought up
to date when the server starts, when a comment arrives, and when someone searches. A page written
without `ensure` shows up in that search's results a moment later, as they refresh themselves.

> Live on your tailnet: https://<tailscale-dns-name>/html/files/<slug>/

A 200 proves the page is reachable. It never proves they have looked at it.

## Comments: feedback from the page to the agent

Every served page also gets a **Comment** button (bottom right, `/html/_comments.js`), like
comments on a Claude artifact. It rises above a page's own fixed or sticky bottom bar, so a bar
there keeps its buttons; any other control in that corner gets covered. The user selects text,
taps Comment, writes, and sends. Comments
and replies live in `~/.local/share/served-html/state.db`, outside the served root, so they are
never reachable as pages. Writes are accepted only through the HTTPS address, or on this computer through
`127.0.0.1` or `localhost`, from the page's own origin, and from a **paired** browser (paired once for each
of those addresses). Reading a thread is open on the tailnet. The box and Send
show once the thread has loaded; a load that stalls (a slow or relayed phone link) gives up after
10 s (longer after a timeout, up to 40 s) and offers Retry, and only one load runs at a time.

```bash
htmlserve.sh pair                          # 10-minute code; the user enters it in the Comment sheet
htmlserve.sh devices | revoke <id>         # paired browsers
htmlserve.sh pending [--all]               # pages with unhandled comments: this repo's, or every one
htmlserve.sh wait <slug> --timeout 30m     # exit 0 with the open comments, 3 (NOTHING_NEW) on timeout
htmlserve.sh comments <slug> [--all]       # the page's state, then open comments with quotes and replies
htmlserve.sh claim <slug>...               # take the page(s), then print the brief and open comments
htmlserve.sh read <slug> [<id>...]         # mark comments read (all open ones without ids)
htmlserve.sh reply <slug> <id> "text"      # appears under the comment on the page
htmlserve.sh ack <slug> <id>... --note "what you did"
htmlserve.sh brief <slug> [- | "text"]     # print the handoff brief, or replace it (- reads stdin)
htmlserve.sh done <slug> "why"             # close the page; refused while comments are open
htmlserve.sh release <slug>                # give it back without closing it
htmlserve.sh archive <slug>                # off Home's open list once the work is finished
htmlserve.sh unarchive <slug>              # back on Home's open list
htmlserve.sh help                          # all of it, in full
```

When you want feedback on a page, start `wait <slug>` **in the background** before handing over,
so you are woken if the user comments while you are still working. `wait` returns at once while
open comments exist, and acked comments no longer count, so after you ack, re-arm with a plain
`wait <slug>`. Use `--after <id>` only to skip open comments you are deliberately leaving for
later; `<id>` is the highest of *the user's* comment ids you have read, never a reply id. Start
a new wait when one times out. When it wakes you, `claim <slug>` **before you act**; if that is
refused (or the wait printed `CLAIMED_BY=`), another agent has the page, so stop. Then act,
`reply` if there is something to say, and `ack` with a note. Ack a comment you will not act on
too, with the reason.

**Read receipts.** Each of the user's comments shows how far it got, like a messenger's marks:
**Sent** (saved), **Delivered to Claude** (a `wait` handed it to an agent), **Read by Claude** (an
agent looked at it itself), **Claude replied**, **Done** (acked, or the user read the reply). The
names are the agent kind only, never a session. A background `wait` only delivers, because its
agent may be busy with something else. `claim`, `comments`, `read`, `reply` and `ack` mark the
comments they touch read, so the moment you take a comment in, run one of them: normally the
`claim` you run anyway when a wait wakes you. If you read a comment some other way (a teammate
pasted it, say), run `read <slug> <id>`. Reading needs no claim, only your identity. Never mark a comment read that you
have not looked at: the user relies on the mark to know someone is on it.

While a `wait` runs it checks in every 10 seconds, and the page says "No agent is waiting on this
page" under a comment still at Sent when none has checked in for 30 seconds. So keep a wait running
on a page you expect comments on.

**A reply completes the comment once the user reads it.** When a paired browser opens Comments
with your reply in it, the comment counts as handled, as if you had acked it: it leaves `pending`
and `wait`, and `comments --all` says `complete: the user read the reply`. So reply with the
answer, not with "on it": anything still to do after a reply lives in your brief, not in the open
comment. You can still ack it afterwards to add a note.

Comments are durable, not delivered: once your session ends or your wait lapses, nothing wakes
you. They stay open for whoever runs `pending` next. So never tell the user an agent will see a
comment. The composer says a comment is saved "until an agent picks it up", never naming one, for
the same reason; the marks only ever state what already happened.

A show-me DECIDE page sends its answers the same way, as one comment tagged `[answers]`: the
response text the user saw, plus each answer as data (`comments <slug> --json` → `data.answers`).
Sending again replaces an open set no agent has handled (`[answers, replaced by #N]`), so only
the newest set is open, and `ack` refuses a replaced one, naming the newer. Answers are accepted
only from the page as it is now; a tab left open on an older version is told to reload. Build
only on `[answers]`; a plain comment is feedback.

**Skills in comments.** Typing `$` in the composer lists the installed skills and narrows as the user
types; picking one puts an inline token in the text, shown by name. Each picked skill is asked for,
with no limit; the comment's text keeps `$name` where the token sits. Pasted or dropped text is
always plain, so a `$word` the user did not pick (`$path`, a shell line) asks for nothing. Only
comments written in this composer carry the request, saved with the text exactly as written;
comments from an earlier composer keep what they asked for then; older unmarked comments, your
replies and DECIDE answers never ask for anything. `comments`, `wait` and
`claim` print a `skills:` line under such a comment with the names in your spelling (`/name` for
Claude, `$name` for Codex), checked against the saved request (`--json`: `skill_request`). Load each
and take its input from the user's message, not from that line. If one will not load, say so in
your reply and do not substitute another; if the line says `not verified`, use none and ask. Nothing
is typed into your terminal: the request reaches you only when you read the comment, and the page
says what was asked for, never that a skill ran.

### Handing a page between agents

`ensure <slug>` records once who published the page (your session id) and from which repo, branch
and commit, so run it from the repo the page is about. `pending` then lists only the current
repo's pages with open comments, matching every worktree of it, and counts the rest. Use
`--all` for those and for pages published before this existed. Outside a repo, or without git,
`pending` lists everything. A page with no open comments is not pending; when the user names one, use its slug.

**The claim is the only lock.** `reply`, `ack`, writing a `brief`, `done` and `release` need it, and an
unclaimed page is claimed on first use, so the agent that published a page just works. Another
agent's writes are refused. It guards cooperating agents' writes to the page's thread; it cannot
stop edits already under way, which is why you claim before acting. Claims never expire: one says
who took the page and when, not that the agent is alive. Take a page over only when the user asks,
with `claim <slug> --takeover --because "…"`; the old holder's writes then fail for as long as
the new holder keeps it. Age alone is never permission to take over.

You are identified by `CLAUDE_CODE_SESSION_ID` or `CODEX_THREAD_ID`, which survive a resume. The
identity is the lock's key, not a label: `--as` and then `SERVED_HTML_AGENT` come before those two, so give them
something unique to the session, never a shared name. A subagent that must write to a page
gets the parent's identity explicitly (`--as`), and only one of them writes at a time.

**Keep a brief** whenever the page asks for something, so a fresh agent can resume it without
your session:

```bash
htmlserve.sh brief <slug> - <<'BRIEF'
Asks: which rollback to keep. Pin -> edit deploy/values.yaml; revert -> open a revert PR.
Allowed without asking: edit the branch; not merging or deploying.
Repo ~/code/app, branch fix/rollback @ 1a2b3c4.
Done so far: opened PR #812 (draft). Next: apply the chosen rollback, then ack.
BRIEF
```

Record each action with its result (commit, PR URL) as you go. On resume, check the repo and
GitHub before repeating anything, since a killed agent may have done it already.

**To resume** a page (yours after a restart, or one the user points you at): find it with
`pending` (or take the slug the user gave) → read `brief <slug>` and `comments <slug>`, which need
no claim and show who holds it and since when, with resume commands for the holder's session
(which has the claim) and the creator's (which has the context) → `claim <slug>` →
check the current state of the repo and GitHub → act → `reply` and `ack` → update the brief. If
the claim is refused, the page is someone else's: tell the user who holds it and since when, and
take it over only if they say so, or resume that session instead. When the question is settled,
`done <slug> "why"`; it is refused while a comment of the user's is open, and a new
comment reopens the page. If you stop without finishing, update the brief and `release <slug>`.

Once nothing more will happen on a page you made, `archive <slug>` takes it off Home's open list,
so the user sees what is still open. It stays searchable and under Home's Archived switch, and
anything new on it (a comment, a reply, a saved version) puts it back. It is refused while one of
the user's comments is open or another agent holds the page. Archive only your own finished pages.

The page shows facts only: "Picked up by Claude at 10:42" while one of the user's comments is open
(or the page has none), or "Done: why" once nobody holds it. A claim never expires, so this says who
took the page, not that anyone is still there. Your replies are signed with your agent kind (Claude,
Codex), never the session. The index (`URL_INDEX`) lifts pages with unanswered comments or unseen
replies into an **Active** section at the top, gives each page one state chip (open count, new reply
or Done), and names the holder by the same rule. Open there means what the page's sheet marks Open:
no reply yet. A reply the user has not read yet shows as New reply; once read, the comment is
complete and the page goes quiet. A claim alone never keeps a page at the top.

### Versions

Like republishing an artifact: each `ensure <slug>` saves the whole page folder as it is then as
the next version, outside the served root (dot entries, logs, archives, temp files and symlinks
leaving the page are skipped; an unchanged page saves nothing). Only what an `ensure` saved can
come back, so run it after every rewrite, and once before overwriting a page that has none yet. The live URL always
shows the newest files. Old versions stay readable at `/html/v/<slug>/<n>/`, listed in the
page's Versions panel, and a page left open offers a Reload button next to Comment when you rewrite it.

A comment is pinned to the version the user was reading. A comment on a page you rewrote
without `ensure` saves that state as a version first; one written on a page that has since
changed again is kept without a version rather than pinned to the wrong one. `comments` notes
`(on v2; latest is v3)` when they differ, so read the comment against that version before you act.

```bash
htmlserve.sh versions <slug>             # newest first, with labels and comment counts
htmlserve.sh label <slug> [n] "text"     # name a version (default: the latest); labelled ones are kept
```

The newest 20 versions are kept, plus labelled ones and any a comment points to.

What changed between two versions is its own page, `/html/changes/<slug>/?from=<a>&to=<b>`: the
newer version with added words tinted, removed ones struck where they were, and changed areas of
pictures framed. Link it when you tell the user what you changed. The server keeps the last version
each page was opened at (by any paired browser), so Home says **New** or **Updated**,
and a page opened after an update offers what changed since the version seen.

## Other commands

```bash
htmlserve.sh url [slug]    # URLs only, no start
htmlserve.sh status        # RUNNING=<pid> (yes if the pid can't be seen), HEALTH=failed if it doesn't answer, LAUNCHD=loaded|not-loaded
htmlserve.sh stop          # stop backend and remove only its /html HTTPS route
htmlserve.sh tailnet       # on: the user's other devices can open pages; off: this computer only. `tailnet on|off` changes it
htmlserve.sh install       # rewrite + reload the launchd agent (after editing the server)
```

`SERVED_HTML_PORT` and `SERVED_HTML_ROOT` override the backend defaults for all commands.
The HTTPS mount is `/html`. If that mount belongs to another backend, the helper reports
the conflict rather than overwriting it. Never use `tailscale serve reset` for this service.

After changing the server, run `./scripts/check.sh` from the repo root and
`node scripts/e2e_header.mjs`, `node scripts/e2e_comments.mjs`, `node scripts/e2e_decide.mjs`, `node scripts/e2e_skills.mjs`,
`node scripts/e2e_composer.mjs`, `node scripts/e2e_changes.mjs`, `node scripts/e2e_search.mjs`, `node scripts/e2e_refresh.mjs`,
`node scripts/e2e_links.mjs`, `node scripts/e2e_archive.mjs` and `node scripts/e2e_slow_api.mjs` from the skill (headless Chrome
against an isolated server), then
verify the HTTPS page, ZIP download, index, header and the Comment button. After changing
`htmlserve.sh`, also run `python3 -m unittest test_htmlserve_ensure.py` from the skill's `scripts/`
(macOS with Tailscale up, about 2 minutes; it skips elsewhere, so `check.sh` and GitHub leave it out), and
`test_htmlserve_local.py` (no Tailscale needed, about a minute; GitHub runs it).

## Pitfalls

- **Do not open a local browser.** `open`, `osascript`, `xdg-open` show the page on this
  machine's display, which nobody is looking at.
- **Do not bind anything to `0.0.0.0`.** That puts it on the LAN.
- **Never link a `100.x` or `*.ts.net` URL anywhere public** (PR, issue, chat): it is
  non-routable off the tailnet and reads as noise.
- **Serving a directory outside `~/served-html`** is the one case for an ad-hoc server. Prefer
  copying it under the root instead (a link out of the root is refused). If you must, `scripts/tailnet_info.sh <port>`
  still prints the tailnet IP and a free port for a one-off `python3 -m http.server`; run it with
  `run_in_background: true` and tell the user how to stop it.
- **A directory directly under the root that has its own server** (e.g. an app's data store) must not be
  exposed here: drop an empty `.htmlserve-ignore` file in it and the shared server hides it from
  the index and returns 404 for `/files/<dir>/...`.
- **On the tailnet, HTTPS is the default.** Use the full DNS name and `/html/` path returned by the helper.
  The short machine name (`https://<machine>`) or `https://<100.x-IP>` does not match the certificate. These links still
  require Tailscale access; colleagues outside the tailnet need the downloaded file.
