# Keeping MedCare free of spaghetti

Read this before changing code in this repo (the server, `C:/medcareai/MedAiCarePlus`) or in the robot app
(`C:/medcareai/medcare-reachy-current`). It is the one copy of these rules: `AGENTS.md` here and the robot app's
`AGENTS.md` and `CLAUDE.md` point to it instead of repeating them.

**Why it exists.** In early December 2026 small changes kept breaking other parts of 小慈, because the same rule lived
in several places, and a fix in one place left the others behind:

- a dose's status was changed in 11 places, and 小慈 was sent to the patient from 11 places;
- memory had three different searches, with different rules about which notes 小慈 may see;
- the robot and the server each had their own "I took my medicine" rule, and they disagreed;
- one "not eaten yet" answer postponed every medicine, because "which dose waits for a meal" was decided in one place
  and ignored in another.

## The rules

1. **Every decision has exactly one owner.** One function decides, for example, which doses get prompted now or whether
   memory is on. Everything else calls it. Never copy its condition into another file, not even "just this once".
2. **Look before you write.** Before writing a check, search for the concept, not only a name: the field (`after_meal`),
   the status (`pending_confirmation`), the outcome (`meal_not_eaten`), the setting. If a rule exists, call it. If you
   find two copies, merge them first, then make your change.
3. **The server decides, the robot asks.** A fact both sides need (a dose's meal timing, timings, limits, whether a
   dose may be taken) is worked out by the server and sent in the task payload or an answer. The robot uses it and
   never works it out again. If the robot must decide something alone (it is offline, it needs an answer within
   milliseconds), say so in a comment at the owner.
4. **Guard the owner with a test.** Make the rule's ownership itself a test: a test that fails when any other file does
   the owner's job, and check once that it really fails (add a second copy, run it, delete the copy). Examples:
   `tests/test_dose_state.py` (dose status), `tests/test_visits.py` (sending the robot), and in the robot app
   `test_after_meal_is_read_in_exactly_one_place_in_the_robot_app` (an `ast` scan of every source file).
5. **A number or a word list is a named constant, defined once.** Other code and tests import it. The one exception is
   a test that pins the values the user chose, as literals, so that changing one is a deliberate act (for example
   `test_the_users_numbers_for_the_following` in the robot app).
6. **Fix the cause in the owner, then sweep for siblings.** After a bug fix, search for the same rule elsewhere. A
   sibling you find is a second owner: merge it.
7. **Don't grow the giants.** `live_session.py` (about 4,500 lines) and the robot's `bridge/session.py` (about 3,200
   lines, one class with over 150 methods) are where tangles breed. New behaviour goes into a small module of its own,
   with its own tests, and the giant only calls it. Splitting a giant happens one piece at a time, each with tests
   first, never as a rewrite.
8. **A change of the flow changes the whole-flow test.** `tests/test_whole_flow.py` plays a visit through the server
   and the robot app together (`scripts/whole-flow-test.sh`). When the flow changes on purpose, change that test in
   the same commit.
9. **One tangle per commit, installed only with `scripts/install.sh`.** It runs the whole-flow test and every test
   first, and puts the previous version back when the new one does not start.

## Owners

