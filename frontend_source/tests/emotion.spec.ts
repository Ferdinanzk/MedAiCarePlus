import { expect, test, type Page } from '@playwright/test';

// The mood page (API fully mocked; needs the test browser's fake camera): one sentence, a face for each day, and noting a mood.

const at = (daysAgo: number, hour: number) => {
  const date = new Date();
  date.setDate(date.getDate() - daysAgo);
  date.setHours(hour, 0, 0, 0);
  return date.toISOString();
};
const day = (moment: string) => {
  const date = new Date(moment);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
};
const noted = (id: number, daysAgo: number, hour: number, emotion_type: string, more = {}) => ({
  id, emotion_type, emotion_score: 0.9, recorded_at: at(daysAgo, hour), day: day(at(daysAgo, hour)), own: true, intk_id: null, ...more });
const dose = (id: number, daysAgo: number, dominant: string, more = {}) => ({
  id, intk_id: id, med_name: `Acetal ${id}`, scheduled_time: at(daysAgo, 8), resolved_at: at(daysAgo, 8), day: day(at(daysAgo, 8)), created_at: at(daysAgo, 8),
  status: 'taken', outcome: 'patient_claim', client_type: 'reachy', dominant, score: 0.7, probabilities: null, occluded_share: 0,
  mostly_occluded: false, uncertain: false, basis: 'session', basis_samples: 9, samples: 9, unoccluded_samples: 9, phases: null, mood: null, ...more,
});

async function open(page: Page, { doses = [] as object[], history = [] as object[], robotCamera = true, fail = [] as string[],
  reading = { detected: true, emotion_type: 'Sad', emotion_score: 0.87 } as object } = {}) {
  const server = { fail, posted: [] as unknown[] };
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: '王秀英', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (server.fail.includes(path)) return route.fulfill({ status: 503, json: {} });
    if (path === '/api/emotion/log') { server.posted.push(route.request().postDataJSON()); return route.fulfill({ json: { success: true } }); }
    const json = path === '/api/consent/status'
      ? { terms_version: '2026-10', core_current: true, robot_current: robotCamera, scopes: { robot_camera: { granted: robotCamera } } }
      : path === '/api/emotion/medication' ? doses : path === '/api/emotion/history' ? history
      : path === '/api/emotion/analyze' ? reading : {};
    return route.fulfill({ json });
  });
  await page.goto('/emotion');
  return server;
}

const DISCLAIMER = '這是看表情、聽聲音的估計，可能不準，不是診斷。';

test('one sentence, then a face and a word for each day; the disclaimer is on the first screen', async ({ page }) => {
  await open(page, { doses: [dose(1, 0, 'neutral'), dose(2, 1, 'neutral'), dose(3, 2, 'sad'), dose(4, 3, 'neutral')] });
  await expect(page.getByText('最近看起來大多很平靜，有 1 天比較難過。')).toBeVisible();
  const days = page.getByRole('list', { name: '每天的心情' }).getByRole('listitem');
  await expect(days).toHaveCount(4);
  await expect(days.first()).toHaveText(/今天\s*平靜/);
  await expect(days.nth(2)).toContainText('難過');
  await expect(page.getByText(DISCLAIMER)).toBeInViewport();
  await expect(page.getByRole('button', { name: '記下今天的心情' })).toBeInViewport();
  await expect(page.locator('main svg.recharts-surface')).toHaveCount(0);
});

test('few readings, none, and a switched-off camera each have their own words', async ({ page }) => {
  await open(page, { doses: [dose(1, 1, 'sad')] });
  await expect(page.getByText('最近只有 1 天的紀錄，還看不出來。')).toBeVisible();
  await page.unrouteAll();
  await open(page);
  await expect(page.getByText('最近沒有心情紀錄。')).toBeVisible();
  await expect(page.getByText('在鏡頭前吃藥時，會順便看看表情。')).toBeVisible();
  await page.unrouteAll();
  await open(page, { robotCamera: false });
  await expect(page.getByText('要不要打開，由您決定。')).toBeVisible();
  await expect(page.getByRole('link', { name: '打開設定' })).toHaveAttribute('href', '/settings/robot');
  await expect(page.getByText(DISCLAIMER)).toBeVisible();
});

test('what somebody noted themselves counts before the camera, and both are shown', async ({ page }) => {
  await open(page, { doses: [dose(1, 1, 'happy', { outcome: 'recorded' }), dose(2, 2, 'neutral'), dose(3, 3, 'neutral')],
    history: [noted(1, 1, 8, 'Sad'), noted(2, 1, 8, 'Happy', { own: false, intk_id: 1 })] });
  await expect(page.getByText('最近看起來大多很平靜，有 1 天比較難過。')).toBeVisible();
  await expect(page.getByRole('list', { name: '每天的心情' }).getByRole('listitem').first()).toContainText(/難過\s*自己記的\s*看起來：開心/);
  await expect(page.getByText(`除了自己記的，都是${DISCLAIMER.slice(2)}`)).toBeVisible();
});

