import { expect, test, type Page } from '@playwright/test';

/** After a change of the face recognition everybody must register again (GET /api/face/enrollment-status `ask`). */
async function open(page: Page, face: object, path = '/dashboard', enroll: object = {}) {
  const sent: string[] = [];
  let status = face;
  await page.addInitScript(() => {
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Amy', loginAt: '2026-12-20T00:00:00Z', u_id: 3 }));
    localStorage.setItem('face_auth_token', 'tok');
    localStorage.setItem('onboarding_complete', '1');
    localStorage.setItem('onboarding_face_done', '1');
  });
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url()).pathname;
    if (route.request().method() === 'POST') sent.push(url);
    if (url === '/api/face/enrollment-status') return route.fulfill({ json: status });
    if (url === '/api/face/check-pose') {   // the pose the page asks for, close enough, named as the camera sees it
      const seen = sent.filter(path => path === url).length;
      return route.fulfill({ json: { detected: true, stub: false, face_size_ratio: 0.4, direction: ['front', 'right', 'left'][Math.min(2, Math.floor((seen - 1) / 6))] } });
    }
    if (url === '/api/face/enroll') {
      status = { enrolled: true, count: 3, again: false, ask: false };
      return route.fulfill({ json: enroll });
    }
    if (url === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false,
        scopes: { core: { granted: true, terms_version: '2026-10', kind: 'core' } } } });
    }
    if (url === '/api/auth/onboarding-status') return route.fulfill({ json: { onboarding_complete: true, face_enrolled: false } });
    if (url === '/api/reachy/status') return route.fulfill({ json: { paired: false } });
    if (url === '/api/conversations') return route.fulfill({ json: { items: [], total: 0, has_more: false } });
    if (url === '/api/notify/settings') return route.fulfill({ json: { overdose_protection: true } });
    if (url === '/api/history/insights') return route.fulfill({ status: 503, json: { detail: 'unavailable' } });
    return route.fulfill({ json: [] });
  });
  await page.goto(path);
  return sent;
}

