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
  await page.goto('/conversations');   // the newest chat stands open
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

// ── The list of chats and the one that is open (the user's design of 20 Dec 2026) ──

const many = (count: number) => Array.from({ length: count }, (_, index) => ({ ...item, id: `c${index}`, summary: `第 ${index + 1} 次聊天`, mood: 'happy',
  started_at: new Date(Date.now() - (index + 1) * 5 * 3600_000).toISOString(), ended_at: new Date(Date.now() - (index + 1) * 5 * 3600_000 + 60_000).toISOString() }));

async function openMany(page: Page, { count = 9, fail = [] as string[], risk = false, timings = false } = {}) {
  /** With `hold` each deletion waits: `held[0](false)` then answers the first one with a failure. */
  const server = { chats: many(count), fail, deleted: [] as string[], asked: [] as string[], hold: false, held: [] as ((works: boolean) => void)[] };
  await page.setViewportSize({ width: 390, height: 844 });
  await seedSession(page);
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url()), path = url.pathname;
    if (server.hold && route.request().method() === 'DELETE' && !await new Promise<boolean>(resolve => { server.held.push(resolve); })) {
      return route.fulfill({ status: 503, json: {} });
    }
    if (server.fail.includes(`${route.request().method()} ${path}`)) return route.fulfill({ status: 503, json: {} });
    if (path === '/api/consent/status') return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: true, scopes: {} } });
    if (path === '/api/conversations') {
      const offset = Number(url.searchParams.get('offset')), limit = Number(url.searchParams.get('limit'));
      return route.fulfill({ json: { items: server.chats.slice(offset, offset + limit), total: server.chats.length, has_more: false } });
    }
    if (path === '/api/conversations/metrics/summary') {
      return route.fulfill({ json: { days: 7, turns: 2, stages: timings ? { llm_ms: { count: 2, median_ms: 1180, p90_ms: 2400 } } : {}, fallback_rate: null, models: [] } });
    }
    const id = path.split('/').pop()!;
    if (route.request().method() === 'DELETE') {
      server.deleted.push(id);
      server.chats = server.chats.filter(chat => chat.id !== id);
      return route.fulfill({ json: { deleted: id } });
    }
    if (path.startsWith('/api/conversations/')) {
      server.asked.push(id);
      const say = (index: number) => ({ ...(index % 2 ? patient(`${id} 我說 ${index}`, emotion(null)) : { ...reachy(`${id} 小慈說 ${index}`), metrics: { server: { llm_ms: 1040 } } }), flagged: risk && index === 1 });
      return route.fulfill({ json: { ...server.chats.find(chat => chat.id === id), risk_flag: risk, model: 'm', turns: Array.from({ length: id === 'c1' ? 30 : 3 }, (_, index) => say(index)) } });
    }
    return route.fulfill({ json: [] });
  });
  await page.goto('/conversations');
  return server;
}

const thread = (page: Page) => page.getByRole('article', { name: '與小慈的對話' });
const cards = (page: Page) => page.getByRole('region', { name: /對話$/ }).getByRole('button', { name: /次聊天/ });

test('the newest chat stands open; another one is pressed and comes into view, four at a time', async ({ page }) => {
  await openMany(page);
  await expect(cards(page)).toHaveCount(4);
  await expect(cards(page).first()).toHaveAttribute('aria-pressed', 'true');
  await expect(thread(page)).toContainText('c0 小慈說 0');
  await cards(page).nth(1).click();
  await expect(cards(page).nth(1)).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('heading', { name: '與小慈的對話' })).toBeFocused();
  await expect(page.getByRole('heading', { name: '與小慈的對話' })).toBeInViewport();
  // 30 sentences: the first 12, and the rest when asked for
  await expect(thread(page).getByText(/^c1 /)).toHaveCount(12);
  await page.getByRole('button', { name: '看完整的對話（共 30 句）' }).click();
  await expect(thread(page).getByText(/^c1 /)).toHaveCount(30);

  await page.getByRole('button', { name: '較早的' }).click();
  await expect(page.getByRole('heading', { name: '更早的對話' })).toBeInViewport();
  await expect(thread(page)).toContainText('c4 小慈說 0');
  await page.getByRole('button', { name: '較早的' }).click();
  await expect(cards(page)).toHaveCount(1);
  await expect(page.getByRole('button', { name: '較早的' })).toHaveCount(0);
  await page.getByRole('button', { name: '較新的' }).click();
  await expect(cards(page)).toHaveCount(4);
});

