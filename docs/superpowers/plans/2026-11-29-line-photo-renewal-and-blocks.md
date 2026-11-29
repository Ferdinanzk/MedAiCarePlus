# Medicine photos: renewal and blocks. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new medicine bag renews the medicine already in the list (only when the patient chooses it), and an
ended course, an expired medicine, the same bag again and a medicine printed twice on one photo can no longer be
saved, on LINE and on the Scan page.

**Architecture:** The twin rule files (`scan.ts` and `scan_rules.py`, held equal by `tests/scan_parity.json`) sort
every medicine on a paper into a kind and a block. One server function does a renewal; LINE's new Renew button and
a new route for the Scan page call it. The reader gives the medicine's own date apart from the prescription's.

**Tech Stack:** Python 3.11, FastAPI, asyncpg (tests use fake pools), React + TypeScript (Vite), LINE Messaging API
buttons template, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-29-line-photo-renewal-and-blocks-design.md` (read it first; this plan
argues from it).

**Note of 30 Nov 2026:** the plan was built on 29-30 Nov (committed on 30 Nov). The built code differs from the task texts
below where the design's section 12 ("Amendments of 29 and 30 November") says so; the tasks are kept as written.

## Global Constraints

- **No commits, no push.** The user decides both at the end. Tasks end with their tests green, not with a commit.
- **Do not rebuild or restart the running app, send nothing on LINE, do not open or edit `.env` or key files.**
- `frontend_source/src/lib/scan.ts` and `app/services/scan_rules.py` change in the same task, and
  `tests/scan_parity.json` is made again from `scan.ts`. JavaScript semantics are kept in the Python twin as its
  module docstring says.
- A renewal never happens by itself: on LINE only the Renew button renews, on the Scan page only a ticked card.
- LINE's list has at most four buttons; a label is at most 20 characters.
- Every LINE answer goes through the outbox (`_answer`), as today. New routes use `get_consented_user`.
- Logs name outcomes and counts only: no medicine names, no LINE ids.
- Patient texts are Chinese and English as the existing constants are; page texts go in `i18n.ts` in both
  languages.
- Test data is made up (names such as `VITACOBAL CAPSULES 0` from the existing fixtures).
- No database change.

**Commands (this PC, Git Bash, from the repo root):**

- Backend, one file: `.venv/Scripts/python -m pytest tests/<file> -q -p no:cacheprovider`
- Backend, all: `.venv/Scripts/python -m pytest tests -q -p no:cacheprovider`
- Rule tests (TypeScript): `cd frontend_source && node --experimental-strip-types --test --test-isolation=none tests/scan.unit.ts`
- Parity file: `cd frontend_source && node --experimental-strip-types tests/scan_parity.gen.ts`
- Types and build: `cd frontend_source && npx tsc -b && npx vite build`
- Browser tests: `playwright.config.ts` points at a folder that does not exist; run with a config whose `testDir`
  is `./tests` and whose `webServer` is `npx vite preview --port 8000` (see `CLAUDE.md`, "Frontend consent flows").

## Review Focus

1. A matched medicine that was added by hand (`prescription_meta` null, `schedule_time` null): it must come out as
   `renew_check`, never as `renew`, and never raise. Test in Task 1.
2. Two active medicines with the same name (old data): LINE never renews; the Scan page asks which one. Tests in
   Tasks 1, 4 and 6.
3. The same bag in two sessions, or Renew pressed twice: the second adds no pills (`same_bag`). Tests in Tasks 3
   and 4.
4. The medicine archived or deleted between the list and the Renew press: nothing is renewed for it, the answer
   tells the patient to check in the app, and the other lines still go through. Test in Task 4.
5. A draft stored before this change (no `fill_by`, no `med_use_before`, no `document_type`): the rules treat an
   absent field as "none" and do not block. Test in Task 1.

---

### Task 1: The rules: kinds, blocks and the renewal

**Files:**
- Modify: `frontend_source/src/lib/scan.ts`
- Modify: `app/services/scan_rules.py`
- Modify: `frontend_source/tests/scan_parity.gen.ts`, `frontend_source/tests/scan.unit.ts`
- Modify: `tests/test_scan_rules.py`; regenerate `tests/scan_parity.json`
- Modify (only so they still import and pass): `frontend_source/src/pages/Scan.tsx`, `app/services/line_photo.py`
  and their tests, where they call `markDuplicates` / `mark_duplicates` (Tasks 4 and 6 finish them)

**Interfaces:**
- Consumes: nothing new.
- Produces (TypeScript; the Python twin has the same functions in snake_case, and dicts with the same keys):

```ts
export type DraftKind = 'new' | 'repeated' | 'same_bag' | 'renew' | 'renew_check';
export type DraftBlock = 'ended' | 'expired';
/** A medicine the patient has, with the keys GET /api/medications returns. */
export interface ActiveMedicine {
  id: number; name: string; dosage: string | null; dose_form: DoseForm | null; units_per_dose: number | null;
  schedule_time: ScanSchedule | null; use_before: string | null; pills_remaining: number;
  prescription_meta: Record<string, unknown> | null;
}
export interface Renewal { medId: number; addPills: number; oldPills: number; oldLastDay: string; newLastDay: string }
// ScannedMedicine gains:  med_use_before?: string     (the date on the medicine's own line, ISO or 'N/A')
// ScanResult gains:       fill_by?: string            (the prescription's fill-by date, ISO or 'N/A')
// MedicineDraft gains:    kind?: DraftKind; block?: DraftBlock | null; matchIds?: number[]; targetId?: number;
//                         renewal?: Renewal | null
// MedicineDraft loses:    duplicate, clearedLastDay.   markDuplicates / mark_duplicates are removed.

