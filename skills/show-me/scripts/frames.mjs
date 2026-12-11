#!/usr/bin/env node
// Capture storyboard frames from a spec: each frame loads a URL (or keeps the current page),
// runs its steps, rings what changed, and saves a light and a dark JPEG.
//
//   node frames.mjs spec.json out-dir
//
// spec.json:
// {
//   "viewport": {"width": 390, "height": 844, "scale": 2},   // an iPhone by default
//   "locale": "en-GB", "outWidth": 520, "quality": 70,
//   "frames": [
//     {"name": "today-bar", "url": "http://127.0.0.1:8000/plan/",
//      "steps": ["document.querySelector('#answer').click()"],
//      "ring": ["#copy"],                       // CSS selectors, or "js:<expression>" for shadow DOM
//      "clip": {"bottom": 230},                 // or {"top": 0, "height": 620}, {"selector": "#s2", "pad": 12}; omit for the viewport
//      "hide": [".bar"]},                       // optional: fixed or sticky elements that would cover the crop
//     {"name": "proposed-bar", "steps": ["document.querySelector('#copy').textContent = 'Send'"],
//      "ring": ["#copy"], "clip": {"bottom": 230}}   // no url: keep the page as the last frame left it
//   ]
// }
//
// A frame with a url waits for the page to finish loading (up to "timeout" ms, default 15000) and
// fails on a load error. Steps are page-side JavaScript, awaited in order, each within "timeout". Rings and step edits stay on the page until
// a later frame loads a URL, so a frame that edits the page to show a proposal can build on the last.
import {spawn} from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path'; import net from 'node:net';

if (typeof WebSocket === 'undefined') { console.error(`frames.mjs needs Node.js 22 or later; this is ${process.version}`); process.exit(2); }
const [specPath, out] = process.argv.slice(2);
if (!specPath || !out) { console.error('usage: node frames.mjs spec.json out-dir'); process.exit(2); }
const spec = JSON.parse(fs.readFileSync(specPath, 'utf8'));
const vp = {width: 390, height: 844, scale: 2, ...spec.viewport};
const outWidth = spec.outWidth || 520, quality = spec.quality || 70;
fs.mkdirSync(out, {recursive: true});
const sleep = ms => new Promise(r => setTimeout(r, ms));
const within = (ms, what, promise) => Promise.race([promise, sleep(ms).then(() => { throw new Error(`${what} took longer than ${ms} ms`); })]);

const chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'frames-'));
const port = await new Promise(r => { const s = net.createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => r(p)); }); });
// On a Mac, Chrome clones its whole app at start (MacAppCodeSignClone), and one that gets killed leaves the clone behind.
const browser = spawn(chrome, ['--headless=new', '--disable-gpu', '--no-first-run', '--disable-features=MacAppCodeSignClone', `--lang=${spec.locale || 'en-GB'}`,
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, 'about:blank'], {stdio: 'ignore'});
const exited = new Promise(r => browser.once('exit', r));
let ws, closing = false;
// Chrome keeps writing to its profile until it has exited, so remove the profile after that.
async function finish(code, message) {
  if (closing) return; closing = true;
  if (message) console.error(message);
  try { if (ws?.readyState === 1) ws.send(JSON.stringify({id: 0, method: 'Browser.close'})); } catch {}
  await Promise.race([exited, sleep(3000)]);
  if (browser.exitCode === null && browser.signalCode === null) { browser.kill('SIGKILL'); await Promise.race([exited, sleep(2000)]); }
  try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 10}); } catch {}
  process.exit(code);
}
browser.once('error', e => finish(1, `Could not start Chrome (${e.message}); set CHROME to its binary`));
process.once('SIGINT', () => finish(130)); process.once('SIGTERM', () => finish(143));

