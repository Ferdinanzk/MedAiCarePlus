# Wednesday demo — 25 November 2026

Both local repositories use branch `DEMO`:

- Server: `C:/medcareai/MedAiCarePlus`.
- Robot: `C:/medcareai/medcare-reachy-0184`, version **0.18.21**.

The previous local work was saved before the demo edits: server baseline
`3fe9467` (including tracked baseline `42ba187`), robot baseline `375cb85`.
Nothing was pushed to GitHub or Hugging Face.

## Demonstration

Press **Eating pill / Use Reachy** or **Demo dose: Acetal 500mg** with the seat
empty. The latest flow waits **30 seconds** from the actual camera search start;
waking and queued time do not consume that window.

| Time | While the patient remains absent |
| --- | --- |
| 0 seconds | Queue the patient's LINE invitation and announce medicine time. |
| 0-10 seconds | Sweep directly left, right, left, right (targets ±40°); then face the seat again. |
| 10-16 seconds | Hold the camera facing the seat and keep checking identity. |
| 16 seconds | Queue another patient LINE reminder and say 「請過來坐在我面前，讓鏡頭看見您的臉，我陪您吃藥。」 |
| 25 seconds | Ask verified family contacts to help remind or accompany the patient. The medicine is still pending. |
| 30 seconds | If still absent, mark pending medicine skipped, close the camera search, give the detailed invitation below, then sleep after speaking. |

The final sentence is: 「我現在還找不到您。請過來坐在我面前，讓鏡頭看見您的臉，
我陪您吃藥。我先休息一下，準備好了再叫小慈，我會起來繼續陪您吃藥。」
The Chinese clip lasts about 17.5 seconds: the absence cutoff remains at 30 seconds,
and the sleep movement follows the completed sentence.

The 25-second family notice asks for help; it does not say the medicine was
skipped. A patient arriving between 25 and 30 seconds can still proceed normally.
That notice is sent once. If a worker restarts after the deadline without sending
the family notice, it queues the final skipped result instead of stale reminders.

A matching face in `verifying` pauses head movement so the second identity check
can finish. A verified identity stops the search speech and absence deadline and
continues medicine checks. Face verification and dose safety remain required.
Acetal uses the same flow. Already-taken doses and those awaiting family
confirmation are preserved. Calling **小慈** after an absence resumes the
waiting medicine task, without entering a conversation. Petting during a
conversation remains enabled.

The former 15-second flow only traversed one side of the long head sweep. During
the 14:55 trial, identity verification completed at 14:55:42.84, after the absence
cutoff at 14:55:41.03. The camera also stayed open during the final speech, allowing
a late green identity display after the task was skipped. This revision uses a
complete ten-second sweep and ends observation before the final speech.

Speech/sweep deployment: robot **0.18.20**, both repositories on **DEMO**, installed
on 23 November and verified at 15:40 Taipei time. Server image:
`medcareai2-app:sweep-voice-20261123`. Packages and
manifest: `C:/medcareai/notes/2026-11-23-sweep-voice/`.
Server rollback image: `medcareai2-app:before-sweep-voice-20261123`.
Robot rollback archive:
`/home/pollen/.medcare_reachy/sweep-voice-20261123-153723/installed-before.tgz`.

All four installed robot files and the server voice file match the prepared packages.
The server reports 16/25/30-second timers and public health HTTP 200. Reachy is
running, can reach the server, and wake detection is armed. Both Chinese clips
match the server text and audio exactly (invitation 5.64 seconds, final 17.47 seconds).
These generic clips are rendered ahead and played from disk without waiting for
a patient-name lookup or the background fetch lock. The previous 16-second
invitation could fall through to the removed Matcha synthesizer and stay silent.
The original autostart timer is restored and active.

Validation for this update: **358 robot tests** and **31 server voice tests** passed,
with one existing server test skipped. Checks include saved speech with blocked
fetching and unavailable synthesis, cancellation when the patient arrives, both
scan edges, the deadline, wake routing, dose intake and motion guards. The prior
30-second timer update also passed 15 isolated PostgreSQL tests; its timers and
notification logic are unchanged in this update.

A movement-only check on the physical robot measured −39.30°, +36.88°, −36.29°,
and +37.25°, with a return toward center (+6.54° immediately after the move).
A subsequent live medicine search at 15:39 also measured about −39°, +37°, −36°,
and +37°. The agent did not create a medicine task or send LINE notifications.
Audible playback and LINE arrival still need the user's observation; the table
describes queue times. Motor movement and speech may finish slightly after their
scheduled start times.

