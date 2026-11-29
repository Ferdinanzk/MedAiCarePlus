# Medicine photos: renew a medicine from a new bag, block expired and repeated ones

Design, 29 November 2026. Branch `version-4-competition`. Status: approved; built 29-30 Nov 2026, committed 30 Nov 2026. Section 12 holds where it differs from the earlier sections.

## 1. Why

A patient sends a photo of a medicine bag on LINE (or scans it in the app), the server reads it, and the patient
saves the medicines. The user asked on 29 Nov what happens with an expired date and with a medicine that is
already in the list, and then decided the direction:

- An expired medicine and a duplicate must **not** get into the system.
- A patient whose doctor says "keep taking it" must still be able to go on. The user: such a patient "usually"
  has a **new medicine bag**. So the photo of the new bag has to do the extension.

What happens today (read in the code and run with made-up medicines in the running app on 29 Nov):

| Case | Today |
|---|---|
| The course ended by the paper's dates | Not saved from LINE. In the app the patient can tick it; the last day is then cleared and it is saved. |
| The printed use-before date has passed, and the paper has a number of days | **Not checked.** Saved with no warning. |
| Same name as an active medicine | Not saved from LINE. In the app the patient can tick it and gets a second medicine with the same name. |
| The same medicine twice on one photo | **Not caught.** Both are saved; the patient gets double reminders. |
| The doctor extends a medicine | Only by hand: Medications page, edit the last day and the pills. A photo cannot extend a medicine. |

Long-term patients get a refill of the same medicines about every 30 days (a chronic-illness prescription,
慢性病連續處方箋, is valid up to 3 months and filled at most 30 days at a time). So "the same medicine again" is the
normal case for them, and a plain block would stop them every month.

## 2. Goals, non-goals, anti-goals

**Goals**

1. A new bag for a medicine already in the list **renews** that medicine: its pills are added and its last day
   moves. One medicine, one history, no second entry.
2. A renewal never happens by itself. The patient decides it each time: with its own button on LINE, or by
   ticking it in the app (the user, 29 Nov 21:48: "Make sure for renew the user have consent on it not
   automatically, so let the patient decide on it").
3. The same bag can never be counted twice.
4. A course that ended by the paper, and a medicine past its own expiry date, cannot be saved: not from LINE and
   not in the app.
5. The same medicine twice on one photo is kept once.
6. In every blocked case the patient is told why, on LINE and on the app's Scan page.
7. The reader tells the prescription's fill-by date (處方期限) and the medicine's own date (有效期限) apart.

**Non-goals**

- No matching of similar names. Names are compared as today (capitals, spaces and dots ignored). A bag whose
  printed name differs, for example with another strength in the name, is a new medicine, and the old one stays
  until the patient stops it.
- The Medications page is unchanged: adding a medicine by hand, the edit form and the "Add supply" dialog. The
  server does not refuse a second medicine with the same name that is added by hand. This is the way out for the
  rare patient who really takes two medicines with one name.
- An archived medicine is not renewed. A bag for an archived name is saved as a new medicine, as today.
- No undo button for a renewal. The refill record and the edit form are the way back.
- The course's last day is not cut at the medicine's expiry date.
- The patient notice, the reminder pause, the robot and the session rules of 14 Nov (24 hours, Save all, Change
  items, Discard all) do not change.
- When no date can be read from a paper, a new medicine's course still starts today. That question from 15 Nov
  stays open and is not decided here.

**Anti-goals (a failure even if it runs)**

- Pills or days added twice from one bag.
- A medicine renewed without the patient choosing the renewal.
- A changed strength, amount or dose time applied to a medicine in use without a person seeing old and new.
- A patient who is blocked and not told why.

## 3. Approaches

| | What it does | Trade-off |
|---|---|---|
| **A. Renew the same medicine** | The new bag updates the medicine in the list: pills added, last day moved, reminders go on. | The most work. A wrong name match would change a medicine in use, so a changed dose always needs a look in the app. |
| B. Close the old one, save the bag as new | The old medicine is archived, the bag is saved as a new medicine. | Simpler. The pills left from the old bag drop out of the count, the history is split over two entries, the family's refill warning starts again. |
| C. Only block | LINE and the app refuse; the patient changes the last day and the pills by hand. | The smallest. The patient types every month. |

**The user chose A** (Telegram, 29 Nov 21:38). It builds on what the app already has: a refill adds pills to a
medicine and is kept as a record (`medication_supply`, `POST /api/medications/{id}/supply`), and the family is
warned when the stock lasts 7 days or fewer (`app/jobs/refill_reminder_job.py`).

## 4. How every medicine on a paper is sorted

The rules live in two places that must stay equal, as today: `frontend_source/src/lib/scan.ts` and its Python twin
`app/services/scan_rules.py`, held equal by `tests/scan_parity.json`. LINE and the Scan page use the same rules, so
the list on LINE and the cards in the app always agree.

Words used below:

- **The paper's dispensing date:** its 調劑日期 (`date_dispensed`), or none.
- **The medicine's dispensing date:** the dispensing date kept with the medicine when it was saved or last renewed
  (`prescription_meta.date_dispensed`); none for a medicine added by hand.
- Only dispensing dates tell a new bag from an old one, like with like. A visit date is never used for this: the
  second and third fill of a chronic-illness prescription carry the first visit date, so a visit date can make a
  real refill look old, or one bag look new (Claude's call, after the second reader's question).
- **Match:** an active medicine with the same name.
- **A course end:** a medicine's last day that came from a number of days (`prescription_meta.course_end` equals
  its `use_before`), as opposed to a printed use-before date or a date typed by hand.
