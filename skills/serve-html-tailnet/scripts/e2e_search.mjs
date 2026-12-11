// End-to-end check of Home and search in headless Chrome against an isolated server.
// Usage: node e2e_search.mjs [screenshot-dir]   (needs Google Chrome; never touches ~/served-html)
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {rig, sleep, until} from './e2e_harness.mjs';

const {pages, state, origin, shots, cli, send, js, shadow, shot} = await rig(process.argv[2]);
const page = (slug, title, body) => {
  fs.mkdirSync(path.join(pages, slug), {recursive: true});
  fs.writeFileSync(path.join(pages, slug, 'index.html'), `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${title}</title>
<body style="font:17px/1.6 system-ui;margin:24px;max-width:640px"><h1>${title}</h1>${body}</body>`);
  cli('record', slug);  // what ensure does; it also tells search to look again
};
const filler = n => '<p>Filler paragraph about nothing in particular.</p>'.repeat(n);
page('roadmap', 'Roadmap', `${filler(25)}<p id="deep">It would break on a real iPhone before the release.</p>${filler(10)}`);
page('iphone-layout', 'iPhone layout', '<p>Columns collapse at 390 pixels.</p>');
page('review', 'Design review', `<p>Comments on the drawer.</p>${filler(30)}`);
page('elsewhere', 'Elsewhere', '<p>Nothing to see.</p>');

// Comments and a reply live in the isolated state file, as the agent and a paired phone would leave them.
const seed = `
import sqlite3,sys,time
db=sqlite3.connect(sys.argv[1]);now=time.time()
def add(author,text,reply_to=None,agent=None):
    return db.execute("insert into comments(slug,path,author,agent,text,reply_to,created_at) values('review','index.html',?,?,?,?,?)",(author,agent,text,reply_to,now)).lastrowid
a=add('you','Is the drawer usable on a phone?')
r=add('agent','Checked it on a real iPhone: the drawer fits.',a,'claude')
add('you','Unrelated question about colours')
add('agent','A newer unread reply',a,'claude')
db.commit();print(r)`;
const replyId = Number(execFileSync('python3', ['-c', seed, state], {encoding: 'utf8'}).trim());
// A word whose lowercase is longer than itself, and an answer whose note folds before the searched word.
const [istanbulId, noteId, openId] = JSON.parse(execFileSync('python3', ['-c', `
import json,sys
sys.path.insert(0, sys.argv[2])
from served_html_store import Store
s=Store(sys.argv[1])
a=s.add_comment('elsewhere','Meet in İstanbul next week')
note='\\n'.join('Line %d of the note' % i for i in range(30))+'\\nthe noteneedle at the end'
o=s.add_comment('elsewhere','\\n'.join('Background line %d' % i for i in range(40))+'\\nPlease open')
b=s.add_comment('elsewhere','x',client_id='e2e-note',data={'response':'abc123','answers':{'where':{'value':'here','how':'changed','q':'Where?','label':'Here','note':note}}})
print(json.dumps([a['id'],b['id'],o['id']]))`, state, path.dirname(new URL(import.meta.url).pathname)], {encoding: 'utf8'}).trim());

const click = async (expr) => {
  // A real pointer click, so the browser treats the navigation as the user's (text fragments need that).
  const box = await js(`(()=>{const e=${expr};e.scrollIntoView({block:'center'});const r=e.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2}})()`);
  for (const type of ['mousePressed', 'mouseReleased'])
    await send('Input.dispatchMouseEvent', {type, x: box.x, y: box.y, button: 'left', clickCount: 1});
};
const type = async (expr, text) => js(`(()=>{const q=${expr};q.focus();q.value=${JSON.stringify(text)};q.dispatchEvent(new Event('input',{bubbles:true}))})()`);

