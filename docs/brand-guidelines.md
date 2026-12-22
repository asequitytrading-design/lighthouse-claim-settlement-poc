# Brand and accessibility rules for the web UI

Every change to the web UI follows these rules. They apply the client's brand guidelines (edition September 2024) to this application,
in our own words. The document itself, its logos and its pictures are the client's and never go into this public repository; ask the Lead
for it. Where it says nothing (dark theme, errors, dense tables) the rule here is ours and is marked **ours**.

Status: **done** in the code, **planned** with its board item, **ask** = needs the client's brand team.

## 1. Name and mark

| Rule | Status |
|---|---|
| The client's logo, monogram, tagline and product icons are used only as files supplied by the client, unchanged, and only when the Lead has their approval. Never redraw, recolour, crop, shade or combine them | done: the app contains none |
| The platform's own name and mark need approval: new product names by the client's corporate marketing, internal identities by its corporate brand team. Until then they are for demonstrations only | ask |
| Our mark never looks like theirs: no dots above letters, no letters in their lettering, never joined with their logo | done |
| If both ever appear together: the client's first, a vertical divider, same visual size, on one line | done |
| Minimum size 24 px for our mark next to the name (16 px as the browser tab icon); clear space around it of at least a quarter of its height (**ours**) | done |

The name and mark come from `web/src/brand.tsx` (`PRODUCT`, `Mark`); the browser tab uses `web/src/assets/nebula.svg`. People read *Nebula*;
commands, settings, tables, headers and packages keep *lighthouse*.

## 2. Colour

Colours come only from the tokens in `web/src/index.css`; a component never holds a colour value. Use the Tailwind names below.

| Token | Light | Dark (**ours**) | Use |
|---|---|---|---|
| `accent` | blue `#015294` | light blue `#b9d4e9` | titles, links, main buttons, the selected item |
| `ink`, `muted` | `#2e2e2e`, `#525252` | `#f6f8fa`, `#cccccc` | text, secondary text |
| `sunken`, `selected`, `line` | `#f6f8fa`, `#e3f4fc`, `#dfe7ec` | `#26495f`, `#26495f`, `#525252` | quiet areas, selection, dividers |
| `control` | slate `#5e88a1` | `#8993a4` | borders of form fields |
| `rule` | sky `#00a6d7` | same | the short bar above a page title; decoration only |
| `ok` | green `#0a6a36` | `#b6d890` | passed, ready, approved |
| `warn` | orange `#b75d24` | `#f8d08a` | needs attention |
| `bad` | red `#a01e21` | `#ecb2b0` | errors, blocked, rejected |
| `chart-1` to `chart-8` | blue, teal, orange, slate, green, sky, dark slate, olive | lighter steps | series in charts, in this order |

- Bright sky, teal, green, lime, orange and gold are never text: they do not reach 4.5:1 on white. Text in orange only on white.
- Text on a coloured button is `text-on-accent`, never `text-white`.
- **Ask:** the client's red belongs to its illustration colours. We use its dark red for errors only, because orange alone cannot tell an
  error from a warning. The light red of the dark theme is not a brand colour.
- Flat colours: no gradients, patterns or coloured shadows.

## 3. Type

- Open Sans, served by the app itself (no request to a font host); Arial only as fallback. Code uses the system's fixed-width font.
- Weights 300 (page titles), 400 (text), 600 (emphasis), 700 (group headings in capitals).
- Nothing smaller than 12 px (`text-xs`).
- A page title is light, blue and has the short bar above it: `Page` does this; don't style titles by hand.

## 4. Icons and pictures

- Line icons with round ends and corners in the text colour or the accent. One icon set: `lucide-react`. **Ask:** the guidelines name Font
  Awesome for utility icons; ours follow the same drawing rules, and changing the set is one board item if the client wants it.
- An icon that stands for an insurance product is the client's own product icon or none.

### Actions on one thing (ours, X-46)