- **Same way of taking:** the same dose form, amount each time, as-needed mark, dose times and meal marks, and the
  same strength text (compared like names). Both strengths empty counts as the same; one empty counts as "cannot
  tell". (Changed by section 12, item 23: a dose limit the paper states belongs to the way of taking too.)

Each medicine on the paper gets one kind, tested in this order:

| Kind | When | LINE | App (Scan page) |
|---|---|---|---|
| **Repeated** | An earlier line of the same paper has the same name and the same strength. (Changed by section 12, item 22, for a strength that was not read.) | Marked, never saved, dropped from the session. | Card cannot be ticked; it says the medicine is on the photo twice. |
| **Same bag** | There is a match, both dispensing dates are known, and the paper's is not later than the medicine's. | Marked 「已在清單中」, never saved, dropped from the session. | Card cannot be ticked; it says this bag is already in the list. |
| **Renew** | Exactly one match; both dispensing dates are known and the paper's is later; the same way of taking; the pills can be counted; the last day needs no decision (section 5) and, if it moves, is today or later; no other problem on the card. | The line says it is a renewal, with the pills added and the new last day. Its own button 「續藥 Renew」 renews it. Save all does not. | Card is not ticked. It shows pills and last day, old and new. The patient ticks "renew my medicine" to choose it; saving then renews. |
| **Renew, check first** | Any other match: the way of taking changed or cannot be told, a dispensing date is missing on either side, several medicines match, or the medicine has a course end and the paper's days cannot be read. | Marked 「請在 App 檢查」, not touched by Save all or Renew, stays in the session. | Card is not ticked. It shows old and new side by side; the patient ticks "update my medicine" to confirm, and can change the fields first. With several matches the patient picks which medicine. |
| **New** | No match. | As today. | As today. |

On top of the kind, two blocks apply to every medicine (for a renewal, with its new last day):

| Block | When | LINE | App |
|---|---|---|---|
| **Course ended** | The last day is before today. | Marked 「療程已結束」, not saved, stays in the session. | Card cannot be ticked while the last day is in the past. Ticking no longer clears the last day. If the date was read wrong, the patient corrects the days or the last day on the card, and the card follows the normal rules again. |
| **Medicine expired** | The medicine's own use-before date (section 6) is before today, whether or not the paper has a number of days. | Marked 「藥品已過期」, not saved, stays in the session. | Card cannot be ticked. It says the medicine is past its date, and to send a new photo if the date was read wrong. |

