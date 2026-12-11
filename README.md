# show-me

Let your AI agent show you things instead of describing them. show-me gives Claude Code or Codex a page to draw on: a plan with diagrams, three designs side by side, a report. You read it in your browser or on your phone, comment on it where you read, and the agent picks the comments up.

It runs on your own computer. One small server shows every page in `~/served-html` there and, if you say so, on your phone and other devices over [Tailscale](https://tailscale.com). The server is plain Python using only its standard library. There is no pip install, database server or build step.

## Try it

```bash
git clone https://github.com/bjarkehs/show-me ~/code/show-me
cd ~/code/show-me
./bin/show-me try
```

(Given a zip instead? Unpack it there: `unzip ~/Downloads/show-me.zip -d ~/code`.) It prints a link to a first page, and a code so you can comment on it. Ctrl-C ends the trial and leaves nothing behind but this folder.

## Install it

**As a Claude Code plugin:**

```bash
claude plugin install show-me --marketplace bjarkehs/show-me
```

Start a new Claude Code session and ask it to show you something. The page server starts with the first page, and from then on at every login (on a Mac). To update it, run `claude plugin update show-me@show-me` and, in a new session, ask Claude to run `show-me install`, which restarts the page server on the new version.

**Or from this folder,** which also covers Codex. Use one or the other for Claude Code; with both, it lists every skill twice.

```bash
./bin/show-me install
```

This starts the page server at every login (on a Mac), adds a first page if you have none, and adds two skills, `show-me` and `serve-html-tailnet`, to Claude Code and Codex. Both run from this folder, so don't move it afterwards, or run `install` again if you do. Run it from the Mac's own desktop, not over SSH.

Then start a new agent session and ask for something visual:

- "show me the plan as a page"
- "give me three options for the settings page"
- "make a page comparing these two approaches"

The agent writes the page, publishes it and gives you the link. To ask for the skill by name, type `/show-me` in Claude Code (`/show-me:show-me` with the plugin) or `$show-me` in Codex. If you already have a skill with one of those names, `install` leaves it alone and says how to replace it.

**You need** a Mac or Linux, Python 3.9 or newer (`python3 --version`), `curl` and, on Linux, `lsof`. For the screenshots an agent takes to check its own drawings: Node.js 22 or newer and Google Chrome (if it isn't in `/Applications`, set `CHROME=/path/to/chrome`). On a Mac with [Homebrew](https://brew.sh), `brew bundle --file Brewfile` installs Python and Node.js.

## On your phone

Your pages open on this computer only, until you say otherwise. (Anyone else who uses this computer can open them too.)

1. Install [Tailscale](https://tailscale.com/download) on this computer and on your phone, signed into the same account. It connects your devices privately; it is not on the open internet.
2. In the Tailscale admin console, open **DNS** and turn on **MagicDNS** and [**HTTPS Certificates**](https://tailscale.com/docs/how-to/set-up-https-certificates). Certificates are public records, so this computer's Tailscale name (for example `my-mac.tail1234.ts.net`) becomes publicly visible. Your pages don't.
3. Turn it on:

   ```bash
   ./bin/show-me tailnet on
   ```

Open the printed `URL_INDEX` on your phone: it lists all your pages. Use the full name it prints; the computer's short name or Tailscale number (`100.x.y.z`) doesn't match the certificate.

Anyone your Tailscale network lets reach this computer can read your pages. On a work network that may be your colleagues. `./bin/show-me tailnet off` takes the pages off again. It never uses Tailscale Funnel, which would make them public, and refuses to run on a name Funnel has made public. It leaves any other addresses you serve alone.

## Make a page yourself

```bash
mkdir -p ~/served-html/hello
cp examples/hello/index.html ~/served-html/hello/
./bin/show-me ensure hello
```

Any folder `~/served-html/<name>/index.html` is a page. Give it a `<title>`; that is what Home lists. Images and CSS next to it load as usual. A folder without `index.html` shows a list of its files, and a loose `~/served-html/<name>.html` is a page too. Edit the file and refresh to see the change. `ensure` also saves a version you can go back to.

## What a page can do

**Header and sections.** Every page gets a bar at the top with **‹ Home**, the page title and, once there are two saved versions, **Versions**. The page's `<h2>` headings become its sections (or its `<h3>`s, if it has fewer than two `<h2>`s): tabs on a phone, a list down the left on a wide screen. Tap the title to see them all. A long heading can have a short tab name:

```html
<h2 data-toc="Risks">Risks and open questions</h2>
```

**Home** lists every page, newest first, and searches the words inside pages and their comments. Pages with new comments or replies move to the top.

**Versions.** Each `ensure` saves the page as a new version if it changed. Older versions stay readable from the Versions panel, which also shows what changed since the version before.

```bash
./bin/show-me ensure hello --label "First draft"
./bin/show-me versions hello
```

**Comments.** Tap **Comment** to leave a note for the agent. Select some text first to quote it. Each browser has to be paired once before it can comment: run `pair` on the computer and type the code into the Comment sheet within 10 minutes.

```bash
./bin/show-me pair
```

Your agent picks comments up with these commands. A comment shows Sent, Delivered, Read, Replied or Done, so you can see how far it got. Commands that answer or take a page need to know which agent is acting; Claude Code and Codex supply that themselves. To try them in a plain Terminal, add `--as me`, for example `./bin/show-me reply hello 3 "Thanks" --as me`.

```bash
./bin/show-me wait hello                  # wait until there is a new comment
./bin/show-me comments hello              # list the open comments
./bin/show-me reply hello 3 "Fixed the date."
./bin/show-me ack hello 3 --note "Changed the date in the table"
```

**DECIDE pages.** When an agent needs your answers before it builds something, show-me makes a DECIDE page: the plan as short statements, with questions under them and the agent's suggestion marked. Pick your answers and press **Send**. They arrive as one comment that `wait` picks up.

**Handover briefs.** An agent can leave a short note on a page so that another agent can carry on if its session ends:

```bash
./bin/show-me brief hello "Asks: which date format to use. Next: update the table."
./bin/show-me claim hello                 # take the page over, then read the brief and comments
```

`./bin/show-me help` lists every comment command.

## Everyday commands

```bash
./bin/show-me ensure my-page   # start the server if needed, save a version, print the URL
./bin/show-me url my-page      # print the URL without starting anything
./bin/show-me status           # is it running?
./bin/show-me tailnet on       # open pages on your other devices too (tailnet off: this computer only)
./bin/show-me install          # restart it after updating the code or moving the folder
./bin/show-me stop             # stop it and remove its /html address
```

Inside an agent session the skills call the same script, `skills/serve-html-tailnet/scripts/htmlserve.sh`. With the plugin, ask Claude for these, or leave out the `./bin/`: Claude has the `show-me` command itself.

| Setting | Default |
| --- | --- |
| Pages folder (`SERVED_HTML_ROOT`) | `~/served-html` |
| Port on this Mac (`SERVED_HTML_PORT`) | `8799` |
| Comments, versions and pairing | `~/.local/share/served-html/` |
| Log | `~/.cache/served-html.log` |
| Whether pages are on your tailnet | `~/.local/share/served-html/tailnet` |
| The plugin's page server | `~/.local/share/show-me/app/` |
| Service file | `~/Library/LaunchAgents/local.served-html.plist` |

To use another folder or port, set the variable on `install` and on every later command, for example `SERVED_HTML_PORT=8800 ./bin/show-me install`. Only one install per Mac user is supported. To hide a folder directly in `~/served-html`, put an empty `.htmlserve-ignore` file in it.

## If something goes wrong

```bash
./bin/show-me status
tail -n 50 ~/.cache/served-html.log
curl --fail http://127.0.0.1:8799/html/api/pages     # is the server itself answering?
```

- `THIS_COMPUTER_ONLY=...`: show-me is set up for this computer only. To change that, see [On your phone](#on-your-phone).
- `there is no link to hand over`: the pages work on this computer, and the line says why your other devices can't open them. Fix it and run `./bin/show-me ensure`; nothing needs restarting.
  - `Tailscale is not connected`: it is not running or not signed in.
  - `Tailscale Serve is waiting`: open the link it shows, approve, and run it again.
  - `address /html already belongs to ...`: another program already uses that address. Check `tailscale serve status`. Never run `tailscale serve reset`; it removes every address Tailscale serves, not just this one.
- `port ... held by another process`: the `HOLDER=` line names the program using the port. Stop it or pick another port.
- The server answers but the HTTPS address does not: check that HTTPS Certificates is on and that you used the full `.ts.net` name.
- `This page server does not answer under this address`: open a page at the address `./bin/show-me url` prints. The server answers only under its own names, so that other websites can't reach your pages through your browser: the full `.ts.net` name, and on port 8799 also the Mac's tailnet number, its short tailnet name, `localhost` and `127.0.0.1`. An SSH tunnel has to keep the same port number, and a web address of your own in front of it has to be given to the server as `--origin`, which then takes the `.ts.net` name's place.
- After moving the folder or upgrading Python, run `./bin/show-me install` again.

## Uninstall

```bash
./bin/show-me uninstall
```

That stops the server, takes it off Tailscale and removes its service and the skill links. If you use Tailscale, do it while Tailscale runs. Your pages, comments and old versions stay; it prints where they are, so you can delete them, and this folder, if you like.

If you have the plugin, ask Claude to run `show-me uninstall`, and then run `claude plugin uninstall show-me`. Without the first, the page server keeps running; `bash ~/.local/share/show-me/app/htmlserve.sh uninstall` stops it afterwards too.

## On Linux

Everything above works, except that nothing starts the server at login: `./bin/show-me ensure` starts it when it isn't running.

## Moving pages to another Mac

Install show-me on the new Mac first, then copy the contents of `~/served-html`, keeping file times (Home sorts by them). From the new Mac:

```bash
rsync -a old-mac:served-html/ ~/served-html/
```

The new Mac has its own tailnet name, so use the URLs it prints. Don't copy the old service file, logs or Tailscale state. Comments and versions are not part of this copy.

## Help, changes and licence

[CONTRIBUTING.md](CONTRIBUTING.md) says what help to expect and how to change the code, and [SECURITY.md](SECURITY.md) who can see your pages and where to report a hole. show-me is free to use under the [MIT licence](LICENSE).
