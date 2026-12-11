// The rig the end-to-end checks share: an isolated server on a free port and headless Chrome over CDP.
// It never touches ~/served-html, the real state file or the live server.
import {spawn, execFileSync} from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import assert from 'node:assert/strict';

export const here = path.dirname(new URL(import.meta.url).pathname);
export const sleep = ms => new Promise(r => setTimeout(r, ms));
export async function until(fn, label, ms = 10000) {
  const end = Date.now() + ms;
  for (;;) { try { const v = await fn(); if (v) return v; } catch {} if (Date.now() > end) throw new Error('timed out: ' + label); await sleep(150); }
}

export async function rig(shotsDir) {
  const shots = path.resolve(shotsDir || fs.mkdtempSync(path.join(os.tmpdir(), 'comments-shots-')));
  fs.mkdirSync(shots, {recursive: true});
  const chrome = process.env.CHROME || ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/usr/bin/google-chrome']
    .find(p => fs.existsSync(p));
  assert.ok(chrome, 'Google Chrome not found; set CHROME');

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'comments-e2e-'));
  const pages = path.join(tmp, 'pages');
  const state = path.join(tmp, 'state.db');
  fs.mkdirSync(pages, {recursive: true});

  const freePort = () => new Promise(resolve => { const s = net.createServer().listen(0, '127.0.0.1', () => { const {port} = s.address(); s.close(() => resolve(port)); }); });
  const port = await freePort(), debugPort = await freePort();
  const origin = `http://127.0.0.1:${port}`;
  const cli = (...args) => execFileSync('python3', [path.join(here, 'served_html_cli.py'), '--state', state, ...args],
    {env: {...process.env, SERVED_HTML_ROOT: pages, SERVED_HTML_AGENT: 'claude:e2e-session'}, encoding: 'utf8', cwd: tmp,
     stdio: ['ignore', 'pipe', 'pipe']});  // a refused command's message is on the thrown error

  const server = spawn('python3', [path.join(here, 'served_html_server.py'), '--bind', '127.0.0.1', '--port', String(port),
    '--root', pages, '--state', state], {stdio: ['ignore', 'ignore', 'pipe'], env: {...process.env, SERVED_HTML_TAILSCALE: 'off'}});
  // MacAppCodeSignClone off: on a Mac, the kill in cleanup() would leave a clone of the whole Chrome app behind.
  const browser = spawn(chrome, ['--headless=new', '--disable-gpu', '--no-first-run', '--disable-features=MacAppCodeSignClone', `--remote-debugging-port=${debugPort}`,
    `--user-data-dir=${path.join(tmp, 'profile')}`, 'about:blank'], {stdio: 'ignore'});
  // Chrome is still writing its profile as it exits, so removal can race it.
  const cleanup = () => { browser.kill(); server.kill(); try { fs.rmSync(tmp, {recursive: true, force: true, maxRetries: 10, retryDelay: 100}); } catch {} };
  process.on('exit', cleanup);

  await until(async () => (await fetch(`${origin}/html/api/pages`)).ok, 'server');
  const target = await until(async () => (await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json()).find(t => t.type === 'page'), 'chrome');
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener('open', r, {once: true}));
  let seq = 0; const waiting = new Map();
  ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
  const send = (method, params = {}) => new Promise((resolve, reject) => { const id = ++seq; waiting.set(id, m => m.error ? reject(new Error(method + ': ' + m.error.message)) : resolve(m.result)); ws.send(JSON.stringify({id, method, params})); });
  const js = async expr => { const r = await send('Runtime.evaluate', {expression: expr, awaitPromise: true, returnByValue: true}); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'eval failed'); return r.result.value; };
  const shadow = sel => `document.getElementById('served-html-comments').shadowRoot.querySelector(${JSON.stringify(sel)})`;
  const capture = async file => { const {data} = await send('Page.captureScreenshot', {format: 'png'}); fs.writeFileSync(path.join(shots, file + '.png'), Buffer.from(data, 'base64')); };
  // dark: capture the page light, then as a phone set to dark mode shows it, as <name>-dark.png.
  const scheme = async value => { await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value}]}); await sleep(200); };
  const shot = async (name, {dark = false} = {}) => {
    if (!dark) return capture(name);
    await scheme('light'); await capture(name);
    await scheme('dark'); await capture(name + '-dark');
    await scheme('light');
  };

  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 2, mobile: true});
  return {tmp, pages, state, origin, shots, cli, ws, send, js, shadow, shot};
}