test('deleting a chat asks first, says when it failed, and an emptied page goes back to the one before', async ({ page }) => {
  const server = await openMany(page, { count: 5, fail: ['DELETE /api/conversations/c4'] });
  await page.getByRole('button', { name: '較早的' }).click();
  await expect(thread(page)).toContainText('c4 小慈說 0');
  await page.getByRole('button', { name: '刪除這段對話' }).click();
  const asked = page.getByRole('dialog', { name: '要刪除這段對話和摘要嗎？' });
  await asked.getByRole('button', { name: '保留' }).click();
  await page.getByRole('button', { name: '刪除這段對話' }).click();
  await asked.getByRole('button', { name: '刪除' }).click();
  await expect(asked.getByRole('alert')).toHaveText('沒有刪除成功，請再試一次。');
  server.fail = [];
  await asked.getByRole('button', { name: '刪除' }).click();
  await expect(asked).toHaveCount(0);
  expect(server.deleted).toEqual(['c4']);
  await expect(cards(page)).toHaveCount(4);
  await expect(page.getByRole('heading', { name: '最近對話' })).toBeVisible();
});

test('a list or a chat that cannot be read says so and can be tried again', async ({ page }) => {
  const server = await openMany(page, { fail: ['GET /api/conversations'] });
  await expect(page.getByRole('alert')).toContainText('現在讀不到聊天紀錄');
  await expect(page.getByText('目前還沒有聊天紀錄')).toHaveCount(0);
  server.fail = ['GET /api/conversations/c0'];
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(cards(page)).toHaveCount(4);
  await expect(page.getByRole('alert')).toContainText('這段對話打不開');
  server.fail = [];
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(thread(page)).toContainText('c0 小慈說 0');
});

test('the safety mark is in words; the response times are for staff and only there when asked for', async ({ page }) => {
  await openMany(page, { risk: true, timings: true });
  await expect(thread(page)).toContainText('已發出安全提醒');
  await expect(column(page, 'c0 我說 1')).toContainText('這句話發出了安全提醒');
  await expect(page.getByText(/回覆 1\.0 秒|1\.2 秒/)).toHaveCount(0);
  await page.getByRole('button', { name: '顯示回應時間（工作人員用）' }).click();
  await expect(thread(page).getByText('回覆 1.0 秒')).toHaveCount(2);
  await page.getByRole('button', { name: /^回應時間（最近 7 天）/ }).click();
  await expect(page.getByRole('row', { name: /AI 撰寫回覆 1\.2 秒 2\.4 秒/ })).toBeVisible();
  await expect(page.getByRole('button', { name: '下載時間紀錄（CSV）' })).toBeVisible();
});

for (const late of ['failed', 'done'] as const) {
  test(`a deletion under way keeps its window; without an answer it can be left, and the late answer (${late}) stays with its own chat`, async ({ page }) => {
    await page.clock.install();
    const server = await openMany(page, { count: 3 });
    server.hold = true;
    await expect(thread(page)).toContainText('c0 小慈說 0');
    await page.getByRole('button', { name: '刪除這段對話' }).click();
    const asked = page.getByRole('dialog', { name: '要刪除這段對話和摘要嗎？' });
    await asked.getByRole('button', { name: '刪除' }).click();
    // Being deleted: no way out, with the button, the keyboard or a press beside the window
    await expect(asked.getByRole('button', { name: '保留' })).toBeDisabled();
    await page.keyboard.press('Escape');
    await page.keyboard.press('Tab');
    await page.mouse.click(5, 500);
    await expect(asked).toBeVisible();
    expect(await asked.evaluate(box => box.contains(document.activeElement))).toBe(true);
    // No answer: it says so, and can be left
    await page.clock.fastForward(11_000);
    await expect(asked.getByRole('alert')).toContainText('還沒收到回覆');
    await asked.getByRole('button', { name: '關閉' }).click();   // not "保留": nobody knows whether it was kept
    await expect(asked).toHaveCount(0);

    await cards(page).nth(1).click();
    await expect(thread(page)).toContainText('c1 小慈說 0');
    await page.getByRole('button', { name: '刪除這段對話' }).click();
    const answered = page.waitForResponse(response => response.request().method() === 'DELETE');
    server.held[0](late === 'done');
    await answered;
    await page.clock.runFor(500);
    await expect(asked).toBeVisible();   // still c1's question
    await expect(asked.getByRole('alert')).toHaveCount(0);
    await expect(cards(page)).toHaveCount(late === 'failed' ? 3 : 2);
    await expect(thread(page)).toContainText('c1 小慈說 0');
  });
}

