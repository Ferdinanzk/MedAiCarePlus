import { expect, test, type Page } from '@playwright/test';

const COPY: Record<string, { en: string; zh: string }> = {
  come_closer: { en: 'Please come closer to the camera.', zh: '請靠近鏡頭一點。' },
  no_face: { en: 'Please come closer to the camera.', zh: '請靠近鏡頭一點。' },
  two_faces: { en: 'Two people are close to the camera. Please let one person come closer.', zh: '有兩個人靠近鏡頭，請讓一個人靠近一點。' },
  not_live: { en: 'Please look at the camera yourself.', zh: '請本人看著鏡頭。' },
  unknown: { en: 'Your face was not recognised. Please sign in with your email instead.', zh: '認不出您的臉，請改用電子郵件登入。' },
};

interface Mock { bodies: Buffer[]; release: () => void }

async function mockLogin(page: Page, answer: object | { status: number }, hold = false): Promise<Mock> {
  const mock: Mock = { bodies: [], release: () => undefined };
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/face/login') {
      mock.bodies.push(route.request().postDataBuffer() ?? Buffer.alloc(0));
      if (hold) await new Promise<void>(resolve => { mock.release = resolve; });
      if ('status' in answer) return route.fulfill({ status: answer.status, json: {} });
      return route.fulfill({ json: answer });
    }
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false,
        scopes: { core: { granted: true, terms_version: '2026-10', kind: 'core' } } } });
    }
    if (path === '/api/reachy/status') return route.fulfill({ json: { paired: false } });
    return route.fulfill({ json: [] });
  });
  return mock;
}

async function openFaceLogin(page: Page, lang: 'en' | 'zh') {
  await page.goto('/login');
  // The app starts in Traditional Chinese, so switch to English before checking English words.
  if (lang === 'en') {
    await page.getByRole('button', { name: '中文' }).first().click({ timeout: 3000 }).catch(() => undefined);
    await expect(page.getByRole('button', { name: 'EN' }).first()).toBeVisible();
  }
  await page.getByRole('button', { name: /^(Start face sign-in|開始臉部登入)$/ }).click();   // the camera opens only now
  const button = page.getByRole('button', { name: /^(Sign in with your face|用臉部登入|Scanning…|掃描中…)$/ });
  await expect(button).toBeEnabled({ timeout: 15000 });
  return button;
}

const files = (body: Buffer) => (body.toString('latin1').match(/name="files"/g) ?? []).length;

test('one press sends exactly 5 files, and the button is disabled and says Scanning meanwhile', async ({ page }) => {
  const mock = await mockLogin(page, { identified: false, reason: 'unknown', frames: [] }, true);
  const button = await openFaceLogin(page, 'en');
  const height = (await button.boundingBox())!.height;
  await button.click();
  await expect(button).toBeDisabled();
  await expect(button).toContainText('Scanning…');
  await expect.poll(() => mock.bodies.length).toBe(1);
  expect(files(mock.bodies[0])).toBe(5);
  expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(height);
  mock.release();
  await expect(page.getByText(COPY.unknown.en)).toBeVisible();
  await expect(button).toBeEnabled();
});

for (const reason of Object.keys(COPY)) {
  test(`reason ${reason} shows its copy in English and in Chinese`, async ({ page }) => {
    await mockLogin(page, { identified: false, reason, frames: [] });
    for (const lang of ['en', 'zh'] as const) {
      const button = await openFaceLogin(page, lang);
      await button.click();
      await expect(page.getByText(COPY[reason][lang])).toBeVisible();
    }
  });
}

test('match with a token goes to the dashboard', async ({ page }) => {
  await mockLogin(page, { identified: true, name: 'Amy', distance: 0.1, reason: 'match', token: 'tok', u_id: 3, frames: [] });
  const button = await openFaceLogin(page, 'en');
  await button.click();
  await page.waitForURL('**/dashboard');
  expect(await page.evaluate(() => localStorage.getItem('face_auth_token'))).toBe('tok');
});

test('a server error keeps the unavailable message', async ({ page }) => {
  await mockLogin(page, { status: 500 });
  const button = await openFaceLogin(page, 'en');
  await button.click();
  await expect(page.getByText('Face recognition server unavailable. Please try again later.')).toBeVisible();
});

test('model not loaded shows the unavailable message, not "come closer"', async ({ page }) => {
  await mockLogin(page, { identified: false, reason: 'no_face', error: 'Model not loaded', frames: [] });
  const button = await openFaceLogin(page, 'en');
  await button.click();
  await expect(page.getByText('Face recognition server unavailable. Please try again later.')).toBeVisible();
  await expect(page.getByText(COPY.no_face.en)).toHaveCount(0);
});

// ── Nobody is locked out: the other way in is always there, and named where it stands ──

/** How many cameras the page has running. */
const watchCameras = (page: Page) => page.addInitScript(() => {
  const streams: MediaStream[] = [];
  Object.assign(window, { cameras: () => streams.flatMap(stream => stream.getTracks()).filter(track => track.readyState === 'live').length, asked: () => streams.length });
  const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
  navigator.mediaDevices.getUserMedia = async constraints => { const stream = await open(constraints); streams.push(stream); return stream; };
});
const camera = (page: Page, what: 'cameras' | 'asked') => page.evaluate(name => (window as unknown as Record<string, () => number>)[name](), what);

