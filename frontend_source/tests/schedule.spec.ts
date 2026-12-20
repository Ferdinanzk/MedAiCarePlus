import { expect, test, type Page } from '@playwright/test';

// The timetable (/schedule, API fully mocked, invented medicines): what the server would start now, what became of the
// other doses in the words of the Today page, and the way to a medicine's times.

const LONG = 'Amoxicillin/Clavulanate 500mg 複方膜衣錠';
const hoursFromNow = (hours: number) => new Date(Date.now() + hours * 3_600_000).toISOString();
const dose = (id: number, name: string, hours: number, status = 'pending', more = {}) => ({
  id, med_id: id, name, dosage: null, status, pills_remaining: 20, units_per_dose: 1, dose_form: 'solid_oral', schedule_time: null,
  scheduled_time: hoursFromNow(hours), due_from: hoursFromNow(hours), expires_at: null, taken_at: null, slot_label: 'x', use_before: null,
  use_before_warning: null, emotion: null, ...more,
});

async function open(page: Page, doses: object[] | null | 'silent') {
  const dates: string[] = [];
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/medications/today') {
      dates.push(url.searchParams.get('date') ?? '');
      if (doses === 'silent') return undefined;
      return doses ? route.fulfill({ json: doses }) : route.fulfill({ status: 503, json: {} });
    }
    const json = url.pathname === '/api/consent/status' ? { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} }
      : url.pathname === '/api/notify/settings' ? { overdose_protection: true }
        : url.pathname === '/api/reachy/status' ? { paired: false }
          : url.pathname === '/api/medications' ? [{ id: 2, name: 'ZINC', is_active: true, total_pills: 30, pills_remaining: 20, dose_form: 'solid_oral', units_per_dose: 1,
            schedule_time: JSON.stringify({ morning: true }), prescription_meta: null }] : [];
    return route.fulfill({ json });
  });
  await page.goto('/schedule');
  return dates;
}
const row = (page: Page, name: string) => page.locator('div').filter({ has: page.getByRole('heading', { level: 3, name }) }).last();

test('a missed medicine keeps its whole name on a phone, and nothing covers it', async ({ page }) => {
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await open(page, [dose(1, LONG, -3, 'pending', { expires_at: hoursFromNow(-1) }), dose(2, 'ZINC', -0.1)]);
    const name = page.getByRole('heading', { name: LONG });
    const words = page.getByText('已錯過，請勿補吃');
    await expect(words).toBeVisible();
    const [a, b] = [(await name.boundingBox())!, (await words.boundingBox())!];
    expect(a.width).toBeGreaterThan(width * 0.6);
    expect(b.y).toBeGreaterThanOrEqual(a.y + a.height - 1);             // under the name, not over it
    expect(await name.evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await expect(page.getByRole('link', { name: `立即服用: ${LONG}` })).toHaveCount(0);   // never made up for
    await expect(page.getByRole('link', { name: '立即服用: ZINC' })).toBeVisible();
  }
});

test('a dose that waits for the family says not to take it again, and leads to the answer', async ({ page }) => {
  await open(page, [dose(1, 'ZINC', -0.2, 'pending_confirmation')]);
  await expect(page.getByText('等待家人確認')).toBeVisible();
  await expect(page.getByText('還沒確認以前，請先不要再吃。')).toBeVisible();
  await expect(page.getByRole('link', { name: /立即服用/ })).toHaveCount(0);
  await page.getByRole('link', { name: '回答有沒有吃' }).click();
  await expect(page).toHaveURL(/\/today$/);
});

test('another day is asked for by its date and shows only its times; "change the time" opens that medicine and comes back', async ({ page }) => {
  const dates = await open(page, [dose(2, 'ZINC', -0.1)]);
  await expect(page.getByRole('link', { name: '立即服用: ZINC' })).toBeVisible();
  await page.getByRole('list', { name: '看哪一天' }).getByRole('button').nth(1).click();
  await expect(row(page, 'ZINC')).toBeVisible();
  await expect(page.getByRole('link', { name: /立即服用/ })).toHaveCount(0);
  await expect(page.getByText('這一次還沒吃')).toHaveCount(0);
  const day = (ahead: number) => { const d = new Date(); d.setDate(d.getDate() + ahead); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  expect([...new Set(dates)]).toEqual([day(0), day(1)]);

  await page.getByRole('link', { name: '改時間: ZINC' }).click();
  await expect(page.getByRole('dialog', { name: '編輯藥物' })).toContainText('ZINC');
  await expect(page.getByRole('checkbox', { name: '早上 08:00' })).toBeInViewport();
  await page.getByRole('button', { name: '取消' }).click();
  await expect(page).toHaveURL(/\/schedule$/);
});

test('a timetable that could not be read is never shown as an empty one', async ({ page }) => {
  await open(page, null);
  await expect(page.getByRole('alert')).toContainText('現在讀不到服藥時間表');
  await expect(page.getByText('這一天沒有排定的藥')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '再試一次' })).toBeVisible();
});

test('a timetable that never answers says so after ten seconds', async ({ page }) => {
  await open(page, 'silent');
  await expect(page.getByRole('status')).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('現在讀不到服藥時間表', { timeout: 13_000 });
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(page.getByRole('status')).toBeVisible();          // something happens at once
  await expect(page.getByRole('alert')).toHaveCount(0);
});