| Decision | Owner | Guard |
|---|---|---|
| Preserving unheard replies, accepted barge-in and recovery (including stale send completion and queued-repeat checks) | server `live_barge_in.ReplyInterruption` | `test_barge_in_has_one_owner` in `tests/test_live_barge_in.py` |
| Whether a live chat that dropped starts again, or the text chat takes over (the owner's decision of 13 Dec 2026: always GPT-Live) | robot `live_again.LiveAgain` | `test_starting_a_live_chat_again_has_one_owner` in `medcare_reachy/bridge/tests/test_live_again.py` |
| The most dose times a day for a medicine (a scanned paper's own limit is `scan_rules.MAX_TIMES`) | server `schedule.MAX_TIMES_PER_DAY` | `test_the_medicine_form_allows_as_many_dose_times_as_the_server` in `tests/test_schedule_adherence.py` |
| Residual live microphone echo and VAD state reports | robot `live_listening.LiveListening` (uses `petting.SpeakerEchoFilter`) | `test_live_listening_has_one_owner` in `tests/test_live_listening.py` |
| Waiting for the current live reply before a medicine ending (ordinary due and handoff) | robot `SlotSession._medicine_reply_waiting` | `test_medicine_reply_wait_has_one_owner_and_guard_rejects_a_duplicate` in `tests/test_live_lifecycle_audit.py` |
| Farewell-only name mishearings (never wake or attention aliases) | server `reachy_names.FAREWELL_FORMS` / `FAREWELL_ADDRESS`, read only by `conversation` | `test_farewell_name_forms_have_one_owner_and_no_wake_reader` in `tests/test_conversation.py` |
| GPT-Live reply release timestamp and first-audio/hold timings at the first serialized audio send | server `LiveRelay._release_reply`, called only by `_drain` under the robot send lock | `test_reply_release_has_one_owner` in `tests/test_live_reply_release_owner.py` |
| Retaining background tasks until completion (creation, errors and cancellation stay caller-owned) | robot `background_tasks.track_task` | `test_background_task_registration_has_one_owner_and_guard_rejects_a_duplicate` in `tests/test_background_tasks.py` |
| When a mood note may reach GPT-Live (new words wait; reply pending or sounding; onset and pre-input exceptions) | server `live_mood_timing.must_wait` | `test_mood_timing_has_one_owner` in `tests/test_live_mood_timing.py` |
| Discarding unheard GPT-Live sound at screening/praise expiry while retaining earlier forwarded words in the group | server `live_held_reply.drop` | `test_held_reply_drop_has_one_owner` in `tests/test_live_held_reply.py` |
| Whether patient speech closes a chat | server `conversation.wants_to_end` | `test_goodbye_rule_has_one_owner` in `tests/test_conversation.py` |
| What the pill looks like, asked during the pill watch (the question, the answer from the record) | server `tool_intents.asks_pill_look` / `conversation.pill_look` | `test_the_pills_look_is_answered_from_the_record_without_a_model` in `tests/test_conversation.py` |
| Short reply instruction during the pill watch | server `conversation.WATCH_NOTE` | `test_watch_note_has_one_owner` in `tests/test_conversation.py` |
| Medicine names for doses (intake ID order and joined display text) | server `dose_medicine.dose_medicine_names` | `tests/test_dose_medicine_names_owner.py` |
| Family help when a task reports the robot retry limit (dose selection and message) | server `family_retry_alert.enqueue` | `test_family_retry_alert_has_one_owner` in `tests/test_family_retry_alert.py` |
| Shared stored live-chat summary (exit-specific fields remain caller-owned) | server `LiveRelay._live_summary` | `test_live_warm_summary_has_one_owner` in `tests/test_live_summary_owner.py` |
| Landmark packet face and hand indices | server `landmarks.packets.FACE_INDICES` / `HAND_INDICES` | `test_landmark_indices_have_one_owner` in `tests/test_landmark_indices_owner.py` |
| OCR image timeout selection and threaded read | server `ocr_service.read_image` | `test_ocr_timeout_has_one_owner` in `tests/test_ocr_timeout_owner.py` |
| Due doses for adherence and dashboard insights | server `adherence.due_dose_sql` | `test_due_dose_has_one_owner` in `tests/test_due_dose_owner.py` |
| Pending or retryable failed post-chat work (age and running exclusions remain caller-owned) | server `after_chat.UNFINISHED_SQL` | `test_after_chat_unfinished_has_one_owner` in `tests/test_after_chat_unfinished_owner.py` |
| Ready robot candidate and event clip window (timing calculations remain caller-owned) | server `recording_rules.RECORDING_WINDOW_SECONDS` | `test_recording_window_has_one_owner` in `tests/test_recording_window_owner.py` |
| Consent scopes required for check-ins | server `reachy_tasks.CHECKIN_SCOPES` | `test_checkin_scopes_have_one_owner` in `tests/test_checkin_scopes_owner.py` |
| Dose slot length (grouping remains caller-owned) | server `schedule.SLOT_MINUTES` | `test_slot_length_has_one_owner` in `tests/test_slot_length_owner.py` |
| Camera rate required for dose recording | server `recording_rules.RECORDING_FPS` | `test_recording_fps_has_one_owner` in `tests/test_recording_fps_owner.py` |
| Local user ID from an authenticated user (direct ID or active Supabase lookup) | server `dependencies.resolve_u_id` | `test_user_id_lookup_has_one_owner` |
| Family LINE verification code generation | server `family_verification.generate_code` | `test_family_verification_generator_has_one_owner` |
| English phrase boundary patterns for mood and risk keywords | server `phrase_match.compile_english_phrase` | `test_english_phrase_boundary_has_one_owner` |
| Today's doses of active medicines (local day of a dose vs a moment) | server `schedule.same_local_day_sql` / `active_medicine_sql` | `test_same_local_day_sql_has_one_owner` |
| Accepted medication dose forms (Python) | server `scan_rules.DOSE_FORMS` | `test_dose_forms_have_one_owner` |
| Session token signing/loading, eight-hour lifetime and cookie name (account deletion keeps its shorter freshness limit) | server `session_tokens.dump` / `load`, `SESSION_MAX_AGE` / `SESSION_COOKIE` | `test_session_tokens_have_one_owner` |
| Whether the robot may act for a patient (core and camera consent) | server `consent_service.ROBOT_SCOPES` / `robot_consent_current` | `test_robot_consent_has_one_owner` |
| Notification reminder defaults and SQL fallbacks | server `reminder_settings.REMINDER_DEFAULTS` / `reminder_sql` | `test_reminder_defaults_have_one_owner` |
| When the reminder before a dose goes out (0: at its time; off is -1) | server `reminder_settings.before_dose_due` / `REMIND_BEFORE_OFF` | `test_when_the_reminder_before_a_dose_goes_out` |
| Statuses of a task held by the robot (and queued plus held for open tasks) | server `reachy_tasks.HELD_STATUSES` / `HELD_SQL`; `OPEN_STATUSES` / `_OPEN_SQL` derive from them | `test_held_statuses_have_one_owner` |
| Sharing a backstop tool run with GPT-Live (data lookup arguments vs actions / camera reads by name; dose claims by dose; successful stop retained until the next dance) | server `ToolRegistry._shared_as` / `execute`; classification: `SHARE_BY_ARGUMENTS` / `SHARE_BY_NAME` | `test_intent_sharing_has_one_owner_and_classifies_every_tool` |
| Sending family emotion alerts (shared cooldown, settings, contacts and audit; optional patient copy) | server `emotion_alert.send` | `test_emotion_alert_enqueue_has_one_owner` |
| Building the companion attention gate and its listener (startup and switch re-check) | server `LiveRelay._open_attention` | `test_attention_gate_is_built_only_by_open_attention` |
| Patient speech blocking a reminder or web ending (web-only cap in the same owner) | server `LiveRelay.patient_speaking` | `test_reminder_patient_speech_check_calls_the_shared_owner` |
| A text opening's reminder playback receipt | server `api_device.conversation_turn_metrics`, calling `reminders.said_by_robot` in the same transaction | `test_text_reminder_receipt_has_one_owner` |
| Closing a family dose confirmation and cancelling its undelivered buttons | server `dose_confirmation._close` | `test_confirmation_resolution_has_one_owner` |
| Changing a dose's status | server `app/services/dose_state.py` | `tests/test_dose_state.py` |
| Sending 小慈 to the patient, and how long a visit stays useful | server `app/services/visits.py` | `tests/test_visits.py` |
| Whether a dose may be taken now (overdose protection; possible intake times: `_possibly_taken_sql`) | server `app/services/dose_safety.py` | `test_gap_and_daily_count_share_possible_intakes` |
| Sending a new LINE message | server `app/services/outbox.py` (`outbox.enqueue`; not yet every message, see below) | |
| Returning claimed LINE rows without outcomes to the queue | server `outbox_dispatcher.dispatch_once` (`finally`; startup crash recovery: `recover_stuck`) | `test_claimed_row_cleanup_has_one_owner` |
| Whether memory is on | server `memory.consent_current` (tools: `ToolRegistry._memory_on`) | |
| A running live chat hears memory notes edited on the web | server `memory_refresh.changed` (called by `api_memory`; the relay's part: `LiveRelay.use_memory`) | `tests/test_memory_refresh.py` |
| Ending a demo dose's visit from the web (demo doses, tasks, requests, then the robot's camera sessions) | server `api_reachy.end_demo_dose` with `_clear_demo_doses` and `MonitorRegistry.end_robot` | `tests/test_demo_dose.py` |
| Searching memory notes | server `memory_graph.recall` (both memory tools use it) | |
| Which doses the robot prompts now (postponed and family-awaited doses left out) | robot `SlotSession._to_prompt` (`bridge/session.py`) | |
| Which dose waits for a meal | robot `SlotSession._waits_for_meal` (`bridge/session.py`), the only reader of the server's `after_meal` | `test_after_meal_is_read_in_exactly_one_place_in_the_robot_app` |
| Whether the patient's words claim this dose during a watch | robot `voice.done_phrase`; "another day" words only in `_ANOTHER_TIME_ZH` / `_EN` | `test_another_time_words_have_one_pattern_owner` |
| A failed transcription (every listener mode) | robot `DoneListener._decode_cut` (`bridge/voice.py`) | `test_transcription_failure_has_one_owner` |
| Asking the robot's daemon for a status over HTTP (also "is the robot reachable") | robot `ReachyRobot.media_status` (`bridge/media.py`) | `test_daemon_media_status_http_has_one_owner` |
| Moving the robot outside a visit (the body-language test) | robot `Runner.hold_motion` / `release_motion`, read only by `Runner.motion_busy` | `test_external_motion_hold_has_one_reader` |
| Whether a motor error stops 小慈's motion until her next wake (off since 0.18.43, the user's choice) | robot `media.MOTOR_FAULT_CHECK`, read only by `ReachyRobot._note_fault` / `_daemon_fault` | `test_the_motor_fault_check_is_off_and_a_motor_error_refuses_no_motion` |
| How fast and how wide the head sweeps in a medicine search, and how long it stands still | robot `media.medicine_sweep` and `media.MEDICINE_SCAN_*` (the search time itself: server `robot_timings`) | `test_the_medicine_sweep_pace_has_one_owner` |
| How far the head may turn | robot `gestures.GAZE_LIMITS` (all motion), `follow.CHAT_GAZE_LIMITS`, `follow.MEDICINE_GAZE_LIMITS` | `test_the_users_numbers_for_the_following` |
| The robot app's version | robot `pyproject.toml` and `bridge/__init__.py` | `tests/test_app.py` (they must match) |
| Gesture pulse and affect vocabularies (live reactions, the express test) | robot `gestures.PULSES` / `gestures.AFFECTS` (`bridge/gestures.py`) | `test_gesture_vocabularies_have_one_owner` |
| Audio for transcription (float to PCM16) and WAV clip decoding | robot `audio_format.to_pcm16` / `audio_format.decode_wav` (`bridge/audio_format.py`); live.py and speech.write_wav truncate and stay apart | `test_audio_conversions_have_one_owner` |
| Whether an audio block makes sound (PCM16 peak above it; the float level for idle motion derives from it) | robot `media.ONSET_LEVEL` (`bridge/media.py`) | `test_sound_level_has_one_owner` |
| The voice detector's model file | robot `voice.VAD_MODEL` (`bridge/voice.py`) | `test_vad_model_has_one_owner` |
| Downloading a cached clip (ETag, 304, what a 404 means) | robot `AppClient._conditional_get` (`bridge/app_client.py`) | `test_conditional_clip_header_has_one_owner` |
| Whether the server sent a fetchable sentence clip, and how long to wait for it (visits and family calls) | robot `speech_clip.is_speech_clip` / `fetch_speech` / `SPEECH_CLIP_SECONDS` (`bridge/speech_clip.py`) | `test_speech_clip_descriptor_and_deadline_have_one_owner` |
| The camera's 4:3 centre crop (frames sent, clips, face-follow pixel mapping) | robot `media.camera_crop_box` (`bridge/media.py`) | `test_camera_crop_ratio_has_one_owner` |
| The speaker lead's default (0.3 s) and limit (0.5 s) (the settings page's static/index.html and main.js still show them: known duplicate) | robot `settings_store.DEFAULT_SPEAKER_LEAD` / `MAX_SPEAKER_LEAD` | `test_speaker_lead_numbers_have_one_owner` |
| Whether a camera answer belongs to this visit's camera session (the comparison only; callers keep their presence and freshness checks) | robot `session.same_session` (`bridge/session.py`) | `test_camera_session_identity_has_one_owner` |
| A fresh stranger sighting and a positive stranger observation (counting evidence and the not-the-patient line) | robot `session.fresh_sighting` / `stranger_seen` (`bridge/session.py`) | `test_stranger_rules_have_one_owner` |
| The robot's copy of the server's recording rate (12 fps; slow-camera warning and benchmark) | robot `config.SERVER_FPS_MIN` (`bridge/config.py`) | `test_server_fps_min_has_one_owner` |

