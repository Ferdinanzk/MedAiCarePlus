import { expect, test, type Page } from '@playwright/test';

// The first page (API fully mocked): one medicine, whether it was taken, and every page behind a big button.

const minutes = (count: number) => new Date(Date.now() + count * 60_000).toISOString();
const dose = (id: number, name: string, status: string, offset: number, more = {}) => ({
  id, med_id: id, name, dosage: null, status, pills_remaining: 24, units_per_dose: 1, scheduled_time: minutes(offset),
  due_from: minutes(offset - 30), expires_at: minutes(offset + 180), taken_at: null, ...more,
});

async function open(page: Page, today: () => unknown[] | null) {
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: '王秀英', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} } });
    }
    if (path === '/api/notify/settings') return route.fulfill({ json: { overdose_protection: true } });
    if (path === '/api/conversations') return route.fulfill({ json: { items: [], total: 0, has_more: false } });
    if (path === '/api/memory') return route.fulfill({ json: { enabled: false, items: [] } });
    if (path === '/api/reachy/status') return route.fulfill({ json: { paired: false } });
    if (path === '/api/reachy/checkin') return route.fulfill({ status: 409, json: { detail: 'robot_not_paired' } });
    if (path === '/api/medications/today') {
      const doses = today();
      return doses ? route.fulfill({ json: doses }) : route.fulfill({ status: 503, json: {} });
    }
    return route.fulfill({ json: [] });
  });
  await page.goto('/dashboard');
}

