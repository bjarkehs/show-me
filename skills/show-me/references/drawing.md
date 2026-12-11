# Drawings

How a drawing on a show-me page looks: a flow, a map of parts, a timeline, a state diagram. The
numbers here come from measuring many drawings that looked heavy because they were
shown bigger than drawn, with lines thicker than the letters and every label large and bold.

Copy the drawing CSS block and the parts you need from
[../templates/drawing.html](../templates/drawing.html). It also holds five worked drawings. The
block uses the exhibit colour tokens (`--ink`, `--mute`, `--paper`, `--panel`, `--sunk`,
`--decide`, `--proposed`, `--defaulted`): a DECIDE page has them; on any other page copy the
exhibit CSS block from [../templates/motion.html](../templates/motion.html) too, or give your
own tokens those names. A wide drawing that slides or has a phone twin also needs the motion CSS
block (`.swipe`, `.wide-only`, `.phone-only`) and the motion script, which adds the swipe line,
even when nothing in it moves.

## Two ways to draw

- **Picture is the main way.** Each part is drawn as the thing it is (a browser, a phone, a
  person, a store, a queue, a terminal), with its name beside it, not inside a box. The path the
  drawing is about is one coloured route through the parts.
- **Fine line is the fallback**, `<svg class="d line">`: thin outlined boxes, nothing filled, one
  colour for the path that matters. Use it when the parts have no shape of their own (steps of a
  rule, states, functions, tests), or when you cannot draw a part in six strokes and no part on
  the sheet fits.
- One way per drawing. A page can hold both.

## Size

- **One unit is one pixel.** Pick the `viewBox` width the content needs, write it on the figure
  as `style="--w:360"`, and the drawing is never shown bigger than that. A 300-unit drawing in a
  450px box makes every line and label 1.5 times too big; that was the main cause of the heavy look.
- A drawing up to 360 units wide scales to a phone 390px or wider (on a 360px phone its words
  show at about 12px). A wider one slides in its own box
  (`.swipe`) or gets an upright version for the phone. Never shrink it to fit.

## Lines

| Line | Units | Class |
|---|---|---|
| Outline of a pictured thing, and the ink lines on it | 1.5 | `.thing`, `.ink` |
| Connector between parts | 1.5 | `.w` |
| The route the drawing is about, at most two | 2.5 | `.w.route` |
| An answer coming back | 1.5, dotted | `.w.back` |
| Axis, divider, guide | 1, grey | `.w.hair` |
| A road on a timeline | 4, and 6 for the stretch that matters | `.road`, `.road.main` |
| Everything in a Fine line drawing | 1, and 2 for emphasis | `svg.d.line` |

- Nothing else is thicker than 2.5. All ends and corners are round. Bends in a route have a
  radius of 12, in a thin line 6.
- **Arrowheads are open, 6 units long**, drawn with the line's own stroke, as
  `<path class="hd">` right after its line. A route that ends in a thing, a station or a stop
  mark needs none. Never a filled triangle.
- A line never crosses a label. Move the label or stop the line short.

## Words

- Two sizes only: a **name** is 14 units and semibold (`.n`), everything else is 13 (`.s` makes
  it grey). No capitals, no bold except names.
- A label is a word or three, 24 characters at most, and a part carries three lines at most. A
  sentence belongs in the `figcaption`. Aim for under 150 characters in the whole drawing.
- Words are never coloured. Put a coloured mark beside them.
- The only numerals that take colour are step numbers beside their route (`.k`) and the white
  numbers in pins.

## Colour

- Ink, grey and the page colour do nearly all the work.
- A colour is a role, set with a class on a line, a mark or a group: `c-go` (the path this
  drawing is about), `c-ok` (works, lands), `c-no` (refused, stops), `c-wait` (not yet).
- Colour goes on lines, marks, dots and slots. Never fill a box with a tint and outline it in
  the same colour. One pale wash (`.wash`) per drawing at most.

## Boxes and groups

- In a Picture drawing a part is its picture; it gets no box. In a Fine line drawing a part is
  an outline with no fill. Never a fill and an outline together around words.
- A group is drawn as what it is: a window, a screen, a tray. If it is nothing you can picture,
  use a bracket down its left side. Never a box in a box in a box.

## Layout

- Put everything on a 4-unit grid. Equal parts get equal sizes.
- In a vertical Picture drawing the route runs down x = 44, pictures sit on it in a 40-unit
  column, and names start at x = 84.
- Keep 12 units or more between a label and any line.

## Numbers and pins

- A numbered pin is 18 units across with a 13-unit numeral (`.pin`), red for a finding
  (`.pin.hot`). Set it after the words it marks, never on top of them.

## A new picture

Draw it in a 40 by 40 cell, in six strokes or fewer, 1.5 units thick, round corners, a soft body
(`.thing`) with ink lines on it (`.ink`). One idea per picture. No logos of real products. Place
a part with `<g transform="translate(X Y)">`; keep the lines between parts outside any moved
group, because the motion script reads their positions as written.

## Before you hand over

Capture the page at 390px and 1440px, light and dark, and look at the drawing: no label under
13px, no line through a word, nothing bigger than it was drawn.