| Reading a saved face-login user | web `getFaceSession` (`src/lib/face-auth.ts`) | `saved face users and family verification requests have one owner` (`tests/web-owners.unit.ts`) |
| Requesting a family verification code from the configured API | web `notifyApi.generateCode` (`src/lib/notify-api.ts`) | `saved face users and family verification requests have one owner` (`tests/web-owners.unit.ts`) |
| Minute clock formatting | web `doses.clockTime` (`src/lib/doses.ts`) | `minute clock formatting has one owner` (`tests/web-owners.unit.ts`) |
| Local YYYY-MM-DD calendar dates | web `scan.isoDate` (`src/lib/scan.ts`) | `padded local calendar dates have one owner` (`tests/web-owners.unit.ts`) |
| The bearer header from the stored face token | web `getFaceAuthHeaders` (`src/lib/face-auth.ts`) | `bearer headers have one owner` (`tests/auth-headers.unit.ts`) |
| Memory note kinds (display order) and a note's date | web `MEMORY_KINDS` / `noteDay` (`src/lib/memory-api.ts`) | `tests/memory-kinds.unit.ts` |
| Downloading a file the page made (object URL, click, revoke after 1 s) | web `downloadBlob` (`src/lib/download.ts`) | `download object URLs have one owner` (`tests/download.unit.ts`) |
When you make a new owner, add it to this table in the same commit.