export function useBeforeOf(med: ScannedMedicine, result: ScanResult): string;      // '' when none
export function blockingUseBefore(med: ScannedMedicine, result: ScanResult): string; // '' when none may block
export function sameStrength(a: string, b: string): 'same' | 'different' | 'unknown';
export function sameWay(draft: MedicineDraft, medicine: ActiveMedicine): 'same' | 'changed' | 'unknown';
export function courseEndOf(medicine: ActiveMedicine): string;                        // '' when none
export function renewalFor(draft: MedicineDraft, medicine: ActiveMedicine, result: ScanResult, today: string): Renewal;
export function sortDrafts(drafts: MedicineDraft[], medicines: ActiveMedicine[], result: ScanResult, today: string): MedicineDraft[];
export function renewalPayload(draft: MedicineDraft, result: ScanResult): ReturnType<typeof medicationPayload>;
```

The rules these functions pin (values from the spec, sections 4 to 6):

- `useBeforeOf`: `med.med_use_before` when it is an ISO date, else `result.use_before` when ISO, else `''`.
  `lastDayFor`'s fallback and the payload's `printed_use_before` use it (today they read `result.use_before`). The
  payload's meta also gets `fill_by: na(result.fill_by)`.
- `blockingUseBefore`: `med.med_use_before` when ISO; else `result.use_before` when ISO **and**
  `result.document_type === 'medicine_bag'` **and** the paper has exactly one medicine; else `''`.
- `sameStrength`: both empty (`na()` gives undefined) is `'same'`; one empty is `'unknown'`; else compared with
  `sameName`'s key: equal `'same'`, not equal `'different'`.
- `sameWay`: `'changed'` when any of these differ: dose form (`medicine.dose_form ?? 'solid_oral'`), amount each
  time (`Number(draft.unitsPerDose || 1)` against `medicine.units_per_dose ?? 1`), as-needed
  (`medicine.prescription_meta?.as_needed === true`), each of the six `SLOTS`
  (`medicine.schedule_time?.[slot] === true`), the custom times (compared sorted), or the strength is
  `'different'`. Else `'unknown'` when the strength is `'unknown'`. Else `'same'`.
- `courseEndOf`: `medicine.use_before` when it is ISO and equals `medicine.prescription_meta?.course_end`.
- `renewalFor` (never null; the caller decides whether it may be used):
  `addPills` is `Number(draft.stock)` when finite and above 0, else 0; `oldPills` is `medicine.pills_remaining`;
  `oldLastDay` is `medicine.use_before ?? ''`. With a course end and valid whole `draft.days` from 1 to 365:
  first day = the later of `addDays(courseEnd, 1)` and `courseStart(result, today)`; `newLastDay` =
  `addDays(first, days - 1)`. With a course end and no valid days: `newLastDay` is `''`. With no course end:
  `newLastDay` is `useBeforeOf(draft.source, result)` (which may be `''`).
- `sortDrafts`, for each draft in order, from its **current** values (calling it twice changes nothing):
  1. `repeated`: an earlier draft has `sameName` and `sameStrength(...) === 'same'`.
  2. `matchIds`: ids of the medicines with `sameName`. None: `new`.
  3. Several matches: `renew_check`; the renewal is worked out against `targetId` when it is among them, else
     `renewal` is null.
  4. One match: with both dispensing dates ISO (`result.date_dispensed` and
     `medicine.prescription_meta?.date_dispensed`) and the paper's `<=` the medicine's: `same_bag`.
     Else `renew` when all hold: both dispensing dates ISO and the paper's later; `sameWay === 'same'`;
     `renewal.addPills > 0`; `draftProblem({ ...draft, lastDay: '' }, today) === null`; and not (a course end with
     `newLastDay === ''`). Else `renew_check`.
  5. `block`: `'expired'` when `blockingUseBefore` is set and before `today`; else `'ended'` when the last day in
     force is set and before `today` (for `renew` and `renew_check`: `renewal?.newLastDay`; for `new`:
     `draft.lastDay`); else `null`. `repeated` and `same_bag` get `null`.
  6. `include`: `false` for `repeated`, `same_bag` and any block; `false` when the kind changed to `renew` or
     `renew_check` since the draft's previous `kind`; otherwise kept.
- `renewalPayload`: `medicationPayload({ ...draft, lastDay: draft.renewal?.newLastDay ?? '' }, result)`.

- [ ] **Step 1: Write the failing unit tests** in `frontend_source/tests/scan.unit.ts`, one `test()` each, with the
  existing `medicine()` / `scan()` fixtures, `today = '2026-10-04'`, paper dispensed `2026-10-03`, 5 days, stock 15,
  and this medicine in the list unless the test says otherwise:
  `{ id: 5, name: 'Vitacobal Capsules 0', dosage: null, dose_form: 'solid_oral', units_per_dose: 1,
  schedule_time: SIX(['morning','noon','night']), use_before: '2026-10-07', pills_remaining: 6,
  prescription_meta: { date_dispensed: '2026-09-28', course_end: '2026-10-07' } }`.

  | Test | Change | Assert on the first draft |
  |---|---|---|
  | a newer bag renews, days after the old last day | none | `kind 'renew'`, `block null`, `include false`, `renewal` equals `{ medId: 5, addPills: 15, oldPills: 6, oldLastDay: '2026-10-07', newLastDay: '2026-10-12' }` |
  | an old course that is over starts on the dispensing date | medicine `use_before` and `course_end` `'2026-09-30'` | `renewal.newLastDay === '2026-10-07'` |
  | the same dispensing date is the same bag | meta `date_dispensed: '2026-10-03'` | `kind 'same_bag'`, `include false`, `block null` |
  | a visit date never decides | paper `date_dispensed: 'N/A'`, `visit_date: '2026-10-03'` | `kind 'renew_check'` |
  | a medicine added by hand | `prescription_meta: null`, `schedule_time: null` | `kind 'renew_check'`, no throw |
  | a changed dose time | medicine `schedule_time: SIX(['morning','night'])` | `kind 'renew_check'` |
  | a strength on one side only | paper `dosage: '500mg'` | `kind 'renew_check'` (`sameWay` is `'unknown'`) |
  | two medicines with the name | a second medicine `id: 6`, same name | `kind 'renew_check'`, `matchIds [5, 6]`, `renewal null`; with `targetId: 6` the renewal's `medId` is 6 |
  | no course end: pills only | medicine `use_before: null`, meta without `course_end` | `kind 'renew'`, `renewal.newLastDay === ''` |
  | a course end and unreadable days | paper medicine `days: null` | `kind 'renew_check'`, `renewal.newLastDay === ''` |
  | a renewal that ends in the past | medicine `course_end`/`use_before` `'2026-08-01'`, paper dispensed `2026-09-01` (meta `date_dispensed: '2026-07-01'`) | `kind 'renew'`, `renewal.newLastDay === '2026-09-05'`, `block 'ended'`, `include false` |
  | twice on one photo | paper with the same medicine twice, no medicine in the list | second draft `kind 'repeated'`, `include false`; first `kind 'new'`, `include true` |
  | a new medicine whose course ended | no medicine in the list, paper dispensed `2026-09-20` | `kind 'new'`, `block 'ended'`, `include false` |
  | the medicine's own date has passed | no medicine in the list, paper medicine `med_use_before: '2026-09-30'` | `block 'expired'`, `include false` (the course itself still runs) |
  | a bag with one medicine: the paper's date blocks | one medicine, `document_type: 'medicine_bag'`, `use_before: '2026-09-30'` | `block 'expired'` |
  | a receipt's date never blocks | the 3-medicine receipt fixture (dispensed `2026-10-03`), `use_before: '2026-09-30'` | every `block` is `null` |
  | expired wins over ended | one-medicine bag, `days: null`, `use_before: '2026-09-30'` | `block 'expired'` |
  | an old stored draft | result without `fill_by`, `document_type`, `med_use_before` | `block null`, no throw |
  | sorting twice changes nothing | any case above | `sortDrafts(sortDrafts(x)) deepEqual sortDrafts(x)` |
  | a ticked renewal stays ticked | first test, then set `include: true` and sort again | `include true` |
  | the renewal's payload | first test | `renewalPayload(...)`: `use_before '2026-10-12'`, `pills_remaining 15`, `prescription_meta.course_end '2026-10-12'`, `prescription_meta.date_dispensed '2026-10-03'` |

- [ ] **Step 2: Run them and see them fail.** Run the rule tests command. Expected: the new tests fail
  (`sortDrafts is not a function`).
- [ ] **Step 3: Implement in `scan.ts`** the types and functions of the Interfaces block. Remove `markDuplicates`,
  `duplicate` and `clearedLastDay`. In `Scan.tsx` replace the three `markDuplicates(current, existing)` calls by a
  call that still compiles (`sortDrafts` with medicines built from the names is acceptable here; Task 6 replaces
  it) and delete the uses of the removed fields.
- [ ] **Step 4: The parity file.** In `scan_parity.gen.ts`: `ParityCase` gets `active_medicines: ActiveMedicine[]`
  in place of `active_names` (convert the existing cases: a name becomes a medicine with that name, `id` from 1,
  everything else null and `pills_remaining: 0`); `expectedOf` uses `sortDrafts` and adds
  `renewals: drafts.map((d) => (d.kind === 'renew' || d.kind === 'renew_check') && d.renewal ? renewalPayload(d, result) : null)`.
  Add one case for each row of the table in step 1. Run the parity file command. Expected: `wrote N cases`.
- [ ] **Step 5: Run the rule tests.** Expected: all pass, `the golden file matches scan.ts` included.
- [ ] **Step 6: Port to `scan_rules.py`**: `use_before_of`, `blocking_use_before`, `same_strength`, `same_way`,
  `course_end_of`, `renewal_for`, `sort_drafts`, `renewal_payload`; remove `mark_duplicates`. In
  `tests/test_scan_rules.py` the golden test calls `sort_drafts(..., case["active_medicines"], result, today)` and
  compares `renewals` too. In `line_photo.py` replace the two `mark_duplicates` calls by `sort_drafts` with
  medicines built from the names (Task 4 replaces it), keeping its tests green.
- [ ] **Step 7: Run** `.venv/Scripts/python -m pytest tests/test_scan_rules.py tests/test_line_photo_save.py tests/test_line_photo_receive.py -q -p no:cacheprovider`
  and `cd frontend_source && npx tsc -b`. Expected: all pass, no type error.

### Task 2: The reader: the medicine's date apart from the prescription's

**Files:**
- Modify: `app/services/ocr_service.py` (the prompt near line 56, `_document_fields` near 340, `_medicine` near
  375, the result built near 270, the key list near 717)
- Modify: `docs/OCR.md` (the field list near line 156)
- Test: the existing OCR test file that covers `_document_fields` (find it with `grep -ln "_document_fields\|use_before" tests/test_ocr*.py`)

**Interfaces:**
- Consumes: nothing.
- Produces: in the OCR result, top level `fill_by` (ISO or `"N/A"`), and in every medicine `med_use_before` (ISO
  or `"N/A"`). `use_before` stays the paper-level date of the medicine.

- [ ] **Step 1: Write the failing tests**: (a) a paper with `處方期限` gives `fill_by` set and `use_before` `"N/A"`;
  (b) a paper with `有效期限` gives `use_before` set and `fill_by` `"N/A"`; (c) a medicine entry with its own date
  gives that medicine `med_use_before` set and the others `"N/A"`; (d) a `med_use_before` or `fill_by` on or before
  the dispensing date is dropped (`"N/A"`), like `use_before` today; (e) a model answer with neither key gives
  `"N/A"` for both.
- [ ] **Step 2: Run them and see them fail** (`KeyError: 'fill_by'`).
- [ ] **Step 3: Implement.** Prompt: `"use_before"` becomes "the date until which the MEDICINE may be used,
  printed after 有效期限 / 使用期限 / 保存期限 / 用藥期限, exactly as printed"; add `"fill_by"`: "the date until which the
  PRESCRIPTION may be filled, printed after 處方期限 / 調劑期限 / 領藥期限, or a 有效期限 printed for the prescription
  itself, exactly as printed"; in each medicine add `"use_before"`: "this medicine's own 有效期限 / 使用期限 / 保存期限
  when printed on its line". Keep rules 1 to 7 and add to rule 5: "never put a prescription's date in a medicine's
  date field". Parse both new dates with `parsing.normalize_date(..., "until", today)` and the existing "on or
  before the visit or dispensing date" guard. The medicine's parsed date is stored as `med_use_before`.
- [ ] **Step 4: Run** the OCR test file and `tests/test_scan_rules.py`. Expected: pass.

### Task 3: The server's renewal

**Files:**
- Modify: `app/routers/api_medications.py`
- Test: Create `tests/test_medication_renew.py` (fake pool in the style of `tests/test_line_photo_save.py`)

**Interfaces:**
- Consumes: `MedicationPayload`, `_clear_future_doses`, `_generate_intake_schedule`, `schedule.signature`,
  `scan_rules._is_iso`.
- Produces:

```python
class RenewError(Exception):
    """code: 'not_found' (404), 'archived' (409), 'same_bag' (409), 'no_pills' (422)."""
    def __init__(self, code: str): ...

