# Medicine photos over LINE

Built on 8 Nov 2026 on branch `version-4-competition`, in 7 commits: `0e2a14e` (scan rules in Python), `039bc0e` (draft table, loading animation, download), `3f7ff46` (who sent it, hourly limit, reading, the list), `db0dcfe` (Save all), `cbd95e7` (Scan page "From LINE" rows), `10bb757` (export, nightly clean-up, docs), `20c14f6` (an answer for every failure, the start-up sweep). Line numbers below are at HEAD `e96ecf6`, except in the first section (29 Nov) and in the sentences and notes marked with 29 Nov in the older parts (the corrections of "How the last day of a course is worked out" and the "Replaced on 29 Nov" notes), whose line numbers are those of the working tree on 30 Nov 2026, after the final fix wave.

## Update of 29 Nov 2026: a new bag renews a medicine; expired, ended and repeated medicines stay out

This part is the newest. Where the parts below it say something else (a medicine already in the list skipped as a
duplicate, three buttons, an ended course that only lacks a Save all button), this part is right. It was committed on
branch `version-4-competition` on 30 Nov 2026; the running app was rebuilt with it on 30 Nov at 02:32, and a LINE
test with made-up sample lists ran right after (`HANDOFF.md` section 20, "The LINE sample test of 30 Nov"). It describes the working tree of 30 Nov 2026, after the final fix wave (`final-fix.md` in
the build folder: the rulings S1 to S3 on the server, R1 and R2 in the rules, L1 and L2 on LINE, P1 to P5 on the
Scan page). Design: `docs/superpowers/specs/2026-11-29-line-photo-renewal-and-blocks-design.md` (its
section 12, "Amendments of 29 and 30 November", overrides its earlier sections). Plan:
`docs/superpowers/plans/2026-11-29-line-photo-renewal-and-blocks.md`. Every ruling made during the build is in the build ledger,
`.superpowers/sdd/2026-11-29-line-photo-renewal-and-blocks/progress.md`. The ledger is a local file on this PC and
is not in git (`.superpowers/` is excluded through `.git/info/exclude`).

**In short.** Every medicine read from a photo now gets a *kind* (how it relates to the patient's list) and maybe a
*block* (why it may not be stored at all). A new bag of a medicine the patient already takes *renews* that medicine:
its pills are added and its last day moves, in the same medicine record. A renewal happens only when the patient
chooses it: on LINE with a fourth button 「續藥 Renew」, on the Scan page by ticking the renewal card. Save all never
renews. An expired medicine, a course that has ended, the same bag photographed again and a medicine printed twice
on one paper are never stored.

### 1. The kinds and how each is decided

The rules are in `frontend_source/src/lib/scan.ts` and its Python twin `app/services/scan_rules.py` (held equal by
`tests/scan_parity.json`, see the golden file below). `sortDrafts` (`scan.ts:428-486`) / `sort_drafts`
(`scan_rules.py:393-451`) gives every card its kind, its block, the ids of the matching medicines and the renewal.
LINE sorts against the patient's medicines that are not archived (`_active_medicines`, `line_photo.py:463-471`,
`is_active IS NOT FALSE`); the Scan page against the active rows of `GET /api/medications`. Each stored row is first
made safe by `activeMedicineOf` / `active_medicine_of` (`scan.ts:319-339`, `scan_rules.py:300-320`): the JSONB
columns may arrive as text, and nothing in them can make the rules fail. Since the final fix wave the row also
carries the medicine's two stored dose limits, `min_interval_minutes` and `max_daily_doses` (null is the default
worked out from the dose times; `scan.ts:336-337`, and `_active_medicines` selects both, `line_photo.py:468-469`).

Words used below:

- **The same name** (`sameName`, `scan.ts:278-282`): equal after Unicode NFKC and upper-casing, with spaces and the
  dots . ． · ・ removed. Similar names are never matched.
- **The same strength** (`sameStrength`, `scan.ts:285-294`): equal after Unicode NFKC and upper-casing, with spaces
  removed; the dots stay, so the decimal point counts (2.5 mg is not 25 mg). Both empty is the same; one empty is "cannot tell".
- **A read strength:** a card whose strength field is not empty and not `N/A` (`na(dosage)`, `_read` in
  `scan_rules.py:388-390`).
- **A match:** a medicine of the patient's (not archived) with the same name.
- **The dispensing date:** the paper's `date_dispensed` (調劑日期), and the medicine's
  `prescription_meta.date_dispensed`, kept from the paper it was saved or last renewed from. A visit date is never
  used to tell bags apart.
- **A course end** (`courseEndOf`, `scan.ts:369-372`): the medicine's last day (`use_before`) when it equals
  `prescription_meta.course_end`, which the save body sets when the card's last day came from a number of days or
  differs from the paper's printed use-before date, for example a date typed by hand (`medicationPayload`,
  `scan.ts:592-593`).
- **The same way of taking** (`sameWay`, `scan.ts:347-366`, `scan_rules.py:323-344`): the same dose form, amount
  each time, as-needed mark, the four dose times and two meal marks, other times (in any order) and strength, and
  no dose limit the card states that differs from the stored one (ruling R2, `scan.ts:353-355`). A limit the card
  states is a number from `doseLimits` (an as-needed card's limits, the upper end of a printed range such as
  一天3-4次, or the gap for an interval of more than a day such as QOD); a stored null counts as different from it.
  A limit the card does not state changes nothing, so a stored limit that the newer bag no longer states is kept by
  a plain renewal (a known limit of ruling R2: it cannot be told from a limit typed by hand). A medicine taken only
  on some days of the week is always "changed", because a paper cannot say that. One empty strength gives "cannot
  tell". Since 20 Dec 2026 a part of the day on the paper (早上) is the clock time the patient has set for it: breakfast
  at 7 is still the morning (`when-taken.atOwnTimes`, `scan_rules.at_own_times`), so a refill stays a plain renewal, and
  a confirmed check-first renewal writes the patient's own time (`Renewal.ownTimes`), not 08:00.

Tested in this order (`scan.ts:433-470`):

| Kind | When | Code |
|---|---|---|
| (left alone) | A card already saved on the Scan page keeps everything; it still counts as a line of the paper. | `scan.ts:433` |
| `repeated` | Printed twice, among the lines of one name on the paper (ruling R1 as corrected after its re-review). A line with a read strength is `repeated` only when an earlier line of the name has a read strength that is the same. A line whose strength was not read is `repeated` when an earlier line of the name exists, or a later line of the name has a read strength. So an unread line never makes a read one `repeated`, and the medicine is kept with its read strength: 5mg / unread / 10mg gives new, repeated, new; unread / 5mg gives repeated, new. | `scan.ts:434-441`, `scan_rules.py:400-408` |
| `new` | No match. | `scan.ts:448-449` |
| `renew_check` (several) | More than one match. The renewal is worked out only once the patient picks which one (`targetId`). | `scan.ts:450-453` |
| `same_bag` | One match, both dispensing dates are known, and the paper's is not later than the medicine's. | `scan.ts:455-460`, `scan_rules.py:420-425` |
| `renew` | One match, both dispensing dates known and the paper's later, the same way of taking, pills to add, no other problem on the card (`cardProblem`, which ignores a renewal card's own last day, `scan.ts:515-518`), and a new last day whenever one has to be worked out. | `scan.ts:462-468`, `scan_rules.py:427-433` |
| `renew_check` | Any other single match: the way of taking changed or cannot be told, a dispensing date is missing on either side, no pills, or a last day that has to be worked out cannot be. | `scan.ts:468` |

What the corrected R1 costs: on the Scan page, typing the missing strength frees a `repeated` card only while no
other card of that name is saved (a saved card still counts as a line); on LINE a `repeated` line is dropped from
the session at the first Save all or Renew press, so when a line is wrongly marked 「（照片上重複）」 the patient
opens the list in the app before pressing (ledger, final fix wave part 1).

**The blocks** (`scan.ts:471-479`, `scan_rules.py:434-443`) apply to every kind except `repeated` and `same_bag`:

| Block | When |
|---|---|
| `expired` | The medicine's own use-before date that may block (`blockingUseBefore`, `scan.ts:184-191`) is before today. Only a date that surely belongs to the medicine may block: the date on that medicine's own line (`med_use_before`), or the paper's `use_before` when the paper is a medicine bag (`document_type` `medicine_bag`) that had exactly one medicine and this card is that very medicine. The count of medicines travels with a cut-down list as `medicine_count` (see the presses), so the bag's date never starts blocking the last one left of several; a card added by hand is never blocked by the paper's date. |
| `ended` | The last day is before today: for a new card its own last day field, for a renewal the new last day, or the medicine's old last day when the renewal keeps it. |

`expired` is tested first, so a medicine with both is "expired" (unit test 'expired wins over ended' in
`frontend_source/tests/scan.unit.ts`). On a paper with no readable days the last day of a new card is the paper's
printed use-before date (`lastDayFor`, `scan.ts:194-197`), so such a card whose paper-level date has passed is
`ended`, also on a paper with several medicines where that date cannot block as `expired` (the owner's decision 1
in `HANDOFF.md` section 20).

**The tick** (`scan.ts:480-483`): `repeated`, `same_bag` and any block are never ticked. A card that has just become
a renewal, or whose renewal now names another medicine, is unticked: a tick is consent for one medicine, and the
rules never tick a renewal. Every other card keeps its tick; a new card starts unticked only when its last day has
passed (`draftFrom`, `scan_rules.py:226`).

### 2. What a renewal would change (the rules)

`renewalFor` (`scan.ts:396-420`, `scan_rules.py:364-385`) gives `{medId, addPills, oldPills, oldLastDay, newLastDay,
fromDays}`:

- **Pills to add:** the card's amount on hand (the bag's pills), when it is a number above 0; else 0, which makes
  the card `renew_check`.
- **The last day is worked out from the paper's days** when the medicine has a course end, or when its last day has
  already passed (a stale date; `lastDayFromDays`, `scan.ts:384-387`). With readable days (a whole number from 1 to
  365) the new pills start the day after the course end if that is later than the course's first day (the
  dispensing date, else the visit date, else today, `courseStart`, `scan.ts:166-171`), else on that first day; the
  new last day is that day + days - 1, and `fromDays` is true. A refill picked up early is therefore added after the
  old pills.
- Without readable days: a course end gives no new last day, so the card is `renew_check`; in the app the patient
  can type the days on the card (a renewal card hides its last-day field), and a renewal confirmed without them
  keeps the old last day. A stale last day that is no course end takes the new paper's printed use-before date when it prints one;
  with none the card is `renew_check` and `ended` (it keeps the old, passed last day).
- **Otherwise** (no course end, a last day in the future or none): only pills are added, and the last day becomes
  the new paper's printed use-before date when it prints one, else stays.
- **The body sent** is `renewalPayload` (`scan.ts:623-628`, `scan_rules.py:560-567`): the card's save body with the
  new last day, marked `course_end` only when it came from the days. The Scan page adds the card's token to it
  (part 7); LINE sends none.

### 3. The renewal on the server

`renew_medication` (`app/routers/api_medications.py:626-738`) does one renewal inside the caller's transaction,
under the medicine's row lock (`FOR UPDATE`, `:634-644`). LINE's Renew press and the route
`POST /api/medications/{med_id}/renew?apply_way=` (`:741-753`, `get_consented_user`, the Scan page) both call it.

**Refusals**, all raised before the first write, so a refused line leaves nothing half-written (`RenewError`,
`:590-596`; the route answers `{"detail": <code>}` with the status of `RenewError.STATUS`):

| Code | Status | When |
|---|---|---|
| `not_found` | 404 | The medicine does not exist or is not the caller's (`:645-646`; the route also for an unknown user, `:746-747`). |
| `archived` | 409 | The medicine is archived (`:647-648`). |
| `same_bag` | 409 | Both dispensing dates are known and the new one is not later (`:652-655`), or the payload carries the card token the medicine already holds (`prescription_meta.scan_token`, `:656-660`; ruling S2). With both dates known, a double press or two photos of one bag can never add pills twice. The token closes the case of a lost answer on the Scan page: the same card posted again is refused when its first post was stored. A token counts only when it is a text of 1 to 100 characters; anything else is ignored. With a dispensing date missing on either side the server still cannot tell a new bag from an old one: a second scan of the same undated bag gives new cards with new tokens and renews again (such a card is only a check-first card in the app, which shows the last refill). The medicine keeps only the token of the last card that renewed or created it, so card A, then card B, then card A again on a paper without a dispensing date is not refused (parked in the ledger). |
| `no_pills` | 422 | No pills to add, 10 000 pills or more in one renewal (the bound of the refill route; ruling S3), or a total that would reach 1,000,000 (`:661-664`). The 10 000 bound is checked on the server only: on LINE such a line still shows Renew, and the press keeps it as a check line. |
| `bad_date` | 422 | A new last day that the dose generator cannot read (`:667-674`). |

**A plain renewal** (`apply_way` false, the default) writes only three columns (`_RENEW_SQL`, `:599`):

