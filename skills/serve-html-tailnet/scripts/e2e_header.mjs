// End-to-end check of the header every served page gets: the way home, the title with its list of
// sections, the section row or left list, the Versions button, and pages that pin their own bars.
// Usage: node e2e_header.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, origin, shots, cli, send, js, shot} = await rig(process.argv[2]);
const page = (slug, title, body, head = '') => {
  fs.mkdirSync(path.join(pages, slug), {recursive: true});
  fs.writeFileSync(path.join(pages, slug, 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${title}</title>${head}
<body style="font:17px/1.6 system-ui;margin:0 auto;padding:0 20px;max-width:640px"><h1>${title}</h1>${body}</body>`);
  cli('record', slug);
};
const filler = n => '<p>Filler paragraph about nothing in particular, long enough to wrap.</p>'.repeat(n);
const section = (h, n = 12) => `<h2>${h}</h2>${filler(n)}`;
page('report', 'Release report', section('Purpose') + '<h3>Scope</h3>' + filler(6) + section('Findings') + '<h3>First finding</h3>' + filler(6)
  + '<h2 data-toc="Risks">What could still go wrong before the release</h2>' + filler(12) + section('Next steps', 20));
page('plain', 'Plain note', '<p>One paragraph and nothing else.</p>');
page('ownnav', 'Own section bar', `<nav style="position:sticky;top:0;background:#eee;display:flex;gap:12px;padding:8px">
<a href="#a">A</a><a href="#b">B</a><a href="#c">C</a></nav>` + section('<span id="a">Alpha</span>') + section('<span id="b">Beta</span>') + section('<span id="c">Gamma</span>'));
page('fixedtop', 'Fixed top bar', `<div id="pin" style="position:fixed;top:0;left:0;right:0;height:40px;background:#fde68a">Pinned status</div>
<div id="below" style="position:fixed;top:300px;left:0">Lower pin</div>` + section('One') + section('Two'));
page('late', 'Drawn later', '<p>Sections arrive after load.</p><script>setTimeout(()=>{document.body.insertAdjacentHTML("beforeend",'
  + JSON.stringify(section('Early', 4) + section('Later', 4)) + ')},600)</script>');

page('toggle', 'Bar that pins on scroll', `<style>#hd{background:#ddd;padding:8px}#hd.pin{position:fixed;top:0;left:0;right:0}</style><div id="hd">Toolbar</div>` + section('One') + section('Two'));
page('app', 'App layout', `<style>html,body{height:100%;margin:0;overflow:hidden}body{display:flex;flex-direction:column;max-width:none!important;padding:0!important}
main{flex:1;overflow:auto}footer{height:50px;background:#cde}</style><main>${section('Inside')}${section('Scroller')}</main><footer id="foot">Footer bar</footer>`);
page('framed', 'Frame holder', '<iframe id="fr" src="/html/files/plain/" style="width:100%;height:300px"></iframe>');
page('h3only', 'Only small headings', '<h3>First</h3>' + filler(4) + '<h3>Second</h3>' + filler(4) + '<h3>Third</h3>' + filler(4));
page('darkpage', 'Dark page', section('Night') + section('Day'), '<style>html,body{background:#111;color:#eee}</style>');
page('anim', 'Animated box', '<div id="spin" style="width:40px;height:40px;background:#f80"></div>' + section('Still') + section('Calm')
  + '<script>let a=0;(function f(){document.getElementById("spin").style.transform="rotate("+(a+=3)+"deg)";requestAnimationFrame(f)})()</script>');

const R = `document.getElementById('served-html-shell').shadowRoot`;
const q = sel => `${R}.querySelector(${JSON.stringify(sel)})`;
const open = async slug => {
  await send('Page.navigate', {url: `${origin}/html/files/${slug}/`});
  await until(() => js(`document.readyState==='complete'&&!!${R}&&${R}.getElementById('bar').getBoundingClientRect().height>0`), slug);
  await sleep(300);
};
const headerHeight = () => js(`Math.round(${q('#bar')}.getBoundingClientRect().height)`);
const tap = async expr => {
  const box = await js(`(()=>{const r=(${expr}).getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
  for (const type of ['mousePressed', 'mouseReleased'])
    await send('Input.dispatchMouseEvent', {type, x: box.x, y: box.y, button: 'left', clickCount: 1});
};
const current = () => js(`[...${R}.querySelectorAll('#toc a[aria-current],#rail a[aria-current]')].map(a=>a.textContent)`);
// Opens a panel and records every frame until it settles: the page must not scroll in any direction, nor the
// panel's dialog, and the panel only slides one way. Safari pans the whole page when either moves.
const opening = (button, dialog, panel, root = R) => js(`new Promise(done=>{const R=${root},d=R.querySelector('${dialog}'),p=R.querySelector('${panel}'),f=[];
  (function frame(){const b=p.getBoundingClientRect();f.push({x:scrollX,y:Math.round(scrollY),vx:Math.round(visualViewport.offsetLeft),dx:d.scrollLeft,dy:d.scrollTop,left:Math.round(b.left),top:Math.round(b.top)});
    f.length<45?requestAnimationFrame(frame):done(f)})();R.querySelector('${button}').click()})`);
const steady = (frames, what) => {
  const moved = frames.filter(f => f.x || f.vx || f.dx || f.dy || f.y !== frames[0].y);
  assert.deepEqual(moved, [], `${what}: the page and the panel's frame stay put while it opens`);
  const shown = frames.slice(2);
  for (const k of ['left', 'top']) assert.ok(shown.every((f, i) => !i || Math.abs(f[k] - shown[i - 1][k]) < 1 || Math.sign(f[k] - shown[i - 1][k]) === Math.sign(shown.at(-1)[k] - shown[0][k])), `${what}: slides one way only (${k})`);
};

// A phone: home, title and a row of the page's h2 sections; the page moves down by the header's height.
await open('report');
const top = await js(`(()=>{const r=${R};return {back:r.getElementById('back').getAttribute('href'),backText:r.getElementById('back').textContent,
  title:r.querySelector('#title span').textContent,menu:r.getElementById('title').getAttribute('aria-haspopup'),
  tabs:[...r.querySelectorAll('#toc a:not(.l3)')].map(a=>a.textContent),toc:!r.getElementById('toc').hidden,rail:!r.getElementById('rail').hidden,
  versions:!r.getElementById('tab').hidden,chip:!!r.getElementById('ret'),pad:parseFloat(getComputedStyle(document.documentElement).paddingTop),
  h1:document.querySelector('h1').getBoundingClientRect().top}})()`);
const H = await headerHeight();
assert.equal(top.back, '/html/');
assert.equal(top.backText, 'Home');
assert.equal(top.title, 'Release report');
assert.equal(top.menu, 'dialog');
assert.deepEqual(top.tabs, ['Purpose', 'Findings', 'Risks', 'Next steps'], 'h2s make the row; data-toc names one');
assert.ok(top.toc && !top.rail, 'a phone gets the row');
assert.equal(top.versions, false, 'one version: no Versions button');
assert.equal(top.chip, false, 'no back chip');
assert.ok(H >= 80 && H <= 100, `header with its row is ${H}px`);
assert.equal(top.pad, H, 'the page moves down by the header');
assert.ok(top.h1 >= H, 'the title is not under the header');
assert.deepEqual(await current(), ['Purpose']);
await shot('1-phone-header', {dark: true});

// Tapping a section jumps so its heading sits just under the header, marks it, and is a step back in history.
const before = await js('history.length');
await tap(`[...${R}.querySelectorAll('#toc a')].find(a=>a.textContent==='Risks')`);
await until(() => js(`Math.abs(document.querySelectorAll('h2')[2].getBoundingClientRect().top-${H}-12)<3`), 'jumped to Risks');
await sleep(1000);
assert.deepEqual(await current(), ['Risks']);
assert.equal(await js('history.length'), before + 1, 'a jump is a history step');
assert.ok(await js(`(()=>{const a=${q('#toc a[aria-current]')},i=${q('#ink')},t=a.getBoundingClientRect(),k=i.getBoundingClientRect();return k.left>=t.left&&k.right<=t.right&&getComputedStyle(i).opacity==='1'})()`), 'the line sits under the current tab');
await shot('2-after-jump');
await js('history.back()');
await until(() => js('scrollY<50'), 'back returns to where you were');

// Reading down moves the mark without a tap.
await js(`scrollTo(0,document.querySelectorAll('h2')[1].getBoundingClientRect().top+scrollY-${H}-5)`);
await until(async () => (await current())[0] === 'Findings', 'spy follows reading');
await js('scrollTo(0,document.documentElement.scrollHeight)');
await until(async () => (await current())[0] === 'Next steps', 'last section at the end');

// The title opens every section and sub-section, the current one marked; picking one closes it.
await js('scrollTo(0,0)'); await sleep(300);
await js(`${q('#title')}.click()`);
await until(() => js(`${q('#out')}.open`), 'outline open');
assert.deepEqual(await js(`[...${R}.querySelectorAll('#opanel a')].map(a=>a.className+':'+a.textContent)`),
  ['l2:Purpose', 'l3:Scope', 'l2:Findings', 'l3:First finding', 'l2:Risks', 'l2:Next steps']);
assert.equal(await js(`${q('#title')}.getAttribute('aria-expanded')`), 'true');
await shot('3-outline', {dark: true});
await tap(`[...${R}.querySelectorAll('#opanel a')].find(a=>a.textContent==='First finding')`);
await until(() => js(`!${q('#out')}.open`), 'outline closed');
await until(() => js(`Math.abs([...document.querySelectorAll('h3')][1].getBoundingClientRect().top-${H}-12)<3`), 'jumped to the sub-section');
assert.equal(await js(`${R}.activeElement?.id`), 'title', 'focus goes back to the title');

// A page without sections: just the header line, and the title is not a button to nowhere.
await open('plain');
assert.deepEqual(await js(`({toc:${q('#toc')}.hidden,menu:${q('#title')}.hasAttribute('aria-haspopup')})`), {toc: true, menu: false});
assert.ok(await headerHeight() <= 52, 'no empty row');
await js(`${q('#title')}.click()`); await sleep(200);
assert.equal(await js(`${q('#out')}.open`), false);
await shot('4-no-sections');

// A page that pins its own section bar keeps it, just under the header, and gets no second row.
await open('ownnav');
const own = await js(`(()=>{const n=document.querySelector('nav');return {top:n.style.top,toc:${q('#toc')}.hidden,menu:${q('#title')}.getAttribute('aria-haspopup')}})()`);
const H2 = await headerHeight();
assert.deepEqual(own, {top: H2 + 'px', toc: true, menu: 'dialog'});
await js('scrollTo(0,900)'); await sleep(300);
assert.ok(await js(`Math.abs(document.querySelector('nav').getBoundingClientRect().top-${H2})<1`), 'its bar sticks below the header');
await shot('5-own-bar');

// A bar fixed to the very top moves below the header; one pinned lower down is left alone.
await open('fixedtop');
const pins = await js(`({pin:document.getElementById('pin').getBoundingClientRect().top,below:document.getElementById('below').getBoundingClientRect().top})`);
assert.equal(pins.pin, await headerHeight());
assert.equal(pins.below, 300);

// A bar the page pins only after some scrolling sits under the header each time, never further down.
await open('toggle');
const hT = await headerHeight();
const pinTop = async on => { await js(`document.getElementById('hd').classList.toggle('pin',${on})`); await sleep(700);
  return js(`({top:document.getElementById('hd').getBoundingClientRect().top,inline:document.getElementById('hd').style.top})`); };
assert.equal((await pinTop(true)).top, hT);
assert.equal((await pinTop(false)).inline, '', 'the page gets its own top back');
assert.equal((await pinTop(true)).top, hT, 'pinning again does not creep down');

// A page that fills the window and scrolls inside keeps its bottom bar on screen.
await open('app');
assert.ok(await js(`document.getElementById('foot').getBoundingClientRect().bottom<=innerHeight+0.5`), 'footer on screen');
assert.ok(await js(`document.querySelector('main').getBoundingClientRect().top>=${await headerHeight()}-0.5`), 'content starts under the header');
await shot('8-app-layout');

// A served page inside another page's frame is part of that page: no header of its own.
await open('framed');
await until(() => js(`document.getElementById('fr').contentDocument?.readyState==='complete'`), 'frame loaded');
await sleep(500);
assert.equal(await js(`!!document.getElementById('fr').contentDocument.getElementById('served-html-shell')`), false);

// Without h2s, h3s make the sections.
await open('h3only');
assert.deepEqual(await js(`[...${R}.querySelectorAll('#toc a')].map(a=>a.textContent)`), ['First', 'Second', 'Third']);

// The header takes its look from the page: light on a plain page even when the phone is dark, dark on a dark page.
await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: 'dark'}]});
await open('plain');
assert.equal(await js(`document.getElementById('served-html-shell').dataset.scheme`), 'light');
await open('darkpage');
assert.equal(await js(`document.getElementById('served-html-shell').dataset.scheme`), 'dark');
await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: 'light'}]});
await open('darkpage');
assert.equal(await js(`document.getElementById('served-html-shell').dataset.scheme`), 'dark');

