// End-to-end check of show-me's motion template in headless Chrome: exhibits play once by themselves when
// reached (a wide drawing that slides on a phone too), Reduce Motion keeps everything still, also when it is
// switched on mid-play, and views, states and builds work with lines drawn in the drawing sheet's style.
// Usage: node e2e_motion.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, here, sleep, until} from './e2e_harness.mjs';

const {pages, origin, ws, send, js, shot} = await rig(process.argv[2]);
const template = fs.readFileSync(path.join(here, '..', '..', 'show-me', 'templates', 'motion.html'), 'utf8');
const put = (name, html) => { fs.mkdirSync(path.join(pages, name)); fs.writeFileSync(path.join(pages, name, 'index.html'), html); };
put('motion', template);
// The same page drawn the way the docs now say: views and states lines as drawing-sheet lines (path.w), and a
// building piece placed with its own transform.
const views = template.indexOf('class="mx views"');
const drawn = template.slice(0, views) + template.slice(views).replace(/<path class="wire( dash)?"/g, '<path class="w$1"');
assert.notEqual(drawn, template);
// The browser picture (piece 1) has no route, so it is one the build slides into place.
assert.equal(template.split('<g data-beat="1">').length, 2);
put('drawn', drawn.replace('<g data-beat="1">', '<g data-beat="1" id="placed" transform="translate(30 12)">'));

const errors = [];
ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text); });
const q = sel => JSON.stringify(sel);
const open = async name => { await send('Page.navigate', {url: `${origin}/html/files/${name}/`}); await until(() => js(`document.readyState==='complete'`), name); await sleep(300); };
const center = sel => js(`document.querySelector(${q(sel)}).scrollIntoView({block:'center'})`);
const playing = () => js(`[...document.querySelectorAll('.mx.playing')].map(m=>m.classList[1])`);
const motion = value => send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value}]});
const desktop = () => send('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
const phone = () => send('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 2, mobile: true});

// Desktop: the first exhibit plays once by itself when reached.
await desktop(); await motion('no-preference');
await open('motion');
await center('.mx.stepper');
await until(async () => (await playing()).includes('stepper'), 'stepper plays by itself', 8000);
await shot('1-stepper-playing');
// Reduce Motion switched on mid-play stops a timeline exhibit too and leaves the plain, whole drawing.
await motion('reduce');
await until(async () => (await playing()).length === 0, 'Reduce Motion stops the stepper', 2000);
assert.equal(await js(`document.querySelector('.mx.stepper svg').getAnimations({subtree:true}).length`), 0, 'no animation left');
await motion('no-preference');

// Drawing-sheet lines: a state change moves the token along its line, and views find their routes.
await open('drawn');
await center('.mx.states');
const token = () => js(`getComputedStyle(document.querySelector('.mx.states .token')).transform`);
const before = await token();
await js(`document.querySelector('.mx.states [data-go="ch"]').click()`);
await until(async () => (await token()) !== before, 'token moves to the new state');
await center('.mx.views');
await until(() => js(`!!document.querySelector('.mx.views svg .dot')`), 'views send dots along drawing-sheet lines', 5000);

// A building piece placed with transform="translate(…)" keeps its place while the map builds.
await center('.mx.builds');
const piece = `document.getElementById('placed')`;
const at = () => js(`(()=>{const r=${piece}.getBoundingClientRect();return [r.x,r.y]})()`);
const rest = await at();
await js(`(()=>{const b=document.querySelector('.mx.builds .dock input[type=range]');b.value=b.max;b.dispatchEvent(new Event('input'))})()`);
const built = await at();
assert.ok(Math.abs(built[0] - rest[0]) < 2 && Math.abs(built[1] - rest[1]) < 2, `piece kept its place: at rest ${rest}, built ${built}`);

// Phone: the wide drive drawing slides in its own box and still plays by itself when reached.
await phone();
await open('motion');
assert.ok(await js(`(()=>{const s=document.querySelector('.mx.drive .swipe');return s.scrollWidth>s.clientWidth+1})()`), 'drive slides on a phone');
await center('.mx.drive .swipe');
await until(async () => (await playing()).includes('drive'), 'wide drive plays by itself on a phone', 10000);
await shot('2-drive-playing-phone');
// Reduce Motion switched on mid-play stops it.
await motion('reduce');
await until(async () => (await playing()).length === 0, 'Reduce Motion mid-play stops it', 2000);

// Reduce Motion from the start: nothing plays by itself, wherever the reader goes.
await open('motion');
for (const kind of ['stepper', 'builds', 'drive']) {
  await center(`.mx.${kind}`);
  await sleep(1500);
  assert.deepEqual(await playing(), [], `${kind} stays still under Reduce Motion`);
}
// Play under Reduce Motion shows each step's result; Back then lands on a result too, with its words shown.
await center('.mx.stepper');
await js(`document.querySelector('.mx.stepper .dock [aria-label="Next step"]').click()`);
await js(`document.querySelector('.mx.stepper .dock [aria-label="Next step"]').click()`);
await js(`document.querySelector('.mx.stepper .dock [aria-label="Back one step"]').click()`);
await sleep(100);
assert.match(await js(`document.querySelector('.mx.stepper .dock .cap').textContent`), /^1 of /);
assert.equal(await js(`getComputedStyle(document.querySelector('.mx.stepper g.st[data-step="1"] text')).opacity`), '1',
  'step 1 words shown after Back under Reduce Motion');
await shot('3-reduce-motion');

assert.deepEqual(errors, [], 'no script errors');
console.log('E2E OK — autoplay on desktop and for a sliding drawing on a phone, Reduce Motion at load and mid-play, ' +
  'drawing-sheet lines in views and states, placed pieces keep their place; screenshots in', process.argv[2] || '(temp)');
process.exit(0);
