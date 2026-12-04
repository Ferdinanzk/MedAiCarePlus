import { expect, test, type Page } from '@playwright/test';

// A check-in transcript on the Conversations page (API fully mocked): under a patient bubble, the turn's mood and,
// apart from it, that the voice sounded a little sad (lib/turns.ts voiceSoundsSad). The voice may never decide a
// turn's mood alone, so a turn whose voice read sad can still say "calm".

async function seedSession(page: Page) {
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Chat Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
}

const STARTED = new Date(Date.now() - 2 * 3600_000).toISOString();
const ENDED = new Date(Date.now() - 2 * 3600_000 + 6 * 60_000).toISOString();

/** metrics.emotion as live_session.turn_emotion stores it (version 2): the mood fused from the words, the voice and
 *  the face, then each reading and why one took no part. */
const emotion = (voice: Record<string, unknown> | null, extra: Record<string, unknown> = {}) => ({
  label: 'neutral', confidence: null, source: null, weights: { face: 0.25, voice: 0.3 }, probs: null, words: null,
  voice: voice && { top: 'sad', confidence: 0.93, seconds: 2.6, utterances: 1, snr_db: 24.1,
    probs: { sad: 0.93, worried: 0.01, happy: 0.01, angry: 0.01, neutral: 0.03, other: 0.01 }, ...voice },
  face: { top: 'neutral', confidence: 0.72, n: 5, window_s: 3.4 },
  missing: { face: null, voice: voice ? null : 'no_utterance' }, v: 2, ...extra,
});

const SAD_VOICE = '我今天有點累，孩子都沒打電話來。';
const FAINT_SAD = '還好啦，就是在看電視。';
const QUIET_ROOM = '嗯，我等一下要去散步。';
const SAD_MOOD = '我很想我太太。';
const NO_VOICE = '好，謝謝你陪我。';

let turnId = 0;
const reachy = (text: string) =>
  ({ turn_id: ++turnId, role: 'reachy', text, flagged: false, created_at: STARTED, metrics: { live: { first_audio_ms: 900 } } });
const patient = (text: string, value: Record<string, unknown>) =>
  ({ turn_id: ++turnId, role: 'patient', text, flagged: false, created_at: STARTED, metrics: { emotion: value } });

const turns = [
  reachy('今天過得怎麼樣？'),
  // The voice read sad at 0.93, 24 dB over the room: the mood stays calm, the voice line says how it sounded.
  patient(SAD_VOICE, emotion({})),
  reachy('聽起來您今天很累，要不要休息一下？'),
  // Below the server's bar for a sad voice (P(sad) 0.35).
  patient(FAINT_SAD, emotion({ confidence: 0.31 })),
  reachy('看電視也不錯喔。'),
  // Too faint over the noise floor to count (low_snr): no voice line.
  patient(QUIET_ROOM, emotion({ confidence: 0.9, snr_db: 7.8 }, { missing: { face: null, voice: 'low_snr' } })),
  reachy('散步很好，記得多穿一件。'),
  // The mood already says sad from the voice and the face: the voice is not told twice.
  patient(SAD_MOOD, emotion({ confidence: 0.88 },
    { label: 'sad', confidence: 0.64, source: 'voice+face', probs: { sad: 0.64, worried: 0.1, happy: 0.06, neutral: 0.2 } })),
  reachy('想念一個人很不容易，我在這裡陪您。'),
  // No utterance was read for this turn.
  patient(NO_VOICE, emotion(null)),
];

const item = {
  id: 'c-voice', started_at: STARTED, ended_at: ENDED, end_reason: 'goodbye', summary: '聊到今天有點累，也想念太太。',
  mood: 'calm', risk_flag: false, language: 'zh-TW', patient_turns: 5, first_words: SAD_VOICE, turn_mood: 'sad',
};

async function mockApi(page: Page) {
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: true, scopes: {} } });
    }
    if (path === '/api/conversations') return route.fulfill({ json: { items: [item], total: 1, has_more: false } });
    if (path === '/api/conversations/metrics/summary') {
      return route.fulfill({ json: { days: 7, turns: 0, stages: {}, fallback_rate: null, models: [] } });
    }
    if (path === '/api/conversations/c-voice') {
      return route.fulfill({ json: { ...item, model: 'gpt-live-1', turns } });
    }
    if (path === '/api/memory') return route.fulfill({ json: { enabled: false, items: [] } });
    return route.fulfill({ json: [] });
  });
}

/** The column under one patient bubble: the bubble, then its mood and voice chips. */
const column = (page: Page, text: string) =>
  page.locator('div.flex-col.items-end').filter({ has: page.getByText(text, { exact: true }) });

async function openChat(page: Page) {
  await seedSession(page);
  await mockApi(page);
  await page.goto('/conversations');
  await page.getByRole('button', { name: /聊到今天有點累/ }).click();
  await expect(page.getByText(NO_VOICE, { exact: true })).toBeVisible();
}

test('a voice that sounded sad says so beside a calm mood, and only then', async ({ page }) => {
  await openChat(page);
  const voiceLine = page.getByText('聲音聽起來有點難過', { exact: true });
  await expect(voiceLine).toHaveCount(1);
  await expect(column(page, SAD_VOICE)).toContainText('心情：平靜');
  await expect(column(page, SAD_VOICE)).toContainText('聲音聽起來有點難過');
  // Below 0.35, too faint and no reading: the mood alone.
  for (const text of [FAINT_SAD, QUIET_ROOM, NO_VOICE]) {
    await expect(column(page, text)).toContainText('心情：平靜');
    await expect(column(page, text)).not.toContainText('聲音');
  }
  // The mood already says sad from the voice: "sad" once.
  await expect(column(page, SAD_MOOD)).toContainText('心情：難過 · 從聲音和表情');
  await expect(column(page, SAD_MOOD)).not.toContainText('聲音聽起來');

  await page.getByRole('button', { name: '中文' }).first().click();     // to English
  await expect(page.getByText('Voice sounds a little sad', { exact: true })).toHaveCount(1);
  await expect(column(page, SAD_VOICE)).toContainText('Voice sounds a little sad');
  await expect(column(page, SAD_MOOD)).toContainText('Mood: Sad · from the voice and face');
  await expect(column(page, SAD_MOOD)).not.toContainText('Voice sounds');
});

for (const width of [390, 1280]) {
  test(`the transcript at ${width} px in both languages`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 2200 });   // tall: the whole transcript clear of the fixed bars
    await openChat(page);
    const transcript = page.locator('article').first();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBe(0);
    await transcript.screenshot({ path: testInfo.outputPath(`conversations-voice-${width}-zh-TW.png`) });
    await page.getByRole('button', { name: '中文' }).first().click();
    await expect(page.getByText('Voice sounds a little sad', { exact: true })).toBeVisible();
    await transcript.screenshot({ path: testInfo.outputPath(`conversations-voice-${width}-en.png`) });
  });
}
