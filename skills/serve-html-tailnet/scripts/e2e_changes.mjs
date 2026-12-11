// End-to-end check of what changed between versions: last seen kept by the server, the Updated chip and
// pill, the Versions panel link, and the marked page with its picture compare.
// Usage: node e2e_changes.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, origin, cli, send, js, shadow, shot} = await rig(process.argv[2]);
const picture = fill => `<svg xmlns="http://www.w3.org/2000/svg" width="200" height="120"><rect width="200" height="120" fill="#dbeafe"/>`
  + `<rect x="120" y="30" width="50" height="40" fill="${fill}"/></svg>`;
const write = (slug, body, fill) => {
  fs.mkdirSync(path.join(pages, slug), {recursive: true});
  fs.writeFileSync(path.join(pages, slug, 'index.html'), `<!doctype html><meta charset="utf-8"><title>Release notes</title>`
    + `<body style="font:16px sans-serif;margin:24px">${body}<figure><img src="pic.svg" alt="Board"></figure></body>`);
  fs.writeFileSync(path.join(pages, slug, 'pic.svg'), picture(fill));
};
const R = `document.getElementById('served-html-shell').shadowRoot`;
const open = async url => { await send('Page.navigate', {url}); await sleep(300); };

write('notes', '<h1>Release notes</h1><p>The build is green on main.</p><ul><li>Faster search</li><li>Old exporter kept</li></ul>', '#1d4ed8');
cli('record', 'notes', '--label', 'first draft');

// Pair this browser, then open the page: v1 counts as seen, and a page you have seen has no chip.
await open(`${origin}/html/files/notes/`);
const code = cli('pair').match(/CODE=(\S+)/)[1];
await js(`fetch('/html/api/pair',{method:'POST',headers:{'Content-Type':'application/json','X-Served-Html':'1'},body:JSON.stringify({code:${JSON.stringify(code)},label:'E2E'})}).then(r=>r.json()).then(p=>{localStorage.setItem('served-html-key',p.key);return p.paired})`);
await open(`${origin}/html/files/notes/`);
await until(() => cli('versions', 'notes') && js(`fetch('/html/api/comments?page=notes').then(r=>r.json()).then(t=>t.seen&&t.seen.n)`), 'v1 seen');
assert.equal(await js(`${shadow('#diff')}.hidden`), true, 'no pill on the version you saw');

write('notes', '<h1>Release notes</h1><p>The build is green on main and on the release branch.</p><ul><li>Faster search</li></ul><p>Exports moved to the new tool.</p>', '#dc2626');
cli('record', 'notes', '--label', 'second draft');

// Home says Updated, quietly, without lifting the page into Active.
await open(`${origin}/html/`);
await until(() => js(`!!document.querySelector('li[data-slug="notes"] .vs.updated')`), 'Updated chip');
assert.equal(await js(`document.querySelector('#active').hidden`), true);
await shot('1-home-updated', {dark: true});

// The page offers what changed since the version you saw.
await open(`${origin}/html/files/notes/`);
await until(() => js(`!${shadow('#diff')}.hidden&&/change/.test(${shadow('#diffMore')}.textContent)`), 'pill with count');
assert.equal(await js(`${shadow('#diffText')}.textContent`), 'Updated since v1');
await shot('2-page-pill', {dark: true});

// Opening the page saw v2: Home has no chip for it any more, on any paired browser.
await open(`${origin}/html/`);
await until(() => js(`!!document.querySelector('li[data-slug="notes"]')`), 'home');
assert.equal(await js(`!!document.querySelector('li[data-slug="notes"] .vs')`), false, 'seen once opened');

// A page made now and never opened is New.
write('fresh', '<h1>Fresh</h1><p>Never opened.</p>', '#16a34a');
cli('record', 'fresh');
await open(`${origin}/html/`);
await until(() => js(`!!document.querySelector('li[data-slug="fresh"] .vs.new')`), 'New chip');

// The Versions panel links to what changed in the version on screen.
await open(`${origin}/html/files/notes/`);
await until(() => js(`!!(${R}&&${R}.querySelector('#tab'))`), 'Versions button');
await js(`${R}.querySelector('#tab').click()`);
await until(() => js(`!${R}.querySelector('#wc').hidden`), 'What changed link');
assert.match(await js(`${R}.querySelector('#wc').textContent`), /What changed in v2 ›\s*since v1/);
await shot('3-versions-link', {dark: true});
const href = await js(`${R}.querySelector('#wc').getAttribute('href')`);
assert.equal(href, '/html/changes/notes/?from=1&to=2');

// The marked page: new words tinted, removed ones struck, the removed item folded, the picture framed.
await open(origin + href);
const F = `document.getElementById('frame').contentDocument`;
await until(() => js(`!document.getElementById('stage').hidden`), 'marked page');
assert.match(await js(`[...${F}.querySelectorAll('ins.rl-ins')].map(e=>e.textContent).join('|')`), /and on the release branch/);
assert.ok(await js(`${F}.querySelectorAll('.rl-add,.rl-ins').length>=2`), 'added paragraph washed');
assert.match(await js(`[...${F}.querySelectorAll('.rl-gone,.rl-rem,del.rl-del')].map(e=>e.textContent).join('|')`), /Old exporter kept/);
await until(() => js(`[...document.querySelectorAll('#over .ring')].some(r=>!r.hidden&&r.querySelector('.fr'))`), 'picture framed');
assert.match(await js(`document.getElementById('pairText').textContent`), /v1 → v2/);
assert.equal(await js(`document.getElementById('pageTitle').textContent`), 'Release notes');
await shot('4-changes', {dark: true});

// The picker lists both versions; the inspector compares the picture.
await js(`${F}.querySelector('img.rl-pic').click()`);
await until(() => js(`document.getElementById('insp').open&&!document.getElementById('itabs').hidden`), 'inspector with compare views');
assert.match(await js(`document.getElementById('inote').textContent`), /place differs/);
await sleep(200); await shot('5-inspector');
await js(`document.getElementById('insp').open&&document.getElementById('insp').close()`);
await js(`document.getElementById('pair').click()`);
await until(() => js(`document.getElementById('pick').open`), 'picker');
assert.equal(await js(`document.querySelectorAll('#pickList li').length`), 2);
await shot('6-picker');

// Unpaired, nothing is offered and nothing is recorded.
await send('Network.enable');
await send('Network.clearBrowserCookies');
await open(`${origin}/html/`);
await until(() => js(`!!document.querySelector('li[data-slug="fresh"]')`), 'home unpaired');
assert.equal(await js(`document.querySelectorAll('.vs').length`), 0, 'no chips unpaired');
console.log('ok: changes, chips, pill and Versions panel link');
process.exit(0);
