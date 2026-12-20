import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import type { MedicationEmotion } from '../src/lib/dose-emotion.ts';
import { doseMood, moodDays, moodOfDay, moodSummary, recentDays, type EmotionRecord, type MoodDay } from '../src/lib/mood-days.ts';

// The mood page's sentence and its face for each day, from /api/emotion/medication and /api/emotion/history. The server
// gives each reading its day, in the patient's time zone.

const at = (day: number, hour = 8, minute = 0) => new Date(2026, 11, day, hour, minute).toISOString();
const dayOf = (day: number) => `2026-12-${String(day).padStart(2, '0')}`;
/** A dose's reading; intk_id is day * 100 + hour. */
const dose = (day: number, hour: number, dominant: string | null, more: object = {}) => ({
  intk_id: day * 100 + hour, scheduled_time: at(day, hour), resolved_at: at(day, hour, 4), day: dayOf(day), outcome: 'patient_claim',
  dominant, mostly_occluded: false, uncertain: false, mood: null, ...more,
}) as unknown as MedicationEmotion;
const noted = (day: number, hour: number, minute: number, emotion_type: string, more: object = {}): EmotionRecord =>
  ({ id: day, emotion_type, emotion_score: 0.9, recorded_at: at(day, hour, minute), day: dayOf(day), own: true, intk_id: null, ...more });
const days = (...moods: string[]) => moods.map((mood, index) => ({ day: dayOf(28 - index), said: [], looked: [mood] }) as unknown as MoodDay);

test('a dose says the mood of face, voice and words, else a face reading that is not marked less reliable', () => {
  assert.equal(doseMood(dose(1, 8, 'neutral', { mood: { label: 'sad', confidence: 0.8, sources: ['words'] } })), 'sad');
  assert.equal(doseMood(dose(1, 8, 'happy')), 'happy');
  assert.equal(doseMood(dose(1, 8, 'happy', { uncertain: true })), null);
  assert.equal(doseMood(dose(1, 8, 'happy', { mostly_occluded: true })), null);
  assert.equal(doseMood(dose(1, 8, null)), null);
});

test('a day shows the mood seen most and names the others; a tie goes to the last one; newest day first', () => {
  assert.deepEqual(moodDays([], [dose(2, 18, 'happy'), dose(3, 8, 'neutral'), dose(2, 8, 'sad'), dose(2, 12, 'sad'), dose(3, 18, 'sad')]), [
    { day: '2026-12-03', said: [], looked: ['sad', 'neutral'] },
    { day: '2026-12-02', said: [], looked: ['sad', 'happy'] },
  ]);
  assert.deepEqual(moodDays([], [dose(4, 8, 'happy', { uncertain: true })]), []);
});

test('what the patient noted right after a camera reading is kept, counts first on that day, and both are shown', () => {
  const recorded = dose(5, 8, 'happy', { outcome: 'recorded' });
  const [day] = moodDays([noted(5, 8, 5, 'Sad')], [recorded, dose(5, 12, 'happy')]);
  assert.deepEqual(day, { day: '2026-12-05', said: ['sad'], looked: ['happy'] });
  assert.equal(moodOfDay(day), 'sad');
  assert.equal(moodOfDay({ day: '2026-12-05', said: [], looked: ['happy', 'sad'] }), 'happy');
});

test("the camera's own history row is left out only when its dose is in the other list", () => {
  const recorded = dose(5, 8, 'happy', { outcome: 'recorded' });
  const twin = (intk_id: number | null) => noted(5, 8, 4, 'Happy', { own: false, intk_id });
  const sad = [dose(5, 12, 'sad')];
  // once for the dose, not twice: a tie that the later reading wins
  assert.deepEqual(moodDays([twin(508)], [recorded, ...sad])[0].looked, ['sad', 'happy']);
  assert.deepEqual(moodDays([twin(999)], sad)[0].looked, ['sad', 'happy']);   // an older dose, not in the list
  assert.deepEqual(moodDays([twin(508)], [dose(5, 8, 'happy', { uncertain: true })]), []);   // marked less reliable there
});

test('a reading belongs to the day it was made, not to the day its dose was due', () => {
  const late = dose(6, 23, 'sad', { scheduled_time: at(6, 23, 50), resolved_at: at(7, 0, 10), day: dayOf(7) });
  assert.deepEqual(moodDays([], [late, dose(6, 8, 'happy')]), [
    { day: '2026-12-07', said: [], looked: ['sad'] }, { day: '2026-12-06', said: [], looked: ['happy'] }]);
  // and the order within a day is that of the readings
  const second = dose(7, 0, 'happy', { scheduled_time: at(6, 22), resolved_at: at(7, 0, 30), day: dayOf(7) });
  assert.deepEqual(moodDays([], [late, second])[0].looked, ['happy', 'sad']);
});

test('the page shows at most 7 days, none older than 30', () => {
  const now = new Date(2026, 11, 28, 20);
  const many = moodDays([], Array.from({ length: 12 }, (_, index) => dose(28 - index, 8, 'neutral')));
  assert.equal(recentDays(many, now).length, 7);
  assert.equal(recentDays(many, now)[0].day, '2026-12-28');
  assert.deepEqual(recentDays([{ day: '2026-11-27', said: [], looked: ['sad'] }], now), []);
  assert.equal(recentDays([{ day: '2026-11-28', said: [], looked: ['sad'] }], now).length, 1);
});

test('the sentence claims "mostly" only for more than half of at least 3 days, and counts the sad days beside it', () => {
  assert.deepEqual(moodSummary([]), { kind: 'none' });
  assert.deepEqual(moodSummary(days('sad', 'sad')), { kind: 'few', count: 2 });
  assert.deepEqual(moodSummary(days('neutral', 'sad', 'neutral')), { kind: 'mostly', mood: 'neutral', sad: 1 });
  assert.deepEqual(moodSummary(days('sad', 'sad', 'neutral')), { kind: 'mostly', mood: 'sad', sad: 0 });
  assert.deepEqual(moodSummary(days('neutral', 'neutral', 'sad', 'happy')), { kind: 'mixed', sad: 1 });
  // a day counts with what the patient noted, whatever the camera thought
  const noted = { day: dayOf(25), said: ['sad'], looked: ['neutral'] } as MoodDay;
  assert.deepEqual(moodSummary([...days('neutral', 'neutral'), noted]), { kind: 'mostly', mood: 'neutral', sad: 1 });
});

test('the mood of a day and the sentence have one owner', () => {
  const src = fileURLToPath(new URL('../src', import.meta.url));
  const others = readdirSync(src, { recursive: true, encoding: 'utf8' })
    .filter(path => /\.tsx?$/.test(path) && !/(mood-days\.ts|Emotion\.tsx|i18n\.ts)$/.test(path));
  for (const path of others) {
    assert.doesNotMatch(readFileSync(`${src}/${path}`, 'utf8'), /moodSummary|moodDays|emotion\.(mostly\.|mixed\b|sadDays)/, path);
  }
});