## Known duplicates still open

The ranked lists are in `C:/medcareai/notes/2026-12-05-spaghetti-review.md` and the audits in
`C:/medcareai/notes/2026-12-06-spaghetti-audit/` (on the laptop, not in git). N1 and R13 are about rule 3, a rule
on both sides:

- **N1 (deliberate exception since robot 0.18.39):** the robot's `done_phrase` judges the patient's words during a
  watch, within seconds and offline too; the server's `tool_intents.claims_intake` judges chat turns. They are two
  moments, not two copies, and both now refuse a claim that names another day (「我吃過藥了，昨天吃的」).
- **R13:** the server's and the robot's timing defaults differ (600 s vs 180 s).
- **Robot settings page:** `static/index.html` and `static/main.js` still show the speaker lead's 0.3 s default and
  0.5 s limit themselves (the Python side reads `settings_store`). Serving them from the settings API is a page change.
- **Dose forms in the front end:** `frontend_source/src/lib/scan.ts` (the golden-file pair of `scan_rules.py`) and
  `pages/Medications.tsx` list the six dose forms; they match `scan_rules.DOSE_FORMS` today.
- **Dose slots (a decision):** the 5-minute slot is grouped two ways: the missed-dose job puts doses in fixed 5-minute
  buckets (08:04 and 08:06 are two slots), while `dose_status` takes doses within 5 minutes of a moment (both are
  near 08:06). One rule for both changes which doses a chat's medicine status covers near a boundary.
