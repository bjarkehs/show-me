// End-to-end check of artifact comments in headless Chrome against an isolated server.
// Usage: node e2e_comments.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {rig, sleep, until, here} from './e2e_harness.mjs';

const {pages, state, origin, shots, cli, ws, send, js, shadow, shot} = await rig(process.argv[2]);
// The composer is an editable box: replace its contents the way typing does.
const compose = async value => {
  await js(`(()=>{const t=${shadow('#text')};t.focus();const r=t.getRootNode();(r.getSelection?r.getSelection():getSelection()).selectAllChildren(t)})()`);
  if (value) await send('Input.insertText', {text: value}); else await js(`document.execCommand('delete')`);
};
const composed = () => js(`${shadow('#text')}.textContent`);
const selectInComposer = (from, to) => js(`(()=>{const t=${shadow('#text')};t.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}));t.focus();
  const r=t.getRootNode();(r.getSelection?r.getSelection():getSelection()).setBaseAndExtent(t.firstChild,${from},t.firstChild,${to})})()`);
fs.mkdirSync(path.join(pages, 'demo'), {recursive: true});
fs.writeFileSync(path.join(pages, 'demo', 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Release plan</title>
<body style="font:17px/1.6 system-ui;margin:24px;max-width:640px">
<h1>Release plan</h1><p id="target">We cut over preprod first, then prod waits one week on the old image before switching.</p>
<p>Which rollback should we keep? Pin the tag, revert the PR, or both.</p>
<label>Your answer <input id="field" value="typed by the user"></label><div id="note" contenteditable>my own notes</div>
${'<p>Filler paragraph.</p>'.repeat(12)}</body>`);

await send('Page.navigate', {url: `${origin}/html/files/demo/`});
await until(() => js(`!!document.getElementById('served-html-comments') && !!${shadow('#fab')}`), 'comment button');
await until(() => js(`!!document.getElementById('served-html-shell')`), 'header still injected');
await shot('1-page');

// Text in the page's own fields is the reader's, not the agent's, so it is never offered as a quote.
await js(`(()=>{const f=document.getElementById('field');f.focus();f.setSelectionRange(0,5)})()`);
assert.ok(await js(`document.getSelection().toString().length>0 || document.activeElement.selectionEnd===5`));
await sleep(600);
assert.equal(await js(`${shadow('#fabLabel')}.textContent`), 'Comment', 'input selection must not be quotable');
await js(`(()=>{const n=document.getElementById('note');n.focus();const r=document.createRange();r.selectNodeContents(n);const s=getSelection();s.removeAllRanges();s.addRange(r)})()`);
await sleep(600);
assert.equal(await js(`${shadow('#fabLabel')}.textContent`), 'Comment', 'editable text must not be quotable');
await js(`document.activeElement.blur();getSelection().removeAllRanges()`);

// Selecting text turns the button into "Comment on selection".
await js(`(()=>{const p=document.getElementById('target');const r=document.createRange();const w='waits one week on the old image',i=p.firstChild.data.indexOf(w);r.setStart(p.firstChild,i);r.setEnd(p.firstChild,i+w.length);const s=getSelection();s.removeAllRanges();s.addRange(r);})()`);
await until(() => js(`${shadow('#fabLabel')}.textContent==='Comment on selection'`), 'selection label');
await shot('2-selection');
await js(`${shadow('#fab')}.click()`);
await until(() => js(`document.getElementById('served-html-comments').hasAttribute('open')`), 'sheet open');
await until(() => js(`!!${shadow('#pairBox form')}`), 'pair form');
assert.ok(await js(`${shadow('#form')}.offsetParent===null`), 'composer hidden until paired');
await sleep(300); await shot('3-pair');

// Pair with a code minted by the CLI.
const code = cli('pair').match(/CODE=(\S+)/)[1];
await js(`(()=>{const f=${shadow('#pairBox form')};const [c,n]=f.querySelectorAll('input');c.value=${JSON.stringify(code)};n.value='E2E phone';f.requestSubmit();})()`);
await until(() => js(`!${shadow('#form')}.hidden`), 'composer after pairing');
assert.match(await js(`${shadow('#quoteText')}.textContent`), /waits one week on the old image/);
assert.match(cli('devices'), /E2E phone/);

await compose('Can we skip the week? Nothing uses the old image there.');
await js(`${shadow('#form')}.requestSubmit()`);
// Receipts: one mark once the server has it, and a warning while no agent is waiting on the page.
const mark = () => js(`(()=>{const b=${shadow('.c .rcpt')};return b?b.className.replace('rcpt ','')+'|'+b.textContent:''})()`);
await until(async () => (await mark()) === 'sent|Sent', 'saved comment, one mark');
await until(() => js(`${shadow('.c .nobody')}?.textContent==='No agent is waiting on this page.'`), 'no agent waiting');
await shot('4-sent', {dark: true});
// A running wait checks in, so the warning goes while the comment is still only sent.
const waiter = spawn('python3', [path.join(here, 'served_html_cli.py'), '--state', state, 'wait', 'demo', '--after', '999999', '--timeout', '60s'],
  {env: {...process.env, SERVED_HTML_ROOT: pages, SERVED_HTML_AGENT: 'claude:e2e-session'}, stdio: 'ignore'});
await until(() => js(`!${shadow('.c .nobody')}`), 'a waiting agent clears the warning', 20000);
// Ended by a signal, as background waits are, it takes its check-in with it: the warning is back.
waiter.kill();
await until(() => js(`!!${shadow('.c .nobody')}`), 'a killed wait stops counting at once', 15000);

// The agent side: pending, wait, reply and ack.
assert.match(cli('pending'), /demo {2}1 open/);
const waited = cli('wait', 'demo', '--timeout', '5s');
const id = waited.match(/#(\d+)/)[1];
assert.match(waited, /> waits one week on the old image/);
// Handed over by a wait: delivered, not read. The open sheet notices without a reload.
await until(async () => (await mark()) === 'delivered|Delivered to Claude', 'delivered', 15000);
await js(`${shadow('#close')}.click()`);
await until(() => js(`(()=>{const m=${shadow('#fab .rmark')};return !m.hidden&&m.classList.contains('delivered')&&${shadow('#count')}.hidden})()`), 'the button shows the newest mark', 15000);
assert.match(await js(`${shadow('#fabCount')}.textContent`), /your newest: Delivered to Claude/);
await shot('4-button', {dark: true});
await js(`${shadow('#fab')}.click()`);
cli('claim', 'demo');
await until(() => js(`/^Picked up by Claude at /.test(${shadow('#pstateText')}.textContent) && !${shadow('#pstate')}.hidden`), 'holder shown on the page', 15000);
await until(async () => (await mark()) === 'read|Read by Claude', 'claiming marks it read', 15000);
// Tapping the marks shows when each step happened.
await js(`${shadow('.c .rcpt')}.click()`);
assert.deepEqual(await js(`[...${shadow('.c .times')}.querySelectorAll('dt')].map(d=>d.textContent)`), ['Sent', 'Delivered to Claude', 'Read by Claude']);
assert.equal(await js(`${shadow('.c .rcpt')}.getAttribute('aria-expanded')`), 'true');
await shot('4-read', {dark: true});
await js(`${shadow('.c .rcpt')}.click()`);
assert.equal(await js(`!!${shadow('.c .times')}`), false);
// A claim outlives its session, so the box never promises which agent will read it.
assert.equal(await js(`${shadow('#hint')}.textContent`), 'Saved here until an agent picks it up.');
cli('reply', 'demo', id, 'Checked: nothing uses it. Shortened to same-day in v2.');
// The reply is signed by the agent that wrote it. Read in the open sheet, it completes the comment,
// for the page and for the agents' list alike.
await until(async () => (await js(`${shadow('.reply .who')}?.textContent`)) === 'Claude' && (await mark()) === 'done|Done', 'reading the reply completes the comment', 15000);
await until(() => js(`${shadow('#pstate')}.hidden`), 'a finished thread stops naming the holder', 15000);
assert.match(cli('pending'), /Nothing pending/);
assert.match(cli('comments', 'demo', '--all'), /complete: the user read the reply/);
// The agent can still add what it did.
cli('ack', 'demo', id, '--note', 'Rollout is same-day now');
await until(() => js(`/Rollout is same-day now/.test(${shadow('#list')}.textContent)`), 'ack note after poll', 15000);
cli('done', 'demo', 'Rollout plan agreed');
await until(() => js(`${shadow('#pstateText')}.textContent==='Done: Rollout plan agreed'`), 'done shown on the page', 15000);
assert.match(await js(`${shadow('#list')}.textContent`), /Shortened to same-day/);
assert.match(cli('pending'), /Nothing pending/);
assert.ok(await js(`${shadow('#quote')}.offsetParent===null`), 'empty quote chip hidden');
await shot('5-handled');

// A reply that lands while the sheet is closed shows as unread on the button.
await js(`${shadow('#close')}.click()`);
cli('reply', 'demo', id, 'One more thing: the preprod cutover is tomorrow.');
// A reload keeps the thread, and the browser stays paired.
await send('Page.reload');
await until(() => js(`!!document.getElementById('served-html-comments')`), 'reload');
await until(() => js(`${shadow('#fabLabel')}.textContent==='New reply'`), 'unread reply on the button');
// That reply claimed the done page again, and the page says so rather than showing the old Done.
await js(`${shadow('#fab')}.click()`);
await until(() => js(`${shadow('#pstate')}.hidden`), 'a reclaimed page no longer says Done');
await js(`${shadow('#close')}.click()`);
await js(`${shadow('#fab')}.click()`);
await until(() => js(`!${shadow('#form')}.hidden && ${shadow('#list')}.querySelectorAll('article').length===1`), 'thread after reload');

// An unsent draft keeps its text and quote across a reload.
await js(`${shadow('#dropQuote')}.click()`);
await compose('half-written thought');
// A real selection starts with a tap on the page, which takes focus out of the composer.
await js(`${shadow('#text')}.blur()`);
await js(`(()=>{const p=document.getElementById('target');const r=document.createRange();r.selectNodeContents(p);const s=getSelection();s.removeAllRanges();s.addRange(r);})()`);
await until(() => js(`/We cut over preprod/.test(${shadow('#quoteText')}.textContent)`), 'selection while open becomes the quote');
// iOS keeps the composer focused while page text is selected; a touch on the page still makes it a quote.
await js(`${shadow('#text')}.focus()`);
await js(`(()=>{const p=document.getElementById('target');p.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}));const r=document.createRange();r.setStart(p.firstChild,0);r.setEnd(p.firstChild,10);const s=getSelection();s.removeAllRanges();s.addRange(r);})()`);
await until(() => js(`${shadow('#quoteText')}.textContent==='“We cut ove”'`), 'page touch while composer focused becomes the quote');
await js(`(()=>{const p=document.getElementById('target');const r=document.createRange();r.selectNodeContents(p);const s=getSelection();s.removeAllRanges();s.addRange(r);})()`);
await until(() => js(`/before switching/.test(${shadow('#quoteText')}.textContent)`), 'full quote again');
// Selecting words in the composer, by touch or by keyboard, is editing, not quoting.
await selectInComposer(0, 4);
await sleep(600);
assert.match(await js(`${shadow('#quoteText')}.textContent`), /We cut over preprod/, 'composer touch selection must not replace the quote');
await js(`document.getElementById('target').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}))`);
await js(`${shadow('#text')}.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',shiftKey:true,bubbles:true,composed:true}))`);
await js(`(()=>{const t=${shadow('#text')},r=t.getRootNode();(r.getSelection?r.getSelection():getSelection()).setBaseAndExtent(t.firstChild,5,t.firstChild,9)})()`);
await sleep(600);
assert.match(await js(`${shadow('#quoteText')}.textContent`), /We cut over preprod/, 'composer selection must not replace the quote');
await send('Page.reload');
await until(() => js(`!!document.getElementById('served-html-comments')`), 'reload 2');
await js(`${shadow('#fab')}.click()`);
await until(async () => await composed()==='half-written thought' && /We cut over preprod/.test(await js(`${shadow('#quoteText')}.textContent`)), 'draft restored with quote');

