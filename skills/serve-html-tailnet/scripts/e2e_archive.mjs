// End-to-end check of archiving: the header button, Home's Open/Archived switch, search, and coming back.
// Usage: node e2e_archive.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, origin, cli, send, js, shot} = await rig(process.argv[2]);
const page = (slug, title, body = '') => {
  fs.mkdirSync(path.join(pages, slug), {recursive: true});
  fs.writeFileSync(path.join(pages, slug, 'index.html'),
    `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${title}</title><body><h1>${title}</h1><p>${body}</p></body>`);
  cli('record', slug);
};
const arc = sel => `document.getElementById('served-html-shell').shadowRoot.querySelector(${JSON.stringify(sel)})`;
const open = async url => { await send('Page.navigate', {url: origin + url}); await until(() => js(`document.readyState==='complete'`), url); };
page('keep', 'Keep notes');
page('old', 'Old notes');

// Not paired: no button, so nobody meets one that cannot work.
await open('/html/files/old/');
await until(() => js(`!!${arc('#arc')}`), 'header');
await sleep(600);
assert.equal(await js(`${arc('#arc')}.hidden`), true, 'an unpaired browser sees no Archive button');

const code = cli('pair').match(/CODE=(\S+)/)[1];
assert.equal(await js(`fetch('/html/api/pair',{method:'POST',headers:{'Content-Type':'application/json','X-Served-Html':'1'},
  body:JSON.stringify({code:${JSON.stringify(code)},label:'e2e'})}).then(r=>r.json()).then(p=>{localStorage.setItem('served-html-key',p.key);return p.paired})`), true);

await open('/html/files/old/');
await until(() => js(`!${arc('#arc')}.hidden`), 'Archive button for a paired browser');
assert.equal(await js(`${arc('#arc')}.getAttribute('aria-label')`), 'Archive');
await js(`${arc('#arc')}.click()`);
await until(() => js(`${arc('#arc')}.hasAttribute('data-archived')`), 'archived');
assert.equal(await js(`${arc('#arc')}.getAttribute('aria-label')`), 'Unarchive');
assert.equal(await js(`${arc('#note')}.hidden`), false);
assert.match(await js(`${arc('#note')}.textContent`), /^ArchivedUndo$/);
assert.equal(await js(`location.pathname`), '/html/files/old/', 'the page stays where it is');
await shot('1-archived-phone', {dark: true});
assert.equal(await js(`getComputedStyle(${arc('#arc span')}).display`), 'none', 'icon only on a phone');
// Undo puts it back, and offers no undo of the undo.
await js(`${arc('#note button')}.click()`);
await until(() => js(`!${arc('#arc')}.hasAttribute('data-archived')`), 'undone');
assert.equal(await js(`${arc('#note')}.textContent`), 'Unarchived');
assert.equal(await js(`fetch('/html/api/archive?page=old').then(r=>r.json()).then(s=>s.archived)`), false);
// Undo goes back to what was there before the press, even if something new reopened the page meanwhile.
await js(`${arc('#arc')}.click()`);
await until(() => js(`${arc('#arc')}.hasAttribute('data-archived')`), 'archived again');
page('old', 'Old notes', 'an agent saved a version');
await sleep(1100);
await js(`document.dispatchEvent(new Event('visibilitychange'))`);
await until(() => js(`!${arc('#arc')}.hasAttribute('data-archived')`), 'a new version brings it back');
await js(`${arc('#note button')}.click()`);
await sleep(500);
assert.equal(await js(`fetch('/html/api/archive?page=old').then(r=>r.json()).then(s=>s.archived)`), false,
  'Undo of Archive never archives the page again');
await js(`${arc('#arc')}.click()`);
await until(() => js(`${arc('#arc')}.hasAttribute('data-archived')`), 'archived a third time');

// A state read that started before a press never undoes it when its answer arrives late.
await js(`${arc('#arc')}.click()`);
await until(() => js(`!${arc('#arc')}.hasAttribute('data-archived')`), 'unarchived for the late-read check');
await js(`(()=>{const f=window.fetch;window.__f=f;window.__held=0;const hold=new Promise(r=>window.__go=r);
  window.fetch=(u,o)=>String(u).includes('/api/archive?')&&!window.__held?(window.__held=1,f(u,o).then(r=>hold.then(()=>r))):f(u,o)})()`);
