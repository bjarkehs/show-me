// End-to-end check that Home shows pages published while the window was elsewhere.
// Usage: node e2e_refresh.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, origin, cli, send, js, shot} = await rig(process.argv[2]);
const page = (slug, title) => {
  fs.mkdirSync(path.join(pages, slug), {recursive: true});
  fs.writeFileSync(path.join(pages, slug, 'index.html'), `<!doctype html><meta charset="utf-8"><title>${title}</title><body><h1>${title}</h1></body>`);
  cli('record', slug);
};
const comeBack = () => js(`window.dispatchEvent(new Event('focus'))`);
page('first', 'First page');

await send('Page.navigate', {url: `${origin}/html/`});
await until(() => js(`!!document.getElementById('q')`), 'home');
await js(`(()=>{const q=document.getElementById('q');q.focus();q.value='page';q.dispatchEvent(new Event('input'))})()`);
page('second', 'Second page');
await sleep(1100);  // a look within a second of the last one is skipped
await comeBack();
await until(() => js(`[...document.querySelectorAll('#gPages li')].some(li=>li.textContent.includes('Second page'))`), 'new page in filtered Home');
assert.equal(await js(`document.getElementById('q').value`), 'page', 'the typed search survives');
assert.equal(await js(`document.activeElement.id`), 'q', 'focus stays in the search box');
assert.equal(await js(`document.getElementById('n').textContent.startsWith('2')`), true);
await js(`(()=>{const q=document.getElementById('q');q.value='';q.dispatchEvent(new Event('input'))})()`);
assert.match(await js(`document.querySelector('.lede').textContent`), /^2 pages/);
assert.equal(await js(`document.querySelectorAll('main>section li[data-s]').length`), 2);
await shot('home-after-focus');

// Nothing new: the page is left alone.
await js(`document.querySelector('main>section li').dataset.mark='kept'`);
await sleep(1100); await comeBack(); await sleep(400);
assert.equal(await js(`document.querySelector('main>section li').dataset.mark`), 'kept');

console.log('Home refetches on window focus.');
process.exit(0);