for (const [missing, words, shown] of [
  ['/api/emotion/medication', '現在讀不到吃藥時的表情紀錄。', '開心'], ['/api/emotion/history', '現在讀不到您自己記的心情。', '平靜'],
] as const) {
  test(`without ${missing} the page shows the other list, says what is missing and makes no general statement`, async ({ page }) => {
    const server = await open(page, { doses: [1, 2, 3].map(index => dose(index, index, 'neutral')),
      history: [1, 2, 3].map(index => noted(index, index + 3, 15, 'Happy')), fail: [missing] });
    await expect(page.getByRole('alert')).toHaveText(words);
    await expect(page.getByText('下面只是一部分，不是全部。')).toBeVisible();
    const days = page.getByRole('list', { name: '每天的心情' }).getByRole('listitem');
    await expect(days).toHaveCount(3);
    await expect(days.first()).toContainText(shown);
    await expect(page.getByText(/^最近/)).toHaveCount(0);
    server.fail = [];
    await page.getByRole('button', { name: '再試一次' }).click();
    await expect(days).toHaveCount(6);
    await expect(page.getByText(/^最近/)).toBeVisible();
  });
}

test('a sad day is never shown without the kind word about talking, also when one list is missing', async ({ page }) => {
  await open(page, { history: [noted(1, 0, 8, 'Sad')], fail: ['/api/emotion/medication'] });
  await expect(page.getByRole('alert')).toHaveText('現在讀不到吃藥時的表情紀錄。');
  await expect(page.getByRole('list', { name: '每天的心情' })).toContainText('難過');
  await expect(page.getByText('想說說話的時候，可以打給家人，或和小慈聊聊。')).toBeVisible();
});

test('a record that cannot be read at all never looks like no readings', async ({ page }) => {
  const server = await open(page, { doses: [dose(1, 0, 'neutral')], fail: ['/api/emotion/medication', '/api/emotion/history'] });
  await expect(page.getByRole('alert')).toHaveText('現在讀不到心情紀錄');
  server.fail = [];
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(page.getByText('最近只有 1 天的紀錄')).toBeVisible();
});

test('a late answer about one note never changes the next one; a failed one is told on the page', async ({ page }) => {
  const server = await open(page);
  let release = () => undefined as void;
  await page.route('**/api/emotion/log', async route => {
    await new Promise<void>(resolve => { release = resolve; });
    return route.fulfill({ status: 503, json: {} });
  });
  await page.getByRole('button', { name: '記下今天的心情' }).click();
  await page.getByRole('button', { name: '難過' }).click();
  await page.getByRole('button', { name: '記下來' }).click();
  await page.goBack();
  await page.getByRole('button', { name: '開心' }).click();
  const answered = page.waitForResponse('**/api/emotion/log');
  release();
  await answered;
  await page.waitForTimeout(300);
  await expect(page.getByText('開心', { exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await page.goBack();
  await page.goBack();
  await expect(page.getByRole('alert')).toHaveText('沒有記好，請再試一次。');
  expect(server.posted).toEqual([]);
});

test('a chosen mood is saved with its note, and the page never claims family was told', async ({ page }) => {
  const server = await open(page);
  await page.getByRole('button', { name: '記下今天的心情' }).click();
  await page.getByRole('button', { name: '難過' }).click();
  await page.getByRole('textbox').fill('想孫子');
  server.fail = ['/api/emotion/log'];
  await page.getByRole('button', { name: '記下來' }).click();
  await expect(page.getByRole('alert')).toHaveText('沒有記好，請再試一次。');
  await expect(page.getByRole('textbox')).toHaveValue('想孫子');
  server.fail = [];
  await page.getByRole('button', { name: '記下來' }).click();
  await expect(page.getByRole('status')).toHaveText('記下來了。家人不一定會收到通知，想說說話的時候，請直接打給他們。');
  expect(server.posted).toEqual([{ emotion_type: 'Sad', emotion_score: 0.25, note: '想孫子' }]);
});

test('the camera reading is kept with its own score, and the camera stops on leaving', async ({ page }) => {
  await page.addInitScript(() => {
    const ask = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async constraints => {
      const stream = await ask(constraints);
      (window as unknown as { cameras: MediaStream[] }).cameras = [...((window as unknown as { cameras?: MediaStream[] }).cameras ?? []), stream];
      return stream;
    };
  });
  const server = await open(page);
  const menu = page.getByRole('navigation', { name: '主要導覽' });
  await page.getByRole('button', { name: '記下今天的心情' }).click();
  await expect(menu).toBeVisible();
  await page.getByRole('button', { name: '請鏡頭幫我看' }).click();
  await expect(page.getByRole('button', { name: '看看我的表情' })).toBeVisible();
  await expect(menu).toHaveCount(0);   // a wrong tap would stop the camera, and lose what it saw
  await page.getByRole('button', { name: '看看我的表情' }).click();
  await expect(page.getByText('看起來：難過')).toBeVisible();
  await expect(page.getByText('大約 87% 像')).toBeVisible();
  await expect(page.getByText(DISCLAIMER)).toBeVisible();
  await expect(menu).toHaveCount(0);
  await page.getByRole('button', { name: '對，記下來' }).click();
  await expect(menu).toBeVisible();
  await expect.poll(() => page.evaluate(() => (window as unknown as { cameras: MediaStream[] }).cameras
    .every(stream => stream.getTracks().every(track => track.readyState === 'ended')))).toBe(true);
  await page.getByRole('button', { name: '記下來' }).click();
  await expect(page.getByRole('status')).toBeVisible();
  expect(server.posted).toEqual([{ emotion_type: 'Sad', emotion_score: 0.87, note: '' }]);
});

test('a camera that cannot be opened keeps nobody from the menu', async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () => new Promise((_, refuse) => { (window as unknown as { refuse: () => void }).refuse = () => refuse(new DOMException('no', 'NotAllowedError')); });
  });
  await open(page);
  const menu = page.getByRole('navigation', { name: '主要導覽' });
  await page.getByRole('button', { name: '記下今天的心情' }).click();
  await page.getByRole('button', { name: '請鏡頭幫我看' }).click();
  await expect(menu).toHaveCount(0);   // still being opened
  await page.evaluate(() => (window as unknown as { refuse: () => void }).refuse());
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(menu).toBeVisible();
});