## Medicine camera framing

The latest robot update, **0.18.21**, changes medicine tracking to aim below the
verified face, keeping the face near 30% of the image height so the chest and hands
have room below it. Corrections run at most once per second to let movement and
identity frames settle. During medicine tracking, yaw is limited to ±30° and pitch
to 5° upward through 15° downward. Conversation tracking and the initial search
sweep use their existing behavior. The camera still holds during an intake
candidate, and motor fault guards remain in place.

The old direct face-centering command calculated about 28.6° upward for the high
camera target used in the hardware check. The revised command was capped at 5°
upward, with about 0.95° upward measured on Reachy. A lower target measured 14.91°
downward. All **353 focused robot checks passed**, including geometric framing,
tracking bounds, fault refusal, conversation tracking and dose intake. Actual
patient/chest framing and hand-to-mouth recognition still need a seated trial.

The installed four-file package and deployment record are in
`C:/medcareai/notes/2026-11-23-medicine-framing/`. Robot backup:
`/home/pollen/.medcare_reachy/medicine-framing-20261123-155702/installed-before.tgz`.
The server image, LINE timing, absence speech, and medicine wake flow are unchanged.
Source and installed file hashes match; the robot is connected and idle, wake is
armed, and its original autostart timer is active.

## Complete spoken replies

The server uses `LIVE_PLAY_ALL_REPLIES=1` with `LIVE_ATTENTION=on`. Every generated
reply is forwarded for playback even if the camera loses the patient, they look
away, or a name is being rechecked. Background input filtering still applies:
side conversations do not start a GPT-Live stretch and reach an existing one as
silence. The reply filter and microphone attention filter are independent.

The 16:08 session contained repeated side-talk pauses and a log entry saying a
generated reply was not played. This update removes that attention-based reply
withholding. The normal player still drains the queued audio when GPT-Live pauses.

Validation: all **52 attention tests passed**, including complete audio across a
camera loss and a rejected name, plus background input filtering with this option
on. Another **161 conversation/access/safety checks passed** with the option on.
One existing companion quiet-pause test timed out; the same failure was reproduced
with the unchanged `HEAD` implementation, independently of this update.

The server image is `medcareai2-app:complete-replies-20261123`; rollback image:
`medcareai2-app:before-complete-replies-20261123`. The package, manifest and
idle-guarded deployment helper are in `C:/medcareai/notes/2026-11-23-complete-replies/`.
The current conversation was ended before restarting the server. Robot version
remains **0.18.21**.

## Guardian says the medicine was not taken

When the guardian answers **not taken**, Reachy retries only the denied doses.
It finds the patient again and starts a dose detector session before saying the
family message. The patient must be verified in that session before the message
plays.

| Step | What happens |
| --- | --- |
| 1 | Start the pill detector and verify the patient. |
| 2 | Say 「家人說您這次的藥還沒有吃完喔，我們現在把它吃完吧。」, with the patient's call name when available. |
| 3 | Keep detecting throughout a two-second pause after the message ends. |
| 4 | If no intake has been detected, say the next medicine prompt, such as 「請現在吃第一種藥，Acetal 500mg。」 |

If the patient takes the medicine during the family message or the pause, Reachy
skips the medicine prompt and handles the detector result immediately. A confirmed
intake gets the existing positive acknowledgement: 「太棒了！您把藥吃了，身體會越來越好的！」
If the detector is still evaluating an event when the pause ends, the prompt waits
for its result. An uncertain event follows the existing confidence-based response
and guardian-confirmation flow. The server still decides whether a dose is
recorded.

For the demo, have the guardian answer **not taken**, then take the medicine during
the two-second pause. Check that Reachy acknowledges the intake without asking for
the same medicine again. Also try waiting through the pause: the medicine prompt
should play normally.

## Emotion in the chat after medicine

Today's medication-time emotion observations now feed into the memory used by
both voice and text chat. For example, after a clear sad observation, Reachy can
gently ask: 「你今天吃藥時看起來有點難過，現在還好嗎？」

The observation is a clue about that moment, not a conclusion about the patient's
current mood. Uncertain readings do not become a sadness claim. The patient's
current words take priority, and the chat is instructed not to repeat the question
after they answer or change the subject. These observations stay separate from
lasting personal memory notes and respect the current memory, camera, and
microphone consents.

