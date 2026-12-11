// Artifact-style comments for a served page: select text, comment, and the agent replies in the thread.
(function(){
if(window.__servedHtmlComments)return;window.__servedHtmlComments=1;
const base=new URL(document.currentScript.src).pathname.replace(/\/_comments\.js$/,'');
// What the live page was when served: its revision, and the saved version it matched (if any).
const served={revision:document.currentScript.dataset.revision||null,version:Number(document.currentScript.dataset.version)||null};
// Live pages are /files/<slug>/…, saved versions /v/<slug>/<n>/…; a comment remembers which one it was made on.
const live=base+'/files/',saved=base+'/v/';let rest,viewing=null;
if(location.pathname.startsWith(live))rest=location.pathname.slice(live.length).split('/');
else if(location.pathname.startsWith(saved)){rest=location.pathname.slice(saved.length).split('/');viewing=Number(rest.splice(1,1)[0])||null}
else return;
const slug=decodeURIComponent(rest[0]||'');
if(!slug||slug.startsWith('.'))return;
const pagePath=rest.slice(1).map(decodeURIComponent).join('/')||'index.html';

const store={get(k){try{return localStorage.getItem(k)}catch(e){return null}},
  set(k,v){try{v==null?localStorage.removeItem(k):localStorage.setItem(k,v)}catch(e){}}};
const draftKey='served-html:draft:'+slug+'/'+pagePath, seenKey='served-html:seen:'+slug;
const uid=()=>(crypto.randomUUID?crypto.randomUUID():Date.now().toString(36)+Math.random().toString(36).slice(2));
const agentName=k=>k==='claude'?'Claude':k==='codex'?'Codex':k||null;
// A search hit lands here with ?served-html-comment=ID: Comments opens at that message once the thread
// has loaded. The address goes back to the page's own, so a reload is just the page.
let landing=(()=>{const params=new URLSearchParams(location.search),id=Number(params.get('served-html-comment'))||null;
  if(!id)return null;const find=params.get('served-html-find');
  params.delete('served-html-comment');params.delete('served-html-find');const rest=params.toString();
  try{history.replaceState(history.state,'',location.pathname+(rest?'?'+rest:'')+location.hash)}catch(e){}
  return {id,find}})();

const host=document.createElement('div');host.id='served-html-comments';
const root=host.attachShadow({mode:'open'});
root.innerHTML=`<style>
:host{all:initial;color-scheme:light dark;--bg:#fff;--fg:#14171a;--mut:#5d6b7a;--line:#e3e8ef;--card:#f3f5f8;--cur:#fdf0e8;--accent:#c2410c;--on:#fff;
  --agent:#1d4ed8;--ok:#15803d;--warn:#a16207;--err:#b91c1c;
  font:15px/1.45 ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--fg)}
@media (prefers-color-scheme:dark){:host{--bg:#0f1418;--fg:#eef2f6;--mut:#9aa8b6;--line:#2c3944;--card:#18212a;--cur:#2b1f17;--accent:#fb923c;--on:#0f1418;
  --agent:#93b4fd;--ok:#4ade80;--warn:#fbbf24;--err:#f87171}}
*{box-sizing:border-box}
[hidden]{display:none!important}
button{font:inherit;cursor:pointer}
/* The Comment button and its pills share one bottom row; a pill that does not fit moves above the button. */
#dock{position:fixed;z-index:2147483000;left:calc(14px + env(safe-area-inset-left));right:calc(14px + env(safe-area-inset-right));
  bottom:max(calc(14px + env(safe-area-inset-bottom)),calc(var(--rise,0px) + 12px));
  display:flex;flex-direction:row-reverse;flex-wrap:wrap-reverse;align-items:flex-end;gap:10px;pointer-events:none}
#dock>*{pointer-events:auto}
#fab,.pill{min-height:46px;display:flex;border-radius:999px;border:1px solid var(--line);
  background:var(--bg);color:var(--fg);box-shadow:0 6px 24px #0003;font-weight:600;font-size:14px}
#fab{align-items:center;gap:8px;padding:0 16px 0 13px}
.pill{align-items:stretch;max-width:100%;margin-right:auto;padding:0;overflow:hidden;white-space:nowrap;text-decoration:none}
.pill span{display:flex;align-items:center;min-width:0;padding:0 10px 0 14px;overflow:hidden;text-overflow:ellipsis}
.pill b{display:flex;align-items:center;flex:none;padding:0 14px 0 10px;border-left:1px solid var(--line);color:var(--accent);font-weight:600}
#fab .ic{position:relative;display:grid;flex:none}
#fab svg{width:20px;height:20px}
#fab .dot{position:absolute;top:-3px;right:-4px;width:10px;height:10px;border-radius:50%;background:var(--accent);border:2px solid var(--bg);display:none}
#fab .n{min-width:20px;height:20px;border-radius:10px;background:var(--card);color:var(--mut);font-size:12px;display:grid;place-items:center;padding:0 6px}
#fab.unread .dot{display:block}
#fab.sel{background:var(--accent);color:var(--on);border-color:var(--accent)}
#fab.sel .n,#fab.unread .n,#fab.sel .dot{display:none}
@media (prefers-reduced-motion:no-preference){#dock{transition:bottom .2s ease}}
@media (max-width:859px){:host([open]) #dock{visibility:hidden}}
.ver{font-weight:600;color:var(--accent);text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:2px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
textarea:focus-visible,input:focus-visible,#text:focus-visible,.icon:focus-visible{outline-offset:-2px}
#sheet{position:fixed;z-index:2147483001;inset:auto 0 0 0;bottom:var(--below,0px);width:auto;max-width:none;height:auto;
  max-height:min(82vh,var(--cap,82vh),720px);margin:0;
  display:none;flex-direction:column;overflow-y:auto;overscroll-behavior:contain;background:var(--bg);color:var(--fg);border:0;border-top:1px solid var(--line);
  border-radius:16px 16px 0 0;box-shadow:0 -10px 40px #00000040;
  padding:0 env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left)}
@media (min-width:860px){#sheet{inset:0 0 0 auto;width:420px;max-height:none;border-radius:0;border-top:0;border-left:1px solid var(--line);
  padding-top:env(safe-area-inset-top)}
  :host([open]) #dock{right:calc(434px + env(safe-area-inset-right))}
  #updNote{display:none!important}}
:host([open]) #sheet{display:flex}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
:host([open]) #fab{display:none}
header{display:flex;align-items:center;gap:10px;padding:14px 14px 10px 18px;border-bottom:1px solid var(--line)}
header h2{margin:0;font-weight:650;font-size:16px;line-height:1.3;flex:1;min-width:0}
header small{display:block;font-weight:400;font-size:12.5px;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.icon{all:unset;cursor:pointer;flex:none;width:44px;height:44px;display:grid;place-items:center;border-radius:10px;color:var(--mut)}
.icon svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
@media (hover:hover){.icon:hover{background:var(--card)}}
#list{flex:1;overflow:auto;padding:12px 14px;display:flex;flex-direction:column;gap:12px;overscroll-behavior:contain}
.empty{display:flex;flex-direction:column;align-items:center;gap:4px;margin:auto 0;padding:28px 18px;text-align:center;color:var(--mut);font-size:14px}
.empty svg{width:28px;height:28px;margin-bottom:6px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.empty b{color:var(--fg);font-size:15px;font-weight:650}
.empty p{margin:0;max-width:32ch}
.notice{display:flex;align-items:center;gap:8px;margin:10px 14px 0;padding:2px 2px 2px 12px;border:1px solid var(--line);border-left:3px solid var(--err);border-radius:4px 10px 10px 4px;background:var(--card);font-size:13.5px}
.notice span{flex:1}
.notice.upd{border-left-color:var(--accent)}
.pstate{display:flex;align-items:center;gap:8px;margin:0;padding:8px 18px;border-bottom:1px solid var(--line);font-size:13px;color:var(--mut)}
.pstate::before{content:"";flex:none;width:8px;height:8px;border-radius:50%;background:var(--agent)}
.pstate.done::before{background:var(--ok)}
.pstate span{min-width:0;overflow-wrap:anywhere}
.link{all:unset;cursor:pointer;min-height:40px;padding:0 12px;border-radius:8px;display:flex;align-items:center;color:var(--accent);font-weight:600;font-size:13.5px}
.link:disabled{color:var(--mut);cursor:default}
.c{flex:none;border:1px solid var(--line);border-radius:12px;background:var(--card);padding:10px 12px 12px}
.meta{display:flex;align-items:center;gap:8px;min-height:22px;font-size:12.5px;color:var(--mut);margin-bottom:4px}
.who{font-weight:650;color:var(--fg)}
.fresh{font-size:11.5px;font-weight:700;color:var(--accent)}
.who.agent{color:var(--agent)}
.chip{margin-left:auto;font-size:11px;font-weight:600;padding:2px 8px;border-radius:99px;background:var(--bg);border:1px solid var(--line);white-space:nowrap}
.chip.replaced{color:var(--mut)}
/* Receipts: outlined circles while a comment is on its way to an agent, filled once one has read it. */
.rmark{display:inline-flex;flex:none;--knock:var(--card)}
.rmark svg{height:16px;width:auto;overflow:visible}
.rcpt{all:unset;cursor:pointer;margin-left:auto;display:inline-flex;align-items:center;gap:5px;min-height:24px;margin-block:-2px;padding:0 2px;
  border-radius:6px;font-size:12px;font-weight:600;white-space:nowrap;color:var(--mut)}
.rcpt.read,.rcpt.replied{color:var(--agent)}.rcpt.done{color:var(--ok)}
.rcpt:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.times{margin:2px 0 8px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);
  display:grid;grid-template-columns:auto 1fr;gap:3px 12px;font-size:12.5px;--knock:var(--bg)}
.times dt{color:var(--mut)}.times dd{margin:0;font-variant-numeric:tabular-nums}
.nobody{display:flex;align-items:center;gap:7px;margin:8px 0 0;font-size:12.5px;color:var(--warn)}
.nobody::before{content:"";flex:none;width:7px;height:7px;border-radius:50%;border:1.5px solid currentColor}
#fab .rmark{--knock:var(--bg);color:var(--mut)}#fab .rmark.read,#fab .rmark.replied{color:var(--agent)}
#fab.sel .rmark{display:none}
/* Answers sent from a DECIDE page: one row per question, with how it was answered. */
.c.replaced{opacity:.6}
.c h3{margin:2px 0 8px;font-size:13px;font-weight:650;color:var(--mut)}
.ans{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:10px}
.ans li{display:flex;flex-direction:column;gap:1px;min-width:0}
.ans .q{font-size:13px;color:var(--mut);overflow-wrap:anywhere}
.ans .a{font-weight:650;overflow-wrap:anywhere}
.ans .how{display:inline-block;margin-left:6px;font-size:12px;font-weight:600;color:var(--mut);white-space:nowrap}
.ans .how.changed{color:var(--agent)}.ans .how.confirmed{color:var(--ok)}.ans .how.defaulted,.ans .how.none{color:var(--warn)}
.ans .note{margin:4px 0 0;padding-left:10px;border-left:3px solid var(--line);font-size:13.5px;white-space:pre-wrap;overflow-wrap:anywhere}
blockquote{margin:2px 0 6px;padding:1px 0 1px 10px;border-left:3px solid var(--accent);color:var(--mut);font-size:13.5px;white-space:pre-wrap;overflow-wrap:anywhere}
.text{white-space:pre-wrap;overflow-wrap:anywhere}
.clamp{display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden;-webkit-line-clamp:10}
blockquote.clamp{-webkit-line-clamp:2}
.more{all:unset;cursor:pointer;display:flex;align-items:center;min-height:44px;margin:-8px 0 -6px;color:var(--accent);font-size:13.5px;font-weight:600}
.reply{margin:12px 0 0;padding:0 0 0 12px;border-left:2px solid var(--agent)}
.reply.new{border-left-color:var(--accent)}
.hit{outline:2px solid var(--accent);outline-offset:3px;border-radius:8px}
::highlight(served-html-hit){background-color:#fde68a;color:#14171a}
.outcome{display:flex;align-items:flex-start;gap:6px;margin:12px 0 0;padding-top:10px;border-top:1px solid var(--line);font-size:13.5px}
.outcome svg{flex:none;width:16px;height:16px;margin-top:1px;fill:none;stroke:var(--ok);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
form{border-top:1px solid var(--line);padding:10px 14px 12px;display:flex;flex-direction:column;gap:8px}
.quote{display:flex;align-items:flex-start;gap:6px;font-size:13px;color:var(--mut);background:var(--card);border-left:3px solid var(--accent);border-radius:0 8px 8px 0;padding:6px 4px 6px 10px}
.quote span{flex:1;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.quote .icon{margin:-6px 0}
textarea,input,#text{font:inherit;font-size:16px;width:100%;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--fg);padding:10px 12px}
textarea{min-height:64px;max-height:40vh;resize:vertical}
.row{display:flex;align-items:center;gap:10px}
.hint{flex:1;font-size:12px;color:var(--mut)}
.primary{min-height:44px;padding:0 18px;border-radius:10px;border:0;background:var(--accent);color:var(--on);font-weight:700}
.primary:disabled{background:var(--line);color:var(--mut);cursor:default}
.err{color:var(--err);font-size:13.5px}
/* A picked skill is one inline token in the text, tinted like the agent it is asked of; no $ on screen. */
.field{position:relative}
#text{min-height:64px;max-height:40vh;overflow-y:auto;white-space:pre-wrap;overflow-wrap:anywhere;outline-offset:-2px;cursor:text}
#text.blank::before{content:attr(data-placeholder);color:var(--mut);pointer-events:none}
#text[contenteditable="false"]{opacity:.7}
/* A name too long for the line ends in an ellipsis; its title has it whole. */
.tok{display:inline-block;max-width:calc(100% - 2px);overflow:hidden;text-overflow:ellipsis;vertical-align:bottom;padding:1px 6px;margin:0 1px;border-radius:6px;font-weight:650;white-space:nowrap;
  color:var(--agent);background:color-mix(in srgb,var(--agent) 13%,var(--card));box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--agent) 28%,transparent);user-select:all}
@media (prefers-reduced-motion:no-preference){.tok.new{animation:picked .5s ease-out}}
@keyframes picked{from{box-shadow:inset 0 0 0 1px var(--agent),0 0 0 4px color-mix(in srgb,var(--agent) 30%,transparent)}}
#pick{position:absolute;z-index:2;left:0;right:0;bottom:calc(100% + 6px);margin:0;padding:4px;list-style:none;max-height:min(272px,42vh);overflow-y:auto;overscroll-behavior:contain;
  background:var(--bg);border:1px solid var(--line);border-radius:12px;box-shadow:0 12px 36px #0000003d}
#pick li{display:flex;flex-direction:column;align-items:flex-start;justify-content:center;gap:3px;min-height:44px;padding:6px 8px;border-radius:8px;cursor:pointer}
#pick li[aria-selected="true"]{background:var(--cur)}
#pick .about{max-width:100%;font-size:12.5px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#pick mark{background:none;color:inherit;text-decoration:underline;text-underline-offset:2px}
#skillNote{margin:0;font-size:12.5px;color:var(--mut)}
.asked{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:8px 0 0;font-size:12.5px;color:var(--mut)}
.pair{margin:12px 14px;border:1px solid var(--line);border-radius:12px;padding:12px;display:flex;flex-direction:column;gap:8px;background:var(--card)}
.pair h3{margin:0;font-size:15px;font-weight:650}
.pair p{margin:0;font-size:14px}
.pair label{display:flex;flex-direction:column;gap:4px;font-size:13px;font-weight:600;color:var(--mut)}
.pair label input{font-weight:400}
#code{font-family:ui-monospace,Menlo,monospace;letter-spacing:.08em;text-transform:uppercase}
#code::placeholder{letter-spacing:.08em}
.pair code{font-family:ui-monospace,Menlo,monospace;font-size:13px;background:var(--bg);padding:1px 5px;border-radius:5px}
@keyframes up{from{transform:translateY(24px);opacity:0}}
@keyframes side{from{transform:translateX(24px);opacity:0}}
@media (prefers-reduced-motion:no-preference){#sheet{animation:up .22s ease-out}}
@media (prefers-reduced-motion:no-preference) and (min-width:860px){#sheet{animation-name:side}}
@media print{#dock,#sheet{display:none!important}}
</style>
<div id="dock"><button id="fab" type="button" aria-haspopup="dialog" aria-expanded="false">
<span class="ic" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg><i class="dot"></i></span>
<span id="fabLabel">Comment</span><span class="n" id="count" aria-hidden="true" hidden>0</span><span class="rmark" aria-hidden="true" hidden></span><span class="sr" id="fabCount"></span></button>
<button class="pill" id="upd" type="button" hidden><span>Page changed</span><b>Reload</b></button>
<a class="pill" id="diff" hidden><span id="diffText"></span><b id="diffMore">What changed</b></a>
<a class="pill" id="ver" hidden><span id="verText"></span><b>Open latest</b></a></div>
<dialog id="sheet" aria-labelledby="sheetTitle">
<header><h2 id="sheetTitle">Comments<small id="where"></small></h2><button class="icon" id="close" type="button" aria-label="Close comments"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 3.5l9 9M12.5 3.5l-9 9"/></svg></button></header>
<p class="pstate" id="pstate" hidden><span id="pstateText"></span></p>
<div class="notice" id="notice" role="status" hidden><span id="noticeText"></span><button class="link" type="button" id="retry">Retry</button></div>
<div class="notice upd" id="updNote" hidden><span>This page changed since you opened it.</span><button class="link" type="button" id="reload">Reload</button></div>
<div id="list"></div>
<div id="pairBox"></div>
<form id="form" hidden>
<div class="quote" id="quote" hidden><span id="quoteText"></span><button class="icon" type="button" id="dropQuote" aria-label="Remove quote"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/></svg></button></div>
<div class="field"><ul id="pick" role="listbox" aria-label="Skills" hidden></ul>
<div id="text" class="blank" contenteditable="true" role="textbox" aria-multiline="true" aria-label="Comment" spellcheck="true"
 data-placeholder="Comment, or select page text to quote it. Type $ to pick a skill." aria-autocomplete="list" aria-controls="pick"
 aria-expanded="false" aria-describedby="skillNote"></div></div>
<p id="skillNote" hidden></p>
<div class="row"><span class="hint" id="hint">Saved here until an agent picks it up.</span><button class="primary" id="send" type="submit">Send</button></div>
<div class="err" id="err" role="alert" hidden></div>
</form>
</dialog>
<div class="sr" id="live" aria-live="polite"></div>`;
const $=s=>root.querySelector(s);
// The composer is plain text with inline skill tokens. Saved, a token is its $name in the text, and the
// request lists where each one sits, counted in code points as the server counts them.
const BLOCK=/^(DIV|P|LI|BLOCKQUOTE|PRE|H[1-6])$/;
// The message line for line as the box shows it. A line break is a newline in the text or a <br>; one that
// ends a block or the box makes no line of its own (engines add one so the last line has height), and a
// block is a line of its own. points: [node, offset, end] positions, returned as offsets into the text. One
// inside a token moves to its edge: past it for the end of a range that takes in any of it.
function serialize(box,points=[]){
  const tokens=[],at=points.map(()=>0);let text='',n=0,brk=false,line=false,waiting=[];
  const flush=()=>{if(brk){text+='\n';n++;for(const i of waiting)at[i]++}brk=false;waiting=[]};
  const put=s=>{flush();text+=s;n+=Array.from(s).length;line=true};
  const lineBreak=()=>{flush();brk=line=true};
  const edge=()=>{if(line){brk=true;line=false}};
  const mark=(i)=>{at[i]=text.length;if(brk)waiting.push(i)};
  const marks=(node,offset)=>points.forEach((p,i)=>{if(p[0]===node&&p[1]===offset)mark(i)});
  (function walk(node){for(let k=0,kids=node.childNodes;;k++){
    marks(node,k);if(k>=kids.length)break;const c=kids[k];
    if(c.nodeType===3){const d=c.data;for(let i=0;;){marks(c,i);if(i>=d.length)break;const ch=String.fromCodePoint(d.codePointAt(i));i+=ch.length;if(ch!==ANCHOR)ch==='\n'?lineBreak():put(ch)}}
    else if(c.nodeType!==1)continue;
    else if(c.dataset.skill){
      const inside=points.map(p=>p[0]!==node&&c.contains(p[0])?tokenSide(c,p):null);
      inside.forEach((s,i)=>{if(s==='before')mark(i)});
      flush();tokens.push({at:n,name:c.dataset.skill});put('$'+c.dataset.skill);
      inside.forEach((s,i)=>{if(s==='after')mark(i)});
    }
    else if(c.tagName==='BR')lineBreak();
    else{const block=BLOCK.test(c.tagName);if(block)edge();walk(c);if(block)edge()}
  }})(box);
  return {text,tokens,at};
}
function tokenSide(t,[node,offset,end]){
  const r=document.createRange();r.selectNodeContents(t);r.setEnd(node,offset);if(!r.toString())return 'before';
  r.selectNodeContents(t);r.setStart(node,offset);return !r.toString()||end?'after':'before';
}
// A position inside a token, moved out to the token's edge as serialize moves it.
function outside(node,offset,end){
  const t=(node.nodeType===1?node:node.parentNode).closest('[data-skill]');
  if(!t||!$('#text').contains(t))return [node,offset];
  const i=[...t.parentNode.childNodes].indexOf(t);return [t.parentNode,tokenSide(t,[node,offset,end])==='after'?i+1:i];
}
// A token with nothing before it on its line has a zero-width anchor right before it, the only place a caret
// can stand there: without one, engines put it inside the token or on the line above. A token that ends the
// message has one right after it for the same reason; there WebKit's ArrowDown took the caret out into the
// page. Anchors are never part of the message (a U+200B pasted in is dropped too), and anchor() keeps exactly
// these after every edit. Nothing moves while an IME is composing, which a change to its text node would cancel.
const ANCHOR='\u200B',mac=/Mac|iPhone|iPad/.test(navigator.userAgent);let inComposition=false;
function startsLine(t){
  for(let n=t;;){
    const p=n.previousSibling;
    if(!p){n=n.parentNode;if(n===$('#text')||BLOCK.test(n.tagName))return true;continue}
    if(p.nodeType===3){const d=p.data.split(ANCHOR).join('');if(d)return d.endsWith('\n');n=p;continue}
    if(p.nodeType!==1){n=p;continue}
    return p.tagName==='BR'||BLOCK.test(p.tagName)||!!p.dataset.skill;
  }
}
function endsBox(t){
  for(let n=t;;){
    const p=n.nextSibling;
    if(!p){n=n.parentNode;if(n===$('#text')||BLOCK.test(n.tagName))return true;continue}
    if(p.nodeType===3){if(p.data.split(ANCHOR).join(''))return false;n=p;continue}
    if(p.nodeType!==1){n=p;continue}
    return p.tagName==='BR'||BLOCK.test(p.tagName);
  }
}
// A text node emptied here stays: the engine's undo may still need it.
function anchor(){
  if(inComposition)return;const box=$('#text'),toks=[...box.querySelectorAll('[data-skill]')],w=document.createTreeWalker(box,NodeFilter.SHOW_TEXT),texts=[];
  const before=new Set(toks.filter(startsLine)),after=new Set(toks.filter(endsBox));
  while(w.nextNode())if(!w.currentNode.parentNode.closest('[data-skill]'))texts.push(w.currentNode);
  for(const n of texts){
    for(let i=n.data.length-1;i>=0;i--)
      if(n.data[i]===ANCHOR&&!(i===n.data.length-1&&before.has(n.nextSibling))&&!(i===0&&after.has(n.previousSibling)))n.deleteData(i,1);
  }
  before.forEach(anchorBefore);after.forEach(anchorAfter);
}
function anchorBefore(t){const p=t.previousSibling;if(!p||p.nodeType!==3)t.before(ANCHOR);else if(!p.data.endsWith(ANCHOR))p.appendData(ANCHOR)}
// In a text node of its own, or in an empty one the caret is not in, so no offset in the text after it moves and
// the caret never ends up before it: WebKit fixes where an edit goes before beforeinput.
function anchorAfter(t){
  const n=t.nextSibling,r=caret();
  if(n&&n.nodeType===3&&!n.data&&!(r&&(r.startContainer===n||r.endContainer===n)))n.appendData(ANCHOR);
  else if(!n||n.nodeType!==3||!n.data.startsWith(ANCHOR))t.after(ANCHOR);
}
// Before an edit, the token right after the selection gets an anchor too, and before a delete so does the one
// right before it, so the edit never leaves the caret beside a token where the engine would move it. Typing
// after a token never does, and Chromium misplaces the caret after typing there once a node is added before
// it. anchor() takes out what is not needed; an edit that changes nothing, such as Backspace at the start,
// sends no input, so anchor() runs after it too.
function preAnchor(deleting){
  const r=!inComposition&&caret();if(!r)return;
  const a=nextToken(r.endContainer,r.endOffset,true),b=deleting&&nextToken(r.startContainer,r.startOffset,false);
  if(a)anchorBefore(a);if(b)anchorAfter(b);if(a||b)setTimeout(anchor);
}
// The token next to the text this position is in, or next to the position itself, that way.
function nextToken(node,offset,forward){
  let n=node.nodeType===3?(forward?node.nextSibling:node.previousSibling):node.childNodes[forward?offset:offset-1];
  while(n&&n.nodeType===3&&!n.data.split(ANCHOR).join(''))n=forward?n.nextSibling:n.previousSibling;
  return n&&n.nodeType===1&&n.dataset.skill?n:null;
}
// The token right after this position, with at most anchors between.
function tokenAfter(node,offset){
  let n=node.childNodes[offset];
  if(node.nodeType===3){if(node.data.slice(offset).split(ANCHOR).join(''))return null;n=node.nextSibling}
  while(n&&n.nodeType===3&&!n.data.split(ANCHOR).join(''))n=n.nextSibling;
  return n&&n.nodeType===1&&n.dataset.skill?n:null;
}
// Where the line this position is on ends, and whether a token stands between.
function lineEnd(node,offset){
  let n,token=false,i;
  if(node.nodeType===3){if((i=node.data.indexOf('\n',offset))>=0)return {at:[node,i],token};n=node.nextSibling;node=node.parentNode}
  else n=node.childNodes[offset];
  for(;n;n=n.nextSibling){
    if(n.nodeType===3){if((i=n.data.indexOf('\n'))>=0)return {at:[n,i],token}}
    else if(n.dataset&&n.dataset.skill)token=true;
    else if(n.tagName==='BR'||BLOCK.test(n.tagName))return {at:[node,[...node.childNodes].indexOf(n)],token};
  }
  return {at:[node,node.childNodes.length],token};
}
// The token right before this position, with at most anchors between.
function tokenBefore(node,offset){
  let n=node.childNodes[offset-1];
  if(node.nodeType===3){if(node.data.slice(0,offset).split(ANCHOR).join(''))return null;n=node.previousSibling}
  while(n&&n.nodeType===3&&!n.data.split(ANCHOR).join(''))n=n.previousSibling;
  return n&&n.nodeType===1&&n.dataset.skill?n:null;
}
// The position before the anchor that ends right at this one, if any.
function beforeAnchor(node,offset){
  if(node.nodeType!==3){node=node.childNodes[offset-1];if(!node||node.nodeType!==3)return null;offset=node.data.length}
  return offset&&node.data[offset-1]===ANCHOR?[node,offset-1]:null;
}
// The position after any anchors that start right at this one.
function afterAnchors(node,offset){
  for(;;){
    if(node.nodeType===3&&node.data[offset]===ANCHOR){offset++;continue}
    const n=node.nodeType===3?(offset<node.data.length?null:node.nextSibling):node.childNodes[offset];
    if(!n||n.nodeType!==3||n.data&&n.data[0]!==ANCHOR)return [node,offset];node=n;offset=0;
  }
}
// Where a caret beside a token goes: in the text next to it, and before its anchor rather than after.
function edgeOf(t,after){
  let n=after?t.nextSibling:t.previousSibling;while(n&&n.nodeType===3&&!n.data)n=after?n.nextSibling:n.previousSibling;
  if(n&&n.nodeType===3)return [n,after?0:n.data.length-(n.data.endsWith(ANCHOR)?1:0)];
  const k=[...t.parentNode.childNodes].indexOf(t)+(after?1:0);return [t.parentNode,k];
}
// A caret inside a token or just after an anchor, where the engine put it, moved to where typing goes in.
function settle(){
  const r=!inComposition&&caret();if(!r||!r.collapsed)return;let n=r.startContainer,o=r.startOffset,to=null,b;
  const t=(n.nodeType===1?n:n.parentNode).closest('[data-skill]');
  if(t&&$('#text').contains(t))to=edgeOf(t,tokenSide(t,[n,o])==='after');
  else if(n.nodeType===3&&o&&n.data[o-1]===ANCHOR)to=[n,o-1];
  else if(n.nodeType===1&&n.childNodes[o]&&n.childNodes[o].dataset&&n.childNodes[o].dataset.skill)to=edgeOf(n.childNodes[o],false);
  else if((n.nodeType===1||!o)&&(b=tokenBefore(n,o)))to=edgeOf(b,true);
  if(to&&(to[0]!==n||to[1]!==o))select(to[0],to[1],to[1]);
}
const composer=()=>serialize($('#text'));
function tokenEl(name,editable){
  const t=document.createElement('span');t.className='tok';t.dataset.skill=name;t.title='Skill: '+name;
  if(editable)t.contentEditable='false';t.textContent=name;return t;
}
// Text and tokens as nodes, line breaks kept as text the way the composer's own edits make them.
// A token that does not sit where it says stays plain text.
function nodesFor(text,tokens,editable){
  const cps=Array.from(text),out=[];let i=0;
  const plain=s=>{if(s)out.push(document.createTextNode(s))};
  for(const t of tokens||[]){
    const len=1+Array.from(t.name).length;
    if(t.at<i||cps.slice(t.at,t.at+len).join('')!=='$'+t.name)continue;
    plain(cps.slice(i,t.at).join(''));out.push(tokenEl(t.name,editable));i=t.at+len;
  }
  plain(cps.slice(i).join(''));
  return out;
}
// A final newline shows no line, so one more follows it, as insert() leaves it.
function writeComposer(text,tokens){
  const nodes=nodesFor(text+(text.endsWith('\n')?'\n':''),tokens,true);
  $('#text').replaceChildren(...nodes);anchor();syncBlank();
}
function syncBlank(){$('#text').classList.toggle('blank',!composer().text)}
// The newest saved version, once loaded.
let latestVersion=null;
let me={paired:false,writable:false},comments=[],quote=null,selection='',pollTimer=null,sending=false,shown='',composerState='';
// A browser that has never opened this thread marks nothing as new, or every old reply would be.
// A reply read on another device is not new here either.
let readUpto=0,readSent=0;
const seenMark=()=>{const v=store.get(seenKey);return v==null?Infinity:Math.max(Number(v),readUpto)};
let seenAtOpen=0,announced=-1,jump=false,loaded=false,loadedAt=0,threads=0,unseen=0;
// Receipts: whether some agent's wait checked in lately, and your newest comment still on its way.
let listening=true,flight=null,toldFlight='',pollMs=0;
// The message a search hit opened, and the word to mark in it. Opened that way, the sheet leaves the
// page's other new replies unread.
let aim=null;
// What the page's own scripts can read: the last thread, whether the page moved on, and why a refresh failed.
let thread=null,changed=false,latestRevision=null,refreshError=null,pairing=false;const listeners=[];
// A draft remembers its quote and the exact payload of its last send attempt, so a retry
// after a lost response reuses the id and an edited draft gets a new one.
let draft=(()=>{try{
  let saved=store.get(draftKey);
  const legacy='served-html:draft:'+slug;  // drafts used to be kept per page, not per file
  if(!saved&&pagePath==='index.html'&&store.get(legacy)){saved=store.get(legacy);store.set(draftKey,saved);store.set(legacy,null)}
  return JSON.parse(saved||'null')}catch(e){return null}})()||{text:'',quote:null,attempt:null};
if(!Array.isArray(draft.tokens))draft.tokens=[];
// The skills installed where the agents run, once loaded; the open $ picker; the skills last in the composer.
let skillCat=null,skillsLoading=false,pick=null,pickDismissed=null,inComposer=[],pasting=false;

// The page title is right above the sheet; only a file other than the page's own index needs naming.
$('#where').textContent=pagePath==='index.html'?'':pagePath;
writeComposer(draft.text||'',draft.tokens);inComposer=draft.tokens.map(t=>t.name);syncSend();
if(viewing)$('#hint').textContent='Saved with version '+viewing+' until an agent picks it up.';
$('#upd').onclick=$('#reload').onclick=()=>location.reload();
// An old version links to the live page, or to the same file there while it still exists.
// Rechecked whenever the live page changes, since the file can go while this tab stays open.
let aimedAt;
function aimLatest(revision){
  if(!viewing||revision===aimedAt)return;aimedAt=revision;
  const v=$('#ver'),loose=/\.html?$/i.test(slug),live=base+'/files/'+encodeURIComponent(slug)+(loose?'':'/');
  if(!v.getAttribute('href'))v.href=live;
  if(loose||pagePath==='index.html')return;
  const file=live+pagePath.split('/').map(encodeURIComponent).join('/');
  fetch(file,{method:'HEAD',credentials:'same-origin',cache:'no-store'}).then(r=>{if(aimedAt===revision)v.href=r.ok?file:live}).catch(()=>{})}
if(viewing){$('#ver').hidden=false;showVersion();aimLatest(served.revision)}

// A read that stalls on a slow or relayed link gives up, so the sheet offers Retry instead of loading forever.
// Each timeout doubles the limit (up to 40 s) for the rest of the page's life, so a slow but working link loads a
// long thread every time instead of timing out every other load.
// Writes are left to finish: one cut off mid-way may still have been saved.
const READ_TIMEOUT_MS=10000,READ_TIMEOUT_MAX_MS=40000;
let readTimeout=READ_TIMEOUT_MS;
async function answer(r,cut){
  // A body cut off by the timeout is a failure, not an empty answer.
  const data=await r.json().catch(e=>{if(cut&&cut.aborted)throw e;return {}});
  if(!r.ok)throw Object.assign(new Error(data.message||'Request failed ('+r.status+')'),{status:r.status,code:data.error});
  return data;
}
// Pairing at a plain-HTTP address gives this key beside the cookie; see /api/pair in the server.
const writeKey=()=>{try{return localStorage.getItem('served-html-key')||''}catch(e){return ''}};
async function api(path,body){
  if(body)return answer(await fetch(base+path,{method:'POST',credentials:'same-origin',cache:'no-store',
    headers:{'Content-Type':'application/json','X-Served-Html':'1','X-Served-Html-Key':writeKey()},body:JSON.stringify(body)}));
  const stop=new AbortController(),limit=readTimeout;let timer;
  // The timer rejects by itself too, so a read ends even where an engine does not abort a body already arriving.
  const gaveUp=new Promise((_,fail)=>{timer=setTimeout(()=>{stop.abort();readTimeout=Math.min(limit*2,READ_TIMEOUT_MAX_MS);
    fail(new Error('The read timed out'))},limit)});
  try{
    return await Promise.race([fetch(base+path,{credentials:'same-origin',cache:'no-store',signal:stop.signal,headers:{'X-Served-Html-Key':writeKey()}})
      .then(r=>answer(r,stop.signal)),gaveUp]);
  }finally{clearTimeout(timer)}
}
// One refresh at a time. A call made while one runs gets the single next one, which starts when it ends, so it
// sees data from after the call and waits for at most two loads, however often the poll fires meanwhile.
let refreshing=null,queued=null;
function startRefresh(){refreshing=refreshOnce().finally(()=>{refreshing=null});return refreshing}
function refresh(){
  if(!refreshing)return startRefresh();
  return queued||(queued=refreshing.catch(()=>{}).then(()=>{queued=null;return refreshing||startRefresh()}));
}
async function refreshOnce(){
  try{
    // Both reads settle before this load ends, so a fast failure of one can't let the next load start beside the other.
    const got=await Promise.allSettled([api('/api/me'),api('/api/comments?page='+encodeURIComponent(slug))]);
    const failed=got.find(g=>g.status==='rejected');if(failed)throw failed.reason;
    const [m,t]=got.map(g=>g.value);
    me=m;loadSkills();comments=t.comments||[];loaded=true;loadedAt=Date.now();setNotice('');showState(t.state);thread=t;listening=!(t.state&&t.state.listening===false);refreshError=null;readUpto=(t.state&&t.state.read_upto)||0;
    latestVersion=t.version&&t.version.latest;latestRevision=t.version&&t.version.revision;
    noticeChange(latestRevision);showVersion();aimLatest(latestRevision);render();seenOnce(t.seen);
    if(landing){const l=landing;landing=null;show(l.id,l.find)}
  }catch(e){refreshError=loaded?'Could not refresh. Last updated '+clock(new Date(loadedAt))+'.':'Could not load comments.';setNotice(refreshError);render()}
  notify();
}
// Reading a reply completes the comment it answers, on every device and for the agents' pending list.
// Only a paired browser can say so; the server counts only replies up to the newest shown here.
function markRead(upto){
  const answered=comments.some(c=>c.author==='you'&&!c.handled&&!c.superseded_by&&comments.some(r=>r.author==='agent'&&r.reply_to===c.id&&r.id<=upto));
  if(!me.paired||!me.writable||upto<=readSent||!answered&&upto<=readUpto)return;
  readSent=upto;
  api('/api/read',{page:slug,upto}).then(r=>{readUpto=Math.max(readUpto,upto);if(r.completed&&r.completed.length)refresh()}).catch(()=>{readSent=0});
}
function notify(){for(const fn of listeners)try{fn(thread)}catch(e){console.error(e)}}
// Server errors are written for people; anything else is a network failure.
const reason=x=>x.code?x.message:x.status?'The server had a problem ('+x.status+').':'Could not reach the server.';

const clock=d=>d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
function fmt(ts){const d=new Date(ts*1000),now=new Date(),t=clock(d);
  return d.toDateString()===now.toDateString()?t:d.toLocaleDateString([], {month:'short',day:'numeric'})+' '+t}
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}

const expanded=new Set();let toggled=null;
// Long quotes and messages start clamped so one comment cannot push the rest of the thread away.
function clamped(tag,cls,text,key,chars,lines,tokens){
  const e=el(tag,cls);if(tokens&&tokens.length)e.append(...nodesFor(text,tokens));else e.textContent=text;
  if(text.length<=chars&&text.split('\n').length<=lines)return [e];
  const open=expanded.has(key);if(!open)e.classList.add('clamp');
  const more=el('button','more',open?'Show less':'Show more');more.type='button';more.setAttribute('aria-expanded',String(open));
  e.dataset.k=more.dataset.for=key;
  more.onclick=()=>{open?expanded.delete(key):expanded.add(key);toggled={key,top:e.getBoundingClientRect().top};render()};
  return [e,more];
}
function meta(c){
  const m=el('div','meta'),t=el('time',null,fmt(c.created)),d=new Date(c.created*1000);
  t.dateTime=d.toISOString();t.title=d.toLocaleString();
  m.append(el('span','who'+(c.author==='agent'?' agent':''),c.author==='agent'?agentName(c.agent)||'Agent':'You'),t);
  // A comment on an older version links to the page as it was then.
  if(c.version&&latestVersion&&c.version!==latestVersion){
    const at=c.path&&c.path!=='index.html'?c.path.split('/').map(encodeURIComponent).join('/'):'';
    const v=el('a','ver','on v'+c.version);v.href=base+'/v/'+encodeURIComponent(slug)+'/'+c.version+'/'+at;
    v.title='Open version '+c.version+' of '+latestVersion+', the page as it was when this was written';m.append(v)}
  return m;
}
// How far one of your comments got, like a messenger's receipts. Facts the server recorded, never a
// promise: a read comment's agent may have stopped since.
const STAGES={sent:1,delivered:2,read:3,replied:3,done:3};
function circle(cx,filled){return filled
  ?`<circle cx="${cx}" cy="8" r="7" fill="currentColor" stroke="var(--knock,#fff)" stroke-width="1.6"/><path d="M${cx-3} 8.2l2 2 3.9-4.1" fill="none" stroke="var(--knock,#fff)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>`
  :`<circle cx="${cx}" cy="8" r="6.3" fill="var(--knock,#fff)" stroke="currentColor" stroke-width="1.4"/><path d="M${cx-2.8} 8.2l1.9 1.9 3.7-3.9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>`}
function markSvg(stage){const filled=STAGES[stage]===3;
  return stage==='sent'?`<svg viewBox="-1 -1 18 18" aria-hidden="true">${circle(8,false)}</svg>`
    :`<svg viewBox="-1 -1 28 18" aria-hidden="true">${circle(8,filled)}${circle(18,filled)}</svg>`}
function receiptOf(c){
  if(!c||c.author!=='you'||c.superseded_by)return null;
  const r=c.receipt||{},reply=comments.find(x=>x.author==='agent'&&x.reply_to===c.id),who=k=>agentName(k)||'an agent';
  const stage=c.handled?'done':reply?'replied':r.read?'read':r.delivered?'delivered':'sent';
  const replier=reply&&(agentName(reply.agent)||'Agent');
  const label={sent:'Sent',delivered:'Delivered to '+who(r.delivered_by),read:'Read by '+who(r.read_by),replied:replier+' replied',done:'Done'}[stage];
  const steps=[['Sent',c.created]];
  if(r.delivered)steps.push(['Delivered to '+who(r.delivered_by),r.delivered]);
  if(r.read)steps.push(['Read by '+who(r.read_by),r.read]);
  if(reply)steps.push([replier+' replied',reply.created]);
  if(c.handled&&c.handled_at)steps.push(['Done',c.handled_at]);
  return {stage,label,steps,svg:markSvg(stage),nobody:stage==='sent'&&!listening&&!viewing};
}
function receiptEl(c,rc){
  const key='r'+c.id,open=expanded.has(key),b=el('button','rcpt '+rc.stage);b.type='button';
  b.setAttribute('aria-expanded',String(open));b.setAttribute('aria-controls','times-'+c.id);b.setAttribute('aria-label',rc.label+(open?'. Hide times':'. Show times'));b.dataset.for=key;
  const m=el('span','rmark');m.innerHTML=rc.svg;b.append(m,el('span',null,rc.label));
  b.onclick=()=>{open?expanded.delete(key):expanded.add(key);render()};
  return b;
}
function timesEl(c,rc){
  const d=el('dl','times');d.id='times-'+c.id;
  for(const [what,at] of rc.steps){const t=el('time',null,fmt(at));t.dateTime=new Date(at*1000).toISOString();const dd=el('dd');dd.append(t);d.append(el('dt',null,what),dd)}
  return d;
}
// Faster while one of your comments is on its way, so its marks move without a reload.
function repoll(){const open=host.hasAttribute('open'),ms=flight?(open?3000:10000):(open?6000:30000);if(ms!==pollMs)poll(ms)}

function render(){
  // Polling re-renders only on change, so scroll position and typed codes survive.
  const key=JSON.stringify(comments)+'|'+host.hasAttribute('open')+'|'+[...expanded]+'|'+loaded+$('#notice').hidden+'|'+latestVersion+'|'+listening;
  if(key===shown){renderComposer();return}
  shown=key;
  const aimed=aim&&!aim.opened&&comments.find(c=>c.id===aim.id);
  if(aimed){aim.opened=true;for(const k of ['t','q','a'])expanded.add(k+aim.id);
    // An answer's note folds after a few lines; the one with the words unfolds too.
    for(const k of Object.keys(aimed.answers||{})){const a=aimed.answers[k];
      if(a&&a.note&&aim.find&&findIn(String(a.note),aim.find))expanded.add('n'+aim.id+':'+k)}}
  const byId=new Map(comments.map(c=>[c.id,c]));
  const rootOf=c=>{let r=c,n=0;while(r.reply_to!=null&&byId.has(r.reply_to)&&n++<50)r=byId.get(r.reply_to);return r.id};
  const tops=comments.filter(c=>c.reply_to==null),replies=comments.filter(c=>c.reply_to!=null).map(c=>({...c,root:rootOf(c)}));
  const list=$('#list'),atEnd=list.scrollHeight-list.scrollTop-list.clientHeight<48,scrolled=list.scrollTop;
  const focused=root.activeElement&&list.contains(root.activeElement)&&root.activeElement.dataset.for;
  list.replaceChildren();
  if(!loaded){if($('#notice').hidden)list.append(el('div','empty','Loading comments…'))}
  else if(!tops.length)list.append(emptyState());
  for(const c of tops){
    const card=el('article','c'),head=meta(c);card.dataset.cid=c.id;
    const mine=replies.filter(r=>r.root===c.id);
    const rc=receiptOf(c);
    if(c.superseded_by){head.append(el('span','chip replaced','Replaced'));card.classList.add('replaced')}
    else if(rc)head.append(receiptEl(c,rc));
    card.append(head);
    if(rc&&expanded.has('r'+c.id))card.append(timesEl(c,rc));
    if(c.quote)card.append(...clamped('blockquote',null,c.quote,'q'+c.id,140,2));
    if(c.answers&&typeof c.answers==='object')card.append(...answerList(c));
    else card.append(...clamped('div','text',c.text,'t'+c.id,600,10,c.tokens));
    // What was asked for, not what ran: only the agent's reply can say that. Skills picked in the composer
    // show where they were written; an earlier composer's, under the text.
    if(!(c.tokens&&c.tokens.length)&&c.skills&&c.skills.length){const p=el('p','asked','Asked for');for(const n of c.skills)p.append(tokenEl(n));card.append(p)}
    for(const r of mine){
      const fresh=r.author==='agent'&&r.id>seenAtOpen,rep=el('div','reply'+(fresh?' new':'')),rm=meta(r);rep.dataset.cid=r.id;
      if(fresh)rm.append(el('span','fresh','New'));
      rep.append(rm,...clamped('div','text',r.text,'t'+r.id,600,10));card.append(rep);
    }
    // The outcome closes the thread, so it comes after the replies that led to it.
    if(c.outcome){const o=el('p','outcome');o.innerHTML='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3L13 4.5"/></svg>';o.append(el('span',null,c.outcome));card.append(o)}
    if(rc&&rc.nobody)card.append(el('p','nobody','No agent is waiting on this page.'));
    list.append(card);
  }
  const agent=comments.filter(c=>c.author==='agent').map(c=>c.id),lastAgent=Math.max(0,...agent);
  const seen=seenMark();unseen=agent.filter(id=>id>seen).length;threads=tops.length;
  const newest=loaded&&tops.filter(c=>c.author==='you'&&!c.superseded_by).pop(),nr=receiptOf(newest);
  flight=nr&&nr.stage!=='done'?nr:null;
  // Said once per change of your newest comment, not on load.
  const told=nr?newest.id+':'+nr.label:'';
  if(host.hasAttribute('open')&&toldFlight&&told!==toldFlight&&nr&&told.split(':')[0]===toldFlight.split(':')[0])$('#live').textContent=nr.label+'.';
  if(loaded)toldFlight=told;
  if(host.hasAttribute('open')){
    if(lastAgent>announced&&announced>=0)$('#live').textContent='New reply from '+(agentName(comments.filter(c=>c.author==='agent').pop().agent)||'the agent')+'.';
    announced=lastAgent;
    if(loaded&&!aim){store.set(seenKey,String(Math.max(lastAgent,seen===Infinity?0:seen)));markRead(lastAgent)}
  }
  const target=aim&&list.querySelector(`[data-cid="${aim.id}"]`),y=e=>e.getBoundingClientRect().top-list.getBoundingClientRect().top+list.scrollTop;
  const word=target&&markWord(target,aim.find);if(target)target.classList.add('hit');
  // Opening lands on the first new reply, else the newest comment; later renders keep the reader's place.
  // Like opening on a new reply: the comment it answers shows too, unless that would push it out of view.
  // A long message scrolls on to its marked words.
  if(target&&!aim.scrolled){aim.scrolled=true;jump=false;const card=target.closest('article');
    list.scrollTop=y(card&&y(target)-y(card)<list.clientHeight/2?card:target)-12;
    if(word){const w=word.getBoundingClientRect(),b=list.getBoundingClientRect();
      if(w.bottom>b.bottom-24)list.scrollTop+=w.top-b.top-list.clientHeight/3}}
  else if(jump&&tops.length){jump=false;const first=list.querySelector('.new');
    // Show the comment a new reply answers too, unless that would push the reply out of view.
    const card=first&&first.closest('article'),at=first&&(y(first)-y(card)<list.clientHeight/2?card:first);
    list.scrollTop=at?y(at)-12:list.scrollHeight}
  else list.scrollTop=atEnd?list.scrollHeight:scrolled;
  // A toggled message keeps its place on screen, and a re-render must not drop keyboard focus.
  if(toggled){const t=list.querySelector(`[data-k="${CSS.escape(toggled.key)}"]`),lt=list.getBoundingClientRect().top;
    if(t)list.scrollTop+=t.getBoundingClientRect().top-Math.max(toggled.top,lt+12);toggled=null}
  if(focused){const b=list.querySelector(`[data-for="${CSS.escape(focused)}"]`);if(b)b.focus({preventScroll:true})}
  updateFab();renderComposer();repoll();
}

const HOW={changed:'changed',confirmed:'confirmed',defaulted:'accepted by default',none:'proposed · not answered'};
// The questions, the answer picked, how, and any extra info. Long sets start with the first few;
// replaced sets are history, so they start folded.
function answerList(c){
  const rows=Object.keys(c.answers).map(k=>[k,c.answers[k]]).filter(([,a])=>a&&typeof a==='object'),key='a'+c.id,open=expanded.has(key);
  const list=el('ol','ans');list.dataset.k=key;
  const shown=open?rows:c.superseded_by?[]:rows.length<=5?rows:rows.slice(0,4);
  for(const [k,a] of shown){
    const li=el('li'),ans=el('span','a',String(a.label||a.value||''));
    ans.append(el('span','how '+(HOW[a.how]?a.how:''),HOW[a.how]||''));
    li.append(el('span','q',String(a.q||k)),ans);
    if(a.note)li.append(...clamped('div','note',String(a.note),'n'+c.id+':'+k,600,10));
    list.append(li);
  }
  const out=[el('h3',null,'Your answers'),list];
  if(c.superseded_by||rows.length>5){
    const more=el('button','more',c.superseded_by?(open?'Hide answers':'Show answers'):open?'Show fewer':'Show all '+rows.length+' answers');more.type='button';
    more.setAttribute('aria-expanded',String(open));more.dataset.for=key;
    more.onclick=()=>{open?expanded.delete(key):expanded.add(key);toggled={key,top:list.getBoundingClientRect().top};render()};out.push(more)}
  return out;
}

// The searched words inside the message, marked like the page's own find (or just the first of them,
// if the run is split up). Only what search reads counts: the words, quote, questions, picks and notes,
// not names, times or chips like Open; the message's replies are their own.
// Matched on the text as it is: lowercasing can change a string's length, and the offsets must fit the node.
function findIn(text,want){
  const m=new RegExp(want.replace(/[.*+?^${}()|[\]\\]/g,'\\$&').replace(/\s+/g,'\\s+'),'iu').exec(text);
  return m&&{at:m.index,len:m[0].length};
}
function markWord(target,find){
  if(!find)return null;
  for(const want of [find,find.split(/\s+/)[0]]){
    const walk=document.createTreeWalker(target,NodeFilter.SHOW_TEXT,{acceptNode:n=>{const p=n.parentElement,r=p.closest('.reply');
      return (!r||r===target)&&p.closest('.text,blockquote,.ans .q,.ans .a,.note')&&!p.closest('.how,.meta,button')?1:2}});
    for(let n;(n=walk.nextNode());){const m=findIn(n.data,want);if(!m)continue;
      const r=document.createRange();r.setStart(n,m.at);r.setEnd(n,m.at+m.len);
      if(window.CSS&&CSS.highlights&&window.Highlight)CSS.highlights.set('served-html-hit',new Highlight(r));
      return r}
  }
  return null;
}
function emptyState(){
  const e=el('div','empty');
  e.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>';
  e.append(el('b',null,'No comments yet'));
  if(me.paired&&me.writable)e.append(el('p',null,'Select text on the page to quote it, then say what should change. Replies from the agent show up here.'));
  return e;
}
const field=(text,input)=>{const l=el('label');l.append(el('span',null,text),input);return l};

function renderComposer(){
  const state=loaded+'|'+me.paired+'|'+me.writable;if(state===composerState)return;composerState=state;
  const box=$('#pairBox');box.replaceChildren();
  $('#form').hidden=!(loaded&&me.paired&&me.writable);
  if(!loaded||me.paired&&me.writable)return;
  if(!me.writable){const p=el('div','pair');
    p.append(el('h3',null,'Read-only here'),el('p',null,'Comments can be read at this address but not written. Open the page from its https:// link to comment.'));
    box.append(p);return}
  const p=el('form','pair');
  const intro=el('p');intro.append('Comments are only accepted from paired browsers. Ask the agent for a pairing code, or run ',el('code',null,'htmlserve.sh pair'),' on the machine serving these pages.');
  const code=el('input');code.id='code';code.placeholder='ABCD-EFGH';code.required=true;code.autocomplete='one-time-code';
  code.autocapitalize='characters';code.spellcheck=false;code.setAttribute('autocorrect','off');code.enterKeyHint='go';
  const name=el('input');name.required=true;name.autocomplete='off';name.enterKeyHint='go';
  name.value=/iPhone/.test(navigator.userAgent)?'iPhone':/iPad/.test(navigator.userAgent)?'iPad':/Mac/.test(navigator.userAgent)?'Mac':'Browser';
  const row=el('div','row');const btn=el('button','primary','Pair');btn.type='submit';row.append(el('span','hint','Codes expire after 10 minutes.'),btn);
  const err=el('div','err');err.hidden=true;err.setAttribute('role','alert');
  p.append(el('h3',null,'Pair this browser'),intro,field('Pairing code',code),field('Name for this browser',name),row,err);
  p.onsubmit=async e=>{e.preventDefault();btn.disabled=true;btn.textContent='Pairing…';err.hidden=true;
    try{
      // Tried before the code is spent: without storage the key would be lost.
      if(location.protocol==='http:')try{localStorage.setItem('served-html-key',writeKey())}
        catch(x){throw Object.assign(new Error('This browser blocks storage for this page, and pairing needs it.'),{code:'no_storage'})}
      const paired=await api('/api/pair',{code:code.value,label:name.value});
      if(paired.key)localStorage.setItem('served-html-key',paired.key);
      await refresh();
      // Paired from the page's own button (Pair to send): go back to it, where the draft still is.
      if(pairing)close();else $('#text').focus()}
    catch(x){err.textContent=reason(x);err.hidden=false;const f=x.code==='invalid_label'?name:code;f.focus();f.select()}
    finally{btn.disabled=false;btn.textContent='Pair'}};
  box.append(p);
}

// fresh: picked on the page just now, so the draft moves to what is on screen even if the words match.
function setQuote(text,fresh){if(text&&(fresh||text!==draft.quote))draft.at=readingNow();quote=text||null;$('#quote').hidden=!quote;$('#quoteText').textContent=quote?'“'+quote+'”':'';draft.quote=quote;saveDraft();renderNote()}

function syncSend(){const b=$('#send');b.disabled=sending||!composer().text.trim();b.textContent=sending?'Sending…':'Send'}
function showErr(m){const e=$('#err');e.textContent=m||'';e.hidden=!m}
// The agent rewrote the page while it was open: offer a reload instead of swapping it out mid-read.
// Drafts live in localStorage, so reloading loses nothing.
function noticeChange(revision){
  if(viewing||!served.revision||!revision)return;
  if(revision!==served.revision){changed=true;$('#upd').hidden=$('#updNote').hidden=false;$('#diff').hidden=true}
}
// Opening the page counts as seeing this version, on every paired browser. Opened after a newer
// version came out, the page offers what changed since the one you saw; Reload wins the slot.
let seenSent=false;
function seenOnce(seen){
  if(seenSent||viewing||!served.version||!me.paired||!me.writable||!seen)return;
  seenSent=true;
  const from=seen.since,to=served.version;
  if(from&&from<to)showChanges(from,to);
  api('/api/seen',{page:slug,version:to}).catch(()=>{seenSent=false});
}
function showChanges(from,to){
  const d=$('#diff');d.href=base+'/changes/'+encodeURIComponent(slug)+'/?from='+from+'&to='+to;
  $('#diffText').textContent='Updated since v'+from;d.hidden=changed;
  api('/api/changes?page='+encodeURIComponent(slug)+'&from='+from+'&to='+to).then(r=>{
    const n=(r.hunks||[]).length;if(n)$('#diffMore').textContent=n===1?'1 change':n+' changes'}).catch(()=>{});
}
function showVersion(){
  if(!viewing)return;const of=latestVersion&&latestVersion>=viewing?' of '+latestVersion:'';
  $('#verText').textContent='v'+viewing+of;$('#ver').setAttribute('aria-label','Viewing version '+viewing+of+'. Open the latest version')}
// What the server knows, never a guess about whether an agent is alive.
function showState(s){
  // The server names the holder by the gallery's rule, so a finished thread stops naming it.
  const holder=s&&s.holder;
  // A live claim outranks an earlier Done: an agent picked the page up again.
  const done=!!(s&&s.done_at&&!s.claimed_by);
  const text=!s?'':holder?'Picked up by '+agentName(holder)+' at '+fmt(s.claimed_at):done?(s.done_reason?'Done: '+s.done_reason:'Done'):'';
  $('#pstate').hidden=!text;$('#pstate').classList.toggle('done',done);$('#pstateText').textContent=text;
}
function setNotice(m){$('#notice').hidden=!m;$('#noticeText').textContent=m||''}
// A draft belongs to the page as it was when you started it, even after a reload into a newer version;
// a new quote moves it to what you are reading now.
const readingNow=()=>({version:viewing||served.version,seen:viewing?null:served.revision});
function saveDraft(){
  const c=composer();draft.text=c.text;draft.tokens=c.tokens;const keep=draft.text||draft.quote;
  if(!keep)draft.at=null;else if(!draft.at)draft.at=readingNow();
  store.set(draftKey,keep?JSON.stringify(draft):null)}

// Non-modal on purpose: the page stays scrollable and selectable, so a new selection can become the quote.
// iOS sizes vh by the largest viewport, so with Safari's bars or the keyboard showing, the bottom of the
// sheet, where the comment box is, can sit off screen. Keep the sheet inside what is actually visible.
const vv=window.visualViewport;
// On a short screen (a phone with its keyboard up) the sheet takes all of it, scrolls as a whole once the
// thread has shrunk away, and keeps the comment box and Send in view.
function fit(){
  if(!vv)return;const sheet=$('#sheet');
  sheet.style.setProperty('--cap',(vv.height<520?vv.height:vv.height*.82)+'px');
  sheet.style.setProperty('--below',Math.max(0,Math.round(innerHeight-vv.offsetTop-vv.height))+'px');
  if(host.hasAttribute('open')&&atBottom)requestAnimationFrame(showComposer);
}
// Follow the comment box only while the reader is already at it, so a pan or a keyboard resize never
// undoes scrolling up to the thread or Close.
let atBottom=true;
function showComposer(){const sheet=$('#sheet');if(sheet.scrollHeight>sheet.clientHeight+1)sheet.scrollTop=sheet.scrollHeight}
$('#sheet').addEventListener('scroll',()=>{const s=$('#sheet');atBottom=s.scrollTop+s.clientHeight>=s.scrollHeight-2},{passive:true});
$('#text').addEventListener('focus',()=>{atBottom=true;requestAnimationFrame(showComposer)});
if(vv)for(const type of ['resize','scroll'])vv.addEventListener(type,()=>{fit();placePick()});
function open(){
  fit();host.setAttribute('open','');try{$('#sheet').show()}catch(e){}$('#fab').setAttribute('aria-expanded','true');
  if(selection)setQuote(selection,true);else setQuote(draft.quote);selection='';updateFab();
  seenAtOpen=seenMark();announced=-1;jump=!aim;shown='';render();
  atBottom=!aim;if(aim)$('#close').focus({preventScroll:true});else{focusOnOpen();requestAnimationFrame(showComposer)}
  refresh();pollMs=0;repoll();
}
// Open Comments at one message (a search hit), reading it in place: no keyboard, nothing marked read.
function show(id,find){
  aim={id:Number(id),find:find||null};
  if(host.hasAttribute('open')){shown='';render();$('#close').focus({preventScroll:true})}else open();
}
// Focus moves synchronously, inside the tap, so iOS opens the keyboard when the composer gets it.
// A phone keyboard would cover the thread, so it only opens when there is something to write.
function focusOnOpen(){
  const fine=window.matchMedia&&window.matchMedia('(pointer:fine)').matches,text=$('#text'),code=$('#pairBox input');
  const target=!$('#form').hidden&&(fine||quote||composer().text)?text:code&&fine?code:$('#close');
  target.focus({preventScroll:true});
}
function close(){
  // Paired for the page's own button, focus stays where the page put it.
  const back=!pairing;pairing=false;aim=null;if(window.CSS&&CSS.highlights)CSS.highlights.delete('served-html-hit');host.removeAttribute('open');try{$('#sheet').close()}catch(e){}$('#fab').setAttribute('aria-expanded','false');
  pollMs=0;showErr('');render();updateFab();queueRise();if(back)$('#fab').focus({preventScroll:true});
}
// Closed, the sheet still polls slowly so the unread badge notices agent replies.
function poll(ms){pollMs=ms;clearInterval(pollTimer);pollTimer=setInterval(()=>{if(!document.hidden&&!refreshing)refresh()},ms)}

// Skills: typing $ looks through the skills installed where the agents run; picking one puts it in the
// text as a token. Only a picked token asks for a skill: typed or pasted $words stay plain text.
function loadSkills(){
  if(skillCat||skillsLoading||!me.paired||!me.writable)return;skillsLoading=true;
  // A $query typed while the list loads opens it once the list arrives, or fails to.
  api('/api/skills').then(r=>{skillCat=new Map((r.skills||[]).map(s=>[s.name,s]))})
    .catch(()=>{}).finally(()=>{skillsLoading=false;renderPick()});
}
// The caret or selection inside the composer, through the shadow root on every engine.
function caret(){
  const s=document.getSelection(),box=$('#text');let r=null;
  if(s&&s.getComposedRanges){try{r=s.getComposedRanges({shadowRoots:[root]})[0]}catch(e){try{r=s.getComposedRanges(root)[0]}catch(e){}}}
  if(!r){const t=root.getSelection?root.getSelection():s;r=t&&t.rangeCount?t.getRangeAt(0):null}
  return r&&box.contains(r.startContainer)&&box.contains(r.endContainer)?r:null;
}
function select(node,from,to,toNode=node){(root.getSelection?root.getSelection():document.getSelection()).setBaseAndExtent(node,from,toNode,to)}
function pickAt(){
  const box=$('#text'),r=caret();
  // Without the list, as when it failed to load, a name can still be picked as typed.
  const cat=skillCat||(skillsLoading?null:new Map());
  if(sending||!cat||!r||!r.collapsed||root.activeElement!==box||r.startContainer.nodeType!==3)return null;
  const node=r.startContainer,m=/(^|[\s(])\$([a-z0-9_:-]*)$/.exec(node.data.slice(0,r.startOffset));
  if(!m)return null;
  const start=m.index+m[1].length,after=node.data[r.startOffset];let prev=node.previousSibling;
  while(prev&&prev.nodeType===3&&!prev.data.split(ANCHOR).join(''))prev=prev.previousSibling;
  if(after!==undefined&&!/[\s.,;:!?)]/.test(after))return null;
  if(!start&&prev&&prev.nodeType===3&&!/[\s(]$/.test(prev.data))return null;
  if(pickDismissed&&pickDismissed.node===node&&pickDismissed.start===start)return null;
  const q=m[2],rank=s=>s.name.startsWith(q)?0:s.name.includes(':'+q)?1:s.name.includes(q)?2:3;
  const items=[...cat.values()].filter(s=>rank(s)<3).sort((a,b)=>rank(a)-rank(b)||a.name.localeCompare(b.name));
  // The list only knows what is installed where it can look; any name a comment can ask for may be picked as typed.
  if(isName(q)&&!cat.has(q))items.push({name:q,typed:true});
  return items.length?{node,start,end:r.startOffset,items}:null;
}
// The server's rule for a name a comment can ask for.
const isName=s=>s.length<=64&&/^[a-z][a-z0-9_-]*(?::[a-z][a-z0-9_-]*)?$/.test(s);
function renderPick(){showPick(pickAt())}
function showPick(p){
  const was=pick&&pick.items[pick.i],ul=$('#pick'),box=$('#text');
  pick=p;ul.hidden=!p;box.setAttribute('aria-expanded',String(!!p));
  if(!p){ul.replaceChildren();box.removeAttribute('aria-activedescendant');return}
  p.i=Math.max(0,was?p.items.findIndex(s=>s.name===was.name):0);
  ul.replaceChildren(...p.items.map((s,i)=>{
    const li=el('li');li.id='pick-'+i;li.setAttribute('role','option');li.append(tokenEl(s.name));
    const about=s.typed?'Use as typed: not found on this machine':s.about;if(about)li.append(el('span','about',about));
    // Picked on a tap, so a finger can still scroll the list; the press never takes focus from the
    // composer, so a phone keeps its keyboard.
    li.onmousedown=e=>e.preventDefault();li.onclick=()=>choose(i);return li}));
  placePick();if(pick)paintPick();
}
// The list sits by the query being typed, in the part of the sheet on screen: above the query's first line,
// as a phone's keyboard takes the room below, or below its last line when not one row fits above or a
// desktop has twice the room there. It closes once the query is out of sight.
function placePick(){
  if(!pick)return;const ul=$('#pick'),box=$('#text'),gap=4;let lines=[];
  try{const q=document.createRange();q.setStart(pick.node,pick.start);q.setEnd(pick.node,pick.end);lines=[...q.getClientRects()].filter(r=>r.height)}catch(e){}
  const s=$('#sheet').getBoundingClientRect(),b=box.getBoundingClientRect(),f=ul.parentNode.getBoundingClientRect();
  const top=Math.max(s.top,vv?vv.offsetTop:0),bottom=Math.min(s.bottom,vv?vv.offsetTop+vv.height:innerHeight);
  const first=lines[0],last=lines[lines.length-1];
  if(!first||first.top<Math.max(top,b.top)-1||last.bottom>Math.min(bottom,b.bottom)+1)return closePick();
  ul.style.maxHeight='';const want=Math.min(ul.scrollHeight,ul.getBoundingClientRect().height),row=ul.firstElementChild.offsetHeight+10;
  const above=first.top-gap-top,below=bottom-last.bottom-gap,fine=window.matchMedia&&matchMedia('(pointer:fine)').matches;
  const side=above<row||fine&&below>=2*above?'below':'above',room=side==='above'?above:below;
  if(room<row)return closePick();
  ul.dataset.side=side;ul.style.maxHeight=Math.floor(Math.min(want,room))+'px';
  if(side==='above'){ul.style.top='auto';ul.style.bottom=(f.bottom-first.top+gap)+'px'}
  else{ul.style.bottom='auto';ul.style.top=(last.bottom+gap-f.top)+'px'}
}
function paintPick(){
  const ul=$('#pick');[...ul.children].forEach((li,i)=>li.setAttribute('aria-selected',String(i===pick.i)));
  $('#text').setAttribute('aria-activedescendant','pick-'+pick.i);
  const li=ul.children[pick.i];if(li.offsetTop<ul.scrollTop)ul.scrollTop=li.offsetTop;
  else if(li.offsetTop+li.offsetHeight>ul.scrollTop+ul.clientHeight)ul.scrollTop=li.offsetTop+li.offsetHeight-ul.clientHeight;
}
function closePick(){if(pick)showPick(null)}
// The token and the space after it replace the typed $query in one of the editor's own commands, so one
// undo takes the pick back, apart from the typing before and after it.
function choose(i){
  const p=pick,box=$('#text');if(!p||sending)return;const name=p.items[i].name;
  const after=p.node.data[p.end]!==undefined?p.node.data[p.end]:p.node.nextSibling&&p.node.nextSibling.nodeType===3?p.node.nextSibling.data[0]:undefined;
  const rest=document.createRange();rest.setStart(p.node,p.end);rest.setEnd(box,box.childNodes.length);
  // The newline that only gives an empty last line its height is the end of the message.
  const space=after===undefined||!/\s/.test(after)||rest.toString().split(ANCHOR).join('')==='\n'&&!rest.cloneContents().querySelector('[data-skill]');
  closePick();box.focus({preventScroll:true});select(p.node,p.start,p.end);preAnchor();
  document.execCommand('insertHTML',false,'<span class="tok new" contenteditable="false" data-picked data-skill="'+name+'">'+name+'</span>'+(space?' ':''));
  const t=box.querySelector('[data-picked]');
  if(t){
    t.removeAttribute('data-picked');
    // Engines may leave the caret inside the uneditable token; typing goes after it.
    if(!space){const n=t.nextSibling;if(n&&n.nodeType===3)select(n,0,0);else{const k=[...t.parentNode.childNodes].indexOf(t)+1;select(t.parentNode,k,k)}}
  }
  edited();
}
// Whatever the browser did while editing, the box holds only text, line breaks and tokens.
function tidy(){
  const box=$('#text');
  for(const t of box.querySelectorAll('[data-skill]')){
    if(t.contentEditable!=='false')t.contentEditable='false';t.removeAttribute('style');
    if(t.textContent!==t.dataset.skill)t.textContent=t.dataset.skill;t.title='Skill: '+t.dataset.skill;
  }
  for(const e of box.querySelectorAll('*'))if(!e.dataset.skill&&!e.closest('[data-skill]')&&e.tagName!=='BR'&&!BLOCK.test(e.tagName))e.replaceWith(...e.childNodes);
  for(const e of box.querySelectorAll('[style]'))if(!e.dataset.skill)e.removeAttribute('style');
}
// Plain text in place of the selection, as one step of the editor's undo. insertText would turn each line
// break into a block of its own; as markup the text keeps its newlines. A final newline shows no line, so
// at the end of the box one more follows it, unless the box already ends in a newline: engines keep that
// one, though they drop a <br> left there for height. Anchors from a kill stay out: anchor() would take them
// out behind the undo stack's back, and undo would then remove a character too many.
function insert(text){
  preAnchor();let r=caret();const box=$('#text');if(!r)return;text=bare(text.replace(/\r\n?/g,'\n'));
  // As for typing: a selection that starts right after an anchor is replaced from before it.
  const from=!r.collapsed&&beforeAnchor(r.startContainer,r.startOffset);if(from){select(from[0],from[1],r.endOffset,r.endContainer);r=caret()}
  // Engines keep a final <br> with an anchor before it, which would add a line; a selection up to it takes it.
  {
    let n=r.endContainer.nodeType===3?(r.endContainer.data.slice(r.endOffset).split(ANCHOR).join('')?null:r.endContainer.nextSibling):r.endContainer.childNodes[r.endOffset];
    while(n&&n.nodeType===3&&!n.data.split(ANCHOR).join(''))n=n.nextSibling;
    const k=n&&n.tagName==='BR'&&!n.nextSibling&&n.parentNode===box?[...box.childNodes].indexOf(n):-1;
    if(k>=0&&!r.collapsed){select(r.startContainer,r.startOffset,k+1,box);r=caret()}
    else if(k>=0&&n!==r.endContainer.childNodes[r.endOffset]){select(box,k,k);r=caret()}
  }
  const rest=document.createRange();rest.setStart(r.endContainer,r.endOffset);rest.setEnd(box,box.childNodes.length);
  const tail=rest.cloneContents();let end=box;
  while(end.lastChild&&!(end.dataset&&end.dataset.skill)){end=end.lastChild;while(end.nodeType===3&&!end.data&&end.previousSibling)end=end.previousSibling}
  const last=text.endsWith('\n')&&!tail.textContent.split(ANCHOR).join('')&&tail.querySelectorAll('br').length<=1&&!tail.querySelector('[data-skill]')
    &&!(end.nodeType===3&&end.data.endsWith('\n'));
  const was=bare(box.textContent);
  document.execCommand('insertHTML',false,(last?text+'\n':text).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'));
  if(last){madeOpen.push(was+'\0'+bare(box.textContent));if(madeOpen.length>100)madeOpen.shift()}
  // The caret goes on the new last line, before the newline that only gives it height; WebKit leaves it after.
  const c=last&&caret();if(!c)return;let n=c.endContainer,o=c.endOffset;
  if(n.nodeType!==3&&n.childNodes[o-1]&&n.childNodes[o-1].nodeType===3){n=n.childNodes[o-1];o=n.data.length}
  if(n.nodeType===3&&n.data[o-1]==='\n'&&n.data[o-2]==='\n')select(n,o-1,o-1);
}
function insertPlain(text){closePick();if(sending)return;pasting=true;try{insert(text)}finally{pasting=false}edited()}
function edited(){
  saveDraft();syncSend();syncBlank();renderNote();
  const now=composer().tokens.map(t=>t.name),gone=inComposer.filter(n=>!now.includes(n)),added=now.filter(n=>!inComposer.includes(n));
  if(gone.length||added.length)$('#live').textContent=[...added.map(n=>'Added skill '+n+'.'),...gone.map(n=>'Removed skill '+n+'.')].join(' ');
  inComposer=now;
}
// A send begun by an earlier composer is retried exactly as it was first sent: same id, text and
// request, so a copy whose receipt was lost is found instead of posted twice.
function earlierRetry(c){
  const a=draft.attempt,at=draft.at||readingNow();
  if(!a||a.v===2||c.tokens.length||a.quote!==quote||a.version!==at.version)return null;
  return (a.v===1?a.text===c.text:a.text===c.text.trim())?a:null;
}
function renderNote(){
  const a=earlierRetry(composer()),n=$('#skillNote');n.hidden=!a;
  n.textContent=!a?'':a.v===1?'This finishes an earlier send, with the skills it asked for then. Change the text to send a new comment instead.'
    :'This finishes a send from before skills could be picked, so it asks for none. Change the text to send a new comment instead.';
}

$('#fab').onclick=open;$('#close').onclick=close;$('#dropQuote').onclick=()=>setQuote(null);
const editor=$('#text');
// The editor's own commands skip beforeinput, so every path that edits checks sending itself.
editor.addEventListener('beforeinput',e=>{
  if(sending){e.preventDefault();return}let r,t;if(/^(delete|historyRedo)/.test(e.inputType))endedOpen=!!openEnd();
  if(e.inputType==='historyRedo')redoFrom=$('#text').textContent;
  // The box is plain text: no formatting, and text with line breaks keeps them as text, not as new blocks.
  // WebKit sends such text straight after typing in parts, its breaks as paragraphs; those stay its own.
  if(/^format/.test(e.inputType))e.preventDefault();
  else if(e.inputType==='insertText'&&!e.isComposing&&/[\r\n]/.test(e.data||'')){e.preventDefault();insertPlain(e.data)}
  // Chromium yanks into blocks of its own, and as typing over a selection after an anchor would.
  else if(e.inputType==='insertFromYank'){e.preventDefault();if(e.data)insertPlain(e.data)}
  // Text typed over a selection that starts right after an anchor would land after it, and anchor() taking the
  // anchor out then would move the text under Chromium's undo, which kept the first character. The edit takes it.
  else if(e.inputType==='insertText'&&!e.isComposing&&(r=caret())&&!r.collapsed&&(t=beforeAnchor(r.startContainer,r.startOffset))){
    e.preventDefault();select(t[0],t[1],r.endOffset,r.endContainer);document.execCommand('insertText',false,e.data||'');
  }
  // A delete right beside a token takes the token, not just an anchor next to it.
  else if(/^delete(Content|Word)Forward$/.test(e.inputType)&&(r=caret())&&r.collapsed&&(t=tokenAfter(r.startContainer,r.startOffset))){
    e.preventDefault();const [n,o]=edgeOf(t,true);select(r.startContainer,r.startOffset,o,n);document.execCommand('delete');
  }
  else if(/^delete(Content|Word)Backward$/.test(e.inputType)&&(r=caret())&&r.collapsed&&(t=tokenBefore(r.startContainer,r.startOffset))){
    e.preventDefault();const [n,o]=edgeOf(t,false);select(n,o,r.startOffset,r.startContainer);document.execCommand('delete');
  }
  // Undo and redo replay the engine's own steps at the offsets they were made at, so nothing goes in before them.
  else if(!/^history/.test(e.inputType))preAnchor(/^delete/.test(e.inputType));
});
// The box's last text, when it ends in a newline with nothing after it: no line shows for that newline.
function openEnd(){
  let n=$('#text').lastChild;while(n&&n.nodeType===3&&!n.data.split(ANCHOR).join(''))n=n.previousSibling;
  return n&&n.nodeType===3&&n.data.split(ANCHOR).join('').endsWith('\n')?n:null;
}
// A delete that takes all that followed the last newline, such as a token alone on the last line, leaves
// that line with no height, so the caret and what is typed next join the line above. A newline of its own
// gives the line back, and the caret goes before it unless a drag moved it elsewhere. So does a redo that
// takes text out and puts no line break in, as a redo of such a delete does, but not a redo of a replace by
// text ending in a newline: that brings back the newline insert() gave it, which madeOpen remembers.
let endedOpen=null,redoFrom='';const heights=new WeakSet(),madeOpen=[];
const breaks=s=>s.split('\n').length,bare=s=>s.split(ANCHOR).join('');
function redoTookOut(){
  const now=$('#text').textContent;
  return now.length<redoFrom.length&&breaks(now)<=breaks(redoFrom)&&!madeOpen.includes(bare(redoFrom)+'\0'+bare(now));
}
function keepLastLine(moveCaret){
  const was=endedOpen;endedOpen=null;if(was!==false||!openEnd())return;
  const h=document.createTextNode('\n');heights.add(h);$('#text').append(h);if(moveCaret)select(h,0,0);
}
// WebKit splits a line that starts with a token into a block that starts with a <br>, a line the text never had.
function leadBreak(){
  for(const b of $('#text').querySelectorAll('*')){
    const f=b.firstChild;if(!BLOCK.test(b.tagName)||!f||f.nodeName!=='BR')continue;
    let n=f.nextSibling;while(n&&n.nodeType===3&&!bare(n.data))n=n.nextSibling;
    if(n&&n.nodeType===1&&n.dataset.skill)f.remove();
  }
}
// Chromium's undo puts deleted text and tokens back at the end of the box, after such a newline, which then
// stands between them and the line they came from: it goes, once something is back after it.
function afterUndo(){
  for(const h of [...$('#text').childNodes].filter(n=>heights.has(n)&&n.data.split(ANCHOR).join('')==='\n')){
    let n=h.nextSibling;while(n&&n.nodeType===3&&!n.data.split(ANCHOR).join(''))n=n.nextSibling;
    if(n&&!(n.nodeType===1&&n.tagName==='BR'))h.data=h.data.replace('\n','');
  }
}
// A composition over a selection holding a token fails in Chromium: the caret ends up inside the token and no
// compositionend comes, so typing stops. The selection goes first, the way a delete takes it.
editor.addEventListener('compositionstart',()=>{
  const r=!sending&&caret(),x=r&&!r.collapsed&&document.createRange();
  if(x){x.setStart(r.startContainer,r.startOffset);x.setEnd(r.endContainer,r.endOffset)}
  if(x&&x.cloneContents().querySelector('[data-skill]')){const [a,ao]=outside(r.startContainer,r.startOffset),[b,bo]=outside(r.endContainer,r.endOffset,true);select(a,ao,bo,b);preAnchor(true);endedOpen=!!openEnd();document.execCommand('delete')}
  inComposition=true;
});
editor.addEventListener('compositionend',()=>{inComposition=false;anchor();settle()});
editor.addEventListener('input',e=>{
  tidy();if(e.inputType==='historyUndo')afterUndo();if(e.inputType==='insertParagraph')leadBreak();if(/^delete/.test(e.inputType||'')||e.inputType==='historyRedo'&&redoTookOut())keepLastLine(e.inputType!=='deleteByDrag');anchor();settle();
  // Typing opens the list; editing keeps it in step once open. Pasted text never opens it, and a new $
  // opens it again where Escape closed one.
  const typed=!sending&&!pasting&&/^insert(Text|CompositionText)$/.test(e.inputType||'');
  if(typed&&(e.data||'').includes('$'))pickDismissed=null;
  if(typed||pick)renderPick();
  edited();
});
editor.addEventListener('paste',e=>{e.preventDefault();insertPlain(e.clipboardData?e.clipboardData.getData('text/plain'):'')});
// The part of the message a selection covers, each token in it whole as its $name.
function covered(r){const s=serialize(editor,[[r.startContainer,r.startOffset],[r.endContainer,r.endOffset,true]]);return s.text.slice(s.at[0],s.at[1])}
let dragging=false;
// A drag carries the message it covers; within the box the engine moves it, as that plain text.
editor.addEventListener('dragstart',e=>{
  const r=caret();if(!r||r.collapsed||!e.dataTransfer)return;const t=covered(r);dragging=true;
  e.dataTransfer.setData('text/plain',t);
  e.dataTransfer.setData('text/html','<span style="white-space:pre-wrap">'+t.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')+'</span>');
});
editor.addEventListener('dragend',()=>{dragging=false});
editor.addEventListener('drop',e=>{
  if(dragging&&!sending)return;
  const t=e.dataTransfer&&e.dataTransfer.getData('text/plain');e.preventDefault();if(!t||sending)return;
  const at=document.caretPositionFromPoint&&(()=>{try{return document.caretPositionFromPoint(e.clientX,e.clientY,{shadowRoots:[root]})}catch(x){return null}})();
  editor.focus({preventScroll:true});if(at&&editor.contains(at.offsetNode)){const [n,o]=outside(at.offsetNode,at.offset);select(n,o,o)}
  insertPlain(t);
});
// Copied out, a token is its $name: pasted back it is plain text, like anything else pasted. A cut takes
// out what was copied, so a token partly selected goes whole.
for(const type of ['copy','cut'])editor.addEventListener(type,e=>{
  const r=caret();if(!r||r.collapsed||!e.clipboardData)return;
  e.preventDefault();e.clipboardData.setData('text/plain',covered(r));
  if(type==='cut'&&!sending){const [a,ao]=outside(r.startContainer,r.startOffset),[b,bo]=outside(r.endContainer,r.endOffset,true);select(a,ao,bo,b);preAnchor(true);endedOpen=!!openEnd();document.execCommand('delete')}
});
editor.addEventListener('blur',closePick);
// A click or tap on a token puts the caret at its nearer edge: engines would select it whole, so typing
// replaced it, or put the caret inside it, where typing does nothing.
editor.addEventListener('click',e=>{
  const t=e.target.closest&&e.target.closest('[data-skill]');
  if(t&&editor.contains(t)&&e.detail<=1&&!e.shiftKey&&!e.altKey&&!e.metaKey&&!e.ctrlKey){
    const r=t.getBoundingClientRect(),[n,o]=edgeOf(t,e.clientX>r.left+r.width/2);select(n,o,o);
  }
  if(pick)renderPick();
});
document.addEventListener('selectionchange',()=>{if(root.activeElement===editor)settle()});
editor.addEventListener('scroll',placePick,{passive:true});
$('#sheet').addEventListener('scroll',placePick,{passive:true});
addEventListener('resize',placePick);
editor.addEventListener('keyup',e=>{if(pick&&/^(Arrow(Left|Right)|Home|End)$/.test(e.key))renderPick()});
renderNote();
$('#retry').onclick=async()=>{const b=$('#retry');b.disabled=true;b.textContent='Retrying…';await (refreshing||refresh());b.disabled=false;b.textContent='Retry';
  if($('#notice').hidden&&root.activeElement===b)focusOnOpen()};
editor.onkeydown=e=>{
  // No key takes the caret out of the box while it has focus, as WebKit's ArrowDown once did into the page.
  const was=!e.isComposing&&caret();
  if(was)setTimeout(()=>{if(root.activeElement===editor&&!caret())select(was.startContainer,was.startOffset,was.endOffset,was.endContainer)});
  if(sending&&e.key==='Enter'){e.preventDefault();return}
  // Safari can send the Enter that confirms an IME conversion after compositionend, as keyCode 229.
  const composing=e.isComposing||e.keyCode===229;
  if(pick&&!composing){
    if(/^Arrow(Up|Down)$/.test(e.key)){e.preventDefault();pick.i=(pick.i+(e.key==='ArrowDown'?1:pick.items.length-1))%pick.items.length;paintPick();return}
    if(e.key==='Enter'&&!e.metaKey&&!e.ctrlKey||e.key==='Tab'&&!e.shiftKey){e.preventDefault();choose(pick.i);return}
    // Escape closes the list only, not the sheet, and leaves what was typed as plain text.
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();pickDismissed={node:pick.node,start:pick.start};closePick();return}
  }
  if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();closePick();$('#form').requestSubmit();return}
  // Forward from an anchor goes past its token in one press, not over the anchor alone, and a selection's moving
  // end steps over an anchor either way. Ctrl+F is the Mac's other ArrowRight.
  const r=/^Arrow(Left|Right)$|^f$/.test(e.key)&&!e.altKey&&!e.metaKey&&!composing&&caret();
  if(r){
    const back=!r.collapsed&&document.getSelection().direction==='backward';
    const [bn,bo,fn,fo]=back?[r.endContainer,r.endOffset,r.startContainer,r.startOffset]:[r.startContainer,r.startOffset,r.endContainer,r.endOffset];
    const t=(e.key==='ArrowRight'&&!e.ctrlKey&&(e.shiftKey||r.collapsed)||mac&&e.ctrlKey&&!e.shiftKey&&e.key==='f'&&r.collapsed)&&tokenAfter(fn,fo);
    if(t){e.preventDefault();const [n,o]=edgeOf(t,true);if(e.shiftKey)select(bn,bo,o,n);else select(n,o,o);return}
    // The engine extends on from there.
    const p=e.key==='ArrowLeft'&&e.shiftKey&&!e.ctrlKey&&beforeAnchor(fn,fo);if(p)select(bn,bo,p[1],p[0]);
  }
  // Ctrl+K kills to the end of the line, where WebKit's stops after a token. Over a selection the engine kills
  // just that, into its kill ring for Ctrl+Y, so the selection goes to the line end first.
  // The anchors the kill's beforeinput would add go in first, as they would shift a line end given as a box offset,
  // and the kill starts after them, as a yank of one elsewhere would leave an anchor that anchor() takes out.
  let k=mac&&e.ctrlKey&&e.key==='k'&&!e.shiftKey&&!e.altKey&&!e.metaKey&&!composing&&!sending&&caret(),l=k&&k.collapsed&&lineEnd(k.startContainer,k.startOffset);
  if(l&&l.token){preAnchor(true);k=caret();l=lineEnd(k.startContainer,k.startOffset);const a=afterAnchors(k.startContainer,k.startOffset);select(a[0],a[1],l.at[1],l.at[0]);return}
  // One kind of line break, whatever the engine would make of Enter.
  // insertLineBreak puts two in beside a token.
  if(e.key==='Enter'&&!composing){e.preventDefault();insert('\n')}
};
$('#form').onsubmit=async e=>{
  // Sent exactly as written, with the skills picked in it.
  e.preventDefault();closePick();if(sending)return;const c=composer();if(!c.text.trim())return;
  const earlier=earlierRetry(c),a=draft.attempt,at=draft.at||readingNow();
  if(!earlier&&(!a||a.v!==2||a.text!==c.text||JSON.stringify(a.tokens)!==JSON.stringify(c.tokens)||a.quote!==quote||a.version!==at.version))
    draft.attempt={v:2,text:c.text,tokens:c.tokens,quote,version:at.version,client_id:uid()};
  saveDraft();
  const sent=draft.attempt,mark=sent.v===2?{v:2,tokens:sent.tokens}:sent.v===1?{v:1,not:sent.not||[]}:null;
  sending=true;syncSend();editor.setAttribute('aria-readonly','true');showErr('');
  const fromButton=root.activeElement===$('#send');
  try{
    await api('/api/comments',{page:slug,path:pagePath,text:sent.text,quote,client_id:sent.client_id,version:at.version,seen:at.seen,
      ...(mark?{skills:mark}:{})});
    // Input that could not be refused while sending, such as an IME composition, is kept as a new draft.
    if(JSON.stringify(composer())===JSON.stringify(c)){
      writeComposer('',[]);inComposer=[];draft={text:'',quote:null,attempt:null,tokens:[]};store.set(draftKey,null);setQuote(null);
    }else{draft.attempt=null;saveDraft();renderNote()}
    await refresh();
    $('#list').scrollTop=$('#list').scrollHeight;
    // An empty composer disables Send, which would strand keyboard focus on it.
    if(fromButton)editor.focus({preventScroll:true});
  }catch(x){
    if(x.status===401){me.paired=false;composerState='';renderComposer()}
    if(x.status===409)draft.attempt=null;
    const m=reason(x);showErr(m+(/kept/.test(m)?'':' Your text is kept; try again.'));
  }finally{sending=false;editor.removeAttribute('aria-readonly');syncSend()}
};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&host.hasAttribute('open'))close()});