const panel = (page: Page) => page.locator('#next-medicine');
const shot = async (page: Page, name: string) => {
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/home-${name}.png`, fullPage: true });
};

test('a due dose: its name, not taken yet, and one button that starts it', async ({ page }) => {
  await open(page, () => [dose(1, '脈優 5 毫克', 'taken', -240, { taken_at: minutes(-234) }), dose(2, '庫魯化 500 毫克', 'pending', 0),
    dose(3, '立普妥 10 毫克', 'pending', 400)]);
  await expect(panel(page)).toContainText('庫魯化 500 毫克');
  await expect(panel(page)).toContainText('這一次還沒吃');
  await expect(page.getByRole('region', { name: '今日服藥時程' })).toContainText('已服用 脈優 5 毫克');
  await expect(panel(page)).not.toContainText('立普妥');
  await expect(panel(page).getByRole('link', { name: '立即服用' })).toHaveAttribute('href', '/intake?intake=2&start=1');
  await shot(page, 'due');
});

test('every page that is not a tab has a large tile, and 小慈 is one press away', async ({ page }) => {
  await open(page, () => [dose(2, '庫魯化 500 毫克', 'pending', 0)]);   // the menu itself: menu.spec.ts
  const tiles = page.getByRole('navigation', { name: '常用功能' });
  await expect(tiles.getByRole('link')).toHaveCount(5);
  for (const name of ['掃描處方', '我的心情', '服藥紀錄', '家人', '聊天紀錄']) {
    const box = await tiles.getByRole('link', { name, exact: true }).boundingBox();
    expect(box!.height, name).toBeGreaterThanOrEqual(56);
  }
  await tiles.getByRole('link', { name: '聊天紀錄' }).click();
  await expect(page).toHaveURL(/conversations$/);
  await page.getByRole('link', { name: '回首頁' }).click();
  await expect(page).toHaveURL(/dashboard$/);
  await page.getByRole('button', { name: '現在和小慈聊聊' }).click();
  await expect(page.getByText('請先在設定中配對 Reachy 機器人。')).toBeVisible();
});

test('小慈 is called connected only while the server hears from it, and nothing is said when that is not known', async ({ page }) => {
  let robot: object | null = { paired: true, online: true };
  await open(page, () => []);
  await page.route('**/api/reachy/status', route => (robot ? route.fulfill({ json: robot }) : route.fulfill({ status: 503, json: {} })));
  await page.reload();
  await expect(page.getByText('小慈連線中')).toBeVisible();
  robot = { paired: true, online: false };
  await page.reload();
  await expect(page.getByText('小慈沒有連線')).toBeVisible();
  await expect(page.getByText('小慈連線中')).toHaveCount(0);
  robot = null;
  const answered = page.waitForResponse('**/api/reachy/status');
  await page.reload();
  await answered;
  await expect(page.getByRole('button', { name: '現在和小慈聊聊' })).toBeVisible();
  await expect(page.getByText(/小慈(連線中|沒有連線)/)).toHaveCount(0);
});

test('today\'s times stand side by side: the real time of a taken one, and the one that counts now is in sight', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-12-20T12:05:00'));
  const at = (time: string) => `2026-12-20T${time}:00`;
  const one = (id: number, time: string, status: string, more = {}) => ({ ...dose(id, `藥 ${id}`, status, 0), scheduled_time: at(time),
    due_from: at(time), expires_at: null, ...more });
  await open(page, () => [one(1, '06:30', 'missed', { expires_at: at('09:00') }), one(2, '08:00', 'taken', { taken_at: at('08:06') }),
    one(3, '12:00', 'pending'), one(4, '12:00', 'pending'), one(5, '20:00', 'pending')]);
  const strip = page.getByRole('region', { name: '今日服藥時程' });
  await expect(strip.getByRole('listitem')).toHaveCount(4);
  await expect(strip.getByRole('listitem').nth(0)).toContainText('已錯過，請勿補吃');
  await expect(strip.getByRole('listitem').nth(1)).toContainText('已服用，08:06 吃的');
  await expect(strip.getByRole('listitem').nth(2)).toContainText('2 種藥');
  await expect(strip.locator('[aria-current="time"]')).toContainText('這一次還沒吃');
  await strip.scrollIntoViewIfNeeded();
  await expect(strip.locator('[aria-current="time"]')).toBeInViewport({ ratio: 1 });
  await expect(panel(page)).toContainText('中午服藥');
  await expect(panel(page)).toContainText('還有 1 種藥要吃');
});

test('nothing to take now, a dose waiting for an answer, the day done, and no medicine', async ({ page }) => {
  let doses: unknown[] = [dose(1, '脈優 5 毫克', 'missed', -240), dose(3, '立普妥 10 毫克', 'pending', 400)];
  await open(page, () => doses);
  await expect(panel(page)).toContainText('現在不用吃藥');
  await expect(panel(page)).toContainText('今天錯過 1 次，請勿補吃。');
  await expect(panel(page).getByRole('link')).toHaveCount(0);
  await shot(page, 'later');
  doses = [dose(1, '脈優 5 毫克', 'pending_confirmation', -240)];
  await page.reload();
  await expect(panel(page).getByRole('button', { name: '已服用' })).toBeVisible();
  await expect(panel(page).getByRole('button', { name: '未服用' })).toBeVisible();
  await shot(page, 'awaiting');
  doses = [dose(1, '脈優 5 毫克', 'taken', -240, { taken_at: minutes(-234) })];
  await page.reload();
  await expect(panel(page)).toContainText('今天的藥都吃完了');
  await shot(page, 'done');
  doses = [];
  await page.reload();
  await expect(panel(page)).toContainText('今日無排定用藥');
});

test('when the record cannot be read the page says so and never shows "not taken yet"', async ({ page }) => {
  let works = false;
  await open(page, () => (works ? [dose(2, '庫魯化 500 毫克', 'pending', 0)] : null));
  await expect(panel(page)).toContainText('現在查不到您的用藥紀錄');
  await expect(panel(page)).not.toContainText('還沒吃');
  await shot(page, 'unknown');
  works = true;
  await panel(page).getByRole('button', { name: '再試一次' }).click();
  await expect(panel(page)).toContainText('這一次還沒吃');
});

test('a dose 小慈 records while the page is open changes the answer by itself', async ({ page }) => {
  await page.clock.install();
  let taken = false;
  await open(page, () => [dose(2, '庫魯化 500 毫克', taken ? 'taken' : 'pending', 0, { taken_at: taken ? minutes(1) : null })]);
  await page.clock.runFor(100);
  await expect(panel(page)).toContainText('這一次還沒吃');
  taken = true;
  await page.clock.runFor(31_000);
  await expect(panel(page)).toContainText('今天的藥都吃完了');
});

test('long names, 320 px and a desktop screen have no sideways scroll', async ({ page }) => {
  await open(page, () => [dose(2, 'Allegra (Fexofenadine hydrochloride) 60mg/tab 艾來錠', 'pending', 0), dose(3, 'Zinc', 'pending', 0)]);
  for (const width of [320, 390, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(panel(page)).toContainText('還有 1 種藥要吃');
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), String(width)).toBeLessThanOrEqual(0);
    await shot(page, `long-${width}`);
  }
});
