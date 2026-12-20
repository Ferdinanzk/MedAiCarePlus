"""The server's own listener for the attention gate (services/side_talk.py): the name spotter's events, utterances
from the voice detector with their transcript, Reachy's echo heard as silence, the side-talk share of an utterance,
frames dropped rather than waited for, and no listener without the models. The models are fakes; the measured runs
with the real ones are in models/attention/SOURCE.md."""

import asyncio
import time
from pathlib import Path

import numpy as np

from app.services import side_talk

MARK = 20000   # a PCM16 level the fake spotter takes for the name


def _pcm(level: int, ms: int = 40) -> bytes:
    return np.full(16 * ms, level, dtype="<i2").tobytes()


class _Stream:
    """The spotter's stream: accept_waveform(rate, samples) keeps the samples until they are decoded."""

    def __init__(self):
        self.samples = []

    def accept_waveform(self, rate, samples):
        assert rate == side_talk.RATE
        self.samples.append(np.array(samples))


class FakeKws:
    """Spots the name when a frame it decodes peaks at MARK."""

    def __init__(self):
        self.heard = []

    def create_stream(self):
        return _Stream()

    def is_ready(self, stream):
        return bool(stream.samples)

    def decode_stream(self, stream):
        self.heard.append(stream.samples.pop(0))

    def get_result(self, stream):
        return "小慈" if self.heard and float(np.max(np.abs(self.heard[-1]))) >= MARK / 32768 - 1e-6 else ""

    def reset_stream(self, stream):
        pass


class FakeSegment:
    def __init__(self, start, samples):
        self.start, self.samples = start, samples


class FakeVad:
    """Speech is any window above 0.01; an utterance ends after 5 quiet windows."""

    def __init__(self):
        self.fed, self.out, self.start, self.buffer, self.quiet = 0, [], None, [], 0

    def accept_waveform(self, window):
        loud = float(np.max(np.abs(window))) > 0.01
        if loud:
            if self.start is None:
                self.start, self.buffer = self.fed, []
            self.quiet = 0
        if self.start is not None:
            self.buffer.append(window)
            if not loud:
                self.quiet += 1
                if self.quiet >= 5:
                    self.out.append(FakeSegment(self.start, np.concatenate(self.buffer)))
                    self.start, self.buffer = None, []
        self.fed += len(window)

    def flush(self):
        if self.start is not None:
            self.out.append(FakeSegment(self.start, np.concatenate(self.buffer)))
            self.start, self.buffer = None, []

    def is_speech_detected(self):
        return self.start is not None

    def empty(self):
        return not self.out

    @property
    def front(self):
        return self.out[0]

    def pop(self):
        self.out.pop(0)


class FakeModels:
    def __init__(self, names=True, words=True):
        self.kws = FakeKws() if names else None
        self.words_on = words
        self.transcribed = []
        self.kws_lock = side_talk.threading.Lock()

    @property
    def names(self):
        return self.kws is not None

    @property
    def words(self):
        return self.words_on

    def new_vad(self):
        return FakeVad()

    def transcribe(self, samples):
        self.transcribed.append(samples)
        return {"text": "哈哈哈，太好笑了", "lang": "zh", "emotion": "HAPPY", "event": "Laughter", "ms": 5}


def _drain(listener, events=None, wait=2.0):
    events = [] if events is None else events
    ends = time.monotonic() + wait
    while time.monotonic() < ends:
        events += listener.poll()
        if listener._frames.empty() and side_talk._decode_pool._work_queue.empty():
            time.sleep(0.05)
            events += listener.poll()
            break
        time.sleep(0.01)
    return events


def test_a_name_is_an_event_on_the_relays_clock_and_reachys_echo_is_never_one():
    models = FakeModels(words=False)
    listener = side_talk.SideTalk(models)
    try:
        listener.feed(_pcm(MARK), 100.0, echo=True, side=True)     # Reachy itself saying 小慈: heard as silence
        listener.feed(_pcm(0), 100.04, echo=False, side=True)
        listener.feed(_pcm(MARK), 100.08, echo=False, side=True)   # someone saying it
        events = _drain(listener)
    finally:
        listener.close()
    assert [(event["kind"], event["word"], event["at"]) for event in events] == [("name", "小慈", 100.08)]
    assert float(np.max(np.abs(models.kws.heard[0]))) == 0.0     # the echo frame reached the spotter as zeros


def test_an_utterance_is_transcribed_with_its_times_and_whether_it_was_side_talk():
    models = FakeModels(names=False)
    listener = side_talk.SideTalk(models)
    now = 200.0
    try:
        for index in range(50):                                    # 2 s of speech, the first 0.4 s engaged
            now += 0.04
            listener.feed(_pcm(3000), now, echo=False, side=index >= 10)
        for _ in range(10):                                        # 0.4 s of quiet ends it
            now += 0.04
            listener.feed(_pcm(0), now, echo=False, side=True)
        events = _drain(listener)
    finally:
        listener.close()
    (event,) = [event for event in events if event["kind"] == "segment"]
    assert event["side"] is True and event["text"] == "哈哈哈，太好笑了" and event["event"] == "Laughter"
    assert 199.9 <= event["start"] <= 200.2 and 201.9 <= event["end"] <= 202.4
    assert len(models.transcribed) == 1