- **Web app, still open** (audit `C:/medcareai/notes/2026-12-06-spaghetti-audit/audit-web.md`): Family's
  new-contact defaults twice; the emotion chart's palette and bar height twice. These would change something if
  merged (decisions): logout clears different keys on three paths; dose status labels and colours differ per
  screen. The 12 Dec audit consolidated minute clocks and local dates, routed Onboarding through `getFaceSession`,
  and routed Family verification through `notifyApi.generateCode` (honouring `VITE_AI_API_URL`).
- **Which risk label wins in a summary (a decision):** when the model's summary attempts disagree, the plain
  summary (the end of `conversation.py`'s summary call) keeps the chosen answer's risk, while the memory summary
  (`memory.py`) takes the first risk of any attempt; e.g. a rejected `self_harm` then an accepted `overdose` gives
  different labels. Both still alert family; one rule for both changes the alert's wording in one path.
- **Camera quality on both sides:** the robot's slow-camera warning and its `vision_bench` use 12 fps
  (`config.SERVER_FPS_MIN`) and a 0.25 s gap of their own; the server's recording rule is
  `recording_rules.RECORDING_FPS` / `monitor_service.FPS_MAX_GAP_SECONDS`. Using the
  server's `degraded` flag instead changes when the robot warns (its window and its slow-on-purpose rule differ).

Inside the server, LINE has two senders: `outbox.enqueue` and older routes that call `LineService` directly
(`api_notify.py`, `api_intake.py`, and `api_family.py`'s test message). New messages go through the outbox.

## Before you commit

- [ ] I searched for the concept before adding a check, and called the owner instead of copying it.
- [ ] No rule now lives in two places, in this repo or across the server and the robot.
- [ ] The owner has a test, and a new owner is in the table above.
- [ ] Numbers and word lists are named constants, defined once.
- [ ] If the flow changed on purpose, `tests/test_whole_flow.py` changed with it.
- [ ] The giants got calls, not new responsibilities.