// The agent rewrites the open page: it offers a reload instead of swapping the page out mid-read.
await js(`${shadow('#dropQuote')}.click()`);
const demoFile = path.join(pages, 'demo', 'index.html');
fs.writeFileSync(demoFile, fs.readFileSync(demoFile, 'utf8').replace('then prod waits one week on the old image before switching', 'then prod the same day'));
const touched = new Date(Date.now() + 2000);
fs.utimesSync(demoFile, touched, touched);
await until(() => js(`!${shadow('#upd')}.hidden`), 'page updated pill', 15000);
// The open sheet covers the pill on a phone, so the sheet says it too.
assert.ok(await js(`!${shadow('#updNote')}.hidden && ${shadow('#updNote')}.offsetParent!==null`), 'change notice inside the open sheet');
await js(`${shadow('#close')}.click()`);
await until(() => js(`${shadow('#upd')}.offsetParent!==null`), 'pill visible once the sheet closes');
await shot('7-updated');
assert.match(cli('record', 'demo'), /VERSION=2/);
await js(`${shadow('#upd')}.click()`);
await until(() => js(`/the same day/.test(document.body.textContent) && !!${shadow('#fab')}`), 'reloaded to the rewrite');
await js(`${shadow('#fab')}.click()`);
// The first comment was written on version 1 and links back to it.
await until(() => js(`${shadow('a.ver')}?.textContent==='on v1'`), 'version link on the old comment');
assert.equal(await js(`${shadow('a.ver')}.getAttribute('href')`), '/html/v/demo/1/');
// The draft started before the rewrite is restored, and still says it was written on version 1.
assert.equal(await composed(), 'half-written thought');
await js(`${shadow('#form')}.requestSubmit()`);
await until(() => /\(on v1; latest is v2\)\n {2}half-written thought/.test(cli('comments', 'demo')), 'restored draft keeps v1');