// Tapping the button can clear a mobile selection, so the last one is remembered.
// The pill counts comments; unread replies get their own label so the number never reads as unread.
function updateFab(){
  const isOpen=host.hasAttribute('open'),has=!!selection&&!isOpen,unread=!!unseen&&!isOpen&&!has,fab=$('#fab');
  fab.classList.toggle('sel',has);fab.classList.toggle('unread',unread);
  $('#fabLabel').textContent=has?'Comment on selection':unread?(unseen>1?'New replies':'New reply'):'Comment';
  // Your newest comment's marks stand in for the count until it is done.
  const mark=fab.querySelector('.rmark');mark.hidden=!flight;$('#count').hidden=!threads||!!flight;$('#count').textContent=String(threads);
  if(flight){mark.className='rmark '+flight.stage;if(mark.dataset.stage!==flight.stage){mark.innerHTML=flight.svg;mark.dataset.stage=flight.stage}}
  $('#fabCount').textContent=(threads?`, ${threads} ${threads>1?'comments':'comment'}`:'')+(flight?`, your newest: ${flight.label}`:'');
}
// A page's own bottom bar (DECIDE's answer bar, say) keeps its controls: the button rides above it.
let riseFrame=0;
// Both bottom corners are probed: the pills sit on the left, the button on the right.
function rise(){
  riseFrame=0;const vh=innerHeight,w=document.documentElement.clientWidth;let top=vh;
  for(const x of [40,w-40]){
    const hit=document.elementsFromPoint(x,vh-8).find(e=>e!==host&&!/^served-html-/.test(e.id));
    for(let a=hit;a&&a!==document.body&&a!==document.documentElement;a=a.parentElement){
      if(!/^(fixed|sticky)$/.test(getComputedStyle(a).position))continue;
      const r=a.getBoundingClientRect();if(r.height<vh/2&&r.bottom>=vh-2)top=Math.min(top,r.top);break;
    }
  }
  $('#dock').style.setProperty('--rise',Math.max(0,Math.round(vh-top))+'px');
}
const queueRise=()=>{if(!riseFrame)riseFrame=requestAnimationFrame(rise)};
addEventListener('scroll',queueRise,{passive:true});addEventListener('resize',queueRise);
// Selections inside the sheet (the composer, a thread message) are edits, not quotes.
let pointerInSheet=false,pageDownAt=0,fieldFocusAt=0;
document.addEventListener('pointerdown',e=>{pointerInSheet=e.composedPath().includes(host);if(!pointerInSheet)pageDownAt=performance.now()},true);
for(const type of ['focusin','keydown'])root.addEventListener(type,e=>{if(/^(TEXTAREA|INPUT)$/.test(e.target.tagName)||e.target.isContentEditable)fieldFocusAt=performance.now()});
// Only what the page itself says is quotable: not text in its form fields or editable areas,
// and not our own injected controls.
function quotable(){
  const s=document.getSelection();if(!s||!s.rangeCount)return '';
  // Look through shadow roots too: a field in another shadow root shows up here as its host element.
  let a=document.activeElement;
  if(a&&a!==host){
    while(a.shadowRoot&&a.shadowRoot.activeElement)a=a.shadowRoot.activeElement;
    if(/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)||a.isContentEditable)return '';
  }
  const n=s.anchorNode,e=n&&(n.nodeType===1?n:n.parentElement);
  if(!e||e.closest('[id^="served-html-"],[contenteditable]:not([contenteditable="false"])'))return '';
  return s.toString().replace(/\s+/g,' ').trim();
}
document.addEventListener('selectionchange',()=>{
  // Typing in the composer or pair form is editing, unless the page was touched since:
  // iOS keeps the field focused while you select page text.
  const field=document.activeElement===host&&root.activeElement;
  if(pointerInSheet||field&&(/^(TEXTAREA|INPUT)$/.test(field.tagName)||field.isContentEditable)&&pageDownAt<fieldFocusAt)return;
  const t=quotable();
  if(t){
    const q=Array.from(t).slice(0,1000).join('');
    // With the sheet open, a new selection becomes the quote right away.
    if(host.hasAttribute('open'))setQuote(q,true);else{selection=q;updateFab()}}
  else setTimeout(()=>{if(!quotable()){selection='';updateFab()}},400);
});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});