test('every reading is behind one button, five at a time', async ({ page }) => {
  const phases = { before: { dominant: 'neutral', score: 0.6 }, during: { dominant: 'happy', score: 0.7, occluded: true }, after: {}, event_seconds: 4 };
  await open(page, {
    doses: Array.from({ length: 8 }, (_, index) => dose(index + 1, index, 'neutral', index ? {} : { status: 'pending', phases, uncertain: true,
      mood: { label: 'sad', confidence: 0.82, sources: ['face', 'voice'] } })),
    history: [noted(1, 2, 15, 'Happy')],
  });
  await expect(page.getByText('Acetal 1')).toHaveCount(0);
  await page.getByRole('button', { name: '每一次的紀錄' }).click();
  const first = page.getByRole('listitem').filter({ hasText: 'Acetal 1' });
  for (const words of ['服藥時表情：平靜 70%', '目前：', '服藥前：平靜 60%', '服藥中：開心 70% · 嘴被遮住', '結果較不準確', '綜合表情和聲音：難過（82%）']) {
    await expect(first).toContainText(words);
  }
  await expect(page.getByText(/^Acetal \d$/)).toHaveCount(5);
  await page.getByRole('button', { name: '顯示全部 8 次' }).click();
  await expect(page.getByText(/^Acetal \d$/)).toHaveCount(8);
  await expect(page.getByRole('listitem').filter({ hasText: '開心 90%' })).toContainText('自己記的');
});

test('on Kebbi\'s screen: the seven moods and the camera are in sight at once, and beside the picture what was seen', async ({ page }) => {
  await open(page);
  await page.setViewportSize({ width: 1024, height: 540 });
  await page.getByRole('button', { name: '記下今天的心情' }).click();
  for (const mood of ['開心', '平靜', '難過', '擔心', '不高興', '厭煩', '驚訝', '請鏡頭幫我看']) {
    await expect(page.getByRole('button', { name: mood, exact: true })).toBeInViewport({ ratio: 1 });
  }
  await page.getByRole('button', { name: '請鏡頭幫我看' }).click();
  await expect(page.locator('video')).toBeInViewport({ ratio: 1 });
  await page.getByRole('button', { name: '看看我的表情' }).click();
  for (const part of [page.getByText('看起來：難過'), page.getByRole('button', { name: '對，記下來' }), page.getByRole('button', { name: '再看一次' }), page.getByText(DISCLAIMER)]) {
    await expect(part).toBeInViewport({ ratio: 1 });
  }
});

test('a shaking finger: the second tap on a mood does not save it before its note can be written', async ({ page }) => {
  const server = await open(page);
  await page.getByRole('button', { name: '記下今天的心情' }).click();
  await page.evaluate(async () => {
    const named = (words: string) => [...document.querySelectorAll('button')].find(one => one.textContent!.trim() === words);
    named('難過')!.click();
    for (let i = 0; i < 40 && !named('記下來'); i += 1) await new Promise(done => { setTimeout(done, 10); });
    named('記下來')!.click();
    await new Promise(done => { setTimeout(done, 100); });
  });
  expect(server.posted).toEqual([]);
  await page.getByRole('button', { name: '記下來' }).click();
  await expect.poll(() => server.posted.length).toBe(1);
});
