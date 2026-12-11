# Motion exhibits

A motion exhibit is a drawing that plays: it shows **order or change**, which a still drawing
hides. Every moving part is something the reader can name: a step, a route, a state.

## When to use one

- **Every flow, sequence of calls, before/after and state diagram moves**, on any page: SHOW,
  DECIDE, PICK, a report. If you leave one still, say which and why when you hand the page over.
- **What moves must be something the reader can name**: a step being taken, a request
  travelling its route, a thing changing state, a bar growing to its value. Dashes crawling
  along every arrow, pulsing boxes and things fading in as you scroll are decoration. They do
  not count, and they tire the eye.
- **Each kind of drawing has its kind of motion.** A flow gets a traveller that goes step by
  step. A map of parts builds itself in reading order. A drawing that answers "what if" is one
  the reader drives. A before and after switches views, and a state diagram moves a token.
  The five ready-made exhibits do these; start there.
- **You may build your own motion** when it shows the point better: a chart that grows, a
  mock-up that plays a tap. Your own motion keeps five things: the still picture shows
  everything; it plays once when the reader reaches it and never loops by itself; it has
  pause and play, reachable without scrolling; Reduce Motion stops it; labels stay 13px or more
  on a phone.
- **A short film** is for when the user asks for one, or for a story longer than about eight
  steps. It sits beside the page as a file (`<video controls preload="none" poster="…">`), with
  a still picture shown before it plays, never starting on its own, and the narration as text
  under it. The stepped drawing still goes on the page.
- Tables, screenshots, storyboard frames and Mermaid diagrams stay still. Draw a flow or a
  state diagram as SVG so it can move.

## Build one

1. Copy from [../templates/motion.html](../templates/motion.html) the markup of the exhibit you
   need; the template's comments define every attribute. A DECIDE page built from its template
   already has the motion CSS block and the motion script. On any other page copy those two as
   well, and the exhibit CSS block: the colour tokens and `figure.exhibit`.
2. Replace the example drawing with yours, keeping its classes and attributes. Draw it by
   [drawing.md](drawing.md). Each line between parts is one path, drawn in the direction of
   travel: `class="w route"`, or `class="w back"` for an answer. Keep those lines in the
   drawing's own coordinates, outside any group with a `transform`: the script reads positions
   as written. Draw their arrowheads as drawing.md says (the script adds them only to the older
   `path.wire`). A pin or a `data-land` mark must not carry a `transform` itself, or it pops in
   from the corner: place it with its coordinates, or put `data-land` on an outer `<g>` around a
   part that is moved into place.
3. Write the words: one line per step, piece or stretch in `ol.steps`. The bar shows the
   current line, and the list under the drawing is the whole story for a reader who never
   presses Play.

Done when the still drawing reads on its own, and every line belongs to exactly one step, edge
or transition.

| The reader asks | Exhibit | Markup |
|---|---|---|
| What happens, in order? | stepper: a traveller goes step by step | `.mx.stepper`, `g.st[data-step]`, `data-land`, `data-shake` and `data-part` |
| How is it built? | builds: the map appears in reading order | `.mx.builds`, `g[data-beat]`, `li[data-beat]` |
| What if it happens here? | drive: the reader drags a marker | `.mx.drive`, `data-edges`, `data-y`, `data-tag`, `[data-zone]` |
| What changed? | views: Before, After, What changed | `.mx.views`, `g.e[data-edge][data-in]`, `data-routes-*` |
| What can happen over time? | states: a token moved by the real events | `.mx.states`, `.node[data-s]`, `.e[data-from][data-to]`, `button[data-go]` |

## How it should move

The script does this for the ready-made exhibits. Hold your own motion to the same.

- **One thing carries the story.** The same traveller goes on from step to step for as long as
  each step starts where the last one ended. A new dot for every step connects nothing.
- **First it arrives, then the part reacts, then the reader reads.** Mark what reacts:
  `data-land` on a mark in a step makes it appear when the traveller arrives, and
  `data-shake="A"` on a step makes the part marked `data-part="A"` shake its head.
- **Slow enough to follow.** About 150 units a second, 0.7 to 1.5 seconds a line, then about
  half a second to land and one to two seconds to read. The script sets this from the length
  of the line and of the step's words.
- **The path stays behind.** A route is drawn as the traveller goes along it, so the reader
  sees where it has been. An answer (`back`) fades in dotted.
- **What moves is something the reader can name.** No pulsing, no dashes crawling, nothing
  that loops.

