// End-to-end check of picking skills in the comment composer, in headless Chrome against an isolated server.
// Usage: node e2e_skills.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
// The skill list is served by the browser's request interception, so the machine's own skills never matter.
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, cli, ws, send, js, shadow, shot, origin} = await rig(process.argv[2]);
const page = (slug, title) => {
  fs.mkdirSync(path.join(pages, slug), {recursive: true});
  fs.writeFileSync(path.join(pages, slug, 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${title}</title>
<body style="font:17px/1.6 system-ui;margin:24px;max-width:640px"><h1>${title}</h1>
<p>We cut over preprod first, then prod waits one week on the old image before switching.</p></body>`);
};
page('demo', 'Release plan');

const skills = [
  {name: 'show-me', providers: ['claude', 'codex'], about: 'Use when the user asks to see something rather than read about it.'},
  {name: 'send-card-printer', providers: ['claude', 'codex'], about: 'Send a file from this machine to one of the user\'s own devices.'},
  {name: 'gh-stack', providers: ['claude'], about: 'Manage stacked branches and pull requests with gh-stack.'},
  {name: 'frontend-design:frontend-design', providers: ['claude'], about: 'Distinctive, intentional visual design.'},
  ...'abcdefghij'.split('').map(c => ({name: 'sample-' + c, providers: ['codex'], about: 'A filler skill so the list scrolls.'})),
];
// The skill list always answers; one POST of a comment can be made to lose its response after saving.
let loseNextSend = false, holdNextSend = null, holdSkills = null, failSkills = false;
ws.addEventListener('message', e => {
  const m = JSON.parse(e.data);
  if (m.method !== 'Fetch.requestPaused') return;
  const {requestId, request, responseStatusCode} = m.params;
  if (request.url.endsWith('/api/skills') && failSkills) return send('Fetch.failRequest', {requestId, errorReason: 'ConnectionReset'});
  if (request.url.endsWith('/api/skills') && holdSkills) return holdSkills.then(() => send('Fetch.fulfillRequest', {requestId, responseCode: 200,
    responseHeaders: [{name: 'Content-Type', value: 'application/json'}], body: Buffer.from(JSON.stringify({skills})).toString('base64')}));
  if (request.url.endsWith('/api/skills')) return send('Fetch.fulfillRequest', {requestId, responseCode: 200,
    responseHeaders: [{name: 'Content-Type', value: 'application/json'}], body: Buffer.from(JSON.stringify({skills})).toString('base64')});
  if (request.method === 'POST' && responseStatusCode && loseNextSend) { loseNextSend = false; return send('Fetch.failRequest', {requestId, errorReason: 'ConnectionReset'}); }
  if (request.method === 'POST' && responseStatusCode && holdNextSend) { const h = holdNextSend; holdNextSend = null; h.arrived(); return h.gate.then(() => send('Fetch.continueRequest', {requestId})); }
  send('Fetch.continueRequest', {requestId});
});
await send('Fetch.enable', {patterns: [{urlPattern: '*/html/api/skills'}, {urlPattern: '*/html/api/comments', requestStage: 'Response'}]});

const editor = shadow('#text');
const sel = `document.getElementById('served-html-comments').shadowRoot.getSelection()`;
const tokens = () => js(`[...${editor}.querySelectorAll('[data-skill]')].map(t=>t.dataset.skill)`);
const draft = slug => js(`JSON.parse(localStorage.getItem('served-html:draft:${slug}/index.html')||'null')`);
const type = async (...chunks) => { for (const text of chunks) await send('Input.insertText', {text}); };
const key = (key, code, extra = {}) => send('Input.dispatchKeyEvent', {type: 'rawKeyDown', key, code: extra.code || key, windowsVirtualKeyCode: code, ...extra})
  .then(() => send('Input.dispatchKeyEvent', {type: 'keyUp', key, code: extra.code || key, windowsVirtualKeyCode: code, modifiers: extra.modifiers || 0}));
const picker = () => js(`${shadow('#pick')}.hidden?null:[...${shadow('#pick')}.children].map(li=>li.querySelector('.tok').textContent)`);
const center = s => js(`(()=>{const r=${s}.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
const tap = async s => { const {x, y} = await center(s);
  await send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x, y}]});
  await send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []}); };
