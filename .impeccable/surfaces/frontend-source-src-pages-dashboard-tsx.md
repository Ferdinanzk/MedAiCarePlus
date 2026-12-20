---
version: 1
slug: "frontend-source-src-pages-dashboard-tsx"
primary_target: "frontend_source/src/pages/Dashboard.tsx"
related_targets: ["frontend_source/src/components/Layout.tsx"]
---

Scope: the first page (`/dashboard`) and the shell around every signed-in page. Visitor mode: Operate.

Audience and job: a person of 65 to 75 on their own phone asks "what do I take now, and have I taken it?". Family reaches its tools from the same menu.

Memorable moment: the answer strip. It always says in words, with a drawing and a colour, whether the medicine was taken.

## Direction contract

THESIS: One white panel tells you what to take now, like a nurse at the desk. It refuses the dashboard of tiles, percentages and charts.
OWN-WORLD: Pale clinic green ground #E3EEEA, white matte panels with no borders or shadows, deep green #2B6660 for time and the one action, sand #F6E3C5 only for "not taken yet" and questions. One green and no colour per page: the user tried coloured menu buttons on 15 Dec and rejected them. Heavy Traditional Chinese sans, line icons always beside a word.
STORY: The patient reads the time and the name, sees "not taken yet", presses one button. When nothing is due the strip turns green and names the next time. When the record cannot be read it says so and never guesses.
FIRST VIEWPORT: Greeting, then the panel: time at 16vw, medicine name, amount, answer strip, one full-width 80 px button. Below it the menu: talk to 小慈 full width, then two columns of 88 px buttons. On a laptop the panel is left and the menu right.
FORM: The Clinic Desk, a grounded direction picked by the user in the safer second round. seed:0454ba0de73e590b
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

Unresolved: the other pages keep their old layout in the new colours and sizes until the user has seen this one.