// An animation restyling one box every frame does not make the header look the page over again.
await open('anim');
await js(`(()=>{window.__looks=0;const s=document.getElementById('served-html-shell');new MutationObserver(()=>window.__looks++).observe(s,{attributes:true,attributeFilter:['data-scheme','style']})})()`);
await sleep(2000);
assert.equal(await js('window.__looks'), 0, 'no rebuilds while the box spins');

// Sections drawn after load still make the row.
await open('late');
await until(() => js(`[...${R}.querySelectorAll('#toc a')].map(a=>a.textContent).join()==='Early,Later'`), 'late sections');

// Two saved versions: the Versions button shows which one you are on and opens the list.
fs.appendFileSync(path.join(pages, 'report', 'index.html'), '<p>An added line.</p>');
cli('record', 'report', '--label', 'Added a line');
await open('report');
await until(() => js(`!${q('#tab')}.hidden`), 'Versions button');
assert.equal(await js(`${q('#vn')}.textContent`), 'v2');
await js('scrollTo(0,document.documentElement.scrollHeight/2)'); await sleep(300);
steady(await opening('#tab', '#d', '#panel'), 'Versions');
await until(() => js(`${R}.querySelectorAll('#vers a.v').length===2`), 'versions listed');
assert.equal(await js(`${q('#wc')}.hidden`), false, 'What changed link');
assert.match(await js(`${q('#vers a[aria-current]')}.textContent`), /^v2Added a line/);
await shot('6-versions', {dark: true});
await js(`${q('#x')}.click()`);
assert.equal(await js(`${R}.activeElement?.id`), 'tab');
// Opened again with the list already loaded, the current version is brought into view without moving the page.
await js('scrollTo(0,document.documentElement.scrollHeight/2)'); await sleep(300);
steady(await opening('#tab', '#d', '#panel'), 'Versions, list loaded');
assert.equal(await js(`${R}.activeElement?.id`), 'x', 'focus lands on Close once the panel is in');
await js(`${q('#x')}.click()`);
// The section list opened far down a page with the current section near its end.
await js('scrollTo(0,document.documentElement.scrollHeight)'); await sleep(400);
steady(await opening('#title', '#out', '#opanel'), 'Sections');
assert.equal(await js(`${R}.activeElement?.hasAttribute('aria-current')`), true, 'focus on the current section');
await js(`${q('#out')}.close()`);
// The comment sheet, opened mid-page.
const C = `document.getElementById('served-html-comments').shadowRoot`;
await js('scrollTo(0,document.documentElement.scrollHeight/2)'); await sleep(300);
steady(await opening('#fab', '#sheet', '#sheet', C), 'Comments');

// A computer with room beside a narrow page: the sections go down the left, sub-sections under the current one.
await send('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
await open('report');
await until(() => js(`!${q('#rail')}.hidden&&${q('#toc')}.hidden`), 'left list');
const rail = await js(`(()=>{const r=${q('#rail')}.getBoundingClientRect(),h=document.querySelector('h2').getBoundingClientRect();return {clear:r.right<h.left,shown:[...${R}.querySelectorAll('#rail a')].filter(a=>a.offsetParent).map(a=>a.textContent)}})()`);
assert.ok(rail.clear, 'the list stays clear of the page');
assert.deepEqual(rail.shown, ['Purpose', 'Scope', 'Findings', 'Risks', 'Next steps']);
await shot('7-desktop-rail', {dark: true});
// A page that fills the width leaves no room: the row instead.
page('wide', 'Wide page', section('North') + section('South'), '<style>body{max-width:none!important}</style>');
await open('wide');
assert.deepEqual(await js(`({rail:${q('#rail')}.hidden,toc:${q('#toc')}.hidden})`), {rail: true, toc: false});

console.log('E2E OK — header screenshots in ' + shots);
process.exit(0);