test('an account known only to the old recognition is asked to register again, and can put it off', async ({ page }) => {
  await open(page, { enrolled: false, count: 0, again: true, ask: true });
  await expect(page.getByText('請重新登錄您的臉部')).toBeVisible();
  await expect(page.getByText(/您的帳戶、藥品和紀錄都沒有改變/)).toBeVisible();
  const button = page.getByRole('link', { name: '現在拍 3 張照片' });
  expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(48);
  await button.click();
  // Setup was finished long ago: the page stays on the face, without the other steps, and without a second notice.
  await expect(page.getByRole('heading', { name: '請重新登錄您的臉部' })).toBeVisible();
  await page.waitForTimeout(500);
  expect(new URL(page.url()).pathname).toBe('/onboarding');
  await expect(page.getByText('Family', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('link', { name: '現在拍 3 張照片' })).toHaveCount(0);
  await page.getByRole('button', { name: '先不要' }).click();
  await page.waitForURL('**/dashboard');
  const line = page.getByRole('link', { name: '請重新登錄您的臉部' });
  await expect(line).toBeVisible();   // still true, so still said, in one line that leads to the photos
  expect((await line.boundingBox())!.height).toBeLessThan(110);
  await expect(page.getByRole('button', { name: '先不要' })).toHaveCount(0);
});

test('"not now" on the notice itself leaves one line on it, and every other page has only that line', async ({ page }) => {
  await open(page, { enrolled: false, count: 0, again: true, ask: true }, '/medications');
  const line = page.getByRole('link', { name: '請重新登錄您的臉部' });
  await expect(line).toBeVisible();
  await expect(page.getByRole('button', { name: '先不要' })).toHaveCount(0);
  await page.getByRole('navigation', { name: '主要導覽' }).getByRole('link', { name: '首頁' }).click();
  await page.getByRole('button', { name: '先不要' }).click();
  await expect(page.getByRole('button', { name: '先不要' })).toHaveCount(0);
  await line.click();
  await expect(page.getByRole('button', { name: '開啟相機' })).toBeVisible();
});

test('three new photos end the notice', async ({ page }) => {
  test.setTimeout(90_000);
  const sent = await open(page, { enrolled: false, count: 0, again: true, ask: true }, '/onboarding?face=again',
    { saved: ['1', '2', '3'], face_label: 'amy' });
  await page.getByRole('button', { name: '開啟相機' }).click();
  await expect(page.getByRole('navigation', { name: '主要導覽' })).toHaveCount(0);   // a wrong tap would stop the photos
  await expect(page.getByText('請直視前方')).toBeVisible();
  await expect(page.getByText('請不要動…')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole('heading', { name: '臉部登錄好了！' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: '前往首頁' }).click();
  await page.waitForURL('**/dashboard');
  expect(sent.filter(path => path === '/api/face/enroll')).toHaveLength(1);
  expect(sent).not.toContain('/api/auth/onboarding-complete');
  await expect(page.getByText('請重新登錄您的臉部')).toHaveCount(0);
});

test('the page left while the phone still asks for the camera: the camera does not stay on', async ({ page }) => {
  await page.addInitScript(() => {
    const now = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    const held = window as unknown as { allow: () => void; stream?: MediaStream };
    navigator.mediaDevices.getUserMedia = async wish => {
      await new Promise<void>(resolve => { held.allow = resolve; });
      return held.stream = await now(wish);
    };
  });
  await open(page, { enrolled: false, count: 0, again: true, ask: true }, '/onboarding?face=again');
  await page.getByRole('button', { name: '開啟相機' }).click();
  await page.getByRole('link', { name: '回首頁' }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.evaluate(() => (window as unknown as { allow: () => void }).allow());
  await expect.poll(() => page.evaluate(() => (window as unknown as { stream?: MediaStream }).stream?.getTracks().map(track => track.readyState))).toEqual(['ended']);
});

test('a refused photo is explained in the page\'s language, and the person can try again', async ({ page }) => {
  test.setTimeout(90_000);
  const sent = await open(page, { enrolled: false, count: 0, again: true, ask: true }, '/onboarding?face=again',
    { error: 'Two faces in photo 1' });
  await page.getByRole('button', { name: '開啟相機' }).click();
  await expect(page.getByText('「左側」這張照片有兩個人，請一個人再拍一次。')).toBeVisible({ timeout: 60_000 });
  expect(new URL(page.url()).pathname).toBe('/onboarding');
  // Time to read why: the camera takes nothing more until the press.
  const checks = () => sent.filter(path => path === '/api/face/check-pose').length;
  await page.waitForTimeout(1000);
  const before = checks();
  await page.waitForTimeout(2000);
  expect(checks()).toBe(before);
  await page.getByRole('button', { name: '再拍一次' }).click();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.getByText('請直視前方')).toBeVisible();
  await expect.poll(checks).toBeGreaterThan(before);
});

for (const path of ['/dashboard', '/onboarding?face=again']) {
  test(`at twice the text size nothing on a phone is cut off: ${path}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, { enrolled: false, count: 0, again: true, ask: true }, path);
    await page.addStyleTag({ content: 'html { font-size: 200% }' });
    await expect(page.getByText('請重新登錄您的臉部')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
}

test('a robot that does not know its patient yet asks for a first registration', async ({ page }) => {
  await open(page, { enrolled: false, count: 0, again: false, ask: true });
  await expect(page.getByText('請登錄您的臉部')).toBeVisible();
  await page.getByRole('link', { name: '現在拍 3 張照片' }).click();
  await expect(page.getByRole('heading', { name: '請登錄您的臉部' })).toBeVisible();
});

for (const [name, face] of [['registered', { enrolled: true, count: 3, again: false, ask: false }],
  ['without a robot, never registered', { enrolled: false, count: 0, again: false, ask: false }]] as const) {
  test(`no notice for an account that is ${name}`, async ({ page }) => {
    const answered = page.waitForResponse('**/api/face/enrollment-status');
    await open(page, face);
    await answered;
    await page.waitForTimeout(300);
    await expect(page.getByRole('link', { name: '現在拍 3 張照片' })).toHaveCount(0);
  });
}