// The gallery is Home, and its box searches inside pages and comments.
await send('Page.navigate', {url: `${origin}/html/`});
await until(() => js(`document.querySelector('h1')?.textContent==='Home'`), 'gallery');
assert.equal(await js('document.title'), 'Home');
await type(`document.getElementById('q')`, 'iphone');
await until(() => js(`document.querySelectorAll('#gMent li').length>=2`), 'mentions', 15000);
const gallery = await js(`({pages:[...document.querySelectorAll('#gPages li .tt')].map(e=>e.textContent),
  mentions:[...document.querySelectorAll('#gMent li')].map(li=>li.textContent),
  heading:document.querySelector('#gMent small').textContent,count:document.getElementById('n').textContent,
  days:[...document.querySelectorAll('main>section')].every(s=>s.hidden)})`);
assert.deepEqual(gallery.pages, ['iPhone layout'], 'a title match shows at once under Pages');
assert.ok(gallery.mentions.some(t => t.startsWith('Roadmap') && t.includes('real iPhone')), gallery.mentions.join(' | '));
assert.ok(gallery.mentions.some(t => t.includes('Reply from Claude') && t.includes('real iPhone: the drawer fits')), 'the reply is a mention');
assert.ok(!gallery.mentions.some(t => t.startsWith('iPhone layout')), 'a page listed by its title is not repeated');
assert.equal(gallery.heading, '1 page · 1 reply');
assert.equal(gallery.count, '3 results');
assert.ok(gallery.days, 'the day groups step aside while searching');
await shot('1-gallery-search', {dark: true});

// A page hit opens the page at the words: the browser's own text fragment scrolls there.
await click(`[...document.querySelectorAll('#gMent li a')].find(a=>a.textContent.startsWith('Roadmap'))`);
await until(() => js(`location.pathname==='/html/files/roadmap/'`), 'roadmap opened');
await until(() => js(`(()=>{const r=document.getElementById('deep').getBoundingClientRect();return r.top>0&&r.bottom<innerHeight&&scrollY>0})()`), 'scrolled to the words');
await shot('2-landed-on-words');

// Nothing new: an unknown word says so, and Clear search brings the gallery back.
await send('Page.navigate', {url: `${origin}/html/`});
await until(() => js(`document.querySelector('h1')?.textContent==='Home'`), 'gallery again');
await type(`document.getElementById('q')`, 'zebrafish');
await until(() => js(`!document.getElementById('none').hidden`), 'nothing matches');
assert.match(await js(`document.getElementById('none').textContent`), /Nothing matches “zebrafish”/);
await js(`document.querySelector('#none button').click()`);
assert.ok(await js(`document.getElementById('results').hidden && !document.querySelector('main>section:not(#active)').hidden`));

// A reply hit opens Comments at that reply, without the keyboard, and leaves other new replies unread.
await send('Page.navigate', {url: `${origin}/html/files/review/`});
await until(() => js(`!!document.getElementById('served-html-comments')`), 'review page');
await js(`localStorage.setItem('served-html:seen:review','1')`);
await send('Page.navigate', {url: `${origin}/html/`});
await until(() => js(`document.querySelector('h1')?.textContent==='Home'`), 'gallery for the reply');
await type(`document.getElementById('q')`, 'iphone');
await until(() => js(`[...document.querySelectorAll('#gMent li')].some(li=>li.textContent.includes('Reply from Claude'))`), 'reply hit', 15000);
await click(`[...document.querySelectorAll('#gMent li a')].find(a=>a.textContent.includes('Reply from Claude'))`);
await until(() => js(`location.pathname==='/html/files/review/'`), 'review opened');
await until(() => js(`document.getElementById('served-html-comments')?.hasAttribute('open')`), 'comments open');
await until(() => js(`!!${shadow('.hit')}`), 'reply marked');
const landed = await js(`(()=>{const r=document.getElementById('served-html-comments').shadowRoot,hit=r.querySelector('.hit'),list=r.getElementById('list');
  const a=hit.getBoundingClientRect(),b=list.getBoundingClientRect();
  return {id:hit.dataset.cid,inView:a.top>=b.top-1&&a.top<b.bottom,url:location.pathname+location.search,
  focus:r.activeElement&&r.activeElement.id,seen:localStorage.getItem('served-html:seen:review'),marked:CSS.highlights.has('served-html-hit')}})()`);
