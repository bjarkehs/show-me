# Working on show-me

## What to expect

show-me is a spare-time project, shared in the hope it's useful. Issues and pull requests are welcome, and may wait a while; some will get a no, to keep it small. For anything larger than a fix, open an issue first. Security problems go through [SECURITY.md](SECURITY.md).

Bug reports help most with what you ran, what it printed, and `./bin/show-me status`. Take out your Tailscale name and anything private first.

By sending a pull request you agree that it may be used under the [MIT licence](LICENSE).

## Changing the code

[AGENTS.md](AGENTS.md) has the rules; they're short. Two matter most: the server uses Python's standard library only and runs on Python 3.9, and shell scripts run on the Mac's bash 3.2.

Run the checks before committing. Changes to the server need `./bin/show-me install` to take effect.

```bash
./scripts/check.sh                                       # unit tests; needs Node.js
python3 skills/serve-html-tailnet/scripts/test_htmlserve_ensure.py   # installer tests; needs macOS and Tailscale
node skills/serve-html-tailnet/scripts/e2e_header.mjs    # a browser test; needs Google Chrome
```

The browser tests are the `e2e_*.mjs` files in `skills/serve-html-tailnet/scripts/`. GitHub runs `check.sh` on Linux with Python 3.14 for every pull request.

Pages load Mermaid from the server (`/html/_vendor/`), not from a CDN. The file is an exact, hash-checked copy kept in `skills/serve-html-tailnet/scripts/assets/vendor/`; its README says how to add a newer version.

Claude Code users get a change only once `version` in `.claude-plugin/plugin.json` goes up.

## Making a zip

```bash
./scripts/make-zip.sh           # makes ~/Desktop/show-me.zip from your local main; pull first
```

It holds the committed code and skills only: no pages, comments, settings or uncommitted edits. Give another output file or Git branch as arguments: `./scripts/make-zip.sh /tmp/show-me.zip my-branch`.
