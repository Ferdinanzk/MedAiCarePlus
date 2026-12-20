import { expect, test, type Page } from '@playwright/test';

// The family page (API fully mocked): who gets messages, and the way to connect a LINE, one thing on each screen.

const person = (id: number, name: string, verified: boolean, more = {}) => ({
  id, name, relationship: 'family', phone: null, line_id: verified ? `U-line-${id}` : null, verified,
  verified_at: verified ? '2026-12-18T15:00:00+08:00' : null, notify_missed: true, notify_emotion: true, notify_weekly: false,
  notify_skipped: true, notify_taken: true, share_summary: false, ...more,
});
type Call = { method: string; path: string; body: unknown };

async function open(page: Page, people: ReturnType<typeof person>[], { settings = {}, fail = [] as string[], videos = {} } = {}) {
  const calls: Call[] = [];
  const server = { people, fail, held: '', release: () => undefined as void };
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: '王秀英', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    if (method !== 'GET') calls.push({ method, path, body: request.postData() ? request.postDataJSON() : null });
    if (server.held === `${method} ${path}`) {   // this one answers only when the test says so, with the people of then
      server.held = '';
      await new Promise<void>(resolve => { server.release = resolve; });
    }
    if (server.fail.includes(`${method} ${path}`)) return route.fulfill({ status: 503, json: { detail: 'down' } });
    const contact = /^\/api\/family\/contacts\/(\d+)$/.exec(path);
    if (contact && method === 'DELETE') server.people = server.people.filter(one => one.id !== Number(contact[1]));
    if (path === '/api/family/contacts' && method === 'POST') {
      const body = request.postDataJSON();
      server.people = [...server.people, person(9, body.name, false, body)];
      return route.fulfill({ json: { id: 9, code: 'K0O7I1QX', name: body.name } });
    }
    const json = path === '/api/consent/status' ? { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} }
      : path === '/api/notify/settings' ? { notify_family_on_missed: true, notify_family_on_bad_mood: true, notify_family_on_taken: true, ...settings }
      : path === '/api/notify/generate-code' ? { code: 'AB2CDE34' }
      : path === '/api/dose-videos/status' ? { enabled: false, public_link: true, stored: 0, max_age_hours: 24, ...videos }
      : path === '/api/family/contacts' ? server.people : {};
    return route.fulfill({ json });
  });
  await page.goto('/family');
  return { calls, server };
}

const card = (page: Page, name: string) => page.getByRole('article').filter({ has: page.getByRole('heading', { name }) });
const button = (page: Page, name: string | RegExp) => page.getByRole('button', { name });
/** Somebody whose LINE is connected: one line, pressed for the messages and details. */
const row = (page: Page, name: string) => button(page, new RegExp(name));
const steps = (page: Page, words: string) => page.getByRole('list', { name: words });
const back = (page: Page, name: string) => page.getByRole('link', { name, exact: true });

test('each person has one state in words, and only who is not connected gets the connect button', async ({ page }) => {
  await open(page, [person(1, '王志明', false), person(2, '陳美玲', true), person(3, '林大偉', true,
    { notify_missed: false, notify_taken: false, notify_emotion: false })]);
  await expect(page.getByText('2 位的 LINE 連結好了，1 位還沒連結 LINE。')).toBeVisible();
  await expect(card(page, '王志明')).toContainText('還沒連結 LINE');
  await expect(card(page, '王志明').getByRole('button', { name: /連結 LINE/ })).toBeInViewport();
  await expect(row(page, '陳美玲')).toContainText('會收到 LINE 訊息');
  await expect(row(page, '林大偉')).toContainText('沒有選要收的訊息');
  await expect(button(page, /^連結 LINE/)).toHaveCount(1);
});

