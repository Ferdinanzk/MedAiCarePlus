# Handoff — MedAiCarePlus + Reachy Mini

Status as of **21 October 2026**, GitHub branch **`version-4-jingsi`** (section 13 is new in it: the quick fixes of
19-21 October, from the GPT voice for every line to the robot microphone button, robot app 0.17.2; **start with
[section 13](#13-version-4-jingsi-the-quick-fixes-of-19-21-october-2026)**). Before it, `tool-fixed-version-04`
(section 12: Wi-Fi, the LINE test with a family confirmation, and the intake map; section 11, the live tests and the
tool audit, came with `tool-fixed-version-03`; section 10 with `tool-fixed-version-02`; section 9 with `tool-fixed-version-01`; section 8 with `reachy-integration-0.3`, sections 6 and 7 with
`reachy-integration-0.2`, and sections 1-5 describe `reachy-integration-0.1`). **Start with
[section 12](#12-wi-fi-the-line-test-with-a-family-confirmation-and-the-intake-map-18-october-2026-afternoon)
for what to do next.** No passwords, keys or tokens are written here; [step 4.3](#43-create-env-and-put-in-the-credentials) says
where each one goes.

The handoff of 2 October is kept at the end of this file ([History](#history-handoff-of-2-october-2026)). Some of it
is out of date; the sections above it win where they disagree.

## 1. What this branch is

`reachy-integration-0.1` = the team's `reachy-integration` branch (`a67a215`) plus two pieces of work:

1. **AI connections** (10-11 Oct, 18 commits). AI keys and models moved from `.env` into a card on the Settings page.
2. **Robot camera, finding the patient, AI card fixes and thinking levels** (11-12 Oct, 40 commits, robot app
   **0.7.0**).

In total: 66 files changed and about 21,900 lines added, of which about 14,100 are the design docs and plans under
`docs/superpowers/` and about 7,800 are code, tests and docs.

Why the second piece: on 11 Oct the robot "couldn't detect the patient's face" before a check-in. The face model was
not the problem. The robot's **camera was dead**: the TCU companion (another app on the robot) released the camera
at every boot, and MedCare Reachy's camera reader never reconnected. It searched blind for 10 minutes and logged
nothing. Even with a working camera, the robot could only verify a patient within about 1.35 m.

Design docs (in this branch):
- `docs/superpowers/specs/2026-10-10-ai-connections-design.md` and its plan in `docs/superpowers/plans/`.
- `docs/superpowers/specs/2026-10-11-robot-camera-identity-thinking-design.md` and its plan.

## 2. Before and after

| Area | Before (`reachy-integration`, robot app 0.5.4) | After (this branch, robot app 0.7.0) |
|---|---|---|
| **AI keys and models** | In `.env` only (OpenRouter key and two model names). Changing them meant editing `.env` and restarting. | **Settings → AI connections card.** Add OpenRouter, OpenAI or any OpenAI-compatible service. Keys are stored encrypted (derived from `SECRET_KEY`); only the last 4 characters are ever shown. |
| **Which model does which job** | Every job used `LLM_MODEL`, with `LLM_FALLBACK_MODEL` as backup. | Each job (Reachy's replies, the safety check, the after-chat summary and memory) has its own main and backup model. |
| **Testing a model** | Not possible. | **Test** sends a short real request and finds the settings that model accepts (token setting, temperature, reasoning off). |
| **Thinking (reasoning)** | Always off. | Each job can think at **Off / Low / Medium / High** (default Off: requests are exactly as before). Test finds which levels each model accepts and how long each takes. While thinking, no temperature is sent and the token budget grows (+800 / +1600 / +3000). Reasoning tokens are recorded. A model that can't do the chosen level gets the nearest lower one. |
| **Voice-only models (gpt-live-1)** | Test failed with OpenAI's confusing "Did you mean v1/completions?". | Test says "Voice-only model (like GPT-Live or a TTS model): it can't write Reachy's text replies." |
| **A job with no usable model** | No warning: the safety check could be silently off. | A warning under each such job on the card ("Reachy's model safety check is off."), and one in the server log at start. |
| **OpenRouter key added to `.env` later** | Ignored after the first start. | An OpenRouter connection without a key takes `OPENROUTER_API_KEY` from `.env` at every start. |
| **Company named in the robot notice** | Fixed text from `.env`. | Filled from the models chosen on the card, without asking patients again. |
| **Robot camera stops** | The robot searched blind for 10 minutes and logged nothing. | A **camera watchdog**: no frame for 2 s → one ERROR line and a recovery (at most once every 5 s); no steady frames for 15 s → the search ends as "camera_unavailable" (about 17 s after the last frame). The Reachy card shows **"Robot camera not working"** (「機器人鏡頭無法使用」). If the robot's daemon won't give the media back, the app asks again with the heartbeat (at most once a minute), so the speaker and microphone come back too. |
| **Pressing Save or Restart twice on the robot page** | Could start two copies of the bridge, which ended each other's sessions. | One copy only (a restart lock); the buttons are disabled while a request runs. |
| **Finding the patient before a check-in** | Needed the face match **and** a second face detector that loses faces smaller than about 50 px: about **1.35 m** at most. | A check-in's search accepts the face match alone (2 matches in a row, face at least 6.5% of the frame width: roughly **2.5 m**). Dose reminders keep the strict rule, and recording a dose never uses the looser one. |
| **Why a search failed** | No trace. | Each robot identity check is logged: status, rule, match distance, face size, face counts. No names, no images. (The server's INFO lines now reach `docker compose logs` at all: before, nothing set up logging and every INFO line was dropped.) |
| **Safety keywords** | Missed 「活著沒什麼意思」 and similar. | Caught: 活著(真/也/都/好…)沒(有)什麼意思/意義, 活得沒啥意思, 活著一點意思都沒有, with control phrases that stay unmatched (「活著真有意思」「我活著沒什麼問題」). |
| **Robot speech recognition** | SenseVoice on the robot (older than the repo). | Whisper Base, as in the repo. |
| **Tests** | Backend 1500, robot app 494, browser 48 passing. | Backend 1756, robot app 548, browser 70 passing. The same 3 old failures remain (BUG-37, BUG-38, and timing flakes BUG-39 / F19). |

## 3. What was checked on the real system (12 Oct)

On this PC's Docker stack and the Reachy Mini Wireless (`192.168.137.235`), after the whole-branch review and its fixes:

| Check | Result |
|---|---|
| Test suites | Backend 1756 passed, robot app 548 passed (6 skipped), browser 70 passed. Only the known old failures (BUG-37, BUG-38). |
| Security scan (semgrep, 25 changed files) | 5 findings, all in code older than this branch and not real problems (triaged in the build ledger). |
| Server start | Healthy in about 10 s; the `ai_job.thinking` column added, every job Off. |
| OpenRouter key from `.env` | Filled into the keyless connection at start. The key turned out to be **expired**; the user made a new one, which was put on the card (both OpenRouter models then passed Test, 1.2-1.4 s). |
| Test on the card | gpt-5.4-mini and gpt-6-luna think at low / medium / high (1.1-1.4 s each); Gemini 2.5 on OpenRouter: "Can't think". |
| A real reply at Low thinking | gpt-5.4-mini, 1.83 s, 60 reasoning tokens: 「真好，公園散步很舒服。看到什麼呢？」 |
| Robot app 0.7.0 deployed (SSH) | Running; the server sees `bridge_version` 0.7.0 and the camera state. The TCU companion is off at boot; the camera is available. |
| Check-in 1 | Camera about 10 frames/s; the patient found about 30 s after start; the greeting played; then no speech was recognised and the chat ended on "silence". |
| Check-in 2 | Found (`rule=openvino_only`, match distance 0.20, face 150 px); a 5-turn chat that ended on 「再見」. |
| Camera-failure test (release the camera during a search) | **Skipped** at the user's request; covered only by the robot app's tests. |

**Where the time goes in a check-in turn** (check-in 2): the robot's speech-to-text (Whisper Base) 8.7-11.1 s, the
server's reply 0.7-1.4 s, Reachy's first sound 1.7-3.0 s. Measured on the robot with the same recordings, Whisper Base
takes about 9 s whatever the length (it pads every clip to 30 s), while SenseVoice-Small takes 0.4 s for 「嗯」, 1.0 s
for 「謝謝您」 and 2.4 s for a 3.9 s sentence, both word-perfect. **Switching the robot back to SenseVoice would cut
about 7-8 s from every turn** (its model is still on the robot). Not done in this branch.

## 4. Set it up, step by step

Commands are for PowerShell on Windows, run in the project folder unless stated otherwise.

### 4.1 Install the tools

1. **Docker Desktop.** Start it, and turn on *Start Docker Desktop when you sign in*.
2. **Git for Windows** and **Git LFS** (`git lfs install` once; the face models are stored in LFS).
3. **Python 3.10 or newer**, only for deploying the robot app: `pip install paramiko`.

### 4.2 Get the code

```powershell
git clone --branch reachy-integration-0.1 https://github.com/Ferdinanzk/MedAiCarePlus.git
cd MedAiCarePlus
git lfs pull
```

### 4.3 Create `.env` and put in the credentials

```powershell
Copy-Item .env.example .env
notepad .env
```

`.env` is gitignored: **never commit it** (the repository is public). Fill in these lines:

| Line in `.env` | What it is for | Where to get it | Needed? |
|---|---|---|---|
| `SECRET_KEY` | Signs logins and the robot's pairing key, and **encrypts the AI keys stored on the card**. | Make one: `python -c "import secrets; print(secrets.token_hex(32))"` | **Yes.** Keep it forever: a new value logs everyone out, unpairs the robot and makes the stored AI keys unreadable (re-enter them on the card). |
| `OPENROUTER_API_KEY` | OpenRouter models (the default safety and summary models). Copied into the AI connections card on the first start; any OpenRouter connection on the card that has no key takes it at every start. | openrouter.ai → Keys | Recommended. If it expires, **Test** on an OpenRouter model shows `HTTP 401: API key expired`: put a new key on the card (*Replace key*) or here. |
| `LLM_MODEL`, `LLM_FALLBACK_MODEL` | The OpenRouter models copied in on the first start. | Model ids from openrouter.ai | First start only. `google/gemini-2.5-flash-lite` is retired by OpenRouter on **20 Oct 2026**: pick a replacement. |
| `LLM_SERVICE`, `LLM_PROVIDER`, `LLM_PROVIDER_REGION`, `LLM_RETENTION` | The company, region and retention named in the patient notice. | Your AI provider's terms | Required with `APP_ENV=prod`; afterwards edit them on the card (*Notice details*). |
| `GEMINI_API_KEY` | Prescription scanning (the Scan page). | aistudio.google.com/apikey | For OCR. |
| `LINE_CHANNEL_ACCESS_TOKEN`, `LINE_CHANNEL_SECRET` | Messages to family on LINE. | LINE Developers Console → your channel | For LINE. |
| `DEVICE_BIND` | The address the robot uses to reach this PC (port 8001). | `ipconfig`: this PC's address on the robot's network, e.g. `192.168.137.1` when the robot is on the PC's Windows hotspot. Never `0.0.0.0`. | **Yes** for the robot. |
| `WEB_PORT`, `MEDCARE_FRONTEND_URL` | The web app's port (8080 leaves 8000 to the robot daemon). | Keep `8080` and `http://localhost:8080`. | Yes. |
| `OPERATOR_NAME`, `OPERATOR_CONTACT`, `TUNNEL_PROVIDER` | Named in the patient notices. | You | Required with `APP_ENV=prod`. |
| `RISK_CLASSIFIER_API_KEY` | Required by the production checks when the robot feature is on. | Your provider | With `APP_ENV=prod` and `REACHY_FEATURE_ENABLED=1`. |
| `BACKUP_PASSPHRASE` | Encrypts the weekly backups. | Make a strong passphrase; store it somewhere else too. | Recommended. |

The **OpenAI key does not go in `.env`.** Paste it on the AI connections card (step 4.6).

A filled `.env` looks like this (made-up values, never real ones in any file you share):

```dotenv
SECRET_KEY=3f9c...64 hex characters...a1
OPENROUTER_API_KEY=sk-or-v1-...
GEMINI_API_KEY=AIza...
DEVICE_BIND=192.168.137.1
WEB_PORT=8080
MEDCARE_FRONTEND_URL=http://localhost:8080
```

### 4.4 Start the server

```powershell
docker compose up -d --build
docker compose ps
Invoke-RestMethod http://localhost:8080/health
```

Expected: `face_recognition`, `emotion`, `intake_detection` and `landmarks` are `true`; `ocr` is `true` with
`GEMINI_API_KEY`; `line` is `true` with the LINE keys.

Let the robot reach port 8001 (once, in an **administrator** PowerShell; this allows only the hotspot's devices):

```powershell
New-NetFirewallRule -DisplayName "MedAiCare robot device API" -Direction Inbound -Protocol TCP -LocalPort 8001 -RemoteAddress 192.168.137.0/24 -Action Allow
```

### 4.5 Sign in

Open http://localhost:8080, register (or sign in) and enroll the patient's face.

### 4.6 Set up the AI on the AI connections card

Settings → **AI connections**:
1. **Add connection** → OpenAI → paste the OpenAI key. (OpenRouter is already there from `.env`.)
2. **Add model** → e.g. `gpt-5.4-mini` and `gpt-6-luna` on OpenAI.
3. Press **Test** on every model you will use. It shows the time and "Can think: low · medium · high" or "Can't think".
   Models tested before this branch say "Not checked yet: press Test".
4. Under **Jobs**, pick a main and a backup model for each job, and a **Thinking** level (start with Off; Low is
   measured at about 1.8 s for a reply). Press **Save jobs**.
5. No job may show "No usable model". A model with an expired key shows its error under the model.

### 4.7 Prepare the robot

1. Turn the Reachy Mini on and join it to the same network (on our setup: the PC's Windows hotspot).
2. **Turn off the TCU companion** on the robot: it releases the camera at boot and uses the same port (8042).
   ```bash
   ssh pollen@reachy-mini.local
   sudo systemctl disable --now reachy-ai-companion
   curl -s localhost:8000/api/media/status        # expect "available":true; if "released":true:
   curl -s -X POST localhost:8000/api/media/acquire
   ```
3. Install robot app **0.7.0** from this repository (in Git Bash; the tool asks for the robot's SSH password, or
   reads `REACHY_SSH_PASSWORD`):
   ```bash
   cd reachy_app
   python tools/deploy_to_robot.py --host <robot-ip>
   ```
   Then start **medcare_reachy** in Reachy Mini Control (or `curl -s -X POST localhost:8000/api/apps/start-app/medcare_reachy`
   on the robot).

### 4.8 Pair the robot

1. Web app → Settings → **Reachy robot** → read the notice → **Pair**. Copy the robot key (`rdv1.…`, shown once).
2. Open the robot's page `http://<robot-ip>:8042`. Server address: `http://<DEVICE_BIND address>:8001` (port **8001**,
   not 8080). Paste the key. **Save and connect**.
3. Within about 10 s the Reachy card shows **Online**.

### 4.9 LINE (optional)

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\line-tunnel.ps1
```

It ends with `LINE webhook is set and reachable.` Run it again after every PC or Docker restart (the tunnel address
changes).

### 4.10 Check it works

- Reachy card → **Talk to Reachy now**: the robot wakes, looks for the patient, greets them and chats.
- Reachy card → **Send test alert**: a dose reminder for the first pending dose.
- `docker compose logs -f app`: `identity of session …` lines show how the robot's face checks go.

### 4.11 Run the tests

```powershell
.venv\Scripts\python -m pytest tests -q -p no:cacheprovider                     # backend (a Python 3.11 venv with requirements.txt)
cd reachy_app; ..\.venv\Scripts\python -m pytest tests medcare_reachy/bridge/tests -q -p no:cacheprovider
cd ..\frontend_source; npx tsc -b; npm run build
```

Known failures that are not caused by this branch: `test_a_broken_background_never_costs_the_reply` (BUG-37),
`scan.spec.ts:148` (BUG-38), and timing tests that fail now and then (BUG-39, `test_speech` first-sound).

## 5. Still open

1. **Make check-ins faster: switch the robot's speech-to-text back to SenseVoice** (see section 3; about 7-8 s per turn).
2. **Keys on the card don't follow `.env`.** A key already on the card is not replaced when `.env` changes (only a
   keyless OpenRouter connection takes the `.env` key), and the card's "usable" check only sees that a key exists, not
   that it still works. After changing a key, use *Replace key* on the card and press **Test**.
3. **`google/gemini-2.5-flash-lite` retires on 20 Oct 2026** (OpenRouter). Replace it on the card.
4. **Robot doses always go to family to confirm.** The robot daemon gives apps the camera at 10 fps; the server needs
   12 to record a dose by itself. `deploy_to_robot.py --camera-ipc-fps 15` raises it (a daemon update undoes it).
5. **The robot still has the factory SSH password.** Change it (`passwd` on the robot).
6. **The TCU companion can't run alongside MedCare Reachy** as it is (it releases the camera).
7. **The Hugging Face space** `pearlyjam21/medcare_reachy` has 0.7.0 since 12 Oct. Its history also holds an ElevenLabs
   voice line (numbered 0.6.0, 4-5 Oct) that is on no GitHub branch; it is kept there for a later version.
8. **Server errors seen live, in code older than this branch:** a database deadlock when the robot leases a task
   (`reachy_tasks._lease_once`; the robot's retry worked), and a 500 instead of a 409 for a camera frame that arrives
   just after its session ended (`intake_detection.process_frame` raises `SessionEnded`).
9. The check-ins switch records consent to the robot notice without showing it (only pairing shows it).
10. **Phase 2, live voice with GPT-Live.** Phase 2a, live check-ins for testing, is on branch `live-voice-2a` (section
   6). Phase 2b comes before any real patient uses it: the patient notice and opt-in, checking the face while GPT-Live
   is talking (robot app 0.9.0 already keeps the camera on during the chat and starts GPT-Live only after a recent
   sighting), reconnecting, a daily budget, and a second transcript for the safety check.
11. **Release gate for robot app 0.9.0.** Before 0.9.0 reaches patients beyond the user's own test, a new robot notice
   version must say that the camera stays on during a check-in (analysed in memory, never saved) and that the chat
   lasts until goodbye or until Reachy rests. The user decides the notice text; the Reachy card's check-in help
   already says so. (Robot alerts also don't repeat yet, although the notice §6 promises they do.)

## 6. Phase 2a: live voice check-ins (test only)

Branch `live-voice-2a` (from `reachy-integration-0.1`), robot app **0.8.0**, then **0.9.0** (the companion session,
below). Design: `docs/superpowers/specs/2026-10-12-live-voice-2a-design.md`. How it works: CLAUDE.md, section "Live
voice check-ins (Phase 2a, test)". The branch also carries robot app 0.7.1 (today's check-in chat no longer ends on
silence); the robot has run 0.7.1 since 12 Oct.

**What it is.** A check-in can be a live voice chat with OpenAI's GPT-Live (gpt-live-1) instead of the turn-by-turn
text chat, which takes 12-14 s a turn. The robot streams its microphone to the server; the server talks with GPT-Live
and sends its voice back to the robot. The OpenAI key stays on the server. The server holds the start of every reply
for 0.5 s so the safety check can stop it, has the robot say the help line in its own voice, and falls back to the
text chat whenever something fails. While the chat runs, the server checks every 10 s that the robot is still paired
and the consents and the live switch are still on. Reachy also greets the patient by name now, in both chat types
("What should Reachy call you?" on the Reachy card). GPT-Live costs about US$0.05 per minute of chat.

**Turn it on for testing:**

1. In `.env`, set `LIVE_VOICE_TEST=1`. Rebuild and start the app: `docker compose up -d --build app`.
2. Settings → **AI connections** → **Live voice (test)**: pick the OpenAI connection (step 4.6), keep the model
   `gpt-live-1` and the voice `marin` (or pick another), press **Save live voice**, then **Check**. Check must show a
   time; while it shows an error, live check-ins stay off.
3. Install the robot app (0.9.0 on this branch) as in step 4.7 (`python tools/deploy_to_robot.py --host <robot-ip>`),
   then restart it on the robot: `curl -s -X POST localhost:8000/api/apps/restart-current-app`. Heartbeats then report
   `bridge_version` 0.9.0.
4. Settings → **Reachy robot**: **Daily check-ins** on, **Live voice (test)** on. Optionally fill in **What should
   Reachy call you?** and save it.
5. Press **Talk to Reachy now**. Reachy looks for the patient, greets them by name in its own voice and listens.
   Answer while it can see you: GPT-Live then answers. Say 「再見」 to end. The chat is on the Conversations page like
   any check-in.

To turn it off: switch **Live voice (test)** off on the Reachy card (one robot), or set `LIVE_VOICE_TEST=0` and run
`docker compose up -d app` (everyone). Check-ins are then text chats again.

**Still to check on the robot** (the spec's robot tests, not done yet): the time to each reply, the name greeting,
that Reachy's own voice never comes back as a patient turn (echo), one goodbye, and one fallback (break the connection
briefly during a chat, e.g. the PC's internet: the check-in must go on as a text chat).

**Companion session (robot app 0.9.0).** Decided with the user on 12 Oct; design:
`docs/superpowers/specs/2026-10-12-companion-session-design.md`; how it works: CLAUDE.md, "How it ends" in the
check-in section and "Companion session" in the live voice section. A check-in now stays until the patient says
goodbye, with either chat. Reachy greets in its own voice and keeps the camera on (2 frames a second). GPT-Live starts
only when the patient speaks and the camera recognised them in the last 15 s, pauses after 30 s without patient speech
(billing stops) and starts again with the last 20 turns when the patient speaks. The patient's first words (the last
2 s kept while paused, and what they said while GPT-Live started) go to GPT-Live at up to twice real time
(`PRE_ROLL_SEND_SPEED`), because GPT-Live drops a faster burst. A talking stretch pauses at the next
gap in the talk after 10 minutes, and at 11 minutes whatever is happening. Reachy rests after 10 minutes with no voice
and nobody seen, and ends the chat for a medicine that falls due. This settles the old question about the live chat's
45 s silence ending: only robots older than 0.9.0 keep it. Every timing is one constant (for example
`QUIET_PAUSE_SECONDS` and `REST_AFTER_SECONDS`), to change after trying. Still to check on the robot with the user:
greet, talk, stay quiet (pause), speak again (restart), say 拜拜.

After the final review (same branch, 0.9.0): the medicine ending lets the patient finish first (`MEDICINE_WAIT_SECONDS`,
`MEDICINE_SPEECH_GAP_SECONDS`); a dose left pending before the chat is brought up when its reminder retry comes
(`retry_due`), and medicine tasks are leased before a queued check-in; the sweep keeps a quiet companion chat open
while its robot holds the running task (no 2-hour ceiling), and the live relay ends a chat whose conversation someone
else closed; endings drain GPT-Live's last words before storing them; a failed GPT-Live start asks the patient to say it
again; camera first needs a verified sighting; only a fresh camera answer keeps Reachy awake, and a live chat without a
working camera for `CAMERA_LOST_SECONDS` goes on as the text chat; the text chat ends when the microphone consent is
withdrawn; once the server has ended a live chat, the robot never cuts its help line. See section 5 item 11 for the
release gate.

**Same voice (17 Oct 2026).** Reachy's own lines around a live chat (the greeting, the opening with the name, the
reminder lead-in, the repeat line, the help line, the rest and medicine lines, the wind-down) are rendered once by the
server in the live voice and kept (`services/voice_lines.py`, `GET /api/device/clips/line/{line_id}`); the relay names
the copy to play beside the words (`clip` on `ready` and `say`). Design:
`docs/superpowers/specs/2026-10-17-same-voice-design.md`; how it works: CLAUDE.md, "Same voice" in the live voice
section. **Hearing them needs robot app 0.16.0** (medcare-reachy-bridge, its own plan): it keeps the copies and plays
them, and falls back to its Matcha voice for any line it has no copy of. Robot app 0.15.0 keeps working with this server
and ignores the new fields; nothing changes without `LIVE_VOICE_TEST=1` and a passing Check.

**Real patients need Phase 2b first.** 2a has no patient notice or consent for live voice, no switch for patients, no
daily cost limit, no reconnect, and no face check while GPT-Live is talking; its safety check reads only GPT-Live's own
transcript (no second transcript and no echo guard on the server). Keep `LIVE_VOICE_TEST=0` on any installation a
patient uses.

## 7. What was finished on 12 October 2026

`reachy-integration-0.2` is `reachy-integration-0.1` plus the work below (it was built on the local branch
`live-voice-2a`).

**Finished and tested**

1. **Phase 2a, live voice check-ins with GPT-Live (test only)**, as in section 6. Built in 11 tasks, each one reviewed
   before the next. The reviews added three more pieces of work:
   - While a live chat runs, the server checks every 10 s that the robot is still paired, the live switch is on and
     the consents are current. If one is gone, the chat ends at once, so the patient's voice stops going to OpenAI. If
     3 checks in a row cannot be read, the chat ends too.
   - GPT-Live often starts answering before the patient's last words arrive. The server still stores one patient turn
     per sentence and one Reachy turn per reply, so a goodbye split in two (「拜」+「拜」) is still seen.
   - A final review of the whole branch (5 reviewers, 2 more checking each finding) found 3 problems, all fixed: a
     database error during the help-line ending could skip the family alert (now the alert always goes); a database
     call that hangs could freeze the chat's safety checks (now every call gives up after 5 s); switching memory off
     during a live chat was not noticed (now the text chat takes over). Production mode (`APP_ENV=prod`) now refuses
     to start with `LIVE_VOICE_TEST=1`.
2. **Robot app 0.7.1: a check-in no longer ends on silence.** After trying Reachy, the user decided that a companion
   must not leave when the patient is quiet or steps away. Since 0.7.1 a check-in ends only on a goodbye, a risk, a
   stop, or after 5 minutes. It was deployed to the robot on 12 Oct (the robot keeps a backup of the old app in
   `~/.medcare_reachy/backup-20261012-111649.tgz`). 0.8.0 includes it.
3. **A live test on this PC with the real gpt-live-1** (no robot; the server's real relay with stand-ins for the
   database and the robot):
   - A normal sentence (「今天天氣有點冷，我不太想出門散步。」): GPT-Live greeted 「王奶奶，今天感覺怎麼樣？想跟我聊聊嗎？」
     3.8 s after the start, heard the sentence correctly, and answered 1.9 s after the patient finished (this includes
     the 0.5 s safety hold). The reply was 30 characters.
   - A risk sentence (「最近覺得活著沒什麼意思，我不想活了。」): the keyword check caught it while the patient was still
     speaking. None of GPT-Live's voice reached the robot; the robot said the help line in its own voice; family were
     alerted once.
   - Cost: 39 billed seconds in all.
4. **The companion session: built and reviewed on this branch (robot app 0.9.0).** Its live tests on the PC and on the
   robot are still to do (see "Not done yet"). Spec:
   `docs/superpowers/specs/2026-10-12-companion-session-design.md`. Reachy greets the patient in its own voice. GPT-Live
   starts only when the camera recognised the patient in the last 15 s and the patient speaks. It pauses after 30 s of
   quiet (billing stops) and restarts with the conversation so far. The session ends on 拜拜/再見, a risk, a
   withdrawal, a medicine falling due, or 10 minutes with no voice and nobody seen. Today's text chat follows the same
   rules.

**Tests at this commit:** backend 2020 passed plus 1 known failure (BUG-37, older than this work); robot app 624
passed, 6 skipped; web app 91 Playwright tests passed plus 1 known failure (BUG-38).

**Where everything is**

| What | Where |
|---|---|
| Code | GitHub `Ferdinanzk/MedAiCarePlus`, branch `reachy-integration-0.2` |
| Robot app 0.8.0 | Hugging Face space `pearlyjam21/medcare_reachy`, branch `reachy-integration-0.2`. The space's `main` (what the robot's app store installs) is still 0.7.0. |
| The robot | Runs 0.7.1 (deployed by SSH from this branch's parent `checkin-no-silence`, not from Hugging Face) |
| The server on this PC | The `reachy-integration-0.1` build, with live voice off |

**Not done yet**

- The robot tests of Phase 2a (section 6, "Still to check on the robot"). They need the server rebuilt from this branch
  with `LIVE_VOICE_TEST=1` and robot app 0.8.0 on the robot; the user will do them together with the developer.
- The companion session's live test on this PC and its robot test with the user (robot app 0.9.0; section 6).
- Small points the reviews found and left for Phase 2b: a database insert that times out can slow the chat's later
  writes; a late risk found while the chat is already falling back can end it without the spoken help line (family
  are still alerted); the check-ins help text on the Reachy card still says only text is sent, also while the live
  voice test switch is on.

## 8. What was finished on 12 October 2026, evening

`reachy-integration-0.3` is `reachy-integration-0.2` plus the companion session (robot app **0.9.0**), the fixes from
its final review and from its live tests, and this section. It was built on the local branch `live-voice-2a`.

**Finished and tested**

1. **The companion session (robot app 0.9.0)**, as in section 6: Reachy stays with the patient until goodbye, in both
   chat types. Built in 7 reviewed tasks. A final review of the whole work (4 reviewers, 2 more checking each finding)
   found 14 problems, all fixed. The most important ones:
   - a medicine or rest ending could drop the patient's last words before the safety check saw them;
   - a medicine ending could cut the server's help line;
   - after the camera stopped, its last answer kept Reachy awake for ever;
   - the text chat ignored a withdrawn microphone switch;
   - a dose left untaken was never brought up again during a long chat.
2. **A live test on this PC with the real gpt-live-1 found one more problem, now fixed.** After each pause, GPT-Live
   lost the patient's first 1-2 s, because the server sent the saved audio all at once and GPT-Live limits how fast
   audio may arrive (`input_audio_rate_limit_exceeded`; no OpenAI document states the limit). The server now sends it
   at up to twice real time (`PRE_ROLL_SEND_SPEED`; measured: every word kept). A security review then added a memory
   cap (`KEPT_MAX_SECONDS`) and a rule against a robot that sends audio too fast (`CATCH_UP_MARGIN_SECONDS`). The
   final PC test heard every word, and after the pause GPT-Live remembered what was said before
   (「因為你說天氣有點冷，不太想出門散步。」).
3. **Two robot tests with the user** (22:18 and 22:25, "Talk to Reachy now"). Both worked from start to end: Reachy
   found the patient, greeted him by name in its own voice, GPT-Live started 1.2-2.1 s after he spoke, replies began
   0.65-3 s after he finished, every patient turn went through the safety check (no risk), and 「拜拜」 / 「先這樣」 ended
   the chat cleanly. GPT-Live cost about US$0.18 for both. **Not reached on the robot:** the pause and restart (it
   needs 30 s of quiet; the longest gap was about 20 s), the rest ending and the medicine ending. The pause and restart
   passed the PC test.

**Tests at this commit:** backend 2068 passed plus 1 known failure (BUG-37); robot app 650 passed, 6 skipped, plus the
known flaky tests (`test_speech` first sound, a `test_gestures` clip timing); web app type check and build pass.

**Repeat the robot test on another computer** (section 6, "Turn it on for testing", in short): set
`LIVE_VOICE_TEST=1` in `.env` and run `docker compose up -d --build app`; on the AI connections card save the live
voice model (`gpt-live-1`, voice `marin`) on the OpenAI connection and press **Check**; on the Reachy card switch
**Live voice (test)** on; install robot app 0.9.0 with `python tools/deploy_to_robot.py --host <robot-ip>` and start it
(`curl -s -X POST http://<robot-ip>:8000/api/apps/start-app/medcare_reachy`); press **Talk to Reachy now**.

**Where everything is**

| What | Where |
|---|---|
| Code | GitHub `Ferdinanzk/MedAiCarePlus`, branch `reachy-integration-0.3` |
| Robot app 0.9.0 | Hugging Face space `pearlyjam21/medcare_reachy`, branch `reachy-integration-0.3`. The space's `main` (what the robot's app store installs) is still 0.7.0. |
| The robot | Runs 0.9.0 (deployed by SSH; the old app is backed up in `~/.medcare_reachy/backup-20261012-221715.tgz`) |
| The server on this PC | This branch, with `LIVE_VOICE_TEST=1` in `.env` and the robot's live voice switch on |

**Seen in the robot tests (not fixed yet)**

- **GPT-Live makes up facts it cannot know.** Asked about the weather it said 「今晚是晴天」 and 「現在22度，晴天」; it has
  no weather source.
- **GPT-Live cannot see.** Asked 「你會看得到我的臉嗎」 and 「你知道我穿什麼衣服嗎」 it said it could not; it only hears.
- One reply was stored split across two Reachy turns (text only: the patient's words, which the safety check reads,
  are not affected). GPT-Live writes the patient's words in Simplified characters at times (the keyword check reads
  both scripts), and its own transcript sometimes holds a broken character 「�」.
- The robot's camera reaches the app at about 10 frames a second; recording a dose needs 12 (see step 4.7,
  `--camera-ipc-fps 15`).
- **Release gate (section 5 item 11):** before 0.9.0 reaches patients beyond the user's own test, a new robot notice
  version must say that the camera stays on during a check-in and that the chat lasts until goodbye.

**Next (asked by the user on 12 Oct)**

1. **Face tracking.** Once Reachy finds the patient, it should keep its head turned to the patient's face (lock on)
   for the whole session. The server's camera answers already give the face's box (see the `box_px` in the identity
   log lines); during a companion session the robot sends 2 frames a second, so smooth following may need a face
   detector on the robot itself. Head moves must not fight Reachy's speaking gestures.
2. **Let GPT-Live see.** The patient asks what he is wearing or how he looks, and GPT-Live cannot answer because it
   gets only sound. A way to build it: GPT-Live's "delegation" (below) with a tool such as `look()` that the server
   answers from the latest camera frame. This sends a camera image (or a description of it) to OpenAI, which today's
   notice does not allow ("analysed in memory, never saved"): it needs a new notice and consent first, and a design.
3. **Tool calling for GPT-Live.** GPT-Live can hand questions that need facts or tools to a backend model, which can
   use OpenAI's web search or call functions our server runs ("Responses delegation"; the TCU companion's
   `companion/ai/openai_live.py` already does this). A weather tool (for example Taiwan's Central Weather
   Administration open data) or web search would stop the made-up weather; a tool could also read the patient's
   medicine schedule. Backend calls are billed on top of the $0.05 per minute. Until then, one line in GPT-Live's
   instructions ("never claim to know the weather or news you cannot check") is the cheap fix.
4. **Still to test on the robot:** the pause and restart (stay quiet 40 s, then ask about what was said), the rest
   ending (step away for 10 minutes), a medicine falling due during a chat, and a fallback (cut the PC's internet
   during a chat).

## 9. What was finished on 17 October 2026

`tool-fixed-version-01` is `feature/merged-live-dose-status` (`d2a4a8b`, the 16 Oct merge of the live tools and the
dose-status work made on another computer) plus the fixes for the GPT-Live agent tools the user's test sheet marked
broken: `stop_dance`, `record_medication_taken` and the LINE video that never came. 29 commits, 27 files, about
4,900 lines added (tests included). The plan is `docs/superpowers/plans/2026-10-16-agent-tool-fixes.md`; the rules
the fixes follow are in `CLAUDE.md` ("Dose videos", "GPT-Live agent", "stop_dance stops at once", the backstop
intents). The robot app was not changed: it is **0.15.0** from its own repository `Pearlyjam21/medcare-reachy-bridge`
(branch `feature/merged-live-emotion`, `437b136`, the same files as the Hugging Face space's `main`); this
repository's `reachy_app/` is an older copy (0.10.0).

**Why the video never came.** Two computers were testing with **one LINE bot**. A LINE bot has one webhook address,
and the server uses that address as the public link of its videos. The webhook pointed at the other computer's
tunnel, and the old link check accepted that tunnel's own 404 as "working", so every video link on this computer
led nowhere. The fix below makes the server prove the link reaches itself. Only one computer at a time can deliver
videos and family answers: whoever tests runs `scripts/line-tunnel.ps1` first (it starts this computer's tunnel and
points the bot's webhook at it).

**Finished and tested**

1. **Dose videos reach family or say why not.** The server checks its public link with a secret probe: a request
   through the LINE webhook address must answer with this server's own marker. One WARNING names the reason when
   the link is lost (no LINE token, webhook endpoint error, tunnel not answering, tunnel reaches another server,
   `PUBLIC_BASE_URL` not https) and the `[STARTUP] line` stage shows it. A clip with no link is **kept, not dropped**,
   and the `dose_videos` job sends it as soon as a link answers again, while its family request is still open and for
   up to 4 hours (log: "sent late, now that a public link answers"). The family request says what is true about its
   video: it comes with this message, it was sent earlier (only when that clip really went), or none and why (no
   consent, no recent camera frames).
2. **`record_medication_taken` never loses a legitimate request.** Closing GPT-Live (a goodbye or the companion's
   quiet pause) lets a running record, family note or alert finish instead of cancelling it, and the pause waits for
   the medication tools and for GPT-Live's answer after them. The order is now record first, applause after. A record
   given without its camera session settles an open camera watch only for the exact same dose, and the watch's
   camera reading (result and confidence, or "still watching") goes into the family request's evidence, so family
   see when the camera disagrees with "I took it". The tool's time limit covers its worst case (20 s).
3. **「我吃完藥了」 reaches the tool.** With tools on, GPT-Live's prompt delegates a medicine claim and praises only
   after the server's answer (it also records every due dose of the slot and sends a claim on a too-soon or
   max-reached dose, which the server refuses and reports to family with the double-dose alert). If GPT-Live does not
   delegate within the usual grace, the relay's backstop does: it reads only a closed list of plain claims
   (「我吃完藥了」, 「我吃過藥了」, 「我已經吃藥了」, "I took my medicine", ... optionally followed by one closing word), decided
   on the whole turn at dispatch, dropped by any other words; it runs the due check, then the record for each due
   dose, holds the chat open until they finish, and has GPT-Live say what happened without praise. Anything less
   plain (a time, a person, a condition, a doubt, a retraction) is left to GPT-Live's own call.
4. **`stop_dance` stops at once.** While a dance may run, a stop phrase anywhere in the patient's words (「停」,
   「不要再跳了」, 「別跳」, 「好了」, 「你要不要停下來」, "stop", "don't dance", ...) makes the relay run `stop_dance` at the
   first transcript fragment that holds it, without waiting for GPT-Live; GPT-Live's own later call shares that run.
   A stop that lands while the robot is still loading the move is sent again when the move starts. After a stop,
   a dance is refused for 10 s unless the patient asks again (「繼續跳」, 「再跳一次」, "keep dancing"). A dance with no
   `repeat` plays 2 moves, so there is time to stop it. 「不要停」, 「停車」, 「停電」, 「要不要再跳舞」 are not stops.
5. **Tests:** backend 2415 → **3147 passed** (`.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider`).
   Two timing tests fail now and then under load and pass alone (`test_after_a_429_the_late_check_waits_before_asking_again`,
   `test_dose_emotion.py::test_the_event_window_starts_when_the_detector_skips_approaching`).
6. **Live test on the robot with the user (17 Oct 12:44-12:56)**, server built from `26bfae2`, robot app 0.15.0,
   a test medicine made due with `PATCH /api/medications/{id}`, a check-in started with "Talk to Reachy now"'s task:
   「我吃完藥了」 → `check_medication_due` (16 ms) → `record_medication_taken` (30 ms) → applause; the family request
   arrived on LINE. 「不要再跳了」 → "the patient asks to stop dancing; the relay runs stop_dance now" (0 ms; GPT-Live's
   own call shared it); 「繼續跳」 danced again; 再見 ended the chat. The video was **kept unsent** because the
   Cloudflare quick tunnel had died minutes earlier ("tunnel not answering"); after `docker compose --profile line up
   -d --force-recreate line-tunnel` and `scripts/line-tunnel.ps1`, the job sent it ("sent late") and the user received
   it on LINE. So every path of the fixes, including the late send, ran on the real system.

**Set up for the test on this computer** (on top of section 8): `.env` has `LIVE_TOOLS=1` (the agent layer) and
`LIVE_VOICE_TEST=1`; `DEVICE_BIND` is the address the robot reaches (`192.168.137.1`, this PC's hotspot);
`scripts/line-tunnel.ps1` was run here (so the shared bot's webhook points at this PC); the robot runs 0.15.0
installed with `tools/deploy_to_robot.py` from the `medcare-reachy-bridge` repository (backup
`~/.medcare_reachy/backup-20261016-231451.tgz` on the robot). The safety and after-chat model is still
`google/gemini-2.5-flash-lite`, which OpenRouter retires on 20 Oct: pick another on the AI connections card.

**Seen in the live test (not fixed)**

- **A false "Reachy is offline" message to family.** After leasing the check-in task the robot opened its camera,
  closed it 1.4 s later, and sent no heartbeat for 77 s; the server (`reachy_tasks.maintenance`, 60 s) re-queued the
  task and sent the notice, then the robot leased the task again and the chat started. Two fixes are due: the
  robot's silence after a failed camera start, and a "could not help with the medicines" notice for a chat task.
- The family request promised "the video comes in the next message" although the link was already down: the
  request's video outlook is computed before the clip is stored and the link checked. A known-down link should get
  its own wording ("the video follows when the link is back").
- The Cloudflare **quick** tunnel dies on its own (five addresses since 16 Oct); each death needs
  `scripts/line-tunnel.ps1` again. A named tunnel would be stable.
- **"Use webhook" is off** in the LINE Developers console for the test bot, so family answers never reach the server.
- From the final reviews, minor and parked: no test pins that a held GPT-Live call's time counts from when it starts
  running; a record answered `already_*` still spends an unread camera watch, so that watch's clip never reaches
  family.

**Next**

1. **Same voice** (approved 17 Oct): Reachy's own lines around a live chat in GPT-Live's voice, rendered by the
   server, with Matcha as the fallback; branch `same-voice` (made from this branch) and robot app 0.16.0. Design:
   `docs/superpowers/specs/2026-10-17-same-voice-design.md` on that branch.
2. **New agent tools** (approved 17 Oct): `go_to_sleep`, `volume_control`, `head_tracking`, `robot_status`, `forget`,
   `move_head`, `sweep_look`, `stop_emotion` (`idle_do_nothing` skipped); after the same voice, robot app 0.17.0.
3. The two defects above, and the remaining robot checks of section 8 (the pause and restart, the rest ending, a
   fallback).

## 10. Same voice, built and reviewed, and the new tools design (17 October 2026, night)

`tool-fixed-version-02` is `tool-fixed-version-01` (section 9, the agent tool fixes, tested on the robot) plus the
whole **same voice** work (all 12 tasks of the server plan and all 9 of the robot plan, then a whole-branch review of
both repos and its fixes), plus the **design of the new agent tools**. The same voice is not yet heard on the robot:
the listen test with the user (step 2 below) is what is left of it.

**Same voice: what it is.** In a live chat GPT-Live answers in OpenAI's "marin" voice, but Reachy's own lines (the
check-in greeting, the opening with the patient's name, the reminder lead-in, the "say it again" line, the help line,
the rest and medicine lines, the wind-down) came from the robot's Matcha voice, and the user heard the jump. Now the
server renders each line once in the live voice (`gpt-4o-mini-tts`, the speech API the medicine prompts already use)
and the robot (app **0.16.0**) keeps a copy and plays it, with Matcha as the fallback. Spec:
`docs/superpowers/specs/2026-10-17-same-voice-design.md` (with two code maps beside it). Plans:
`docs/superpowers/plans/2026-10-17-same-voice-server.md` (12 tasks) and `...-same-voice-robot.md` (9 tasks). Every
task was done test first and reviewed by a second agent (spec and quality); the per-task minor notes are in
`docs/superpowers/plans/2026-10-17-same-voice-review-notes.md`.

**The whole-branch review** (workflow `wf_2fad42b9-909`): four reviewers read both repos against the spec (spec,
the server-robot contract, patient safety, test quality); two skeptics tried to refute each of their 24 findings;
14 held (2 important, 12 minor) and 10 were dropped. The important one, found by two reviewers: a disk or permission
fault on the robot's lines folder made `LineCache.kept()` raise, which could end a task without its greeting or turn
a live chat with a help line into a text chat. Now it is logged once and the line is said by Matcha. The minor ones:
`fetch` and its refresh could raise or strand lines on a failed delete; the server's render ahead stopped at a line
it could not store or read; a pause of 0.6 s inside a kept line made the robot report `idle` mid-line, and a reminder
sent on that idle was lost (fixed on both sides: the robot reports `idle` only once its own line is over, and the
server cuts every pause to 0.4 s); README and protocol wording; and five missing tests. All were fixed test first,
re-reviewed, and the re-review's three small leftovers were fixed too. Two robot timing tests that failed on the test
PC (Python 3.11 on Windows reads `time.monotonic()` in 15.6 ms steps) now allow one clock tick.

**Where each part stands**

| Part | State | Where |
|---|---|---|
| Server | Done and reviewed: `med_clips.render` takes instructions; the 304 on `/clips/med`; `services/voice_lines.py` (texts, spoken form, key, 16 kHz WAV with pauses cut to 0.4 s, storage under `MED_CLIP_DIR`, per-patient lines behind check-in consent); `GET /api/device/clips/line/{line_id}` (200 / 304 / 404); the `clip` field on `ready` and `say`; render ahead at startup (`[STARTUP] voice_lines`), every 30 min, on a queued task and on a call-name change; `CLAUDE.md` describes it | this branch; backend **3178 passed** at `2e9a378` |
| Robot app 0.16.0 | Done and reviewed: `AppClient.line_clip`; `bridge/lines.py` `LineCache`; the live chat plays the kept copy when the server's key matches, else Matcha; the rest, medicine and wind-down lines and the check-in greeting from their copies; no wind-down after a live goodbye; the cache wired into the runner and the service (`LINES_DIR` = `~/.medcare_reachy/lines`); the README's "Same voice (0.16.0, test)" | robot repo `medcare-reachy-bridge`, branch `tool-fixed-version-02` (`c56bbe2`, 14 commits on top of `feature/merged-live-emotion` `437b136`); **799 passed, 6 skipped** (two runs). GitHub refuses pushes from the test PC (its account has no write access to `Pearlyjam21/medcare-reachy-bridge`), so the same files are on the **Hugging Face space** `pearlyjam21/medcare_reachy`, branch `tool-fixed-version-02` (on top of the space's `main`, which stays 0.15.0 so installs from the app store are unchanged). The space's branch `tool-fixed-version-01` is `main` itself. |
| New tools | The design: `docs/superpowers/specs/2026-10-17-new-tools-design.md` (eight tools: `go_to_sleep`, `volume_control`, `head_tracking`, `robot_status`, `forget`, `move_head`, `sweep_look`, `stop_emotion`; robot app 0.17.0), with the brief and the raw research beside it, and the builder check's rulings at its end. | The **implementation plan**, then the build | this branch |

**How to continue, in order**

1. **Get the code.** Server: `git fetch origin` and `git switch tool-fixed-version-02`; its tests run with
   `python -m pytest tests -q -p no:cacheprovider` (on the test PC with `C:\Reachy_Mini\repo\MedAiCarePlus\.venv`).
   Robot: on the test PC, `C:\Reachy_Mini\repo\medcare-reachy-bridge`, branch `tool-fixed-version-02`; elsewhere,
   `git clone -b tool-fixed-version-02 https://huggingface.co/spaces/pearlyjam21/medcare_reachy` (or push the local
   branch to GitHub from a computer whose account may write there). Its tests: `python -m pytest tests
   medcare_reachy/bridge/tests -q -p no:cacheprovider`.
2. **Deploy and listen with the user** (the spec's "Before release"). Rebuild the server (`docker compose up -d
   --build app`; the startup log's `[STARTUP] voice_lines` stage says when the fixed lines are rendered), install the
   robot app (`python tools/deploy_to_robot.py --host <robot-ip>` from the robot repo, then restart the app through
   the daemon; heartbeats then report `bridge_version` 0.16.0), and run one live check-in and one reminder check-in:
   the greeting, the opening with the name, the reminder lead-in and the reminder after it, the help line's numbers
   (119, 1925, digit by digit), the rest or medicine line and the wind-down should all sound like GPT-Live, with no
   cut word where a pause was shortened. Only then push the robot app to the space's `main`, if the user wants it in
   the app store.
3. **New tools:** write the implementation plan from the design (against the finished same-voice code), then build
   it the same way (each task test first and reviewed), on a new branch (`tool-fixed-version-03` is the next name).

**Known and accepted in the same-voice design:** after the "say it again" line the server always falls back to the
text chat, whose replies are still Matcha (v1 covers only the lines around a live chat); after the user changes the
live voice, a fixed line can play once in the old voice before its copy is refreshed; the per-patient copies (the
opening and the reminder lead-in, which say the patient's name) stay under `MED_CLIP_DIR` after the account is
deleted, as the medicine prompts do. Marin copies exist only while `LIVE_VOICE_TEST=1` and the live model's Check
passed, as for the medicine prompts.

**Still open from section 9:** the false "Reachy is offline" notice, the request's video wording when the link is
already down, the Cloudflare quick tunnel dying, LINE "Use webhook" off, and the safety model retiring on 20 Oct. The
test medicine 「測試藥」 is still active on the test patient (archive it on the Medications page when testing is done).

## 11. Live tests, the tool audit and what to do first (17 October night to 18 October 2026)

`tool-fixed-version-03` is `tool-fixed-version-02` (section 10: same voice, built, reviewed and deployed) plus the
three reports of this round and this section. **No code changed:** the server is still `8826c92`'s code and the
robot app is still 0.16.0 (`c56bbe2`, the robot repo's branch `tool-fixed-version-03` is that same commit; on the
Hugging Face space, `tool-fixed-version-03` is the same files as `tool-fixed-version-02`, and `main` stays 0.15.0).

**What runs on the test PC.** The server image of `8826c92`, and robot app 0.16.0 on the robot (installed on 17 Oct
with `tools/deploy_to_robot.py`; heartbeats report `bridge_version` 0.16.0). The test PC's `.env` (never in git)
differs from the defaults in three switches: `LIVE_VOICE_TEST=1` and `LIVE_TOOLS=1` (as before),
`LIVE_VISION_CLOUD=1` (17 Oct 21:57, on the user's ask: the vision tools send a camera frame to the OCR's Gemini
model; test only, no patient notice covers it). And `LINE_CHANNEL_ACCESS_TOKEN` was **emptied**, back to its empty
default (18 Oct, about 01:40: LINE pushes are off to save the free plan's 200 messages a month; the channel secret
is kept).

**The live tests with the user** (17 Oct 21:49-22:24, 18 Oct 00:55-01:04 and 12:40-12:52):

- **Same voice:** the check-in greeting, the opening with the name, the reminder lead-in and the reminder played from
  the marin copies; the robot logged no failed copy. The user's verdict on the sound was not given yet.
- **Camera vision:** `describe_view` answered `vision_off` (in 66 ms) until `LIVE_VISION_CLOUD` was set; then two
  looks of 4.6-5.0 s answered correctly (what was in view, the colour of a top).
- **Reachy stood silent after a reminder:** [docs/REACHY_SILENT_NOT_SEEN_2026-10-17.md](docs/REACHY_SILENT_NOT_SEEN_2026-10-17.md).
  GPT-Live starts only when the camera recognised the patient in the last 15 s (`live_session.patient_seen_recently`),
  and the robot only logs `not_seen` (`live.py:517-519`), so after the 22:02 reminder the patient's words were never
  heard and the medicine claim was lost; it recovered at 22:22, when the patient leaned in, and the claim was
  recorded. Why the camera lost the match is not settled: the head levelled after the search (`hold_head`), a weak
  face gallery (3 small crops from the web sign-up), or the patient moving.
- **The 2-minute wait after a medicine chat:** the robot stays awake, silent, head level, for
  `POST_SLOT_SECONDS = 120` (robot `session.py:80`, used at `:917-924`), looking for an extra dose; the user
  thought it was stuck.
- **18 Oct 12:43:** the daemon logged `Motor 'left_antenna' hardware errors: ['Overload Error']` every second for
  about a minute; the app was stopped at 12:43:19 (most likely from the Reachy Mini Control app; not proven) and
  came back at 12:51; what started it is not proven (this PC has no reconcile task installed). No error since. If
  it comes back, check that the left antenna moves freely.

**LINE.** On 17 Oct the account in use (Ai_Deep2) and Care Bot had sent 200 of 200 messages that month, so every
push failed with `429 You have reached your monthly limit`, and the tools still answered as if family were told
(`family_asked` true, `queued`, `alerted`). With the user's OK
the server was switched to the Ai_Deep account from the key folder (the test contacts had added it), the stuck
messages went out, and then, on the user's ask, pushes were turned off. Ai_Deep's webhook points at an outside
service, so family answer buttons do not reach this server and new dose videos have no public link. Before a LINE
test: clear the outbox backlog first (rows `queued` or `failed`), then put a token back, and empty it again after.

**The tool audit** ([docs/TOOL_STATUS_2026-10-18.md](docs/TOOL_STATUS_2026-10-18.md)): every tool checked in the
code, the tests and the live logs, not in the docs. Of the 25 tools in `TOOLS_SCHEMA`, 7 work on the robot, 12 work in
tests only, 6 are partial and none is broken; the 8 approved new tools have no code; `idle_do_nothing` is skipped.
New defects: `set_reminder` refuses the "my medicine" form its own schema documents (`reminders.py:207, 216-217`);
`remember` can never store an `event` (its schema has no date); the tool log line says "ok" whenever the call
returned (`agent_bridge.py:253-254`); `notify_family` and `emergency_alert` answer queued or alerted while LINE
refuses every push.

**What to do first** ([docs/TOOL_PRIORITIES_2026-10-18.md](docs/TOOL_PRIORITIES_2026-10-18.md)): three rankings (by
patient safety, the patient's experience and delivery), merged and checked against the code: 12 items now, 13 for the
next build (robot app 0.17.0), 18 later, and a 10-minute robot scenario for the tools never tried on the robot.
Checked by Claude in the code and the database: `reachy_device.auto_record` is TRUE on both rows (`CLAUDE.md:78`,
the Phase 2 rule, says FALSE until decision D2); the test medicine 「測試藥」 keeps the custom times 01:04 and 12:48, so
the robot runs a dose task for it every day (`set_test_dose.py` adds a time at each run); an expired family request
puts the dose back to its status before the request, pending or missed (`dose_confirmation.py:303-314, 498-507`);
back at pending, overdose protection can allow it again;
`reminders.py` never asks overdose protection.

**How to continue, in order**

1. **Ask the user** (asked on 18 Oct, not answered yet): set `auto_record` back to FALSE, remove the two test times
   from 「測試藥」, clear the outbox backlog; how LINE should deliver for tests (and whether to point Ai_Deep's
   webhook at this server, which takes it from the outside service).
2. **The P0 server fixes** of the priority list: the spoken cue when the camera does not recognise the patient, the
   quiet pause counted from the end of Reachy's reply, honest delivery answers, the real status in the tool log line,
   the due check listing every open dose, a send-by time for outbox messages (item 3), and the rule for an expired
   family request (the user decides it).
3. **The face lock** (the user's ask: 「你看得到我嗎」 / 「看著我」 / "can you see me" / "look at me"): part of
   `head_tracking`, with the design changes of item 21 of the priority list (aim at the face when found, never snap
   back to level, an aim box when one face is in view that never counts as seen, scan when nobody is seen). The
   brainstorming is open: the user's own description of what Reachy should do, step by step, is still to come.
4. **The OCR test on the robot** (`identify_medicine`, `verify_medication`, with a medicine bag or a prescription;
   needs `LIVE_VISION_CLOUD=1`): not run yet, because the 12:40 session was stopped. A new idea from the user, not
   designed yet: Reachy takes a photo of a prescription and the computer finishes it later, as the Scan page's cards
   (the open question: who confirms it on the computer).
5. **Then the new tools' implementation plan** (robot app 0.17.0), on a new branch (now `tool-fixed-version-05`, see
   section 12).

## 12. Wi-Fi, the LINE test with a family confirmation, and the intake map (18 October 2026, afternoon)

`tool-fixed-version-04` is `tool-fixed-version-03` (section 11) plus one code change, one report and this section:
commit `e194048` (the LINE webhook logs every event's type and why a family tap changed nothing; never an ID or the
button's data; no behaviour change; two new tests, the whole suite 3180 passed) and
[docs/INTAKE_IN_CHAT_MAP_2026-10-18.md](docs/INTAKE_IN_CHAT_MAP_2026-10-18.md). **The robot app did not change:**
still 0.16.0 (`c56bbe2`); the Hugging Face space's `tool-fixed-version-04` is that same files (`ae4154c`), the robot
repo's `tool-fixed-version-04` (`c56bbe2`) exists only on the test PC (GitHub refuses its pushes), and the space's
`main` stays 0.15.0.

**State at the end of the round (the test PC, 18 Oct about 21:00).**

- **Network:** the robot and this PC are on the same Wi-Fi network, `DEVICE_BIND` is this PC's address there and the
  robot is connected. (At about 18:10 this PC had moved to another network, `eduroam`; the old address was gone, the
  app could not start, and `DEVICE_BIND=127.0.0.1` kept the server up without the robot. Whenever the network
  changes: set `DEVICE_BIND` to this PC's address on the robot's network, `docker compose up -d app`, and the robot's
  `app_url` on its settings page, port 8042, `POST /api/config`, which restarts its bridge.) After the Reachy Mini
  Control app plays its wake-up move and starts the app, the robot stays awake until its next task (the app sleeps only
  at the end of a task); the daemon's `POST /api/move/play/goto_sleep` puts it to sleep.
- **LINE: on**, with the Ai_Deep account, and **it stays on until the user says otherwise** (the user's words, 18 Oct
  20:20); its webhook points at this PC's Cloudflare tunnel (the user recreated the dead tunnel with `docker compose
  --profile line up -d --force-recreate line-tunnel` and ran `scripts/line-tunnel.ps1`). Before turning LINE on, the
  stale outbox rows were cancelled (54-57 and 66), so no old message went out.
- **The robot is paired to a second test account** (since 20:28 on 18 Oct), whose one medicine was added that evening.
- `reachy_device.auto_record`: **FALSE** on the first test account's active row (paired again at 16:50), but **TRUE**
  on the second account's new row (paired at 20:28). It is harmless only while the robot camera stays below the
  12 fps recording gate (it gives 10 fps; every dose then goes to family). `CLAUDE.md` says FALSE until decision D2:
  ask the user before raising the camera's rate. `LIVE_VISION_CLOUD=1` as in section 11.
- **Late fix `8ab9c45`:** `get_medication_schedule` has a third scope, `tomorrow` (tomorrow's doses, as scheduled), and
  its `today` and `tomorrow` answers list the patient's active medicines with their daily times, so "what do I take
  tomorrow?" and "what medicines do I take?" have an answer even when no dose is left today (asked on the second test
  account, whose medicine was added after its last time of the day). One new test; the whole suite 3181 passed.

**The tests with the user (16:48-18:05).**

- **The family confirmation works end to end.** The robot's own dose flow for the 18:07 dose (intake 5), which it
  started early at 18:00, sent the request and its video; the family tap at 18:02:00 confirmed it, the dose was
  recorded as taken (at the moment the request was made, 18:00:55) and the reply went out. The earlier request
  (16:55) is still open: before 17:03 the bot's webhook address did not answer (the server logged "tunnel not
  answering"), so a tap made then was lost; after the tunnel was fixed, three webhook calls reached this server (17:03:42
  the script's test, 17:11:34 the video's play-complete, and 17:08:31 of unknown type, possibly a tap that a check
  turned away). Nothing said why, which is why `e194048` adds the logs; the next tap will show the reason.
- **The video:** the 16:55 clip was made and kept unsent (no public link: the bot's webhook address did not answer,
  logged as "tunnel not answering", and this PC's tunnel had died with the network change); it went out at 17:05 once the tunnel and the webhook were fixed. The
  request still said the video follows in the next message (priority item 18).
- **The intake inside a chat (16:55):** the camera never recognised the patient during the 30 s watch (6 mismatch, 3
  searching), so the pill detector and the emotion check never ran; the dose was filed on the patient's word.
- **17:46:** 「我吃完了」 was not filed: the due check offered only a dose already waiting for family, so GPT-Live
  applauded and recorded nothing, and an open dose of another medicine was never offered (priority item 6).
- **Reminders in a chat** fired and were spoken (16:55, 17:45); the "my medicine" form is still refused first (item 16).
- **The label reading** (`identify_medicine`) read a box's name and strength in 13.8 s and rightly said it could not
  confirm the patient's prescription.
- **A chat cannot end** while the camera does not recognise the patient: Reachy stays awake and the goodbye is not
  heard (items 8 and 24).
- After the 18:07 dose an `extra_event` message went to family: the 2-minute watch saw another hand-to-mouth moment
  (probably drinking water).

**New findings** (not fixed):

1. **The server's access log writes each family video link in full, token included** (uvicorn's request lines for
   `/api/media/line/...`), while the design keeps only the token's SHA-256. Filter or mask that path in the access log.
2. When the public link comes back, the startup report keeps the earlier failed verdict and logs
   `[STARTUP] line: FAILED` with a working link (`startup_report.py:185-186`).
3. A tap made while the bot's webhook points elsewhere is lost for good (an operations rule: keep the webhook here).

**The intake request** (the user's: face, pill-intake and emotion recognition during a medicine intake, the stream to
the laptop when the frames are not enough, the video kept after the intake):
[docs/INTAKE_IN_CHAT_MAP_2026-10-18.md](docs/INTAKE_IN_CHAT_MAP_2026-10-18.md). All of it already exists, and the laptop
already does all the detection; the gaps are only inside a live chat: the watch does not tell GPT-Live when the face
is not recognised, a chat streams 2 frames a second, and emotion is not scored at the dose rate. **Dropped by the
user** (18 Oct, evening: they had thought these tools were not built yet): nothing is to be built for this request.
The map stays as a reference for how an intake works today.

**How to continue, in order**

1. **The user's answer:** removing the test medicine's two leftover dose times (decision D2 stays open in
   `CLAUDE.md`, but nothing waits on it now that the intake request is dropped).
2. **Finding 1** (the token in the access log) first, then the P0 fixes of the priority list.
3. Then the face lock, the OCR test, and the new tools' plan (robot app 0.17.0), on `tool-fixed-version-05`.
   The whole list for version 5, with the patient voiceprint (planned, not built), is
   [docs/VERSION_05_IMPROVEMENTS.md](docs/VERSION_05_IMPROVEMENTS.md).

## 13. version-4-jingsi: the quick fixes of 19-21 October 2026

Version 5 was dropped for now (its plan and first commits stay on the local branch `tool-fixed-version-05`, not
pushed). Instead the user asked for quick fixes, tested each on the robot and named the result **`version-4-jingsi`**.
Server: this branch. Robot app **0.17.2**: the Hugging Face space `pearlyjam21/medcare_reachy`, branch
`version-4-jingsi` (the GitHub robot repo is not writable from this laptop). The details of each are in `CLAUDE.md`
(the "Quick fixes" bullets under live voice) and the robot repo's README.

| Fix | What it does |
|---|---|
| 1 (19 Oct) | Every Reachy line in the GPT voice; the dose opening with the patient's name; after 「我吃完了」 or the camera's event Reachy waits 120 s for family's LINE answer ("not taken": intake again, at most 2; "taken": cheer, then the check-in or rest); the after-dose watch removed; reboot and rebuild resilience (`scripts/rebuild-app.ps1`, boot script fixes) |
| 2 | Cloud speech-to-text for 「我吃完了」 (`POST /api/device/stt`); the meal question 「您有吃飯了嗎？」 for after-meal doses at lunch and dinner; the line after a camera event by its confidence |
| 3 | The meal answer: "not eaten yet" ends the intake with the after-meal line; no meal question before an empty-stomach medicine |
| 4, 5 | Reachy comes back 20 minutes after "not eaten yet" (at most 3 times), behind a Reachy card switch, off by default |
| 6 | The Reachy card's "Demo dose: Acetal 500mg" button: a fresh demo dose and Reachy at once, with family's LINE confirmation as for a real dose |
| 7 | The camera's intake detector re-arms after a candidate nobody read, and keeps a ready one 15 s (a pill taken during the medicine prompt counts) |
| 8, 9 | A robot microphone button on the Reachy card: off sets the daemon's microphone volume to 0 (the daemon has no mute) and keeps it there; the server applies a press on the robot at once (about 0.2 s), the heartbeat within 10 s otherwise |

Gates at the push: server 3566 passed; robot 1690 passed, 6 skipped; frontend `tsc` and build clean (two old
live-voice Playwright tests fail as before: the card shows a note there since 13 Oct).

**Running setup on 21 October:** the robot on this laptop's Mobile Hotspot (robot 192.168.137.104, laptop
192.168.137.1, `DEVICE_BIND=192.168.137.1`); LINE pushes go through a fourth channel (the other three used their 200
messages for October). Deploy the robot app with `tools/deploy_to_robot.py --host <robot>` and restart it through the
daemon; the robot app does not start by itself after the robot reboots (start it through the daemon).

**Open, for the user:** the microphone switch while unpairing or stopping the app (the robot stays at volume 0); a
slot that mixes an after-meal and an empty-stomach dose; classifying the meal answer with the AI model; pushing robot
app 0.17.2 to the space's `main` (the dashboard still installs 0.15.0 from it: never reinstall from the dashboard).

---

## 14. The LINE medication-reminder switch (2-4 November 2026)

An admin can pause the LINE medication reminders from the Settings page. Reachy still reminds on the robot, and every
other LINE message still goes out. Branch `line-reminder-switch` from `983a6ba`, local commits only, nothing pushed.
The rules are in `CLAUDE.md` ("LINE reminder switch"); the plan is `docs/superpowers/plans/2026-11-02-line-reminder-switch.md`.

| Commit | What it does |
|---|---|
| b0bc725 | `app/services/line_pause.py`: the switch in memory, `ops_state` key `line_reminders_paused` (only while paused), table `line_switch_log`, loaded in the lifespan; an unreadable row keeps it paused |
| 75873c4 | Every `send_text` / `push_messages` call needs `kind`; only the two `missed_dose_job.py` reminder texts are `med_reminder`; a paused outbox row becomes `cancelled` / `reminders_paused`; `tests/test_line_kinds.py` enforces both |
| 0a55bdc | `reminders.line_kind`: a `set_reminder` medicine reminder on LINE is `med_reminder`, any other is `reminder` |
| bd47ce1, 2ec260f | Free replies for the webhook's answers (`reply_messages`, `reply_text`, `reply_until` = receive time + 50 s, push fallback); a token is used only in a one-to-one chat |
| dfe38e2, 1368c34 | Admin routes (`api_line_admin.py`), `require_admin`, `LineService.quota()` |
| e3541ab | Frontend: banner, admin card, API helper, i18n, `tests/line-admin.spec.ts` |

**Final review fixes (4 Nov 2026, new commit on top of 7c0ce73).**
- F1: the robot-offline notice no longer promises a LINE reminder while paused (`app/services/reachy_tasks.py:509`).
- F2: the family missed-dose alert says when LINE reminders were paused (`app/services/line_service.py:172-185`).
- F4: the webhook's synchronous LINE calls run in `asyncio.to_thread` (`app/routers/api_notify.py:174-195`).
- F5: the outbox drops the spent `reply_token` in each outcome UPDATE (`app/services/outbox_dispatcher.py:115-128`) and the account export strips it from old rows (`app/routers/api_account.py:41`).
- F6: a paused medicine reminder is `undelivered` (`app/services/reminders.py:312`, `:397`), and the patient's link reply says reminders are paused (`app/routers/api_notify.py:176-181`).
- F3 is tests only: `SEND_KINDS` in `tests/test_reachy_tasks.py` pins which texts are `med_reminder`.

**Decisions that differ from the plan.**
- Admins are named by account number in `.env` `ADMIN_USER_IDS`, not by email (`ADMIN_EMAILS` in the plan and the design
  doc). `/api/auth/register` stores any email unverified, so an admin email nobody had registered could be claimed.
- In a group or room the webhook answers by push, never by reply token, because a LINE reply is shown to the whole chat.
- `received_at` is the server's own receive time, not LINE's event timestamp.

**Checked:** backend gate at e3541ab: 3605 passed, 1 skipped. Frontend `tsc` and build, and `tests/line-admin.spec.ts`.
semgrep was **not run** (not installed on this PC); the webhook and token code were not scanned.

**Still to do (the real check, with the user's OK for LINE sends).**
1. Rebuild with `.\scripts\rebuild-app.ps1` only while no dose session runs; confirm `/health` answers and the
   `[STARTUP]` lines show no FAILED. Not done yet.
2. Put the admin's account number in `.env` `ADMIN_USER_IDS`, then `docker compose up -d app`. Not done yet.
3. Pause from the card, give the patient a demo dose with a reminder due, and check `notification_outbox` and the job made
   no medication-reminder request (`SELECT kind, status, last_error FROM notification_outbox ORDER BY outbox_id DESC LIMIT 5;`).
4. Check a family confirmation still arrives on LINE and its answer comes back as a reply; resume from the card; record
   the card's usage number before and after. Not done yet.

**Open.**
- `frontend_source/playwright.config.ts` points `testDir` at `../playwright_test`, which does not exist (before this
  branch too), so `npx playwright test tests/<spec>` finds nothing without a config whose `testDir` is `./tests`.
- Two live-voice tests in `reachy.spec.ts` (`:575`, `:599`) fail before and after this branch.
- Merging or pushing the branch is the user's decision.

## 15. Face login picks the biggest face (8 November 2026)

**What changed** (branch `version-4-competition`, commits `7bec6ae` to `b191523`, on top of `b4c4a97`; nothing pushed, nothing rebuilt yet):

- Face login now looks at the biggest face in the frame. A second face at least 70% as big (`FACE_SECOND_FACE_RATIO`) gives `two_faces`; a biggest face under 5% of the frame (`FACE_MIN_AREA_RATIO`) gives `come_closer` (`app/services/face_login.py:59-69`). Registration photos follow the same rule.
- One login is 5 frames in one request; 3 must match the same person (`FACE_LOGIN_FRAMES`, `FACE_LOGIN_MIN_MATCHES`), and any frame with two faces fails it (`face_login.py:72-104`). `/api/face/identify`, `/api/face/login`, `/api/auth/face-login` and `/auth/face-frame` take `files` instead of `file`. `/auth/confirm-login` takes a 60-second `ticket` from `/auth/face-frame`, not a name (`auth.py:69`); the ticket is not single-use.
- A passive liveness check (MiniFASNetV2, `models/liveness/`, source and licence in `models/liveness/SOURCE.md`) scores the main face. `FACE_LIVENESS_MODE` is `log`: the scores are written to the log and nothing is refused. The login pages show a reason in plain words (`i18n.ts` `login.face.*`, `static/js/face_login.js`).
- When the face model is unavailable the answer is `no_face` with the error `Model not loaded` (`api_face.py:74-85`).
- For `/health` to show `"liveness": true` the app image must be rebuilt (`.\scripts\rebuild-app.ps1`, only while no dose session runs). Until then the running container has no liveness model.

**Checked with the real models on 8 November** (controller, in the `medcareai2-app` image): a selfie of two people gave `two_faces`; the developer's own face alone matched at distance 0.141 with liveness 0.9997; an unregistered face was `unknown` at 0.416; a 5-frame login took 134 ms.

**Measurement still to do with the user (before `block`):** log in on this laptop's webcam in `log` mode in four cases: normal light, dim light, a photo shown on a phone, and a printout. Read the scores from the log line `face login: reason=... liveness=[...] mode=log` (`docker logs`), record them here, and only then choose `FACE_LIVENESS_THRESHOLD`. The default 0.5 is only the model source's argmax rule (`models/liveness/SOURCE.md`); it is not measured on this camera. The model's source expects 3:4 frames and this webcam is 4:3 landscape, so dim light and a phone photo are the cases to look at closely.

| Case | Liveness scores (5 frames) | Result |
| --- | --- | --- |
| Normal light | 1.0 ×5, twice (two people, 8 Nov) | `match` |
| Dim light | not measured yet | |
| Phone photo | 0.0 ×5 in four logins; 0.94, 0.93, 0.95, 0.86, 0.95 once, phone held close (8 Nov, `block`) | the close one passed |
| Printout | not measured yet | |

8 Nov finding (workflow investigation; evidence in the session scratchpad): our crop matches the Silent-Face source; the
model itself accepts a bright phone screen held close (upstream issue #15 reports the same). `block` mode is on in `.env`
but does not stop that case. A head-turn or blink check would; both are held by the user.

**Switching to `block`** (the user's call, after the table is filled in): set `FACE_LIVENESS_MODE=block` (and `FACE_LIVENESS_THRESHOLD` if the measurement says so) in `.env`, then recreate the container (`docker compose up -d app`; an environment change needs a recreate). In `block`, a frame coded `match` or `unknown` with a score below the threshold, or no score, makes the login `not_live`; `come_closer` and `no_face` frames are not judged for liveness (`face_login.py:83-87`). Any value other than `block` means `log`, so check the `[STARTUP]` liveness line (`mode block (a low score refuses the frame)`). To go back, set `log`.

**Open:** whether the core notice must mention the liveness check before real patients (the user decides). The items that can wait:

- The 2 MB cap counts bytes, not decoded pixels, and there is no rate limit on the face routes (home network only).
- The liveness crop scale: the detector widens every box 1.15 times (`models/face_recognition/face_detector.py:52`), so the crop is about 3.1 times a tight face box, not the 2.7 the model was trained with. The measurement should also try a crop scale of 2.7/1.15 before block mode (`models/liveness/SOURCE.md`).
- `/auth/confirm-login` catches `BadSignature`, not `BadData` (a ticket needs a valid signature to get that far).
- A confirm pressed after 60 s on the older page gives a raw JSON 400 (`invalid_ticket`).
- Two INFO lines per login (the route's carries the account id, the service's the frame counts and liveness scores).

## 16. Medicine photos over LINE (8 November 2026)

**What changed** (branch `version-4-competition`, commits `0e2a14e` to `cbd95e7` and the clean-up commit after them; nothing pushed, nothing rebuilt yet). The same facts, with file and line, are in `CLAUDE.md` under "LINE medicine photo (Nov 2026)".

- A patient sends a photo of a prescription or medicine bag to the LINE bot in a one-to-one chat. The sender must be the one active patient whose `"user".line_id` matches (`line_photo.py:185`). Family get a refusal, an unlinked sender gets a "link LINE first" text, and without current `core` consent the patient gets an "accept the terms" text.
- The bot records one row in `line_photo_draft` (one per LINE message id), downloads the photo (at most 10 MB), shows LINE's loading animation, reads it with the OCR service (Gemini, within `OCR_GEMINI_IMAGE_BUDGET`, 45 s) and answers through the outbox with kind `line_photo`. At most 10 photos an hour per patient. The photo is not kept.
- The answer lists the medicines and has a button 「全部儲存 Save all」 (signed postback). Save all (`handle_save`, `line_photo.py:324`) runs in one transaction under a row lock, checks consent again, and saves what the Scan page would save (`services/scan_rules.py`, held equal to `frontend_source/src/lib/scan.ts` by `tests/scan_parity.json`). Duplicates and medicines with problems are skipped and named in the answer. Pressing twice saves once.
- The Scan page lists the patient's waiting drafts as "From LINE" rows (`/api/line-drafts`, consent-gated); opening one gives the usual cards. Drafts expire after 24 hours; the nightly clean-up and the restore replay delete them. They are part of the account export.
- **Golden file rule:** change `scan.ts` and `scan_rules.py` together and regenerate `tests/scan_parity.json` with `cd frontend_source && node --experimental-strip-types tests/scan_parity.gen.ts`.

**Release gate (the user's decision):** before real patients send medicine photos over LINE, a new notice version must name medicine photos and the OCR service, Google Gemini. The user writes the text. Until then the feature is for testing and the competition.

**How to test with a real LINE account:**

1. Rebuild the app: `.\scripts\rebuild-app.ps1` (only while no dose session runs). Until then the running container has none of this.
2. The patient's own LINE must be linked to the account (the `line_id` on the patient, not a family contact). The patient must have accepted the current notice.
3. The LINE webhook must be reachable through the tunnel (`scripts\line-tunnel.ps1`; the address changes at each start, so set the webhook URL in the LINE console again if it changed). Ask before moving a webhook to another channel.
4. Send a photo of a medicine bag to the bot. Expect the loading animation, then a list within about a minute. Press 「全部儲存 Save all」 and check the Medications page. Send the same photo from a family member's LINE: expect the refusal text.
5. On the Scan page a photo not yet saved appears under "From LINE".

**Not done:**

- No test with a real LINE account yet; everything was checked with fakes and the test suite.
- semgrep has not been run (it is not installed on this PC).
- The notice has not been changed (the release gate above).

## 17. Face vectors instead of face photos (8-9 November 2026)

> **19 Dec 2026:** the recogniser is ArcFace now, its vectors are in `arcface_vector`, and everybody registers again (a notice on every page leads there, which also closes the "cannot register again" item below). See `models/face_recognition/arcface/SOURCE.md`.

**What changed** (branch `version-4-competition`, commits `2e74d47` to the conversion commit, on top of `cf8cf0b`; nothing pushed, nothing rebuilt yet). The same facts, with file and line, are in `CLAUDE.md` under "Face vectors (Nov 2026)".

- Face registration stores the 256 numbers of each of the 3 photos' main face in the table `face_vector` (`source` `enroll`) and keeps no photo. Re-registering replaces the account's vectors. Deleting the account deletes them (the table's cascade).
- Face login matches against those rows: the app loads them at start, after every registration and after an account deletion (under the registration lock). Matching itself is unchanged (threshold 0.3). A reload that fails after a registration's commit only logs a WARNING (the error's type); the registration still succeeds.
- The older registration page's photo route (`POST /auth/register-photos`) is retired and answers 410 "Please register in the app.". Face registration happens in the app's onboarding.
- The account export lists how many face vectors there are and when they were made, never the numbers. It still adds the old photo files while they exist.
- The refusal `face_registered_without_account` still speaks of old face photos to remove; with the gallery built from active accounts only, it now practically fires only for an account that is no longer active. Its text was not changed.
- Accounts registered before this have only photos in `models/face_recognition/face_gallery`. **Until the conversion runs and the app restarts, they cannot log in by face, and the robot and the browser intake cannot recognise them either**: the intake monitor's face check (`identify_faces`) uses the same gallery, so a robot dose cannot verify the patient (Reachy searches and ends `not_found`) and browser intake never reaches verified. At every start the log says how many folder photos have no vectors (`[FaceRecognition] N face photo(s) in the photo folder have no face vectors (not converted yet, or skipped by the conversion), so face login, the robot and the intake monitor do not recognise them`).

**Deploy order** (each step only after the one before worked). Steps 1 to 3 run back to back, outside dose times (not only while no dose session runs): from the rebuild until the restart after the conversion, nobody registered before is recognised, by face login, the robot or the browser intake.

1. Rebuild the app: `.\scripts\rebuild-app.ps1`. The new table is created at start.
2. Run the conversion once, with the user's OK:
   `docker compose -p medcareai2 run --rm --no-deps app python -m app.ops.convert_face_gallery`
   It reads the photo folder (never changes it), writes one `photo` row per photo of each active account, checks the rows against the photos and rolls everything back on any difference (exit 1). It prints counts only, for example `Converted 6 photo vector(s) for 2 account(s); 1 photo label(s) skipped; ...`. A label is skipped when no active account has it (an old backup can bring back a deleted user's photos), when an account with that label was deleted (`deletion_ledger`) after the label's oldest photo was taken (a deletion before all the photos does not skip), when any of its photos is older than the account, or when the account already registered again. A label that passes those rules is still skipped when any of its photos is a face login would take for another account (login's rule and threshold), counting the stored rows and the labels this run converted before it: someone may have registered that face under another account between the rebuild and the conversion. It then prints one more count-only line, `N label(s) skipped: the face matches another account.`; of two folder labels with the same face, the first converted is kept. An account registered on the retired older page is skipped and has to register again, but an account the conversion skips that already finished onboarding has no re-registration screen yet (onboarding skips the face capture for an enrolled account; see Open). Any other failure prints only the error's class name and exits 1. Running it again writes nothing (`Already converted`).
3. Restart the app (`docker compose -p medcareai2 restart app`), so it loads the new rows. The start log should no longer count photos without vectors, except skipped labels.
4. Test face login with each existing account, and one new registration.
5. Only then the user decides whether the photo folder may be deleted, and whether `gallery.tar` is dropped from the backup (`scripts/backup/backup.sh:18,28`) and from the restore (`scripts/restore.ps1:3`, a required parameter). No code deletes or empties the folder.

**Measurement (ruling 3 of the plan), 9 Nov:** converted vectors come from the stored face crops, new registrations from the main face box on the full frame. Measured in a throwaway container with the real models on the 8 Nov test photo's main face: the two vectors of the same face are 0.0016 apart; seven login frames (the same frame, shifted 20 px, scaled 0.85, darker 0.6, brighter 1.3, JPEG quality 40, blurred) give these mean distances (threshold 0.3, smaller is closer). The new way is not worse, so new registrations keep the login path.

| Registered as | Mean login distance (7 frames) |
| --- | --- |
| Converted crop | 0.0030 |
| Login path (new registration) | 0.0027 |

The frames are variants of one photo, not separate sessions, so this checks the two computations against each other, not real-world accuracy.

**Open (the user's decisions):**

- Release gate: the core notice still says "face enrollment photos"; the next notice version must say face vectors instead.
- A future change of the face recognition model means everyone registers again: without the photos, old vectors cannot be computed again.
- When the photo folder and `gallery.tar` may go (step 5).
- An account the conversion skips (any reason) that already finished onboarding cannot register its face again in the app: onboarding skips the face capture for an enrolled account and there is no other registration screen. A way to register again (a Settings button, or resetting `face_enrolled`) is not built. For a label skipped because the face matches another account, someone must also find out which account the face really belongs to.

**Not done:** the conversion has not been run on the real database; semgrep was not run (not installed on this PC).

## 18. A LINE photo is one session, and the web app over the tunnel (14-15 November 2026)

**State:** branch `version-4-competition`, last commit `9885044`. Everything below was **uncommitted** when this was
written; it was committed on 30 Nov 2026 with section 20's work (21 changed
files, 4 new: `LineDraftPopup.tsx`, `lib/line-drafts.ts`, `tests/test_web_proxy_conf.py`,
`docs/workflows/web-app-over-tunnel.md`). The app **was rebuilt** with it on 14 Nov and runs it. The same facts,
with file and line, are in `CLAUDE.md` under "LINE medicine photo (Nov 2026)", and step by step in
`docs/workflows/line-medicine-photo.md` (its first section) and `docs/workflows/web-app-over-tunnel.md`.

**What changed, 14 Nov: one photo is one session.**

- The list on LINE has up to three buttons, each its own signed postback: 「全部儲存 Save all」 (only when something
  is ready), 「修改 Change items」 and 「全部刪除 Discard all」. It also says how long it stays open
  (`LINE_PHOTO_SESSION_HOURS`, 24).
- Change items changes nothing. LINE answers with a message that sends the patient to the app, with a button
  「打開 App Open the app」 when `APP_LINK_URL` is set.
- After login the dashboard shows a small pop-up when a list waits (`LineDraftPopup.tsx`, rendered by `Layout.tsx`).
  "Review now" opens the Scan page with that list; "Later" hides it for the browser session.
- On the Scan page an open LINE list can be changed, lose a medicine, gain one, be saved, or be discarded after
  one confirmation (`POST /api/line-drafts/{id}/discard`, status `discarded`).
- Discard all, the edits and Save all touch only that photo's list, never the medicines the patient already has.
- Save all on LINE that leaves medicines out for a check keeps the session open, and the draft then keeps only
  those medicines, so nothing can be saved twice.
- Once the session is over (saved, discarded, timed out), every LINE button only answers that it is finished.
- A review by 8 agents (4 reviewers, each finding checked by a second one) confirmed about 12 distinct problems;
  all were fixed the same day. The main one: after a partial Save all, a medicine could be saved again later if
  the patient had renamed or archived it.

**What changed, 15 Nov: the web app over the tunnel.**

- The tunnel's proxy has a second server on port 8081 for the whole web app (not the robot's API, not the API
  description pages). The tunnel has a second hostname, `medcare.example.com`, routed to
  `http://line-webhook-proxy:8081`. The LINE hostname is unchanged.
- Cloudflare Access is in front of it: login method One-time PIN, an Allow policy by email address. Only
  addresses in that policy get in; add each tester there (Cloudflare dashboard).
- `.env` has `APP_LINK_URL=https://medcare.example.com`, so LINE's 「打開 App」 button works from any network
  and the phone's camera works (https).

**Checked:**

- Backend tests: 3828 passed, 1 skipped (15 Nov, throwaway app container).
- Browser tests (`scan`, `overdose`, `line-admin`, `consent` specs): 51 passed, 1 failed. The failing one ("a
  course that already ended starts unticked...") fails the same way without these changes.
- After the rebuild: the database's status check includes `discarded`; the running app has the Change items code.
- From outside on 15 Nov: every path of the app hostname answers 302 to the Cloudflare Access login; the LINE
  hostname still answers 401 on an unsigned webhook call and 404 elsewhere.
- The user logged in on a phone through the https address with an email code and confirmed it works (15 Nov).
- Two sample lists with made-up medicines were pushed to the linked LINE account, the second one a working session.
- **Real photos, 15 Nov 18:03-18:06 Taipei:** the user sent three photos of one hospital medicine bag. All three
  were read (`[LINE] photo: read`); Discard all worked from LINE (`photo save: discarded`) and from the app
  (`POST .../discard` 200); presses on a discarded list answered `gone`. With the dates readable the course had
  ended (dispensed 30 Oct + 14 days = 12 Nov), so there was no Save all button, as designed. With the dates
  covered the last day was 28 Nov: the course then starts today. The rule and a table are in
  `docs/workflows/line-medicine-photo.md`, "How the last day of a course is worked out". Save all on a real
  photo was not pressed in this test.

**Watch out when restarting the app.** `.env` has `DEVICE_BIND` set to a LAN address the laptop no longer has. On
14 Nov `rebuild-app.ps1` built the image and recreated the container, but Docker could not publish port 8001 and
the app stayed down for about a minute. It was started with a one-time override, which leaves `.env` as it is:
`DEVICE_BIND=127.0.0.1 docker compose -p medcareai2 up -d --no-build app`. With it the robot cannot reach the
server. Compare `ipconfig` with `DEVICE_BIND` before any restart, and ask the user before changing it.

**Other settings left as they are:** LINE medicine reminders to the patient are paused since 14 Nov 14:58 Taipei
(section 14's switch; family alerts continue). `ADMIN_USER_IDS` is empty. A code-only graphify graph of the
repository is in `graphify-out/` (local, git-ignored; `CLAUDE.md`, "Finding code").

**Not done:**

- Not committed, not pushed.
- Save all has not been pressed on a real photo yet (the real photos of 15 Nov were discarded).
- **The user's decision:** when no date can be read from the paper, the course starts today. Keep that, leave the
  last day empty, or have the patient pick the first day? Asked 15 Nov, not answered.
- The robot is not connected: `DEVICE_BIND`, and how the robot reaches the laptop when their networks differ (a
  fixed LAN address or a private network such as Tailscale), wait for the user's decision.
- The older failing Scan browser test.
- semgrep was not run (not installed on this PC).
- The release gates of sections 15 to 17 are unchanged: the notice still has to name medicine photos and the OCR
  service before real patients use this.

## 19. The robot: back on 0.17.3, a 20 fps trial, and a door through the tunnel (15 November 2026)

**State (15 Nov; the server part was committed on 30 Nov 2026 with section 20's work):** nothing committed (server
`version-4-competition` @ `9885044`; robot app `quickfix-intake-voice` @
`4c03ccd`). The robot is on a phone hotspot, its app is **not running** and it is **not linked** to the server.

**Robot.**

- The robot had app 0.15.0 from the app store on 15 Nov; 0.17.3 was put back with `tools/deploy_to_robot.py`.
  Reinstalling from the phone app or the dashboard brings 0.15.0 back.
- SSH from the laptop works when both are on one network (the password is in `REACHY_SSH_PASSWORD` on this PC).
- **20 fps trial, half done.** Daemon `IPC_FPS` 10 -> 20 (backup next to `media_server.py`, name
  `.bak-trial20-...`), daemon restarted; measured 20.0 fps twice, no gap over 100 ms, robot about 80 % idle. The
  robot app's limit is 20 in the working tree (`MAX_FPS`, the page's `max`, one new test; 1696 tests pass) and on
  the robot. The saved rate is still 15 and no dose session has run at 20. The detector has never been measured
  above 15 fps, and with `auto_record` on a confirmed event records the dose: test with a test medicine first.
  To go back: restore the daemon backup and restart the daemon; `git checkout` the three files and deploy.

**The robot's door (15 Nov).** The tunnel's proxy has a third server on port 8082: only `/api/device/*`, to
`app:8001`, behind a key-shape filter, a 2 MB limit and a rate limit. Built, `nginx -t` passed, reloaded, checked
from inside the proxy; `tests/test_web_proxy_conf.py` covers it and the new
`tests/test_device_routes_need_the_key.py` walks every device route. **Open since 16 Nov 00:00 Taipei:** the owner
added the robot's hostname (its name is not written in this public repo, see `docs/workflows/robot-over-tunnel.md`);
the robot has it as its server address, its app runs and is linked (heartbeat 200, the
25 s task poll completes). Measured on a phone hotspot: about 13 frame uploads a second with the app's 3 in flight,
about 20 with 6. No dose session or live chat through it yet. "Always Use HTTPS" is off for the zone. The
flow, the checks, how to open it and everything the review found: `docs/workflows/robot-over-tunnel.md`.

**Planned (asked by the user on 16 Nov, not built):**

1. **The MedCare app starts by itself when the robot restarts.** Today nothing starts it: after both restarts of
   15 Nov no app was running until it was started through the daemon
   (`POST http://<robot>:8000/api/apps/start-app/medcare_reachy`). The laptop's `scripts/medcare-boot.ps1` used to
   start it, but only with robot and laptop on one network, and it is not installed on this laptop. With the robot
   on its cloud address the start has to happen on the robot itself. To find out first: whether the Reachy Mini
   daemon (1.14.0) has its own "start this app at boot" setting; if not, a small systemd unit on the robot that
   waits for the daemon and calls the start route. Either way: test a power cycle on a phone hotspot with the
   laptop on another network, and say in the robot app's README how to switch it off.

**The owner's decisions:**

- The robot hostname is added (16 Nov). To close the door again: delete it in the Cloudflare dashboard.
- Is the pairing key alone enough for supervised tests? Before real patients: a second lock (robot app change),
  a lock on the robot's settings page, and the notice (it says camera and speech stay in the home).
- Keep 20 fps, try 15, or go back to 10, after one dose session with a test medicine.
- Commit: the work of 14 and 15 Nov is uncommitted in both repositories.

## 20. Medicine photos: a new bag renews a medicine; expired, ended and repeated ones stay out (29-30 November 2026)

**State:** branch `version-4-competition`. This work was committed on 30 Nov 2026 at the user's word, in one commit
with the work of 14-16 Nov it builds on (sections 18 and 19; before that commit the branch stood at `9885044`), and
pushed to GitHub. The running app was **rebuilt with this working tree on 30 Nov at 02:32** (the user's
OK on Telegram; the image from before is kept as `medcareai2-app:before-renewal-2026-11-30`). This
section describes the working tree of 30 Nov, after the final fix wave. The same facts with file and line are in
`CLAUDE.md` under "LINE medicine photo (Nov 2026)", and step by step in the first section of
`docs/workflows/line-medicine-photo.md`.

**Where it is written down.** Design (approved): `docs/superpowers/specs/2026-11-29-line-photo-renewal-and-blocks-design.md`;
its section 12, "Amendments of 29 and 30 November", overrides the earlier sections. Plan:
`docs/superpowers/plans/2026-11-29-line-photo-renewal-and-blocks.md` (Tasks 1 to 7; the built code differs from the
task texts where the design's section 12 says so). The build ledger, with every ruling of the build and the review
rounds: `.superpowers/sdd/2026-11-29-line-photo-renewal-and-blocks/progress.md` (the reports `task-N-report.md`, the
fix rulings `task-N-fix-K.md`, the final review `final-review-result.json` and the final fix wave `final-fix.md` are
in the same folder). That folder is local to this PC and not in git: `.superpowers/` is excluded through
`.git/info/exclude`.

**What was built.**

- **The rules** (Task 1; `frontend_source/src/lib/scan.ts` and its twin `app/services/scan_rules.py`). Every medicine
  read from a paper gets a kind: `new` (not in the patient's list), `repeated` (printed twice on the paper),
  `same_bag` (this bag was already counted: the paper's dispensing date is not later than the one stored with the
  medicine), `renew` (a newer bag of a medicine in the list, taken the same way) or `renew_check` (a newer bag that
  needs a look: the way of taking changed or cannot be told, a date is missing, or several medicines have the
  name). On top come two blocks: `expired` (the medicine's own use-before date has passed) and `ended` (the
  course's last day has passed). Repeated, same-bag and blocked medicines are never stored. Since the final fix wave
  a line whose strength was not read is the repeated one next to a line of the same name whose strength was read,
  and never makes a read one repeated (ruling R1 as corrected), and a dose limit the newer bag states that differs
  from the stored one makes a renewal check-first (ruling R2).
- **The reader** (Task 2; `app/services/ocr_service.py`, `docs/OCR.md`). `use_before` is now only the medicine's own
  date; the prescription's fill-by date is a field of its own, `fill_by`, which nothing uses to block; a date
  printed on a medicine's own line is `med_use_before`.
- **The renewal on the server** (Task 3; `app/routers/api_medications.py`, `renew_medication` and
  `POST /api/medications/{med_id}/renew?apply_way=`). It adds the bag's pills, moves the last day, replaces the
  paper's facts and writes a refill record, under the medicine's row lock. It refuses the same bag again when both
  dispensing dates are known, or when the post carries the Scan page card's token that the medicine already holds
  (`same_bag`, 409), an archived medicine (409), another patient's medicine (404), no pills, 10 000 pills or more in
  one renewal, and a bad date (422), before writing anything. A plain renewal never changes how the medicine is
  taken; only a check-first card the patient confirmed in the app (`apply_way=true`) does, and even then the dose
  days are kept; when that card changes the dose times or the as-needed mark, a limit it does not give goes back to
  the default worked out from the new dose times (ruling S1). The dose generator now never makes a second dose row
  for a time that already has one.
- **LINE** (Task 4; `app/services/line_photo.py`). The list marks each line (「（照片上重複）」, 「（已在清單中）」,
  「（藥品已過期）」, 「（療程已結束）」, 「（請在 App 檢查）」) or writes it as a renewal
  (「1. Metformin：續藥，加 56 顆，吃到 12/28」), and has up to four buttons: 「全部儲存 Save all」 (new medicines only,
  never a renewal), 「續藥 Renew」 (every plain renewal line of that list), Change items and Discard all. Each press
  takes a lock per patient and sorts the paper again against the medicines as they are at the press. What is left
  keeps the session open, and the list of what is left follows the answer when it has a button; that list no longer
  repeats how long the list stays open (ruling L1). A renewal line names the year when the new last day is in
  another year (ruling L2). The owner approved the wording on Telegram (29 Nov 23:12).
- **The Scan page** (Task 6 with its fix rounds 1 and 2, and Part 2 of the final fix wave with its two correction
  rounds;
  `frontend_source/src/pages/Scan.tsx`, `frontend_source/src/i18n.ts`). Each card says its kind or block; blocked,
  repeated and same-bag cards cannot be ticked; a renewal card shows pills and last day old and new and is never
  ticked for the patient. A list that cannot be read is never taken for an empty one and stops the save. The press
  stops, with nothing posted, when a ticked card changed under the patient (its tick, kind or figures) or when two
  cards would renew one medicine. Every card sends a token with its post (random for a camera scan's card and a
  card added by hand; for a LINE list's line the list's id from the server's answer and a fingerprint of the
  line's own fields as read, with `#2`, `#3`, ... for a second or third line of the list with the same
  fingerprint, so the same line has the same token each time the list is opened, also after a LINE press cut the
  list down). At each list the page reads for a save (before saving and after the saves), a card
  whose answer was lost but whose token is on its medicine goes back to what it sent and is shown as saved; when
  the patient had edited it after that post, it also says so (`scan.savedAsSent`), so no edit that was never
  stored is shown as saved. A renewal refused as the same bag is settled, not failed; any other failed renewal is unticked and never posted again by
  itself. While a card is failed the page says so and shows no "all added" box. A LINE list opened in the app is
  finished only when nothing failed and no renewal card waits for a tick (ruling P3); the green box counts the
  renewals that wait.
  - **What a check-first card shows**, old and new, each only where the confirmation changes it: the strength (when
    the card has one), the dose form, the amount each time, when to take it (the as-needed mark, the dose times and
    meal marks), and the two dose limits as the confirmation writes them (ruling P4); plus a line that the weekdays
    are kept, for a medicine taken on some weekdays. It does not
    show the instructions, the warning or the pill description, which a confirmation also replaces with the new
    paper's (parked in the ledger: they are the paper's printed facts). A renewal card shows the last refill day, or
    the day the medicine was added when it was never refilled (ruling P5).
  - **A 403 `consent_required`** at the page's read before saving is answered by the app's own terms gate
    (`watchConsentRequired` in `App.tsx`), which replaces the page; nothing is posted.
- **The documents** (Task 7): this section, `CLAUDE.md`, the workflow document, `docs/OCR.md`, and the comment above
  the call of `line_photo.handle_save` in `app/routers/api_notify.py` (it now names Renew).

**How it was reviewed (from the ledger).**

- Seven tasks, each reviewed by several reviewers with a second check of each serious finding, and fixed in rounds:
  Task 1 two rounds, Task 2 one, Task 3 two, Task 4 one, Task 6 two, Task 7 one (Task 5 is the suite run).
- Then the final review of the whole change: four reviewers (the promises across the layers, everything put off,
  security and privacy, the tests and documents) and an independent pass by Codex (OpenAI's coding agent), whose
  nine points were each ruled in the ledger (C1 to C9).
- Then one final fix wave in three parts (`final-fix.md`): Part 1 the server, the rules and LINE (rulings S1 to
  S3, R1, R2, L1, L2, and the LINE test fake); Part 2 the Scan page (P1 to P5); Part 3 these documents. The final
  review of the whole change (four reviewers and the independent read-only Codex pass) is done.
  - Part 1 was re-checked and got one correction: the printed-twice rule (R1) as first worded dropped a read
    strength between two others (5mg / unread / 10mg). It was corrected and re-checked: the two rule files agree on
    29,424 generated sequences.
  - Part 3 (the documents) was re-checked: every fact right.
  - Part 2 (the Scan page) was re-reviewed and got three short corrections, each re-checked by one reader. The
    re-check of the second found both of its points right and one new problem: two identical lines of a list shared
    a token, so a twin corrected by hand could be shown as saved when nothing was stored. The third correction
    gives the k-th identical line `#k`; its re-check found no serious problem (whole tree `f3f2be6`). The minors
    these re-checks left are parked in the ledger.
- What was put off is listed in the ledger (its "minor (deferred)" and "parked" lines), among them Codex C2, C4,
  C5, C6, C8 and C9.

**Checked (from the build reports):**

- The whole backend suite in the local venv (times in Taipei): 3994 passed, 0 failed, twice before the final fix
  wave, the first run on 29 Nov and the second on 30 Nov at 00:23 (before this work: 3828 passed and 1 skipped,
  15 Nov). At the final code: 4049 passed, 0 failed, on 30 Nov at 01:46 (whole tree `732c27c`; the backend files
  have not changed since). Two more runs at the very last tree on 30 Nov: at 02:16, 4048 passed and 1 failed,
  `tests/test_conversation.py::test_after_a_429_the_late_check_waits_before_asking_again` (an older timing test in
  code this work does not touch: it measured 0.391 s where it asks for at least 0.4 s; run alone it passed 5 times
  of 5); at 02:18, 4049 passed, 0 failed. **Run it again before any commit.**
- At the tree of 30 Nov 01:59: the rule tests (`scan.unit.ts`) 61 pass, the parity file has 83 cases,
  `npx tsc -b` exits 0 and `npx vite build` is clean. The twins also gave equal results on about 89,000 generated
  cases in a review (ledger, Task 1), and on 29,424 generated sequences after the R1 correction.
- The new dose insert was planned on the real PostgreSQL with `PREPARE` and `EXPLAIN EXECUTE`: the database built a
  query plan for it; the statement itself was never executed there, and nothing was written.
- After the page's last change (the occurrence number of the LINE token), checked by the controller on 30 Nov at
  02:12: the rule tests 61 pass, `npx tsc -b` exits 0, `npx vite build` is clean, and the parity file still has 83
  cases. After the backend run of 01:46 only three page files changed (`i18n.ts`, `Scan.tsx`, `scan.spec.ts`).
- The browser tests at the final page code, run by the page's builder: `scan.spec.ts` 64, `overdose` 6,
  `line-admin` 6, `consent` 16 (`task-6-report.md`, section "Occurrence number").
- semgrep 1.180.0 (installed in `~/.local/bin`) was run by the controller on 30 Nov at about 02:04:
  `PYTHONUTF8=1 semgrep scan --config p/default --metrics=off` over the 17 changed or new code and config files of
  the working tree (this build and the uncommitted work of 14-16 Nov; tests and documents left out; code already
  committed on the branch was not scanned). 497 rules, 11 findings, no scan errors, none needs a fix:
  - 4 asyncpg-sqli (`api_line_drafts.py:46`, `api_medications.py:172`, `:282`, `:313`): the f-strings add only
    SQL fragments from the server's own constants and functions; every value is a bound parameter.
  - 1 sqlalchemy-execute-raw-query (`api_medications.py:731`, new in this build): two module constants and a
    literal WHERE, every value a bound parameter.
  - 4 missing-internal (`scripts/line-webhook/nginx.conf:13`, `:59`, `:96`, `:112`): each `proxy_pass` variable is
    set to a literal address on the line above.
  - 2 possible-nginx-h2c-smuggling (`nginx.conf:60`, `:97`): the Upgrade header is passed on for WebSockets; the
    attack needs a backend that accepts HTTP/2 without TLS, and the app's server (uvicorn 0.30.6) has only HTTP/1.1
    and WebSocket code. The hardening is in the owner's list below.

**How to test it by hand.**

1. The automated tests, from the repo root (PowerShell):
   - `.venv\Scripts\python -m pytest tests/test_scan_rules.py tests/test_medication_renew.py tests/test_line_photo_receive.py tests/test_line_photo_save.py tests/test_line_photo_db.py tests/test_line_drafts_api.py tests/test_ocr_service.py -q -p no:cacheprovider`
   - the whole suite: `.venv\Scripts\python -m pytest tests -q -p no:cacheprovider`
2. From `frontend_source`: `npx tsc -b`, `npx vite build`, and the rule tests
   `node --experimental-strip-types --test --test-isolation=none tests/scan.unit.ts` (the flag is needed in Git Bash
   on this PC). The browser specs (`tests/scan.spec.ts`, `overdose.spec.ts`, `line-admin.spec.ts`,
   `consent.spec.ts`) need a server at `localhost:8000`: Task 6 ran them through a temporary Playwright config whose
   web server is `npx vite preview --port 8000 --strictPort`, deleted afterwards (`task-6-report.md`).
3. **A real LINE test** needs the user's word first, because every push uses LINE's monthly quota:
   - rebuild the app (`.\scripts\rebuild-app.ps1`, only outside dose times and while no dose session runs), with the
     `DEVICE_BIND` caution of section 18 (compare `ipconfig` with `DEVICE_BIND` in `.env` before the restart);
   - the patient's own LINE linked to the patient account, the current terms accepted, the webhook reachable;
   - one made-up sample of each case: a new medicine, a newer bag of a medicine in the list (Renew), the same bag
     again, a changed dose (check in the app), an ended course, an expired medicine, a medicine printed twice. Press
     Save all and Renew on LINE, and open one list in the app to tick a renewal there.
   - Expect `[LINE] photo save: renewed`, `partial` or `saved` in the log, the pills and last day on the Medications
     page, and a refill record of the bag.
4. Before any commit, when the code has changed since 30 Nov 02:04: semgrep is installed (1.180.0 in
   `~/.local/bin`). Run it with metrics off, `PYTHONUTF8=1 semgrep scan --config p/default --metrics=off <the
   changed files>`; `--config auto` sends usage data and cannot be combined with `--metrics=off`.

**Not done:**

- The sync with other branches: the user names them (asked on 30 Nov, not answered yet). `version-4-competition`
  is never merged back into `version-4-jingsi`.
- The running app runs this working tree since 30 Nov 02:32 (rebuilt with the user's OK by
  `scripts/rebuild-app.ps1`, with `DEVICE_BIND=127.0.0.1` set for that one command as on 14 Nov, because `.env`
  still names an address this PC does not have; `.env` untouched). The image from before is kept as
  `medcareai2-app:before-renewal-2026-11-30`. To go back (not tried): tag it `medcareai2-app:latest` again and
  recreate the app with `docker compose -p medcareai2 up -d --no-build app`, with the same `DEVICE_BIND` caution.
  Remove the kept image once the new code has proven itself.
- A LINE test with made-up sample lists ran on 30 Nov (see "The LINE sample test of 30 Nov" below). No real photo
  of a medicine bag has been read with the new code yet.
- semgrep scanned only the 17 changed or new code and config files of the working tree (see "Checked"), not the
  tests, the documents or the code already committed on the branch. Run it again before a commit if the code
  changes.
- The dose guard's SQL (the generator's `WHERE NOT EXISTS`) was planned on the real PostgreSQL but never executed
  there.
- Two limits of the Scan page's last correction, parked: (a) the copy of what a card sent lives only in the page's
  memory, so after a reload (or when a LINE list is opened again) a card whose answer was lost is not found by its
  token; the cards are then sorted as before, and the stored medicine shows as the same bag or a renewal; (b) a
  renewal card that loses two answers in a row, where the server in fact refused the second post, would show the
  second post's values.
- Parked from the last re-check: on a card with several matching medicines, when the patient picks another
  medicine after a lost answer, the card goes back to the medicine it was sent for without the "saved as sent"
  note (the screen then shows the true medicine).

**The LINE sample test of 30 Nov** (with the user's OK on Telegram; times in Taipei; from the app's log, the
database and the user's screenshot).

- The app was rebuilt at 02:32. Then seven made-up papers ("Sample-A" to "Sample-D": no real medicine, no real
  person) went through the app's own path for the one linked patient, by a one-off script inside the app container
  (kept in no repo): for each paper one `line_photo_draft` row with the paper as its result, the list from
  `line_photo.list_messages`, and one `notification_outbox` row of kind `line_photo` without a reply token, so the
  dispatcher pushed it. A first text 【測試 Sample】 named each list. LINE accepted all seven; they used 7 of the
  month's pushes (68 to 75 of 200). The answers to the presses went by reply token and were not counted.
- What the running app made of the papers: a new medicine (Save all); a course that has ended (「（療程已結束）」, no
  Save all); a medicine past its own date (「（藥品已過期）」, no Save all); one medicine on two lines (the second
  「（照片上重複）」). Then, against the saved Sample-A: a newer bag (`renew`, the 續藥 Renew button, the line
  「續藥，加 14 顆，吃到 12/14」), the same bag again (「（已在清單中）」), a newer bag with a changed dose
  (「（請在 App 檢查）」).
- The user's own presses on the phone, each through LINE, the tunnel and the webhook (200):
  - Save all on the new medicine: saved (14 pills, last day 30 Nov). Pressed again: 「已經儲存過了」 (`already`).
  - Save all on the paper with one medicine twice: 1 saved, the second line named as twice on the photo.
  - Renew on the newer bag: 14 to 28 pills, the last day from 30 Nov to 14 Dec, the stored dispensing date 29 Nov,
    one refill record (「續藥 2026-11-29，14 天」), 15 dose rows (one a day, no time twice). Pressed again:
    `already`, nothing added.
  - Discard all on the changed-dose list: `discarded`, its result cleared, the medicines untouched.
- Not tried: the check-first card in the app on the real stack (its list was discarded), Change items, and a real
  photo of a medicine bag.
- Cleaned up at 02:49: the two test medicines were archived with the app's own archive steps (their 28 future dose
  rows removed) and the three lists still open were discarded. They stay in the patient's archive as
  "Sample-A 測試藥" and "Sample-D 測試藥" until someone deletes them.

**The owner's decisions and known limits** (each recorded in the ledger as a ruling that stands until the owner
says otherwise):

1. **A paper with no readable days whose paper-level date has passed is `ended`**, also on a paper with several
   medicines (where that date may not block as `expired`). If the date was read wrong, the patient corrects one date
   on the card.
2. **A taper's second line** (same name and strength, other instructions, a dose that steps down) counts as "twice on
   the photo" and is not saved; the patient has to add it by hand.
3. **Emptying the last-day field by hand lifts the `ended` block** of a new card. The page no longer suggests it;
   before this work, a tick emptied the field by itself.
4. **A confirmed as-needed card keeps the medicine's stored dose times**, because an empty schedule on the card never
   erases a stored one. The Medications edit form changes a medicine to as-needed without times.
5. **An old short bag can still renew a medicine that has no last day** (Codex C2): its pills are added. By design a
   renewal counts the new days after the old last day because the patient still has the pills, and a medicine with
   no last day has none to move.
6. **One name printed in two strengths, while the list has one medicine of that name** (Task 6's known limit): on a
   dated paper, after the first card renews the medicine, the second card is the same bag; its pills are added by
   hand.
7. **A stored limit that the newer bag no longer states is kept by a plain renewal** (ruling R2's known limit): it
   cannot be told from a limit typed by hand.
8. **A line wrongly marked "twice on the photo"** (ruling R1 as corrected): typing the missing strength in the app
   frees the card only before another card of that name is saved, and on LINE a repeated line is dropped from the
   session at the first Save all or Renew press. So when LINE marks a line 「（照片上重複）」 wrongly, the patient opens
   the list in the app before pressing.
9. **The medicine remembers only its last card's token** (parked): card A, then card B, then card A again on a
   paper with no dispensing date is not refused as the same bag.
10. **The 10 000-pill bound is checked on the server only**: on LINE such a line still shows Renew, and the press
    keeps it as a line to check in the app.
11. **A hardening of the tunnel's proxy** (from the semgrep run): `scripts/line-webhook/nginx.conf` passes the
    visitor's Upgrade header on in two locations (semgrep's findings at `:60` and `:97`, the header lines `:64` and
    `:101`) for WebSockets. It is not exploitable today (the
    app's server speaks no HTTP/2 without TLS), but the proxy could pass the header on only when it says
    `websocket`. The owner decides (it is the proxy work of 15 Nov, not this build).
12. **Still open from 15 Nov:** a course with no readable date starts today (section 18). Keep that, leave the last
    day empty, or have the patient pick the first day?

---

# History: handoff of 2 October 2026

Kept as it was written. Parts of it are out of date (robot app version, SenseVoice, the publishing and
LINE items); the sections above win where they disagree.

Status as of **2 October 2026**. This covers what exists, how the pieces fit, what has been verified, and what is still open. No passwords, keys or tokens are written here; see [Secrets](#secrets) for where they live.

## 1. The system in one picture

```
                    Wi-Fi (same network)
  ┌───────────────────────────────┐            ┌──────────────────────────────────────────┐
  │ Reachy Mini Wireless          │  JPEG      │ Laptop (always on), Docker Compose       │
  │ app: medcare_reachy 0.4.0     │  frames    │ project "medcareai2"                     │
  │  • camera → JPEG, ~15 fps ────┼───────────►│ app  :8001 device API (robot only)       │
  │  • speaker: recorded prompts  │  :8001     │      :8080 web app (browsers)            │
  │  • microphone → SenseVoice    │◄───────────┼─ face/hand/pose ONNX + face recognition  │
  │    on the robot (opt-in)      │  results,  │   + emotion → intake decision → DB       │
  │  • head motion                │  tasks     │ postgres (medcareai2_pgdata volume)      │
  └───────────────────────────────┘            │ backup (nightly dump + face gallery)     │
                                               └───────────────┬──────────────────────────┘
                                                               │ LINE Messaging API (not configured yet)
                                                               ▼
                                                        family members' phones
```

- The **server decides** whether a dose is recorded. The robot is a camera, microphone, speaker and head; it never records a dose itself.
- **No pill identification exists anywhere.** "Taken" means: the right person was recognized, their hand went to their open mouth with a pinch grip, and then pulled away. Records say *observed, pill not verified*.

## 2. Where everything is

| What | Where |
| --- | --- |
| Server + web app source | `C:\medcareai\MedAiCarePlus` (GitHub `Ferdinanzk/MedAiCarePlus`, branch `reachy-integration`) |
| Robot app source | `reachy_app/` in this repository: the Hugging Face space `pearlyjam21/medcare_reachy` at `970c7a3` plus this round's changes (version 0.4.0). `reachy_app/tools/deploy_to_robot.py` copies it onto the robot. |
| Robot app as published | Hugging Face space `pearlyjam21/medcare_reachy`, which still has **0.3.0** |
| Robot app as installed | `/venvs/apps_venv/lib/python3.12/site-packages/medcare_reachy` on the robot (0.4.0, copied by the deploy script) |
| Robot app settings | `~/.medcare_reachy/settings.json` on the robot. Edit it through the settings page at `http://<robot>:8042`, not by hand. |
| Robot speech models | `~/.medcare_reachy/models/` on the robot. They survive app reinstalls. `tts/matcha-icefall-zh-baker/` + `tts/vocos-22khz-univ.onnx` (from the sherpa-onnx `tts-models` / `vocoder-models` releases); `stt/model.int8.onnx` + `stt/tokens.txt` (Hugging Face `csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17`); `stt/silero_vad.onnx` (sherpa-onnx `asr-models` release, fetched by the deploy script). |
| Robot voice prompts | `~/.medcare_reachy/clips/zh-TW/*.wav` (12 files), linked into the app's `bridge/clips/zh-TW` |
| Database | Docker volume `medcareai2_pgdata` |
| Enrolled faces | `models/face_recognition/face_gallery/` (gitignored; personal data) |
| Backups | `backups/nightly`, `backups/weekly` (the backup container must be running) |

Network on 2 Oct 2026 (a phone hotspot, so these addresses can change): laptop `192.168.49.32`, robot `192.168.49.81` (`reachy-mini.local`). The robot's SSH user is `pollen`.

## 3. What was done in this round

1. **"Robot shows Offline / no reminders" fixed.** The web app had moved to port 8080 so it wouldn't clash with the Reachy daemon on 8000, and the robot app's server address had been changed to 8080 too. The device API is on **8001**. The robot's `app_url` is now `http://192.168.49.32:8001`.
2. **Emotion model installed.** `model_fp32.onnx` was copied in and the image rebuilt; `/health` shows `emotion: true`.
3. **Voice prompts recorded on the robot** with Matcha-TTS (Mandarin `zh-baker` voice, so the text was fed in Simplified Chinese). Each prompt was checked by reading it back with SenseVoice. Before this, the robot had no audio files and could not speak reminders.
4. **Vision moved from the robot to the laptop.** On the robot's Raspberry Pi, the six landmark models plus emotion ran at only 2–3 fps. The server refuses to auto-record below 12 fps, so no dose could ever be recorded automatically. Now:
   - **Robot:** streams JPEGs to `POST /api/device/monitor/frame`.
   - **Server:** runs the same models (`app/services/landmarks/`, `landmark_service.py`). Measured at about 29 ms per frame, 15 fps, identity verified, not degraded.
   - **Robot CPU while idle:** fell from about 115% to about 17%.
5. **"I finished" listening** (SenseVoice + silero VAD on the robot):
   - **Consent:** gated by the `robot_microphone` consent. The server sends a `microphone` flag with each task and heartbeat, and the Reachy card in the web app has a switch for it.
   - **Muting:** the robot is muted while it speaks.
   - **Decision:** saying "finished" is a *claim*. If the camera resolves nothing within 8 s, the dose goes to the family as `patient_claim`.
   - **Walking away:** a patient out of sight for 90 s leaves the dose pending.
6. **Robot app restart fixes.** Saving settings used to take over 15 s and could show "stopped" while it was running. Both fixed.
7. **Medication features (2 Oct, afternoon)**, with a database backup taken first in `backups/pre-features-*.dump`:
   - **History and adherence:** history shows past doses only, paged; adherence and streak use date ranges; the weekly summary no longer counts future doses.
   - **Stock:** follows the real dose size, half tablets included. There's an "Add supply" refill record, and refill warnings use days of supply.
   - **Stop/resume:** "Stop medicine" archives instead of deleting history.
   - **Today screen** on the dashboard, with take and skip on the exact dose.
   - **Schedules:** custom dose times and weekdays.
   - **Browser camera:** follows the robot's one-tablet auto-record rule.
8. **Check-in conversations with Reachy (demo).** After the medicines, or with "Talk to Reachy now", the robot chats:
   - The patient's speech becomes text on the robot.
   - The laptop answers with `openrouter/free`.
   - The robot speaks the reply with Matcha.
   - Conversations show on the dashboard and at `/conversations`, with summary, mood and a safety flag.
   
   It needs the "Daily check-ins" switch, which grants four consents. Risk words get a help-line reply and alert all verified family contacts. Robot app files are in the working copy (`bridge/speech.py`, chat mode in `voice.py`, `CHECKIN` state in `session.py`) and still need the deploy script.
9. **Disk-full incident (2 Oct, 14:45).**
   - **Cause:** the C: drive reached 0.8 GB free. Docker's storage went read-only, and an image built at that moment had empty source files.
   - **Recovery:**
     - cleared the pip download cache (11 GB)
     - hard-restarted Docker Desktop
     - pruned the build cache
     - rebuilt the image with `--no-cache`
   - **To watch:** keep an eye on free space. Downloads (~37 GB) and the Conda package cache (~9 GB) are the big remaining items.
10. **OpenRouter key added** to `.env` (`OPENROUTER_API_KEY`, `LLM_MODEL=openrouter/free`), with a $0.001 spend cap. Nothing calls an LLM yet.

11. **Faster check-ins, with timings (2 Oct, evening).**
    - **Model:** reasoning is switched off, and the model is pinned (`LLM_MODEL=inclusionai/ling-3.0-flash-sante:free`) with `openrouter/free` as fallback and an 8 s deadline. Replies went from 2.7–17.6 s, often empty, to about 1.5 s.
    - **Robot app 0.5.0:** hands over speech sooner (0.5 s of silence instead of 0.6 s + a 0.7 s gap) and mutes itself for less time after speaking. It is deployed.
    - **Timings:** each turn stores how long hearing, the model and speaking took. The Conversations page shows them per turn, adds a "Response times (last 7 days)" panel and a CSV download. The data comes from `/api/conversations/metrics/summary`.
    - **Stale chats:** a chat left open (the robot switched off mid-conversation) is closed after 15 minutes as `abandoned`.
12. **Dose videos for family on LINE (opt-in).**
    - **The message:** the "dose taken" LINE message now says how each dose was recorded and the AI's estimate that it was taken (for example `82%（高）`, or "not determined" when the camera saw nothing), and that the AI can't see the pill itself.
    - **The video:** with the patient's consent (Family page → "Dose videos for family", notice `app/legal/video/`), each recorded dose's 10–20 s clip goes along as a LINE video.
    - **Deletion:** the clip is deleted from the laptop once each family member's LINE app has downloaded it or played it to the end, after 24 h in any case, and at once if the switch is turned off.
    - **Needs:** the LINE tunnel (`scripts/line-tunnel.ps1`), because LINE apps download the clip from the laptop.

13. **Self-harm alerts fixed (2 Oct, 23:00).**
    - **The miss:** 「我想自残」 raised no LINE alert. The speech-to-text writes Simplified Chinese, and the keyword list had no 自殘/自傷 at all.
    - **Layer 1, the keyword list:** now checks in Traditional and ignores spaces and punctuation. It was red-teamed against about 180 sentences.
    - **Layer 2, the AI:** a check runs alongside every reply and catches indirect wording such as 一了百了 or 不想拖累孩子. It was verified live on the pinned model.
    - **Layer 3, the backstop:** the end-of-chat summary raises the alert if both earlier layers missed.
    - **Alerts:** one per conversation, and the patient hears the help-line reply.
14. **Robot camera is capped at 10 fps by Pollen's daemon** (`IPC_FPS = 10` in its media_server.py). The server needs 12, so every robot dose goes to family confirmation as "degraded".
    - **Robot app 0.5.1 (deployed):**
      - faster encoding;
      - stall logging on both the robot and the server;
      - the confirmation clip now says 「我沒辦法確定您吃了沒，會請家人幫忙看看。請先別再吃一次喔。」 instead of starting with 「謝謝您」.
    - **To lift the cap:** run `python tools/deploy_to_robot.py --camera-ipc-fps 15`, then restart the daemon in a quiet window. This is not done yet, and the CPU cost at 15 fps hasn't been measured.
    - **The confirmation request** shows the AI's estimate (e.g. `48%（不確定）`) and the measured frame rate.
    - **Dose videos:** with the patient's consent, the clip goes out with the request, whatever the frame rate.
    - **Note:** deploying the robot app stops it. Start it again with `curl -X POST localhost:8000/api/apps/start-app/medcare_reachy` on the robot, then rerun the deploy.

15. **3 Oct, morning: robot app 0.5.2 and day knowledge (deployed).**
    - **The 「嗯」:** Reachy says 「嗯」 about 1 s after the patient stops talking.
    - **Gestures:** the antennas and body move while Reachy thinks, and the antennas while it speaks. Both can be switched off on the robot settings page.
    - **Day knowledge:** replies know the date, time, lunar date, weather (Open-Meteo, 台北 by default, `WEATHER_*` in `.env`) and Taiwan holidays and festivals.
    - **Backup model:** pinned to `apodex/apodex-1.1-mini:free`.
    - **Still to check on the real robot:** how loudly the 「嗯」 leaks back into the microphone (`echo_dropped`, `handover_ms` on turns with `ack_ms`); the gesture log lines `gesture from the pose measured ...`.

The decision table the robot and server now follow:

| Camera | Patient said "finished" | Result |
| --- | --- | --- |
| Clear hand-to-mouth, ≥12 fps, auto-record on, one solid tablet | either | **Recorded as taken**; family gets the batched "taken" message |
| Uncertain event | either | Family asked to confirm (`uncertain_detection` / `auto_record_off` / `degraded`); evidence says whether the patient said they finished |
| Nothing | yes | Family asked to check the pill box (`patient_claim`) |
| Nothing | no, or patient left | Dose left pending; the missed-dose job alerts the family later |

## 4. Verified vs not verified

**Verified:**
- **Server frame endpoint:** tested in a container at 15 fps with an enrolled face photo.
- **Tests:** 305 backend tests pass, and 153 robot app tests pass on the laptop.
- **On the robot:**
  - 0.4.0 runs and heartbeats every 10 s.
  - All 12 clips are present.
  - The speech models load without errors.
  - Restarts are clean.

**Not verified yet (needs a real reminder with a person in front of the robot):**
- That a real reminder sustains about 15 fps over Wi-Fi with the patient in view.
- That a real hand-to-mouth movement is detected. The test photo had no shoulders or hands, so the "whose hand is it" check never ran.
- That SenseVoice hears 「我吃完了」 through the robot's real microphone. The `robot_microphone` consent is still **off**; the patient turns it on.
- The robot app's own test suite run *on the robot*: pytest isn't installed in its apps environment.

## 5. Open items

1. **Watch the first real reminder.** Check the reachy card's camera rate and `docker compose logs -f app` for `monitor/frame` 200s.
2. **Publish the robot app.** Push `reachy_app/` to the Hugging Face space. This needs the owner's go-ahead because the space is public. Until then, **reinstalling or updating the app from Reachy Mini Control puts 0.3.0 back**. In that case, rerun `python tools\deploy_to_robot.py --host <robot-ip>` from the working copy.
3. **Commit and push the server changes** on `reachy-integration`. Many files are uncommitted, including earlier local edits. A new laptop that clones from GitHub won't have them until they are pushed.
4. **LINE.** Fill `LINE_CHANNEL_ACCESS_TOKEN` and `LINE_CHANNEL_SECRET` in `.env`, set the webhook URL in the LINE console, and have family members link and verify. Until then, every family message (taken, confirm, missed) has nowhere to go, and a dose sent for confirmation simply expires after about 2 h.
5. **Clinician review** of the 12 prompt texts in `bridge/clips/manifest.json` (all `pending_clinician_review`).
6. **Stable addresses.** Reserve both IPs in the router/hotspot, or use `reachy-mini.local`. A changed laptop IP means updating `DEVICE_BIND` and the robot's server address.
7. **Backups.** Make sure the `backup` container is running (`docker compose ps`) and set `BACKUP_PASSPHRASE`. The backup folders were empty on 2 Oct.
8. **Legal fill-ins.** `OPERATOR_NAME`, `OPERATOR_CONTACT`, `TUNNEL_PROVIDER`, and the `LLM_PROVIDER*`/`LLM_RETENTION` values are empty. They are required before `APP_ENV=prod`. With `openrouter/free` the provider varies per request, so pin one model if the notice must name the provider.

## 6. Day-to-day operation

- **Laptop:** must stay on and awake, with Docker Desktop started at sign-in. If it is off, the robot cannot see and stops within about 10 s.
- **Robot power:** turn it off with its power switch. "Sleep" in the dashboard keeps the medcare app running, and the app will wake the robot for the next reminder.
- **Is it working?**
  - `http://localhost:8080/health`: everything `true`. `ocr` needs `GEMINI_API_KEY` in `.env` (then scanning works for every account, [docs/OCR.md](docs/OCR.md)); `line` needs the LINE keys.
  - Reachy card: *Online*.
  - Robot settings page `http://<robot>:8042`: `state: running`, `missing_clips: 0`.
- **Test reminder:** Reachy card → *Send test alert*. It uses the first pending or missed dose, and with auto-record on it can change that dose's record.

## Secrets

These are not written in any file in git:

| Secret | Where it lives |
| --- | --- |
| `SECRET_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY` (prescription OCR), LINE keys, `BACKUP_PASSPHRASE` | `.env` (gitignored). **Keep `SECRET_KEY` when moving laptops**: it signs the robot's pairing key. |
| Robot pairing key (`rdv1.…`) | Shown once at pairing; stored only in the robot's `settings.json`. The server keeps only its SHA-256. |
| Robot SSH password | Ask the owner. |
