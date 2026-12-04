import { expect, test, type Page } from '@playwright/test';

// A dose 小慈 could not verify waits for family (pending_confirmation). The Dashboard answers it itself, so the
// answer costs no LINE message (API fully mocked).

async function seedSession(page: Page) {
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Dose Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
}

const at = (hours: number, minutes: number) => {
  const day = new Date();
  day.setHours(hours, minutes, 0, 0);
  return day.toISOString();
};

const awaitingDose = {
  id: 81, med_id: 9, name: 'Acetal 500mg', dosage: '500mg', status: 'pending_confirmation', pills_remaining: 27,
  units_per_dose: 1, scheduled_time: at(8, 0), due_from: at(7, 30), taken_at: null,
};

async function mockApi(page: Page, answer: { status: number; json: unknown }) {
  const posts: unknown[] = [];
  let answered = false;
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} } });
    }
    if (path === '/api/reachy/status') return route.fulfill({ json: { paired: false } });
    if (path === '/api/conversations') return route.fulfill({ json: { items: [], total: 0, has_more: false } });
    if (path === '/api/notify/settings') return route.fulfill({ json: { overdose_protection: true } });
    if (path === '/api/history/insights') return route.fulfill({ status: 503, json: { detail: 'unavailable' } });
    if (path === '/api/medications/today') {
      const taken = answered && answer.status === 200;
      return route.fulfill({ json: [taken ? { ...awaitingDose, status: 'taken', taken_at: at(8, 0) } : awaitingDose] });
    }
    if (path === '/api/medications/intake/81/confirm') {
      posts.push(route.request().postDataJSON());
      answered = true;
      return route.fulfill({ status: answer.status, json: answer.json });
    }
    return route.fulfill({ json: [] });
  });
  return posts;
}

test('a dose waiting for family is answered Taken on the Dashboard', async ({ page }) => {
  await seedSession(page);
  const posts = await mockApi(page, { status: 200, json: { resolution: 'confirmed', intk_ids: [81], refused: [],
    not_due: [], stock_empty: [] } });
  await page.goto('/dashboard');
  await expect(page.getByText('小慈無法確認這次服藥，請確認是否已經吃了。')).toBeVisible();
  const taken = page.getByRole('button', { name: '已服用', exact: true });
  await expect(taken).toBeVisible();
  await expect(page.getByRole('button', { name: '未服用', exact: true })).toBeVisible();
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/dose-confirm-phone.png`, fullPage: true });
  await taken.click();
  expect(posts).toEqual([{ answer: 'taken' }]);
  await expect(page.getByRole('button', { name: '已服用', exact: true })).toHaveCount(0);
});

test('an answer that came too late says so', async ({ page }) => {
  await seedSession(page);
  const posts = await mockApi(page, { status: 404, json: { detail: 'no_open_confirmation' } });
  await page.goto('/dashboard');
  await page.getByRole('button', { name: '未服用', exact: true }).click();
  expect(posts).toEqual([{ answer: 'not_taken' }]);
  await expect(page.getByText('這個確認已經回覆過或已過期。')).toBeVisible();
});

test('desktop layout of the waiting dose', async ({ page }) => {
  test.skip(!process.env.SHOT_DIR, 'screenshot only');
  await page.setViewportSize({ width: 1366, height: 900 });
  await seedSession(page);
  await mockApi(page, { status: 200, json: { resolution: 'confirmed', intk_ids: [81], refused: [], not_due: [], stock_empty: [] } });
  await page.goto('/dashboard');
  await expect(page.getByRole('button', { name: '已服用', exact: true })).toBeVisible();
  await page.screenshot({ path: `${process.env.SHOT_DIR}/dose-confirm-desktop.png`, fullPage: true });
});