// Version 1 is still readable as it was, with a way back to the latest.
await send('Page.navigate', {url: `${origin}/html/v/demo/1/`});
const shell = sel => `document.getElementById('served-html-shell').shadowRoot.querySelector(${JSON.stringify(sel)})`;
await until(() => js(`/waits one week/.test(document.body.textContent) && !${shadow('#ver')}.hidden && ${shadow('#verText')}.textContent==='v1 of 2'`), 'old version pill');
assert.equal(await js(`${shadow('#ver')}.getAttribute('href')`), '/html/files/demo/');
await shot('8-old-version');
// The pill sits on the Comment button's row, clear of the page title, and never overlaps the button:
// where both do not fit, as with a long selection label on a small phone, it moves above it.
const dock = () => js(`(()=>{const a=${shadow('#ver')}.getBoundingClientRect(),b=${shadow('#fab')}.getBoundingClientRect();
  return {row:Math.abs(a.bottom-b.bottom)<1,clear:a.right<=b.left||a.bottom<=b.top,above:a.bottom<=b.top,low:a.top>innerHeight/2}})()`);
assert.deepEqual(await dock(), {row: true, clear: true, above: false, low: true});
await send('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 2, mobile: true});
await js(`(()=>{const p=document.querySelector('p');const r=document.createRange();r.selectNodeContents(p);const s=getSelection();s.removeAllRanges();s.addRange(r);})()`);
await until(() => js(`${shadow('#fabLabel')}.textContent==='Comment on selection'`), 'wide selection label');
assert.deepEqual(await dock(), {row: false, clear: true, above: true, low: true});
await js(`getSelection().removeAllRanges()`);
await until(() => js(`${shadow('#fabLabel')}.textContent==='Comment'`), 'selection cleared');
await send('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 2, mobile: true});
await js(`${shell('#tab')}.click()`);
await until(() => js(`${shell('#vers')}.querySelectorAll('a.v').length===2`), 'versions in the header panel');
assert.match(await js(`${shell('#vers a[aria-current]')}.textContent`), /^v1/);
// The header's Versions button opens this page's title, then its versions.
assert.equal(await js(`${shell('#ttl')}.textContent`), 'Release plan');
assert.equal(await js(`${shell('#vers a.v')}.textContent.replace(/Today .*/,'')`), 'v2Latest');
await sleep(300); await shot('9-header-versions');
await js(`${shell('#x')}.click()`);
// A comment written here is about version 1, not today's page.
await js(`${shadow('#fab')}.click()`);
await until(() => js(`!${shadow('#form')}.hidden`), 'composer on the old version');
// The open sheet covers the dock on a phone, so its pill leaves the tab order and the accessibility tree.
assert.equal(await js(`getComputedStyle(${shadow('#ver')}).visibility`), 'hidden');
await compose('This older wording was clearer.');
await js(`${shadow('#form')}.requestSubmit()`);
await until(() => /\(on v1; latest is v2\)\n {2}This older wording was clearer\./.test(cli('comments', 'demo')), 'new comment pinned to v1');
assert.ok(await js(`${shadow('#upd')}.hidden`), 'an old version never offers a reload');

// The gallery lifts a page with a reply this browser hasn't read, and keyboard order follows the screen.
const openIds = [...cli('comments', 'demo').matchAll(/#(\d+) .*\[open\]/g)].map(m => m[1]);
assert.equal(openIds.length, 2);
cli('ack', 'demo', ...openIds, '--note', 'Kept the older wording');
fs.mkdirSync(path.join(pages, 'other'));
fs.writeFileSync(path.join(pages, 'other', 'index.html'), '<title>Other page</title><p>Other</p>');
assert.equal(await js(`fetch('/html/api/comments',{method:'POST',headers:{'Content-Type':'application/json','X-Served-Html':'1','X-Served-Html-Key':localStorage.getItem('served-html-key')},body:JSON.stringify({page:'other',text:'Open question'})}).then(r=>r.status)`), 201);
cli('reply', 'demo', id, 'Late follow-up: preprod moved to Thursday.');
await send('Page.navigate', {url: `${origin}/html/`});
const activeSlugs = `[...document.querySelectorAll('#active li')].map(r=>r.dataset.slug).join()`;
await until(async () => await js(activeSlugs) === 'demo,other', 'unread reply lifted into Active');
assert.ok(await js(`!document.querySelector('li[data-slug="demo"] .st.new').hidden`));
await shot('10-gallery');
const arrowDown = async () => { for (const type of ['rawKeyDown', 'keyUp']) await send('Input.dispatchKeyEvent', {type, key: 'ArrowDown', code: 'ArrowDown', windowsVirtualKeyCode: 40}); };
await js(`document.getElementById('q').focus()`);
await arrowDown();
assert.equal(await js(`document.activeElement.closest('li').dataset.slug`), 'demo');
await arrowDown();
assert.equal(await js(`document.activeElement.closest('li').dataset.slug`), 'other');
// Back from the page after reading the reply: the restored gallery puts it back in its day.
await js(`localStorage.setItem('served-html:seen:demo','9999');dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))`);
assert.equal(await js(activeSlugs), 'other');
assert.ok(await js(`document.querySelector('li[data-slug="demo"] .st.new').hidden && !document.querySelector('li[data-slug="demo"]').closest('#active')`));
// Read on another device: this browser's own mark is older, but the reply is not new here either.
await js(`localStorage.setItem('served-html:seen:demo','1')`);
await send('Page.reload');
await until(async () => await js(activeSlugs) === 'demo,other', 'unread again by this browser\'s mark');
assert.deepEqual(await js(`fetch('/html/api/comments?page=demo').then(r=>r.json()).then(t=>fetch('/html/api/read',{method:'POST',headers:{'Content-Type':'application/json','X-Served-Html':'1','X-Served-Html-Key':localStorage.getItem('served-html-key')},
  body:JSON.stringify({page:'demo',upto:Math.max(...t.comments.filter(c=>c.author==='agent').map(c=>c.id))})})).then(r=>r.json())`), {completed: []});
await send('Page.reload');
await until(async () => await js(activeSlugs) === 'other', 'a reply read elsewhere is not new here');

// With part of the screen taken (Safari's bars, the keyboard, a zoom), the comment box stays in view.
await send('Page.navigate', {url: `${origin}/html/files/demo/`});
await until(() => js(`!!${shadow('#fab')}`), 'live page for the fit check');
await send('Emulation.setPageScaleFactor', {pageScaleFactor: 2});
await until(() => js(`visualViewport.height < innerHeight * 0.75`), 'visual viewport shrinks');
await js(`${shadow('#fab')}.click()`);
// The whole sheet fits what is visible, so nothing has to pan to reach the box.
await until(() => js(`(()=>{const r=${shadow('#sheet')}.getBoundingClientRect(),v=visualViewport;return r.height>0&&r.top>=v.offsetTop-1&&r.bottom<=v.offsetTop+v.height+1})()`), 'sheet inside the visible area');
await js(`${shadow('#close')}.click()`);
// A phone with its keyboard up leaves about 300px: Send must still be on screen, not clipped.
await send('Emulation.setPageScaleFactor', {pageScaleFactor: 2.8});
await until(() => js(`visualViewport.height < 320`), 'keyboard-sized visual viewport');
await js(`(()=>{const p=document.getElementById('target');const r=document.createRange();r.selectNodeContents(p);const s=getSelection();s.removeAllRanges();s.addRange(r)})()`);
await js(`${shadow('#fab')}.click()`);
await compose('A draft long enough to wrap onto a second line of the composer box.');
await until(() => js(`(()=>{const r=${shadow('#send')}.getBoundingClientRect(),v=visualViewport;return r.height>0&&r.top>=v.offsetTop-1&&r.bottom<=v.offsetTop+v.height+1})()`), 'Send visible on a short screen');
await sleep(300); await shot('11-short-screen');
// Scrolled up to read, the reader stays put when the viewport pans or resizes.
await js(`${shadow('#sheet')}.scrollTop=0`);
await sleep(100);
await send('Emulation.setPageScaleFactor', {pageScaleFactor: 2.7});
await sleep(400);
assert.equal(await js(`${shadow('#sheet')}.scrollTop`), 0, 'a viewport change must not undo scrolling up');
await js(`${shadow('#dropQuote')}.click()`);
await compose('');
await js(`${shadow('#close')}.click()`);
await send('Emulation.setPageScaleFactor', {pageScaleFactor: 1});

// A fresh selection moves a restored draft to the page on screen, even when the words are the same.
const pickHeading = async () => {
  await js(`document.querySelector('h1').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,composed:true}))`);
  await js(`(()=>{const r=document.createRange();r.selectNodeContents(document.querySelector('h1'));const s=getSelection();s.removeAllRanges();s.addRange(r)})()`);
};
await pickHeading();
await js(`${shadow('#fab')}.click()`);
await until(() => js(`${shadow('#quoteText')}.textContent==='“Release plan”'`), 'heading quoted');
await compose('Rename this');
fs.appendFileSync(demoFile, '<p>Appendix.</p>');
assert.match(cli('record', 'demo'), /VERSION=3/);
await send('Page.reload');
await until(() => js(`!!${shadow('#fab')}`), 'reload into v3');
await js(`${shadow('#fab')}.click()`);
await until(async () => await composed()==='Rename this', 'draft restored on v3');
await pickHeading();
await sleep(300);
await js(`${shadow('#form')}.requestSubmit()`);
await until(() => /you +\[open\]\n {2}> Release plan\n {2}Rename this/.test(cli('comments', 'demo')), 'reselected quote pinned to v3, no note');

// Open latest goes to the same file on the live page, or to the page itself once that file is gone.
fs.writeFileSync(path.join(pages, 'demo', 'notes.html'), '<title>Notes</title><p>Notes</p>');
assert.match(cli('record', 'demo'), /VERSION=4/);
await send('Page.navigate', {url: `${origin}/html/v/demo/4/notes.html`});
await until(() => js(`${shadow('#ver')}?.getAttribute('href')==='/html/files/demo/notes.html'`), 'latest link to the same file');
fs.rmSync(path.join(pages, 'demo', 'notes.html'));
assert.match(cli('record', 'demo'), /VERSION=5/);
// A tab left open notices on its next refresh.
await js(`${shadow('#fab')}.click()`);
await until(() => js(`${shadow('#verText')}.textContent==='v4 of 5' && ${shadow('#ver')}.getAttribute('href')==='/html/files/demo/'`), 'open tab relinks once the file is gone');
await js(`${shadow('#close')}.click()`);
await send('Page.reload');
await until(() => js(`!!${shadow('#ver')} && !${shadow('#ver')}.hidden`), 'old notes page');
await sleep(800);
assert.equal(await js(`${shadow('#ver')}.getAttribute('href')`), '/html/files/demo/', 'a file gone from the live page links to the page');

// Desktop layout.
await send('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
// Beside the open sheet the pill stays visible, so it still rides above a page's own bottom bar.
await js(`${shadow('#fab')}.click()`);
await js(`(()=>{const b=document.createElement('div');b.id='bar';b.style.cssText='position:fixed;left:0;right:0;bottom:0;height:84px;background:#eee';document.body.append(b);dispatchEvent(new Event('scroll'))})()`);
await until(() => js(`getComputedStyle(${shadow('#ver')}).visibility==='visible' && ${shadow('#ver')}.getBoundingClientRect().bottom<=document.getElementById('bar').getBoundingClientRect().top+1`), 'pill above a bottom bar beside the open sheet');
await js(`document.getElementById('bar').remove();${shadow('#close')}.click()`);
await sleep(300); await shot('6-desktop');

// A browser that lost its key (site data cleared) is asked to pair again, and the form stays while a code is fetched.
await js(`localStorage.removeItem('served-html-key')`);
await send('Page.navigate', {url: `${origin}/html/files/demo/`});
await until(() => js(`!!document.getElementById('served-html-comments') && !!${shadow('#fab')}`), 'comment button again');
await js(`${shadow('#fab')}.click()`);
await until(() => js(`!!${shadow('#pairBox form')}`), 'pair form after the key is gone');
await js(`${shadow('#code')}.value='ABCD'`);
await sleep(8000);  // past the next poll
assert.equal(await js(`${shadow('#code')}&&${shadow('#code')}.value`), 'ABCD', 'the pair form is left alone');
// Where the page may not store anything, the code is not spent.
const again = cli('pair').match(/CODE=(\S+)/)[1];
const pair = () => js(`(()=>{const f=${shadow('#pairBox form')};const [c,n]=f.querySelectorAll('input');c.value=${JSON.stringify(again)};n.value='E2E again';f.requestSubmit();})()`);
await js(`window.kept=Storage.prototype.setItem;Storage.prototype.setItem=()=>{throw new Error('blocked')}`);
await pair();
await until(() => js(`/blocks storage/.test(${shadow('#pairBox .err')}.textContent)`), 'storage problem named');
await js(`Storage.prototype.setItem=window.kept`);
await pair();
await until(() => js(`!${shadow('#form')}.hidden`), 'composer after pairing again');
ws.close();
console.log('E2E OK — screenshots in ' + shots);
process.exit(0);