// A page's own script sends structured answers (a DECIDE page) through the same thread, pairing and checks.
// Each submission keeps its own id until it is delivered, so a lost response never posts it twice
// and another tab's send never takes it over. Memory stands in where storage is blocked.
const answersKey='served-html:answers:'+slug+'/'+pagePath, attempts={};
const fingerprint=s=>{let a=0x811c9dc5,b=0x9747b28c;for(let i=0;i<s.length;i++){const c=s.charCodeAt(i);a=Math.imul(a^c,0x01000193)>>>0;b=Math.imul(b^c,0x5bd1e995)>>>0}return a.toString(36)+'.'+b.toString(36)+'.'+s.length};
// attempt(fp) reads its id, attempt(fp,id) keeps it, attempt(fp,null) forgets it; a week is plenty for a retry.
function attempt(fp,id){
  let m=null;try{m=JSON.parse(store.get(answersKey)||'null')}catch(e){}
  if(!m||typeof m!=='object'||Array.isArray(m))m={};
  const week=Date.now()-7*864e5;
  for(const k of Object.keys(m))if(!(m[k]&&typeof m[k].id==='string'&&m[k].at>week))delete m[k];
  if(id===undefined){const a=attempts[fp]||m[fp];return a&&a.id}
  if(id===null){delete attempts[fp];delete m[fp]}else attempts[fp]=m[fp]={id,at:Date.now()};
  store.set(answersKey,Object.keys(m).length?JSON.stringify(m):null);
}
async function sendAnswers({text,response,answers}={}){
  if(viewing)throw Object.assign(new Error('Answers are sent from the live page. Open the latest version to answer.'),{code:'not_live'});
  const fp=fingerprint(JSON.stringify([text,response,answers]));
  const client_id=attempt(fp)||uid();
  attempt(fp,client_id);
  try{
    const r=await api('/api/comments',{page:slug,path:pagePath,text,response,answers,client_id,seen:served.revision});
    // Delivered: sending the same answers again is a new submission (to replace newer ones), not a retry.
    attempt(fp,null);await refresh();return r.comment;
  }catch(x){
    if(x.status===401){me.paired=false;composerState='';renderComposer();notify()}
    if(x.code==='conflict')attempt(fp,null);
    if(x.code==='stale_page'){changed=true;$('#upd').hidden=$('#updNote').hidden=false;notify()}
    // No status: the request may have been saved, and only a retry with the same id can tell.
    throw Object.assign(new Error(reason(x)),{status:x.status,code:x.code||(x.status?undefined:'unconfirmed')});
  }
}
window.served={
  send:sendAnswers,
  // fn(thread) after every refresh, and once now if the thread is already loaded.
  onThread(fn){listeners.push(fn);if(thread||refreshError)Promise.resolve().then(()=>fn(thread))},
  state:()=>({ready:loaded,paired:!!me.paired,writable:!!me.writable,live:!viewing,page:slug,path:pagePath,viewing,
    revision:served.revision,version:served.version,latest:{version:latestVersion,revision:latestRevision},changed,error:refreshError}),
  open(){if(!host.hasAttribute('open'))open()},
  // How far one of your comments got: {stage, label, svg, nobody}, or null. The marks use currentColor and --knock.
  receipt(id){const r=receiptOf(comments.find(c=>c.id===id));return r&&{stage:r.stage,label:r.label,svg:r.svg,nobody:r.nobody}},
  show,
  pair(){pairing=true;if(!host.hasAttribute('open'))open();const c=$('#pairBox input');if(c)c.focus()}
};
(document.body||document.documentElement).appendChild(host);
dispatchEvent(new Event('served:ready'));
rise();addEventListener('load',queueRise);refresh();poll(30000);
})();