def _until(check, wait=2.0):
    ends = time.monotonic() + wait
    while not check() and time.monotonic() < ends:
        time.sleep(0.01)
    return check()


def test_it_is_hearing_from_an_utterance_until_its_segment_is_polled():
    """The relay's patient_speaking asks it (a reminder waits)."""
    models = FakeModels(names=False)
    release = side_talk.threading.Event()
    transcribe = models.transcribe
    models.transcribe = lambda samples: (release.wait(5), transcribe(samples))[1]   # the transcription takes a moment
    listener = side_talk.SideTalk(models)
    now = 300.0
    try:
        assert listener.hearing() is False
        for _ in range(25):                                        # 1 s of speech: an utterance under way
            now += 0.04
            listener.feed(_pcm(3000), now, echo=False, side=True)
        assert _until(lambda: listener._frames.empty() and listener._speaking)
        assert listener.hearing() is True
        for _ in range(10):                                        # 0.4 s of quiet ends it: transcribed now
            now += 0.04
            listener.feed(_pcm(0), now, echo=False, side=True)
        assert _until(lambda: listener._frames.empty() and not listener._speaking)
        assert listener.hearing() is True and listener._pending   # still being transcribed
        release.set()
        assert _until(lambda: not listener._pending)
        assert listener.hearing() is True                          # its segment waits for the relay's poll
        assert [event["kind"] for event in listener.poll()] == ["segment"]
        assert listener.hearing() is False
    finally:
        release.set()
        listener.close()


def test_finishing_ends_the_utterance_under_way_and_returns_its_segment():
    """End conversation on the web page (live_web_end): nobody has to stop talking for their words to be screened."""
    listener = side_talk.SideTalk(FakeModels(names=False))
    now = 400.0
    try:
        for _ in range(25):                                        # 1 s of speech, and it goes on
            now += 0.04
            listener.feed(_pcm(3000), now, echo=False, side=True)
        (event,) = asyncio.run(listener.finish())
        assert event["kind"] == "segment" and event["side"] is True and 399.9 <= event["start"] <= 400.2
        assert listener.hearing() is False and listener._closed
    finally:
        listener.close()


def test_finishing_never_loses_an_utterance_that_waits_behind_other_work():
    """One worker transcribes for every chat: the chat has long ended and closed its listener when this one's turn
    comes, and its words still come out (19 Dec 2026, a review: they were thrown away after 3 s)."""
    release = side_talk.threading.Event()
    busy = side_talk._decode_pool.submit(release.wait, 5)           # somebody else's long transcription
    listener = side_talk.SideTalk(FakeModels(names=False))

    async def scenario():
        for index in range(25):
            listener.feed(_pcm(3000), 500.0 + index * 0.04, echo=False, side=True)
        finishing = asyncio.create_task(listener.finish())
        await asyncio.sleep(0.1)
        listener.close()                                            # the relay's end (LiveRelay.run)
        await asyncio.sleep(0.1)
        assert not finishing.done()
        release.set()
        return await asyncio.wait_for(finishing, 5)

    try:
        assert [event["kind"] for event in asyncio.run(scenario())] == ["segment"] and busy.done()
        assert listener._closed and _until(lambda: not listener._thread.is_alive())
    finally:
        release.set()


def test_finishing_a_listener_whose_queue_is_full_still_ends_its_utterance():
    models, release = FakeModels(names=False), side_talk.threading.Event()
    new_vad = models.new_vad
    models.new_vad = lambda: (release.wait(5), new_vad())[1]        # its thread is 10 s of frames behind
    listener = side_talk.SideTalk(models)

    async def scenario():
        for index in range(side_talk.QUEUE_FRAMES + 5):
            listener.feed(_pcm(3000), 600.0 + index * 0.04, echo=False, side=True)
        finishing = asyncio.create_task(listener.finish())
        await asyncio.sleep(0.1)
        release.set()
        return await asyncio.wait_for(finishing, 5)

    assert [event["kind"] for event in asyncio.run(scenario())] == ["segment"]