- `pills_remaining`: the pills left plus the bag's pills (`:661-662`);
- `use_before`: the payload's new last day, or the stored one when the payload has none (`:665-666`);
- `prescription_meta`: the new paper's facts replace the stored ones (`_PAPER_KEYS`, `:606-610`, `:677-681`); any
  other stored key (such as the demo medicine's `demo`) stays. The card's token is no paper fact: a good one
  replaces the stored one, and without one the stored one stays (`:682-687`). A kept last day stays a course end
  only if it was one (`:688-692`), and the stored as-needed mark is kept (`:693-697`). A new paper without a
  dispensing date leaves the medicine without one, so the next bag of it needs the app (ledger ruling of Task 3 fix
  round 2).

It never changes how the medicine is taken: strength, dose form, amount, dose times, dose days, the two limits,
instructions. LINE always calls it so (`apply_way=False`, `line_photo.py:520`; tests
`test_renew_never_changes_how_a_medicine_is_taken`, `test_a_plain_renewal_never_writes_the_limits_even_with_other_times`).

**With `apply_way=true`** (only a "check first" card the patient confirmed on the Scan page) it also writes the way
of taking (`_RENEW_WAY_SQL`, `api_medications.py:600-601`; the values `:715-725`): strength, dose form, amount each time, dose times,
the two limits, instructions, warning and pill description; and the as-needed mark comes from the new paper's
facts (a plain renewal keeps the stored one, `:693-697`). The dose times are replaced only when the card has at
least one (`:703-704`), so a confirmed as-needed card keeps the medicine's stored dose times (the owner's decision
4 in `HANDOFF.md` section 20); the stored dose days (`weekdays`) are kept (`:705-706`). In the strength, form,
amount and text columns an empty value never erases a stored one (`:716-718`, `:722-724`). **The two limits**
(ruling S1, `:707-713`, `:720-721`): a number the card gives is written; when the card gives none, the limit becomes
NULL (the default worked out from the new dose times) when the way of taking changes, that is when the dose times
are replaced by different ones (compared with `schedule.signature`, which also counts the weekdays) or the
as-needed mark changes, and the stored limit stays otherwise. So a confirmed card that changes the dose times no
longer keeps a stored limit that would refuse a scheduled dose (tests
`test_apply_way_with_other_dose_times_and_no_limits_resets_both_to_the_default`,
`test_apply_way_with_the_same_times_and_mark_keeps_the_stored_limits`,
`test_apply_way_writes_the_cards_own_limits_in_every_case`).

**A new medicine** saved from the Scan page (`POST /api/medications`, `insert_medication`, `:443`) stores its
`prescription_meta` whole, the card's token included, so a renewal posted later with that token is the same bag
(tests `test_a_created_medicine_keeps_its_cards_token`,
`test_a_renewal_with_the_token_the_medicine_was_created_with_is_the_same_bag`).

**Every renewal** writes a refill record in `medication_supply` (`sql/init.sql:256`) with the bag's pills and the
note `_renew_note` (`api_medications.py:613-623`): 「續藥」, the dispensing date and the days, nothing about the patient. When the dose
times or the last day changed, the future doses still pending or missed are cleared (`_clear_future_doses`, `:46-57`)
and made again (`_generate_intake_schedule`, `:18-43`). The generator inserts a dose time only when no `intake` row
exists for that patient, medicine and time (`:36-43`, `WHERE NOT EXISTS`), so a dose already taken early, skipped or
waiting for family never gets a second row; this also holds for new medicines, edits and reactivation, which use the
same generator.

### 4. The LINE list

`list_messages` (`app/services/line_photo.py:259-286`) sorts the paper's medicines against the patient's (`_sorted_drafts`,
`:249-252`) and gives each line a mark (`_mark`, `:230-246`, in this order):

| Line | Mark (`:103-107`) | Save all | Renew |
|---|---|---|---|
| `repeated` | 「（照片上重複）」 | no | no |
| `same_bag` | 「（已在清單中）」 | no | no |
| `expired` block | 「（藥品已過期）」 | no | no |
| `ended` block | 「（療程已結束）」 | no | no |
| `renew` | none; the line itself is a renewal line (`_renewal_line`, `:218-227`): `{n}. {name}：續藥，加 {pills} 顆，吃到 {M/D}` (「 顆」 only for tablets and capsules, 「吃到」 only when the last day moves; 「吃到 {YYYY/M/D}」 with the year when the new last day is in another year than today, ruling L2, test `test_a_renewal_into_another_year_names_the_year`) | no | yes |
| `renew_check`, or a new card with a problem or unticked | 「（請在 App 檢查）」 | no | no |
| `new` | none | yes | no |

After the lines come `FOOTER_TEXT` and, when the list is first made, `OPEN_TEXT` (「這份清單保留 24 小時。/ This list
stays open for 24 hours.」, with `LINE_PHOTO_SESSION_HOURS`; only with `open_text`, `:274-275`, which the fresh list
after a partial press leaves out, part 5). The second message holds up to four buttons, LINE's limit for this
message (`:276-282`): 「全部儲存 Save all」 when a `new` line can be saved, 「續藥 Renew」 when a `renew` line can be
renewed, then always 「修改 Change items」 and 「全部刪除 Discard all」. Its text is `BUTTON_TEXT`
「按「全部儲存」就會加入您的藥物清單。」, `RENEW_BUTTON_TEXT` 「按「續藥」會把新藥加到原本的藥，並延長服藥日。」, both on two lines,
or `NOTHING_TEXT` when neither button is there (`:283-284`). The Renew button is a signed postback of its own,
`action=line_photo_renew` (`RENEW_ACTION`, `:48`; `sign_renew` / `verify_renew`, `:170-176`, the same HMAC as the
other three, `_signature`, `:134-136`). Pressing it is the patient's consent: the line above already says how many
pills are added and the new last day.

Two lists from `list_messages` with made-up medicines on 29 Nov (Task 4's preview, `task-4-report.md` in the build
folder; the owner approved this wording on Telegram, 29 Nov 23:12):

```
我讀到 2 種藥：/ I read 2 medicines:
1. Metformin：續藥，加 56 顆，吃到 12/28
2. Amlodipine：1錠，一天 1 次（早上），28 天
要修改的話，請打開 App 的掃描頁。/ To change them, open the Scan page in the app.
這份清單保留 24 小時。/ This list stays open for 24 hours.
[全部儲存 Save all] [續藥 Renew] [修改 Change items] [全部刪除 Discard all]

我讀到 1 種藥：/ I read 1 medicine:
1. Aspirin：1錠，一天 1 次（早上），14 天（療程已結束）
要修改的話，請打開 App 的掃描頁。/ To change them, open the Scan page in the app.
這份清單保留 24 小時。/ This list stays open for 24 hours.
沒有可以直接儲存的藥，請打開 App 的掃描頁檢查。/ Nothing can be saved directly. Please check on the Scan page in the app.
[修改 Change items] [全部刪除 Discard all]
```

### 5. What each button press does

The webhook hands every postback to `line_photo.handle_save` first (`app/routers/api_notify.py:114`); only what is
none of the four photo postbacks goes on to the dose confirmation handler. `handle_save` (`line_photo.py:555-637`)
runs one transaction, locks the draft row (`FOR UPDATE OF d`, `:572-574`) and answers a finished session as before
(`ALREADY_TEXT`, `GONE_TEXT`, `EXPIRED_TEXT`, `:579-584`).

- **Change items** changes nothing and sends the patient to the app (`:585-586`), as since 14 Nov.
- **Discard all** sets the draft `discarded` and clears its result; the patient's medicines are not touched
  (`:587-591`).
- **Save all** and **Renew** check consent again (`:592-593`), then take the patient's press lock,
  `pg_advisory_xact_lock(PRESS_LOCK, u_id)` (`PRESS_LOCK = 4711`, `:51`, `:597`), held until the transaction ends,
  so two presses of one patient (two photos of one bag pressed at once, two presses of one list) run one after the
  other. `_press_drafts` (`:481-536`) then reads the patient's medicines locked `FOR UPDATE` in `med_id` order
  (`:486`, `:471`) and sorts the stored paper again: a press acts on what each line is at the press.
  - `repeated` and `same_bag` lines are named and **dropped** from the session (`_DROPPED`, `:111`; `:499-501`).
  - Blocked and check lines are named with their reason and **kept** (`:502-504`): 「{name}（藥品已過期 / past its
    date）」, 「{name}（療程已結束 / course ended）」, 「{name}（請在 App 檢查 / check in the app）」.
  - A line for the other button is named and kept (`:505-508`): after Save all a renewal line gets
    「{name}（等您按「續藥」/ waits for Renew）」, after Renew a new line 「{name}（等您按「全部儲存」/ waits for Save all）」.
  - **Save all** inserts every `new` line through `insert_medication` (`:515-518`) and renews nothing.
  - **Renew** calls `renew_medication(..., apply_way=False)` for every `renew` line (`:519-520`) and saves nothing
    new. A refusal skips that line only: `same_bag` (renewed from this bag meanwhile, another photo or the Scan
    page) is named 「（已在清單中 / already saved）」 and dropped; any other code is a check line, kept (`:521-526`).
  - A body the medication model refuses is a check line, kept (`:510-514`).
  - The answer starts with how many were saved (`SAVED_*`) or renewed (`RENEWED_TEXT`, `RENEWED_ONE_TEXT`,
    `RENEWED_NONE_TEXT` 「沒有可以續藥的藥。/ Nothing to renew.」, `:71-73`), then the named lines, then
    `LEFT_TEXT` 「還有 {n} 種藥等您在 App 的掃描頁檢查。」 counting only the lines that need the app (not those waiting
    for a button), with `APP_LINK_URL/scan` when that is set (`:528-535`).
- **What is left keeps the session open** (`:602-616`). The draft's result is cut down to the lines left
  (`_remaining`, `:544-552`, which also keeps the paper's first count of medicines as `medicine_count`), the outcome
  is `partial`, and nothing on it can be saved or renewed twice. In the same transaction the list is built again
  from what is left, against the medicines as they are after this press's writes; when it has a Save all or a Renew
  button (`_pressable`, `:539-541`) it is sent after the answer, so a line that now waits for a button always has
  that button. Its count says only what is left ("I read 1 medicine" under a photo of two), and it leaves out the
  sentence on how long the list stays open (`open_text=False`, `:612-613`; ruling L1, test
  `test_the_open_sentence_can_be_left_out`). The earlier buttons stay valid.
- **Nothing left** ends the session: status `saved`, outcome `saved` (Save all) or `renewed` (Renew), `:617-621`. A
  second Renew on a list still open for other lines answers `RENEWED_NONE_TEXT` and what still waits, and adds no
  pills (ledger ruling before Task 4; test `test_a_second_renew_press_adds_nothing`).
- **A failure** rolls the whole press back and answers `SAVE_FAILED_TEXT` (Save all and Renew) or `PRESS_FAILED_TEXT`
  (Change items and Discard all), `:568`, `:624-632`.

Log outcomes of a press (`[LINE] photo save: <outcome>`, no names): `refused`, `already`, `gone`, `expired`,
`change`, `discarded`, `consent`, `partial`, `saved`, `renewed`, `failed`.

### 6. The two dates from the reader

The reader (`app/services/ocr_service.py`) now tells the medicine's date from the prescription's (details in
`docs/OCR.md`, "Two kinds of until date"):

- `use_before` is only the medicine's own date (有效期限, 使用期限, 保存期限, 用藥期限; the prompt, `:71`).
- `fill_by` is the prescription's date (處方期限, 調劑期限, 領藥期限, or a 有效期限 printed for the prescription;
  `:72`). It is stored with the paper's facts (`prescription_meta.fill_by`, `scan.ts:595`) and no rule uses it.
- `med_use_before` is a date printed on one medicine's own line (`ocr_service.py:84`, stored at `:472`).
- A date equal to `fill_by` is the prescription's date read twice and is dropped from `use_before` (`:356-360`) and
  from `med_use_before` (`:443-445`), so a fill-by date never blocks a medicine. On a medicine bag a 有效期限 is the
  medicine's (`:114-115`).

### 7. The Scan page's cards

**New layout, 19 Dec 2026 (the rules, posts and reads below did not change).** The page goes in three steps: photo,
check one medicine at a time, save (`docs/OCR.md`, "The Scan page"). Where this part says *tick box*, step 2 now has the
answers "Yes, add it" / "Yes, renew" (ticked) and "Do not add this medicine" / "Not now" (not ticked), and step 3
says each medicine's state in words; a card that cannot be ticked has no such answer. Amber and blue boxes are now sand
("look at this") and pale green ("for your information"), always with a drawing. The renewal's figures are sentences
(`scan.renewPills`: 「原本還有 6 顆，加上這包 15 顆，一共 21 顆。」), the select for several matches is one button per medicine,
and Remove and Discard all are under 「其他選項」 in step 2 (Discard all also in step 3, Add a medicine only there).

`frontend_source/src/pages/Scan.tsx` and `frontend_source/src/i18n.ts` (keys `scan.*`) as Task 6, its two fix
rounds and Part 2 of the final fix wave left them (the rulings are in the build folder: `task-6-fix-1.md`, letters
A to E; `task-6-fix-2.md`, letters G to J; `final-fix.md`, P1 to P5). Checked against the code on 30 Nov, while the
re-review of Part 2 was still running. Functions and keys are named; their lines are not given.

- **The list.** `readMedicines` reads `GET /api/medications`, keeps the rows that are not archived and makes each
  one safe with `activeMedicineOf`. It answers no list (null) when the read fails (no login, a failed request, a
  refusal, a body that is not a list), with the refusal's status and detail, and an empty list only for a list that
  was read and is empty. It also gives the day each medicine was added (its `created_at`); the page keeps both
  (`holdMedicines`).