test('a new person is added step by step, and is connected only when the server has the code', async ({ page }) => {
  const { calls, server } = await open(page, []);
  await button(page, '加一位家人').click();
  await expect(steps(page, '第 1 步，共 4 步')).toBeVisible();
  await button(page, '家人的').click();
  await page.getByRole('textbox').fill('王志明');
  await button(page, '下一步').click();
  const qr = page.getByRole('img', { name: /QR/ });
  await expect(qr).toHaveAttribute('src', /^\/line-bot-qr-\w+\.png$/);
  expect((await qr.boundingBox())!.width).toBeGreaterThan(300);   // big enough for another phone
  await expect(page.getByRole('link', { name: '直接打開 LINE' })).toHaveAttribute('href', /^https:\/\/line\.me\/R\/ti\/p\/%40\w+$/);
  expect(calls).toEqual([{ method: 'POST', path: '/api/family/contacts', body: { name: '王志明', relationship: 'family',
    notify_missed: true, notify_taken: true, notify_emotion: true, notify_weekly: false, share_summary: false } }]);

  await button(page, '加好了，下一步').click();
  await expect(page.getByText('K0O7I1QX', { exact: true })).toBeVisible();
  await expect(page.getByText('0 是數字零、O 是英文字母、1 是數字一、I 是英文字母')).toBeVisible();
  await button(page, '已經傳了').click();
  await expect(page.getByText('還沒收到代碼')).toBeVisible();
  server.people = server.people.map(one => ({ ...one, verified: true }));
  await button(page, '已經傳了').click();
  await expect(page.getByRole('heading', { name: 'LINE 連結好了' })).toBeVisible();
  await button(page, '看家人名單').click();
  await expect(row(page, '王志明')).toContainText('會收到 LINE 訊息');
  expect(calls).toHaveLength(1);
});

test("the phone's back key goes one step back, and never back to adding the same person twice", async ({ page }) => {
  const { calls } = await open(page, []);
  await button(page, '加一位家人').click();
  await button(page, '我自己的').click();
  await expect(page.getByRole('textbox')).toHaveValue('王秀英');
  await page.goBack();
  await button(page, '家人的').click();
  await page.getByRole('textbox').fill('王志明');
  await button(page, '下一步').click();
  await button(page, '加好了，下一步').click();
  await page.goBack();
  await expect(page.getByRole('img', { name: /QR/ })).toBeVisible();
  await back(page, '返回').click();   // the page's own way back does the same
  await expect(card(page, '王志明')).toBeVisible();
  expect(calls).toHaveLength(1);
  await expect(back(page, '回首頁')).toBeVisible();   // the list again, and from there home
});

test('somebody already in the list gets a new code and only the two LINE steps; a failed code says so', async ({ page }) => {
  const { calls, server } = await open(page, [person(4, '王志明', false)], { fail: ['POST /api/notify/generate-code'] });
  await button(page, /連結 LINE/).click();
  await expect(page.getByRole('alert')).toHaveText('現在拿不到代碼，請再試一次。');
  server.fail = [];
  await button(page, /連結 LINE/).click();
  await expect(steps(page, '第 1 步，共 2 步').getByRole('listitem')).toHaveText(['1. 加好友', '2. 傳代碼']);
  await button(page, '加好了，下一步').click();
  await expect(page.getByText('AB2CDE34', { exact: true })).toBeVisible();
  expect(calls.map(call => call.body)).toEqual([{ contact_id: 4 }, { contact_id: 4 }]);
});

test('which messages, the name and the test message are on the person\'s own screen', async ({ page }) => {
  const { calls, server } = await open(page, [person(4, '王志明', true)], { settings: { notify_family_on_bad_mood: false }, fail: ['POST /api/family/contacts/4/test'] });
  await expect(page.getByText('設定裡關掉了這些訊息，家人不會收到：心情低落的時候。')).toBeVisible();
  await row(page, '王志明').click();
  await expect(page.getByText('U-line-4')).toBeVisible();
  await expect(page.getByRole('checkbox', { name: '心情低落的時候' })).toBeDisabled();
  await button(page, '傳一則測試訊息').click();
  await expect(page.getByRole('alert')).toContainText('測試訊息沒有傳成功');
  await expect(button(page, '重新連結 LINE')).toBeVisible();
  server.fail = [];
  await button(page, '傳一則測試訊息').click();
  await expect(page.getByRole('status')).toContainText('請問問王志明有沒有收到');
  await expect(button(page, '重新連結 LINE')).toHaveCount(0);
  await page.getByRole('checkbox', { name: '每週一次的整理' }).check();
  await button(page, '儲存').click();
  await expect(page.getByRole('status')).toHaveText('王志明的設定存好了');
  expect(calls.at(-1)).toEqual({ method: 'PATCH', path: '/api/family/contacts/4', body: { name: '王志明', relationship: 'family',
    notify_missed: true, notify_taken: true, notify_emotion: true, notify_weekly: true, share_summary: false } });
});

test('removing somebody asks first and says what happens', async ({ page }) => {
  const { calls } = await open(page, [person(4, '王志明', true), person(5, '陳美玲', true)]);
  await row(page, '王志明').click();
  await button(page, '移除這個人').click();
  const asked = page.getByRole('dialog', { name: '要移除王志明嗎？' });
  await expect(asked).toContainText('移除後，王志明不會再收到您的消息。');
  await button(page, '不要，留著').click();
  expect(calls).toHaveLength(0);
  await button(page, '移除這個人').click();
  await asked.getByRole('button', { name: '移除' }).click();
  await expect(page.getByRole('status')).toHaveText('已經移除王志明');
  await expect(row(page, '王志明')).toHaveCount(0);
  await expect(row(page, '陳美玲')).toBeVisible();
  expect(calls).toEqual([{ method: 'DELETE', path: '/api/family/contacts/4', body: null }]);
});

