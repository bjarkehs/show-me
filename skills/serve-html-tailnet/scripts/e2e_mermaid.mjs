// End-to-end check that a page draws Mermaid from the server's own copy, in light and dark, with nothing
// fetched from anywhere else, gzipped on the wire and kept in the browser cache after the first load.
// Usage: node e2e_mermaid.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, until, sleep, here} from './e2e_harness.mjs';

const {pages, origin, shots, cli, send, js, shot} = await rig(process.argv[2]);
const mermaid = fs.readFileSync(path.join(here, 'served_html_server.py'), 'utf8')
  .match(/^MERMAID = "([^"]+)"/m)[1];

fs.mkdirSync(path.join(pages, 'diagram'), {recursive: true});
fs.writeFileSync(path.join(pages, 'diagram', 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Diagram</title>
<style>:root{color-scheme:light dark}body{font:17px/1.6 system-ui;margin:0 auto;padding:0 20px;max-width:640px}</style>
<script src="/html/_vendor/${mermaid}"></script>
<body><h1>Diagram</h1>
<pre class="mermaid">flowchart LR
  Page[Served page] -->|script src| Server[Page server]
  Server -->|checked copy| Mermaid[(${mermaid})]</pre>
<script>
  mermaid.initialize({startOnLoad: false, theme: matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'default'});
  mermaid.run().then(() => document.body.dataset.drawn = 'yes', e => document.body.dataset.drawn = 'error: ' + e);
</script></body>`);
cli('record', 'diagram');

const load = async scheme => {
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: scheme}]});
  await send('Page.navigate', {url: `${origin}/html/files/diagram/`});
  const drawn = await until(() => js(`document.body && document.body.dataset.drawn`), 'mermaid drawn ' + scheme, 15000);
  assert.equal(drawn, 'yes');
  await sleep(200);
  return js(`(() => {
    const svg = document.querySelector('.mermaid svg');
    const node = svg && svg.querySelector('.node rect, .node path, .node polygon');
    return {svg: !!svg, nodes: svg ? svg.querySelectorAll('.node').length : 0,
            labels: svg ? [...svg.querySelectorAll('.nodeLabel')].map(n => n.textContent.trim()) : [],
            fill: node && getComputedStyle(node).fill,
            resources: performance.getEntriesByType('resource').map(r => ({url: r.name, size: r.transferSize, body: r.decodedBodySize}))};
  })()`);
};

const light = await load('light');
assert.ok(light.svg, 'no svg drawn in light');
assert.equal(light.nodes, 3);
assert.deepEqual(light.labels, ['Served page', 'Page server', mermaid]);
await shot('mermaid-light');

const dark = await load('dark');
assert.ok(dark.svg, 'no svg drawn in dark');
assert.equal(dark.nodes, 3);
assert.notEqual(dark.fill, light.fill, 'dark theme draws nodes the same colour as light');
await shot('mermaid-dark');

// Everything the page loaded came from this server.
for (const r of [...light.resources, ...dark.resources]) assert.ok(r.url.startsWith(origin + '/'), 'loaded from outside: ' + r.url);
const first = light.resources.find(r => r.url.endsWith('/_vendor/' + mermaid));
assert.ok(first, 'mermaid not loaded from /_vendor');
assert.ok(first.size > 0 && first.size < first.body / 2, `not gzipped on the wire: ${first.size} of ${first.body}`);
// The second load (dark) was answered from the browser cache: no bytes moved.
const again = dark.resources.find(r => r.url.endsWith('/_vendor/' + mermaid));
assert.ok(again, 'mermaid not loaded on the second visit');
assert.equal(again.size, 0, 'second visit fetched mermaid again instead of using the cache');

console.log(`mermaid e2e ok: ${mermaid}, light fill ${light.fill}, dark fill ${dark.fill}, ` +
  `${first.size} bytes on the wire for ${first.body}; screenshots in ${shots}`);
process.exit(0);