test('pressed again after no answer, a chat that is already gone counts as deleted', async ({ page }) => {
  await page.clock.install();
  const server = await openMany(page, { count: 2 });
  server.hold = true;
  await page.getByRole('button', { name: '刪除這段對話' }).click();
  const asked = page.getByRole('dialog');
  await asked.getByRole('button', { name: '刪除' }).click();
  await page.clock.fastForward(11_000);
  await expect(asked.getByRole('alert')).toContainText('還沒收到回覆');
  server.hold = false;
  server.chats = server.chats.slice(1);   // the first request did arrive
  await page.route('**/api/conversations/c0', route => (route.request().method() === 'DELETE'
    ? route.fulfill({ status: 404, json: { detail: 'Conversation not found' } }) : route.fallback()));
  await asked.getByRole('button', { name: '刪除' }).click();
  await expect(asked).toHaveCount(0);
  await expect(cards(page)).toHaveCount(1);
});

for (const order of ['the second one worked', 'the first one worked after all'] as const) {
  test(`pressed again after no answer, only the newest press may say that it failed (${order})`, async ({ page }) => {
    await page.clock.install();
    const server = await openMany(page, { count: 3 });
    server.hold = true;
    await page.getByRole('button', { name: '刪除這段對話' }).click();
    const asked = page.getByRole('dialog', { name: '要刪除這段對話和摘要嗎？' });
    const press = () => asked.getByRole('button', { name: '刪除' }).click();
    const answer = async (which: number, works: boolean) => {
      const answered = page.waitForResponse(response => response.request().method() === 'DELETE');
      server.held[which](works);
      await answered;
      await page.clock.runFor(300);
    };
    await press();
    await page.clock.fastForward(11_000);
    await press();
    await expect.poll(() => server.held.length).toBe(2);
    if (order === 'the second one worked') {
      await answer(0, false);   // the first press failed at last, while the second is under way: nothing is said
      await expect(asked.getByRole('alert')).toHaveCount(0);
      await expect(asked.getByRole('button', { name: '保留' })).toBeDisabled();
      await answer(1, true);
    } else {
      await answer(1, false);   // the newest press failed: that is said, and it can be pressed again
      await expect(asked.getByRole('alert')).toHaveText('沒有刪除成功，請再試一次。');
      await expect(asked.getByRole('button', { name: '保留' })).toBeEnabled();
      await answer(0, true);
    }
    await expect(asked).toHaveCount(0);
    await expect(cards(page)).toHaveCount(2);
  });
}

for (const onKebbi of [true, false]) {
  test(`the response times can be downloaded ${onKebbi ? 'elsewhere, as Kebbi says' : 'on a phone or computer'}`, async ({ page }) => {
    if (onKebbi) await page.addInitScript(() => { Object.assign(window, { Kebbi: { state: () => 'ready', connect: () => true } }); });
    await openMany(page, { timings: true });
    await page.getByRole('button', { name: /^回應時間（最近 7 天）/ }).click();
    await expect(page.getByRole('button', { name: '下載時間紀錄（CSV）' })).toHaveCount(onKebbi ? 0 : 1);
    await expect(page.getByText('請用手機或電腦登入後下載。')).toHaveCount(onKebbi ? 1 : 0);
  });
}
