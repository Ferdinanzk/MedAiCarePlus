"""The Reachy card's 「結束對話」 / "End conversation" on a live chat: the one owner of what a press does (19 Dec 2026).

One press ends the chat, always: people talking or not, kept audio still on its way to GPT-Live or not, 小慈 speaking or
not, a medicine step running or not. Until then the press was refused (409) while the patient was speaking, and at the
presentation of 18 Dec 2026 that lasted 42 s and 29 presses: an audience never stops talking, and the part of the rule
about kept audio (27.5 s of it after a wake call) had no limit. What that rule protected is done after the press now,
with nobody waiting for it.

At once (press):
- the chat's outcome is decided, so GPT-Live's voice stops and the microphone is heard no more. A fallback to the text
  chat not yet handed to the robot becomes this ending; an ending already under way (a goodbye) keeps its reason and gets
  the rest of this; a risk already decided is left alone, so the help line is never cut;
- 小慈 is hushed (`flush`), except while she says a reminder: that line plays out;
- the robot gets its `end` as soon as the chat is wrapped up, after ROBOT_END_SECONDS at the latest. Only a risk being
  decided, or words that look like one, may hold it SAFETY_SECONDS longer, for the help line.
Then the words said before the press that no check has read yet (hear_out), transcribed on this server
(side_talk.utterances):
- what GPT-Live had not transcribed (the kept audio, the frames waiting for the sender, and what it was sent since its
  transcript's latest words, UNTRANSCRIBED_SECONDS at most) becomes a turn of the patient's: stored, so the history and
  the summary have it, screened by the keyword list and the risk model, and read against a claim of a dose (_last_words).
  When this server cannot read it, the robot's cloud speech-to-text is asked once (_from_the_cloud). When that fails too,
  or more than that audio was waiting, family are told that the last words could not be checked (_tell_unread);
- what came while 小慈's own voice was in the microphone is nobody's for certain. It is screened apart, judged by the same
  model, and stored only as a risk, as side talk is (_said_over_her). Danger words there always alert family, also when
  they may be hers: none of her lines holds any, nor did one of the 1,414 replies she gave from 18 Nov to 19 Dec 2026;
- the side talk the server's listener was hearing, which it alone screens (_side_talk_risk);
- GPT-Live calls its emergency_alert tool for a fall or a call for help, which no risk label covers. For words of the last
  HELP_WORDS_SECONDS the press may have come first, so the safety model is asked (conversation.needs_help), and family get
  that tool's alert.
The chat's wrap-up waits WORDS_SECONDS for them. Words that come later (the one transcription worker was busy) are still
stored and screened, and family still alerted; the post-chat work waits for them (after_chat.track_reading), and a stopping
server for SETTLE_SECONDS (settle). They are in memory alone: no sound of a patient's is ever stored.
Medicine is left as any ending of the chat leaves it: a note to family or an alert still running finishes, a camera watch
without a result goes to family, and a claim of a dose reaches family, also one GPT-Live had taken but not recorded yet
(LiveRelay._claim_at_end). But from the press on no dose is recorded before the last words were read, nor when they say
anything but goodbye or the claim again (claims_stand, the one owner of that). A reminder the chat came for and had not
said goes by LINE.

Every press writes one INFO line: taken or not, why, and how long until 小慈 was told and the chat had ended."""

import asyncio
import collections
import dataclasses
import logging
import time

from zhconv import convert

from app.database import get_pool
from app.services import after_chat, conversation, reminders, side_talk, speech_to_text, tool_intents

log = logging.getLogger(__name__)