- **When the cards are sorted** with `sortDrafts`. When a scan or a LINE list loads (`showPaper`), first with the
  list the page holds, then with the list read now; a failed read keeps the held list and the cards as they are.
  An answer for a paper no longer on screen is dropped, and so is one that comes back after a save began (the
  press raises the same load counter). After every change to a card, with the held list (`updateDraft` through
  `sortCards`; also Add a medicine and Remove). Just before saving, with a list read then: no list read means no
  save, and the page says why next to the button: `scan.notLoggedIn` for a 401, `scan.errors.consent_required` for
  a 403 `consent_required`, else `scan.listUnread`. In practice the 403 is answered by the app's own terms gate
  (`watchConsentRequired` in `App.tsx`), which replaces the page; nothing is posted either way. After the saves,
  with the list read again.
- **The guard before posting.** A ticked card (not saved) that the sort before saving unticked, whose kind
  changed, or a renewal whose figures changed (`sameRenewal`: the medicine, the pills to add, the old pills, the old
  and the new last day), is unticked; nothing is posted in that press and the page says `scan.listChanged`. Only
  one renewal of a medicine is posted per press: a later ticked card that would renew the same medicine as an
  earlier one is unticked, nothing is posted, and the page says `scan.oneRenewalEach` (`scan.listChanged` wins when
  both apply). The page scrolls to the first such card.
- **A token per card** (ruling P1, with the corrections made after Part 2's re-review). `tokenOf` keeps one token
  per card, keyed by the paper's medicine object the card was made from. A card of a LINE list has a stable token,
  `<the list's id>:<fingerprint>`, set when the list loads (`showPaper`). The id is the one in the server's answer
  to `GET /api/line-drafts/{id}` (the id in the address only when the answer has none). The fingerprint
  (`lineFingerprint`) is 16 hex characters worked out from the line's own fields as the reader gave them (the
  name, strength, quantity, the usage text and the days), not from its place in the list and not from the card's
  later edits. Two lines of one list with the same five fields would share it, so the k-th line with the same
  fingerprint (k from 2, in the list's order) gets `<the list's id>:<fingerprint>#<k>`; the first keeps the token
  without the suffix. So the same line carries the same token whenever the list is opened again, also after a LINE
  press cut the stored list down to the lines left (`_remaining`), and the server refuses a renewal of a medicine
  that this line already created or renewed. The suffix depends on the twins' order, but a press never removes an
  earlier twin and keeps a later one: a later line with the same name and strength is `repeated`
  (`scan_rules.py:400-408`) and every press drops it (`line_photo.py:499-501`), and two lines with no readable name
  (which match no name, `scan_rules.py:248-249`) are never `repeated` and both stay kept for the app, in their
  order. A camera scan's card gets a random token at its first post (`newToken`:
  `crypto.randomUUID`, or the same form from `crypto.getRandomValues` where `randomUUID` is missing, as on plain
  http on the home network), kept after. A card added by hand (`addBlankDraft`) gets a medicine object of its own,
  so a random token of its own. `withToken` puts the token in `prescription_meta.scan_token` of both bodies. What
  the server does with it: part 3.
- **What each card says.** `repeated`: `scan.kindRepeated`; `same_bag`: `scan.kindSameBag`; `renew`:
  `scan.kindRenew`; `renew_check`: `scan.kindRenewCheck`, or `scan.renewWhich` with `scan.renewPickFirst` while several
  medicines match and none is picked; `ended`: `scan.blockEnded` (`scan.blockEndedRenew` on a renewal card); `expired`:
  `scan.blockExpired`. The tick box is disabled for `repeated`, `same_bag`, every block and an unpicked
  several-match card. Amber with the warning icon is only for `repeated`, `same_bag` and the two blocks. The renew,
  check-first and pick-first notices are blue with an information icon, and those cards are not faded while
  unticked. A blocked renewal card stays faded and has no blue invitation sentence: its blue box keeps only the
  figures and the refill line, and the amber block text is its notice.
- **A renewal card.** The tick is labelled `scan.renewTick` and is never set by the page. The last-day field is
  hidden (the days field stays); the amount field is labelled `scan.renewBagPills` for tablets and capsules, else
  `scan.renewBagDoses`. The blue box shows `scan.renewPills` or `scan.renewDoses` (old + added → new),
  `scan.renewLastDay` when the renewal gives a new last day, and `scan.lastRefill`, the day of the newest row of
  `GET /api/medications/{id}/supply` (`api_medications.py:820-821`; `lastRefillDay`). For a medicine with no refill
  record it shows `scan.addedOn` (「加入日期：{{date}}」), the day the medicine was added (ruling P5). A check-first
  card also shows `scan.renewChange` lines (`renewalChanges`) for what the confirmed renewal really replaces when
  it differs: the strength (only when the card has one), the dose form, the amount each time, one line for when to
  take it (the as-needed mark with the dose times and meal marks; a card with no dose time keeps the stored ones),
  and the two limits as the confirmation writes them (ruling P4): `medications.minGapHours` (the gap in hours) and
  `medications.maxDaily`, with `scan.limitDefault` (「依服用時間計算」) for the default. The new limit is the number
  the card states; with none, the default when the way of taking changes (the card has dose times whose clock
  times differ from the stored ones, worked out with a copy of the server's four preset dose times, `PRESET_TIMES`,
  or the as-needed mark differs); else the stored limit, and then no line. `scan.renewDaysKept` is added for a
  medicine taken only on some weekdays. With several matches a select (`scan.renewWhich`) sets which medicine the
  bag is for.
- **Saving.** A ticked `new` card posts `medicationPayload` to `POST /api/medications`; a ticked `renew` card posts
  `renewalPayload` to `POST /api/medications/{id}/renew`; a confirmed `renew_check` card adds `?apply_way=true`.
  Both carry the card's token. What a post hears back:
  - OK: the card is saved.
  - 409 `same_bag` on a renewal: the card is *settled* (`isSettled`), not failed: unticked, and it says
    `scan.renewSameBag` until the sort makes it a `same_bag` card, whose amber notice then says it (unless the read
    after the loop shows that its own token is on the medicine; then it is saved, below).
  - Any other refusal, no answer or a 5xx: the card is failed, with the page's own words (`saveErrorKey`). A
    renewal's tick is cleared, so it is never posted again by itself; a new card keeps its tick.
  - After the loop the list is read again (`readMedicines`). The token is looked at first (`savedByToken`,
    `storedByToken`): a card posted in this press that did not answer OK, a 409 `same_bag` included, or a card
    that failed earlier, whose token is now on its own medicine (for a renewal the medicine it renews, for a new
    card a medicine of the same name) was stored after all: it becomes saved (ruling P2, which replaced Task 6's
    G.3). The same check runs on the list read just before saving, for the cards that failed earlier, before the
    guard compares the cards: a dropped connection loses the answer and the read after it together, and the next
    press finds out. Such a card goes back to what it sent: the page keeps a copy of each card as it was posted
    when the post may have stored it (an OK answer, no answer or a 5xx; a refusal stored nothing), and that copy
    is shown as saved. When the patient edited the card after that post, the card also says `scan.savedAsSent`
    (「這個藥已經儲存了，內容是第一次送出時的樣子。您之後的修改沒有儲存；要修改請到「我的藥物」。」), so no edit that was
    never stored is shown as saved. Then the cards are sorted with that list, and
    the refill day of every medicine a renewal was posted to is asked again (`forgetRefills`; the refill days are
    also cleared when a paper loads). Only when this list cannot be read does a renewal with no answer or a 5xx
    say `scan.renewUnknown`, which asks the patient to check the pills and the last refill day before ticking
    again. A renewal ticked again posts the same token, so a first post that was stored after all is refused as
    the same bag.
  - While any card is failed, the page says `scan.someFailed` next to the button and does not show the green
    "all added" box.
- **A LINE list opened in the app** is finished (`POST /api/line-drafts/{id}/saved`) when `listDone` holds: some
  card is saved or settled, no card is failed, no ticked card is left unsaved, and no renewal card waits for a tick
  (`waitsForTick`: a `renew` or `renew_check` card that is not blocked, not saved and not settled). It is checked
  after a press, and after a card is removed or unticked (`finishIfAllSaved`). When renewal cards wait, the green
  box says `scan.renewalsWaiting` (「還有 {{count}} 個藥可以續藥，按那個藥就可以決定。」). This is ruling P3: it took back the
  earlier call that a list was finished while a renewal card was never ticked, because LINE's Renew then answered
  "Already saved" for a renewal that never happened.
- **A hint removed.** `scan.courseEnded`, which invited clearing a passed last day, is gone in both languages
  (ruling E.1): a past last day always has the `ended` block once the cards are sorted (a page left open past
  midnight is sorted again at the next change and before saving), and no hint shows under the last-day field of a
  repeated, same-bag or blocked card. Emptying the last-day field by hand still lifts the `ended` block of a new
  card (the owner's decision 3 in `HANDOFF.md` section 20).

### 8. Tests and what is not done

| Tests | What they hold |
|---|---|
| `tests/test_scan_rules.py`, `tests/scan_parity.json` (83 cases on 30 Nov), `frontend_source/tests/scan.unit.ts` (61 rule tests) | The kinds, blocks and renewals; both twins equal; R1 (`test_r1_corrected_an_unread_strength_never_makes_a_read_one_repeated`) and R2 |
| `tests/test_medication_renew.py` | `renew_medication` and the route: refusals, plain and `apply_way`, the limits under `apply_way` (S1), the token (S2), the 10 000-pill bound (`test_a_renewal_of_ten_thousand_pills_or_more_is_refused`), the dose rows |
| `tests/test_line_photo_receive.py` | The list: marks, renewal line, buttons (`test_a_renewal_line_and_four_buttons`, `test_marks_for_every_blocked_kind`), the year (`test_a_renewal_into_another_year_names_the_year`), the open sentence (`test_the_open_sentence_can_be_left_out`), a stated limit (`test_a_limit_the_paper_states_again_is_read_from_the_medicine`) |
| `tests/test_line_photo_save.py` | The presses: `test_save_all_renews_nothing`, `test_renew_renews_and_leaves_the_new_ones`, `test_only_the_plain_renewal_of_four_is_renewed`, `test_two_photos_of_one_bag_saved_at_the_same_moment_save_once`, `test_an_unread_strength_between_two_read_ones_never_drops_a_read_one`, the fresh list (`test_the_fresh_list_is_read_after_the_press_writes`). Its fake database deletes and inserts dose rows as PostgreSQL does and keeps the two limits of a saved medicine (`test_a_saved_medicine_keeps_its_limits_for_the_next_read`) |
| `tests/test_ocr_service.py` | The two dates |
| `frontend_source/tests/scan.spec.ts` | The Scan page's cards (64 tests after the page's last change, `task-6-report.md`, "Occurrence number"; the same checks in the new layout plus 15 since 19-20 Dec) |

Not done: no real photo of a medicine bag read with the new code (the running app was rebuilt
on 30 Nov 02:32 and tested on LINE with made-up sample lists). semgrep was run on 30 Nov over the
17 changed or new code and config files of the working tree, with metrics off: 11 findings, none needs a fix (the
triage is in `HANDOFF.md` section 20). How to test by hand, and the owner's decisions: `HANDOFF.md` section 20.

## Update of 14 Nov 2026: one photo is one session

This part is newer than the rest of the document. Where the steps and code excerpts below say something else, this
part is right (not committed when it was written; branch `version-4-competition`).

