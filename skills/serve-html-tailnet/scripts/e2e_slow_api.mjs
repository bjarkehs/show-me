// End-to-end check of the comment sheet on a slow phone link: a stalled comments request turns into Retry instead
// of "Loading comments…" forever, calls made meanwhile don't pile up, the box and Send come back, a send on a slow
// link still finishes while the poll keeps firing, and a reply cut off mid-body is a failure, not an empty thread.
// Usage: node e2e_slow_api.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, origin, cli, ws, send, js, shadow, shot} = await rig(process.argv[2]);
fs.mkdirSync(path.join(pages, 'demo'), {recursive: true});
fs.writeFileSync(path.join(pages, 'demo', 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Slow link</title>
<body style="font:17px/1.6 system-ui;margin:24px"><h1>Slow link</h1><p>Some text to comment on.</p></body>`);
const page = `${origin}/html/files/demo/`;
const open = () => js(`${shadow('#fab')}.click()`);
const isOpen = () => js(`document.getElementById('served-html-comments').hasAttribute('open')`);

// Pair over a working link first, so only the stall stands between the reader and the box.
await send('Page.navigate', {url: page});
await until(() => js(`!!${shadow('#fab')}`), 'comment button');
await open();
await until(() => js(`!!${shadow('#pairBox form')}`), 'pair form');
const code = cli('pair').match(/CODE=(\S+)/)[1];
await js(`(()=>{const f=${shadow('#pairBox form')};const [c,n]=f.querySelectorAll('input');c.value=${JSON.stringify(code)};n.value='slow phone';f.requestSubmit();})()`);
await until(() => js(`!${shadow('#form')}.hidden`), 'composer after pairing');

// Now the link stalls: every comments request is held and never answered.
const held = [];
ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.method === 'Fetch.requestPaused') held.push(m.params.requestId); });
await send('Fetch.enable', {patterns: [{urlPattern: '*/api/comments*'}]});
await send('Page.navigate', {url: page});
await until(() => js(`!!${shadow('#fab')}`), 'comment button over a stalled link');
const started = Date.now();
await until(() => held.length === 1, 'first comments request held');
await open();
await until(isOpen, 'sheet open');
assert.match(await js(`${shadow('#list')}.textContent`), /Loading comments/);
assert.ok(await js(`${shadow('#form')}.hidden`), 'no box before the thread loads');
await shot('1-stalled');

// Returning to the tab and opening the sheet again while it stalls must not stack more requests.
for (let i = 0; i < 5; i++) await js(`document.dispatchEvent(new Event('visibilitychange'))`);
await sleep(1000);
assert.equal(held.length, 1, 'one comments request in flight at a time');

// The stalled read gives up and the sheet offers Retry.
await until(() => js(`!${shadow('#notice')}.hidden && ${shadow('#noticeText')}.textContent==='Could not load comments.'`), 'Retry notice', 15000);
const waited = Date.now() - started;
assert.ok(waited >= 8000 && waited <= 13000, `gave up after ${waited} ms, expected about 10 s`);
assert.ok(await js(`!${shadow('#retry')}.hidden && ${shadow('#retry')}.offsetParent!==null`), 'Retry shown');
await shot('2-retry');

// The link recovers: held requests go through and Retry brings the box and Send.
await send('Fetch.disable');
await js(`${shadow('#retry')}.click()`);
await until(() => js(`!${shadow('#form')}.hidden`), 'composer after Retry', 15000);
assert.ok(await js(`${shadow('#notice')}.hidden`), 'notice cleared');
const sendHit = await js(`(()=>{const b=${shadow('#send')}.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
  const h=document.elementFromPoint(x,y);return h===document.getElementById('served-html-comments')&&h.shadowRoot.elementFromPoint(x,y).closest('#send')!==null})()`);
assert.ok(sendHit, 'Send visible and on top');
await shot('3-recovered');

// A slow link (every read takes 7 s) with the sheet open, where the poll fires every few seconds: a send still
// finishes within two loads instead of waiting behind every poll.
const slow = e => { const m = JSON.parse(e.data); if (m.method !== 'Fetch.requestPaused') return;
  const go = () => send('Fetch.continueRequest', {requestId: m.params.requestId}).catch(() => {});
  m.params.request.method === 'GET' ? setTimeout(go, 7000) : go(); };
ws.addEventListener('message', slow);
await send('Fetch.enable', {patterns: [{urlPattern: '*/html/api/*'}]});
await sleep(8000);  // let the poll start overlapping loads
await js(`(()=>{const t=${shadow('#text')};t.focus();const r=t.getRootNode();(r.getSelection?r.getSelection():getSelection()).selectAllChildren(t)})()`);
await send('Input.insertText', {text: 'Sent over a slow link.'});
const sentAt = Date.now();
await js(`${shadow('#send')}.click()`);
await until(() => js(`${shadow('#send')}.textContent==='Sending…'`), 'sending', 3000);
await until(() => js(`${shadow('#send')}.textContent==='Send'`), 'send settles on a slow link', 25000);
const sendMs = Date.now() - sentAt;
assert.ok(sendMs <= 20000, `send took ${sendMs} ms`);
assert.match(cli('comments', 'demo'), /Sent over a slow link\./);
ws.removeEventListener('message', slow);
await send('Fetch.disable');

// A reply whose headers arrive but whose body never ends is cut off by the timeout and shown as a failure.
// A local relay plays the stalled link, so this part is read-only and needs no pairing.
const relay = http.createServer((q, res) => {
  if (q.url.startsWith('/html/api/comments')) {
    res.writeHead(200, {'Content-Type': 'application/json', 'Content-Length': '4000'});
    return res.write('{"comments":[');
  }
  const up = http.request(origin + q.url, {method: q.method, headers: {...q.headers, host: new URL(origin).host}},
    r => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
  q.pipe(up);
});
await new Promise(r => relay.listen(0, '127.0.0.1', r));
const cutAt = Date.now();
await send('Page.navigate', {url: `http://127.0.0.1:${relay.address().port}/html/files/demo/`});
await until(() => js(`!!${shadow('#fab')}`), 'comment button via the relay');
await open();
await until(() => js(`!${shadow('#notice')}.hidden && ${shadow('#noticeText')}.textContent==='Could not load comments.'`), 'cut-off body fails', 15000);
assert.match(await js(`${shadow('#list')}.textContent`), /Loading comments|^$/, 'no empty thread shown as loaded');
const cutMs = Date.now() - cutAt;
await shot('4-cut-off');
relay.closeAllConnections(); relay.close();
// One read fails at once while the other stalls: the load still waits for both, so calls made meanwhile don't
// start a second comments request beside the stalled one.
let commentReads = 0;
const split = http.createServer((q, res) => {
  if (q.url.startsWith('/html/api/me')) { res.writeHead(503, {'Content-Type': 'application/json'}); return res.end('{}'); }
  if (q.url.startsWith('/html/api/comments')) { commentReads++; return; }
  const up = http.request(origin + q.url, {method: q.method, headers: {...q.headers, host: new URL(origin).host}},
    r => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
  q.pipe(up);
});
await new Promise(r => split.listen(0, '127.0.0.1', r));
await send('Page.navigate', {url: `http://127.0.0.1:${split.address().port}/html/files/demo/`});
await until(() => js(`!!${shadow('#fab')}`), 'comment button via the split relay');
await until(() => commentReads === 1, 'first comments read');
await open();
for (let i = 0; i < 5; i++) await js(`document.dispatchEvent(new Event('visibilitychange'))`);
await sleep(2000);
assert.equal(commentReads, 1, 'a fast failure beside a stalled read starts no second comments read');
split.closeAllConnections(); split.close();
// A link where the thread takes 13 s: the first load times out, and later loads keep the longer limit, so the
// polls that follow load it without a "Could not refresh" every other time.
const thirteen = e => { const m = JSON.parse(e.data); if (m.method !== 'Fetch.requestPaused') return;
  setTimeout(() => send('Fetch.continueRequest', {requestId: m.params.requestId}).catch(() => {}), 13000); };
ws.addEventListener('message', thirteen);
await send('Fetch.enable', {patterns: [{urlPattern: '*/html/api/comments*'}]});
await send('Page.navigate', {url: page});
await until(() => js(`!!${shadow('#fab')}`), 'comment button over a 13 s link');
await open();
await until(() => js(`${shadow('#noticeText')}.textContent==='Could not load comments.'`), 'first load times out', 15000);
await until(() => js(`!${shadow('#form')}.hidden`), 'thread loads with the longer limit', 30000);
const notices = [];
for (const end = Date.now() + 30000; Date.now() < end; await sleep(500))
  if (!(await js(`${shadow('#notice')}.hidden`))) notices.push(await js(`${shadow('#noticeText')}.textContent`));
assert.deepEqual(notices, [], 'later polls over the slow link load without a notice');
ws.removeEventListener('message', thirteen);
await send('Fetch.disable');
console.log(`E2E OK — stalled read gave up after ${waited} ms, one request in flight, slow-link send ${sendMs} ms, ` +
  `cut-off body failed after ${cutMs} ms; screenshots in`, process.argv[2] || '(temp)');
process.exit(0);