const paste = (plain, html) => js(`(()=>{const d=new DataTransfer();d.setData('text/plain',${JSON.stringify(plain)});
  ${html ? `d.setData('text/html',${JSON.stringify(html)});` : ''}${editor}.dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}))})()`);
const focusEnd = () => js(`(()=>{const t=${editor};t.focus();${sel}.selectAllChildren(t);${sel}.collapseToEnd()})()`);
const openSheet = async () => {
  await until(() => js(`!!${shadow('#fab')}`), 'comment button');
  await js(`${shadow('#fab')}.click()`);
  await until(() => js(`!${shadow('#form')}.hidden`), 'composer');
};

// A synthesized drag must land inside the real window, not just the emulated phone screen.
const {windowId} = await send('Browser.getWindowForTarget');
await send('Browser.setWindowBounds', {windowId, bounds: {width: 420, height: 900}});
await send('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 5});
await send('Page.navigate', {url: `${origin}/html/files/demo/`});
await until(() => js(`!!${shadow('#fab')}`), 'comment button');
await js(`${shadow('#fab')}.click()`);
await until(() => js(`!!${shadow('#pairBox form')}`), 'pair form');
const code = cli('pair').match(/CODE=(\S+)/)[1];
await js(`(()=>{const f=${shadow('#pairBox form')};const [c,n]=f.querySelectorAll('input');c.value=${JSON.stringify(code)};n.value='E2E phone';f.requestSubmit();})()`);
await until(() => js(`!${shadow('#form')}.hidden`), 'composer after pairing');

// Typing $ lists the skills and narrows them letter by letter; picking one makes it a token in the text.
await until(async () => { await focusEnd(); await type('$'); const p = await picker(); if (!p) await js(`document.execCommand('delete')`); return p; },
  'skills loaded and the list open on $');
await js(`document.execCommand('delete')`);
await type('🚀 Café ', '$');
assert.equal((await picker()).length, skills.length, 'a bare $ lists every skill');
await type('g');
assert.deepEqual(await picker(), ['gh-stack', 'frontend-design:frontend-design', 'sample-g', 'g'],
  'a letter narrows the list, names starting with it first, and the name as typed last');
await js(`document.execCommand('delete')`);
await type('sh');
assert.deepEqual(await picker(), ['show-me', 'sh']);
assert.equal(await js(`${editor}.getAttribute('aria-expanded')`), 'true');
assert.equal(await js(`${editor}.getAttribute('aria-activedescendant')`), 'pick-0');
await shot('skills-1-picker', {dark: true});
await key('Enter', 13);
assert.equal(await picker(), null, 'picking closes the list');
assert.deepEqual(await tokens(), ['show-me']);
assert.equal(await js(`${editor}.querySelector('.tok').textContent`), 'show-me', 'the token shows the name without $');
assert.ok(await js(`!${editor}.textContent.includes('$')`), 'no $ left on screen');
assert.deepEqual(await draft('demo'), {...(await draft('demo')), text: '🚀 Café $show-me ', tokens: [{at: 7, name: 'show-me'}]},
  'saved as $name at its code-point offset, emoji counted once');

// Every picked skill is asked for; there is no limit. Tab, Enter and a tap all pick.
await type('and $gh');
await key('Tab', 9);
await type('then $front');
await key('Enter', 13);
await type('plus $');
const list = await center(shadow('#pick'));
await send('Input.synthesizeScrollGesture', {x: Math.round(list.x), y: Math.round(list.y + 60), yDistance: -160, gestureSourceType: 'touch', speed: 800});
await until(() => js(`${shadow('#pick')}.scrollTop>0`), 'a touch drag scrolls the list');
assert.deepEqual(await tokens(), ['show-me', 'gh-stack', 'frontend-design:frontend-design'], 'scrolling picked nothing');
await type('se');
await tap(`${shadow('#pick')}.children[0]`);
assert.ok(await js(`document.getElementById('served-html-comments').shadowRoot.activeElement===${editor}`), 'a tap keeps the keyboard up');
await type('and $sample-b');
await key('Enter', 13);
assert.deepEqual(await tokens(), ['show-me', 'gh-stack', 'frontend-design:frontend-design', 'send-card-printer', 'sample-b']);

// Escape and leaving the box close the list and leave what was typed as plain text.
await type('or $sh');
await key('Escape', 27);
assert.equal(await picker(), null);
assert.ok(await js(`document.getElementById('served-html-comments').hasAttribute('open')`), 'Escape kept the sheet open');
await type('o');
assert.equal(await picker(), null, 'a dismissed $ stays dismissed');
await type(' $s');
assert.ok(await picker());
await js(`${editor}.blur()`);
assert.equal(await picker(), null, 'leaving the box closes the list');
await focusEnd();
assert.equal(await picker(), null);

// Enter starts a new line; pasted text is literal, whatever it looks like.
await key('Enter', 13);
await type('Second line ');
await paste('use $deploy now\n  indented 👩‍💻 ');
assert.equal(await picker(), null, 'pasting never opens the list');
await paste('evil', '<span class="tok" data-skill="evil" contenteditable="false">evil</span>');
assert.equal((await tokens()).length, 5, 'pasted text and markup never become tokens');
const before = await draft('demo');
assert.equal(before.text, '🚀 Café $show-me and $gh-stack then $frontend-design:frontend-design plus $send-card-printer and $sample-b or $sho $s'
  + '\nSecond line use $deploy now\n  indented 👩‍💻 evil');
await shot('skills-2-composer', {dark: true});

// Backspace after a token removes just that skill; undo brings it back where it was.
await js(`(()=>{const t=${editor}.querySelectorAll('[data-skill]')[1];${editor}.focus();${sel}.setBaseAndExtent(t.nextSibling,0,t.nextSibling,0)})()`);
await key('Backspace', 8, {commands: ['deleteBackward']});
assert.deepEqual(await tokens(), ['show-me', 'frontend-design:frontend-design', 'send-card-printer', 'sample-b']);
const removed = await draft('demo');
assert.equal(removed.text, before.text.replace('$gh-stack', ''), 'only the token went');
assert.equal(await js(`${shadow('#live')}.textContent`), 'Removed skill gh-stack.');
await key('z', 90, {code: 'KeyZ', modifiers: 4, commands: ['undo']});
await until(async () => (await tokens()).length === 5, 'undo restores the token');
assert.deepEqual(await draft('demo'), before);

// The draft, tokens and all, survives a reload.
await send('Page.reload');
await openSheet();
assert.deepEqual(await tokens(), ['show-me', 'gh-stack', 'frontend-design:frontend-design', 'send-card-printer', 'sample-b']);
assert.equal((await draft('demo')).text, before.text);
assert.deepEqual((await draft('demo')).tokens, before.tokens);

// A send whose response is lost is retried with the same id and request, and saved once.
loseNextSend = true;
await js(`${shadow('#form')}.requestSubmit()`);
await until(() => js(`!${shadow('#err')}.hidden`), 'the lost response shows an error');
assert.deepEqual(await tokens(), ['show-me', 'gh-stack', 'frontend-design:frontend-design', 'send-card-printer', 'sample-b'], 'kept to retry');
const attempt = (await draft('demo')).attempt;
await js(`${shadow('#form')}.requestSubmit()`);
await until(() => js(`${shadow('#list')}.querySelectorAll('article').length===1&&${editor}.querySelectorAll('[data-skill]').length===0`), 'retry delivered');
const [sent, ...extra] = JSON.parse(cli('comments', 'demo', '--json', '--all'));
assert.equal(extra.length, 0, 'saved once');
assert.equal(sent.client_id, attempt.client_id);
assert.equal(sent.text, before.text);
assert.deepEqual(sent.skills, {v: 2, tokens: before.tokens});
assert.match(cli('comments', 'demo'), /skills: The user asks you to use \/show-me and \/gh-stack and \/frontend-design:frontend-design and \/send-card-printer and \/sample-b for this comment\./);
// The thread shows each skill where it was written, as asked for, not as run.
assert.deepEqual(await js(`[...${shadow('article .text')}.querySelectorAll('.tok')].map(t=>t.textContent)`),
  ['show-me', 'gh-stack', 'frontend-design:frontend-design', 'send-card-printer', 'sample-b']);
assert.equal(await picker(), null, 'nothing left open after the send');
await focusEnd();
await key('Enter', 13);
assert.equal((await draft('demo')).text, '\n', 'Enter after Send types a newline, not a stale pick');
await js(`document.execCommand('selectAll');document.execCommand('delete')`);
await shot('skills-3-sent', {dark: true});

// While a send waits for its answer, nothing edits the box: what was sent is what gets cleared.
await type('Hold this, ', '$gh');
await key('Enter', 13);
const held = await draft('demo');
let arrived, release;
holdNextSend = {arrived: () => arrived(), gate: new Promise(r => release = r)};
const waiting = new Promise(r => arrived = r);
await js(`${shadow('#form')}.requestSubmit()`);
await waiting;
assert.equal(await js(`${editor}.getAttribute('aria-readonly')`), 'true');
await focusEnd();
await paste('PASTED WHILE SENDING');
await js(`(()=>{const d=new DataTransfer();d.setData('text/plain','DROPPED');${editor}.dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))})()`);
await type('typed $sh');
await key('Enter', 13);
await js(`(()=>{${sel}.selectAllChildren(${editor});${editor}.dispatchEvent(new ClipboardEvent('cut',{clipboardData:new DataTransfer(),bubbles:true,cancelable:true}))})()`);
assert.equal(await picker(), null, 'no list while sending');
assert.deepEqual(await draft('demo'), {...held, attempt: (await draft('demo')).attempt}, 'paste, drop, typing, Enter and cut all refused while sending');
assert.equal(await js(`${editor}.textContent`), 'Hold this, gh-stack ');
assert.deepEqual(await tokens(), ['gh-stack']);
release();
await until(() => js(`${shadow('#list')}.querySelectorAll('article').length===2`), 'held send delivered');
assert.equal(await js(`${editor}.textContent`), '', 'the sent text is cleared');
assert.equal(await draft('demo'), null);
assert.deepEqual(JSON.parse(cli('comments', 'demo', '--json', '--all')).map(c => c.text).at(-1), 'Hold this, $gh-stack ');

// A name the list does not have can be picked as typed; the reader says it is not found here, so the agent tries it.
const about = () => js(`[...${shadow('#pick')}.children].map(li=>(li.querySelector('.about')||{}).textContent||'')`);
await focusEnd();
await type('Deploy with $acme:deploy');
assert.deepEqual(await picker(), ['acme:deploy'], 'a name not in the list is offered as typed');
assert.deepEqual(await about(), ['Use as typed: not found on this machine']);
await key('Enter', 13);
await type('then $sample-b');
assert.deepEqual(await picker(), ['sample-b'], 'a listed name is not offered twice');
await key('Escape', 27);
await type(' or $Bad');
assert.equal(await picker(), null, 'a name a comment cannot ask for is not offered');
await js(`document.execCommand('delete');document.execCommand('delete');document.execCommand('delete');document.execCommand('delete');document.execCommand('delete')`);
await type(' $deploy-preview');
assert.deepEqual(await picker(), ['deploy-preview'], 'a plain name not in the list is offered too');
await key('Tab', 9);
assert.deepEqual(await tokens(), ['acme:deploy', 'deploy-preview']);
await js(`${shadow('#form')}.requestSubmit()`);
await until(() => js(`${shadow('#list')}.querySelectorAll('article').length===3`), 'typed names sent');
const typed = JSON.parse(cli('comments', 'demo', '--json', '--all')).at(-1);
assert.equal(typed.text, 'Deploy with $acme:deploy then $sample-b or $deploy-preview ');
assert.deepEqual(typed.skills, {v: 2, tokens: [{at: 12, name: 'acme:deploy'}, {at: 43, name: 'deploy-preview'}]});
const reader = cli('comments', 'demo');
assert.match(reader, /skills: The user asks you to use \/acme:deploy and \/deploy-preview for this comment\. Load each one/);
assert.match(reader, /If one will not load, say so in your reply/);
assert.match(reader, /skills: not found on this machine for Claude: acme:deploy deploy-preview\. Try loading it anyway\./);

// Sends begun by earlier composers are retried exactly as they were: same id, same request.
for (const [slug, mark, note] of [['legacy', null, /from before skills could be picked/], ['older', {v: 1, not: []}, /an earlier send/]]) {
  page(slug, slug);
  const text = 'Ship it with $show-me';
  await send('Page.navigate', {url: `${origin}/html/files/${slug}/`});
  await until(() => js(`!!${shadow('#fab')}`), slug);
  const saved = await js(`fetch('/html/api/comments',{method:'POST',headers:{'Content-Type':'application/json','X-Served-Html':'1','X-Served-Html-Key':localStorage.getItem('served-html-key')},
    body:JSON.stringify({page:'${slug}',path:'index.html',text:${JSON.stringify(text)},client_id:'${slug}-1'${mark ? `,skills:${JSON.stringify(mark)}` : ''}})}).then(r=>r.status)`);
  assert.equal(saved, 201, 'the earlier composer saved it');
  await js(`localStorage.setItem('served-html:draft:${slug}/index.html',JSON.stringify({text:${JSON.stringify(text)},quote:null,
    at:{version:null,seen:null},attempt:{${mark ? 'v:1,not:[],' : ''}text:${JSON.stringify(text)},quote:null,version:null,client_id:'${slug}-1'}}))`);
  await send('Page.reload');
  await openSheet();
  assert.match(await js(`${shadow('#skillNote')}.textContent`), note);
  await js(`${shadow('#form')}.requestSubmit()`);
  await until(() => js(`${editor}.textContent===''`), `${slug} retry delivered`);
  assert.equal(await js(`${shadow('#err')}.hidden`), true, 'no conflict');
  const thread = JSON.parse(cli('comments', slug, '--json', '--all'));
  assert.deepEqual(thread.map(c => [c.client_id, c.text, c.skills && c.skills.v]), [[`${slug}-1`, text, mark && 1]], 'found, not posted twice');
}
// An earlier composer's request still reads, under the text.
assert.equal(await js(`${shadow('.asked')}.textContent`), 'Asked forshow-me');
assert.match(cli('comments', 'older'), /skills: The user asks you to use \/show-me/);

// A $query typed while the list is still loading opens the list once it arrives.
let releaseSkills;
holdSkills = new Promise(r => releaseSkills = r);
await send('Page.navigate', {url: `${origin}/html/files/demo/`});
await openSheet();
await focusEnd();
await type('Late $sh');
assert.equal(await picker(), null, 'no list before it has loaded');
releaseSkills();
holdSkills = null;
await until(async () => JSON.stringify(await picker()) === JSON.stringify(['show-me', 'sh']), 'the list opens once it arrives');
await key('Enter', 13);
assert.deepEqual(await tokens(), ['show-me']);
await js(`${editor}.replaceChildren()`);
// A list that fails to load still lets a name be picked as typed.
failSkills = true;
await send('Page.reload');
await openSheet();
await focusEnd();
await until(async () => { await type('$acme:deploy'); const p = await picker(); if (!p) await js(`document.execCommand('selectAll');document.execCommand('delete')`); return p; },
  'the typed row without the list');
assert.deepEqual(await picker(), ['acme:deploy']);
failSkills = false;
await js(`document.execCommand('selectAll');document.execCommand('delete')`);

// The same composer on a desktop browser.
await send('Emulation.setTouchEmulationEnabled', {enabled: false});
await send('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
await send('Page.navigate', {url: `${origin}/html/files/demo/`});
await openSheet();
await focusEnd();
await type('Can you $sh');
await key('Enter', 13);
await type('what this does, then split it with $gh');
await key('Enter', 13);
await type('and ');
await sleep(300);
await shot('skills-4-desktop-composer', {dark: true});
await type('$');
await sleep(100);
await shot('skills-5-desktop-picker', {dark: true});
console.log('e2e skills: ok');
process.exit(0);