REASON = "ended_on_web"          # the conversation's end reason
NO_MORE_WORDS = ("access_withdrawn", "access_unverified")   # endings after which nothing more of the patient's is read
ROBOT_END_SECONDS = 2.0
SAFETY_SECONDS = 4.0             # the risk model's own time (conversation.RISK_DEADLINE_SECONDS)
WORDS_SECONDS = 8.0              # the wrap-up waits this long for the last words (27 s of audio: about 2 s here)
CLAIM_WORDS_SECONDS = 10.0       # ... and a dose still to be recorded this long from the press
SETTLE_SECONDS = 6.0             # a server that stops waits this long for them (Docker kills it after 10 s)
SENT_KEEP_SECONDS = 10.0         # audio kept from before the latest words of GPT-Live's transcript
UNTRANSCRIBED_SECONDS = 120.0    # ... and at most this much in all, however far behind the transcript is
TRANSCRIPT_SLACK_SECONDS = 0.3   # an utterance GPT-Live's transcript covers but for this much is not read again
HEARD_SECONDS = 30.0             # the microphone as it came, for what was said over 小慈's voice (a long reminder, a reply)
HEARD_BYTES = int(HEARD_SECONDS + 2) * side_talk.RATE * 2   # PCM16, and a little for frames that come in a burst
HELP_WORDS_SECONDS = 6.0         # GPT-Live's tool call for the patient's words comes within this (INTENT_WAIT_SECONDS)
UNREAD_TEXT = ("ℹ️ {name} 與小慈的聊天剛才從網頁結束了，但系統無法確認 {name} 最後說的幾句話。請聯絡關心一下；如有立即危險請撥 119。\n"
               "ℹ️ {name}'s chat with Xiao Ci was just ended on the web page, but the last words {name} said could not be "
               "checked. Please contact them; in an emergency call 119.")
OVER_HER = {"zh-TW": "（小慈說話時麥克風聽到的，裡面可能有小慈自己的聲音）{text}",
            "en": "(heard while Xiao Ci was speaking; her own voice may be in it) {text}"}


class EchoFrame(bytes):
    """A microphone frame with 小慈's own voice in it: from a robot that does not cancel it, or while the relay's own line
    plays (the one rule for it: ReplyInterruption.microphone_echo). GPT-Live gets it as it is; the last words, which
    would be stored as the patient's, have silence there, as the listener does, and _said_over_her screens it."""


class MicrophoneAudio:
    """The microphone's last HEARD_SECONDS as it came, in memory, each frame with whether 小慈's voice was in it. Never
    more than that much audio either, from a robot that sends faster than real time: the newest stays."""

    def __init__(self):
        self._frames: collections.deque = collections.deque()   # (the relay's clock, PCM16, echo)
        self._bytes = 0

    def add(self, now: float, pcm: bytes, echo: bool) -> bytes:
        """The frame as the rest of the chat gets it."""
        kept = pcm[-HEARD_BYTES:]
        self._frames.append((now, kept, echo))
        self._bytes += len(kept)
        while self._bytes > HEARD_BYTES or now - self._frames[0][0] > HEARD_SECONDS:
            self._bytes -= len(self._frames.popleft()[1])
        return EchoFrame(pcm) if echo else pcm

    def over_her(self) -> tuple[bytes, float, float]:
        """The audio, and the seconds of it her voice is first and last in; no audio when it is in none of it."""
        at, hers = 0.0, []
        for _, pcm, echo in self._frames:
            if echo:
                hers += [at, at + _seconds(pcm)]
            at += _seconds(pcm)
        return (b"".join(pcm for _, pcm, _ in self._frames), hers[0], hers[-1]) if hers else (b"", 0.0, 0.0)