The server briefly waits for the medication emotion result when the dose session
ends. If storage is slow, the immediate follow-up chat can use the pending result.
For the demo, finish a dose with a clear emotional expression, then check whether
the following chat acknowledges it naturally. A calm or uncertain reading does
not require a special question.

## Activation and recovery

The thirty-second medicine search applies whether `REACHY_DEMO_MODE` is on or off.
That legacy switch now controls the optional immediate LINE invitation when a
medicine visit is manually requested. Install matching server and robot code.
Keep the laptop running with Docker and internet access.

The server stores the initial search deadline and wake-resume state in `reachy_task.detail`.
Notifications use the durable outbox with deduplication. A restart does not reset
the initial countdown. Later guardian-retry searches get fresh timers on the robot.
A new button press supersedes the previous waiting invitation.
Only doses skipped by this absence flow can be restored by the medicine wake;
taken doses stay taken, and the existing dose safety checks run again.

The cutoff has a 250 ms server polling interval and the robot's own timer. Actual
LINE delivery and speech onset also depend on network, service, playback, and
robot startup latency. The patient's LINE account must be linked, and a guardian
must be verified with skipped notifications enabled. The LINE pause switch is
still respected.

Server rollback image: `medcareai2-app:before-demo-20261123`.
Prepared demo image: `medcareai2-app:demo-20261123`.
Robot backup: `/home/pollen/.medcare_reachy/demo-20261123-113054/installed-before.tgz`.
The local deployment helper is
`C:/medcareai/notes/2026-11-23-demo/deploy_robot.py`; its SSH password comes only
from the process environment.

The retry and emotion-memory update was installed on 23 November. The server
passed its health check; robot **0.18.14** restarted, connected to the server,
and was left idle for testing after lunch. Installed files were checked against
the local sources.

For this update, the server rollback image is
`medcareai2-app:before-early-intake-20261123`. The robot backup is
`/home/pollen/.medcare_reachy/early-intake-20261123-114248/installed-before.tgz`.
Its deployment helper, two-file robot archive, and detailed deployment record are
in `C:/medcareai/notes/2026-11-23-early-intake/`.

The universal five-second search update was then deployed as robot **0.18.16**.
Both running processes report a five-second limit, and their installed source
files match the tested local files. The robot is connected and idle.
This update's server rollback image is
`medcareai2-app:before-five-second-search-20261123`, and its robot backup is
`/home/pollen/.medcare_reachy/five-second-search-20261123-123654/installed-before.tgz`.
The deployment record and helper are in
`C:/medcareai/notes/2026-11-23-five-second-search/`.

Setting `REACHY_DEMO_MODE=0` only disables the optional manual LINE invitation;
it does not restore the old long medicine search. To roll back the server image, tag the rollback image as
`medcareai2-app:latest` before recreating. Roll back robot files only while idle,
with the app stopped, then start it again.

## Validation

For the universal five-second search update, **2,053 robot tests passed** with
2 skipped; **429 server tests passed**; and **12 PostgreSQL tests passed** using
temporary tables that cannot send real LINE notifications. They cover scheduled,
manual, missed-dose, and guardian-retry searches, the exact five-second boundary,
queue delays, verification timeout, taken-dose protection, and preserving the
normal dose watch after the patient is found.

The timing tests use a fake robot clock and PostgreSQL temporary tables. No test
notification reaches LINE. They cover deadline boundaries, cancellation on a
verified patient, duplicate requests, restart recovery, recipient filtering,
protection of taken doses, rollback after a refused resume, server-owned task
metadata, and routing a confirmed name call to medicine instead of conversation.

For the retry and emotion-memory update:

- Robot bridge suite: **2,036 passed, 2 skipped**. After adding two more edge
  cases, the focused intake/retry suite passed **103 tests**.
- Server memory/emotion suite: **303 passed**. A broader server run had 840
  passing tests and one unrelated existing live-companion timeout whose fixture
  bypasses the memory builder.
- Regression checks cover intake during the family message, intake during the
  pause, unfinished detection, and a result arriving while the prompt clip is
  fetched. They also cover emotion uncertainty, consent withdrawal, immediate
  chat before storage finishes, and preserving personal memory if the optional
  emotion lookup fails.
- The medication-emotion query was checked against the running PostgreSQL schema
  without changing records.

The physical fifteen-second cutoff and return-to-medicine wake still need a
patient demonstration; automated checks do not establish audible timing or LINE
arrival times on the real network. The guardian-retry pause and emotion follow-up
also remain to be tested on the physical robot after lunch.