When both blocks hold (a paper with no days whose use-before date has passed), the patient is told "medicine
expired".

The earlier free choice "tick the duplicate to save a second one" goes away on the Scan page.

**The kind follows the card.** On the Scan page a card's kind and blocks are worked out again from its current
values every time the patient changes it, and once more just before saving (today the duplicate mark sticks). So
a changed dose time on a Renew card turns it into "Renew, check first" (old and new shown, the tick cleared), and a
corrected name is sorted by the new name. A different name is a different medicine (non-goals), so a card whose
name was read wrong can become a new medicine.

## 5. What a renewal changes

One server function does a renewal, in one transaction and under the medicine's row lock. LINE's Renew button and a
new route for the Scan page (`POST /api/medications/{med_id}/renew`) both call it.

- **Pills:** the pills read from the bag are added to the pills left, and a refill record is written
  (`medication_supply`) with a short note that names the dispensing date and the days. No patient data in the
  note.
- **Last day:**
  - The medicine has a course end and the paper has a number of days N: first day of the new pills = the later of
    (the course end + 1) and (the paper's dispensing date); new course end = that first day + N - 1. A refill may
    be collected up to 10 days early, and the patient finishes the old pills first, so the new days are added
    after the old ones. If the old course is already over, the new one starts on the dispensing date.
  - The medicine has a course end and the paper's days cannot be read: no last day can be worked out, so this is
    "Renew, check first", and the patient sets the last day on the card.
  - The medicine has no course end (no last day at all, or a printed or hand-typed use-before date): no course end
    is set, and only pills are added. A printed use-before date is replaced by the new paper's when it prints one.
  - For a new medicine nothing changes: with no number of days its last day is still the medicine's own
    use-before date, as today (Claude's call: reminders should not run past that date, and the Medications page
    already says "Expires" for it).
- **The paper's facts** kept with the medicine (`prescription_meta`: dispensing date, visit date, prescription
  number, hospital, pharmacy, days, quantity, course end) are replaced by the new paper's. This is what makes the
  same bag "same bag" the next time.
- **The way of taking:** the route takes the card's strength, amount each time, dose times and limits and stores
  them. For a plain Renew they equal the medicine's, so nothing changes; for "Renew, check first" they are what the
  patient confirmed. LINE's Renew button renews only plain Renew lines, so it never changes them. (Changed by
  section 12, items 1 and 20: a plain renewal never writes the way of taking, and the limits of a confirmed
  check-first card follow item 20.)
- **Reminders:** when the last day or the dose times changed, the future doses are cleared and made again, with
  the helpers the edit form already uses (`_clear_future_doses`, `_generate_intake_schedule`). Past and finished
  doses stay.
- **The server refuses a renewal**, before it writes anything: 404 `not_found` when the medicine is not the
  caller's; 409 `archived` when it is archived; 409 `same_bag` when both dispensing dates are known and the
  paper's is not later than the medicine's (and, since 30 Nov, when the post carries the card token the medicine
  already holds, section 12); 422 `no_pills` when there are no pills to add (or too many, section 12); 422
  `bad_date` when the new last day cannot be read. So a double press, or two photos of one bag, can never add pills
  twice, whatever the page does.
- With a dispensing date missing on either side the server cannot tell a new bag from an old one. Such a renewal
  happens only in the app after the patient's confirmation, and the card shows when the medicine was last
  refilled.

**The buttons on LINE.** The list has up to four buttons, which is LINE's limit for this kind of message:

- 「全部儲存 Save all」, only when a new medicine can be saved. It saves the new medicines and renews nothing.
- 「續藥 Renew」, only when a line can be renewed. One press renews every renewal line of that list. To renew only
  some of them, the patient uses the app.