try {
  let target;
  for (let i = 0; i < 100 && !target && !closing; i++) {
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === 'page'); } catch {}
    if (!target) await sleep(150);
  }
  if (!target) throw new Error('Chrome did not start; set CHROME to its binary');
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener('open', r, {once: true}));
  let seq = 0; const waiting = new Map();
  ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; waiting.set(id, m => m.error ? rej(new Error(`${method}: ${m.error.message}`)) : res(m.result)); ws.send(JSON.stringify({id, method, params})); });
  const js = async expr => {
    const r = await send('Runtime.evaluate', {expression: expr, awaitPromise: true, returnByValue: true});
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  };

  // The templates report layout problems as console warnings, and a broken page script throws; pass both on.
  ws.addEventListener('message', e => {
    const m = JSON.parse(e.data);
    if (m.method === 'Runtime.consoleAPICalled' && (m.params.type === 'warning' || m.params.type === 'error')) console.warn('page: ' + m.params.args.map(a => a.value ?? a.description).join(' '));
    if (m.method === 'Runtime.exceptionThrown') { const d = m.params.exceptionDetails; console.warn('page: ' + (d.exception?.description || d.text)); }
  });
  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setLocaleOverride', {locale: spec.locale || 'en-GB'}).catch(() => {});
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
  await send('Emulation.setDeviceMetricsOverride', {width: vp.width, height: vp.height, deviceScaleFactor: vp.scale, mobile: vp.width < 600});

  // A ring is an outline, not a border, so it never moves the layout it points at.
  const ringExpr = rings => `(()=>{const out=[];for(const r of ${JSON.stringify(rings)}){
    const v=r.startsWith('js:')?(0,eval)(r.slice(3)):document.querySelectorAll(r);
    for(const e of (v&&v.length!==undefined&&!(v instanceof Element))?v:[v])if(e&&e.style)out.push(e)}
    out.forEach(e=>{e.style.outline='3px solid #f97316';e.style.outlineOffset='3px'});return out.length})()`;
  const clipOf = async (f, c) => {
    const sy = await js('scrollY');
    if (!c) return {x: 0, y: sy, width: vp.width, height: vp.height};
    if (c.bottom) return {x: 0, y: sy + vp.height - c.bottom, width: vp.width, height: c.bottom};
    if (c.selector) {
      const pad = c.pad ?? 12;
      // Screenshots only see the viewport, so bring the element to its top first.
      const r = await js(`(()=>{const e=document.querySelector(${JSON.stringify(c.selector)});if(!e)return null;
        scrollTo({top:e.getBoundingClientRect().top+scrollY-${pad},behavior:'instant'});const b=e.getBoundingClientRect();return {y:b.top+scrollY,h:b.height}})()`);
      if (!r) throw new Error(`${f.name}: clip selector not found: ${c.selector}`);
      if (r.h + 2 * pad > vp.height) throw new Error(`${f.name}: ${c.selector} is ${Math.round(r.h + 2 * pad)} px tall, more than the ${vp.height} px viewport. Clip a smaller element, or raise viewport.height.`);
      await sleep(150);
      return {x: 0, y: Math.max(0, r.y - pad), width: vp.width, height: r.h + 2 * pad};
    }
    return {x: 0, y: sy + (c.top || 0), width: vp.width, height: c.height || vp.height};
  };

  for (const f of spec.frames) {
    const limit = f.timeout ?? 15000;
    if (f.url) {
      const loaded = new Promise(r => { const on = e => { const m = JSON.parse(e.data); if (m.method === 'Page.loadEventFired') { ws.removeEventListener('message', on); r(); } }; ws.addEventListener('message', on); });
      const nav = await send('Page.navigate', {url: f.url});
      if (nav.errorText) throw new Error(`${f.name}: could not load ${f.url}: ${nav.errorText}`);
      // A jump within the same document (a #fragment) has no loader and fires no load event.
      if (nav.loaderId) await within(limit, `${f.name}: loading ${f.url}`, loaded);
      await sleep(f.load ?? 300);
    }
    for (const step of f.steps || []) { await within(limit, `${f.name}: a step`, js(step)); await sleep(150); }
    if (f.hide?.length) await js(`document.querySelectorAll(${JSON.stringify(f.hide.join(','))}).forEach(e=>e.style.visibility='hidden')`);
    if (f.ring?.length && !(await js(ringExpr(f.ring)))) console.warn(`${f.name}: nothing to ring for ${JSON.stringify(f.ring)}`);
    for (const theme of f.themes || ['light', 'dark']) {
      // Reduced motion: no smooth scroll or transition is mid-flight when the frame is taken.
      await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: theme}, {name: 'prefers-reduced-motion', value: 'reduce'}]});
      await sleep(f.wait ?? 350);
      const clip = await clipOf(f, f.clip);
      const {data} = await send('Page.captureScreenshot', {format: 'jpeg', quality, clip: {...clip, scale: outWidth / (vp.width * vp.scale)}});
      fs.writeFileSync(path.join(out, `${f.name}-${theme}.jpg`), Buffer.from(data, 'base64'));
    }
    console.log(f.name);
  }
} catch (e) {
  await finish(1, e.message);
}
await finish(0);