async function mockEmail(page: Page, status: number) {
  const posts: unknown[] = [];
  await page.route('**/api/auth/email-login', route => {
    posts.push(route.request().postDataJSON());
    return route.fulfill({ status, json: status === 200 ? { success: true, token: 'mail-tok', user: { id: 4, name: '王秀英' } } : { success: false, error: 'x' } });
  });
  return posts;
}
const tab = (page: Page) => page.getByRole('group', { name: '登入的方法' }).getByRole('button', { name: '電子郵件' });

test('a face that is not known (an old registration too) leads to the email login in the sentence itself, and that works', async ({ page }) => {
  await watchCameras(page);
  await mockLogin(page, { identified: false, reason: 'unknown', frames: [] });
  const posts = await mockEmail(page, 200);
  const button = await openFaceLogin(page, 'zh');
  await button.click();
  const refusal = page.getByRole('alert');
  await expect(refusal).toContainText(COPY.unknown.zh);
  await refusal.getByRole('button', { name: '改用電子郵件登入' }).click();
  await expect(refusal).toHaveCount(0);
  await expect(tab(page)).toHaveAttribute('aria-pressed', 'true');
  expect(await camera(page, 'cameras')).toBe(0);   // and the camera is off again
  await page.getByLabel('電子郵件').fill(' Grandma@Example.com ');
  await page.getByLabel('密碼').fill('secret-1');
  await page.getByRole('button', { name: '登入', exact: true }).click();
  await page.waitForURL('**/dashboard');
  expect(posts).toEqual([{ email: 'grandma@example.com', password: 'secret-1' }]);
  expect(await page.evaluate(() => localStorage.getItem('face_auth_token'))).toBe('mail-tok');
});

test('a refusal that the same press can solve does not send the person away', async ({ page }) => {
  await mockLogin(page, { identified: false, reason: 'come_closer', frames: [] });
  const button = await openFaceLogin(page, 'zh');
  await button.click();
  await expect(page.getByRole('alert')).toHaveText(COPY.come_closer.zh);
  await expect(button).toBeEnabled();
});

test('the page asks for no camera before the press, and a blocked one says so and offers the email login', async ({ page }) => {
  await watchCameras(page);
  await mockLogin(page, {});
  await page.goto('/login');
  await expect(page.getByRole('button', { name: '開始臉部登入' })).toBeVisible();
  expect(await camera(page, 'asked')).toBe(0);
  await page.evaluate(() => { navigator.mediaDevices.getUserMedia = () => Promise.reject(new Error('blocked')); });
  await page.getByRole('button', { name: '開始臉部登入' }).click();
  await expect(page.getByRole('alert')).toContainText('相機被擋住了，或無法使用。');
  await page.getByRole('button', { name: '改用電子郵件登入' }).click();
  await expect(page.getByLabel('密碼')).toBeVisible();
});

for (const [status, words] of [[401, '電子郵件或密碼不正確。'], [500, '登入沒有成功，請再試一次。']] as const) {
  test(`an email login answered with ${status} says why and keeps what was typed`, async ({ page }) => {
    await mockLogin(page, {});
    await mockEmail(page, status);
    await page.goto('/login');
    await tab(page).click();
    await page.getByLabel('電子郵件').fill('a@b.tw');
    await page.getByLabel('密碼').fill('wrong');
    await page.getByRole('button', { name: '登入', exact: true }).click();
    await expect(page.getByRole('alert')).toHaveText(words);
    await expect(page.getByLabel('電子郵件')).toHaveValue('a@b.tw');
    await expect(page.getByRole('button', { name: '登入', exact: true })).toBeEnabled();
  });
}

test('an expired session ends on the login page, with both ways in', async ({ page }) => {
  await page.addInitScript(() => {
    if (sessionStorage.getItem('seeded')) return;
    sessionStorage.setItem('seeded', '1');
    for (const key of ['onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, '1');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Amy', u_id: 3, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'old');
  });
  await page.route('**/api/**', route => route.fulfill({ status: 401, json: { detail: 'invalid_token' } }));
  await page.goto('/medications');
  await page.waitForURL('**/login');
  await expect(page.getByRole('button', { name: '開始臉部登入' })).toBeVisible();
  await tab(page).click();
  await expect(page.getByLabel('密碼')).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('face_auth_token'))).toBeNull();
});

test('a new person finds the way to an account and to the terms', async ({ page }) => {
  await mockLogin(page, {});
  await page.goto('/login');
  await expect(page.getByRole('link', { name: '服務條款' })).toHaveAttribute('href', '/terms');
  await expect(page.getByRole('link', { name: '隱私政策' })).toHaveAttribute('href', '/privacy');
  await page.getByRole('link', { name: '第一次使用？建立帳戶' }).click();
  await expect(page.getByRole('heading', { name: '建立帳戶' })).toBeVisible();
});

test('on Kebbi\'s screen: the face login is one press without scrolling, and its answer comes into view', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 540 });
  await mockLogin(page, { identified: false, reason: 'come_closer', frames: [] });
  const button = await openFaceLogin(page, 'zh');
  await expect(page.locator('video')).toBeInViewport({ ratio: 0.99 });   // 38vh is no whole number of pixels
  await expect(button).toBeInViewport({ ratio: 1 });
  await button.click();
  await expect(page.getByRole('alert')).toHaveText(COPY.come_closer.zh);
  await expect(page.getByRole('alert')).toBeInViewport({ ratio: 1 });
  await expect(button).toBeInViewport({ ratio: 1 });
});
