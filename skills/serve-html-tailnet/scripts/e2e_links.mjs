// End-to-end check that links leaving show-me open in a new tab while show-me links, anchors, mail and phone
// links, links with their own target and modifier clicks keep the browser's behaviour, links added later included.
// Usage: node e2e_links.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, until, sleep} from './e2e_harness.mjs';

const {pages, origin, cli, ws, send, js, shot} = await rig(process.argv[2]);
const port = new URL(origin).port;
// Another origin the same test server answers, so a real new tab has something to load.
const otherOrigin = `http://localhost:${port}`;
const here = `${origin}/html/files/links/`;

const page = (dir, body) => { fs.mkdirSync(path.join(pages, dir), {recursive: true});
  fs.writeFileSync(path.join(pages, dir, 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${dir}</title><body>${body}</body>`); };
// Where a link lands, it tells the top page, so a frame that navigated can be seen even across origins.
page('other', `<h1>Other</h1><script>top.postMessage('arrived ' + location.search, '*')</script>`);
// A framed page fills its frame with one link, so a real click on the frame's middle lands on it.
page('framed', `<a id="out" style="display:block;height:100vh" href="${otherOrigin}/html/files/other/?framed">out</a>
<script>addEventListener('load', () => top.postMessage('framed', '*'))</script>`);
// A page may declare its own Element; its links still count.
page('shadowed', `<script>class Element {}</script><a id="out" href="https://example.com/shadowed">out</a>`);
// A page that asks before leaving, and a reader who takes longer than the gesture lasts to answer.
// It logs whether the gesture outlived the dialog, which the test needs and cannot ask while the dialog is open.
const asks = (dir, query, stop = '') => page(dir, `<a id="leave" href="${otherOrigin}/html/files/other/?${query}"
  onclick="${stop}const ok = confirm('Leave?'); console.log('gesture ' + navigator.userActivation.isActive); return ok">leave</a>`);
asks('asks', 'asked');
// The same, on a link that also stops the click's propagation, as a card with its own click handler does.
asks('asks-stopped', 'stopped-asked', 'event.stopPropagation(); ');
page('outer', `<iframe style="display:block;width:100%;height:100vh;border:0" src="/html/files/framed/"></iframe>`);
page('links', `<script>window.__msgs = []; addEventListener('message', e => __msgs.push(e.data))</script><h1>Links</h1>
<iframe id="opaque" style="height:60px" sandbox="allow-scripts" src="/html/files/framed/?opaque"></iframe>
<iframe id="inherited" style="height:60px" sandbox="allow-scripts allow-same-origin" src="/html/files/outer/"></iframe>
<p><a id="github" href="https://github.com/example/show-me/pull/1">GitHub</a>
<a id="otherPort" href="http://127.0.0.1:9000/x/1">another program here</a>
<a id="sameOutside" href="/somewhere-else/">same origin, outside show-me</a>
<a id="nested" href="https://example.com/"><span id="nestedSpan">nested span</span></a>
<a id="relKept" rel="external" href="https://example.com/rel">rel kept</a>
<a id="downloadOut" download href="https://example.com/file.zip">download elsewhere</a>
<a id="handled" href="https://example.com/handled">handled by the page</a>
<a id="reused" href="https://example.com/reused">reused</a>
<a id="real" href="${otherOrigin}/html/files/other/">real new tab</a>
<span id="card"><a id="stopped" href="${otherOrigin}/html/files/other/?stopped">stops propagation</a></span>
<a id="routedLink" href="https://example.com/routed">routed by its own handler</a>
<a id="routedDoc" href="https://example.com/routed-doc">routed by the document</a>
<a id="preview" href="https://example.com/preview">sets its own target</a>
<a id="relSet" href="https://example.com/rel-set">sets its own rel</a></p>
<p><a id="page" href="/html/files/other/">show-me page</a>
<a id="relative" href="../other/">relative show-me page</a>
<a id="index" href="/html/">index</a>
<a id="version" href="/html/v/links/1/">version</a>
<a id="anchor" href="#far">anchor</a>
<a id="mail" href="mailto:someone@example.com">mail</a>
<a id="tel" href="tel:+15550100">phone</a>
<a id="jsLink" href="javascript:void 0">js</a>
<a id="downloadHere" download href="/somewhere-else/file.zip">download here</a>
<a id="self" target="_self" href="https://example.com/self">own target</a>
<a id="modifier" href="https://example.com/modifier">modifier</a>
<a id="scripted" href="https://example.com/scripted">scripted</a></p>
<svg width="120" height="30"><a id="svgLink" href="https://example.com/svg"><text x="0" y="20">svg link</text></a>
<a id="svgXlink" xlink:href="https://example.com/xlink" xmlns:xlink="http://www.w3.org/1999/xlink"><text x="60" y="20">xlink</text></a></svg>
<iframe id="plain" src="/html/files/framed/"></iframe>
<iframe id="sandboxed" sandbox="allow-scripts allow-same-origin" src="/html/files/framed/"></iframe>

<div style="height:3000px"></div><h2 id="far">Far</h2>
<script>
  document.getElementById('handled').addEventListener('click', e => e.preventDefault());
  document.getElementById('stopped').addEventListener('click', e => e.stopPropagation());
  // A page that shows outbound links its own way but leaves links with a target to the browser.
  window.__routed = [];
  const route = e => { const a = e.target.closest('a'); if (a.hasAttribute('target')) return; e.preventDefault(); __routed.push(a.id); };
  document.getElementById('routedLink').addEventListener('click', route);
  document.addEventListener('click', e => e.target.closest('#routedDoc') && route(e));
  // A page that sends a link to a named window it reuses, or marks it, from its own click handler.
  document.getElementById('preview').addEventListener('click', e => { e.preventDefault(); e.currentTarget.target = 'preview'; e.currentTarget.rel = 'external'; });
  document.getElementById('relSet').addEventListener('click', e => { e.currentTarget.rel = 'external'; });
  // Built after load, as pages that fetch their data do.
  setTimeout(() => { const a = document.createElement('a'); a.id = 'late'; a.href = 'https://github.com/late';
    a.textContent = 'late'; document.body.append(a); document.body.dataset.late = 'yes'; }, 300);
</script>`);
cli('record', 'links');

const load = async () => {
  await send('Page.navigate', {url: here});
  await until(() => js(`document.body && document.body.dataset.late === 'yes' && !!document.getElementById('served-html-shell')
    && __msgs.filter(m => m === 'framed').length === 4`), 'page and its frames loaded');
};
await load();

// A listener added during each click runs after the shell's, which goes on as the click ends, and stops the
// navigation, so each click is judged by what the shell put on the link for it.
const stopLast = `w => w.addEventListener('click', () => w.addEventListener('click', e => e.preventDefault(), {once: true}), true)`;
await js(`[window, ...[...document.querySelectorAll('#plain, #sandboxed')].map(f => f.contentWindow)].forEach(${stopLast}); true`);
// The click is the reader's (a user gesture), as the handler only acts on those.
const click = async (id, init = {}, {gesture = true, doc = 'document'} = {}) => {
  const r = await send('Runtime.evaluate', {userGesture: gesture, returnByValue: true, expression: `(() => {
    const d = ${doc}, el = ${JSON.stringify(id)}.startsWith('#') ? d.querySelector(${JSON.stringify(id)}) : d.getElementById(${JSON.stringify(id)});
    el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, composed: true, button: 0, ...${JSON.stringify(init)}}));
    const a = el.closest('a');
    return {target: a.getAttribute('target'), rel: a.getAttribute('rel')};
  })()`});
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description);
  return r.result.value;
};
const attrs = id => js(`(a => ({target: a.getAttribute('target'), rel: a.getAttribute('rel')}))(document.getElementById(${JSON.stringify(id)}))`);

// A page navigating by itself, with no gesture, would have its new tab blocked, so it keeps navigating in place.
// First, while the fresh page has had no gesture at all.
assert.equal((await click('scripted', {}, {gesture: false})).target, null, 'scripted click without a gesture');

for (const id of ['github', 'otherPort', 'sameOutside', 'late', 'svgLink', 'svgXlink', 'downloadOut', 'reused']) {
  assert.deepEqual(await click(id), {target: '_blank', rel: 'noopener noreferrer'}, id + ' should open in a new tab');
}
assert.equal((await click('nestedSpan')).target, '_blank', 'a click on a span inside an external link');
assert.deepEqual(await click('relKept'), {target: '_blank', rel: 'external noopener noreferrer'}, 'the page\'s own rel is kept');
// The page's own handlers run before the shell touches the link, so a click they cancel keeps the link as it was,
// and a page routing links without a target still routes them.
assert.deepEqual(await click('handled'), {target: null, rel: null}, 'a click the page cancels');
for (const id of ['routedLink', 'routedDoc']) assert.deepEqual(await click(id), {target: null, rel: null}, id + ' is the page\'s');
assert.deepEqual(await js('__routed'), ['routedLink', 'routedDoc'], 'the page routed its links');
// What the page's handler writes on the link is the page's, and stays.
assert.deepEqual(await click('preview'), {target: 'preview', rel: 'external'}, 'a target the page set');
assert.deepEqual(await click('relSet'), {target: '_blank', rel: 'external noopener noreferrer'}, 'a rel the page set');

// Each link is put back after its click: a page that cancelled it, or a link reused for a show-me page, stays plain.
await sleep(50);
for (const id of ['github', 'handled', 'reused']) assert.deepEqual(await attrs(id), {target: null, rel: null}, id + ' put back');
assert.deepEqual(await attrs('relKept'), {target: null, rel: 'external'}, 'relKept put back');
assert.deepEqual(await attrs('preview'), {target: 'preview', rel: 'external'}, 'the page\'s target and rel kept');
assert.deepEqual(await attrs('relSet'), {target: null, rel: 'external'}, 'the page\'s rel kept');
await js(`document.getElementById('reused').setAttribute('href', '/html/files/other/'); true`);
assert.deepEqual(await click('reused'), {target: null, rel: null}, 'a reused link now pointing into show-me');

for (const id of ['page', 'relative', 'index', 'version', 'anchor', 'mail', 'tel', 'jsLink', 'downloadHere']) {
  assert.deepEqual(await click(id), {target: null, rel: null}, id + ' should keep its behaviour');
}
assert.equal((await click('self')).target, '_self', 'a link\'s own target wins');
for (const mod of [{metaKey: true}, {ctrlKey: true}, {shiftKey: true}, {altKey: true}, {button: 1}]) {
  assert.equal((await click('modifier', mod)).target, null, 'modifier click ' + JSON.stringify(mod));
}
// A framed page gets new tabs too, unless its sandbox forbids them.
assert.equal((await click('out', {}, {doc: `document.getElementById('plain').contentDocument`})).target, '_blank', 'plain frame');
assert.equal((await click('out', {}, {doc: `document.getElementById('sandboxed').contentDocument`})).target, null, 'sandboxed frame');

// Real clicks: the page stays put and a new tab opens on the link, even when the page stops the click's propagation
// or the link is in a frame, and the shell leaves no listener behind.
const pagesOpen = async () => (await send('Target.getTargets')).targetInfos.filter(t => t.type === 'page');
const clickListeners = async objectId =>
  (await send('DOMDebugger.getEventListeners', {objectId})).listeners.filter(l => l.type === 'click').length;
const topObjects = (...exprs) => async () => Promise.all(exprs.map(async expression =>
  (await send('Runtime.evaluate', {expression})).result.objectId));
// A frame's window and nodes reached from the top page through contentDocument list no listeners at all, so they are
// resolved through the DOM domain instead, which hands them over in the frame's own context.
const frameObjects = (frame, selector) => async () => {
  const {root} = await send('DOM.getDocument', {depth: -1, pierce: true});
  const {nodeId} = await send('DOM.querySelector', {nodeId: root.nodeId, selector: frame});
  const find = n => n.nodeId === nodeId ? n : [...n.children ?? [], ...n.contentDocument ? [n.contentDocument] : []].reduce((f, c) => f || find(c), null);
  const doc = find(root).contentDocument.nodeId, link = (await send('DOM.querySelector', {nodeId: doc, selector})).nodeId;
  const {object} = await send('DOM.resolveNode', {nodeId: doc});
  const win = await send('Runtime.callFunctionOn', {objectId: object.objectId, functionDeclaration: 'function () { return this.defaultView; }'});
  return [win.result.objectId, (await send('DOM.resolveNode', {nodeId: link})).object.objectId];
};
const framed = `document.getElementById('plain').contentWindow.location.href`;
const realClick = async id => {
  const box = await js(`(() => { const el = document.getElementById(${JSON.stringify(id)}); el.scrollIntoView({block: 'nearest'});
    const r = el.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
  for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', {type, x: box.x, y: box.y, button: 'left', clickCount: 1});
};
await send('Target.setDiscoverTargets', {discover: true});
// The shell's per-click listeners sit on the nodes the click runs through; in a frame, the frame's own window and link.
for (const [id, url, nodes = topObjects('window', `document.getElementById('${id}')`)] of [['real', `${otherOrigin}/html/files/other/`],
  ['stopped', `${otherOrigin}/html/files/other/?stopped`], ['plain', `${otherOrigin}/html/files/other/?framed`, frameObjects('#plain', '#out')]]) {
  await load();
  const listeners = async () => { const n = []; for (const o of await nodes()) n.push(await clickListeners(o)); return n; };
  const before = (await pagesOpen()).length, held = await listeners();
  await realClick(id);
  await until(async () => (await pagesOpen()).find(t => t.url === url), id + ': new tab opened');
  assert.equal((await pagesOpen()).length, before + 1, id + ': one new tab');
  await sleep(300);
  assert.equal(await js('location.href'), here, id + ': the page navigated away');
  assert.equal(await js(framed), `${origin}/html/files/framed/`, id + ': the frame navigated');
  assert.deepEqual(await listeners(), held, id + ': listeners left behind');
  // The new tab takes the focus; closing it gives it back, which input into out-of-process frames needs.
  for (const t of await pagesOpen()) if (t.url === url) await send('Target.closeTarget', {targetId: t.targetId});
  await send('Page.bringToFront');
}

// A frame whose sandbox this page cannot look at (opaque origin), or one sandboxed further up, keeps navigating
// the frame: a new tab would be blocked and the link would do nothing.
// Chrome 159 lays such a frame out at half its size under the rig's emulated 2x screen (not on a real one), so the click
// would miss its link.
await send('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
for (const id of ['opaque', 'inherited']) {
  await load();
  const before = (await pagesOpen()).length;
  await realClick(id);
  await until(() => js(`__msgs.includes('arrived ?framed')`), id + ': the frame navigated');
  assert.equal((await pagesOpen()).length, before, id + ': no new tab');
}

// A page with its own Element still gets new tabs.
await send('Page.navigate', {url: `${origin}/html/files/shadowed/`});
await until(() => js(`!!document.getElementById('served-html-shell')`), 'shadowed loaded');
await js(`(${stopLast})(window); true`);
assert.equal((await click('out')).target, '_blank', 'a page that declares class Element');

// A confirm answered after the gesture has run out: no tab could open, so the page navigates in place as before,
// also when the link stops the click's propagation.
// Chrome keeps a click's gesture (transient activation) for 5 s; the spec leaves the length to the browser. If
// it grows, the page's log says so and the test fails on that, not on where the link went.
const GESTURE_MS = 5000;
const cdpEvent = (method, match = () => true) => new Promise(resolve => ws.addEventListener('message', function on(m) {
  const {method: got, params} = JSON.parse(m.data);
  if (got === method && match(params)) { ws.removeEventListener('message', on); resolve(params); } }));
for (const [dir, query] of [['asks', 'asked'], ['asks-stopped', 'stopped-asked']]) {
  await send('Page.navigate', {url: `${origin}/html/files/${dir}/`});
  await until(() => js(`!!document.getElementById('served-html-shell')`), dir + ' loaded');
  const dialog = cdpEvent('Page.javascriptDialogOpening');
  const gesture = cdpEvent('Runtime.consoleAPICalled', p => /^gesture /.test(p.args[0]?.value));
  const before = (await pagesOpen()).length;
  realClick('leave');
  await dialog;
  await sleep(GESTURE_MS + 1000);
  await send('Page.handleJavaScriptDialog', {accept: true});
  assert.equal((await gesture).args[0].value, 'gesture false', `${dir}: the gesture outlived ${GESTURE_MS} ms; raise GESTURE_MS`);
  await until(async () => (await js('location.href')) === `${otherOrigin}/html/files/other/?${query}`, dir + ': a late confirm navigates in place');
  assert.equal((await pagesOpen()).length, before, dir + ': a late confirm opens no tab');
}

// And a real click on a show-me link still navigates in place.
await load();
await realClick('page');
await until(async () => (await js('location.href')) === `${origin}/html/files/other/`, 'show-me link navigates in place');
await shot('links-other');

console.log('links e2e: ok');
process.exit(0);