const verified = (people: ReturnType<typeof person>[], id: number) => people.map(one => (one.id === id ? { ...one, verified: true } : one));

test("a late answer about one person never makes the next one look connected", async ({ page }) => {
  const { server } = await open(page, [person(4, '王志明', false), person(5, '陳美玲', false)]);
  await button(page, '連結 LINE: 王志明').click();
  await button(page, '加好了，下一步').click();
  server.held = 'GET /api/family/contacts';
  await button(page, '已經傳了').click();   // the answer about 王志明 is still on its way
  await page.goBack();
  await page.goBack();
  await button(page, '連結 LINE: 陳美玲').click();
  await button(page, '加好了，下一步').click();
  await expect(page.getByText('請陳美玲在剛加的 LINE 聊天室')).toBeVisible();
  server.people = verified(server.people, 4);
  const answered = page.waitForResponse('**/api/family/contacts');
  server.release();
  await answered;
  await page.waitForTimeout(300);
  await expect(page.getByRole('heading', { name: 'LINE 連結好了' })).toHaveCount(0);
  await expect(page.getByText('請陳美玲在剛加的 LINE 聊天室')).toBeVisible();
  await button(page, '已經傳了').click();
  await expect(page.getByText('還沒收到代碼')).toBeVisible();
});

test('a person added after the form was left is only put in the list', async ({ page }) => {
  const { server } = await open(page, []);
  await button(page, '加一位家人').click();
  await button(page, '家人的').click();
  await page.getByRole('textbox').fill('王志明');
  server.held = 'POST /api/family/contacts';
  await button(page, '下一步').click();
  await page.goBack();
  await page.goBack();
  await button(page, '加一位家人').click();
  await button(page, '我自己的').click();
  const answered = page.waitForResponse(response => response.request().method() === 'POST');
  server.release();
  await answered;
  await page.waitForTimeout(300);
  await expect(page.getByRole('textbox')).toHaveValue('王秀英');   // still the second form, not 王志明's QR code
  await page.goBack();
  await page.goBack();
  await expect(card(page, '王志明')).toBeVisible();
});

test("a late save or removal never leaves another person's screen, and a failed one is told on the list", async ({ page }) => {
  const { server } = await open(page, [person(4, '王志明', true), person(5, '陳美玲', true)]);
  for (const [path, press, fail, words] of [
    ['PATCH /api/family/contacts/4', '儲存', false, '王志明的設定存好了'],
    ['PATCH /api/family/contacts/4', '儲存', true, '王志明的修改沒有存好，請再試一次。'],
    ['DELETE /api/family/contacts/4', '移除', true, '王志明沒有移除成功，請再試一次。'],
  ] as const) {
    await row(page, '王志明').click();
    if (press === '移除') await button(page, '移除這個人').click();
    server.held = path;
    server.fail = fail ? [path] : [];
    await page.getByRole('button', { name: press, exact: true }).click();
    if (press === '移除') await page.goBack();   // the question stands over the page's own way back
    else await back(page, '家人').click();
    await row(page, '陳美玲').click();
    await page.getByRole('checkbox', { name: '每週一次的整理' }).check();
    const answered = page.waitForResponse('**/api/family/contacts/4');
    server.release();
    await answered;
    await page.waitForTimeout(300);
    await expect(page.getByRole('heading', { name: '陳美玲' })).toBeVisible();
    await expect(page.getByRole('checkbox', { name: '每週一次的整理' })).toBeChecked();   // nothing typed here is lost
    await back(page, '家人').click();
    await expect(page.getByText(words)).toBeVisible();
  }
});

test('a list that cannot be read never looks like an empty one', async ({ page }) => {
  const { server } = await open(page, [person(4, '王志明', true)], { fail: ['GET /api/family/contacts'] });
  await expect(page.getByRole('alert')).toContainText('現在讀不到家人名單');
  await expect(page.getByText('還沒有加入家人')).toHaveCount(0);
  server.fail = [];
  await button(page, '再試一次').click();
  await expect(row(page, '王志明')).toBeVisible();
});

