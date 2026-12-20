# The shared parts of the web app

The look is the user's own design (Google Stitch, 20 Dec 2026). Colours, sizes, letters and distances are defined once, in
`src/index.css`; everything with more than one class to it is a part in this folder. Use them, do not draw a second one.

**From the design's code to ours.** The class names are the same, without `light-`: `bg-light-surface-container-low
rounded-lg p-gutter-md` there is `bg-surface-container-low rounded-lg p-gutter-md` here. A size is always a pair:
`font-title text-title-md` (size, line and weight come together, no `font-bold` beside it).

| Letters | For | Pair |
|---|---|---|
| Rounded | page names, card names, names of medicines and people | `font-headline text-headline-lg` / `-md`, `font-title text-title-lg` / `-md` |
| Outfit | clock times and large numbers, always with `tabular-nums` | `font-display text-display-lg-mobile`, or with a smaller size |
| The phone's own | everything else: sentences, buttons, badges, and every free text (chats, notes, summaries): each rare character in the rounded letters loads a file of 60 kB | `font-body text-body-lg` / `-md`, `font-label text-label-lg` / `-md` / `-sm` |

| Part | When |
|---|---|
| `Frame` | Around every page: top bar, menu. Behind the login `Layout.tsx` does it (what your route has at the top: `useBar`); a page outside uses `<Frame back=…>` itself. A new page goes into the one list `lib/pages.ts`, and stands in the tab bar's menu, the menu of a wide screen and the first page's tiles. A page in which one wrong tap would end something takes the menu away meanwhile: `useMenuAway(true)`. A page starts with its `PageTitle`. A step inside a page (one person, the camera) has `back.step`: the same pill then goes one step back, like the phone's own key. |
| `PageTitle`, `SectionTitle` (`Heading`) | The page's name with one `Badge` and one line; a part of a page, with "see all" on the right. |
| `Button` | Every button and every link that looks like one (`to`). `look`: `dose` takes a medicine · `filled` the one main thing of the screen · `strong` the page's own main thing beside a dose (Add a medicine) · `outlined` the other answer · `leave` log out, stop, delete: it opens a ConfirmWindow · `danger` the yes in that window · `small` three on a card (refill, change, stop), `smallNow` the one of them that is wanted now · `link` words only. `className` is for its place, never its look. `asleep` while a button has only just come up under the finger (`useSettled`). |
| `Badge` | A state in a few words with its drawing. A sentence is a `Notice`. |
| `Notice` | A sentence to know, an error after a press (`tone="error" role="alert"`), with one `link` Button as `action`. |
| `Card`, `Panel`, `Fact` | A thing of the page; the grey box with its facts inside it; one fact with its drawing. `soft` (grey) for what is over or holds white boxes, `edge="now"` for the one in hand, `raised` for the page's most important one, `tight` for one of a list. `as="button"`: the whole card is pressed, one of a list to choose from (`aria-pressed` and `edge="now"` on the chosen one). |
| `Row` | A line of a list: record, settings menu, family. With `to` or `onClick` the whole row is pressed; with `fold` it opens more under itself ("Details"); `below` stays in sight under the line; `edge` for the few that stand out. |
| `Tile` | A page behind a square, on the first page. |
| `Disc`, `Icon` | A drawing on its round ground (`face`: a mood, drawn larger); a drawing alone. Always beside a word. More drawings: `node tools/icons.mjs name`. |
| `Steps`, `Choices` (`Steps`) | Where one is in a task (shows only); one of a few views or filters (pressed; `white` in a grey card). |
| `TextField`, `Field`, `INPUT` | A line to type; a label, help and error around any other control with the class `INPUT`. |
| `SwitchRow`, `Switches`, `Tick` | An on/off setting; around several of one card, with a line between them; a box to tick or one of several choices. |
| `FoldCard`, `Fold`, `FormEnd` | Something rarely needed behind its name, as a card of its own (its state in a few words: `help`; with `open` and `onOpen` the page decides what stands open) or inside a card; the end of a long form that stays in sight (`page` when the form is a page, not a window). A `FoldCard` loads when it is first opened, and closing only hides it: a form or a request in it goes on (`fresh`: it only reads, and reads again at each opening). `Fold` and `Row`'s `fold` hold facts only, read again at each opening. |
| `Week`, `DayMark`, `DayPick` | Seven days; the one drawing of what became of a day (`lib/record.ts` decides which); seven days to choose one of. |
| `Bubble` | What somebody said in a chat, and `below` it what is known about these words, a line each; `look` for words that raised the alarm or were never said aloud. |
| `ConfirmWindow`, `useQuestion`, `useConfirm` | "Are you sure?" before anything that cannot be taken back, never the browser's `confirm()`. The window waits for the answer: `useQuestion` (`ask`, `send`, `leave`) knows which thing and which press an answer belongs to, never the page itself. The window goes as soon as "yes" is pressed: `onNo`, or `useConfirm` in the middle of an action (`if (!await ask(…)) return;`). |
| `Dialog`, `FormWindow`, `Sheet` | Any other window; a long form (its name and the way out stay in sight); a choice from the bottom of a phone, where nothing is asked (the menu). The phone's back key closes a `Sheet`, and the page under it stays. Another kind of window can have that too: `back` on `Window` in `Dialog.tsx`; then every button that closes it uses the `close` it is given, never `onClose`, and a `<Link>` in it has `replace`. |
| `Loading`, `Empty`, `Failed` (`States`) | Instead of a page or a part while it is read, when there is nothing, when it could not be read. |
| `Xiaoci` | The picture of 小慈. |

Beside this folder: a dose's state is always a `DoseBadge` (drawing and colour `lib/dose-look.ts`, words `lib/dose-words.ts`), the
medicine to take is a `MedicinePanel`, doses that became the same are said together (`lib/dose-groups.ts`), the drawing and colour
of a mood are `lib/mood-look.ts`'s, a clock time `lib/doses.clockTime` (20:05, never 8:05 PM).

**The menu** is a tab bar (phone), from 1024 px a rail on the left without any bar above or below the page (a tablet lying,
Kebbi), from 1156 px a column: `useMenuPlace`. Kebbi's screen is 1024x540: look at every page there too. `low:` is for what
must be smaller or beside each other on such a wide and low screen.

**The bottom of a phone** belongs to the tab bar. What keeps to the bottom too is a `FormEnd page`, or stands on
`bottom-[calc(var(--tabbar,0px)+16px)]`: `--tabbar` is the bar's height now, 0 where there is none. `--topbar` is the same for
the bar at the top; the page's own `scroll-padding` keeps what is brought into view clear of both, so no `scroll-mt-*`.

**Rules.** One `dose` or `filled` button per screen. A state is words and a drawing, never a colour alone. Nothing under
16 px, main buttons 56 px, every other target 48 px. Distances are px and letters rem, so larger text keeps its room: try
`html { font-size: 200% }`. Chrome 88 (Kebbi) has no `:has()`, container queries, `dvh` or
`text-wrap`: what it skips must not be missed.

**Old names** (`brand`, `ink`, `sand`, `ground`, `text-base`, `text-xl`, `rounded-2xl`, `lib/buttons.ts`, lucide) work until
the last old page is rebuilt, then they go: the second `@theme` block of `index.css`, `lib/buttons.ts`, `lucide-react`.
