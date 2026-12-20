import { expect, test, type Page } from '@playwright/test';

// Registering the face and LINE (API fully mocked; needs the test browser's fake camera): every word in the page's language.

async function open(page: Page, enroll: { status: number; json: unknown }) {
  await page.addInitScript(() => {
    localStorage.setItem('face_auth_session', 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: '王秀英', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  let pose = 0;
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} } });
    }
    if (path === '/api/face/enrollment-status') return route.fulfill({ json: { enrolled: false } });
    if (path === '/api/auth/onboarding-status') return route.fulfill({ json: { face_enrolled: false, onboarding_complete: false } });
    if (path === '/api/family/contacts' && route.request().method() === 'POST') return route.fulfill({ json: { code: '482913' } });
    if (path === '/api/face/check-pose') {
      // The person follows the words: each pose is held until the page has its photo. The server names a turn as the
      // camera sees it, so the person's own left comes back as 'right'.
      const direction = ['front', 'right', 'left'][Math.min(pose, 2)];
      return route.fulfill({ json: { detected: true, direction, stub: false, face_size_ratio: 0.4 } });
    }
    if (path === '/api/face/enroll') return route.fulfill(enroll);
    return route.fulfill({ json: [] });
  });
  await page.goto('/onboarding');
  return { turn: () => { pose += 1; } };
}

/** Words a Chinese page may keep: the product and LINE. */
const latin = async (page: Page) => ((await page.locator('main').innerText()).match(/[A-Za-z]{2,}/g) ?? [])
  .filter(word => !['LINE', 'App'].includes(word));

async function takePhotos(page: Page, turn: () => void) {
  await page.getByRole('button', { name: '開啟相機' }).click();
  for (const words of ['請直視前方', '請把頭稍微向左轉', '請把頭稍微向右轉']) {
    await expect(page.getByText(words)).toBeVisible({ timeout: 12_000 });
    expect(await latin(page)).toEqual([]);
    await expect(page.getByText('請不要動…')).toBeVisible({ timeout: 8_000 });
    if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/setup-${words}.png`, fullPage: true });
    await expect(page.getByText(words)).toHaveCount(0, { timeout: 12_000 }).catch(() => undefined);
    turn();
  }
}

test('face registration, LINE and the end are all in Chinese', async ({ page }) => {
  test.setTimeout(90_000);
  const { turn } = await open(page, { status: 200, json: { saved: ['1', '2', '3'], face_label: 'x' } });
  await expect(page.getByRole('heading', { name: '請拍 3 張臉部照片' })).toBeVisible();
  expect(await latin(page)).toEqual([]);
  await takePhotos(page, turn);
  await expect(page.getByRole('heading', { name: '連結您的 LINE' })).toBeVisible({ timeout: 15_000 });
  expect(await latin(page)).toEqual([]);
  await page.getByLabel('您的名字').fill('王秀英');
  await page.getByRole('button', { name: '取得代碼' }).click();
  await expect(page.getByText('482913')).toBeVisible();
  expect(await latin(page)).toEqual([]);
  if (process.env.SHOT_DIR) await page.screenshot({ path: `${process.env.SHOT_DIR}/setup-line.png`, fullPage: true });
  await page.getByRole('button', { name: '下一步' }).click();
  await expect(page.getByRole('heading', { name: '設定完成！' })).toBeVisible();
});

test("the server's English refusal is said in Chinese, with the photo's name", async ({ page }) => {
  test.setTimeout(90_000);
  const { turn } = await open(page, { status: 400, json: { error: 'Two faces in photo 1' } });
  await takePhotos(page, turn);
  await expect(page.getByRole('alert')).toHaveText('「左側」這張照片有兩個人，請一個人再拍一次。', { timeout: 15_000 });
});

test('the same page in English', async ({ page }) => {
  await open(page, { status: 200, json: {} });
  await page.getByRole('button', { name: '中文' }).click();
  await expect(page.getByRole('heading', { name: 'Set up your account' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start camera' })).toBeVisible();
  expect(await page.locator('main').innerText()).not.toMatch(/[\u4e00-\u9fff]{3,}/);
});

test('skipping the photos asks once and says what it means; going on keeps the photos step', async ({ page }) => {
  await open(page, { status: 200, json: {} });
  await page.getByRole('button', { name: '先跳過' }).click();
  const question = page.getByRole('dialog', { name: '要先跳過拍照嗎？' });
  await expect(question).toContainText('小慈在吃藥時間認不出您，也不能用臉部登入');
  await question.getByRole('button', { name: '繼續拍照' }).click();
  await expect(page.getByRole('button', { name: '開啟相機' })).toBeVisible();
  await page.getByRole('button', { name: '先跳過' }).click();
  await question.getByRole('button', { name: '先跳過' }).click();
  await expect(page.getByRole('heading', { name: '連結您的 LINE' })).toBeVisible();
  await page.getByRole('button', { name: '先跳過' }).click();   // LINE too: the setup still ends, and the app can be used
  await expect(page.getByRole('heading', { name: '設定完成！' })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('onboarding_complete'))).toBe('1');
});

test('a face that belongs to another account leads to the face login, not to a dead end', async ({ page }) => {
  test.setTimeout(90_000);
  const { turn } = await open(page, { status: 409, json: { error: 'face_already_registered' } });
  await takePhotos(page, turn);
  await expect(page.getByRole('alert')).toContainText('這張臉已經註冊在另一個帳戶', { timeout: 15_000 });
  await expect(page.getByRole('link', { name: '隱私與資料' })).toHaveAttribute('href', '/privacy-settings');
  await page.getByRole('button', { name: '前往臉部登入' }).click();
  await page.waitForURL('**/login');
});

test('a session that ended during the setup says so and leads to the login', async ({ page }) => {
  await open(page, { status: 200, json: {} });
  await page.route('**/api/face/enrollment-status', route => route.fulfill({ status: 401, json: {} }));
  await page.reload();
  await expect(page.getByRole('alert')).toContainText('您已經登出，請重新登入再繼續。');
  await page.getByRole('button', { name: '重新登入' }).click();
  await page.waitForURL('**/login');
});

test('on Kebbi\'s screen: the words, the whole camera picture and the answer under it are in sight together', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 540 });
  await open(page, { status: 200, json: {} });
  await page.getByRole('button', { name: '開啟相機' }).click();
  const video = page.locator('video');
  await expect(page.getByText('請直視前方')).toBeInViewport({ ratio: 1 });
  await expect(video).toBeInViewport({ ratio: 1 });
  await expect(page.getByText('請不要動…')).toBeInViewport({ ratio: 1 });
  const square = await video.evaluate(one => ({ box: one.parentElement!.clientHeight, video: one.clientHeight }));
  expect(square.video).toBe(square.box);   // Chrome 88 left the lowest quarter empty, and the oval did not fit the face
});