async def renew_medication(conn, u_id: int, med_id: int, payload: MedicationPayload, *,
                           apply_way: bool = False) -> dict:
    """Renew one medicine from a new bag. The caller owns the transaction. Returns
    {"id": int, "pills_remaining": float, "use_before": str | None}."""

@router.post("/{med_id}/renew")          # query parameter apply_way: bool = False; get_consented_user;
                                         # RenewError -> JSONResponse({"detail": code}, status)
```

**Amended 29 Nov after the review of Task 1 (the ledger has the rulings):** a plain renewal never touches the way
of taking. `apply_way` is False for LINE's Renew and for a Scan page card of kind `renew`; it is True only for a
`renew_check` card the patient confirmed. Every refusal is raised before the first write.

What `renew_medication` does, under `SELECT ... FOR UPDATE` on the medicine (`med_id` and `u_id`):

- Pills to add: `payload.pills_remaining`, else `Decimal(payload.total_pills)`; not above 0 is `no_pills`; a sum
  of 1,000,000 or more is `no_pills`.
- `same_bag` when the stored `prescription_meta.date_dispensed` and the payload's are both ISO and the payload's
  is `<=` the stored one. `archived` when `is_active` is false.
- Always: `pills_remaining` plus the pills; `use_before` = `payload.use_before` when given, else unchanged;
  `prescription_meta` = the payload's when given, else unchanged, but with the stored `as_needed` kept when
  `apply_way` is False. `med_name`, `is_active` and `pill_prescribed` stay.
- Only with `apply_way` True: `dosage`, `dose_form`, `units_per_dose`, `schedule_time` and the two limits as
  `update_medication` sets them, and `instructions`, `warning` and `pill_description` when the payload gives one.
  The stored schedule's `weekdays` are kept when the payload's schedule has none (a paper cannot say them).
  With `apply_way` False none of these columns is written, whatever the payload holds.
- The stored `prescription_meta` and `schedule_time` arrive as JSON text (no codec is registered): decode them.
- One `medication_supply` row: the quantity, and a note of at most 200 characters naming the dispensing date and
  the days when known (for example `續藥 2026-10-03，5 天`).
- When the schedule's signature or `use_before` changed: `_clear_future_doses`, then `_generate_intake_schedule`.

- [ ] **Step 1: Write the failing tests** in `tests/test_medication_renew.py`:
  `test_renewal_adds_pills_and_moves_the_last_day` (6 pills + 15 = 21, `use_before '2026-10-12'`, one supply row
  of 15, future doses cleared and made again); `test_no_last_day_in_the_payload_keeps_the_medicines` (`use_before`
  None keeps `'2026-10-07'`, doses untouched when the schedule is the same);
  `test_the_same_bag_is_refused` (stored and new `date_dispensed` equal: `RenewError('same_bag')`, nothing
  written); `test_a_second_renewal_of_one_bag_is_refused` (renew, then again with the same payload: `same_bag`,
  pills still 21); `test_an_archived_medicine_is_refused`; `test_another_users_medicine_is_not_found`;
  `test_half_tablets_and_overflow` (adding 0.5 works; a sum of 1,000,000 is `no_pills`);
  `test_a_hand_added_medicine_can_be_renewed` (stored meta None: no `same_bag`, the payload's meta is stored);
  `test_a_plain_renewal_leaves_the_way_of_taking` (a payload with another schedule, strength, amount and limits,
  `apply_way` False: those columns and the meta's `as_needed` are unchanged, and no dose is remade for the
  schedule); `test_apply_way_replaces_it_and_keeps_the_weekdays` (stored `weekdays: [7]`, `apply_way` True: the new
  times are stored and `weekdays` is still `[7]`); `test_stored_json_text_is_decoded` (the fake row gives the two
  JSON columns as text); `test_every_refusal_writes_nothing`;
  `test_the_route_maps_the_errors` (404, 409, 409, 422 with `{"detail": code}`).
- [ ] **Step 2: Run them and see them fail** (`AttributeError: renew_medication`).
- [ ] **Step 3: Implement** `RenewError`, `renew_medication` and the route.
- [ ] **Step 4: Run** `tests/test_medication_renew.py`, `tests/test_consent_enforcement.py` and the medication test
  files (`tests/test_medication*.py`). Expected: pass.

### Task 4: LINE: the list, the Renew button and the presses

**Files:**
- Modify: `app/services/line_photo.py`
- Test: `tests/test_line_photo_receive.py` (the list), `tests/test_line_photo_save.py` (the presses)

**Interfaces:**
- Consumes: `scan_rules.sort_drafts`, `scan_rules.renewal_payload`, `scan_rules.draft_problem`,
  `api_medications.renew_medication`, `api_medications.RenewError`, `insert_medication`.
- Produces: `RENEW_ACTION = "line_photo_renew"`, `sign_renew(draft_id) -> str`, `verify_renew(data) -> str | None`,
  `_active_medicines(conn, u_id) -> list[dict]` (the `ActiveMedicine` keys; replaces `_active_names`),
  `list_messages(result, today, medicines, draft_id)` (the third argument is now the medicines).

Texts (new constants; the existing ones stay):

| Constant | Text |
|---|---|
| `RENEW_LABEL` | `續藥 Renew` |
| `REPEATED_MARK` | `（照片上重複）` |
| `ENDED_MARK` | `（療程已結束）` |
| `EXPIRED_MARK` | `（藥品已過期）` |
| renewal line | `{index}. {name}：續藥，加 {pills}{' 顆' for solid_oral}，吃到 {M/D of newLastDay}`; without a new last day the last part is left out |
| `RENEWED_TEXT` / `RENEWED_ONE_TEXT` / `RENEWED_NONE_TEXT` | `已續藥 {n} 種。/ Renewed {n} medicines.` / `已續藥 1 種。/ Renewed 1 medicine.` / `沒有可以續藥的藥。/ Nothing to renew.` |
| `RENEW_BUTTON_TEXT` | under the list when a line can be renewed: `按「續藥」會把新藥加到原本的藥，並延長服藥日。` (joined to `BUTTON_TEXT` when both buttons show; at most 160 characters) |
| skipped reasons | `{name}（照片上重複 / twice on the photo）`, `{name}（療程已結束 / course ended）`, `{name}（藥品已過期 / past its date）`, `{name}（等您按「續藥」/ waits for Renew）`; `SKIPPED_DUPLICATE` and `SKIPPED_CHECK` stay |

Rules:

- A line's mark: `repeated` → `REPEATED_MARK`; `same_bag` → `DUPLICATE_MARK`; block `expired` → `EXPIRED_MARK`;
  block `ended` → `ENDED_MARK`; `renew` without a block → the renewal line, no mark; `renew_check`, or a `new`
  draft with a problem → `CHECK_MARK`.
- Buttons, in this order: Save all when a `new` draft is included, unblocked and without a problem; Renew when a
  `renew` draft has no block; Change items; Discard all.
- **Amended 29 Nov after the review of Task 1:** `_active_medicines` returns the rows as the database gives them
  (`sort_drafts` makes each one safe with `active_medicine_of`); a card's problem is `scan_rules.card_problem`,
  never `draft_problem` directly; `_remaining` keeps the paper's first medicine count in the stored result as
  `medicine_count` (`result.get("medicine_count")` when set, else the number of medicines before the cut), so a
  bag's date cannot start blocking the one medicine left; Renew calls `renew_medication(..., apply_way=False)`.
  Add `test_a_cut_down_list_keeps_the_papers_count` (a two-medicine bag with a past paper date, one medicine saved:
  the one left is not `expired`).
- `handle_save` knows a fourth action, `renew`. Save all inserts the savable `new` drafts and nothing else. Renew
  calls `renew_medication` for every unblocked `renew` draft (worked out again at the press, against the
  medicines as they are then); a `RenewError` skips that one line with its reason (`same_bag` → the duplicate
  text, anything else → the check text) and the others go on. Renew needs the same consent check as Save all.
- After either press: `repeated` and `same_bag` are dropped; everything else not saved or renewed is `left`. With
  something left the draft keeps only those (`_remaining`) and the outcome is `partial`; with nothing left the
  session is `saved`. New outcomes for the log: `renewed`.

- [ ] **Step 1: Write the failing tests.** In `tests/test_line_photo_receive.py`:
  `test_a_renewal_line_and_four_buttons` (one renewal, one new medicine: the line
  `1. VITACOBAL CAPSULES 0：續藥，加 15 顆，吃到 10/12`; button labels exactly
  `["全部儲存 Save all", "續藥 Renew", "修改 Change items", "全部刪除 Discard all"]`);
  `test_only_a_renewal_shows_no_save_all`; `test_marks_for_every_blocked_kind` (same bag, repeated, ended, expired:
  the four marks, buttons `["修改 Change items", "全部刪除 Discard all"]`, the text `NOTHING_TEXT`);
  `test_two_medicines_with_the_name_never_get_a_renew_button`.
  In `tests/test_line_photo_save.py`: `test_save_all_renews_nothing` (the renewal stays in the draft, outcome
  `partial`, the answer names it as waiting for Renew); `test_renew_renews_and_leaves_the_new_ones` (pills 6 → 21,
  one supply row, the new medicine still in the draft); `test_renew_then_save_all_finishes_the_session`;
  `test_a_second_renew_press_adds_nothing` (answer `ALREADY_TEXT` on a finished session; on an open one the
  line is skipped as a duplicate and the pills stay 21);
  `test_the_same_bag_in_a_second_session_is_refused`;
  `test_renew_after_the_medicine_was_archived` (nothing renewed for it, the answer has the check text, another
  renewal line in the same list is still renewed); `test_renew_needs_consent`;
  `test_a_forged_renew_postback_is_ignored`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** the constants, `sign_renew` / `verify_renew`, `_active_medicines`, `list_messages`,
  the renew branch and the new `left` rule.
- [ ] **Step 4: Run** `tests/test_line_photo_receive.py tests/test_line_photo_save.py tests/test_line_photo_db.py tests/test_line_drafts_api.py`.
  Expected: pass.
- [ ] **Step 5: Print the lists for the user.** Write a small script outside the repo (the session's scratch
  folder) that calls `line_photo.list_messages` with made-up papers for: a renewal with a new medicine; the same
  bag; an ended course; an expired medicine; a medicine twice on one photo; a changed dose. Run it with
  `.venv/Scripts/python`. Its output (the list text and the button labels of each case) goes to the user.

### Task 5: The whole backend suite

- [ ] **Step 1: Run** `.venv/Scripts/python -m pytest tests -q -p no:cacheprovider`. Expected: everything passes
  (3828 passed and 1 skipped before this work, plus the new tests). A failure in a test this work did not touch is
  reported with its output, not patched over.

### Task 6: The Scan page

**Files:**
- Modify: `frontend_source/src/pages/Scan.tsx`, `frontend_source/src/i18n.ts`
- Test: `frontend_source/tests/scan.spec.ts`

**Interfaces:**
- Consumes: `sortDrafts`, `renewalPayload`, `ActiveMedicine` (Task 1); `POST /api/medications/{id}/renew`
  (Task 3); `GET /api/medications`; `GET /api/medications/{id}/supply`.
- Produces: nothing for later tasks.

What changes:

- `activeMedicineNames` becomes `activeMedicines(headers): Promise<ActiveMedicine[]>` (the active rows of
  `GET /api/medications`, `[]` when it cannot be read).
- The drafts are sorted with `sortDrafts` after a scan or a LINE list loads, after **every** change to a card
  (`updateDraft`, add and remove), and once more with a fresh list just before saving.
- The tick box is disabled for `repeated`, `same_bag` and any block. Ticking no longer clears a past last day.
  For `renew` and `renew_check` its label is the renew text and the last-day field is hidden (the new last day
  comes from the days).
- Each kind and block shows its reason on the card (new i18n keys under `scan.`: `kindRepeated`, `kindSameBag`,
  `kindRenew`, `kindRenewCheck`, `blockEnded`, `blockExpired`, `renewTick`, `renewPills`, `renewLastDay`,
  `renewWhich`, `lastRefill`, `renewSameBag`; remove `duplicate`, `duplicatesFound`, `courseEndedCleared`).
  A renewal card shows "pills: old → new" (`oldPills` → `oldPills + addPills`) and, when `newLastDay` is set,
  "last day: old → new". `renew_check` also shows the medicine's values next to the card's where they differ
  (strength, amount each time, dose times).
- With several matches a select picks the medicine (`targetId`); the card cannot be ticked until one is picked.
- A renewal card shows the newest refill date of its target (`GET .../supply`, first row), when there is one.
- **Amended 29 Nov after the review of Task 1:** the rows of `GET /api/medications` are passed to `sortDrafts` as
  they come (it makes each safe with `activeMedicineOf`; two columns arrive as JSON text); a card's problem is
  `cardProblem(draft, today)`; a saved card is left alone by the sort; a `renew` card posts without `apply_way`,
  a `renew_check` card posts with `?apply_way=true`.
- Saving: a ticked `new` card posts to `/api/medications` as today; a ticked `renew` or `renew_check` card posts
  `renewalPayload(draft, parsed)` to `/api/medications/{targetId}/renew`. A 409 `same_bag` marks the card with
  `renewSameBag`; other failures as today. A LINE list is finished as today when every ticked card saved.

- [ ] **Step 1: Write the failing browser tests** in `scan.spec.ts` (API mocked as the existing tests do):
  a renewal card starts unticked, shows `6 → 21` and the new last day, and saving it calls
  `POST /api/medications/5/renew` and not `POST /api/medications`; a same-bag card and a repeated card cannot be
  ticked and say why; an ended course cannot be ticked, and after the days are corrected it can; an expired card
  cannot be ticked; a changed dose time on a renewal card shows old and new and clears the tick; two medicines
  with the name ask which one; a 409 `same_bag` from the server shows on the card. Replace the old tests of the
  duplicate tick and of "a course that already ended starts unticked…" by these.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the browser tests for `scan`, `overdose`, `line-admin` and `consent`, then
  `npx tsc -b && npx vite build` and the rule tests. Expected: all pass, clean build.

### Task 7: The documents

**Files:**
- Modify: `docs/workflows/line-medicine-photo.md` (a new first section "Update of 29 Nov 2026": the kinds, the
  blocks, the Renew button, the renewal's rules, with the code that runs each step, in the file's style)
- Modify: `CLAUDE.md` ("LINE medicine photo (Nov 2026)" and the golden file rule), `HANDOFF.md` (a new section
  20), `docs/OCR.md` (the two dates)

- [ ] **Step 1: Write them**, facts only, each with its file and line. State what is not done: not committed, app
  not rebuilt, no real LINE test, semgrep not run unless it was installed.
- [ ] **Step 2: Check** every file and line named in them against the code (`grep -n`).

## After the plan (each needs the user's word)

1. Rebuild the app (`DEVICE_BIND` caution of `HANDOFF.md` section 18, outside dose times).
2. One made-up sample of each case to the linked LINE account, and a look at the app pages.
3. Before any commit: semgrep on the changed folders (`semgrep scan --config auto app frontend_source/src`; it is
   not installed on this PC, so install it first with `pipx install semgrep`, or say plainly that it was skipped).
4. Commit, push and the sync with other branches the user will name.