test('the dose videos switch is folded away and still there', async ({ page }) => {
  await open(page, [person(4, '王志明', true)]);
  await expect(page.getByRole('checkbox')).toHaveCount(0);
  await button(page, /服藥影片傳給家人\s*目前：關/).click();
  await expect(page.getByRole('checkbox', { name: '把每次記錄到的服藥短片傳給家人' })).not.toBeChecked();
});

test('who is not connected comes first with one filled button, and a QR code another phone can read', async ({ page }) => {
  await open(page, [person(1, '陳美玲', true), person(2, '王志明', false), person(3, '林大偉', false)]);
  const main = page.locator('main');
  await expect(row(page, '陳美玲')).toBeVisible();
  expect((await main.innerText()).indexOf('王志明')).toBeLessThan((await main.innerText()).indexOf('陳美玲'));
  await expect(page.locator('main .bg-primary')).toHaveText(['連結 LINE']);
  await button(page, '連結 LINE: 王志明').click();
  const qr = page.getByRole('img', { name: /QR/ });
  const { width, height } = (await qr.boundingBox())!;
  expect(width / height).toBeCloseTo(336 / 327, 1);   // never stretched
  expect(await qr.evaluate(image => getComputedStyle(image).backgroundColor)).toBe('rgb(255, 255, 255)');
});

test('a removal under way cannot be left; without an answer the window and the page can be used again', async ({ page }) => {
  await page.clock.install();
  const { server } = await open(page, [person(4, '王志明', true)]);
  await row(page, '王志明').click();
  await button(page, '移除這個人').click();
  server.held = 'DELETE /api/family/contacts/4';
  const asked = page.getByRole('dialog', { name: '要移除王志明嗎？' });
  await asked.getByRole('button', { name: '移除' }).click();
  await expect(asked.getByRole('button', { name: '不要，留著' })).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(asked).toBeVisible();
  await page.clock.fastForward(11_000);
  await expect(asked.getByRole('alert')).toContainText('還沒收到回覆');
  await asked.getByRole('button', { name: '關閉' }).click();
  await expect(button(page, '儲存')).toBeEnabled();
  await expect(button(page, '移除這個人')).toBeEnabled();
  server.release();   // the answer after all: this person is gone, and the list says so
  await expect(page.getByRole('status')).toHaveText('已經移除王志明');
});

test('videos that cannot be sent: a plain sentence for the patient, the script only where staff look', async ({ page }) => {
  await open(page, [person(4, '王志明', true)], { videos: { enabled: true, public_link: false } });
  await button(page, /服藥影片傳給家人/).click();
  await expect(page.getByRole('alert')).toHaveText('LINE 現在連不到我們的系統，影片傳不出去。請告訴幫您設定的人。');
  await expect(page.getByText(/scripts\//)).toHaveCount(0);
  await button(page, '給工作人員看的').click();
  await expect(page.getByText(/scripts\/line-tunnel\.ps1/)).toBeVisible();
});

test('on Kebbi\'s screen: the whole QR code beside its words, and the way on', async ({ page }) => {
  await open(page, []);
  await page.setViewportSize({ width: 1024, height: 540 });
  await button(page, '加一位家人').click();
  await button(page, '家人的').click();
  await page.getByRole('textbox').fill('王志明');
  await button(page, '下一步').click();
  const qr = page.getByRole('img', { name: /QR/ });
  await expect(qr).toBeInViewport({ ratio: 1 });
  expect((await qr.boundingBox())!.width).toBeGreaterThan(300);
  await expect(page.getByText('對準這個圖')).toBeInViewport({ ratio: 1 });
  await expect(button(page, '加好了，下一步')).toBeInViewport({ ratio: 1 });
  await button(page, '加好了，下一步').click();
  await expect(button(page, '已經傳了')).toBeInViewport({ ratio: 1 });
});

test('on Kebbi nothing is offered that its screen cannot do: no LINE to open, no code to copy', async ({ page }) => {
  await page.addInitScript(() => {
    Object.assign(window, { Kebbi: { state: () => 'ready', connect: () => true } });
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async () => undefined } });
  });
  await open(page, [person(2, '王志明', false)]);
  await button(page, '連結 LINE: 王志明').click();
  await expect(page.getByRole('img', { name: /QR/ })).toBeVisible();
  await expect(page.getByText('LINE 就在這支手機上嗎？')).toHaveCount(0);
  await expect(page.getByRole('link', { name: '直接打開 LINE' })).toHaveCount(0);
  await button(page, '加好了，下一步').click();
  await expect(page.getByText('AB2CDE34', { exact: true })).toBeVisible();
  await expect(button(page, '複製代碼')).toHaveCount(0);
});
