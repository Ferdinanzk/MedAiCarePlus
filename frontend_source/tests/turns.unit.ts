// Which Reachy turns the Conversations page shows as not played (lib/turns.ts). No browser needed:
//   node --experimental-strip-types --test tests/turns.unit.ts
// A live chat stores GPT-Live's reply to side talk, or to a name that was a sound-alike, with metrics.live.suppressed
// (16 Nov 2026): the robot never played it, so the page must not show it as if 小慈 said it.
// And which patient turns say the voice sounded sad (voiceSoundsSad): the voice may never decide a turn's mood alone,
// so a turn can be "calm" while the voice read sad.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { notPlayed, voiceSoundsSad } from '../src/lib/turns.ts';

const live = (extra: Record<string, unknown>) =>
  ({ first_audio_ms: 900, hold_ms: 500, cut: false, robot_playing_ms: null, ...extra });

test('a Reachy reply the robot never played is not played', () => {
  assert.equal(notPlayed({ role: 'reachy', metrics: { live: live({ suppressed: true }) } }), true);
});

test('a played reply, a text-chat reply and a turn without metrics are shown as said', () => {
  assert.equal(notPlayed({ role: 'reachy', metrics: { live: live({}) } }), false);
  assert.equal(notPlayed({ role: 'reachy', metrics: { live: live({ suppressed: false }) } }), false);
  assert.equal(notPlayed({ role: 'reachy', metrics: { server: { llm_ms: 1200 } } }), false);
  assert.equal(notPlayed({ role: 'reachy', metrics: null }), false);
  assert.equal(notPlayed({ role: 'reachy', metrics: { live: 'suppressed' } }), false);
});

test('a patient turn is never marked not played', () => {
  assert.equal(notPlayed({ role: 'patient', metrics: { live: { suppressed: true } } }), false);
});

// A version 2 metrics.emotion as live_session.turn_emotion stores it: the voice read sad, the face plain, the mood calm.
const emotion = (voice: Record<string, unknown> | null, extra: Record<string, unknown> = {}) => ({
  label: 'neutral', confidence: null, source: null, weights: { face: 0.2, voice: 0.3 }, probs: null, words: null,
  voice: voice && { top: 'sad', confidence: 0.92, seconds: 2.4, utterances: 1, snr_db: 24.5,
    probs: { sad: 0.92, worried: 0.01, happy: 0.02, angry: 0.01, neutral: 0.03, other: 0.01 }, ...voice },
  face: { top: 'neutral', confidence: 0.7, n: 4, window_s: 3.1 },
  missing: { face: null, voice: null }, v: 2, ...extra,
});
const patient = (value: Record<string, unknown>) => ({ role: 'patient', metrics: { emotion: value } });

test('a voice that read sad says so under a calm mood', () => {
  assert.equal(voiceSoundsSad(patient(emotion({}))), true);
  assert.equal(voiceSoundsSad(patient(emotion({ confidence: 0.35 }))), true);
  assert.equal(voiceSoundsSad(patient(emotion({ snr_db: 10.1 }))), true);
});

test('a reading without its loudness, as version 1 kept it, still counts', () => {
  assert.equal(voiceSoundsSad(patient(emotion({ snr_db: undefined }, { missing: undefined, v: undefined }))), true);
  assert.equal(voiceSoundsSad(patient(emotion({ snr_db: null }))), true);
});

test('a voice below the bar, under the noise floor or left out of the mood says nothing', () => {
  assert.equal(voiceSoundsSad(patient(emotion({ confidence: 0.34 }))), false);
  assert.equal(voiceSoundsSad(patient(emotion({ snr_db: 9.9 }))), false);
  // affect.voice_weight gives a voice at exactly VOICE_SNR_MIN_DB no weight (the server then lists it as low_snr)
  assert.equal(voiceSoundsSad(patient(emotion({ snr_db: 10 }))), false);
  assert.equal(voiceSoundsSad(patient(emotion({ snr_db: 10 }, { missing: { face: null, voice: 'low_snr' } }))), false);
  assert.equal(voiceSoundsSad(patient(emotion({}, { missing: { face: null, voice: 'low_snr' } }))), false);
  assert.equal(voiceSoundsSad(patient(emotion({ top: 'neutral', confidence: 0.8 }))), false);
  // The top label decides, not P(sad) as on the server: a voice that sounded most like plain or worried says nothing,
  // even with P(sad) over the bar (stored turns of 17 Nov: P(sad) 0.44 under top neutral, 0.46 under top worried).
  assert.equal(voiceSoundsSad(patient(emotion({ top: 'neutral', confidence: 0.48,
    probs: { sad: 0.44, worried: 0.02, happy: 0.02, angry: 0.02, neutral: 0.48, other: 0.02 } }))), false);
  assert.equal(voiceSoundsSad(patient(emotion({ top: 'worried', confidence: 0.47,
    probs: { sad: 0.46, worried: 0.47, happy: 0.02, angry: 0.01, neutral: 0.03, other: 0.01 } }))), false);
  assert.equal(voiceSoundsSad(patient(emotion({ confidence: '0.9' }))), false);
});

test('no voice reading says nothing', () => {
  for (const why of ['model_off', 'no_utterance', 'no_audio']) {
    assert.equal(voiceSoundsSad(patient(emotion(null, { missing: { face: null, voice: why } }))), false);
  }
  assert.equal(voiceSoundsSad({ role: 'patient', metrics: null }), false);
  assert.equal(voiceSoundsSad({ role: 'patient', metrics: { emotion: 'sad' } }), false);
});

test('a mood that already says sad from the voice is not told twice', () => {
  assert.equal(voiceSoundsSad(patient(emotion({}, { label: 'sad', confidence: 0.61, source: 'voice+face' }))), false);
  assert.equal(voiceSoundsSad(patient(emotion({}, { label: 'sad', confidence: 0.61, source: 'voice' }))), false);
  // sad from the words alone: the voice is a reading of its own
  assert.equal(voiceSoundsSad(patient(emotion({}, { label: 'sad', source: 'words' }))), true);
  // A strong happy face outvoted a sad voice in the pool (live_session.turn_emotion gives happy, source voice+face):
  // the line is the only place the page says what the voice heard, so it stays.
  assert.equal(voiceSoundsSad(patient(emotion({ confidence: 0.6, snr_db: 25 },
    { label: 'happy', confidence: 0.6, source: 'voice+face', face: { top: 'happy', confidence: 0.9, n: 10 } }))), true);
});

test('Reachy turns never carry the patient voice line', () => {
  assert.equal(voiceSoundsSad({ role: 'reachy', metrics: { emotion: emotion({}) } }), false);
});