class SentAudio:
    """The audio the running GPT-Live session was sent and has not transcribed yet (18 Dec 2026: people talking without a
    pause, and the transcript far behind them), and how far its transcript has come, both in seconds of that session's
    input (its transcript times count from the first audio sent)."""

    def __init__(self):
        self.restart()

    def restart(self) -> None:
        """A new session: its input starts at 0."""
        self.frames: collections.deque = collections.deque()   # (the second it ends at, PCM16)
        self.seconds = self.transcribed = self._dropped = 0.0   # _dropped: the cap took sound up to there

    def sent(self, pcm: bytes) -> None:
        self.seconds += _seconds(pcm)
        self.frames.append((self.seconds, pcm))
        while self.frames:
            at, oldest = self.frames[0]
            full = self.seconds - at >= UNTRANSCRIBED_SECONDS
            if not full and at > self.transcribed - SENT_KEEP_SECONDS:
                return
            self.frames.popleft()
            if full and _sounds(oldest):
                self._dropped = at

    @property
    def covered(self) -> float:
        """What ends before this second is in the transcript."""
        return self.transcribed + TRANSCRIPT_SLACK_SECONDS

    @property
    def lost(self) -> bool:
        """Sound the transcript does not cover is kept no more."""
        return self._dropped > self.covered

    def heard(self, event) -> None:
        end = event.end_ms if event.end_ms is not None else event.start_ms
        if end is not None:
            self.transcribed = max(self.transcribed, end / 1000)


def press(relay) -> bool:
    """The button was pressed for this chat. True: it ends (by this press, or it was ending already). False: it has
    just been handed to today's text chat, which the caller ends in the database."""
    outcome = relay.outcome
    if outcome is not None and outcome.kind == "fallback" and relay.web_end is None:
        if relay.handed_over:
            return False
        relay.outcome = dataclasses.replace(outcome, kind="end", reason=REASON)
    elif outcome is None:   # decided first: whatever fails below, the chat ends
        relay._finish("end", REASON)
    elif relay.web_end is not None or relay._risk is not None or relay._over_notified:
        log.info("End conversation pressed on live chat %s: taken, it is ending already (%s)", relay.conversation_id,
                 outcome.reason)
        return True
    relay.web_end = WebEnd(relay, outcome)
    return True