assert.equal(Number(landed.id), replyId);
assert.ok(landed.inView, 'the reply is in view');
assert.equal(landed.url, '/html/files/review/', 'the address goes back to the page');
assert.equal(landed.focus, 'close', 'no keyboard');
assert.equal(landed.seen, '1', 'other new replies stay unread');
assert.ok(landed.marked, 'the word is marked in the reply');
await shot('6-reply-landing', {dark: true});

// Closing and opening Comments the usual way reads them as before.
await js(`${shadow('#close')}.click()`);
await js(`${shadow('#fab')}.click()`);
await until(() => js(`Number(localStorage.getItem('served-html:seen:review'))>1`), 'read when opened normally');
assert.equal(await js(`${shadow('.hit')}`), null);

// A word that is also a chip (Open) is marked in the message, not the chip.
const openHit = await js(`fetch('/html/api/search?q=open').then(r=>r.json()).then(d=>d.comments.hits.find(h=>h.id===${openId}).href)`);
await send('Page.navigate', {url: origin + openHit});
await until(() => js(`CSS.highlights.has('served-html-hit')`), 'open marked');
await sleep(300);
assert.deepEqual(await js(`(()=>{const r=document.getElementById('served-html-comments').shadowRoot,g=[...CSS.highlights.get('served-html-hit')][0],w=g.getBoundingClientRect(),l=r.getElementById('list').getBoundingClientRect();
  return {in:!!g.startContainer.parentElement.closest('.text'),seen:w.top>=l.top&&w.bottom<=l.bottom}})()`), {in: true, seen: true}, 'the word in the message, in view');

// Words whose lowercase is longer are marked on the text itself.
await send('Page.navigate', {url: `${origin}/html/files/elsewhere/?served-html-comment=${istanbulId}&served-html-find=${encodeURIComponent('İstanbul')}`});
await until(() => js(`!!${shadow('.hit')}`), 'istanbul landing');
await until(() => js(`CSS.highlights.has('served-html-hit')`), 'istanbul marked');
assert.equal(await js(`[...CSS.highlights.get('served-html-hit')][0].toString()`), 'İstanbul');

// An answer's long note unfolds when the searched word is in it.
const noteHit = await js(`fetch('/html/api/search?q=noteneedle').then(r=>r.json()).then(d=>d.comments.hits[0].href)`);
assert.match(noteHit, new RegExp(`served-html-comment=${noteId}`));
await send('Page.navigate', {url: origin + noteHit});
await until(() => js(`CSS.highlights.has('served-html-hit')`), 'note marked');
await sleep(300);
assert.ok(await js(`(()=>{const r=document.getElementById('served-html-comments').shadowRoot,w=[...CSS.highlights.get('served-html-hit')][0].getBoundingClientRect(),
  l=r.getElementById('list').getBoundingClientRect(),n=r.querySelector('.hit .note');const c=n.getBoundingClientRect();
  return w.top>=l.top&&w.bottom<=l.bottom&&w.bottom<=c.bottom})()`), 'the word in the note is in view');

// Nothing scans on a timer: a page written by hand, without ensure, shows up once someone searches.
fs.mkdirSync(path.join(pages, 'handmade'));
fs.writeFileSync(path.join(pages, 'handmade', 'index.html'), '<!doctype html><meta charset="utf-8"><title>Handmade</title><p>A handmadeword page.</p>');
await sleep(3500);  // past the quiet spell after which a search asks for a pass
await send('Page.navigate', {url: `${origin}/html/`});
await until(() => js(`document.querySelector('h1')?.textContent==='Home'`), 'home for the handmade page');
const asked = Date.now();
await type(`document.getElementById('q')`, 'handmadeword');
await until(() => js(`[...document.querySelectorAll('#gMent li')].some(li=>li.textContent.startsWith('Handmade'))`), 'handmade page found', 5000);
console.log(`hand-written page found ${Date.now() - asked} ms after typing`);

console.log('E2E OK — screenshots in ' + shots);
process.exit(0);
