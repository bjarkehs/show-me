# Working on show-me

- Keep code comments concise. Explain why only when it is not obvious.
- The server and control scripts live in `skills/serve-html-tailnet/scripts/`.
- The server and command line use only Python's standard library and run on Python 3.9; shell scripts run on bash 3.2.
- Run `./scripts/check.sh` before committing changes.
- `~/.claude/skills/<name>` and `~/.agents/skills/<name>` are links into a checkout, so live agents run whatever it
  holds. Work in a separate worktree. Package from Git (`scripts/make-zip.sh`), never from those folders: `cp -R` of a
  linked skill copies the link, and editing that "copy" edits the checkout.
- This folder is also a Claude Code plugin (`.claude-plugin/`). Claude Code keeps each version in a folder of its own and
  deletes it after an update, so from there `htmlserve.sh` runs the server out of a copy, in `~/.local/share/show-me/app`.
  Users get an update only when `version` in `plugin.json` goes up.
- Keep personal names out of scripts and service labels; other people install this too.
- Keep generated pages, credentials, logs, and machine-specific configuration out of Git.
- Pages live outside this checkout, normally in `~/served-html`.
- Changes to Python or the injected header require a service restart to take effect.
- The existing `/html` Tailscale Serve route belongs to this app. Preserve other routes.