| Action | Icon | Asks first |
|---|---|---|
| Edit | `Pencil` | no |
| Share | `Share2` | opens the dialog |
| Clone, copy to a new one | `Copy` | opens the dialog |
| Retire, archive | `Archive` | always |
| Delete, remove, revoke | `Trash2` (`X` to end a share) | always |
| Move to another organization (superadmins, UM4) | `ArrowRightLeft` | always |
| Open (its page or details) | `Eye` (`OpenButton`) | no |
| Open in MLflow (new tab) | `ExternalLink` (`MlflowLink`) | no |
| Review the evidence and decide | `ClipboardCheck` | no |
| Run evaluation | `FlaskConical` | no |
| Open to publish | `Rocket` | no |
| Cancel a background job (Activity, Q5) | `CircleStop` | always |
| Change in Prompt Scorer Studio | `Sparkles` | no |

- A table whose rows have actions names that column **Actions**, visibly (X-48).
- They are `IconButton` (`ui.tsx`) in lists, cards, dialogs and page headers, in this order. The icon stands alone; its name shows on hover
  and on keyboard focus and is read out, and in a list it names the thing ("Retire my_prompt"). One that cannot be used says why.
- Buttons inside a dialog keep their words: the confirmation says exactly what it does ("Retire prompt", never "OK").
- What cannot be taken back, or ends something for others, asks with `ConfirmDialog` (`Confirm.tsx`): what happens, what stands in the
  way and what to do first, what else changes. The confirm button stays off until the check has answered.
- No question for what is not saved yet: a record marked for deletion can be undone until the new version is saved.
- `tests/test_brand_rules.py` fails for a text button of these actions, for a call that does not ask, and for a route without `/impact`.
- The star drawing in the banner of Home is our own, flat, in brand colours and beside the text, never behind it; no other page has one. **Ask** with the mark.
- Illustrations explain something and are flat; they are never a background. Photos need a licence and show real situations; today there are none.

## 5. Words

- Kind, active, concrete: say what happened, what it means and the next step. No jargon, no blame, no vague promises.
- Labels start with a verb, in sentence case. Errors follow ADR-023.
- Marketing or public pages carry the client's copyright line in its current wording, at 12 px or more. The app is an internal tool and
  shows none. **Ask** before anything is shown to the public.

## 6. Accessibility: WCAG 2.1, level AA

| Rule | How | Status |
|---|---|---|
| Text 4.5:1, large text and field borders 3:1 | tokens, `tests/test_brand_rules.py` | done |
| Colour is never the only sign | every status has a word; charts have a legend and a table or tooltip | done: charts have *Show as table* |
| Visible focus | `:focus-visible` in `index.css`; never remove an outline without a replacement | done |
| Links are underlined | `btn.link` | done |
| Native elements first: `button`, `a`, `nav`, `main`, `header`, `label`; a role only when no element fits | review | done |
| Everything works with the keyboard; a table row that opens something has a real link or button in its first cell | `RowButton` | done |
| Disabled controls are out of the tab order | the `disabled` attribute | done |
| Every control has a name, and the name contains its visible text | `label`, `aria-label` | done |
| A skip link is the first thing on the page | `SkipLink` | done |
| Pictures with a meaning have a text alternative, others are hidden (`aria-hidden`) | review | done |
| A field with a maximum length says so when it is reached | `maxLength` on the field; the app frame says it | done |
| Dialogs keep and return the focus; messages are announced | `Modal`, `ErrorNotice`, `announce` | done |
| Usable at 200 % zoom and 320 px width, and with reduced motion | `index.css`, layout | done on five main pages |
| The page title names the page | `Page`, `usePageTitle` | done |

An automated check finds only part of the problems. Before a release someone also goes through the main flows with the keyboard alone and
with a screen reader.

## 7. Before a UI pull request

1. Colours, sizes and buttons only from the tokens and `ui.tsx`.
2. `pytest tests/test_brand_rules.py`, `npm run lint`, `npm run build`; with the local app running also
   `A11Y_DIST=dist npm run a11y` (every page in both themes, 320 px width, keyboard basics; needs Google Chrome).
3. The changed page once with the keyboard alone, in the light and the dark theme, at 1440 px and at 200 % zoom.
