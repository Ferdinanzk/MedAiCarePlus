import { expect, test, type Page } from '@playwright/test';

// My medicines and the chats on a phone (API fully mocked): full-width names, and no long scroll past the memories.

const med = (id: number, name: string, times: object, more = {}) => ({
  id, name, dosage: null, is_active: true, total_pills: 90, pills_remaining: 24, instructions: '飯後服用', warning: null,
  pill_description: null, use_before: null, dose_form: 'solid_oral', units_per_dose: 1, schedule_time: times,
  prescription_meta: null, ...more,
});
const LONG = 'Allegra (Fexofenadine hydrochloride) 60mg/tab 艾來錠';
const note = (index: number) => ({
  kind: ['person', 'like', 'routine', 'event'][index % 4], subject: `s${index}`, text: `筆記 ${index}`, event_date: null,
  source: 'chat', learned_at: new Date().toISOString(), conversation_ids: ['a'],
});

async function open(page: Page, path: string, notes = 60) {
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url()).pathname;
    const json = url === '/api/consent/status' ? { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} }
      : url === '/api/notify/settings' ? { overdose_protection: true }
      : url === '/api/reachy/status' ? { paired: false }
      : url === '/api/memory' ? { enabled: true, items: Array.from({ length: notes }, (_, index) => note(index)) }
      : url === '/api/conversations' ? { items: [{ id: 'c', started_at: new Date().toISOString(), ended_at: new Date().toISOString(),
        mood: 'happy', risk_flag: false, summary: '聊到陽台上的花', patient_turns: 3 }], total: 1, has_more: false }
      : url === '/api/history/intakes' ? { items: [], total: 0, limit: 50, offset: 0, has_more: false }
      : url === '/api/history/summary' ? { start: '', end: '', due: 0, taken: 0, adherence: null, streak_days: 0, days: [] }
      : url === '/api/medications' ? [med(1, LONG, { morning: true, noon: true, night: true }), med(2, 'Zinc', {})]
      : [];
    return route.fulfill({ json });
  });
  await page.route('**/api/history/insights**', route => route.fulfill({ status: 503, json: {} }));
  await page.goto(path);
}

for (const width of [320, 390]) {
  test(`at ${width} px a medicine is listed once, its name has the full width and its buttons have words`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await open(page, '/medications');
    const name = page.getByRole('heading', { name: LONG });
    await expect(name).toHaveCount(1);   // three times a day, one card
    expect((await name.boundingBox())!.width).toBeGreaterThan(width * 0.7);
    const card = page.getByRole('article').filter({ has: name });
    await expect(card).toContainText('飯後服用');
    for (const word of ['補藥', '編輯', '停用']) await expect(card.getByText(word, { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}

test('with 60 memories the newest chat is on the first screen, and a group shows 5 until asked for all', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, '/conversations');
  await expect(page.getByText('聊到陽台上的花')).toBeInViewport();
  await expect(page.getByText('筆記 1', { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: '小慈記得的事' }).click();
  await page.getByRole('button', { name: '喜歡的事 (15)' }).click();
  await expect(page.getByRole('main').getByRole('listitem')).toHaveCount(5);
  await page.getByRole('button', { name: '顯示全部 15 則' }).click();
  await expect(page.getByRole('main').getByRole('listitem')).toHaveCount(15);
});
