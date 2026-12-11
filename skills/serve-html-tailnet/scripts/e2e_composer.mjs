// End-to-end check of editing in the comment composer with native input, in headless Chrome against an
// isolated server: line breaks, the clipboard, drags, clicks on tokens and where the skill list sits.
// Usage: node e2e_composer.mjs   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, cli, ws, send, js, shadow, origin} = await rig();
fs.mkdirSync(path.join(pages, 'demo'), {recursive: true});
fs.writeFileSync(path.join(pages, 'demo', 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Release plan</title>
<body style="font:17px/1.6 system-ui;margin:24px;max-width:640px"><h1>Release plan</h1><p>We cut over preprod first.</p></body>`);

const long = ['build-ios-apps:ios-simulator-browser', 'skill-' + 'w'.repeat(58)];
const skills = [
  {name: 'show-me', providers: ['claude'], about: 'Use when the user asks to see something rather than read about it.'},
  {name: 'send-card-printer', providers: ['claude'], about: 'Send a file to one of the user\'s own devices.'},
  {name: 'gh-stack', providers: ['claude'], about: 'Manage stacked branches and pull requests.'},
  ...long.map(name => ({name, providers: ['codex'], about: 'A skill with a long name.'})),
];
ws.addEventListener('message', e => {
  const m = JSON.parse(e.data);
  if (m.method !== 'Fetch.requestPaused') return;
  send('Fetch.fulfillRequest', {requestId: m.params.requestId, responseCode: 200,
    responseHeaders: [{name: 'Content-Type', value: 'application/json'}], body: Buffer.from(JSON.stringify({skills})).toString('base64')});
});
await send('Fetch.enable', {patterns: [{urlPattern: '*/html/api/skills'}]});

const box = shadow('#text');
const sel = `document.getElementById('served-html-comments').shadowRoot.getSelection()`;
const draft = () => js(`(d=>({text:d?d.text:'',tokens:d?d.tokens.map(t=>t.name):[]}))(JSON.parse(localStorage.getItem('served-html:draft:demo/index.html')||'null'))`);
const tokens = () => js(`[...${box}.querySelectorAll('[data-skill]')].map(t=>t.dataset.skill)`);
const picker = () => js(`${shadow('#pick')}.hidden?null:[...${shadow('#pick')}.children].map(li=>li.querySelector('.tok').textContent)`);
const type = async (...chunks) => { for (const text of chunks) await send('Input.insertText', {text}); };
// A key as the Mac keyboard sends it: the editing command it runs comes with it.
const MOD = {Shift: 8, Meta: 4, Control: 2, Alt: 1};
const COMMANDS = {ArrowLeft: 'moveLeft', ArrowRight: 'moveRight', ArrowUp: 'moveUp', ArrowDown: 'moveDown', Backspace: 'deleteBackward', Delete: 'deleteForward',
  'Meta+ArrowUp': 'moveToBeginningOfDocument', 'Meta+ArrowDown': 'moveToEndOfDocument', 'Meta+ArrowLeft': 'moveToLeftEndOfLine', 'Meta+ArrowRight': 'moveToRightEndOfLine', 'Meta+a': 'selectAll',
  'Control+d': 'deleteForward', 'Control+f': 'moveForward', 'Control+b': 'moveBackward', 'Control+k': 'deleteToEndOfParagraph',
  'Control+y': 'yank', 'Alt+Delete': 'deleteWordForward', 'Meta+z': 'undo', 'Shift+Meta+z': 'redo'};
const CODES = {ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, Backspace: 8, Delete: 46, Enter: 13, Escape: 27, a: 65, b: 66, d: 68, f: 70, k: 75, y: 89, z: 90};
const press = async (combo, keyCode) => {
  const parts = combo.split('+'), key = parts.pop(), modifiers = parts.reduce((m, p) => m | MOD[p], 0);
  const plain = parts.filter(p => p !== 'Shift').concat(key).join('+');
  let command = COMMANDS[combo] ?? COMMANDS[plain];
  if (command && !COMMANDS[combo] && parts.includes('Shift')) command += 'AndModifySelection';
  const code = key.length === 1 ? 'Key' + key.toUpperCase() : key;
  await send('Input.dispatchKeyEvent', {type: 'rawKeyDown', key, code, windowsVirtualKeyCode: keyCode ?? CODES[key], modifiers, commands: command ? [command] : []});
  await send('Input.dispatchKeyEvent', {type: 'keyUp', key, code, windowsVirtualKeyCode: keyCode ?? CODES[key], modifiers});
};
const paste = text => js(`(()=>{const d=new DataTransfer();d.setData('text/plain',${JSON.stringify(text)});
  ${box}.dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}))})()`);
// What the composer puts on the clipboard for a copy or cut of the selection the keys or mouse made.
const clipboard = kind => js(`(()=>{const d=new DataTransfer();${box}.dispatchEvent(new ClipboardEvent('${kind}',{clipboardData:d,bubbles:true,cancelable:true}));return d.getData('text/plain')})()`);
const selected = () => js(`${sel}.rangeCount?${sel}.getRangeAt(0).toString():''`);
const lines = () => js(`(()=>{const e=${box};e.style.minHeight='0';const s=getComputedStyle(e);
  const n=Math.round((e.getBoundingClientRect().height-parseFloat(s.paddingTop)-parseFloat(s.paddingBottom)-2)/parseFloat(s.lineHeight));e.style.minHeight='';return n})()`);
const point = (what, across = 0.5) => js(`(()=>{const e=${box};let r;
  if(${JSON.stringify(what)}.startsWith('$')){r=e.querySelector('[data-skill="'+${JSON.stringify(what)}.slice(1)+'"]').getBoundingClientRect();return {x:r.left+r.width*${across},y:r.top+r.height/2}}
  const w=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);while(w.nextNode()){const n=w.currentNode,i=n.data.indexOf(${JSON.stringify(what)});
    if(i<0||n.parentElement.closest('[data-skill]'))continue;const g=document.createRange();g.setStart(n,i);g.setEnd(n,i+1);r=g.getBoundingClientRect();return {x:r.left+0.5,y:r.top+r.height/2}}})()`);
const mouse = (type, {x, y}, extra = {}) => send('Input.dispatchMouseEvent', {type, x, y, button: 'left', clickCount: 1, ...extra});
const click = async at => { await mouse('mousePressed', at); await mouse('mouseReleased', at); };
// A hand's drag: press, hold, move. Chrome hands the drag to us, and we drop it where the mouse ends.
const drag = async (from, to) => {
  await send('Input.setInterceptDrags', {enabled: true});
  let data;
  const seen = e => { const m = JSON.parse(e.data); if (m.method === 'Input.dragIntercepted') data = m.params.data; };
  ws.addEventListener('message', seen);
  await mouse('mouseMoved', from, {button: 'none'}); await mouse('mousePressed', from); await sleep(150);
  for (let s = 1; s <= 10; s++) { await mouse('mouseMoved', {x: from.x + s * 4, y: from.y + s}, {buttons: 1}); await sleep(20); }
  await until(() => data, 'the drag started');
  for (const type of ['dragEnter', 'dragOver', 'drop']) await send('Input.dispatchDragEvent', {type, x: to.x, y: to.y, data, modifiers: 0});
  await mouse('mouseReleased', to);
  ws.removeEventListener('message', seen);
  await send('Input.setInterceptDrags', {enabled: false});
};
// A fresh page and an empty composer with the caret in it, the skill list loaded.
const fresh = async () => {
  await js(`localStorage.removeItem('served-html:draft:demo/index.html')`);
  await send('Page.navigate', {url: `${origin}/html/files/demo/`});
  await until(() => js(`!!${shadow('#fab')}`), 'comment button');
  await js(`${shadow('#fab')}.click()`);
  await until(() => js(`!${shadow('#form')}.hidden`), 'composer');
  await click(await js(`(()=>{const r=${box}.getBoundingClientRect();return {x:r.left+20,y:r.top+16}})()`));
  await until(async () => { await type('$'); const open = await picker(); await press('Backspace'); return open; }, 'skills loaded');
};
const pick = async query => { await type(query); await until(picker, 'list for ' + query); await press('Enter'); };
// A draft typed line by line, then the page reloaded, with the caret at the end of the first line.
const restored = async (...rows) => {
  await fresh();
  for (const [i, row] of rows.entries()) { if (i) await press('Enter'); if (row) await type(row); }
  await send('Page.reload');
  await until(() => js(`!!${shadow('#fab')}`), 'reloaded');
  await js(`${shadow('#fab')}.click()`);
  await until(() => js(`!${shadow('#form')}.hidden`), 'composer');
  await click(await point(rows[0])); await press('Meta+ArrowRight');
};

// A desktop window, wide enough for the sheet beside the page and for a drag to land in it.
const {windowId} = await send('Browser.getWindowForTarget');
await send('Browser.setWindowBounds', {windowId, bounds: {width: 1280, height: 900}});
await send('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
await send('Page.navigate', {url: `${origin}/html/files/demo/`});
await until(() => js(`!!${shadow('#fab')}`), 'comment button');
await js(`${shadow('#fab')}.click()`);
await until(() => js(`!!${shadow('#pairBox form')}`), 'pair form');
const code = cli('pair').match(/CODE=(\S+)/)[1];
await js(`(()=>{const f=${shadow('#pairBox form')};const [c,n]=f.querySelectorAll('input');c.value=${JSON.stringify(code)};n.value='E2E';f.requestSubmit();})()`);
await until(() => js(`!${shadow('#form')}.hidden`), 'composer after pairing');

// Pasted text keeps its blank lines, a trailing one too, in the draft and in the box, and after a reload.
await fresh();
await paste('first\n\nsecond\n');
assert.equal((await draft()).text, 'first\n\nsecond\n', 'a paste keeps its blank lines');
assert.equal(await lines(), 4);
await send('Page.reload');
await until(() => js(`!!${shadow('#fab')}`), 'reloaded');
await js(`${shadow('#fab')}.click()`);
await until(() => js(`!${shadow('#form')}.hidden`), 'composer');
assert.equal(await lines(), 4, 'the restored draft shows the same lines');

// A restored draft takes line breaks as the one it was typed in does.
await restored('alpha', 'beta');
await press('Enter'); await type('new');
assert.equal((await draft()).text, 'alpha\nnew\nbeta', 'Enter at the end of a restored line adds a line');
await restored('alpha', 'beta');
await press('Shift+Enter');
assert.equal((await draft()).text, 'alpha\n\nbeta', 'so does Shift+Enter');
await restored('alpha', '', 'beta');
await press('ArrowDown'); await press('Enter');
assert.equal((await draft()).text, 'alpha\n\n\nbeta', 'and Enter on a restored blank line');
await restored('alpha', 'beta');
await paste('q\n');
assert.equal((await draft()).text, 'alphaq\n\nbeta', 'a paste ending in a newline keeps it');
await restored('alpha', 'beta');
await type(' '); await pick('$sho'); await press('Enter'); await type('x');
assert.deepEqual(await draft(), {text: 'alpha $show-me\nx\nbeta', tokens: ['show-me']}, 'Enter after a pick adds a line');
assert.equal(await lines(), 3);

// Copy and cut carry the line breaks at the selection's edges.
await fresh();
await type('alpha'); await press('Enter'); await type('beta');
await press('Meta+ArrowUp'); await press('Shift+ArrowDown');
assert.equal(await clipboard('copy'), 'alpha\n', 'a whole line copies with its newline');
assert.equal(await clipboard('cut'), 'alpha\n');
assert.equal((await draft()).text, 'beta');
await paste('alpha\n');
assert.equal((await draft()).text, 'alpha\nbeta', 'the cut line pastes back in place');
await fresh();
await type('alpha'); await press('Enter'); await type('beta'); await press('Enter');
await press('ArrowUp'); await press('Shift+ArrowDown');
const last = await clipboard('cut');
assert.equal(last, 'beta\n', 'the last line cuts with its trailing newline');
await paste(last);
assert.equal((await draft()).text, 'alpha\nbeta\n');
await fresh();
await paste('first\n\nsecond');
await press('Meta+ArrowUp'); await press('ArrowRight'); await press('ArrowRight'); await press('Shift+ArrowDown'); await press('Shift+ArrowDown');
const across = await clipboard('copy');
assert.match(across, /^rst\n\ns/, 'a copy across a pasted blank line keeps it');

// A token picked after pasted lines sits where it was typed, on the same line.
await fresh();
await type('one'); await press('Enter'); await type('two');
await paste('x\ny\n');
await type(' '); await pick('$sho');
assert.deepEqual(await draft(), {text: 'one\ntwox\ny\n $show-me ', tokens: ['show-me']});

// A click in the middle of a token puts the caret beside it: typing goes in, and Enter keeps the pick.
await fresh();
await type('Run '); await pick('$sho'); await type('now.');
await click(await point('$show-me'));
assert.equal(await js(`${sel}.isCollapsed`), true, 'the click leaves a caret, not the token selected');
await type('x');
assert.match((await draft()).text, /^Run (x\$show-me|\$show-mex) now\.$/, 'typing goes in beside the token');
await press('Backspace'); await press('Enter');
assert.deepEqual(await tokens(), ['show-me'], 'Enter there keeps the token');
assert.ok(['Run \n$show-me now.', 'Run $show-me\n now.'].includes((await draft()).text));

// A mouse selection that ends inside a token copies what a cut then takes out.
for (const at of [0.2, 0.8]) {
  await fresh();
  await type('Run '); await pick('$sho'); await type('now.');
  // From the box's padding, so the selection starts before the first letter, not sometimes after it.
  const from = await js(`(()=>{const r=${box}.getBoundingClientRect();return {x:r.left+4,y:r.top+16}})()`), to = await point('$show-me', at);
  await mouse('mouseMoved', from, {button: 'none'}); await mouse('mousePressed', from);
  for (let s = 1; s <= 6; s++) await mouse('mouseMoved', {x: from.x + (to.x - from.x) * s / 6, y: to.y}, {buttons: 1});
  await mouse('mouseReleased', to);
  const copied = await clipboard('copy');
  assert.equal(await clipboard('cut'), copied);
  assert.equal((await draft()).text, 'Run $show-me now.'.slice(copied.length), `the cut took out what was copied (${at} across)`);
}

// A dragged token moves as its $name, dropped as plain text.
await fresh();
await type('Run '); await pick('$sho'); await type('now. end');
await press('Meta+ArrowLeft'); for (let i = 0; i < 4; i++) await press('ArrowRight'); await press('Shift+ArrowRight');
assert.equal(await selected(), 'show-me');
await drag(await point('$show-me'), await js(`(()=>{const w=document.createTreeWalker(${box},NodeFilter.SHOW_TEXT);let n;while(w.nextNode())n=w.currentNode;
  const g=document.createRange();g.setStart(n,n.data.length-1);g.setEnd(n,n.data.length);const r=g.getBoundingClientRect();return {x:r.right-0.5,y:r.top+r.height/2}})()`));
await until(async () => (await draft()).text.endsWith('$show-me'), 'the token dropped at the end');
assert.deepEqual(await draft(), {text: 'Run now. end$show-me', tokens: []}, 'moved, not copied, as plain $name');

// Escape closes the list until a new $ is typed, even where the closed one was.
await fresh();
await type('Keep ', '$gh');
await until(picker, 'list open');
await press('Escape');
assert.equal(await picker(), null);
for (let i = 0; i < 3; i++) await press('Backspace');
await type('$sh');
assert.deepEqual(await picker(), ['show-me', 'sh'], 'a new $ opens the list again');
await press('Escape');

// The Enter that confirms an IME conversion, sent as keyCode 229, is the IME's: no line break, no pick.
await fresh();
await type('Run'); await press('Enter', 229);
assert.equal((await draft()).text, 'Run', 'an IME Enter adds no line');
await type(' $sho'); await until(picker, 'list for $sho'); await press('Enter', 229);
assert.deepEqual(await draft(), {text: 'Run $sho', tokens: []}, 'an IME Enter picks nothing');
assert.ok(await picker(), 'and leaves the list open');
await press('Escape');

// The list sits by the line being typed and stays on screen; long names fit the list and the box.
await fresh();
await paste(Array.from({length: 30}, (_, i) => `Line ${i + 1}`).join('\n'));
await type(' $s');
await until(picker, 'list open');
const place = await js(`(()=>{const r=document.getElementById('served-html-comments').shadowRoot,ul=r.querySelector('#pick');
  const w=document.createTreeWalker(r.querySelector('#text'),NodeFilter.SHOW_TEXT),g=document.createRange();
  while(w.nextNode()){const i=w.currentNode.data.lastIndexOf('$s');if(i>=0){g.setStart(w.currentNode,i);g.setEnd(w.currentNode,i+1)}}
  const line=g.getBoundingClientRect(),l=ul.getBoundingClientRect(),s=r.querySelector('#sheet').getBoundingClientRect();
  return {gap:l.bottom<=line.top?line.top-l.bottom:l.top-line.bottom,inSheet:l.top>=s.top-0.5&&l.bottom<=s.bottom+0.5}})()`);
assert.ok(place.gap >= 0 && place.gap <= 12, 'the list is right by the $ line: ' + JSON.stringify(place));
assert.ok(place.inSheet, 'the list is inside the sheet on screen');
await press('Escape');
await send('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 2, mobile: true});
await fresh();
await type('Run $');
await until(async () => (await picker())?.length === skills.length, 'every skill listed');
assert.equal(await js(`(ul=>ul.scrollWidth-ul.clientWidth)(${shadow('#pick')})`), 0, 'no name widens the list');
await type('build'); await press('Enter'); await type('then '); await pick('$skill-w'); await type('too.');
assert.deepEqual(await tokens(), long);
assert.equal(await js(`${box}.scrollWidth-${box}.clientWidth`), 0, 'no token widens the box');
assert.equal(await js(`getComputedStyle(${box}.querySelectorAll('.tok')[1]).textOverflow`), 'ellipsis');
assert.equal((await draft()).text, `Run $${long[0]} then $${long[1]} too.`);

// A line or message that begins with a token takes typing before it, however the caret got there. Keys step
// past the zero-width anchor that makes room for the caret, and the anchor never reaches the message.
const lineStart = async () => { await press('Meta+ArrowUp'); await press('ArrowDown'); await press('Meta+ArrowLeft'); };
const startsLine = async () => { await fresh(); await type('ab'); await press('Enter'); await pick('$sho'); await type('end'); };
const saved = () => js(`JSON.parse(localStorage.getItem('served-html:draft:demo/index.html'))`);
await fresh(); await pick('$sho'); await type('end');
await press('Meta+ArrowUp'); await type('Z');
assert.deepEqual(await draft(), {text: 'Z$show-me end', tokens: ['show-me']}, 'typing goes before a token that starts the message');
await startsLine(); await lineStart(); await type('Z');
assert.equal((await draft()).text, 'ab\nZ$show-me end', 'and before one that starts a line');
assert.deepEqual((await saved()).tokens, [{at: 4, name: 'show-me'}], 'counted without the anchor');
await startsLine(); await click(await point('$show-me', 0.1)); await type('Z');
assert.equal((await draft()).text, 'ab\nZ$show-me end', 'a click on its left part puts the caret there');
await startsLine(); await lineStart(); await type(' '); await press('ArrowLeft'); await press('Delete'); await type('Z');
assert.equal((await draft()).text, 'ab\nZ$show-me end', 'so does Delete up to it');
await startsLine(); await lineStart(); await type(' '); await press('Backspace'); await type('Z');
assert.equal((await draft()).text, 'ab\nZ$show-me end', 'and Backspace back to it');
await startsLine(); await lineStart(); await pick('$gh');
assert.deepEqual(await draft(), {text: 'ab\n$gh-stack $show-me end', tokens: ['gh-stack', 'show-me']}, 'a pick there goes in before the token');
await startsLine(); await lineStart(); await press('ArrowRight'); await type('Z');
assert.equal((await draft()).text, 'ab\n$show-meZ end', 'ArrowRight from there steps past the token in one press');
await startsLine(); await lineStart(); await press('Delete');
assert.deepEqual(await draft(), {text: 'ab\n end', tokens: []}, 'Delete from there takes the token in one press');
await startsLine(); await lineStart(); await press('Control+d');
assert.deepEqual(await draft(), {text: 'ab\n end', tokens: []}, 'so does Ctrl+D');
await startsLine(); await lineStart(); await press('Control+f'); await type('Z');
assert.equal((await draft()).text, 'ab\n$show-meZ end', 'and Ctrl+F steps past it');
for (const key of ['Delete', 'Control+d']) {
  await fresh(); await type('ab '); await pick('$sho'); await type('end');
  await press('Meta+ArrowUp'); for (let i = 0; i < 3; i++) await press('ArrowRight'); await press(key);
  assert.deepEqual(await draft(), {text: 'ab  end', tokens: []}, `${key} right before a token mid-line takes it in one press`);
}
await startsLine(); await lineStart(); await press('Backspace'); await type('Z');
assert.equal((await draft()).text, 'abZ$show-me end', 'Backspace from there joins the lines');
await startsLine(); await lineStart(); await press('ArrowLeft'); await type('Z');
assert.equal((await draft()).text, 'abZ\n$show-me end', 'ArrowLeft from there goes up a line in one press');
await startsLine(); await click(await point('$show-me', 0.9)); await press('ArrowLeft'); await type('Z');
assert.equal((await draft()).text, 'ab\nZ$show-me end', 'ArrowLeft from after the token comes back before it in one press');
// A token that ends the message keeps a caret after it, in the box, and its anchor never reaches the message.
const endsWithToken = async () => { await fresh(); await type('Run '); await pick('$sho'); await press('Backspace'); };
await endsWithToken(); await press('ArrowDown'); await type('xy');
assert.deepEqual(await draft(), {text: 'Run $show-mexy', tokens: ['show-me']}, 'typing after a token that ends the message goes after it');
for (const key of ['Delete', 'Control+d']) {
  await endsWithToken(); await press('Meta+ArrowLeft'); for (let i = 0; i < 4; i++) await press('ArrowRight'); await press(key);
  assert.deepEqual(await draft(), {text: 'Run ', tokens: []}, `${key} right before it takes it`);
}
await endsWithToken(); await press('Enter'); await press('Enter'); await type('tail');
for (let i = 0; i < 6; i++) await press('ArrowLeft');
for (const key of ['Enter', 'Backspace', 'Delete']) await press(key);
assert.equal((await draft()).text, 'Run $show-me\ntail', 'Delete after it, once Enter and Backspace have put an anchor there, takes the line break');
await endsWithToken(); await press('Meta+ArrowLeft'); for (let i = 0; i < 4; i++) await press('ArrowRight'); await press('Shift+ArrowRight');
assert.equal(await clipboard('copy'), '$show-me', 'Shift+ArrowRight before it selects it');
await endsWithToken();
assert.ok(await js(`${box}.textContent.endsWith('\u200B')`), 'the box ends in its anchor');
await press('Meta+a');
assert.equal(await clipboard('copy'), 'Run $show-me', 'which no copy holds');
assert.deepEqual((await saved()).tokens, [{at: 4, name: 'show-me'}]);
assert.equal((await draft()).text, 'Run $show-me');
await endsWithToken(); await paste('q\n'); await type('z');
assert.equal((await draft()).text, 'Run $show-meq\nz', 'a paste ending in a line break after it keeps all its text');
await fresh(); await type('ab '); await pick('$sho'); await press('Meta+ArrowUp'); await press('Backspace'); await sleep(50);
assert.equal(await js(`(${box}.textContent.match(/\u200B/g)||[]).length`), 0, 'a Backspace at the start changes nothing, not even an anchor');
// Deleting a token alone on the last line keeps that line: typing and picks go on it, not on the line above.
const listFor = async query => { await type(query); try { await until(picker, 'list for ' + query); } catch { return false; } await press('Enter'); return true; };
const line2 = async () => { await fresh(); await type('ab'); await press('Enter'); await pick('$gh'); };
await line2(); await press('Backspace'); await press('Backspace'); await type('y');
assert.equal((await draft()).text, 'ab\ny', 'Backspace on a token alone on the last line keeps the line');
await line2(); await press('Backspace'); await press('Backspace'); await type('$sho'); await sleep(300);
assert.deepEqual([await picker(), (await draft()).text], [['show-me', 'sho'], 'ab\n$sho'], 'and a $ typed there opens the list');
await line2(); await press('Shift+ArrowLeft'); await press('Shift+ArrowLeft'); await press('Delete'); await type('y');
assert.equal((await draft()).text, 'ab\ny', 'so does Delete of it selected with its space');
await line2(); await press('Backspace'); await press('Shift+ArrowLeft'); await clipboard('cut');
assert.deepEqual([await listFor('$sho'), (await draft()).text], [true, 'ab\n$show-me '], 'and a cut of it');
await fresh(); await type('ab'); await press('Enter'); await press('Enter'); await pick('$gh'); await press('Backspace'); await press('Backspace'); await type('y');
assert.equal((await draft()).text, 'ab\n\ny', 'and of one after a blank line');
await line2(); await press('Backspace'); await press('Backspace'); await press('Meta+z'); const undone = (await draft()).text; await press('Meta+z');
assert.deepEqual([undone, (await draft()).text], ['ab\n$gh-stack', 'ab\n$gh-stack '], 'undo brings back the token, then its space, and no line');
for (const [between, undos] of [[['ArrowUp'], 2], [['type:y'], 3], [['Enter'], 3]]) {
  await line2(); await press('Backspace'); await press('Backspace');
  for (const k of between) k.startsWith('type:') ? await type(k.slice(5)) : await press(k);
  for (let i = 0; i < undos; i++) await press('Meta+z');
  assert.deepEqual([(await draft()).text, await lines()], ['ab\n$gh-stack ', 2], `so does undo after ${between[0].replace('type:', 'typing ')} on the kept line`);
}
await line2(); await press('Backspace'); await press('Backspace'); await press('Meta+z'); await press('Shift+Meta+z'); await type('y');
assert.equal((await draft()).text, 'ab\ny', 'a redo of the delete keeps the line');
await fresh(); await type('ab'); await paste('x\n'); await press('Meta+z'); await press('Shift+Meta+z');
assert.deepEqual([(await draft()).text, await lines()], ['abx\n', 2], 'a redo of a paste ending in a line break adds no line');
await line2(); await press('Backspace'); await press('Backspace'); await press('ArrowUp'); await press('Meta+ArrowRight'); await type('z'); await press('ArrowDown'); await press('Meta+z');
assert.deepEqual([(await draft()).text, await lines()], ['ab\n', 2], 'an undo of an edit above, from the kept line, keeps it');
// A delete that finds nothing after a token that ends the message leaves the next move past the token.
for (const key of ['Delete', 'Control+d', 'Alt+Delete']) for (const move of ['ArrowLeft', 'Control+b']) {
  await fresh(); await type('ab '); await pick('$gh'); await press('Backspace'); await press(key); await press(move); await type('Y');
  assert.equal((await draft()).text, 'ab Y$gh-stack', `${move} after a no-op ${key} after a final token goes past it`);
}
// Ctrl+K before a token kills to the end of the line.
await fresh(); await type('ab '); await pick('$gh'); await type('cd'); for (let i = 0; i < 4; i++) await press('ArrowLeft'); await press('Control+k'); await type('y');
assert.equal((await draft()).text, 'ab y', 'Ctrl+K before a token kills to the end of the line');
await fresh(); await type('zz'); await press('Meta+ArrowLeft'); await press('Control+k');
await type('ab '); await pick('$gh'); await type('cd'); for (let i = 0; i < 4; i++) await press('ArrowLeft'); await press('Control+k'); await press('Control+y');
assert.equal((await draft()).text, 'ab gh-stack cd', 'and Ctrl+Y yanks what it killed, not an older kill');
await fresh(); await type('ab '); await pick('$gh'); await type('cd '); await pick('$sho'); await type('ef'); for (let i = 0; i < 4; i++) await press('ArrowLeft');
await press('Control+k'); await type('y');
assert.equal((await draft()).text, 'ab $gh-stack cd y', 'Ctrl+K before a token after a token kills to the end of the message');
// What Ctrl+K kills holds no anchor, so undoing its yank elsewhere takes out only the yank.
await fresh(); await type('xy'); await press('Enter'); await type('ab '); await pick('$gh'); await type('cd'); for (let i = 0; i < 4; i++) await press('ArrowLeft');
await press('Control+k'); await press('ArrowUp'); await press('Meta+ArrowLeft'); await press('Control+y');
assert.equal((await draft()).text, 'gh-stack cdxy\nab ', 'Ctrl+Y yanks a kill before a token at the start of another line');
await press('Meta+z'); assert.equal((await draft()).text, 'xy\nab ', 'and undo takes out the yank alone');
await press('Shift+Meta+z'); assert.equal((await draft()).text, 'gh-stack cdxy\nab ', 'and redo puts it back');
await fresh(); await type('ab'); await press('Enter'); await pick('$gh'); await type('cd'); await press('Meta+ArrowLeft');
await press('Control+k'); await press('ArrowUp'); await press('Meta+ArrowLeft'); await press('Control+y'); await press('Meta+z');
assert.equal((await draft()).text, 'ab\n', 'undo of a yank of a token line killed from its start takes out the yank alone');
// A yank is plain text: a line break in it is a newline, not a block.
await fresh(); await type('ab'); await press('Enter'); await press('Meta+ArrowUp'); await press('Meta+ArrowRight'); await press('Control+k'); await press('Control+y');
assert.deepEqual([(await draft()).text, await lines(), await js(`${box}.querySelectorAll('div,p').length`)], ['ab\n', 2, 0], 'Ctrl+Y of a killed line break puts back a newline');
await fresh(); await type('zz'); await press('Meta+ArrowLeft'); await press('Control+k'); await type('ab'); await press('Enter'); await pick('$gh');
await press('Backspace'); await press('Shift+ArrowLeft'); await press('Control+y'); await press('Meta+z');
assert.equal((await draft()).text, 'ab\n$gh-stack', 'undo of Ctrl+Y over a token alone on its line gives back just the token');
// A redo of an Enter or a paste that replaced the end of the message adds no line of its own.
for (const [what, act] of [['an Enter', () => press('Enter')], ['a paste ending in a line break', () => paste('q\n')]]) {
  await fresh(); await type('ab'); await press('Enter'); await type('cdef'); await press('Shift+Meta+ArrowLeft'); await act();
  const before = [(await draft()).text, await lines()]; await press('Meta+z'); await press('Shift+Meta+z');
  assert.deepEqual([(await draft()).text, await lines()], before, `a redo of ${what} over the end of the message adds no line`);
  await fresh(); await type('ab'); for (const t of ['cd', 'ef', 'gh']) { await press('Enter'); await type(t); }
  await press('ArrowUp'); await press('ArrowUp'); await press('Meta+ArrowLeft'); await press('Shift+Meta+ArrowDown'); await act();
  const over = [(await draft()).text, await lines()]; await press('Meta+z'); await press('Shift+Meta+z');
  assert.deepEqual([(await draft()).text, await lines()], over, `and over lines that end the message`);
}
// Undo of typing, Enter or a paste over a token alone on its line gives back just the token.
for (const [what, act] of [['typing', () => type('y')], ['Enter', () => press('Enter')], ['a paste', () => paste('q\n')]]) {
  await line2(); await press('Backspace'); await press('Shift+ArrowLeft'); await act(); await press('Meta+z');
  assert.equal((await draft()).text, 'ab\n$gh-stack', `undo of ${what} over a token alone on its line gives back just the token`);
}
await line2(); await press('Backspace'); await press('Shift+ArrowLeft'); await type('y'); await press('Meta+z'); await press('Shift+Meta+z');
assert.equal((await draft()).text, 'ab\ny', 'and a redo of the typing puts it back once');
// Undo and redo of a pick in the middle of the text go back and forth between the same two texts, then all the way.
await fresh(); await type('Run this now'); for (let i = 0; i < 9; i++) await press('ArrowLeft'); await pick(' $sh');
const steps = [];
for (let i = 0; i < 3; i++) { await press('Meta+z'); steps.push((await draft()).text); await press('Shift+Meta+z'); steps.push((await draft()).text); }
for (let i = 0; i < 3; i++) { await press('Meta+z'); steps.push((await draft()).text); }
for (let i = 0; i < 3; i++) { await press('Shift+Meta+z'); steps.push((await draft()).text); }
assert.deepEqual(steps, [...Array(3).fill(['Run $sh this now', 'Run $show-me this now']).flat(),
  'Run $sh this now', 'Run this now', '', 'Run this now', 'Run $sh this now', 'Run $show-me this now'], 'undo and redo of a pick in the middle add nothing');
// After an undo next to a token that ends the message, a move left goes past the token in one press.
await fresh(); await type('ab '); await pick('$sho'); await press('Backspace'); await type('x'); await press('Meta+z'); await press('ArrowLeft'); await type('Y');
assert.equal((await draft()).text, 'ab Y$show-me', 'ArrowLeft after an undo next to a final token goes past it');
// A pick right before the newline that only gives the last line its height adds its space.
await fresh(); await type('ab'); await press('Enter'); await press('Meta+a'); await pick('$gh');
assert.equal((await draft()).text, '$gh-stack ', 'a pick over a whole message ending in a line break adds its space');
// An IME commit over a selection holding tokens replaces it, and typing goes on after it.
await fresh(); await pick('$gh'); await press('Backspace'); await press('Enter'); await pick('$sen'); await press('Backspace'); await type('Z');
await press('Enter'); await type('wo rd'); await press('Shift+ArrowUp'); await press('Shift+ArrowUp'); await send('Input.imeSetComposition', {text: 'x', selectionStart: 1, selectionEnd: 1}); await type('仮'); await type('Q');
assert.deepEqual(await draft(), {text: '仮Q', tokens: []}, 'an IME commit over a selection holding a token replaces it');

// A selection grows on every Shift+Arrow press across the anchor, either way.
for (const [start, key, want] of [[['Meta+ArrowUp', 'ArrowDown', 'Meta+ArrowLeft', 'ArrowRight'], 'Shift+ArrowLeft', ['$show-me', '\n$show-me', 'b\n$show-me']],
  [['Meta+ArrowUp', 'ArrowRight'], 'Shift+ArrowRight', ['b', 'b\n', 'b\n$show-me']]]) {
  await startsLine(); for (const k of start) await press(k); const seen = [];
  for (let i = 0; i < want.length; i++) { await press(key); seen.push(await clipboard('copy')); }
  assert.deepEqual(seen, want, `${key} across a line-start token takes one more character every press`);
}
await startsLine();
assert.ok(await js(`${box}.textContent.includes('\u200B')`), 'the box has its anchor');
await press('Meta+a');
assert.equal(await clipboard('copy'), 'ab\n$show-me end', 'a copy holds no anchor');
assert.deepEqual(await js(`(()=>{const d=new DataTransfer();${box}.dispatchEvent(new DragEvent('dragstart',{dataTransfer:d,bubbles:true,cancelable:true}));
  const h=document.createElement('div');h.innerHTML=d.getData('text/html');document.body.append(h);const shown=h.innerText;h.remove();
  return [d.getData('text/plain'),shown]})()`), ['ab\n$show-me end', 'ab\n$show-me end'], 'nor does a drag, whose HTML shows its line breaks');
await js(`${shadow('#form')}.requestSubmit()`);
await until(() => js(`!${box}.querySelector('[data-skill]')`), 'sent');
const sent = JSON.parse(cli('comments', 'demo', '--json', '--all')).at(-1);
assert.equal(sent.text, 'ab\n$show-me end', 'nor the sent text');
assert.deepEqual(sent.skills, {v: 2, tokens: [{at: 3, name: 'show-me'}]});

console.log('e2e composer: ok');
process.exit(0);
