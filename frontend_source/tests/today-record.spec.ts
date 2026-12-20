import { expect, test, type Page } from '@playwright/test';

// The Today page and the Record (API fully mocked): what is left and what was taken, the words of every state a second
// dose could follow from, and a record that stays short with 60 days of 12 medicines.

const DAY = '2026-12-19';
const at = (time: string, day = DAY) => `${day}T${time}:00+08:00`;
const plus = (time: string, minutes: number) => new Date(Date.parse(time) + minutes * 60_000).toISOString();
const daysBack = (back: number) => new Date(Date.parse(at('12:00')) - back * 86_400_000).toISOString().slice(0, 10);

test.use({ timezoneId: 'Asia/Taipei', locale: 'zh-TW' });

const dose = (id: number, name: string, time: string, status: string, more = {}) => ({
  id, med_id: id, name, dosage: null, status, pills_remaining: 24, units_per_dose: 1, scheduled_time: at(time),
  due_from: plus(at(time), -120), expires_at: plus(at(time), 180), taken_at: status === 'taken' ? plus(at(time), 5) : null, ...more,
});
const LONG = 'Amoxicillin/Clavulanate 500mg 複方膜衣錠';

type Answer = (url: URL, method: string, body: unknown) => { status?: number; json: unknown } | undefined;

async function open(page: Page, path: string, answer: Answer, now = '12:05') {
  const asked: string[] = [];
  await page.clock.setFixedTime(new Date(at(now)));
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: '王秀英', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    asked.push(`${request.method()} ${url.pathname}${url.search}`);
    const own = answer(url, request.method(), request.postDataJSON());
    if (own) return route.fulfill({ status: own.status ?? 200, json: own.json });
    if (url.pathname === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} } });
    }
    if (url.pathname === '/api/notify/settings') return route.fulfill({ json: { overdose_protection: true } });
    return route.fulfill({ json: [] });
  });
  await page.goto(path);
  return asked;
}

const today = (doses: () => unknown[] | null): Answer => ({ pathname }) => {
  if (pathname !== '/api/medications/today') return undefined;
  const list = doses();
  return list ? { json: list } : { status: 503, json: {} };
};
const take = (page: Page) => page.getByRole('button', { name: '立即服用', exact: true });
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

test('the time to take a medicine now stands first with one filled button, then the day in its own order', async ({ page }) => {
  await open(page, '/today', today(() => [
    dose(1, '脈優', '08:00', 'taken'), dose(2, '庫魯化', '08:00', 'taken'), dose(3, '伯基', '08:00', 'taken'),
    dose(4, '胃藥', '12:00', 'pending'), dose(5, '庫魯化', '12:00', 'pending'), dose(6, '立普妥', '20:00', 'pending')]));
  await expect(page.getByRole('heading', { level: 2 })).toHaveText(['中午', '早上', '晚上']);
  await expect(page.getByText('已服 3 / 6 次')).toBeVisible();
  await expect(page.getByText('還要吃中午、晚上的藥')).toBeVisible();
  await expect(page.getByText('脈優 等 3 種藥')).toBeVisible();
  await expect(take(page)).toHaveCount(2);                                        // both of noon's, none of the evening's
  const colours = await take(page).evaluateAll(buttons => buttons.map(button => getComputedStyle(button).backgroundColor));
  expect(new Set(colours).size).toBe(2);                                          // only one of them is the filled one
  await expect(take(page).first()).toHaveAccessibleDescription('胃藥');
  await take(page).first().click();
  await expect(page).toHaveURL(/\/intake\?intake=4&start=1$/);
});