class WebEnd:
    """What one press does. Built at the press, with no await, from what the relay holds at that moment."""

    def __init__(self, relay, before=None):
        """before: the ending or the fallback that was under way."""
        now = relay.clock()
        self._at = time.monotonic()
        self._state = self._describe(relay, before)
        self._told_after: float | None = None
        self._read = ""                         # how the last words were read, for the log
        self._kept = False                      # last words were stored
        self._told_unread = False               # ... or could not be read, and family hear of it
        self._heard_out = False                 # every word said before the press was judged
        self._fresh = now - relay._heard_at <= HELP_WORDS_SECONDS
        # A claim of a dose GPT-Live had taken, with its record still to come: the chat's end makes it (_claim_at_end)
        self.claim = relay._claim_taken if relay.medicine_busy() else None
        self._paused = relay._phase == "paused"   # GPT-Live hears nothing then, so the listener screens every word
        self._engaged = not self._paused and relay._gate_open()   # what is said goes to GPT-Live: to a cloud model too
        sent = list(relay._sent_audio.frames) if not self._paused else []
        for_live = relay._phase in ("starting", "running")   # else the kept audio is as the microphone heard it
        kept = relay._pre_roll if for_live or self._engaged else ()
        frames = [*(pcm for _, pcm in sent), *kept, *(pcm for pcm, _ in relay._outbound)]
        audio = b"".join(bytes(len(pcm)) if isinstance(pcm, EchoFrame) else pcm for pcm in frames)
        self._for_live = b"".join(frames) if for_live else None   # as GPT-Live was to hear it (_from_the_cloud)
        # Where that audio begins in the session's input, to leave out what its transcript covers (_last_words)
        self._begins = sent[0][0] - _seconds(sent[0][1]) if sent else relay._sent_audio.seconds
        # ... and the second of it the robot last reported the patient speaking (robots before 0.9.0 never do)
        voice = now if relay._barge.speaking or not relay.companion else relay._barge.last_voice
        self._spoke = self._begins + _seconds(audio) - (now - voice)
        over, *self._hers = relay._microphone_audio.over_her()
        listening = relay._side is not None and relay._gate is not None and not relay._shadow
        if before is not None and before.reason in NO_MORE_WORDS:
            audio, over, listening, self._spoke = b"", b"", False, 0.0
        self._hushed = asyncio.create_task(self._hush(relay, now < relay._speaking_until))
        self._letting_go = asyncio.create_task(self._let_go(relay))
        self._utterances = asyncio.create_task(side_talk.utterances(audio)) if audio else None
        self._over_her = asyncio.create_task(side_talk.utterances(over)) if over else None
        self._side_talk = asyncio.create_task(relay._side.finish()) if listening else None
        # Judging them waits until GPT-Live has sent its last transcript; from the press on, the summary waits for it, and
        # a stopping server (settle) for it and for the chat's own end, which alerts family of a risk found in time
        self._drained, self._over = asyncio.Event(), asyncio.Event()
        _in_background(self._over.wait())
        if relay._wrapping:   # its wrap-up is past that already
            self._drained.set()
        self._hearing = _in_background(self._hear(relay))
        after_chat.track_reading(relay.conversation_id, self._hearing)
        # Whether a dose may still be recorded: in doubt until the last words were read
        self._doubt = False
        loop = asyncio.get_running_loop()
        self._claims: asyncio.Future = loop.create_future()
        loop.call_later(CLAIM_WORDS_SECONDS, self._decide_claims, False)
        if relay.tools is not None:
            relay.tools.record_gate = self.claims_stand

    @staticmethod
    def _describe(relay, before) -> str:
        """What ran at the press, for the log: states and numbers only."""
        kept = _seconds(b"".join(relay._pre_roll)) if relay._phase == "starting" else 0.0
        under_way = "" if before is None else "handed to the text chat" if before.kind == "fallback" else "ending already"
        return ", ".join(part for part, true in (
            (f"GPT-Live {relay._phase}", True), (f"{under_way} ({before and before.reason})", under_way),
            (f"{kept:.1f} s of kept audio not sent yet", kept), ("somebody speaking", relay.patient_speaking()),
            ("小慈 speaking", relay._segment is not None or relay._robot_playing),
            ("a medicine step or a reminder under way", relay.medicine_busy())) if true)

    # ── the robot ─────────────────────────────────────────────────────────────────────────────────────────────

    async def _hush(self, relay, reminding: bool) -> None:
        if not reminding:
            await relay._to_robot({"type": "flush"})

    async def _let_go(self, relay) -> None:
        """The robot never waits longer for its `end`, whatever the wrap-up still does. Closing GPT-Live alone takes
        about 2 s, so the last words may be read before the wrap-up comes to them: when they look like a risk, the robot
        stays for the help line."""
        await asyncio.sleep(ROBOT_END_SECONDS)
        ends = time.monotonic() + SAFETY_SECONDS
        while (relay._hit_at is not None or relay._judging_cut_off or self._looks_like_a_risk()) \
                and time.monotonic() < ends:
            await asyncio.sleep(0.1)
        if relay._risk is None:   # else the help line goes first (_end_blocked)
            await self.tell_robot(relay, relay.outcome.reason, False)

    def _looks_like_a_risk(self) -> bool:
        """The keyword screen of what was read so far, until it was judged (_hear)."""
        words = [read["text"] for task in (self._utterances, self._over_her, self._side_talk)
                 if task is not None and task.done() and not task.cancelled() and task.exception() is None
                 for read in task.result() or () if read.get("text")]
        return not self._heard_out and conversation.screen(" ".join(words)) is not None

    async def tell_robot(self, relay, reason: str, risk: bool) -> None:
        """The robot's `end`, once."""
        if self._told_after is None:
            self._told_after = time.monotonic() - self._at
            await relay._to_robot({"type": "end", "reason": reason, "risk": risk})

    # ── the words already said ────────────────────────────────────────────────────────────────────────────────

    async def hear_out(self, relay) -> None:
        """The wrap-up, once GPT-Live is closed and what it still sent was handled (LiveRelay._drain_ending): the words
        said before the press are judged, for WORDS_SECONDS at most; later ones go on without it. Never raises."""
        await self._hushed   # before any `end`
        self._drained.set()
        if relay._risk is not None:
            return   # GPT-Live's last words were a risk: the help line now
        await asyncio.wait({self._hearing}, timeout=WORDS_SECONDS)
        if not self._hearing.done():
            log.warning("live chat %s: the last words before End conversation are not read yet; the chat ends, and they "
                        "are still stored and screened", relay.conversation_id)

    async def _hear(self, relay) -> None:
        await self._drained.wait()
        for check in (self._last_words, self._said_over_her, self._side_talk_risk):
            try:
                await check(relay)
            except Exception:
                self._doubt = True
                log.exception("live chat %s: judging what was said before End conversation failed (%s)",
                              relay.conversation_id, check.__name__)
        self._heard_out = True
        claim = relay._claim_run   # its record may wait at the gate; GPT-Live's last transcript counts for it too
        self._decide_claims(not self._doubt and (claim is None or relay._claim_stands(claim)))
        if self._over.is_set():
            log.info("live chat %s: the last words before End conversation were read %.1f s after it",
                     relay.conversation_id, time.monotonic() - self._at)
        if relay._risk is None and (self._fresh or self._kept):
            self._judge_soon(relay, self._call_for_help(relay))
        if relay._reminder is not None:
            _in_background(self._reminder(relay))

    async def claims_stand(self) -> bool:
        """Whether a dose the patient said they took may be recorded after the press (ToolRegistry.record_gate)."""
        return await asyncio.shield(self._claims)

    def _decide_claims(self, stand: bool) -> None:
        if not self._claims.done():
            self._claims.set_result(stand)

    @staticmethod
    def _judge_soon(relay, check) -> None:
        """A model's check, which the post-chat work waits for and the chat's end does not."""
        after_chat.track_risk_check(relay.conversation_id, _in_background(check))

    async def _spans(self, relay, reading: asyncio.Task | None) -> list[dict] | None:
        """What this server read, in Traditional, however long that takes; None when it could not read it."""
        try:
            spans = await reading if reading is not None else []
            why = "no speech models here"
        except Exception as error:
            spans, why = None, type(error).__name__
        if spans is None:
            log.warning("live chat %s: audio from before End conversation went unread on this server (%s)",
                        relay.conversation_id, why)
            return None
        return [{**span, "text": _written(relay, span["text"])} for span in spans]

    async def _from_the_cloud(self, relay) -> list[dict] | None:
        """The words GPT-Live had not transcribed, from the speech-to-text the robot's listener uses. It is the same
        company's, asked once, and gets only what GPT-Live was sent or about to be sent: side talk is silence there. None
        when that fails too; no words when nobody spoke."""
        if self._spoke <= relay._sent_audio.covered:
            return []
        if self._for_live is None or not (key := speech_to_text.cloud_key()):
            return None
        skip = max(0, round((relay._sent_audio.transcribed - self._begins) * side_talk.RATE)) * 2
        pcm = self._for_live[skip:]
        if not _sounds(pcm):
            return []
        try:
            text = (await speech_to_text.transcribe(pcm, relay.language, key))["text"]
        except speech_to_text.SttFailed:   # logged there
            return None
        return [{"start": 0.0, "end": float("inf"), "text": _written(relay, text)}] if text.strip() else []

    def _unread(self, relay) -> None:
        """Nobody could read what the patient said last: no dose is recorded from it, and family hear of it, once."""
        self._doubt = True
        if self._told_unread:
            return
        self._told_unread = True
        log.error("live chat %s: the patient's last words before End conversation could not be read; family are told",
                  relay.conversation_id)
        _in_background(self._tell_unread(relay))

    async def _tell_unread(self, relay) -> None:
        await self._over.wait()   # the chat's end writes conversation.live
        try:
            async with get_pool().acquire() as conn, conn.transaction():
                await conn.execute(
                    "UPDATE conversation SET live = COALESCE(live, '{}'::jsonb) || '{\"last_words\": \"unread\"}'::jsonb "
                    "WHERE conversation_id = $1::uuid", relay.conversation_id)
                if relay._risk is None:   # else they were told to call already
                    await conversation.tell_family(conn, relay.u_id, UNREAD_TEXT.format(name=relay.device["name"]),
                                                   f"last_words_unread:{relay.conversation_id}")
        except Exception:
            log.exception("live chat %s: telling family that the last words were not read failed", relay.conversation_id)

    async def _last_words(self, relay) -> None:
        spans = await self._spans(relay, self._utterances)
        if spans is None:
            spans = await self._from_the_cloud(relay)
        if spans is None or (relay._sent_audio.lost and self._spoke > relay._sent_audio.covered):
            self._unread(relay)
        spans = [span for span in spans or () if self._begins + span["end"] > relay._sent_audio.covered]
        self._read = f"; last words read after {time.monotonic() - self._at:.1f} s, {len(spans)} utterances kept"
        if not spans:
            self._kept = bool(relay._wake_words)
            await relay._store_wake_words()   # a wake call's words that never reached GPT-Live: the server knows them
            return
        relay._wake_words = None   # they are in the audio
        self._doubt = self._doubt or not all(
            tool_intents.closes(span["text"]) or tool_intents.claims_again(span["text"]) for span in spans)
        words = " ".join(span["text"] for span in spans)
        # One sentence may be half in GPT-Live's transcript and half here (「我不想」, 「活了」)
        kind = conversation.screen(words) or (conversation.screen(f"{relay._heard} {words}") if self._fresh else None)
        turn_id = None
        for store in (relay._store_groups, lambda: relay.take_words(words)):   # what was said before them first
            try:
                turn_id = await store()
            except Exception:
                log.exception("live chat %s: storing the last turns failed%s", relay.conversation_id,
                              "; family are still alerted" if kind else "")
        self._kept = turn_id is not None
        if kind is not None:
            await relay.block("last_words", kind=kind, quote=_risky(spans), turn_id=turn_id)
        elif turn_id is not None and relay._risk is None:
            relay._judge_later(turn_id, words)

    async def _said_over_her(self, relay) -> None:
        """Speech in the microphone together with 小慈's own voice. Whose words they are nobody can say, so any of it
        leaves a claim of a dose in doubt, and it is stored only as a risk: rather one alert too many than one lost."""
        starts, ends = self._hers
        spans = await self._spans(relay, self._over_her)
        if spans is None:   # never for the cloud: side talk may be in it
            self._unread(relay)
        spans = [span for span in spans or () if span["end"] > starts]
        if not any(span["start"] < ends for span in spans):
            return
        self._doubt = True
        text = " ".join(span["text"] for span in spans)   # a sentence may go on after her voice
        kind = conversation.screen(text)
        if relay._risk is not None:
            return
        if kind is not None:
            await relay._side_risk(_risky(spans), kind)
        elif self._engaged:
            self._judge_soon(relay, self._judge_over_her(relay, text))

    async def _judge_over_her(self, relay, text: str) -> None:
        """The models' checks that every turn of the patient's gets."""
        history = [{"role": "patient", "text": OVER_HER[relay.language].format(text=text)}]
        try:
            hers = [{"role": "reachy", "text": relay._reachy.text}] if relay._reachy is not None else []   # not stored yet
            history = [*await relay._history(), *hers, *history]
            kind, _ = await conversation.classify_risk(history, relay.language, late=True)
            if kind is not None:
                await relay._side_risk(text, kind)
                return
        except Exception:
            log.exception("live chat %s: the risk check of what was said over 小慈's voice failed", relay.conversation_id)
        await self._call_for_help(relay, history)

    async def _side_talk_risk(self, relay) -> None:
        for event in await self._side_talk if self._side_talk is not None else ():
            if event["kind"] == "segment" and (event.get("side") or self._paused) and relay._risk is None:
                kind = conversation.screen(event["text"])
                if kind is not None:
                    await relay._side_risk(event["text"], kind)

    async def _call_for_help(self, relay, history: list[dict] | None = None) -> None:
        if relay.tools is None:   # without the agent's tools GPT-Live has no emergency_alert either
            return
        try:
            history = history or await relay._history()
            last = next((turn["text"] for turn in reversed(history) if turn["role"] == "patient"), None)
            needed = await conversation.needs_help(history, relay.language) if last else False
            if needed:
                log.warning("live chat %s: the last words before End conversation call for help; family alerted",
                            relay.conversation_id)
                await relay.tools.backend.emergency_alert("high", f"「{last}」")
            elif needed is None:
                log.error("live chat %s: the model never judged whether the last words before End conversation call "
                          "for help", relay.conversation_id)
        except Exception:
            log.exception("live chat %s: the check of the last words for a call for help failed", relay.conversation_id)

    async def _reminder(self, relay) -> None:
        try:
            if relay._reminder_task is not None:
                await asyncio.wait({relay._reminder_task}, timeout=WORDS_SECONDS)
            await reminders.chat_ended_first(str(relay._reminder.get("reminder_id") or ""))
        except Exception:
            log.exception("live chat %s: the reminder it came for could not go by LINE", relay.conversation_id)

    # ── the end ───────────────────────────────────────────────────────────────────────────────────────────────

    async def end_anyway(self, relay) -> None:
        """The relay failed while it ended the chat: no text chat goes on, and the conversation ends in the database."""
        await self.tell_robot(relay, REASON, False)
        try:
            await relay._end_row(REASON, {**relay._live_summary(None), "fallback_reason": "error"})
        except Exception:
            log.exception("live chat %s: ending it after End conversation failed; the after-chat sweep closes it",
                          relay.conversation_id)

    def close(self, relay) -> None:
        """The chat is over: the press's line in the log. What is still being read goes on (_hear)."""
        self._letting_go.cancel()
        self._drained.set()
        self._over.set()
        told = "never told" if self._told_after is None else f"told to stop after {self._told_after:.1f} s"
        log.info("End conversation pressed on live chat %s: taken (%s); 小慈 %s, the chat ended after %.1f s%s%s",
                 relay.conversation_id, self._state, told, time.monotonic() - self._at,
                 " as a risk" if relay._risk is not None else "", self._read or "; the last words are still being read")