1. **The list on LINE has up to three buttons** (since 29 Nov up to four: 「續藥 Renew」 comes after Save all, see the
   first section). 「全部儲存 Save all」 (only when something can be saved),
   「修改 Change items」 and 「全部刪除 Discard all」. The list also says how long it stays open:
   `LINE_PHOTO_SESSION_HOURS`, 24 by default. A list of one medicine now says "1 medicine".
   **Change items** changes nothing by itself. The bot answers with a second message that sends the patient to the
   app: 「要修改這份清單，請打開 App。首頁會出現「LINE 傳來的新藥」，按「現在檢查」就可以修改、新增或移除藥物，再儲存。」.
   The same message also names the fallback: the Scan page's "From LINE" row. When `APP_LINK_URL` is set, the
   answer also has a button 「打開 App Open the app」 that opens the Scan page with this list. A phone that is not
   logged in there (LINE's own browser usually is not) logs in first and lands on the dashboard, where the pop-up
   offers that same list. On a finished session Change items answers like the other buttons (see 6).
2. **The dashboard announces it.** After login, when a list waits, a small pop-up says how many medicines on
   the LINE list wait to be checked and how much time is left. 「現在檢查 Review now」 opens the Scan page with the list open; 「稍後 Later」
   hides the pop-up for this browser session (the list still waits on the Scan page).
3. **The Scan page is the review page.** While a LINE list is open, each card has a Remove button, there is
   「新增一種藥 Add a medicine」 for one the photo missed, the time left is shown, and every field can be changed as
   before. Saving the cards ends the session.
4. **Discard all** (LINE, or the Scan page after one confirmation) ends the session without saving anything
   more. It only drops this list and its OCR result. The medicines the patient already has, including ones saved
   from this list by an earlier Save all, are never deleted or changed, and the answer says so: 「已刪除這份清單。
   已經儲存的藥不受影響。」.
5. **Save all on LINE keeps the left-out medicines.** If some medicines need a check in the app, the ready ones
   are saved, the answer says how many still wait, and the session stays open so the pop-up and the Scan page
   still offer them. The draft then keeps only the medicines still to check, so a second press or a save in the
   app can never store the others twice. If nothing is left out, the session ends as before. (Since 29 Nov the
   same holds for Renew, lines waiting for the other button are kept too, and the list as it is now follows the
   answer when it has a button: first section, part 5.)
6. **After the end, the LINE buttons do nothing.** Saved: 「已經儲存過了。」. Discarded: 「這份清單已刪除。」. Timed
   out: 「這份清單已過期，請重新傳送照片。」.

| What | Where |
|---|---|
| Buttons, texts, the postbacks (four since 29 Nov) | `app/services/line_photo.py` (`list_messages`, `sign_change`, `verify_change`, `change_messages`, `sign_discard`, `verify_discard`, `sign_renew`, `verify_renew`, `handle_save`, `_press_drafts` (was `_save_drafts` until 29 Nov), `_remaining`) |
| Status `discarded` | `sql/init.sql` (`line_photo_draft_status_check`) |
| `expires_at` in the answers, `POST /api/line-drafts/{id}/discard` | `app/routers/api_line_drafts.py` |
| Settings | `LINE_PHOTO_SESSION_HOURS`, `APP_LINK_URL` in `app/config.py` and `.env.example` |
| Pop-up | `frontend_source/src/components/LineDraftPopup.tsx`, rendered by `components/Layout.tsx` on `/dashboard` |
| Review page | `frontend_source/src/pages/Scan.tsx` (`?line=<id>`, Remove, Add a medicine, Discard all), `src/lib/line-drafts.ts` (also keeps the list a logged-out link asked for) |
| Log outcomes of a button press | `refused`, `already`, `gone`, `expired`, `consent`, `change`, `discarded`, `partial`, `saved`, `failed` (since 29 Nov also `renewed`) |

`APP_LINK_URL` is the address the patient's phone opens the web app at. Since 15 Nov 2026 it is the tunnel's
second hostname, `https://medcare.example.com`, which works from any network, lets the phone's camera work
and sits behind Cloudflare Access: [web-app-over-tunnel.md](web-app-over-tunnel.md). A LAN address
(`http://<this PC's address>:8080`, never 8001, the robot's port) also works, but only on the home network and
without the camera. Empty means the answer to Change items has no button, only the words.

**Tried on a real LINE account (14 and 15 Nov):** two sample lists with made-up medicines were pushed to the one
linked patient account through the outbox, each marked as a test. The first (old code still running) showed the
list and two buttons. The second (after the rebuild) was a real `pending` draft, so the three buttons and the
dashboard pop-up worked as after a real photo. A real photo sent by the patient was not part of these two.

### Real photos, 15 Nov 2026: what was tested and what the log showed

The user sent three photos of one hospital medicine bag (one medicine, once a day after breakfast, 14 days) from
the linked LINE account, at 18:03, 18:04 and 18:06 Taipei. In the first the bag's dates were readable; in the
second the name and the dates were covered. No name, no medicine and no OCR text is written here.

| What happened | App log line |
|---|---|
| Each photo arrived and was read | `[LINE] webhook event: message`, then `[OCR] Gemini pass: ...`, then `[LINE] photo: read` (three times) |
| The list was opened in the app | `GET /api/line-drafts`, `GET /api/line-drafts/<id>`, `GET /api/medications` |
| Discard all pressed on LINE | `[LINE] webhook event: postback`, `[LINE] photo save: discarded` |
| Discard all pressed in the app | `POST /api/line-drafts/<id>/discard` 200 |
| A button pressed on a list already discarded | `[LINE] photo save: gone` (twice) |

All four drafts of the day (the sample and the three photos) ended `discarded` with `result` empty, as designed.
That also means the OCR's reading of these photos cannot be looked up afterwards: a discard erases it.

**Photo 1 had no Save all button, and that is right.** The bag was dispensed on 30 Oct for 14 days, so the course's
last day is 12 Nov. On 15 Nov that is past, so the medicine is marked 「（請在 App 檢查）」, nothing is ready to
save, and the list has only Change items and Discard all. (Since 29 Nov such a line is marked 「（療程已結束）」
instead, and on the Scan page its card cannot be ticked either: the `ended` block of the first section.)

**Photo 2 showed the last day 28 Nov 2026, a date that is not on the paper.** It is worked out, not read. With the
dispensing date covered, the course starts today: 15 Nov + 14 days - 1 = 28 Nov. That medicine is ready to save,
so its list has all three buttons.

### How the last day of a course is worked out

The Scan page and LINE use the same rule (`frontend_source/src/lib/scan.ts:166-197` and its Python twin
`app/services/scan_rules.py:167-195`, held equal by `tests/scan_parity.json`; between the two functions, since
29 Nov, sit `use_before_of` and `blocking_use_before` of the first section):

```python
def course_start(result: dict, today: str) -> str:
    for date in (result.get("date_dispensed"), result.get("visit_date")):
        if date and _is_iso(date):
            return date
    return today


def last_day_for(start: str, days, use_before=None) -> str:
    if days and days > 0:
        return _add_days(start, days - 1)
    return use_before if use_before and _is_iso(use_before) else ""
```

1. **The first day** is the dispensing date; without one, the visit date; without either, **today**.
2. **The last day** is the first day + the number of days - 1. Only when the paper gives no number of days is the
   printed use-before date used; with neither there is no last day.
3. **A last day before today** means the course has ended by the paper. Since 29 Nov this is the `ended` block
   (`scan_rules.py:440-443`): on LINE the line gets 「（療程已結束）」 and no button saves it; on the Scan page the
   card cannot be ticked until the days or the last day are corrected (its problem is still `lastDayPast`,
   `scan_rules.py:477-478`). Before 29 Nov the line got 「（請在 App 檢查）」 and the patient could tick the card in
   the app.

Checked on 15 Nov with a made-up medicine (14 days) in the running app, `today` 2026-11-15:

| Dates on the paper | First day | Last day | Ticked | Problem |
|---|---|---|---|---|
| dispensed 2026-10-30 | 2026-10-30 | 2026-11-12 | no | `lastDayPast` (since 29 Nov also the `ended` block) |
| none readable | 2026-11-15 (today) | 2026-11-28 | yes | none |

**Open question for the user (asked 15 Nov, not answered yet):** when no date can be read, should the course still
start today? The other choices discussed: leave the last day empty, or have the patient pick the first day. A
change has to be made in `scan.ts` and `scan_rules.py` together, with the golden file regenerated.

## What it does

A patient takes a photo of a medicine bag or prescription and sends it to the LINE bot in a one-to-one chat. The server checks who sent it, reads the photo with the same OCR (text reading) service as the Scan page, and answers with a numbered list of the medicines it found. Under the list there is a button 「全部儲存 Save all」. When the patient presses it, the server saves the same medicines the Scan page would save, once, in one database transaction. Medicines that are already on the list, or that have a problem, are skipped and named in the answer. (Replaced on 29 Nov: a medicine already on the list is no longer skipped as a duplicate. A new bag of it is a renewal with its own button 「續藥 Renew」; the same bag again, a medicine printed twice, an expired medicine and an ended course are not stored. See the first section.) The photo itself is never stored; only the OCR result is kept, for 24 hours, and the Scan page also shows it as a "From LINE" row that opens into the usual cards.

## The flow

Every answer the patient sees is a LINE text. The exact texts are copied from `app/services/line_photo.py` (each one is Chinese, then " / ", then English).

1. **The patient sends a photo.** LINE calls the webhook `POST /api/notify/webhook/line`. The server checks the `X-Line-Signature` header first. A bad signature, or an empty `LINE_CHANNEL_SECRET`, gives HTTP 401 and nothing else happens.
2. **The webhook sends image events to `line_photo.receive`.** If `receive` itself crashes, the webhook logs it and goes on with the next event (the patient gets no answer).
3. **Only a one-to-one chat counts.** A photo sent in a group or a room is ignored silently (outcome `ignored`).
4. **Who sent it.** The sender's LINE id must belong to exactly one active patient account (`"user".line_id`).
   - A family contact (and no patient account) gets `FAMILY_TEXT`: 「只有病人本人可以用照片新增藥物。/ Only the patient can add medicines by photo.」 (outcome `family`).
   - An unknown sender gets `NOT_LINKED_TEXT`: 「請先在 App 裡連結您的 LINE。/ Please link your LINE in the app first.」 (outcome `not_linked`).
   - Two active accounts on the same LINE id also get `NOT_LINKED_TEXT`, but the log says `shared_line_id`.
   - These three answers go straight back with the reply token (`reply_text`), because there is no single patient to file them under.
5. **Consent.** The patient must have accepted the current terms (`core` consent). If not, they get `CONSENT_TEXT`: 「請先打開 App 並同意使用條款。/ Please open the app and accept the terms first.」 (outcome `consent`). Nothing is downloaded.
6. **One draft row per photo.** The server inserts a row in `line_photo_draft` with status `reading`. The row is keyed by LINE's message id, so if LINE delivers the same photo twice, the second one does nothing and gets no answer (outcome `duplicate`).
7. **10 photos an hour.** If this patient sent more than 10 photos in the last hour (this one included), the 11th gets `TOO_MANY_TEXT`: 「目前照片太多，請稍後再試。/ Too many photos right now, please try again later.」 (draft status `refused`, outcome `too_many`).
8. **The photo must be held by LINE.** A photo whose content is held somewhere else (`contentProvider` is not `line`) is not downloaded. The patient gets `UNREADABLE_TEXT`: 「我看不清楚這張照片，請在光線好的地方再拍一次。/ I couldn't read this photo. Please take it again in good light.」 (draft `failed`, outcome `external`).
9. **Reading starts in the background.** The webhook returns to LINE at once. A background task (`process`) does the rest.
10. **Loading animation and download.** The bot shows LINE's "…" loading animation in the chat for up to 60 seconds, then downloads the photo.
    - Bigger than 10 MB: `TOO_BIG_TEXT`: 「這張照片太大了，請傳小一點的照片。/ This photo is too large. Please send a smaller one.」 (outcome `too_large`).
    - Download failed: `BUSY_TEXT`: 「讀取服務現在忙碌中，請過幾分鐘再傳一次。/ The reader is busy right now. Please send the photo again in a few minutes.」 (outcome `download_failed`).
11. **OCR.** `OCRService.process_image` reads the photo. It may take at most `OCR_GEMINI_IMAGE_BUDGET` seconds (45) with a Gemini key, or `OLLAMA_TIMEOUT` (180) without one.
    - The photo cannot be read (codes `invalid_image`, `ocr_no_prescription_text`, `ocr_incomplete_schedule`): `UNREADABLE_TEXT` (outcome `unreadable`).
    - Any other OCR error, a timeout, or a crash in the reader: `BUSY_TEXT` (outcome `busy`).
    - Anything else that goes wrong (for example the database): `BUSY_TEXT` (outcome `error`). If even that answer fails, it is only logged.
12. **The list.** The result is stored in the draft (status `pending`) and the list is sent. It starts with 「我讀到 N 種藥：/ I read N medicines:」, then one numbered line per medicine (name, amount, times a day, days). A medicine that is already on the patient's list gets 「（已在清單中）」 after it; one with a problem (or a course that already ended) gets 「（請在 App 檢查）」 (replaced on 29 Nov: the marks, the renewal line and the Renew button are in the first section, part 4; 「（已在清單中）」 now means the same bag). The last line is `FOOTER_TEXT`: 「要修改的話，請打開 App 的掃描頁。/ To change them, open the Scan page in the app.」.
    - If at least one medicine can be saved, a second message has the text 「按「全部儲存」就會加入您的藥物清單。」 and the button 「全部儲存 Save all」.
    - If nothing can be saved, the second message is `NOTHING_TEXT`: 「沒有可以直接儲存的藥，請打開 App 的掃描頁檢查。/ Nothing can be saved directly. Please check on the Scan page in the app.」 and there is no button. (Since 14 Nov Change items and Discard all are always there, and since 29 Nov Renew when a line can be renewed: first section, part 4.)
13. **The patient presses Save all.** LINE sends a postback. The webhook first gives it to `line_photo.handle_save`. If the data is not a signed Save all postback (for example a family member's dose confirmation button, or tampered data), `handle_save` returns nothing and the postback goes on to the dose confirmation handler.
14. **Save all checks, in one transaction with the draft row locked:**
    - The draft does not exist, or the person who pressed is not the draft's owner, or the owner account is no longer active: `EXPIRED_TEXT`: 「這份清單已過期，請重新傳送照片。/ This list has expired. Please send the photo again.」 (outcome `refused`; answered straight back with the reply token).
    - Already saved: `ALREADY_TEXT`: 「已經儲存過了。/ Already saved.」 (outcome `already`). This is what a second press gets.
    - Not `pending`, or older than 24 hours: `EXPIRED_TEXT` (outcome `expired`).
    - Consent no longer current: `CONSENT_TEXT` (outcome `consent`).
15. **Saving** (replaced on 29 Nov by the first section, part 5: Save all and Renew sort the paper again at the press; nothing is skipped as a duplicate by its name any more). The server rebuilds the Scan page's cards from the stored OCR result (`scan_rules`), skips duplicates and problems, and inserts each remaining medicine with the same function the Scan page's save uses (`insert_medication`). The draft becomes `saved`. The answer is one head line and one line per skipped medicine:
    - 0 saved: 「沒有新的藥需要儲存。/ Nothing new to save.」; 1 saved: 「已儲存 1 種藥。/ Saved 1 medicine.」; more: 「已儲存 {n} 種藥。/ Saved {n} medicines.」 with the number.
    - A skipped duplicate: 「{name}（已在清單中 / already saved）」; a skipped problem: 「{name}（請在 App 檢查 / check in the app）」 (`{name}` is the medicine's name).
    - If anything fails, everything of this press is rolled back and the patient gets `SAVE_FAILED_TEXT`: 「儲存失敗，請在 App 的掃描頁再試一次。/ Couldn't save. Please try again on the Scan page in the app.」 (outcome `failed`).
16. **How answers are sent.** Every answer that belongs to a patient goes into `notification_outbox` with kind `line_photo` and priority 1. The outbox dispatcher uses the free reply token while it is fresh (50 seconds after the webhook received the event), otherwise it pushes the message.
17. **A restart in the middle.** At start-up, `sweep_stale` finds drafts still `reading` 3 minutes after the photo came. Nothing will finish them, so they become `failed` (`interrupted`) and the patient gets `BUSY_TEXT` by push (only when the account still has a LINE id).
18. **The Scan page.** The page lists the patient's own `pending` drafts that are less than 24 hours old as rows "來自 LINE：N 種藥，HH:MM" / "From LINE: N medicines, HH:MM" with an Open button. Open fills the usual cards from the stored result (no photo is shown). When every ticked card saves, the page marks the draft `saved`, so the LINE button then answers `ALREADY_TEXT` (since 29 Nov the rule is `listDone`: a renewal refused as the same bag counts as settled, and a renewal card still waiting for a tick keeps the list open; first section, part 7). If the draft can no longer be opened, the page says 「這張 LINE 照片已無法開啟，可能已過期或已加入。」 / "This LINE photo can no longer be opened. It may have expired or been saved already."
19. **Export and clean-up.** The account export includes `line_photo_draft`. Every night at 03:30, and after a restore, drafts past their 24 hours are deleted.

## Diagram

```mermaid
flowchart TD
    A[Patient sends a photo in LINE] --> B{Signature valid?}
    B -- no --> B1[HTTP 401, nothing happens]
    B -- yes --> C{One-to-one chat?}
    C -- no --> C1[ignored, no answer]
    C -- yes --> D{Exactly one active patient<br/>with this LINE id?}
    D -- no, family contact --> D1[FAMILY_TEXT]
    D -- no, unknown or two accounts --> D2[NOT_LINKED_TEXT]
    D -- yes --> E{core consent current?}
    E -- no --> E1[CONSENT_TEXT]
    E -- yes --> F{New LINE message id?}
    F -- no --> F1[duplicate, no answer]
    F -- yes, draft row 'reading' --> G{More than 10 photos<br/>in the last hour?}
    G -- yes --> G1[TOO_MANY_TEXT, draft 'refused']
    G -- no --> H{Content held by LINE?}
    H -- no --> H1[UNREADABLE_TEXT, external]
    H -- yes --> I[Background: loading animation, download]
    I -- over 10 MB --> I1[TOO_BIG_TEXT]
    I -- download failed --> I2[BUSY_TEXT]
    I -- ok --> J[OCRService.process_image]
    J -- photo unreadable --> J1[UNREADABLE_TEXT]
    J -- reader error or timeout --> J2[BUSY_TEXT]
    J -- ok --> K[Draft 'pending', list sent]
    K -- something savable --> K1[List + Save all button]
    K -- nothing savable --> K2[List + NOTHING_TEXT]
    K1 --> L[Patient presses Save all]
    L --> M{Signed Save all postback?}
    M -- no --> M1[Goes to dose confirmation handler]
    M -- yes --> N{Owner, active, row locked}
    N -- no --> N1[EXPIRED_TEXT, refused]
    N -- already saved --> N2[ALREADY_TEXT]
    N -- not pending or over 24 h --> N3[EXPIRED_TEXT]
    N -- consent gone --> N4[CONSENT_TEXT]
    N -- ok --> O[scan_rules + insert_medication<br/>draft 'saved']
    O -- ok --> O1[SAVED texts + skipped names]
    O -- error, rolled back --> O2[SAVE_FAILED_TEXT]
    K --> P[Scan page: From LINE row]
    P --> Q[Open, usual cards, save, draft 'saved']
    R[App start-up] --> S[sweep_stale: 'reading' over 3 min<br/>becomes failed, BUSY_TEXT by push]
    T[Nightly 03:30] --> U[Delete drafts past 24 h]
```

The diagram shows the flow of 8 Nov. The buttons of 14 Nov and 29 Nov (Change items, Discard all, Renew) and what
each press does are in the first two sections.

## The code that runs it

The excerpts below are the code of 8 Nov (`e96ecf6`). Where an excerpt is marked "Replaced on 29 Nov", that code is
gone; the first section names the code that runs now.

### Step 1: the webhook checks LINE's signature

`app/routers/api_notify.py:76-93`

```python
@router.post("/webhook/line")
async def line_webhook(request: Request):
    """
    Handle incoming messages from LINE bot.
    Caregivers send verification codes here to link their LINE user_id.
    """
    received_at = datetime.datetime.now(datetime.timezone.utc)   # when we got it, never LINE's event timestamp
    raw_body = await request.body()

    # Verify X-Line-Signature before processing any events
    if not LINE_CHANNEL_SECRET:
        return JSONResponse({"error": "LINE channel secret not configured"}, status_code=401)
    signature = request.headers.get("X-Line-Signature", "")
    expected = base64.b64encode(
        hmac.new(LINE_CHANNEL_SECRET.encode(), raw_body, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected, signature.encode("utf-8")):
        return JSONResponse({"error": "Invalid signature"}, status_code=401)
```

Every LINE call is checked with the channel secret before any event is read. `received_at` is the server's own time; it later decides how long the reply token is still fresh.

### Steps 2 and 13: images go to `receive`, postbacks to `handle_save` first

`app/routers/api_notify.py:103-120`

```python
        if event.get("type") == "postback":
            # A patient's Save all under a medicine photo's list (services/line_photo.py), else caregiver
            # confirmation buttons. Invalid or unauthorised postbacks
            # change nothing and get no reply (the reason is logged); replies go through the outbox.
            try:
                data = (event.get("postback") or {}).get("data", "")
                sender = (event.get("source") or {}).get("userId", "")
                token = _usable_reply_token(event)
                result = None
                async with pool.acquire() as conn:
                    if await line_photo.handle_save(conn, data, sender, token, received_at) is None:
                        result = await dose_confirmation.handle_postback(
                            conn, data, sender, token, received_at=received_at)
                if result is not None:
                    log.info("[LINE] postback applied: %s", result.get("status"))
            except Exception as exc:
                print(f"[LINE] postback handling failed: {exc}")
            continue
```

`app/routers/api_notify.py:134-141`

```python
        msg = event["message"]
        if msg.get("type") == "image":
            # A medicine photo (services/line_photo.py): checked here, read in the background.
            try:
                await line_photo.receive(event, received_at)
            except Exception as exc:
                log.warning("[LINE] photo handling failed: %s", type(exc).__name__)
            continue
```

A postback is first offered to `line_photo.handle_save`; only when that returns `None` (not a Save all) does the dose confirmation handler see it. An image event goes to `line_photo.receive`; a crash there is logged by its class name only.

`_usable_reply_token` (`app/routers/api_notify.py:40-45`) gives a reply token only in a one-to-one chat:

```python
def _usable_reply_token(event: dict) -> str | None:
    """A reply lands in the chat the event came from: use the token only in a one-to-one chat, so an answer
    typed or pressed in a group or room is never shown to the whole group (it goes by push instead)."""
    if (event.get("source") or {}).get("type") != "user":
        return None
    return event.get("replyToken")
```

### The fixed values and every message text

`app/services/line_photo.py:32-41`

```python
KIND = "line_photo"
PRIORITY = 1
MAX_BYTES = 10 * 1024 * 1024
PER_HOUR = 10
LOADING_SECONDS = 60
STALE_MINUTES = 3        # a read still `reading` this long after its photo came was cut off (a restart, a shutdown)
SAVE_ACTION = "line_photo_save"
_SIG_HEX = 16
_MAX_DATA = 300          # LINE's limit on postback data
_MAX_TEXT = 5000         # LINE's limit on a text message
```

`app/services/line_photo.py:43-61`

```python
NOT_LINKED_TEXT = "請先在 App 裡連結您的 LINE。/ Please link your LINE in the app first."
FAMILY_TEXT = "只有病人本人可以用照片新增藥物。/ Only the patient can add medicines by photo."
CONSENT_TEXT = "請先打開 App 並同意使用條款。/ Please open the app and accept the terms first."
TOO_MANY_TEXT = "目前照片太多，請稍後再試。/ Too many photos right now, please try again later."
TOO_BIG_TEXT = "這張照片太大了，請傳小一點的照片。/ This photo is too large. Please send a smaller one."
UNREADABLE_TEXT = "我看不清楚這張照片，請在光線好的地方再拍一次。/ I couldn't read this photo. Please take it again in good light."
BUSY_TEXT = "讀取服務現在忙碌中，請過幾分鐘再傳一次。/ The reader is busy right now. Please send the photo again in a few minutes."
FOOTER_TEXT = "要修改的話，請打開 App 的掃描頁。/ To change them, open the Scan page in the app."
NOTHING_TEXT = "沒有可以直接儲存的藥，請打開 App 的掃描頁檢查。/ Nothing can be saved directly. Please check on the Scan page in the app."
SAVED_TEXT = "已儲存 {n} 種藥。/ Saved {n} medicines."
SAVED_ONE_TEXT = "已儲存 1 種藥。/ Saved 1 medicine."
SAVED_NONE_TEXT = "沒有新的藥需要儲存。/ Nothing new to save."
ALREADY_TEXT = "已經儲存過了。/ Already saved."
EXPIRED_TEXT = "這份清單已過期，請重新傳送照片。/ This list has expired. Please send the photo again."
SAVE_FAILED_TEXT = "儲存失敗，請在 App 的掃描頁再試一次。/ Couldn't save. Please try again on the Scan page in the app."
SKIPPED_DUPLICATE = "{name}（已在清單中 / already saved）"
SKIPPED_CHECK = "{name}（請在 App 檢查 / check in the app）"
SAVE_LABEL = "全部儲存 Save all"
BUTTON_TEXT = "按「全部儲存」就會加入您的藥物清單。"
```

`app/services/line_photo.py:63-67`

```python
# OCR codes that mean the photo itself could not be read; every other failure is the reader's.
UNREADABLE_CODES = frozenset({"invalid_image", "ocr_no_prescription_text", "ocr_incomplete_schedule"})
SLOT_WORDS = {"morning": "早上", "noon": "中午", "night": "晚上", "bedtime": "睡前"}
DUPLICATE_MARK = "（已在清單中）"
CHECK_MARK = "（請在 App 檢查）"
```

All limits and all patient texts live here. `UNREADABLE_CODES` decides which OCR errors mean "the photo is bad" (answered with `UNREADABLE_TEXT`) and which mean "the reader is busy" (`BUSY_TEXT`).

### Steps 3 and 4: one-to-one chat, one active patient, family refused

`app/services/line_photo.py:189-213`

```python
async def receive(event: dict, received_at: datetime) -> str:
    """Handle one image event. Returns its outcome; `reading` means `process` now runs in the background and logs
    the photo's one line when it ends (every other outcome is logged here)."""
    source = event.get("source") or {}
    sender = source.get("userId") or ""
    if source.get("type") != "user" or not sender:
        return _logged("ignored")
    message = event.get("message") or {}
    message_id = str(message.get("id") or "")
    reply_token = event.get("replyToken")
    line_svc = LineService.get_instance()

    async with get_pool().acquire() as conn:
        patients = await conn.fetch('SELECT u_id FROM "user" WHERE line_id = $1 AND user_active = TRUE', sender)
        family = not patients and await conn.fetchval(
            "SELECT 1 FROM family_contacts WHERE line_id = $1 AND relationship IS DISTINCT FROM 'user' LIMIT 1",
            sender) is not None
    if len(patients) != 1:
        if family:
            outcome, text = "family", FAMILY_TEXT
        else:   # two active accounts on one LINE id get the unlinked answer, but their own outcome in the log
            outcome, text = ("shared_line_id" if patients else "not_linked"), NOT_LINKED_TEXT
        await asyncio.to_thread(line_svc.reply_text, reply_token, sender, text)
        return _logged(outcome)
    u_id = patients[0]["u_id"]
```

The sender must be a `user` source (a one-to-one chat). The query looks for active patient accounts with this LINE id; the family check runs only when there is no patient. These refusals are sent at once with `reply_text`, because no patient owns them.

### Step 5: the consent check

`app/services/line_photo.py:215-220`

```python
    if not consent_service.is_current(await consent_service.get_state(u_id), "core"):
        async with get_pool().acquire() as conn:
            await _answer(conn, u_id, sender, [_text(CONSENT_TEXT)], f"line_photo:msg:{message_id}:consent",
                          reply_token, received_at)
        outbox.wake()
        return _logged("consent")
```

Without current `core` consent the patient gets `CONSENT_TEXT` through the outbox, and no draft row is written.

### Steps 6, 7, 8 and 9: the draft row, the hourly limit, external content, the background task

`app/services/line_photo.py:222-240`

```python
    draft_id = str(uuid.uuid4())
    async with get_pool().acquire() as conn:
        inserted = await conn.fetchval(
            "INSERT INTO line_photo_draft (draft_id, u_id, line_message_id) VALUES ($1::uuid, $2, $3) "
            "ON CONFLICT (line_message_id) DO NOTHING RETURNING draft_id",
            draft_id, u_id, message_id)
        if inserted is None:
            return _logged("duplicate")
        recent = await conn.fetchval(
            "SELECT count(*) FROM line_photo_draft WHERE u_id = $1 AND created_at > NOW() - INTERVAL '1 hour'",
            u_id)
    if recent > PER_HOUR:
        return await _fail(draft_id, u_id, sender, reply_token, received_at, "too_many", "too_many",
                           TOO_MANY_TEXT, status="refused")
    if (message.get("contentProvider") or {}).get("type") != "line":
        return await _fail(draft_id, u_id, sender, reply_token, received_at, "external", "external",
                           UNREADABLE_TEXT)
    _spawn(process(draft_id, u_id, sender, message_id, reply_token, received_at))
    return "reading"
```

`ON CONFLICT (line_message_id) DO NOTHING` makes a repeated delivery do nothing. The hour count includes the new row, so `recent > PER_HOUR` refuses the 11th photo. `_spawn` starts `process` in the background, so LINE gets its webhook answer quickly.

The table (`sql/init.sql:615-628`):

```sql
-- LINE medicine photo (8 Nov 2026): one row per photo a patient sends; the photo itself is never kept.
CREATE TABLE IF NOT EXISTS line_photo_draft (
    draft_id UUID PRIMARY KEY,
    u_id INTEGER NOT NULL REFERENCES "user"(u_id) ON DELETE CASCADE,
    line_message_id VARCHAR(64) NOT NULL UNIQUE,
    status VARCHAR(10) NOT NULL DEFAULT 'reading'
        CHECK (status IN ('reading', 'pending', 'saved', 'failed', 'refused')),
    result JSONB,
    error_code VARCHAR(40),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT NOW() + INTERVAL '24 hours',
    saved_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_line_photo_draft_user ON line_photo_draft(u_id, created_at DESC);
```

### How a failure is answered (`_answer` and `_fail`)

`app/services/line_photo.py:167-184`

```python
async def _answer(conn, u_id: int, sender: str, messages: list[dict], dedupe_key: str,
                  reply_token: str | None, received_at: datetime) -> None:
    await outbox.enqueue(conn, u_id=u_id, recipient_line_id=sender, kind=KIND, priority=PRIORITY,
                         messages=messages, dedupe_key=dedupe_key, reply_token=reply_token,
                         received_at=received_at)


async def _fail(draft_id: str, u_id: int, sender: str, reply_token: str | None, received_at: datetime,
                outcome: str, error_code: str, text: str, status: str = "failed", quiet: bool = False) -> str:
    """Mark the draft and answer `text`. `quiet`: the caller logs the photo's one line itself."""
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("UPDATE line_photo_draft SET status = $2, error_code = $3 WHERE draft_id = $1",
                               draft_id, status, error_code)
            await _answer(conn, u_id, sender, [_text(text)], f"line_photo:{draft_id}:{outcome}",
                          reply_token, received_at)
    outbox.wake()
    return outcome if quiet else _logged(outcome)
```

`_answer` puts the messages into the outbox with kind `line_photo`. `_fail` marks the draft and answers in one transaction; the dedupe key (draft id plus outcome) stops the same answer from being queued twice.

### Step 10: loading animation and download (in `line_service.py`)

`app/services/line_service.py:102-122`

```python
    def start_loading(self, chat_id: str, seconds: int = 60) -> bool:
        """Show LINE's loading animation in a one-to-one chat (5 to 60 seconds, multiples of 5).

        True when LINE accepted it. Never raises. A failure logs only LINE's HTTP status or the exception's class
        name, never the chat id or the token.
        """
        if not LineService._available or not chat_id:
            return False
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
        }
        try:
            resp = requests.post(LINE_LOADING_URL, json={"chatId": chat_id, "loadingSeconds": seconds},
                                 headers=headers, timeout=LOADING_TIMEOUT_SECONDS)
        except Exception as exc:
            log.warning("[LINE] loading animation failed: %s", type(exc).__name__)
            return False
        if not 200 <= resp.status_code < 300:
            log.warning("[LINE] loading animation failed: %s", resp.status_code)
            return False
```

`app/services/line_service.py:134-150`

```python
        headers = {"Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}"}
        resp = None
        try:
            resp = requests.get(LINE_CONTENT_URL.format(message_id=message_id), headers=headers,
                                stream=True, timeout=CONTENT_TIMEOUT_SECONDS)
            if resp.status_code != 200:
                log.warning("[LINE] content download failed: %s", resp.status_code)
                return "failed", None
            data = bytearray()
            for chunk in resp.iter_content(chunk_size=CONTENT_CHUNK_BYTES):
                data += chunk
                if len(data) > max_bytes:
                    return "too_large", None
            return "ok", bytes(data)
        except Exception as exc:
            log.warning("[LINE] content download failed: %s", type(exc).__name__)
            return "failed", None
```

`start_loading` shows LINE's "…" animation. `get_content` reads the photo in 64 KB chunks and stops as soon as it passes the size limit, so a huge file is never held whole. Neither one ever raises, and neither logs an id or the token.

### Steps 10 and 11: reading in the background

`app/services/line_photo.py:245-258`

```python
async def process(draft_id: str, u_id: int, sender: str, message_id: str, reply_token: str | None,
                  received_at: datetime) -> str:
    """Download, read and answer one photo (a background task). Returns the outcome it logged."""
    try:
        return await _process(draft_id, u_id, sender, message_id, reply_token, received_at)
    except Exception as exc:   # a database failure or an unexpected OCR value: logged by type only, never the details
        error = type(exc).__name__
    try:   # the patient still gets an answer; once only, a second failure is only logged
        await _fail(draft_id, u_id, sender, reply_token, received_at, "error", "error", BUSY_TEXT, quiet=True)
    except Exception as again:
        log.warning("[LINE] photo: error (%s), not answered (%s)", error, type(again).__name__)
        return "error"
    log.warning("[LINE] photo: error (%s)", error)
    return "error"
```

`process` wraps the real work. Any unexpected error still gives the patient `BUSY_TEXT`; if that answer also fails, it is only logged.

`app/services/line_photo.py:266-285`

```python
    line_svc = LineService.get_instance()
    await asyncio.to_thread(line_svc.start_loading, sender, LOADING_SECONDS)
    status, photo = await asyncio.to_thread(line_svc.get_content, message_id, MAX_BYTES)
    if status == "too_large":
        return await fail("too_large", "too_large", TOO_BIG_TEXT)
    if status != "ok":
        return await fail("download_failed", "download_failed", BUSY_TEXT)

    svc = OCRService.get_instance()
    timeout = OCR_GEMINI_IMAGE_BUDGET if svc.gemini_api_key else OLLAMA_TIMEOUT
    try:
        result = await asyncio.wait_for(asyncio.to_thread(svc.process_image, photo), timeout)
    except OCRServiceError as exc:
        if exc.code in UNREADABLE_CODES:
            return await fail("unreadable", exc.code, UNREADABLE_TEXT)
        return await fail("busy", exc.code, BUSY_TEXT)
    except asyncio.TimeoutError:
        return await fail("busy", "ocr_timeout", BUSY_TEXT)
    except Exception:
        return await fail("busy", "ocr_error", BUSY_TEXT)
```

The download result and every OCR failure are turned into one outcome and one patient text. The OCR runs in a thread with a time limit: `OCR_GEMINI_IMAGE_BUDGET` with a Gemini key, else `OLLAMA_TIMEOUT`.

### Step 12: store the result and send the list

`app/services/line_photo.py:287-296`

```python
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE line_photo_draft SET status = 'pending', result = $2::jsonb WHERE draft_id = $1",
                draft_id, json.dumps(result, ensure_ascii=False))
            names = await _active_names(conn, u_id)
            messages = list_messages(result, memory.local_today().isoformat(), names, draft_id)
            await _answer(conn, u_id, sender, messages, f"line_photo:{draft_id}:read", reply_token, received_at)
    outbox.wake()
    return _logged("read")
```

The OCR result is stored as JSON (the photo is not), the draft becomes `pending`, and the list is queued in the same transaction.

`app/services/line_photo.py:139-162`

```python
def list_messages(result: dict, today: str, active_names: list[str], draft_id: str) -> list[dict]:
    drafts = scan_rules.mark_duplicates(
        [scan_rules.draft_from(med, result, today) for med in scan_rules.medicines_of(result)], active_names)
    lines = [f"我讀到 {len(drafts)} 種藥：/ I read {len(drafts)} medicines:"]
    savable = 0
    for index, draft in enumerate(drafts, 1):
        line = _line(index, draft)
        if draft.get("duplicate"):
            line += DUPLICATE_MARK
        elif not draft["include"] or scan_rules.draft_problem(draft, today) is not None:
            line += CHECK_MARK
        else:
            savable += 1
        lines.append(line)
    lines.append(FOOTER_TEXT)
    messages = [_text("\n".join(lines))]
    if savable:
        messages.append({"type": "template", "altText": BUTTON_TEXT, "template": {
            "type": "buttons", "text": BUTTON_TEXT,
            "actions": [{"type": "postback", "label": SAVE_LABEL, "displayText": SAVE_LABEL,
                         "data": sign_save(draft_id)}]}})
    else:
        messages.append(_text(NOTHING_TEXT))
    return messages
```

`list_messages` builds the same drafts as the Scan page (`scan_rules.draft_from` and `mark_duplicates`), marks duplicates and problems, and adds the Save all button only when something can be saved.

**Replaced on 29 Nov.** `mark_duplicates` and `_active_names` are gone: `list_messages` now takes the patient's medicines (`_active_medicines`), sorts with `scan_rules.sort_drafts` and marks each line with `_mark` (first section, part 4).

### The signed Save all button (`sign_save` and `verify_save`)

`app/services/line_photo.py:90-96`

```python
def _save_signature(draft_id: str) -> str:
    message = f"{SAVE_ACTION}|{draft_id}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()[:_SIG_HEX]


def sign_save(draft_id: str) -> str:
    return f"action={SAVE_ACTION}&id={draft_id}&s={_save_signature(draft_id)}"
```

`app/services/line_photo.py:99-118`

```python
def verify_save(data: str) -> str | None:
    """The draft id of an untampered Save all postback, else None."""
    if not isinstance(data, str) or len(data) > _MAX_DATA:
        return None
    try:
        pairs = parse_qsl(data, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    fields = dict(pairs)
    if len(pairs) != len(fields) or set(fields) != {"action", "id", "s"} or fields["action"] != SAVE_ACTION:
        return None
    draft_id = fields["id"]
    try:
        if str(uuid.UUID(draft_id)) != draft_id:
            return None
    except ValueError:
        return None
    if not hmac.compare_digest(_save_signature(draft_id).encode(), fields["s"].encode("utf-8")):
        return None
    return draft_id
```

The postback data is `action=line_photo_save&id=<draft id>&s=<signature>`. The signature is the first 16 hex characters of an HMAC-SHA256 with `SECRET_KEY`. `verify_save` accepts only exactly these three fields, a real UUID and a matching signature, so changed data is never treated as a Save all.

### Step 14: Save all checks

`app/services/line_photo.py:365-376`

```python
    draft_id = verify_save(data)
    if draft_id is None:
        return None
    dedupe_key = f"line_photo:{draft_id}:save:{received_at.isoformat()}"
    owner = None
    try:
        async with conn.transaction():
            row = await conn.fetchrow(
                'SELECT d.*, u.line_id, u.user_active FROM line_photo_draft d JOIN "user" u USING (u_id) '
                "WHERE d.draft_id = $1 FOR UPDATE OF d", draft_id)
            if row is None or row["line_id"] != sender or not row["user_active"]:
                outcome, text = "refused", EXPIRED_TEXT
```

`app/services/line_photo.py:377-392`

```python
            else:
                owner = row["u_id"]
                if row["status"] == "saved":
                    outcome, text = "already", ALREADY_TEXT
                elif row["status"] != "pending" or row["expires_at"] <= datetime.now(timezone.utc):
                    outcome, text = "expired", EXPIRED_TEXT
                elif not consent_service.is_current(await consent_service.fetch_state(conn, owner), "core"):
                    outcome, text = "consent", CONSENT_TEXT
                else:
                    result = row["result"]
                    text = await _save_drafts(conn, owner, json.loads(result) if isinstance(result, str) else result)
                    await conn.execute(
                        "UPDATE line_photo_draft SET status = 'saved', saved_at = NOW() WHERE draft_id = $1",
                        draft_id)
                    outcome = "saved"
                await _answer(conn, owner, sender, [_text(text)], dedupe_key, reply_token, received_at)
```

`FOR UPDATE OF d` locks the draft row, so two presses at the same moment run one after the other and the second sees `saved`. The owner, the status, the 24 hours and the consent are all checked inside the same transaction as the save.

### Step 15: what is saved

`app/services/line_photo.py:335-358`

```python
async def _save_drafts(conn, u_id: int, result: dict) -> str:
    """Insert every medicine the Scan page would save as it stands; the answer names the ones left out."""
    today = memory.local_today().isoformat()
    drafts = scan_rules.mark_duplicates(
        [scan_rules.draft_from(med, result, today) for med in scan_rules.medicines_of(result)],
        await _active_names(conn, u_id))
    saved, skipped = 0, []
    for draft in drafts:
        name = draft["name"].strip()
        if draft.get("duplicate"):
            skipped.append(SKIPPED_DUPLICATE.format(name=name))
            continue
        if not draft["include"] or scan_rules.draft_problem(draft, today) is not None:
            skipped.append(SKIPPED_CHECK.format(name=name))
            continue
        try:
            payload = MedicationPayload(**scan_rules.medication_payload(draft, result))
        except ValidationError:
            skipped.append(SKIPPED_CHECK.format(name=name))
            continue
        await insert_medication(conn, u_id, payload)
        saved += 1
    head = SAVED_NONE_TEXT if saved == 0 else SAVED_ONE_TEXT if saved == 1 else SAVED_TEXT.format(n=saved)
    return "\n".join([head, *skipped])
```

For each medicine: a duplicate or a draft with a problem is skipped and named; otherwise the Scan page's request body is built (`scan_rules.medication_payload`), checked by the same `MedicationPayload` model as `POST /api/medications`, and inserted.

**Replaced on 29 Nov.** `_save_drafts` is now `_press_drafts`, shared by Save all and Renew; it sorts with `sort_drafts` against the medicines locked at the press, and Renew calls `renew_medication` (first section, parts 3 and 5).

`app/services/line_photo.py:393-406`

```python
    except Exception as exc:   # rolled back: nothing of this press is stored. Logged by type only.
        log.warning("[LINE] photo save: failed (%s)", type(exc).__name__)
        if owner is None:
            await asyncio.to_thread(LineService.get_instance().reply_text, reply_token, sender, SAVE_FAILED_TEXT)
        else:
            async with conn.transaction():
                await _answer(conn, owner, sender, [_text(SAVE_FAILED_TEXT)], dedupe_key, reply_token, received_at)
            outbox.wake()
        return "failed"
    if owner is None:
        await asyncio.to_thread(LineService.get_instance().reply_text, reply_token, sender, text)
    else:
        outbox.wake()
    return _save_logged(outcome)
```

If anything in the transaction fails, it is rolled back and the patient gets `SAVE_FAILED_TEXT`. Answers to a press with no owner go straight back with `reply_text`; the others go through the outbox.

### The Scan page's rules in Python (`scan_rules.py`)

`app/services/scan_rules.py:1-9`

```python
"""The Scan page's save rules (frontend_source/src/lib/scan.ts), ported line by line so the server builds the very
drafts and POST /api/medications bodies the page builds from an OCR result. Pure functions; dicts in the TypeScript
shapes; `today` is an ISO 'YYYY-MM-DD' string. tests/scan_parity.json, made from scan.ts by
frontend_source/tests/scan_parity.gen.ts, holds the two equal (tests/test_scan_rules.py and scan.unit.ts).

JavaScript semantics kept on purpose: Math.round rounds halves up; numbers print as String() prints them; Number()
parses text as JS does; a key that is `undefined` in TypeScript is left out of the dict (JSON.stringify drops it),
while `null` stays None; new Date(y, m - 1, d + days) rolls an impossible date over; dates compare as text; \\s and
trim() use JavaScript's whitespace."""
```

`app/services/scan_rules.py:230-238`

```python
def mark_duplicates(drafts: list[dict], active_names: list[str]) -> list[dict]:
    marked = []
    for draft in drafts:
        if draft["status"] == "saved" or draft.get("duplicate") or \
                not any(same_name(name, draft["name"]) for name in active_names):
            marked.append(draft)
        else:
            marked.append({**draft, "duplicate": True, "include": False})
    return marked
```

`scan_rules.py` is a line-by-line Python copy of `frontend_source/src/lib/scan.ts`. `mark_duplicates` compares names the way the page does (same letters after Unicode normalising, ignoring case, spaces and dots). `draft_problem` (`scan_rules.py:241-266`) and `medication_payload` (`scan_rules.py:288-338`) are the page's checks and its save body.

**Replaced on 29 Nov.** `mark_duplicates` is gone; `sort_drafts` (`scan_rules.py:393-451`) gives every card its kind and block. On 30 Nov `draft_problem` is at `scan_rules.py:454-479`, `card_problem` at `:482-484` and `medication_payload` at `:506-557`.

The insert itself is shared with the Scan page's save (`app/routers/api_medications.py:440-454`):

```python
async def insert_medication(conn, u_id: int, payload: MedicationPayload) -> dict:
    """Store one medicine and its dose rows: POST /api/medications and LINE's Save all (services/line_photo.py).
    The caller owns the connection and any transaction."""
    remaining = payload.pills_remaining if payload.pills_remaining is not None else Decimal(payload.total_pills)
    dose_form = payload.dose_form or "solid_oral"
    units_per_dose = payload.units_per_dose if payload.units_per_dose is not None else Decimal("1")
    med_id = await conn.fetchval(
        """
        INSERT INTO medication
            (u_id, med_name, dosage, pill_prescribed, pills_remaining,
             instructions, warning, pill_description, use_before,
             is_active, schedule_time, prescription_meta, dose_form, units_per_dose,
             min_interval_minutes, max_daily_doses)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)
        RETURNING med_id
```

### Step 16: answers through the outbox

`app/services/outbox.py:34-52`

```python
async def enqueue(conn, *, u_id: int, recipient_line_id: str, kind: str, priority: int,
                  messages: list[dict], dedupe_key: str, recipient_contact_id: int | None = None,
                  reply_token: str | None = None, received_at: datetime.datetime | None = None) -> bool:
    payload = {"messages": messages}
    if reply_token:
        # LINE's reply token is valid about a minute and works once: the dispatcher tries it while it is fresh.
        from app.services.outbox_dispatcher import REPLY_WINDOW_SECONDS
        received_at = received_at or datetime.datetime.now(datetime.timezone.utc)
        payload["reply_token"] = reply_token
        payload["reply_until"] = (received_at + datetime.timedelta(seconds=REPLY_WINDOW_SECONDS)).isoformat()
    inserted = await conn.fetchval(
        "INSERT INTO notification_outbox (dedupe_key, u_id, recipient_contact_id, recipient_line_id, "
        "kind, priority, payload) VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb) "
        "ON CONFLICT (dedupe_key) DO NOTHING RETURNING outbox_id",
        dedupe_key, u_id, recipient_contact_id, recipient_line_id, kind, priority,
        json.dumps(payload, ensure_ascii=False))
    if inserted is not None and priority == 0:
        wake()
    return inserted is not None
```

`app/services/outbox_dispatcher.py:63-80`

```python
async def _send(row, now: datetime.datetime) -> dict:
    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    service = LineService.get_instance()
    loop = asyncio.get_running_loop()
    try:
        if _reply_is_fresh(payload, now):
            # Free reply first; anything but 'accepted' goes to push in this same attempt (the token is spent).
            replied = await loop.run_in_executor(None, service.reply_messages, payload["reply_token"],
                                                 payload["messages"])
            if replied.get("status") == "accepted":
                return replied
        return await loop.run_in_executor(
            None, functools.partial(service.push_messages, row["recipient_line_id"], payload["messages"],
                                    retry_key(row["outbox_id"]), kind=row["kind"]))
    except Exception as exc:
        return {"status": "failed", "http_status": None, "request_id": None, "error": str(exc)}
```

The outbox keeps the reply token and its deadline (`received_at` + 50 s). The dispatcher replies while the token is fresh (free, does not count toward the monthly quota), and pushes otherwise.

### Step 17: the start-up sweep

`app/services/line_photo.py:299-319`

```python
async def sweep_stale(conn) -> int:
    """At start-up: drafts still `reading` STALE_MINUTES after their photo came were cut off (a restart or a shutdown
    mid-read; nothing will finish them). Marks them failed (`interrupted`) and answers the busy text by push to the
    owner's current LINE id (none when it is unlinked since). Returns how many were marked."""
    async with conn.transaction():
        rows = await conn.fetch(
            "UPDATE line_photo_draft SET status = 'failed', error_code = 'interrupted' "
            "WHERE status = 'reading' AND created_at < NOW() - make_interval(mins => $1) "
            'RETURNING draft_id, u_id, (SELECT line_id FROM "user" u WHERE u.u_id = line_photo_draft.u_id) AS line_id',
            STALE_MINUTES)
        answered = 0
        for row in rows:
            if row["line_id"] is None:
                continue
            await _answer(conn, row["u_id"], row["line_id"], [_text(BUSY_TEXT)],
                          f"line_photo:{row['draft_id']}:interrupted", None, None)
            answered += 1
    if answered:
        outbox.wake()
    log.info("[LINE] photo: %d interrupted reads marked failed", len(rows))
    return len(rows)
```

`app/main.py:64-67`

```python
        try:   # LINE photo reads a restart or a shutdown cut off: marked failed and answered (never stops the start)
            await line_photo.sweep_stale(conn)
        except Exception as error:
            log.warning("[LINE] photo: the start-up sweep failed (%s)", type(error).__name__)
```

At every start the app marks reads that a restart cut off as `failed` with `interrupted` and answers them by push. A failing sweep never stops the start.

### Step 18: the Scan page's "From LINE" rows

The API (`app/routers/api_line_drafts.py:10-13`, `29-37` and `52-62`):

```python
router = APIRouter(prefix="/api/line-drafts")

# Only the caller's own drafts that are still waiting and not past their 24 hours.
_LIVE = "u_id = $1 AND status = 'pending' AND expires_at > NOW()"
```

```python
@router.get("")
async def list_drafts(user: dict = Depends(get_consented_user)):
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            f"SELECT draft_id, created_at, result FROM line_photo_draft WHERE {_LIVE} ORDER BY created_at DESC",
            user["u_id"],
        )
    return [{"id": str(r["draft_id"]), "created_at": r["created_at"].isoformat(), "count": _count(_result(r))}
            for r in rows]
```

```python
@router.post("/{draft_id}/saved")
async def mark_saved(draft_id: uuid.UUID, user: dict = Depends(get_consented_user)):
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(
            f"UPDATE line_photo_draft SET status = 'saved', saved_at = NOW() WHERE draft_id = $2 AND {_LIVE} "
            "RETURNING draft_id",
            user["u_id"], draft_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="not_found")
    return {"saved": True}
```

All three routes need current consent (`get_consented_user`) and only ever see the caller's own `pending` drafts that are less than 24 hours old. Another person's draft is a 404.

The page (`frontend_source/src/pages/Scan.tsx`, the block of the "From LINE" rows):

```tsx
      {/* Medicine photos sent on LINE, read and waiting */}
      {lineDrafts.length > 0 && (
        <div className="space-y-2">
          {lineDrafts.map((row) => (
            <div key={row.id} className="flex items-center justify-between gap-3 p-3 bg-green-50 border border-green-200 rounded-xl">
              <span className="text-base text-gray-900">
                {t('scan.fromLine', { count: row.count, time: clockTime(row.created_at) })}
              </span>
              <button
                onClick={() => openLineDraft(row.id)}
                className="px-4 py-2 bg-[#0057B8] text-white text-base rounded-xl font-medium hover:bg-[#003D82] active:scale-95 transition-all touch-target-large"
              >
                {t('scan.openLine')}
              </button>
            </div>
          ))}
          {lineError && <p className="text-sm text-red-600">{lineError}</p>}
        </div>
      )}
```

`frontend_source/src/pages/Scan.tsx`, `openLineDraft`

```tsx
  const openLineDraft = async (id: string) => {
    setLineError('');
    try {
      const res = await fetch(`/api/line-drafts/${id}`, { headers: getAuthHeaders() });
      if (!res.ok) throw new Error(String(res.status));
      const body = await res.json();
      const scan = body.result as ScanResult;
      const today = isoDate(new Date());
      stream?.getTracks().forEach((t) => t.stop());
      setStream(null);
      setCapturedImage(null);
      setParseError('');
      setAddError('');
      scrollToCardsRef.current = true;
      setParsed(scan);
      setLineOpenId(id);
      setDrafts(medicinesOf(scan).map((med) => draftFrom(med, scan, today)));
      const existing = await activeMedicineNames(getAuthHeaders());
      if (existing.length > 0) setDrafts((current) => markDuplicates(current, existing));
```

`frontend_source/src/pages/Scan.tsx`, the block of `addSelected` that marks the LINE list saved (since 29 Nov in `finishLineDraft`)

```tsx
    // A LINE list is marked saved only when every ticked card saved; a failed card keeps it for another try.
    if (lineOpenId && everyTickedSaved) {
      try {
        const res = await fetch(`/api/line-drafts/${lineOpenId}/saved`, { method: 'POST', headers });
        if (res.ok) {
          setLineDrafts((rows) => rows.filter((row) => row.id !== lineOpenId));
          setLineOpenId(null);
        } else {
          console.warn('Marking the LINE list saved failed', res.status);
        }
      } catch (error) {
        console.warn('Marking the LINE list saved failed', error);
      }
    }
```

Each waiting draft is a green row with an Open button. Open fills the same cards a fresh scan gives. Only when every ticked card saved is the draft marked `saved`; a failed card keeps the row for another try.

**Replaced on 29 Nov.** `activeMedicineNames` and `markDuplicates` are gone: Open sorts the cards with `sortDrafts` against the patient's medicines (`readMedicines`), and the draft is marked `saved` only when `listDone` holds: something saved or settled as the same bag, no card failed, no ticked card unsaved and no renewal card waiting for a tick (first section, part 7).

### Step 19: export and nightly clean-up

`app/routers/api_account.py:21-27`

```python
EXPORT_TABLES = (
    "user", "detail", "medication", "medication_supply", "intake", "emotion", "family_contacts",
    "notification_settings", "notification", "login_log", "monitor_event", "consent",
    "conversation", "conversation_turn", "patient_memory", "patient_memory_deleted",
    "dose_confirmation", "monitor_extra_event", "reachy_device", "reachy_task", "notification_outbox",
    "dose_video", "dose_video_link", "dose_emotion", "line_photo_draft",
)
```

`app/jobs/conversation_retention_job.py:19-31`

```python
async def run_retention(conn) -> None:
    await conn.execute(
        "DELETE FROM conversation_turn WHERE "
        "(NOT flagged AND created_at < NOW() - make_interval(days => $1)) OR "
        "(flagged AND created_at < NOW() - make_interval(days => $2))",
        TRANSCRIPT_DAYS, SAFETY_QUOTE_DAYS)
    await conn.execute(
        "DELETE FROM patient_memory WHERE kind = 'event' AND event_date < (NOW() AT TIME ZONE $1)::date - $2::int",
        config.MEDCARE_TIMEZONE, EVENT_KEEP_DAYS)
    await conn.execute(
        "DELETE FROM patient_memory_deleted WHERE deleted_at < NOW() - make_interval(days => $1)", TOMBSTONE_DAYS)
    # LINE medicine photo drafts (24 h); a draft stuck at 'reading' after a restart carries expires_at too.
    await conn.execute("DELETE FROM line_photo_draft WHERE expires_at < NOW()")
```

`app/jobs/scheduler.py:69-74`

```python
    scheduler.add_job(
        purge_old_transcripts,
        CronTrigger(hour=3, minute=30),
        id="conversation_retention",
        replace_existing=True,
    )
```

`line_photo_draft` is part of the account export. `run_retention` deletes drafts past their 24 hours every night at 03:30 (and the restore replay, `app/ops/replay_ledger.py:20-21`, runs it too). A draft stuck at `reading` also has an `expires_at`, so it goes the same way.

### The golden file `tests/scan_parity.json`

`frontend_source/tests/scan_parity.gen.ts:1-4`

```ts
// The golden file that holds app/services/scan_rules.py equal to lib/scan.ts. Regenerate after any change to scan.ts:
//   node --experimental-strip-types tests/scan_parity.gen.ts
// It writes ../tests/scan_parity.json (the repo's tests folder), read by tests/test_scan_rules.py and by
// 'the golden file matches scan.ts' in scan.unit.ts. Fixtures as in scan.unit.ts (made-up names and numbers).
```

The generator runs the real `scan.ts` on fixed test cases and writes the drafts, problems and save bodies to `tests/scan_parity.json`. `tests/test_scan_rules.py` checks that `scan_rules.py` gives the same answers, and `frontend_source/tests/scan.unit.ts` checks that the file still matches `scan.ts`. So if someone changes only one side, a test fails. **Rule:** change `scan.ts` and `scan_rules.py` together, then run `cd frontend_source; node --experimental-strip-types tests/scan_parity.gen.ts`. On 30 Nov the file has 83 cases; each case's `expected` holds the sorted cards (with their kinds and blocks), their problems, the save bodies, the renewal bodies and the cards sorted a second time after the case's `edits` (`resorted`), with the patient's medicines of the case in `active_medicines`.

## Settings

No new environment variables were added for this feature. These values change how it behaves:

| Name | Default | Where it is read | What it does |
|---|---|---|---|
| `PER_HOUR` (constant) | 10 | `app/services/line_photo.py:35`, used at `:233` | Photos per patient per hour; the next one is refused. |
| `MAX_BYTES` (constant) | 10 MB | `app/services/line_photo.py:34`, used at `:268` | Largest photo that is downloaded. |
| `LOADING_SECONDS` (constant) | 60 | `app/services/line_photo.py:36`, used at `:267` | How long LINE's loading animation runs. |
| `STALE_MINUTES` (constant) | 3 | `app/services/line_photo.py:37`, used at `:308` | A `reading` draft older than this at start-up was cut off. |
| `KIND`, `PRIORITY` (constants) | `line_photo`, 1 | `app/services/line_photo.py:32-33` | Outbox kind and priority of every answer. |
| `UNREADABLE_CODES` (constant) | `invalid_image`, `ocr_no_prescription_text`, `ocr_incomplete_schedule` | `app/services/line_photo.py:64`, used at `:279` | OCR codes answered "photo unreadable"; all others are "busy". |
| `_SIG_HEX`, `_MAX_DATA`, `_MAX_TEXT` | 16, 300, 5000 | `app/services/line_photo.py:39-41` | Signature length; LINE's postback and text limits. |
| `GEMINI_API_KEY` (env) | empty | `app/config.py:45`, read in `ocr_service.py:144` | With a key the OCR uses Gemini and the 45 s budget. Secret: never commit it. |
| `OCR_GEMINI_TIMEOUT` (env) | 25 | `app/config.py:50` | One Gemini call's limit; the image budget is never below it. |
| `OCR_GEMINI_IMAGE_BUDGET` (env) | 45 | `app/config.py:51`, used at `line_photo.py:275` | Longest wait for one photo's OCR with Gemini. |
| `OLLAMA_TIMEOUT` (env) | 180 | `app/config.py:80`, used at `line_photo.py:275` | Longest wait without a Gemini key (local Ollama). |
| `SECRET_KEY` (env) | a placeholder (prod refuses it) | `app/config.py:52`, used at `line_photo.py:92` | Signs the Save all button. Changing it makes older Save all buttons stop working: they fall through to the dose confirmation handler, which ignores them without an answer. |
| `LINE_CHANNEL_SECRET` (env) | empty | `app/config.py:90`, used at `api_notify.py:86-91` | Checks the webhook signature; empty means every call is 401. |
| `LINE_CHANNEL_ACCESS_TOKEN` (env) | empty | `app/config.py:89`, used in `line_service.py:112`, `:134` | Needed for the loading animation, the download and every answer. |
| `MEDCARE_TIMEZONE` (env) | `Asia/Taipei` | `app/config.py:54`, via `memory.local_today` (`memory.py:53-54`) | "Today" for course end dates in the list and in Save all. |
| `REPLY_WINDOW_SECONDS` (constant) | 50 | `app/services/outbox_dispatcher.py:22` | How long the free reply token is used before pushing. |
| `LOADING_TIMEOUT_SECONDS`, `CONTENT_TIMEOUT_SECONDS`, `CONTENT_CHUNK_BYTES` | 10, 30, 65536 | `app/services/line_service.py:18-20` | HTTP time limits and chunk size for the animation and the download. |
| `expires_at` default | 24 hours | `sql/init.sql:625` | How long a draft can be saved or opened. |
| Nightly clean-up time | 03:30 | `app/jobs/scheduler.py:71` | When expired drafts are deleted. |

## Logs to read

The feature never logs LINE user ids, reply tokens, message ids, OCR text or medicine names. It writes:

| Log line | When |
|---|---|
| `[LINE] webhook event: message` / `[LINE] webhook event: postback` | Every event (`api_notify.py:102`). |
| `[LINE] photo: <outcome>` | One line per photo (`line_photo.py:80`). Outcomes: `ignored`, `family`, `not_linked`, `shared_line_id`, `consent`, `duplicate`, `too_many`, `external`, `too_large`, `download_failed`, `unreadable`, `busy`, `read`. |
| `[LINE] photo: error (<ErrorClass>)` | Unexpected failure while reading; the patient got `BUSY_TEXT` (`line_photo.py:257`). |
| `[LINE] photo: error (<ErrorClass>), not answered (<ErrorClass>)` | The busy answer failed too (`line_photo.py:255`). |
| `[LINE] photo save: <outcome>` | One line per Save all press (`line_photo.py:331`). Outcomes: `refused`, `already`, `expired`, `consent`, `saved` (the outcomes since 29 Nov, Renew's `renewed` among them, are in the first section, part 5). |
| `[LINE] photo save: failed (<ErrorClass>)` | Save all rolled back (`line_photo.py:394`). |
| `[LINE] photo: <n> interrupted reads marked failed` | At every start (`line_photo.py:318`). |
| `[LINE] photo: the start-up sweep failed (<ErrorClass>)` | The sweep itself failed (`main.py:67`). |
| `[LINE] photo handling failed: <ErrorClass>` | `receive` crashed in the webhook (`api_notify.py:140`). |
| `[LINE] loading animation failed: <HTTP status or ErrorClass>` | `line_service.py:118`, `:121`. |
| `[LINE] content download failed: <HTTP status or ErrorClass>` | `line_service.py:140`, `:149`. |

PowerShell commands (the app container is `medcareai2-app-1`):

```powershell
# Every photo line and every Save all line
docker logs medcareai2-app-1 2>&1 | Select-String -SimpleMatch "[LINE] photo"

# Only the Save all presses
docker logs medcareai2-app-1 2>&1 | Select-String -SimpleMatch "[LINE] photo save"

# Download and loading animation problems
docker logs medcareai2-app-1 2>&1 | Select-String "\[LINE\] (content download|loading animation) failed"

# Watch live while you send a photo
docker logs -f --since 1m medcareai2-app-1 2>&1 | Select-String -SimpleMatch "[LINE]"
```

Note: `HANDOFF.md` section 16 says the app image must be rebuilt (`.\scripts\rebuild-app.ps1`, only while no dose session runs) before the running container has this feature.

## How to test it

**Automated tests (backend).** Run from the repo root:

```powershell
.venv\Scripts\python -m pytest tests/test_line_photo_receive.py tests/test_line_photo_save.py tests/test_line_photo_cleanup.py tests/test_line_photo_db.py tests/test_line_drafts_api.py tests/test_line_service_content.py tests/test_scan_rules.py -q -p no:cacheprovider
```

On 9 Nov 2026 at `e96ecf6` this gave `94 passed`. Some tests in these files:

- `tests/test_line_photo_receive.py`: `test_group_and_room_photos_are_ignored`, `test_family_sender_is_refused`, `test_patient_without_current_consent_is_refused_without_download`, `test_redelivered_photo_is_read_once`, `test_eleventh_photo_in_an_hour_is_refused`, `test_external_photo_is_not_downloaded`, `test_unreadable_photo_codes`, `test_good_read_stores_the_result_and_answers_with_the_list_and_button`, `test_sweep_marks_stale_reading_drafts_and_answers`, `test_photo_logs_carry_no_ids_or_names`.
- `tests/test_line_photo_save.py`: `test_save_all_by_the_owner_saves_every_savable_medicine`, `test_save_all_by_someone_else_saves_nothing`, `test_second_press_says_already_saved`, `test_after_24_hours_says_expired`, `test_save_all_rechecks_consent`, `test_a_failed_insert_rolls_back_and_says_so`, `test_concurrent_presses_save_once`, `test_a_tampered_or_foreign_postback_is_not_a_save`.
- `tests/test_line_drafts_api.py`: `test_lists_only_my_pending_unexpired_drafts`, `test_open_someone_elses_draft_is_404`, `test_routes_need_consent`.
- `tests/test_line_service_content.py`: `test_get_content_stops_reading_at_the_cap`, `test_content_calls_log_no_ids`.
- `tests/test_line_photo_cleanup.py`: `test_export_includes_line_drafts`, `test_retention_deletes_expired_drafts`, `test_restore_replay_deletes_expired_drafts`.
- `tests/test_scan_rules.py`: `test_golden_cases_match_scan_ts` (the golden file).

**Automated tests (frontend).** From `frontend_source`:

```powershell
node --experimental-strip-types --test tests/scan.unit.ts      # scan.ts and the golden file agree
                                                                # (in Git Bash on this PC add --test-isolation=none)
npx playwright test tests/scan.spec.ts                          # includes 'a LINE list shows and opens into cards',
                                                                # 'saving every card marks the LINE list saved',
                                                                # 'a failed card keeps the LINE list'
```

**Manual check with a real LINE account** (from `HANDOFF.md` section 16; not done yet):

1. Rebuild the app with `.\scripts\rebuild-app.ps1` (only while no dose session runs).
2. The patient's own LINE must be linked to the patient account (not as a family contact), and the patient must have accepted the current terms.
3. The webhook must be reachable through the tunnel (`scripts\line-tunnel.ps1`). The address changes at each start, so set the webhook URL in the LINE console again if it changed. Ask before moving a webhook to another channel.
4. Send a photo of a medicine bag to the bot. Expect the loading animation, then the list within about a minute, and the log line `[LINE] photo: read`.
5. Press 「全部儲存 Save all」. Expect 「已儲存 N 種藥。/ Saved N medicines.」 and the medicines on the Medications page. Press it again: expect 「已經儲存過了。/ Already saved.」.
6. Send another photo and do not press the button. Open the Scan page: a "From LINE" row appears; Open shows the cards.
7. Send a photo from a family member's LINE: expect the family refusal text.

**Before real patients use it** (the user's decision): a new notice version must name medicine photos and the OCR service, Google Gemini. Until then the feature is for testing and the competition. semgrep has not been run on this code (it is not installed on this PC).