- 「修改 Change items」 and 「全部刪除 Discard all」, as today.

The Renew press is a signed postback of its own, like the other three, and it is the patient's consent: the line
above the buttons already says how many pills are added and the new last day, so there is no second "are you
sure" step (Claude's call). Each answer names what was done and what still waits: how many were saved or renewed,
and each one left out with its reason.

The session rules stay. After a press the draft keeps only the medicines not yet handled, so nothing is saved or
renewed twice: renewal lines wait after Save all, new medicines wait after Renew, and medicines that need a look in
the app wait for the app. The session is finished when nothing is left, or by Discard all, or after its 24 hours.

## 6. The reader: two dates instead of one

Today the reader puts 處方期限, 有效期限, 使用期限 and 用藥期限 into the one field `use_before`
(`app/services/ocr_service.py:70`). A prescription's fill-by date says how long the pharmacy may fill it; it says
nothing about the medicine. Blocking on it would refuse good medicine.

- `use_before` is from now on only the medicine's own date: until when the medicine may be used (有效期限, 使用期限,
  保存期限, 用藥期限 printed for the medicine).
- A new field `fill_by` takes the prescription's date: until when it may be filled (處方期限, 調劑期限, 領藥期限,
  and 有效期限 when it is printed for the prescription itself). It is kept with the medicine's paper facts and shown
  with them. No rule uses it.
- The reader also returns a use-before date **for each medicine** when one is printed on that medicine's own line.
  Today there is one date for the whole paper.
- **Which date can block** (Claude's call: a wrong block refuses good medicine, so the block fires only when the
  date surely belongs to the medicine): the date on the medicine's own line; or the paper's use-before date when
  the paper is
  a medicine bag with exactly one medicine. A date on a prescription, on a receipt, or on a paper with several
  medicines that is not on a medicine's line never blocks as "medicine expired"; it is shown. (Amended in section
  12, item 10: when the paper has no readable days, that date is still a new card's last day, so once it has
  passed the card is "course ended".)
- The existing guard stays: a use-before date on or before the visit or dispensing date is that date copied, and
  is dropped.