// Each state alone, with the words it must have and those that would be read as another state.
const LATER = /還沒到時間/, WAITING = /等待家人確認/, MISSED = /已錯過，請勿補吃/, OPEN = /這一次還沒吃/, TAKEN = /已服用，11:05 吃的/, SKIPPED = /已跳過，沒有吃/;
const ALL = [LATER, WAITING, MISSED, OPEN, SKIPPED];
for (const { name, one, words, more = [], canTake = false } of [
  { name: 'waiting for family', one: dose(1, '脈優', '11:00', 'pending_confirmation'), words: WAITING, more: [/還沒確認以前，請先不要再吃。/, /有 1 次服藥需要您回答/] },
  { name: 'waiting for family past the time it would be missed', one: dose(1, '脈優', '07:00', 'pending_confirmation'), words: WAITING, more: [/請先不要再吃。/] },
  { name: 'missed', one: dose(1, '脈優', '08:00', 'missed'), words: MISSED },
  { name: 'missed before the server marked it', one: dose(1, '脈優', '08:00', 'pending'), words: MISSED },
  { name: 'late but still to be taken', one: dose(1, '脈優', '11:00', 'missed'), words: OPEN, canTake: true },
  { name: 'taken', one: dose(1, '脈優', '11:00', 'taken'), words: TAKEN, more: [/今天的藥都吃完了/] },
  { name: 'skipped', one: dose(1, '脈優', '11:00', 'skipped'), words: SKIPPED, more: [/今天沒有要吃的藥了/] },
  { name: 'later', one: dose(1, '脈優', '20:00', 'pending'), words: LATER, more: [/18:00 起可記錄/] },
  { name: 'no pills left', one: dose(1, '脈優', '12:00', 'pending', { pills_remaining: 0 }), words: /無法服用 — 沒有剩餘藥量/ },
]) {
  test(`a dose that is ${name} says so and nothing else`, async ({ page }) => {
    await open(page, '/today', today(() => [one]));
    const card = page.locator('main');
    for (const text of [words, ...more]) await expect(card).toContainText(text);
    if (words === WAITING) await expect(card).not.toContainText('今天沒有要吃的藥了');   // it may have to be taken after all
    for (const text of ALL) if (text.source !== words.source) await expect(card).not.toContainText(text);
    await expect(take(page)).toHaveCount(canTake ? 1 : 0);
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/state-${name.replace(/ /g, '-')}.png` });
  });
}

test('an earlier dose that waits for an answer never hides the one to take now, and its answers are one press away', async ({ page }) => {
  const sent: unknown[] = [];
  let status = 'pending_confirmation';
  await open(page, '/today', (url, method, body) => {
    if (url.pathname === '/api/medications/intake/1/confirm') {
      sent.push([method, body]);
      status = 'taken';
      return { json: { resolution: 'confirmed', intk_ids: [1], refused: [], not_due: [], stock_empty: [] } };
    }
    return today(() => [dose(1, '脈優', '08:00', status), dose(2, '庫魯化', '12:00', 'pending')])(url, method, body);
  });
  await expect(page.locator('main')).toContainText('還沒確認以前，請先不要再吃。');
  await expect(page.getByRole('button', { name: '已服用', exact: true })).toHaveCount(0);
  await expect(take(page)).toHaveCount(1);
  await page.getByRole('button', { name: '回答有沒有吃' }).click();
  await page.getByRole('button', { name: '已服用', exact: true }).click();
  await expect(page.locator('main')).not.toContainText('等待家人確認');
  expect(sent).toEqual([['POST', { answer: 'taken' }]]);
});

test('skipping takes two presses and names the medicine', async ({ page }) => {
  const sent: unknown[] = [];
  let status = 'pending';
  await open(page, '/today', (url, method, body) => {
    if (url.pathname === '/api/medications/intake/1') {
      sent.push([method, body]);
      status = 'skipped';
      return { json: { success: true } };
    }
    return today(() => [dose(1, '脈優', '12:00', status)])(url, method, body);
  });
  await page.getByRole('button', { name: '這次不吃' }).click();
  expect(sent).toEqual([]);
  await page.getByRole('button', { name: '跳過 脈優' }).click();
  await expect(page.locator('main')).toContainText('已跳過，沒有吃');
  expect(sent).toEqual([['PATCH', { status: 'skipped' }]]);
});

test('a skip that comes too late says that the dose was taken, and the day is read again', async ({ page }) => {
  let status = 'pending';
  await open(page, '/today', (url, method, body) => {
    if (url.pathname !== '/api/medications/intake/1') return today(() => [dose(1, '脈優', '12:00', status)])(url, method, body);
    status = 'taken';                                                             // 小慈 recorded it after the page read its list
    return { status: 409, json: { detail: 'already_taken' } };
  });
  await page.getByRole('button', { name: '這次不吃' }).click();
  await page.getByRole('button', { name: '跳過 脈優' }).click();
  await expect(page.getByRole('alert')).toHaveText('這次的藥已經記錄吃過了，所以沒有跳過。');
  await expect(page.locator('main')).toContainText('已服用');
  await expect(take(page)).toHaveCount(0);
  await expect(page.getByRole('button', { name: '這次不吃' })).toHaveCount(0);
});

test('when the day cannot be read the page says so and shows no dose from an older answer', async ({ page }) => {
  let works = true;
  await page.clock.install({ time: new Date(at('12:05')) });
  await open(page, '/today', today(() => (works ? [dose(1, '脈優', '12:00', 'pending')] : null)));
  await expect(page.getByText('這一次還沒吃')).toBeVisible();
  works = false;
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await expect(page.getByRole('alert')).toContainText('現在查不到您的用藥紀錄');
  await expect(page.getByText('這一次還沒吃')).toHaveCount(0);
  await expect(page.getByText(/請先不要再吃/)).toBeVisible();
  works = true;
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(page.getByText('這一次還沒吃')).toBeVisible();
});

// ---- The Record ----

const PER_DAY = 12;
const counts = (back: number, more = {}) => ({ day: daysBack(back), due: PER_DAY, taken: PER_DAY, missed: 0, skipped: 0, awaiting: 0, overdue: 0, ...more });
const SPECIAL: Record<number, { counts: object; status: string }> = {
  2: { counts: { taken: 11, missed: 1 }, status: 'missed' }, 3: { counts: { taken: 11, awaiting: 1 }, status: 'pending_confirmation' },
  4: { counts: { taken: 11, skipped: 1 }, status: 'skipped' }, 5: { counts: { taken: 11, overdue: 1 }, status: 'pending' },
};
const record: Answer = ({ pathname, searchParams }) => {
  const start = searchParams.get('start') ?? '', end = searchParams.get('end') ?? '';
  if (pathname === '/api/history/summary') {
    const days = Array.from({ length: 60 }, (_, back) => counts(back, SPECIAL[back]?.counts)).filter(({ day }) => day >= start && day <= end).reverse();
    const due = days.length * PER_DAY;
    return { json: { start, end, due, taken: due - 4, missed: 1, adherence: 98.9, streak_days: 2, days } };
  }
  if (pathname === '/api/history/intakes') {
    const back = (day: string) => Math.round((Date.parse(at('12:00')) - Date.parse(at('12:00', day))) / 86_400_000);
    const items = Array.from({ length: back(start) - back(end) + 1 }, (_, index) => back(end) + index).flatMap(of => Array.from({ length: PER_DAY }, (_, index) => {
      const status = index === 0 ? SPECIAL[of]?.status ?? 'taken' : 'taken', time = index < 6 ? '08:00' : '20:00';
      return { id: of * 100 + index, medication_name: index % 2 ? `${LONG} ${index}` : `藥 ${index}`, dosage: null, emotion: null, status,
        scheduled_time: at(time, daysBack(of)), taken_at: status === 'taken' ? plus(at(time, daysBack(of)), 5) : null };
    }));
    return { json: { items, total: items.length, limit: 200, offset: 0, has_more: false } };
  }
  return undefined;
};
const dayButton = (page: Page, back: number) => page.getByRole('button', {
  name: new Date(Date.parse(at('12:00')) - back * 86_400_000).toLocaleDateString('zh-TW', { month: 'long', day: 'numeric', weekday: 'long', timeZone: 'Asia/Taipei' }) });

const month = (page: Page) => page.getByRole('button', { name: '看最近 30 天的月曆' }).click();
/** The one day that was chosen; the list of the last days calls its newest two today and yesterday. */
const chosenDay = (page: Page, date = '') => page.getByRole('region', { name: new RegExp(`^${date || '\\d+月\\d+日'}（週`) });

test('the Record opens with one sentence and the last seven days, in numbers of the server and in their newest two days', async ({ page }) => {
  const asked = await open(page, '/history', record);
  await expect(page.getByText('到昨天為止，要吃藥的 6 天裡有 2 天全部都吃了')).toBeVisible();
  await expect(page.getByText('98%', { exact: true })).toBeVisible();                // 98.9: never rounded up
  await expect(page.getByText('已服用 80 / 84 次')).toBeVisible();
  for (const [back, words] of [[0, '今天，還沒過完'], [1, '全部都吃了'], [2, '有錯過'], [3, '等家人確認'], [4, '有跳過'], [5, '沒有記錄']] as const) {
    await expect(dayButton(page, back)).toHaveAccessibleName(new RegExp(`${words}$`));
  }
  await expect(dayButton(page, 7)).toHaveCount(0);
  await expect(page.getByRole('heading', { level: 2 }).filter({ hasText: '（週' })).toHaveText(['今天 · 12月19日（週六）', '昨天 · 12月18日（週五）']);
  expect(asked.filter(line => line.includes('/api/history/'))).toEqual([`GET /api/history/summary?start=${daysBack(6)}&end=${DAY}`,
    `GET /api/history/intakes?start=${daysBack(6)}&end=${DAY}&limit=200&offset=0`]);
});

test('the list shows what was taken, or the rest: missed, skipped, not recorded and waiting for family, each in its words', async ({ page }) => {
  await open(page, '/history', record);
  const main = page.locator('main'), words = ['錯過了，沒有吃', '等家人確認有沒有吃', '已跳過，沒有吃', '沒有記錄，不知道有沒有吃'];
  await page.getByRole('button', { name: '沒吃/不確定' }).click();
  await page.getByRole('button', { name: '看更早的紀錄' }).click();
  for (const own of words) await expect(main.getByText(own)).toHaveCount(1);
  await expect(main).not.toContainText('已服用，');
  await page.getByRole('button', { name: '已服用', exact: true }).click();
  await expect(main.getByText('已服用，08:05 吃的').first()).toBeVisible();
  for (const own of words) await expect(main).not.toContainText(own);
});

test('a day of the seven opens alone and goes back to the list', async ({ page }) => {
  await open(page, '/history', record);
  await dayButton(page, 2).click();
  await expect(chosenDay(page, '12月17日')).toContainText('應服 12 次中已服用 11 次');
  await expect(page.getByRole('button', { name: '全部紀錄' })).toHaveCount(0);
  await page.getByRole('button', { name: '回到最近 7 天的紀錄' }).click();
  await expect(page.getByRole('button', { name: '全部紀錄' })).toBeVisible();
});

test('the calendar of 30 days opens in the same place; no day of it is read until asked for', async ({ page }) => {
  const asked = await open(page, '/history', record);
  await expect(page.getByRole('button', { name: '全部紀錄' })).toBeVisible();
  const before = asked.length;
  await month(page);
  await expect(page.getByText('到昨天為止，要吃藥的 29 天裡有 25 天全部都吃了')).toBeVisible();
  await expect(dayButton(page, 1)).toHaveAccessibleName(/全部都吃了$/);
  await expect(dayButton(page, 2)).toHaveAccessibleName(/有錯過$/);
  await expect(dayButton(page, 3)).toHaveAccessibleName(/等家人確認$/);
  await expect(dayButton(page, 4)).toHaveAccessibleName(/有跳過$/);
  await expect(dayButton(page, 5)).toHaveAccessibleName(/沒有記錄$/);
  await expect(dayButton(page, 0)).toHaveAccessibleName(/今天，還沒過完$/);
  for (const words of ['全部都吃了 25 天', '有錯過 1 天', '等家人確認 1 天', '沒有記錄 1 天', '有跳過 1 天']) {
    await expect(page.getByRole('listitem').filter({ hasText: words })).toBeVisible();   // the legend, in words
  }
  expect(asked.slice(before)).toEqual([`GET /api/history/summary?start=${daysBack(29)}&end=${DAY}`]);
  await expect(page.getByRole('button', { name: '全部紀錄' })).toHaveCount(0);        // one day at a time here
  await page.getByRole('button', { name: '只看最近 7 天' }).click();
  await expect(page.getByText('到昨天為止，要吃藥的 6 天裡有 2 天全部都吃了')).toBeVisible();
});

test('a record shorter than the period names its days, so the empty ones do not look missed', async ({ page }) => {
  await open(page, '/history', ({ pathname }) => (pathname === '/api/history/summary' ? { json: { start: '', end: '', due: 72, taken: 71, adherence: 98.6,
    streak_days: 1, days: [0, 1, 2, 3, 4, 5].map(back => counts(back, back === 2 ? { taken: 11, missed: 1 } : {})) } } : undefined));
  await expect(page.getByText('到昨天為止，要吃藥的 5 天裡有 4 天全部都吃了')).toBeVisible();
});

test('each state of a past dose has its own words, and only a missed one is called missed', async ({ page }) => {
  await open(page, '/history', record);
  const words = { 2: '錯過了，沒有吃', 3: '等家人確認有沒有吃', 4: '已跳過，沒有吃', 5: '沒有記錄，不知道有沒有吃' };
  for (const [back, own] of Object.entries(words)) {
    await dayButton(page, Number(back)).click();
    const day = chosenDay(page);
    await expect(day).toContainText(own);
    for (const other of Object.values(words)) if (other !== own) await expect(day).not.toContainText(other);
  }
  await page.getByRole('button', { name: '後一天' }).click();
  await expect(page.getByRole('region', { name: /^12月15日（週二）/ })).toContainText('已跳過，沒有吃');
});

test('today is not judged: the Record sends the patient to the Today page', async ({ page }) => {
  await open(page, '/history', record);
  await dayButton(page, 0).click();
  await expect(page.getByText(/今天還沒過完/)).toBeVisible();
  await chosenDay(page, '12月19日').getByRole('link', { name: '今天的藥' }).click();   // beside the frame's own links
  await expect(page).toHaveURL(/\/today$/);
});

test('with 60 days of 12 medicines the page stays short, also with a day open', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const asked = await open(page, '/history', record);
  const height = () => page.evaluate(() => document.documentElement.scrollHeight);
  await expect(page.getByRole('button', { name: '看更早的紀錄' })).toBeVisible();
  expect(await height()).toBeLessThan(844 * 2.5);
  await month(page);
  await page.getByRole('button', { name: '換日期' }).click();
  await page.getByRole('button', { name: '選擇日期' }).click();
  await page.getByLabel('從').fill(daysBack(59));
  await expect(dayButton(page, 59)).toBeVisible();
  await page.getByRole('button', { name: '換日期' }).click();
  expect(asked.at(-1)).toBe(`GET /api/history/summary?start=${daysBack(59)}&end=${DAY}`);
  expect(await height()).toBeLessThan(844 * 2.6);
  await dayButton(page, 2).click();
  const day = chosenDay(page, '12月17日');
  await expect(day.getByRole('listitem')).toHaveCount(3);   // the missed one by its name, the taken ones of each time together
  await expect(day).toContainText('藥 0');
  await expect(day).toContainText(`${LONG} 1 等 5 種藥`);
  expect(await height()).toBeLessThan(844 * 4);
  for (const count of ['等 5 種藥', '等 6 種藥']) await day.getByRole('button', { name: new RegExp(count) }).click();
  await expect(day.getByRole('listitem')).toHaveCount(3 + 5 + 6);
  expect(await sideways(page)).toBeLessThanOrEqual(0);
});

test('a record that cannot be read never looks like an empty one, and a day that fails can be asked again', async ({ page }) => {
  let summaryWorks = false, dayWorks = false;
  await open(page, '/history', (url, method, body) => {
    if (url.pathname === '/api/history/summary' && !summaryWorks) return { status: 503, json: {} };
    if (url.pathname === '/api/history/intakes' && !dayWorks) return { status: 503, json: {} };
    return record(url, method, body);
  });
  await expect(page.getByRole('alert')).toContainText('現在查不到您的用藥紀錄');
  summaryWorks = true;
  await page.getByRole('button', { name: '再試一次' }).click();
  await dayButton(page, 2).click();
  await expect(page.getByRole('alert')).toContainText('現在查不到您的用藥紀錄');
  dayWorks = true;
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(page.getByText('錯過了，沒有吃')).toBeVisible();
});

test('the patterns and the expression records are read only when their button is pressed', async ({ page }) => {
  const asked = await open(page, '/history', (url, method, body) => (url.pathname === '/api/history/emotions'
    ? { json: Array.from({ length: 50 }, (_, id) => ({ id, emotion_type: 'Happy', emotion_score: 0.7, recorded_at: at('08:00') })) }
    : url.pathname === '/api/history/insights' ? { status: 503, json: {} } : record(url, method, body)));
  await page.getByRole('button', { name: '表情紀錄' }).click();
  await expect(page.getByText('這是自動的臉部表情估計，可能不準確。')).toBeVisible();
  await expect(page.getByText('開心 70%')).toHaveCount(5);
  await page.getByRole('button', { name: '再看 5 筆' }).click();
  await expect(page.getByText('開心 70%')).toHaveCount(10);
  expect(asked.some(line => line.includes('insights'))).toBe(false);
  const patterns = page.getByRole('button', { name: '常見的情況' });
  const reads = () => asked.filter(line => line.includes('insights')).length;
  await patterns.click();
  await expect(page.getByText('無法載入分析。')).toBeVisible();
  expect(reads()).toBe(1);
  await patterns.click();
  await patterns.click();   // what only reads is read again at each opening: newer, or a second try
  await expect.poll(reads).toBe(2);
});

// ---- The review of 20 Dec 2026 ----

const face = { dominant: 'sad', score: 0.62, occluded_share: 0.7, mostly_occluded: true, uncertain: false, not_taken: true, basis: 'event',
  basis_samples: 9, samples: 30, unoccluded_samples: 9, outcome: 'sent_to_family' };

test('review: a dose taken late says when it was really taken, and its planned time is called planned', async ({ page }) => {
  const late = { taken_at: at('09:45') };
  let list = [dose(1, '脈優', '08:00', 'taken', late)];
  await open(page, '/today', (url, method, body) => (url.pathname === '/api/history/intakes' ? { json: { has_more: false, total: 1, items: [
    { id: 1, medication_name: '脈優', dosage: null, status: 'taken', scheduled_time: at('08:00', daysBack(1)), taken_at: at('09:45', daysBack(1)) }] } }
    : today(() => list)(url, method, body) ?? record(url, method, body)));
  const main = page.locator('main');
  await expect(main).toContainText('預定 08:00');
  await expect(main).toContainText('已服用，09:45 吃的');
  await expect(main).not.toContainText('08:00 已服用');
  list = [dose(1, '脈優', '08:00', 'taken', late), dose(2, '伯基', '08:00', 'taken')];
  await page.reload();
  await expect(main).toContainText('已服用，08:05 吃的伯基');                  // two times: each medicine with its own
  await expect(main).toContainText('已服用，09:45 吃的脈優');
  list = [dose(1, '脈優', '08:00', 'taken', late), dose(2, '伯基', '08:00', 'taken'), dose(3, '胃藥', '08:00', 'taken', { taken_at: at('08:20') })];
  await page.reload();
  await expect(main).toContainText('已服用，08:05 到 09:45 吃的');
  list = [dose(1, '脈優', '12:00', 'taken', { taken_at: at('11:40') }), dose(2, '伯基', '12:00', 'pending')];
  await page.reload();
  await expect(page.getByRole('heading', { level: 3 })).toContainText('預定');       // both times in one card
  await expect(main).toContainText('已服用，11:40 吃的');
  await page.goto('/history');
  await dayButton(page, 1).click();
  const day = chosenDay(page);
  await expect(day).toContainText('預定 08:00');
  await expect(day).toContainText('已服用，09:45 吃的');
});

test('review: the sentence is about the days that are over, and a dose of today past its time is named beside it', async ({ page }) => {
  await open(page, '/history', ({ pathname }) => (pathname === '/api/history/summary' ? { json: { start: '', end: '', due: 360, taken: 359, adherence: 99.7,
    streak_days: 0, days: Array.from({ length: 30 }, (_, back) => counts(back, back === 0 ? { taken: 11, missed: 1 } : {})) } } : undefined));
  await expect(page.getByText('到昨天為止，每天的藥都吃了（29 天）')).toBeVisible();
  await expect(page.getByText('今天有 1 次藥過了時間沒有吃')).toBeVisible();
  await expect(page.locator('main')).not.toContainText('最近 30 天每天');
});

test('review: with nothing counted yet the calendar stays, and every day can be opened', async ({ page }) => {
  await open(page, '/history', ({ pathname, searchParams }) => (pathname === '/api/history/summary'
    ? { json: { start: '', end: '', due: 0, taken: 0, adherence: null, streak_days: 0, days: [] } }
    : pathname === '/api/history/intakes' ? { json: { has_more: false, total: 1, items: searchParams.get('start') === DAY
      ? [{ id: 5, medication_name: '脈優', dosage: null, status: 'pending', scheduled_time: at('12:00'), taken_at: null }] : [] } } : undefined));
  await expect(page.getByText('這些日子還沒有服藥紀錄')).toBeVisible();
  await expect(page.getByText('吃藥以後，紀錄會出現在這裡')).toBeVisible();
  await dayButton(page, 0).click();
  const day = chosenDay(page);
  await expect(day).toContainText('脈優');
  await expect(day).toContainText('時間過了，還沒有記錄到服藥');
  await page.getByRole('button', { name: '前一天' }).click();
  await expect(day).toContainText('這一天沒有紀錄。');
  await month(page);
  await dayButton(page, 20).click();
  await expect(day).toContainText('這一天沒有紀錄。');
});

test('review: the Record never says that nothing is planned: today it sends to the Today page, a past day has no record', async ({ page }) => {
  await open(page, '/history', ({ pathname }) => (pathname === '/api/history/summary'
    ? { json: { start: '', end: '', due: 0, taken: 0, adherence: null, streak_days: 0, days: [] } }
    : pathname === '/api/history/intakes' ? { json: { has_more: false, total: 0, items: [] } } : undefined), '07:00');
  await dayButton(page, 0).click();                                                // the evening dose is still to come
  const day = chosenDay(page);
  await expect(day).toContainText('今天到現在還沒有紀錄。今天要吃的藥，請看「今天的藥」。');
  await expect(day).not.toContainText('沒有要吃');
  await expect(day.getByRole('link', { name: '今天的藥' })).toHaveAttribute('href', '/today');
  await page.getByRole('button', { name: '前一天' }).click();
  await expect(day).toContainText('這一天沒有紀錄。');
  await expect(day).not.toContainText('沒有要吃');
  await page.getByRole('button', { name: '中文' }).click();
  await expect(page.getByText('No record for this day.')).toBeVisible();
  await page.getByRole('button', { name: 'Day after' }).click();
  await expect(page.getByText('No record so far today. What to take today is on the Today page.')).toBeVisible();
});

test('review: a day with more than 200 doses is read to the end', async ({ page }) => {
  const asked = await open(page, '/history', (url, method, body) => {
    if (url.pathname !== '/api/history/intakes') return record(url, method, body);
    const offset = Number(url.searchParams.get('offset'));
    const items = Array.from({ length: offset ? 4 : 200 }, (_, index) => ({ id: offset + index + 1, medication_name: `藥 ${offset + index + 1}`, dosage: null,
      status: 'taken', scheduled_time: at('08:00', daysBack(1)), taken_at: at('08:05', daysBack(1)) }));
    return { json: { items, total: 204, limit: 200, offset, has_more: offset === 0 } };
  });
  await dayButton(page, 1).click();
  const row = chosenDay(page).getByRole('button', { name: /藥 1 等 204 種藥/ });
  await row.click();
  await expect(chosenDay(page).getByRole('listitem')).toHaveCount(1 + 204);
  expect(asked.filter(line => line.includes(`/api/history/intakes?start=${daysBack(1)}&end=${daysBack(1)}`))).toHaveLength(2);
});

test('review: the expression read before family said "not taken" stays in sight, with its marks', async ({ page }) => {
  const marks = /難過 62%.*嘴被遮住.*沒有吃/;
  let list = [dose(1, '脈優', '08:00', 'missed', { emotion: face }), dose(2, '伯基', '12:00', 'pending', { emotion: face })];
  await open(page, '/today', (url, method, body) => (url.pathname === '/api/history/intakes' ? { json: { has_more: false, total: 1, items: [
    { id: 1, medication_name: '脈優', dosage: null, status: 'missed', scheduled_time: at('08:00', daysBack(1)), taken_at: null, emotion: face }] } }
    : today(() => list)(url, method, body) ?? record(url, method, body)));
  await expect(page.getByText(marks)).toHaveCount(2);                             // the missed one and the one that is due again
  await expect(page.getByText('這是自動的臉部表情估計，可能不準確。').first()).toBeVisible();
  list = [dose(1, '脈優', '08:00', 'missed', { emotion: face }), dose(3, '胃藥', '08:00', 'taken')];
  await page.reload();
  await expect(page.getByText(marks)).toBeVisible();                              // also while the time is folded
  await page.goto('/history');
  await dayButton(page, 1).click();
  await expect(page.getByText(marks)).toBeVisible();
});

for (const { width, size } of [{ width: 320, size: '100%' }, { width: 390, size: '200%' }, { width: 1280, size: '100%' }]) {
  test(`long names at ${width} px with text at ${size} fit both pages`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const list = ['08:00', '12:00', '20:00'].flatMap((time, slot) => Array.from({ length: 4 }, (_, index) =>
      dose(slot * 10 + index, `${LONG} ${index}`, time, slot === 0 ? 'taken' : 'pending')));
    await open(page, '/today', (url, method, body) => today(() => list)(url, method, body) ?? record(url, method, body));
    await page.addStyleTag({ content: `html{font-size:${size}}` });
    await expect(take(page).first()).toBeVisible();
    expect(await sideways(page), 'today').toBeLessThanOrEqual(0);
    await page.goto('/history');
    await page.addStyleTag({ content: `html{font-size:${size}}` });
    await dayButton(page, 2).click();
    await expect(page.getByText('錯過了，沒有吃')).toBeVisible();
    expect(await sideways(page), 'record').toBeLessThanOrEqual(0);
  });
}

test('on Kebbi\'s screen: the seven days and the way to the month are in sight, and a day is wide enough to be pressed', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 540 });
  await open(page, '/history', record);
  await expect(page.getByRole('button', { name: '看最近 30 天的月曆' })).toBeInViewport({ ratio: 1 });
  for (let back = 0; back < 7; back += 1) {
    await expect(dayButton(page, back)).toBeInViewport({ ratio: 1 });
    expect((await dayButton(page, back).boundingBox())!.width).toBeGreaterThanOrEqual(48);
  }
});