def test_the_utterances_of_a_stretch_of_audio(monkeypatch):
    """The last words of a chat (live_web_end): each utterance with its place in the audio, the one cut off at the end
    too; the ones without words are left out; None without the models."""
    said = iter(["我頭暈", "", "救"])
    models = side_talk.Models.__new__(side_talk.Models)
    models.recognizer, models.vad_config = object(), object()
    models.new_vad, models.transcribe = FakeVad, lambda samples: {"text": next(said)}
    monkeypatch.setattr(side_talk.Models, "_instance", models)
    pcm = (_pcm(0, 500) + _pcm(3000, 1000) + _pcm(0, 500) + _pcm(3000, 300) + _pcm(0, 500) + _pcm(3000, 400))
    spans = asyncio.run(side_talk.utterances(pcm))
    assert [span["text"] for span in spans] == ["我頭暈", "救"]
    assert 0.4 <= spans[0]["start"] <= 0.55 and 1.4 <= spans[0]["end"] <= 1.75
    assert 2.7 <= spans[1]["start"] <= 2.85 and 3.1 <= spans[1]["end"] <= 3.25
    monkeypatch.setattr(side_talk.Models, "_instance", None)
    assert asyncio.run(side_talk.utterances(pcm)) is None


def test_a_full_queue_drops_frames_instead_of_waiting():
    """The relay's event loop never waits for the listener: a listener that falls behind loses frames (counted)."""
    models = FakeModels()
    release = side_talk.threading.Event()
    new_vad = models.new_vad
    models.new_vad = lambda: (release.wait(5), new_vad())[1]     # the listener's thread is held at its start
    listener = side_talk.SideTalk(models)
    try:
        for index in range(side_talk.QUEUE_FRAMES + 30):
            listener.feed(_pcm(0), float(index), echo=False, side=True)
        assert listener.dropped == 30 and listener._frames.qsize() == side_talk.QUEUE_FRAMES
    finally:
        release.set()
        listener.close()
    closed = side_talk.SideTalk(FakeModels())
    closed.close()
    closed.feed(_pcm(0), 1.0, echo=False, side=True)               # a closed listener takes nothing
    assert closed.dropped == 0


def test_no_listener_without_the_models(tmp_path):
    models = side_talk.Models(folder=tmp_path)
    assert not models.names and not models.words and models.errors
    assert side_talk.SideTalk.create(models) is None


def test_a_model_file_that_fails_its_integrity_check_is_not_loaded(tmp_path):
    for name in side_talk.MODEL_SHA256:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not the model")
    models = side_talk.Models(folder=tmp_path)
    assert not models.names and not models.words
    assert any("integrity" in error for error in models.errors) or any("sherpa-onnx" in e for e in models.errors)


def test_sensevoice_tags_become_words():
    assert side_talk._tag("<|HAPPY|>") == "HAPPY" and side_talk._tag("<|zh|>") == "zh" and side_talk._tag(None) == ""


def test_the_pinned_hashes_match_models_attention_source_md():
    source = (Path(__file__).resolve().parent.parent / "models" / "attention" / "SOURCE.md").read_text(encoding="utf-8")
    for name, digest in side_talk.MODEL_SHA256.items():
        assert f"| {name} | {digest} |" in source


def test_a_microphone_that_stops_mid_utterance_stops_holding_and_frames_not_taken_yet_hold():
    """hearing(now) with the relay's clock: the voice detector's utterance counts only while frames keep coming
    (FRESH_SECONDS), so a microphone that stops mid-utterance (the utterance never ends) never keeps the Reachy card's
    End conversation waiting. Frames the listener has not taken yet count too: a listener that lags behind never
    lets a press through before it heard them."""
    models = FakeModels(names=False)
    gate = side_talk.threading.Event()
    gate.set()
    vad = FakeVad()
    accept = vad.accept_waveform
    vad.accept_waveform = lambda window: (gate.wait(5), accept(window))[1]
    models.new_vad = lambda: vad
    listener = side_talk.SideTalk(models)
    now = 400.0
    try:
        for _ in range(25):                                        # 1 s of speech, then the microphone stops
            now += 0.04
            listener.feed(_pcm(3000), now, echo=False, side=True)
        assert _until(lambda: listener._frames.empty() and listener._speaking)
        assert listener.hearing(now) is True and listener.hearing(now + side_talk.FRESH_SECONDS) is True
        assert listener.hearing(now + side_talk.FRESH_SECONDS + 0.1) is False   # no frames come: not held for ever
        assert listener._speaking and not listener._pending
    finally:
        gate.set()
        listener.close()

    slow = FakeModels(names=False)
    held = side_talk.threading.Event()
    slow_vad = FakeVad()
    slow_accept = slow_vad.accept_waveform
    slow_vad.accept_waveform = lambda window: (held.wait(5), slow_accept(window))[1]
    slow.new_vad = lambda: slow_vad
    lagging = side_talk.SideTalk(slow)                             # its first frame waits: the listener lags
    now = 500.0
    try:
        for _ in range(3):
            now += 0.04
            lagging.feed(_pcm(0), now, echo=False, side=True)
        assert not lagging._frames.empty() and not lagging._speaking
        assert lagging.hearing(now) is True                         # frames it has not heard yet
        assert lagging.hearing(now + side_talk.FRESH_SECONDS + 0.1) is False
    finally:
        held.set()
        lagging.close()
