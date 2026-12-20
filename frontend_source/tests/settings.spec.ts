import { expect, test, type Page } from '@playwright/test';

// The settings (API fully mocked): what a patient changes first, what family or staff set up behind its name, and no
// page that is cut off with large text.

const NOTIFY = {
  medicine_search_seconds: 30, medicine_retry_seconds: 10, chat_rest_seconds: 600, remind_before_minutes: 5, remind_after_minutes: 10,
  remind_after_retries: 3, notify_family_on_missed: true, notify_family_on_bad_mood: true, notify_family_on_taken: true, overdose_protection: true,
};
const ROBOT = {
  paired: true, device_id: 'd', auto_record: false, last_seen_at: new Date().toISOString(), online: true, landmark_fps: 15.2, alert_contacts: 1,
  last_task: null, call_name: '陳伯伯', call_name_custom: true, live_voice_test: true, mic_muted: false, mic_volume: 80, chat_id: 'c', demo_mode: true,
};
const notice = (kind: string, language: string) => ({
  kind, terms_version: '2026-10', language, sha256: 'a'.repeat(64), complete: true,
  document: { kind, version: '2026-10', language, title: 'MedAiCarePlus 服務條款與隱私權聲明', what_changed: ['新增說明'], sections: [
    { id: 'data', heading: '四、蒐集的資料', blocks: [{ type: 'table', header: ['資料', '處理者', '地點', '保存'], rows: [['Amoxicillin/Clavulanate', 'LINE（LY Corporation）', '您家中（台灣）', '見第七點']] }] }] },
});

async function open(page: Page, path: string, { settings = NOTIFY as object | null, consent = true, signedIn = true } = {}) {
  const sent: string[] = [];
  if (signedIn) {
    await page.addInitScript(() => {
      for (const key of ['onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
      localStorage.setItem('face_auth_user', JSON.stringify({ name: '陳志明', u_id: 7, loginAt: new Date().toISOString() }));
      localStorage.setItem('face_auth_token', 'x');
    });
  }
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    if (route.request().method() !== 'GET') sent.push(`${route.request().method()} ${url.pathname}`);
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body });
    switch (url.pathname) {
      case '/api/consent/status': return json({ terms_version: '2026-10', core_current: consent, robot_current: false, scopes: Object.fromEntries(
        ['robot_camera', 'robot_microphone', 'cloud_voice', 'conversation_analysis', 'safety_alerts', 'conversation_memory']
          .map(scope => [scope, { granted: true, terms_version: '2026-10' }])) });
      case '/api/notify/settings': return settings ? json(settings) : json({}, 503);
      case '/api/reachy/status': return json(ROBOT);
      case '/api/reachy/demo/reset-today': return json({ reset: 4, by_status: {}, confirmations_closed: 0, skipped_past_window: 0 });
      case '/api/legal/current': return json(notice(url.searchParams.get('kind')!, url.searchParams.get('lang')!));
      case '/api/face/enrollment-status': return json({ enrolled: true, ask: false });
      case '/api/line/reminders': return json({ paused: false, since: null });
      case '/api/admin/line': return json({ paused: true, since: '2026-12-16T15:17:00+08:00', changed_by: 'Admin', quota: { limit: 200, used: 150, error: null } });
      case '/api/ai/settings': return json({
        connections: [{ connection_id: 1, name: 'OpenRouter', kind: 'openrouter', key_last4: 'ab12', key_readable: true, service_name: 'OpenRouter' }],
        models: [{ model_ref: 1, connection_id: 1, model_id: 'google/gemini-2.5-flash-lite', company: 'Google', region: 'global', retention: 'not kept', profile: null, tested: true, copied_from_env: true, tested_at: null, test_ms: null, last_error: null }],
        jobs: Object.fromEntries(['reply', 'safety', 'after_chat'].map(job => [job, { primary_ref: 1, fallback_ref: null, thinking: 'off' }])),
        jobs_usable: { reply: true, safety: true, after_chat: true }, seeded_at: null, weak_secret: false, no_key_in_use: false, live: null, live_voice_test: false,
      });
      default: return json([]);
    }
  });
  await page.goto(path);
  return sent;
}

