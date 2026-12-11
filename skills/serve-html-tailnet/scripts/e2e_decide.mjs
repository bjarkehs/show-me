// End-to-end check of a DECIDE page sending its answers through the comments thread, in headless Chrome.
// Usage: node e2e_decide.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, here, sleep, until} from './e2e_harness.mjs';

const {pages, state, origin, shots, cli, ws, send, js, shadow, shot} = await rig(process.argv[2]);
const template = fs.readFileSync(path.join(here, '..', '..', 'show-me', 'templates', 'decide.html'), 'utf8');
const folder = path.join(pages, 'decide'), file = path.join(folder, 'index.html');
fs.mkdirSync(folder);
fs.writeFileSync(file, template);
assert.match(cli('record', 'decide'), /VERSION=1/);

// Focus and blur events fire as on a phone, though headless Chrome has no focused window.
await send('Emulation.setFocusEmulationEnabled', {enabled: true});
// A phone: touch, so opening the sheet never raises a keyboard on its own.
await send('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 5});
// A 24-hour clock, so the status reads the same on every machine that runs this.
await send('Emulation.setLocaleOverride', {locale: 'en-GB'});
const q = sel => JSON.stringify(sel);
const tap = sel => js(`document.querySelector(${q(sel)}).click()`);
const show = sel => js(`document.querySelector(${q(sel)}).scrollIntoView({block:'center'})`);
const bar = () => js(`(()=>{const b=document.getElementById('send');return (b.hidden?'-':b.textContent+(b.disabled?' (off)':''))+' | '+document.getElementById('sent').textContent})()`);
let lastBar = '';
const barIs = (want, label) => until(async () => { const got = lastBar = await bar(); return want instanceof RegExp ? want.test(got) : got === want; }, label, 15000)
  .catch(() => { throw new Error(`${label}: bar shows "${lastBar}", wanted ${want}`); });
// The sheet polls slowly while closed; coming back to the tab refreshes at once.
const poke = () => js(`document.dispatchEvent(new Event('visibilitychange'))`);
const sheetOpen = () => js(`document.getElementById('served-html-comments').hasAttribute('open')`);
// Sent answers with no agent waiting on the page: the bar says so, on one line.
const SENT = /^Sent \(off\) \| Sent \d\d:\d\d, no agent waiting$/;
const ids = out => [...out.matchAll(/^#(\d+) /gm)].map(m => Number(m[1]));
// Pictures show the page at rest, without a focus ring left from the last step.
const still = () => js(`(()=>{const r=document.getElementById('served-html-comments')?.shadowRoot;r?.activeElement?.blur();document.activeElement?.blur()})()`);

// Opened as a file there is nowhere to send to: Copy response is the one action, as before.
await send('Page.navigate', {url: 'file://' + file});
await until(() => js(`document.readyState==='complete' && /0 of 3 answered/.test(document.getElementById('progress').textContent)`), 'file page');
await sleep(300);
assert.equal(await bar(), '- | ');
assert.equal(await js(`document.getElementById('copy').className+':'+document.getElementById('copy').textContent`), 'primary:Copy response');
assert.equal(await js(`document.querySelectorAll('details.comment, textarea[data-comment]').length`), 0, 'no per-statement comment boxes');

// Served, but this browser is not paired yet.
await send('Page.navigate', {url: `${origin}/html/files/decide/`});
await barIs('Pair to send | ', 'unpaired');
assert.equal(await js(`document.getElementById('copy').textContent`), 'Copy');
// Answers and extra info typed before pairing must survive it.
await tap('input[name="limit"][value="500"]');
await tap('.ask[data-ask="retry"] .tools button:last-child');
assert.ok(await js(`document.activeElement===document.querySelector('.ask[data-ask="retry"] textarea')`), 'Add extra info focuses its box');
await js(`(()=>{const t=document.querySelector('.ask[data-ask="retry"] textarea');t.value='Only on network errors.\\nNever on a 4xx.';t.dispatchEvent(new Event('input'))})()`);
assert.match(await js(`document.getElementById('response').textContent`),
  /2\. \[3\] Should a failed send retry on its own\?\n {3}→ .*\n {3}> Only on network errors\.\n {3}> Never on a 4xx\.\n/, 'extra info is copied under its decision');
await show('.ask[data-ask="limit"]'); await sleep(200); await still();
await shot('1-pair-to-send', {dark: true});
await js(`document.activeElement.blur()`);
await show('.ask[data-ask="retry"]'); await sleep(200); await still();
await shot('2-extra-info', {dark: true});
// An empty box folds back into its button.
await tap('.ask[data-ask="keep"] .tools button:last-child');
await js(`document.querySelector('.ask[data-ask="keep"] textarea').blur()`);
assert.ok(await js(`document.querySelector('.ask[data-ask="keep"] .extra').hidden && !document.querySelector('.ask[data-ask="keep"] .tools button:last-child').hidden`));

await tap('#send');
await until(async () => await sheetOpen() && await js(`!!${shadow('#pairBox form')}`), 'pair form from the bar');
assert.ok(await js(`document.getElementById('served-html-comments').shadowRoot.activeElement===${shadow('#pairBox input')}`), 'the code field has focus');
const code = cli('pair').match(/CODE=(\S+)/)[1];
await js(`(()=>{const f=${shadow('#pairBox form')};const [c,n]=f.querySelectorAll('input');c.value=${q(code)};n.value='E2E phone';f.requestSubmit();})()`);
await until(async () => !await sheetOpen(), 'paired from the bar, back on the page');
await barIs('Send | ', 'paired');
assert.ok(await js(`document.activeElement===document.getElementById('send')`), 'focus returns to Send');
assert.ok(await js(`document.querySelector('input[name="limit"][value="500"]').checked`), 'the answer survived pairing');
assert.equal(await js(`document.querySelector('.ask[data-ask="retry"] textarea').value`), 'Only on network errors.\nNever on a 4xx.');
await show('.ask[data-ask="limit"]'); await sleep(200); await still();
await shot('3-send', {dark: true});

// Send: one comment carrying the Markdown and the answers as data.
await tap('#send');
await barIs(SENT, 'sent');
// While an agent waits on the page, the bar drops the warning.
const waiter = spawn('python3', [path.join(here, 'served_html_cli.py'), '--state', state, 'wait', 'decide', '--after', '999999', '--timeout', '60s'],
  {env: {...process.env, SERVED_HTML_ROOT: pages, SERVED_HTML_AGENT: 'claude:e2e-session'}, stdio: 'ignore'});
await until(async () => { await poke(); return /^Sent \(off\) \| Sent \d\d:\d\d$/.test(await bar()); }, 'an agent is waiting', 15000);
waiter.kill();
const waited = cli('wait', 'decide', '--timeout', '5s');
const first = ids(waited)[0];
// A wait hands the answers over; the agent reading them is the next mark.
await poke();
await barIs('Sent (off) | Delivered to Claude', 'delivered');
assert.equal(await js(`!!document.querySelector('#sent svg')`), true, 'the bar carries the marks');
assert.match(waited, new RegExp(`#${first} .* you {2}\\[answers\\] \\[open\\]`));
assert.match(waited, /→ \*\*500\*\* {2}✎ \(was: 50\)/);
assert.match(waited, /\n {5}> Only on network errors\.\n {5}> Never on a 4xx\.\n/);
let rows = JSON.parse(cli('comments', 'decide', '--json'));
await poke();
await barIs('Sent (off) | Read by Claude', 'read');
assert.deepEqual(rows.map(r => r.id), [first]);
assert.deepEqual(rows[0].data.answers.limit, {value: '500', how: 'changed', q: 'How many scheduled messages per user?', label: '500'});
assert.deepEqual([rows[0].data.answers.retry.how, rows[0].data.answers.retry.note], ['none', 'Only on network errors.\nNever on a 4xx.']);
assert.equal(rows[0].version, 1);
assert.match(rows[0].text, /^# Re: Scheduled Send in PostBox\n_page: scheduled-send · v1 · response [0-9a-f]{6}_/);
await still(); await shot('4-sent', {dark: true});

// The agent replies: the bar says so, and opens the sheet, where the answers are a card.
cli('reply', 'decide', String(first), 'Is 500 with the index on (user_id, status) right? Building that.');
await poke();
await barIs('Sent (off) | Claude replied', 'reply');
await js(`document.querySelector('#sent a').click()`);
// Reading the reply there completes the set.
await until(() => js(`${shadow('.c h3')}?.textContent==='Your answers' && ${shadow('.c .rcpt')}.textContent==='Done'`), 'answers card, complete once read');
const items = await js(`[...${shadow('.ans')}.querySelectorAll('li')].map(li=>[...li.children].map(e=>e.textContent))`);
assert.deepEqual(items[0], ['How many scheduled messages per user?', '500changed']);
assert.deepEqual(items[1], ['Should a failed send retry on its own?', 'Yes, 3 times, 5 minutes apartproposed · not answered', 'Only on network errors.\nNever on a 4xx.']);
await sleep(300); await still(); await shot('5-sheet-answers', {dark: true});
await js(`${shadow('#close')}.click()`);

await barIs('Sent (off) | Done', 'read on the page');
let out;
out = cli('comments', 'decide', '--all');
assert.match(out, new RegExp(`#${first} .* you {2}\\[answers\\] \\[handled\\]\\n`));
assert.match(out, /complete: the user read the reply/);

// Changing an answer after sending is a fact the bar states. The answered set is history, so the
// next send is a new set, and sending again replaces it while it is open.
await tap('input[name="limit"][value="50"]');
await barIs('Send again | Unsent changes', 'edited after sending');
await tap('#send');
await barIs(SENT, 'sent again');
const replaced = ids(cli('comments', 'decide'))[0];
assert.ok(replaced > first);
await tap('input[name="limit"][value="none"]');
await tap('#send');
await barIs(SENT, 'sent while open');
out = cli('comments', 'decide');
const second = ids(out)[0];
assert.deepEqual(ids(out), [second], 'only the newest set is open');
assert.match(cli('comments', 'decide', '--all'), new RegExp(`#${replaced} .* you {2}\\[answers, replaced by #${second}\\]\\n`));
await js(`document.querySelector('#sent a').click()`);
await until(() => js(`[...${shadow('#list')}.querySelectorAll('.chip,.rcpt')].map(c=>c.textContent).join()==='Done,Replaced,Read by Claude'`), 'replaced card');
assert.ok(await js(`!!${shadow('.c.replaced')}`));
// The replaced set is folded, so the open one is what the sheet shows.
assert.equal(await js(`${shadow('.c.replaced .ans')}.children.length+':'+${shadow('.c.replaced .more')}.textContent`), '0:Show answers');
await js(`${shadow('#list')}.scrollTop=0`);
await sleep(300); await still(); await shot('6-replaced', {dark: true});
await js(`${shadow('#close')}.click()`);

// Answers sent from another tab or device replace these too, and this tab says so.
const stamp = await js(`document.querySelector('script[src$="/_comments.js"]').dataset.revision`);
const elsewhere = await js(`fetch('/html/api/comments',{method:'POST',headers:{'Content-Type':'application/json','X-Served-Html':'1','X-Served-Html-Key':localStorage.getItem('served-html-key')},
  body:JSON.stringify({page:'decide',path:'index.html',text:'# Re: from the laptop',response:'abcdef',seen:${q(stamp)},
  answers:{limit:{value:'50',how:'confirmed'}}})}).then(r=>r.json())`);
const third = elsewhere.comment.id;
await poke();
await barIs('Send again | Replaced by your later answers', 'replaced from elsewhere');
// Only the newest set can be acked; the refusal names it.
assert.throws(() => cli('ack', 'decide', String(second), '--note', 'x'), e => new RegExp(`#${second} was replaced by newer answers #${third}`).test(e.stderr));
await tap('#send');
await barIs(SENT, 'sent once more');
const fourth = ids(cli('comments', 'decide'))[0];
assert.ok(fourth > third);
cli('ack', 'decide', String(fourth), '--note', 'Built as v2');
await poke();
await barIs('Sent (off) | Done: Built as v2', 'handled');
assert.equal(await js(`document.getElementById('sent').className`), 'sent ok');
await show('.ask[data-ask="limit"]'); await sleep(200); await still();
await shot('7-handled', {dark: true});
// However long the agent's note, the bar keeps it to one line; the sheet has it in full.
cli('ack', 'decide', String(fourth), '--note', 'Built as v2 '.repeat(30));
await poke();
await barIs(/^Sent \(off\) \| Done: Built as v2 Built as v2/, 'long note');
assert.ok(await js(`(()=>{const l=document.getElementById('sent'),h=parseFloat(getComputedStyle(l).lineHeight);return l.getBoundingClientRect().height<h*1.5&&l.scrollWidth>l.clientWidth})()`), 'one truncated line');
await shot('7-long-note');

// A send whose response is lost is retried as the same submission: it reaches the agent once.
await tap('input[name="limit"][value="50"]');
await js(`(()=>{const real=window.fetch;window.fetch=async(...a)=>{const r=await real(...a);if(a[1]&&a[1].method==='POST'){window.fetch=real;throw new TypeError('Load failed')}return r}})()`);
await tap('#send');
await barIs('Retry | Not confirmed. Retry to check.', 'lost response');
const delivered = ids(cli('comments', 'decide'));
assert.equal(delivered.length, 1, 'the server kept the first attempt');
// Another submission in between (another tab, say) never takes over the lost one's retry.
const other = await js(`served.send({text:'# Re: from another tab',response:'abcdef',answers:{limit:{value:'500',how:'changed'}}}).then(c=>c.id)`);
assert.deepEqual(ids(cli('comments', 'decide')), [other]);
await tap('#send');
await barIs('Send again | Replaced by your later answers', 'retried');
assert.deepEqual(ids(cli('comments', 'decide')), [other], 'the retry found the saved one and posted nothing new');
await tap('#send');
await barIs(SENT, 'sent on purpose again');
const resent = ids(cli('comments', 'decide'));
assert.ok(resent[0] > other, 'sending again after a delivery is a new submission');
cli('ack', 'decide', String(resent[0]), '--note', 'Kept 50');

// Copy stays as the fallback.
await tap('#copy');
await until(() => js(`!document.getElementById('copy-note').hidden`), 'copy note');

// The agent rewrites the page while this tab is open: a send from it is refused, and the reload
// keeps the answers to every question that did not change.
const responseId = () => js(`document.getElementById('response').textContent.match(/response ([0-9a-f]{6})/)[1]`);
const draftId = await responseId();
const rewrite = (page, seconds) => { fs.writeFileSync(file, page); const t = new Date(Date.now() + seconds * 1000); fs.utimesSync(file, t, t); };
await tap('input[name="keep"][value="forever"]');
await barIs('Send again | Unsent changes', 'edited before the rewrite');
// Reworded around the questions (a statement's headline too, as when answering a comment on it),
// and one option re-wrapped so it reads the same: nothing is cleared.
const reworded = template.replace('Three questions.', 'Three questions, reworded.')
  .replace('A user can hold 50 scheduled messages at most.', 'Each user can hold 50 scheduled messages at most.')
  .replace('Needs an index on (user_id, status) first.', 'Needs an index on (user_id,\n          status) first.');
rewrite(reworded, 2);
await tap('#send');
await barIs('Reload | Page changed. Reload to send.', 'stale tab refused');
assert.deepEqual(ids(cli('comments', 'decide')), [], 'nothing new reached the agent');
await tap('#send');
await until(() => js(`/reworded/.test(document.body.textContent)`), 'reloaded');
await barIs('Send again | Unsent changes', 'a rewrite that keeps every question keeps every answer');
assert.match(await js(`document.getElementById('progress').textContent`), /^2 of 3 answered/);
assert.ok(await js(`document.querySelector('input[name="keep"][value="forever"]').checked && document.querySelector('input[name="limit"][value="50"]').checked`));

// Changing what one option leads to clears that answer and its extra info, and the bar says so once.
await tap('.ask[data-ask="keep"] .tools button:last-child');
await js(`(()=>{const t=document.querySelector('.ask[data-ask="keep"] textarea');t.value='Archive them first.';t.dispatchEvent(new Event('input'))})()`);
rewrite(reworded.replace('Sub-statement 3.1 goes.', 'Sub-statement 3.1 goes; rows are archived.'), 4);
await send('Page.reload');
// What was sent answered the old question, so Send is live even though the picks match it.
await barIs('Send again | Page updated: 1 kept, 1 to answer again', 'one answer cleared');
assert.match(await js(`document.getElementById('progress').textContent`), /^1 of 3 answered/);
assert.ok(await js(`document.querySelector('input[name="limit"][value="50"]').checked && ![...document.querySelectorAll('input[name="keep"]')].some(r=>r.checked)`));
assert.equal(await js(`document.querySelector('.ask[data-ask="keep"] textarea').value`), '', 'its extra info went with it');
assert.equal(await js(`document.querySelector('.ask[data-ask="retry"] textarea').value`), 'Only on network errors.\nNever on a 4xx.');
assert.equal(await responseId(), draftId, 'the response id survives rewrites');
await show('.ask[data-ask="keep"]'); await sleep(200); await still();
await shot('8-page-updated', {dark: true});
await tap('input[name="keep"][value="30"]');
await barIs('Send again | Unsent changes', 'the notice gives way once the reader acts');

ws.close();
console.log('E2E OK — screenshots in ' + shots);
process.exit(0);