用藥期限 is not a fixed label on Taiwanese bags; it stays with `use_before` as today (Claude's call).

## 7. What the patient sees (wording to be finished by the builder, in Chinese and English as today)

LINE, a bag with one renewal and one new medicine:

```
我讀到 2 種藥：
1. Metformin：續藥，加 28 顆，吃到 12/27
2. Amlodipine：每次 1，一天 1 次，28 天
要修改的話，請打開 App 的掃描頁。
這份清單保留 24 小時。
[全部儲存] [續藥] [修改] [全部刪除]
```

Here Save all saves Amlodipine only, and Renew renews Metformin only.

LINE, nothing can be saved:

```
我讀到 2 種藥：
1. Metformin：每次 1，一天 2 次，28 天（已在清單中）
2. Aspirin：每次 1，一天 1 次，14 天（療程已結束）
沒有可以直接儲存的藥，請打開 App 的掃描頁檢查。
[修改] [全部刪除]
```

The Scan page shows the same reasons on the cards, in the page's language. A renewal card shows two lines the
patient can check at a glance, for example "Pills: 6 -> 34" and "Last day: 5 Dec -> 2 Jan".

## 8. Constraints

- `scan.ts` and `scan_rules.py` change together, and `tests/scan_parity.json` is made again from `scan.ts`
  (`frontend_source/tests/scan_parity.gen.ts`).
- No database change is needed: `medication_supply` exists and the paper's facts are JSON.
- Every LINE answer keeps going through the outbox, as today.
- The new route is for consented users only (`get_consented_user`), like the other medicine routes.
- Nothing is logged about a medicine beyond what is logged today (outcomes and counts, no names).
- The app runs the uncommitted work of 14-16 Nov; this work is built on top of it.

## 9. How it is checked

- The two rule files give equal results on the parity file, with new cases for every kind and both blocks.
- Backend tests (in a throwaway app container): the renewal function (pills, last day in each case of section 5,
  refusal of the same bag, a second press), LINE's list and Save all for every kind, the reader's two dates.
- Browser tests of the Scan page: each kind of card, the two blocks, a renewal saved, a renewal with a change
  confirmed.
- `tsc -b` and the frontend build clean; the whole backend suite green.
- semgrep is not installed on this PC: install it for this change (it touches user input and database queries), or
  say plainly that the check was skipped. (Done on 30 Nov: semgrep 1.180.0 was found installed and was run with
  metrics off over the 17 changed or new code and config files; 11 findings, none needs a fix. `HANDOFF.md`
  section 20 has the triage.)
- After the rebuild (the user's OK, outside dose times, with the `DEVICE_BIND` caution of `HANDOFF.md` section
  18): one made-up sample of each case sent to the linked LINE account and looked at in the app, on the user's
  word, because every push uses LINE's monthly quota.

## 10. Left to the builder

- The names of functions, fields and kinds, and the exact body of the renew route.
- The final wording of the LINE and page texts, within the meaning given here.
- How the cards look, in the style of the existing cards.
- The order of the work and the test layout.

## 11. After the build

Commit and push happen only on the user's word. A Telegram message of 29 Nov 21:39 says the changes should be
pushed after the build and synced with other GitHub branches, to be named then: confirm it with the user before
any push.

## 12. Amendments of 29 and 30 November

Where this section and an earlier one differ, this section holds. Items 1 to 8 came from the review of the first
build step (the rules), items 9 to 18 from the later task reviews (written down here after the final review of the
whole change asked for it), and items 19 to 31 from the final fix wave of 30 Nov and its last corrections (`final-fix.md` in the build
folder `.superpowers/sdd/2026-11-29-line-photo-renewal-and-blocks/`, which is local and not in git). All are
Claude's calls, for the user to check, unless an item says it is the owner's.

1. **A plain renewal never touches how the medicine is taken.** Section 5 said the route stores the card's
   strength, amount, dose times and limits because "they equal the medicine's". They do not always: a medicine can
   hold dose days (for example Sundays only) and its own dose limits, which a paper cannot say. So LINE's Renew
   and a plain Renew card change only the pills, the last day and the paper's facts. Only a "Renew, check first"
   card that the patient confirmed replaces the way of taking, and even then the dose days are kept.
2. **A medicine taken only on some days of the week** is never a plain Renew: it is "Renew, check first".
3. **Strengths are compared with their decimal point.** 2.5 mg and 25 mg are different strengths.
4. **A last day that has already passed is stale.** Section 5 said a medicine without a course end gets only
   pills. When its last day (a printed or hand-typed date) is already in the past, the pills would be added to a
   medicine that stays ended, with no reminders. Instead the new bag's days start a course from the paper's first
   day. With unreadable days it is "Renew, check first" and the patient is told the course ended.
5. **The count of medicines on the paper is kept** with a stored list, so that after some medicines are saved the
   bag's date cannot start blocking the one that is left. A card the patient adds by hand is never blocked by the
   paper's date.
6. **The course-end mark** is set whenever the last day came from a number of days, also when it happens to equal
   the printed date. Otherwise a later refill would not move the last day.
7. **A tick is consent for one medicine.** If the patient corrects the name on a ticked renewal card and it now
   matches another medicine of the list, the tick is cleared.
8. **A saved card is left alone** when the cards are sorted again.
9. **A stale last day with unreadable days.** When a medicine's last day has passed and the new paper's days
   cannot be read, the renewal takes the new paper's printed use-before date, and the card can then be a plain
   Renew. When the paper prints none, the card is "Renew, check first" and "course ended" (it keeps the old, passed
   last day).
10. **A passed paper date with no readable days ends a new card** on every kind of paper. A new card's last day is
    then the paper's printed use-before date, so once that date has passed the card is "course ended", also on a
    receipt, a prescription or a paper with several medicines, where the date cannot block as "medicine expired"
    (amends section 6). The owner's call.
11. **The two dates from the reader.** A use-before date equal to the fill-by date is the prescription's date read
    twice and is dropped, so a fill-by date never blocks. On a medicine bag a 有效期限 is the medicine's date.
12. **The refusal codes** (amends section 5): 404 `not_found`, 409 `archived` and `same_bag`, 422 `no_pills` and
    `bad_date`, each raised before the first write.
13. **A confirmed check-first card** (`apply_way`): an empty value on the card never erases a stored one; a card with
    no dose time keeps the medicine's dose times, so a confirmed as-needed card keeps them (the owner's call); the
    dose days are always kept. For the two dose limits see item 20.