test('the menu shows the pages of a patient first, and the system page behind "for family or staff"', async ({ page }) => {
  await open(page, '/settings');
  const menu = page.getByRole('navigation', { name: '設定' });
  await expect(menu.getByRole('link')).toHaveCount(3);
  for (const [name, href] of [['提醒和安全', '/settings/reminders'], ['小慈機器人', '/settings/robot'], ['隱私與資料', '/privacy-settings']] as const) {
    await expect(menu.getByRole('link', { name })).toHaveAttribute('href', href);
  }
  await menu.getByRole('button', { name: '給家人或工作人員' }).click();
  await menu.getByRole('link', { name: '系統' }).click();
  await expect(page.getByRole('heading', { name: '系統', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'AI 連線' })).toBeVisible();
});

test('settings that cannot be read are never shown as if they were the person\'s own, and nothing is written over them', async ({ page }) => {
  const sent = await open(page, '/settings/reminders', { settings: null });
  await expect(page.getByRole('alert')).toContainText('無法載入設定。');
  await expect(page.getByRole('checkbox')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '儲存並傳給小慈' })).toHaveCount(0);
  await page.route('**/api/notify/settings', route => route.fulfill({ json: NOTIFY }));
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(page.getByRole('checkbox', { name: '防止重複服藥' })).toBeChecked();
  expect(sent).toEqual([]);
});

test('the first screen of the 小慈 page holds what a patient does; waiting times, tests and the key are behind their names', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const sent = await open(page, '/settings/robot');
  await expect(page.getByRole('button', { name: '結束對話' })).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole('button', { name: '現在和小慈聊聊' })).toBeInViewport({ ratio: 1 });
  for (const hidden of [page.getByLabel('提醒吃藥時，小慈找人多久'), page.getByRole('button', { name: '發送測試提醒' }), page.getByRole('button', { name: '取消配對' })]) {
    await expect(hidden).toHaveCount(0);
  }
  await page.getByRole('button', { name: '小慈的等候時間' }).click();
  await expect(page.getByLabel('提醒吃藥時，小慈找人多久')).toHaveValue('30');
  await page.getByRole('button', { name: '連線資料' }).click();
  await expect(page.getByRole('button', { name: '取消配對' })).toBeVisible();
  // Setting today's doses back is asked first, and the safe answer changes nothing.
  await page.getByRole('button', { name: '測試和示範' }).click();
  await page.getByRole('button', { name: '重設今天的服藥（測試用）' }).click();
  const question = page.getByRole('dialog', { name: '確定要重設今天的服藥嗎？' });
  await expect(question).toContainText('已吃、待確認、錯過的藥都改回未吃');
  await question.getByRole('button', { name: '取消' }).click();
  expect(sent).toEqual([]);
  await page.getByRole('button', { name: '重設今天的服藥（測試用）' }).click();
  await question.getByRole('button', { name: '重設' }).click();
  await expect(page.getByText('已重設 4 筆今天的服藥紀錄')).toBeVisible();
  expect(sent).toEqual(['POST /api/reachy/demo/reset-today']);
});

// Closing a fold only hides what stands in it (review of 20 Dec 2026): reopened before its save was answered, the form had
// read the old value again, and the next save wrote it over the new one.

/** The waiting times as a server keeps them; a save is stored at once and answered only after `release`. */
async function slowTimings(page: Page) {
  const server = { value: NOTIFY as typeof NOTIFY, reads: 0, posts: 0, release: () => {} };
  const held = new Promise<void>(resolve => { server.release = resolve; });
  await page.route('**/api/notify/settings', async route => {
    if (route.request().method() === 'GET') {
      server.reads += 1;
      return route.fulfill({ json: server.value });
    }
    server.posts += 1;
    const body = route.request().postDataJSON();
    await held;
    server.value = body;
    return route.fulfill({ json: { success: true } });
  });
  return server;
}