## What the script guarantees

Keep these when you change the script or its CSS; they are why the exhibits work.

- **At rest, the whole picture.** A stepper draws every step, views open on *What changed*
  (`data-view="diff"`), and states show the token on the starting state. A screenshot, a print
  and a reader who never presses Play all see everything.
- **It plays once when the reader reaches it.** A stepper, a map that builds and a marker to
  drive start by themselves when half the drawing has been on screen for half a second: one
  exhibit at a time, the top one first. An exhibit never loops and never starts a second time
  by itself. It waits while it is off the screen or the tab is hidden. After anything the
  reader does to it, it is theirs: nothing automatic happens to it again.
- **The controls ride along.** The script puts a bar above the drawing that stays at the top
  of the screen while the drawing is in view: play or pause, a line to drag through time,
  back, next, the whole drawing, and the current step in words. With a mouse the step buttons
  are dim while it plays; on a phone they show while it is paused. A tap on the drawing pauses
  or plays. The bar asks for `top:8px` only: the page server moves a pinned bar down by its
  header, so never add `--served-html-top` to it.
- **Views flow.** Dots run along the current view's routes while the drawing is on screen, with
  a Pause button.
- **Reduce Motion** (the iPhone and Mac setting; CSS `prefers-reduced-motion`): nothing plays by
  itself. Play shows each step's result in turn; steps, views and states still switch, at
  once. Nothing glides and no dots run.
- **An exhibit is set up when it is first shown.** One inside a closed `<details>`, or the
  drawing meant for the other screen size (`wide-only`, `phone-only`), waits until it has a
  size, so two versions of one drawing can sit in the same box.

## Size

Draw for the screen the drawing needs, not for the phone. One unit is one pixel: say the
`viewBox` width on the figure, `<figure class="exhibit" style="--w:640">` for a drawing 640
units wide, and it is never shown bigger than it was drawn. Without `--w` the box is 480px at
most. How a drawing looks (line weights, text sizes, colour, parts) is in
[drawing.md](drawing.md).

On a phone the box is about 358px wide (about 328px on a 360px phone), and labels stay 13px or
more there. Never shrink a wide drawing to fit. Three cases:

- **A drawing up to 360 units wide just fits** a phone 390px or wider. On a 360px phone its
  13-unit words show at about 12px; draw it 330 units wide or less if that phone matters.
- **A wider drawing slides.** Put its `<svg>` in `<div class="swipe">` inside the `.mx`. It keeps
  its size and slides sideways in its own box, starting at its left edge; the controls stay put
  above it, and the script adds a line that says to swipe. Good when the drawing reads left to
  right.
- **Or the phone gets its own drawing.** Draw the same thing again upright, 360 units wide or
  less, as a second exhibit in the same figure: `class="mx stepper wide-only"` and
  `class="mx stepper phone-only"`. The switch is at 700px. Good when the reader must see the
  whole at once.

A box narrower than the drawing shrinks it, labels included. Draw for the box: a PICK card
leaves about 260px at 360px. A drawing in the drawing sheet's style (`svg.d`) keeps its 13 and
14-unit words, so give it a narrower drawing of its own there. `--label` sets the words of an
older drawing (`.actor`, `.box`, `.node`, and the words on a `.st` or `.e`), and the words of a
`.node` in any drawing, which are also centred and semibold: `<div class="mx stepper"
style="--label:15.5px">` for a 300-wide drawing, 16.5px for 320. Give a label that a wire or
line crosses `class="on-wire"`; it gets a halo in the colour behind the drawing (`--bg`: the
page, unless the exhibit sits on a panel and sets it).

## Check before handing over

- Capture the page with `scripts/frames.mjs` at 390px and at 1440px, light and dark. It renders
  with Reduce Motion on, so the captures show the rest frame: every step, label and arrow must
  read. The motion script logs a console warning for any label under 13px, which frames.mjs
  prints as `page: …`; fix every one.
- The captures cannot show motion. To see a moment of a stepper or a map, add a frame whose
  step sets the time line and tells it so:
  `var b = document.querySelector('.mx.stepper input[type=range]'); b.value = 3000; b.dispatchEvent(new Event('input'))`.
  Look at two or three moments: the traveller on its way, a part reacting, the end.
- Add a frame that presses a state button once and one that moves a marker
  (`dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight', bubbles: true}))` on
  `.marker`), and check that the new state and the new stretch are lit.