await sleep(1100);
await js(`document.dispatchEvent(new Event('visibilitychange'))`);
await until(() => js(`window.__held===1`), 'a state read is on its way');
await js(`${arc('#arc')}.click()`);
await until(() => js(`${arc('#arc')}.hasAttribute('data-archived')&&${arc('#arc')}.getAttribute('aria-busy')!=='true'`), 'archived');
await js(`window.__go()`);
await sleep(400);
assert.equal(await js(`${arc('#arc')}.hasAttribute('data-archived')`), true, 'the late read is ignored');
await js(`window.fetch=window.__f`);

// From 760px the button says what it does.
await send('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
await sleep(200);
assert.notEqual(await js(`getComputedStyle(${arc('#arc span')}).display`), 'none');
await shot('2-archived-desktop');
await send('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 2, mobile: true});

// Home: Open lists only what is not archived; the lede line is the switch.
await open('/html/');
const shown = () => js(`[...document.querySelectorAll('main>section:not([hidden]) li[data-slug]')].map(li=>li.dataset.slug).join(',')`);
assert.equal(await shown(), 'keep');
assert.equal(await js(`document.querySelector('.view a[aria-current]').textContent`), 'Open 1');
assert.equal(await js(`document.getElementById('n').textContent`), '1 page');
await shot('3-home-open', {dark: true});
await js(`document.querySelector('.view a[data-v="archived"]').click()`);
assert.equal(await shown(), 'old');
assert.equal(await js(`location.search`), '?archived');
assert.equal(await js(`document.querySelector('.view a[aria-current]').dataset.v`), 'archived');
assert.equal(await js(`getComputedStyle(document.querySelector('li[data-slug=old] .vs.arch')).display`), 'none',
  'no tag on every row of the Archived list');
await shot('4-home-archived');
await open('/html/?archived');
assert.equal(await shown(), 'old', 'a reload keeps the view');
await js(`document.querySelector('.view a[data-v="open"]').click()`);
assert.equal(await shown(), 'keep');

// Search finds both, and says which one is archived.
await js(`(()=>{const q=document.getElementById('q');q.value='notes';q.dispatchEvent(new Event('input'))})()`);
await until(() => js(`document.querySelectorAll('#gPages li').length===2`), 'both pages found');
assert.equal(await js(`[...document.querySelectorAll('#gPages li')].filter(li=>li.querySelector('.vs.arch')&&getComputedStyle(li.querySelector('.vs.arch')).display!=='none').map(li=>li.dataset.slug).join()`), 'old');
await shot('5-search', {dark: true});
await js(`(()=>{const q=document.getElementById('q');q.value='';q.dispatchEvent(new Event('input'))})()`);

// A switch to Archived while Home is still loading what changed: the answer for Open is dropped and
// Archived is asked for, so the switch keeps its way back even though the last archived page has gone.
cli('unarchive', 'old');
await js(`(()=>{const f=window.fetch;window.__go=null;const hold=new Promise(r=>window.__go=r);
  window.__f=f;window.fetch=(u,o)=>String(u).split('?')[0].endsWith('/html/')&&!window.__held?(window.__held=1,hold.then(()=>f(u,o))):f(u,o)})()`);
await sleep(1100);
await js(`window.dispatchEvent(new Event('focus'))`);
await until(() => js(`window.__held===1`), 'refresh is loading');
await js(`document.querySelector('.view a[data-v="archived"]').click()`);
await js(`window.__go()`);
await until(() => js(`!document.getElementById('nothing').hidden`), 'the Archived list is empty');
assert.equal(await js(`!!document.querySelector('.view a[data-v="open"]')`), true, 'the way back to Open is still there');
await js(`window.fetch=window.__f`);
await js(`document.querySelector('.view a[data-v="open"]').click()`);
assert.equal(await shown(), 'old,keep');
cli('archive', 'old');
await open('/html/');

// Something new brings it back: a new version, seen when Home is looked at again. Looking from the
// Archived list, the list is then empty and the switch still leads back to Open.
await js(`document.querySelector('.view a[data-v="archived"]').click()`);
page('old', 'Old notes', 'one more line');
await sleep(1100);
await js(`window.dispatchEvent(new Event('focus'))`);
await until(() => js(`!document.getElementById('nothing').hidden`), 'the Archived list is empty');
assert.equal(await shown(), '');
await js(`document.querySelector('.view a[data-v="open"]').click()`);
assert.equal(await shown(), 'old,keep', 'back on Home after a new version');
await open('/html/');
assert.equal(await js(`!!document.querySelector('.view')`), false, 'with nothing archived the line is plain again');

console.log('Archiving works from the header, Home switches views, search finds archived pages, and new work brings them back.');
process.exit(0);