14. **The paper's facts** are replaced by the new paper's; other stored keys stay. A kept last day stays a course
    end only if it was one. A new paper without a dispensing date leaves the medicine without one, so its next bag
    needs the app.
15. **No second dose row.** The dose generator inserts a dose time only when no dose row exists for that patient,
    medicine and time, for every caller (a new medicine, an edit, a reactivation, a renewal).
16. **A LINE press** (Save all or Renew) takes a lock per patient, locks the patient's medicines and sorts the paper
    again, so it acts on what each line is at the press. When lines are left, the list of what is left follows the
    answer when it has a button.
17. **The Scan page before posting.** No list read, no save. When a ticked card's tick, kind or renewal figures
    changed in the sort before saving, nothing is posted. Only one renewal of a medicine is posted per press. A
    renewal that does not answer OK is unticked, so it is never posted again by itself.
18. **Emptying the last-day field by hand lifts the "course ended" block** of a new card. The owner's call. (The
    earlier rule for finishing a LINE list opened in the app is replaced by item 27.)
19. **A token per card** (ruling S2; Codex's point C1). Every Scan page card carries a token, sent as
    `prescription_meta.scan_token` with its post and stored with the medicine, with no database change: a random
    one for a camera scan's card and a card added by hand, and for a line of a LINE list the list's id and a
    fingerprint of the line (item 30), so the same line opened again carries the same token. The server
    refuses a renewal carrying the token the medicine already holds, as the same bag, so a card posted again after
    a lost answer cannot add a bag twice when its first post was stored. A token counts only when it is a text of 1
    to 100 characters. The presses on LINE itself send none. Known limits (parked): the medicine keeps only the
    last card's token, so card A, then card B, then card A again on a paper with no dispensing date is not refused.
20. **The limits under a confirmed check-first card** (ruling S1; Codex's point C3). A limit the card gives is
    written. When the card gives none, the limit becomes the default worked out from the new dose times when the
    dose times are replaced by different ones or the as-needed mark changes; otherwise the stored limit stays. A
    plain renewal never writes the limits. This takes back, for this case, the earlier rule that an empty value
    keeps the stored one.
21. **At most 10 000 pills in one renewal** (ruling S3), the bound of the refill route; more is refused as
    `no_pills`. The bound is checked on the server only, so on LINE such a line still shows Renew and the press
    keeps it as a line to check in the app.
22. **Printed twice, when a strength was not read** (ruling R1, Codex's point C7, as corrected after its re-review;
    amends the "Repeated" row of section 4). A line whose strength was read is repeated only when an earlier line of
    the name has the same read strength. A line whose strength was not read is repeated when an earlier line of the
    name exists or a later one has a read strength, so an unread line never makes a read one repeated and the
    medicine is kept with its read strength. Its cost: typing the missing strength in the app frees the card only
    before another card of that name is saved, and on LINE a repeated line is dropped at the first press, so the
    patient opens the list in the app first when a line is marked wrongly.
23. **A dose limit the paper states belongs to the way of taking** (ruling R2). A limit the card states (a printed
    range, an interval of more than a day, an as-needed card's limits) that differs from the stored one makes the
    card "Renew, check first". Known limit: a stored limit that the newer bag no longer states is kept by a plain
    renewal, because it cannot be told from one typed by hand.
24. **The list of what is left after a LINE press** leaves out the sentence on how long the list stays open
    (ruling L1).
25. **A renewal line names the year** when the new last day is in another year than today (ruling L2).
26. **The page reads the tokens back** (ruling P2). At each list it reads for a save (before saving and after the
    posts) the Scan page looks for each card's token first: a card whose post failed or was refused as the same bag,
    but whose token is now on its own medicine, is shown as saved. Any other renewal refused as the same bag is
    settled, not failed. Only when that list cannot be read does a renewal with no answer say its outcome is
    unknown.
27. **A LINE list opened in the app is finished** only when something is saved or settled, no card failed, no ticked
    card is left unsaved and no renewal card that could be ticked is left (ruling P3, which takes back the earlier
    call: LINE's Renew then answered "Already saved" for a renewal that never happened). The page says how many
    renewals wait.
28. **What a check-first card and a renewal card show** (rulings P4, P5): a check-first card also shows the two
    limits a confirmation writes; a renewal card for a medicine never refilled shows the day it was added.
29. **A card found stored by its token shows what was stored** (the last correction of the Scan page). A card whose
    post failed but whose token is found on its own medicine goes back to what it sent and is shown as saved; when
    the patient edited it after that post, the card says that the medicine was saved as first sent and that the
    later changes were not. Before, such a card could show as saved with edits that were never stored.
30. **A LINE line's token is its list's id and a fingerprint of the line** (the last correction): the id from the
    server's answer for that list, and 16 hex characters worked out from the line's own fields as the reader gave
    them. It no longer uses the line's place in the list, so it stays the same when a LINE press has cut the list
    down to the lines left. Camera scans and cards added by hand keep a random token.
31. **Twins on one LINE list get different tokens.** Two lines of one list with the same five fields had the same
    fingerprint, so a twin the patient corrected by hand (no longer "printed twice") could be shown as saved when
    nothing was stored. Now the first line with a fingerprint keeps `<list id>:<fingerprint>`, and the k-th line of
    the same list with the same fingerprint (k from 2, in the list's order) gets `<list id>:<fingerprint>#<k>`. The
    suffix depends on the twins' order, but a LINE press never takes out an earlier twin and keeps a later one: a
    later twin with a readable name is "printed twice" and every press drops it, and two twins with no readable name
    both stay for the app, in their order.

Known limits, questions for the user:

- A medicine printed on two lines of one paper with the same name and strength but different instructions (a dose
  that steps down over the days) is kept once; the second line is shown as "twice on the photo" and has to be
  handled by hand.
- An old short bag can still renew a medicine that has no last day; its pills are added (Codex's point C2, by
  design).
- One name printed in two strengths while the list has one medicine of that name: on a dated paper, after the first
  card renews it, the second card is the same bag, and its pills are added by hand.
- Items 19, 21, 22 and 23 above each name their own limit.

## 13. Sources

- Code read on 29 Nov: `app/services/scan_rules.py`, `app/services/line_photo.py`,
  `app/routers/api_medications.py`, `app/routers/api_line_drafts.py`, `app/services/ocr_service.py`,
  `frontend_source/src/lib/scan.ts`, `frontend_source/src/pages/Scan.tsx`.
- The rule run of 29 Nov in the running app (six made-up cases).
- Refill rules: `https://www.nhi.gov.tw/ch/dl-16583-02c2bb704a1b4f64a4e366d605bcf29d-1.pdf`,
  `https://802.mnd.gov.tw/files/uploads/2023/領藥QA.pdf`.
- LINE's limit of four buttons and 20 characters a label: `https://developers.line.biz/en/reference/messaging-api/nojs/`.
- What a medicine bag must show, and the medicine's own date:
  `https://www.commonhealth.com.tw/article/90891`, `https://www.daxi-phc.tycg.gov.tw/cp.aspx?n=10460`.