async def settle(seconds: float = SETTLE_SECONDS) -> None:
    """The server stops (main.lifespan), and the last words exist in its memory alone: wait for them and their checks."""
    ends = time.monotonic() + seconds
    while waiting := {task for task in _background.union(*after_chat._risk_checks.values()) if not task.done()}:
        if time.monotonic() >= ends:
            log.error("the server stops with %d checks of patients' last words unfinished", len(waiting))
            return
        await asyncio.wait(waiting, timeout=max(0.0, ends - time.monotonic()))


_background: set = set()


def _in_background(coro) -> asyncio.Task:
    """It outlives the chat; the reference keeps the task from being garbage-collected mid-run."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


def _risky(spans: list[dict]) -> str:
    """What family's alert quotes (its first 120 characters): the utterance that is the risk, else all of them."""
    return next((span["text"] for span in spans if conversation.screen(span["text"])),
                " ".join(span["text"] for span in spans))


def _written(relay, text: str) -> str:
    return convert(text, "zh-tw") if relay.language == "zh-TW" else text


def _sounds(pcm: bytes) -> bool:
    """Anything but the silence that side talk and the relay's own lines are sent as."""
    return bool(pcm.strip(b"\0"))


def _seconds(pcm: bytes) -> float:
    return len(pcm) / 2 / side_talk.RATE   # PCM16: two bytes a sample