test('waiting times being saved are still there, and still being saved, when their fold is closed and opened again', async ({ page }) => {
  await open(page, '/settings');
  const server = await slowTimings(page);
  await page.goto('/settings/robot');
  const fold = page.getByRole('button', { name: '小慈的等候時間' });
  const field = page.getByLabel('提醒吃藥時，小慈找人多久');
  const save = page.getByRole('button', { name: '儲存並傳給小慈' });
  await expect(page.getByRole('button', { name: '結束對話' })).toBeVisible();
  expect(server.reads).toBe(0);   // nothing is read for a fold nobody opened
  await fold.click();
  await field.fill('120');
  await fold.click();
  await expect(field).toBeHidden();
  await fold.click();
  await expect(field).toHaveValue('120');   // an edit not saved yet is kept too
  await save.click();
  await expect.poll(() => server.posts).toBe(1);
  await fold.click();
  await fold.click();
  await expect(field).toHaveValue('120');
  await expect(save).toBeDisabled();   // the first save has no answer yet
  server.release();
  await expect(page.getByText('通知偏好已成功儲存！')).toBeVisible();
  await expect(field).toHaveValue('120');
  await save.click();
  await expect.poll(() => server.posts).toBe(2);
  await expect.poll(() => server.value.medicine_search_seconds).toBe(120);   // never the old value over the new one
});

test('setting back today\'s doses goes on behind a closed fold, and cannot be pressed a second time meanwhile', async ({ page }) => {
  await open(page, '/settings/robot');
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  let resets = 0;
  await page.route('**/api/reachy/demo/reset-today', async route => {
    resets += 1;
    await held;
    return route.fulfill({ json: { reset: 4, by_status: {}, confirmations_closed: 0, skipped_past_window: 0 } });
  });
  const fold = page.getByRole('button', { name: '測試和示範' });
  await fold.click();
  await page.getByRole('button', { name: '重設今天的服藥（測試用）' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '重設' }).click();
  await expect.poll(() => resets).toBe(1);
  await fold.click();
  await fold.click();
  await expect(page.getByRole('button', { name: '載入中...' })).toBeDisabled();
  await expect(page.getByRole('button', { name: '重設今天的服藥（測試用）' })).toHaveCount(0);
  release();
  await expect(page.getByText('已重設 4 筆今天的服藥紀錄')).toBeVisible();
  expect(resets).toBe(1);
});

for (const [path, options] of [['/login', { signedIn: false }], ['/register', { signedIn: false }], ['/terms', { signedIn: false }], ['/dashboard', { consent: false }],
  ['/settings', {}], ['/settings/reminders', {}], ['/settings/robot', {}], ['/settings/system', {}], ['/privacy-settings', {}]] as const) {
  test(`at twice the text size nothing on a phone is cut off or too small to press: ${path}${'consent' in options ? ' (the terms)' : ''}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, path, options);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    const folds = page.locator('main button[aria-expanded="false"]');
    while (await folds.count()) await folds.first().click();
    const small = () => page.evaluate(() => [...document.querySelectorAll('main button, main a[href], main input, main select')]
      .map(control => ({ box: (control.closest('label') ?? control).getBoundingClientRect(), name: control.textContent }))
      .filter(({ box }) => box.width > 0 && box.height < 47.5).map(({ name }) => name));
    expect(await small()).toEqual([]);
    await page.addStyleTag({ content: 'html { font-size: 200% }' });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}

for (const onKebbi of [true, false]) {
  test(`the person's own data can be downloaded ${onKebbi ? 'elsewhere, as Kebbi says' : 'on a phone or computer'}`, async ({ page }) => {
    if (onKebbi) await page.addInitScript(() => { Object.assign(window, { Kebbi: { state: () => 'ready', connect: () => true } }); });
    await open(page, '/privacy-settings');
    await expect(page.getByText('把您的資料下載成一個檔案。')).toBeVisible();
    await expect(page.getByRole('button', { name: '匯出我的資料' })).toHaveCount(onKebbi ? 0 : 1);
    await expect(page.getByText('請用手機或電腦登入後下載。')).toHaveCount(onKebbi ? 1 : 0);
  });
}
