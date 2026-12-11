# Vendored files

Exact copies of outside code that pages load from the page server at `/html/_vendor/<file>`, so no
page pulls new code from the internet when it is opened. Each file name carries its version, so the
server caches it for a year and never changes what an existing name holds.

| File | Source | Released | SHA-256 |
|------|--------|----------|---------|
| `mermaid-11.17.2.min.js` | npm `mermaid@11.17.2`, `dist/mermaid.min.js` (MIT, `mermaid-LICENSE`) | 2026-08-25 | `581ed7d74bd9048d0e3a91363927d72ef22942d7722546b27f7cc29e35390eb8` |

The server refuses to serve a file whose bytes do not match the hash recorded in
`served_html_server.py` (`VENDOR_FILES`).

## Adding a newer version

1. Pick a release that is at least two weeks old. Take the file from the npm tarball
   (`npm pack mermaid@<version>`), check the tarball's integrity against `npm view mermaid@<version> dist.integrity`,
   and compare its SHA-256 with the same file on the CDN.
2. Add it beside the old one under its own versioned name; keep the old file, because saved pages point at it.
3. Add the name and hash to `VENDOR_FILES`, set `MERMAID` to the new name, update the table above, and change
   the path in `skills/show-me/SKILL.md` and `skills/serve-html-tailnet/SKILL.md`. The tests check that the
   skills name a file the server serves.
