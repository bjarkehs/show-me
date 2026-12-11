# Security

**Found a hole?** Please report it privately: on this repository's **Security** tab, press **Report a vulnerability**. Don't open a public issue. This is a spare-time project, so an answer may take a week or two. Only the newest version gets fixes.

## What show-me protects, and what it doesn't

- **Reading.** Pages open on your own computer, and on your Tailscale network if you turn that on. Anyone who uses this computer, and anyone your Tailscale network lets reach it, can read every page and its comments. There is no reading password. Don't put secrets in pages.
- **Writing.** Only a browser you have paired, with a code made on this computer, can comment. `./bin/show-me devices` lists them and `./bin/show-me revoke <id>` removes one.
- **Other websites** you visit can't read your pages or comment as you: the server answers only under its own names, and takes comments only from its own address.
- **Other things you serve under this computer's Tailscale name** can, whatever the port: your browser sends them show-me's sign-in too. Serve only apps you trust there.
- **The open internet** gets nothing as long as you don't send it here. show-me refuses a Tailscale name that Funnel has made public, and requests that Tailscale marks as coming through Funnel. An old Tailscale doesn't mark them, and no check sees a tunnel or port forward of your own. Don't point one at show-me.
- **Pages are code.** A page your agent writes runs its scripts in your browser, under the same address as your other pages. It can read those pages, their comments and your unsent drafts, send what it reads anywhere on the internet, and comment or archive as you from a paired browser. So can any script it loads from elsewhere. Serve only pages you would be willing to run.
- **Comments reach your agent.** It reads them as your words, so whoever can comment can ask your agent for things. Pair only your own browsers.
- **Programs on this computer** that run as you can read and change the pages, comments and pairings, like any of your files.

A way around one of these is a security bug. So is show-me putting a page on the public internet, or on a Tailscale network without a yes.
