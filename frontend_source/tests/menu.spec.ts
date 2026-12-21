import { expect, test, type Page } from '@playwright/test';

// The menu (API fully mocked): every page reaches every other one, on a phone, on Kebbi's screen and on a wide one, and
// nothing that keeps to the bottom of the screen lies under the tab bar.

const PAGES = ['首頁', '今天的藥', '我的藥物', '掃描處方', '我的心情', '服藥紀錄', '家人', '聊天紀錄', '設定'];
const PATHS = ['/dashboard', '/today', '/medications', '/schedule', '/scan', '/emotion', '/history', '/family', '/conversations', '/intake',
  '/settings', '/settings/reminders', '/settings/robot', '/settings/system', '/privacy-settings'];
const LIT: Record<string, string> = { '/schedule': '我的藥物', '/intake': '今天的藥', '/settings/reminders': '設定', '/privacy-settings': '設定' };
/** Kebbi: 1024x600 less its own app's bar; about KEYS high while its keyboard is open. */
const PHONE = { width: 390, height: 844 }, KEBBI = { width: 1024, height: 540 }, KEYS = { width: 1024, height: 250 }, LAPTOP = { width: 1280, height: 800 };

const at = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();
const med = (id: number, name: string) => ({ id, med_id: id, name, dosage: '5 mg', is_active: true, total_pills: 90, pills_remaining: 24, instructions: null,
  warning: null, pill_description: null, use_before: null, dose_form: 'solid_oral', units_per_dose: 1, schedule_time: { morning: true }, prescription_meta: null,
  status: 'pending', scheduled_time: at(id * 30), due_from: at(0), expires_at: null, taken_at: null });

/** `told`: LINE is paused and the face photos are asked for, as on a Kebbi that is in use. */
async function open(page: Page, path: string, size = PHONE, told = false) {
  await page.setViewportSize(size);
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: '王秀英', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  const asked: string[] = [];
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url()).pathname;
    asked.push(`${route.request().method()} ${url}`);
    const list = Array.from({ length: 8 }, (_, index) => med(index + 1, `脈優 ${index + 1} 號`));
    const json = url === '/api/consent/status' ? { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} }
      : url === '/api/notify/settings' ? { overdose_protection: true, reminder_enabled: true }
      : url === '/api/reachy/status' ? { paired: true, online: true, device_id: 'd', label: 'Reachy Mini' }
      : url === '/api/line/reminders' ? { paused: told, since: told ? at(-60) : null }
      : url === '/api/face/enrollment-status' ? { enrolled: !told, count: told ? 0 : 3, again: told, ask: told }
      : url === '/api/memory' ? { enabled: true, items: [] }
      : url === '/api/conversations' ? { items: [], total: 0, has_more: false }
      : url === '/api/history/intakes' ? { items: [], total: 0, limit: 50, offset: 0, has_more: false }
      : url === '/api/history/summary' ? { start: '', end: '', due: 0, taken: 0, adherence: null, streak_days: 0, days: [] }
      : url === '/api/medications' || url === '/api/medications/today' ? list
      : url === '/api/reachy/checkin' ? { task_id: 't', status: 'queued' } : [];
    return route.fulfill({ json });
  });
  await page.route('**/api/history/insights**', route => route.fulfill({ status: 503, json: {} }));
  await page.goto(path);
  return asked;
}

const bar = (page: Page) => page.getByRole('navigation', { name: '主要導覽' });
const sheet = (page: Page) => page.getByRole('dialog', { name: '選單' });
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

test('on a phone every page has the five tabs, and the fifth opens all nine pages', async ({ page }) => {
  await open(page, '/dashboard');
  for (const path of PATHS) {
    await page.goto(path);
    await expect(bar(page).getByRole('listitem'), path).toHaveCount(5);
    if (LIT[path]) await expect(bar(page).getByRole('link', { name: LIT[path] }), path).toHaveAttribute('aria-current', 'true');
  }
  await page.goto('/history');
  await bar(page).getByRole('button', { name: '選單' }).click();
  const box = (await sheet(page).boundingBox())!, height = page.viewportSize()!.height;
  expect(Math.abs(box.y + box.height - height), 'on a phone it comes from the bottom edge').toBeLessThanOrEqual(1);
  for (const name of PAGES) {
    const row = sheet(page).getByRole('link', { name, exact: true });
    expect((await row.boundingBox())!.height, name).toBeGreaterThanOrEqual(56);
  }
  await expect(sheet(page).getByRole('link')).toHaveText(PAGES);   // the same order as everywhere, and no page more
  await expect(sheet(page).getByRole('link', { name: '服藥紀錄' })).toHaveAttribute('aria-current', 'page');
  await sheet(page).getByRole('link', { name: '家人' }).click();
  await expect(page).toHaveURL(/\/family$/);
  await expect(sheet(page)).toHaveCount(0);
});

test('the menu closes with its button, Escape and a tap beside it, and leaves no step behind; log out asks first', async ({ page }) => {
  await open(page, '/today');
  await bar(page).getByRole('link', { name: '我的藥物' }).click();
  await expect(page).toHaveURL(/\/medications$/);
  const button = bar(page).getByRole('button', { name: '選單' });
  for (const close of [() => sheet(page).getByRole('button', { name: '關閉' }).click(), () => page.keyboard.press('Escape'),
    () => page.mouse.click(195, 8)]) {
    await button.click();
    await expect(sheet(page)).toBeVisible();
    await close();
    await expect(sheet(page)).toHaveCount(0);
    await expect(button).toBeFocused();
  }
  await page.goBack();   // at once the page before
  await expect(page).toHaveURL(/\/today$/);

  await button.click();
  await sheet(page).getByRole('button', { name: '登出' }).click();
  const asks = page.getByRole('dialog', { name: '要登出嗎？' });
  await asks.getByRole('button', { name: '先不要' }).click();
  await expect(page).toHaveURL(/\/today$/);
  await button.click();
  await sheet(page).getByRole('button', { name: '登出' }).click();
  await asks.getByRole('button', { name: '登出' }).click();
  await expect(page).toHaveURL(/\/login$/);
});

const key = (page: Page) => page.evaluate(() => window.history.state.key as string);
const depth = (page: Page) => page.evaluate(() => window.scrollY);

test('the phone\'s back key only closes the menu: the page, its place and what was typed stay', async ({ page }) => {
  await open(page, '/settings');
  await page.getByRole('link', { name: /提醒和安全/ }).click();
  const before = page.getByRole('checkbox', { name: '服藥前通知' });
  const button = bar(page).getByRole('button', { name: '選單' });
  const was = await before.isChecked();
  await before.click();   // not saved
  await page.evaluate(() => window.scrollTo({ top: 260, behavior: 'instant' }));
  const place = await depth(page), entry = await key(page);
  for (const back of [() => page.goBack(), () => page.goBack()]) {
    await button.click();
    await expect(sheet(page)).toBeVisible();
    await back();
    await expect(sheet(page)).toHaveCount(0);
    await expect(page).toHaveURL(/\/settings\/reminders$/);
    await expect(before).toBeChecked({ checked: !was });
    expect(Math.abs(await depth(page) - place)).toBeLessThan(2);
    expect(await key(page)).toBe(entry);
  }
  await page.goForward();   // the menu's own entry is empty once it is closed: nothing shows, and no step is added
  await expect(sheet(page)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.history.state.window)).toBeUndefined();
  await expect(before).toBeChecked({ checked: !was });

  // A page chosen in the menu is one step, as from anywhere
  await button.click();
  await sheet(page).getByRole('link', { name: '家人' }).click();
  await expect(page).toHaveURL(/\/family$/);
  await page.goBack();
  await expect(page).toHaveURL(/\/settings\/reminders$/);
  await page.waitForTimeout(200);
  await expect(sheet(page)).toHaveCount(0);   // it does not open again
  await page.goBack();
  await expect(page).toHaveURL(/\/settings$/);
});

test('the back key pressed while the page chosen in the menu is still being drawn: the menu is gone, whatever the moment', async ({ page }) => {
  await open(page, '/family');
  const button = bar(page).getByRole('button', { name: '選單' });
  await (await page.context().newCDPSession(page)).send('Emulation.setCPUThrottlingRate', { rate: 4 });   // a slow phone: more moments between
  for (const wait of [0, 1, 2, 4, 6, 8, 11, 14, 18, 23, 30, 40, 55, 75, 100]) {
    await button.click();
    await expect(sheet(page)).toBeVisible();
    await page.evaluate(async ms => {
      const row = [...document.querySelectorAll<HTMLElement>('[role=dialog] a')].find(link => link.textContent === '我的藥物')!;
      row.click();
      const until = performance.now() + ms;
      while (performance.now() < until) await new Promise(next => { setTimeout(next, 0); });
      window.history.back();
    }, wait);
    await expect(page).toHaveURL(/\/family$/);
    await expect(sheet(page), `back after ${wait} ms`).toHaveCount(0);
  }
});

test('the page loaded again with the menu open has no empty step either', async ({ page }) => {
  await open(page, '/today');
  await bar(page).getByRole('link', { name: '我的藥物' }).click();
  await bar(page).getByRole('button', { name: '選單' }).click();
  await expect(sheet(page)).toBeVisible();
  await page.reload();
  await expect(bar(page)).toBeVisible();
  await expect(sheet(page)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.history.state.window)).toBeUndefined();
  await page.goBack();
  await expect(page).toHaveURL(/\/today$/);
});

for (const [where, size] of [['on a phone', PHONE], ['on a wide screen', LAPTOP]] as const) {
  test(`the page one is on already: to its top, and the history stays as it is; a step inside a page leads to the page (${where})`, async ({ page }) => {
    await open(page, '/today', size);
    await bar(page).getByRole('link', { name: '我的藥物' }).click();
    await expect(page.getByRole('article')).toHaveCount(8);
    const entry = await key(page);
    const ways = size === PHONE ? [() => bar(page).getByRole('link', { name: '我的藥物' }).click(), async () => {
      await bar(page).getByRole('button', { name: '選單' }).click();
      await sheet(page).getByRole('link', { name: '我的藥物' }).click();
      await expect(sheet(page)).toHaveCount(0);
    }] : [() => bar(page).getByRole('link', { name: '我的藥物' }).click()];
    for (const choose of ways) {
      await page.evaluate(() => window.scrollTo({ top: 900, behavior: 'instant' }));
      await choose();
      await expect.poll(() => depth(page)).toBe(0);
      await page.waitForTimeout(300);
      expect(await depth(page)).toBe(0);
      expect(await key(page)).toBe(entry);
    }
    await page.goBack();
    await expect(page).toHaveURL(/\/today$/);

    await page.goto('/emotion');
    await page.getByRole('button', { name: '記下今天的心情' }).click();
    await expect(page).toHaveURL(/view=choose/);
    if (size === PHONE) await bar(page).getByRole('button', { name: '選單' }).click();
    await (size === PHONE ? sheet(page) : bar(page)).getByRole('link', { name: '我的心情' }).click();
    await expect(page).toHaveURL(/\/emotion$/);
    await page.goBack();
    await expect(page).toHaveURL(/view=choose/);
    await page.waitForTimeout(200);
    await expect(sheet(page)).toHaveCount(0);
    await page.goBack();
    await expect(page).toHaveURL(/\/emotion$/);
  });
}

test('another page is read from its top, also from far down a long one', async ({ page }) => {
  await open(page, '/medications');
  await expect(page.getByRole('article')).toHaveCount(8);
  await page.evaluate(() => window.scrollTo({ top: 99_999, behavior: 'instant' }));
  await bar(page).getByRole('link', { name: '設定' }).click();
  await expect(page.getByRole('heading', { name: '設定', level: 1 })).toBeInViewport({ ratio: 1 });
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
});

test('the end of every page, and every bar that keeps to the bottom, stands above the tab bar', async ({ page }) => {
  await open(page, '/dashboard');
  for (const path of PATHS) {
    await page.goto(path);
    await expect(bar(page)).toBeVisible();
    await page.waitForTimeout(300);
    const bars = () => page.evaluate(() => {
      const tabs = [...document.querySelectorAll('nav')].find(nav => getComputedStyle(nav).position === 'fixed')!.getBoundingClientRect().top;
      const own = [...document.querySelectorAll('main *')].filter(element => getComputedStyle(element).position === 'sticky');
      const end = Math.max(...[...document.querySelectorAll('main button, main a, main p')].map(element => element.getBoundingClientRect().bottom));
      return { tabs, own: own.map(element => element.getBoundingClientRect().bottom), end };
    });
    const top = await bars();
    for (const bottom of top.own) expect(bottom, `${path}: a bar at the bottom`).toBeLessThanOrEqual(top.tabs + 1);
    await page.evaluate(() => window.scrollTo({ top: 99_999, behavior: 'instant' }));
    const last = await bars();
    expect(last.end, `${path}: its end`).toBeLessThanOrEqual(last.tabs - 8);
  }
  await page.goto('/settings/reminders');
  await expect(page.getByRole('button', { name: '儲存並傳給小慈' })).toBeInViewport({ ratio: 1 });
});

for (const [width, size] of [[390, 100], [320, 100], [390, 200], [320, 200], [1024, 100], [1024, 200]] as const) {
  test(`five tabs are whole words at ${width} px and ${size} % text, in both languages`, async ({ page }) => {
    const rail = width === KEBBI.width;
    await open(page, '/today', rail ? KEBBI : { width, height: 700 });
    await page.addStyleTag({ content: `html{font-size:${size}%}` });
    await expect(bar(page)).toBeVisible();
    for (const language of ['zh', 'en']) {
      if (language === 'en') await page.getByRole('button', { name: '中文' }).click();
      const words = await page.locator('nav[aria-label] li span').evaluateAll(spans => spans.map(span => {
        const own = document.createRange();
        own.selectNodeContents(span);
        const text = own.getBoundingClientRect(), place = span.closest('li')!.getBoundingClientRect();
        return { word: span.textContent, size: parseFloat(getComputedStyle(span).fontSize), over: text.width - place.width, lines: Math.round(text.height / parseFloat(getComputedStyle(span).lineHeight)) };
      }));
      expect(words).toHaveLength(5);
      for (const { word, size: letters, over, lines } of words) {
        expect(over, `${word} sticks out`).toBeLessThanOrEqual(0);
        expect(lines, `${word} in lines`).toBeLessThanOrEqual(language === 'zh' ? 2 : 1);
        expect(letters, `${word} in px`).toBeGreaterThanOrEqual(rail ? 18 : language === 'zh' ? 16 : 13);
      }
      if (rail) await expect(page.locator('nav[aria-label] li').last(), 'all five in sight').toBeInViewport({ ratio: 1 });
    }
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await bar(page).or(page.getByRole('navigation', { name: 'Main pages' })).getByRole('button', { name: 'Menu' }).click();
    for (const name of ['Home', 'Log out']) {   // the first and the last of it can be reached
      await page.getByRole('dialog', { name: 'Menu' }).getByText(name === 'Home' ? 'Home' : /Log ?out/i).scrollIntoViewIfNeeded();
    }
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });
}

test('a wide screen has the menu on the left of every page, with 小慈 and the way out, and leaves the page 900 px', async ({ page }) => {
  const asked = await open(page, '/dashboard', LAPTOP);
  for (const path of PATHS) {
    await page.goto(path);
    await expect(bar(page).getByRole('link'), path).toHaveText(PAGES);
    if (path !== '/settings/robot') await expect(page.getByRole('button', { name: '現在和小慈聊聊' }), `${path}: 小慈 once`).toHaveCount(1);   // it has its own there
    await expect(page.getByRole('button', { name: '選單' })).toHaveCount(0);
    expect(await sideways(page), path).toBeLessThanOrEqual(0);
  }
  await page.goto('/today');
  await expect(bar(page).getByRole('link', { name: '今天的藥' })).toHaveAttribute('aria-current', 'page');
  await page.getByRole('button', { name: '現在和小慈聊聊' }).click();
  await expect(page.getByRole('status').filter({ hasText: /小慈/ })).toBeVisible();
  expect(asked.filter(line => line === 'POST /api/reachy/checkin')).toHaveLength(1);
  await bar(page).getByRole('link', { name: '家人' }).click();
  await expect(page).toHaveURL(/\/family$/);
  await page.getByRole('button', { name: '登出' }).click();
  await expect(page.getByRole('dialog', { name: '要登出嗎？' })).toBeVisible();
  for (const [x, y] of [[40, 300], [1200, 40], [700, 700]]) {   // it lies over the menu, the top bar and the page
    expect(await page.evaluate(([left, top]) => document.elementFromPoint(left, top)?.contains(document.querySelector('[role=dialog]')), [x, y])).toBe(true);
  }
  await page.keyboard.press('Escape');

  await page.setViewportSize({ width: 1156, height: 800 });
  expect((await page.locator('header').boundingBox())!.width).toBeGreaterThanOrEqual(900);
  await page.setViewportSize({ width: 1155, height: 800 });
  await expect(bar(page).getByRole('button', { name: '選單' })).toBeVisible();   // narrower: the rail
});

const rail = (page: Page) => page.locator('div.sticky').filter({ has: page.getByRole('button', { name: '中文' }) });
/** Where the five of the rail stand, and the ground beside them. */
const places = (page: Page) => bar(page).getByRole('listitem').evaluateAll(items => items.map(item => {
  const { top, bottom } = item.firstElementChild!.getBoundingClientRect();
  return { top, height: bottom - top };
}));

for (const told of [false, true]) test(`on Kebbi's screen every page has the five on the left, always at the same height, and no bar above or below it${told ? '; what is told on every page stands below the page' : ''}`, async ({ page }) => {
  await open(page, '/dashboard', KEBBI, told);
  let first: Awaited<ReturnType<typeof places>> | null = null;
  for (const path of [...PATHS, '/emotion?view=choose', '/family?step=who']) {   // the last two: a step inside a page
    await page.goto(path);
    await expect(bar(page).getByRole('listitem'), path).toHaveCount(5);
    const five = await places(page);
    for (const { top, height } of five) {
      expect(top, `${path}: away from Kebbi's own button above`).toBeGreaterThanOrEqual(80);
      expect(height, path).toBeGreaterThanOrEqual(64);
      expect(top + height, path).toBeLessThanOrEqual(KEBBI.height);
    }
    expect(five, `${path}: the five have moved`).toEqual(first ??= five);
    const lit = PAGES.includes(LIT[path] ?? '') ? LIT[path] : null;
    if (lit) await expect(bar(page).getByRole('link', { name: lit }), path).toHaveAttribute('aria-current', 'true');
    await expect(page.getByRole('button', { name: '中文' }), path).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole('banner'), path).toHaveCount(0);
    await expect(page.getByRole('link', { name: '返回' }).or(rail(page).getByRole('link', { name: '我的心情' })), `${path}: the way back of a step`).toHaveCount(path.includes('?') ? 1 : 0);
    expect(await page.evaluate(() => [...document.querySelectorAll('body *')].filter(element => getComputedStyle(element).position === 'fixed').length), `${path}: a bar over the page`).toBe(0);
    expect(await sideways(page), path).toBeLessThanOrEqual(0);
    const wide = (await page.locator('main').boundingBox())!;
    expect(wide.width, path).toBeGreaterThanOrEqual(900);
    expect(wide.y, path).toBe(0);
    if (told && path !== '/dashboard') {   // the first page has its own card for it
      const row = page.getByRole('main').getByRole('link', { name: /重新登錄您的臉部/ });
      await expect(row, path).toHaveCount(1);
      const { title, end, notice } = await row.evaluate(link => {
        const box = (element: Element) => element.getBoundingClientRect();
        const own = [...document.querySelectorAll('main h1, main button, main p')].filter(element => !link.parentElement!.contains(element) && box(element).height > 0);
        return { title: box(document.querySelector('main h1')!).top, end: Math.max(...own.map(element => box(element).bottom)), notice: box(link.parentElement!).top };
      });
      expect(title, `${path}: the page begins at the top`).toBeLessThanOrEqual(40);
      expect(notice, `${path}: below the page`).toBeGreaterThanOrEqual(end - 1);
    }
  }
});

test('the width alone says where the menu stands', async ({ page }) => {
  await open(page, '/today', { width: 1023, height: 540 });
  const fixed = () => page.evaluate(() => [...document.querySelectorAll('nav')].some(nav => getComputedStyle(nav).position === 'fixed'));
  const all = page.getByRole('navigation', { name: '主要導覽' });
  await expect(all.getByRole('listitem')).toHaveCount(5);
  expect(await fixed(), '1023: the tab bar').toBe(true);
  for (const width of [1024, 1155]) {
    for (const height of [250, 540, 1000]) {
      await page.setViewportSize({ width, height });
      await expect(page.getByRole('banner'), `${width}x${height}: the rail`).toHaveCount(0);
      await expect(all.getByRole('listitem')).toHaveCount(5);
      expect(await fixed()).toBe(false);
    }
  }
  await page.setViewportSize({ width: 1156, height: 540 });
  await expect(all.getByRole('link'), 'the column').toHaveText(PAGES);
  await expect(page.getByRole('banner')).toBeVisible();
});

test('on Kebbi\'s screen the sheet shows every page and the way out at once, the question lies over the rail, and the first page has the way out too', async ({ page }) => {
  await open(page, '/dashboard', KEBBI);
  await expect(page.getByRole('main').getByRole('button', { name: '登出' })).toHaveCount(1);
  await bar(page).getByRole('button', { name: '選單' }).click();
  await expect(sheet(page).getByRole('link')).toHaveText(PAGES);
  // A window in the middle, whole, with room around it: a sheet from the bottom edge stopped half-way up and looked cut
  // off on Kebbi (the user, 21 Dec 2026)
  const box = (await sheet(page).boundingBox())!;
  expect(box.y, 'room above').toBeGreaterThanOrEqual(8);
  expect(KEBBI.height - (box.y + box.height), 'room below').toBeGreaterThanOrEqual(8);
  expect(Math.abs(box.y + box.height / 2 - KEBBI.height / 2), 'in the middle').toBeLessThanOrEqual(2);
  expect(Math.abs(box.x + box.width / 2 - KEBBI.width / 2), 'in the middle').toBeLessThanOrEqual(2);
  for (const row of [...await sheet(page).getByRole('link').all(), sheet(page).getByRole('button', { name: '登出' })]) {
    await expect(row).toBeInViewport({ ratio: 1 });
    expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(56);
  }
  await sheet(page).getByRole('button', { name: '登出' }).click();
  const asks = page.getByRole('dialog', { name: '要登出嗎？' });
  await expect(asks).toBeVisible();
  for (const [x, y] of [[40, 100], [40, 500], [700, 20]]) {
    expect(await page.evaluate(([left, top]) => document.elementFromPoint(left, top)?.contains(document.querySelector('[role=dialog]')), [x, y])).toBe(true);
  }
});

test('while a page has taken the menu away the rail stands with the way back and the language, and the page has not moved', async ({ page }) => {
  await open(page, '/emotion?view=choose', KEBBI);
  const place = () => page.locator('main').evaluate(main => {   // on the page, not on the screen: the press may scroll
    const { left, top, width } = main.getBoundingClientRect();
    return { left, top: top + window.scrollY, width };
  });
  await expect(bar(page)).toBeVisible();
  const before = await place();
  await page.getByRole('button', { name: '請鏡頭幫我看' }).click();
  await expect(bar(page)).toHaveCount(0);
  await expect(rail(page).getByRole('link')).toHaveCount(1);
  await expect(rail(page).getByRole('link')).toBeInViewport({ ratio: 1 });
  await expect(rail(page).getByRole('button')).toHaveText('中文');
  expect(await place()).toEqual(before);
  await page.goto('/scan');   // a page without a step of its own: the way back comes when the five go
  await expect(rail(page).getByRole('link', { name: '回首頁' })).toHaveCount(0);
  await page.evaluate(() => { navigator.mediaDevices.getUserMedia = () => new Promise(() => {}); });
  await page.getByRole('button', { name: '打開相機' }).click();
  await expect(bar(page)).toHaveCount(0);
  await rail(page).getByRole('link', { name: '回首頁' }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(bar(page)).toBeVisible();
});

/** The middle of the field that is typed in, and of its name, are the first thing there: no bar lies over them. */
const typedInSight = (page: Page) => page.evaluate(() => {
  const field = document.activeElement as HTMLInputElement;
  const name = field.labels?.[0] ?? document.getElementById(field.getAttribute('aria-labelledby') ?? '') ?? field;
  return [field, name].map(element => {
    const words = document.createRange();
    words.selectNodeContents(element);
    const { left, top, width, height } = (element === field ? field : words).getBoundingClientRect();
    const there = document.elementFromPoint(left + Math.min(width / 2, 60), top + height / 2);
    return Boolean(there && (element.contains(there) || there.contains(field))) && top >= 0 && top + height <= window.innerHeight;
  });
});

for (const [where, path, reach, signedIn] of [
  ['a family member\'s name', '/family', async (page: Page) => { await page.getByRole('button', { name: /加一位家人/ }).first().click(); await page.getByRole('button', { name: /^家人的/ }).click(); }, true],
  ['the medicine form', '/medications', async (page: Page) => { await page.getByRole('button', { name: '新增藥物' }).click(); }, true],
  ['the login', '/login', async (page: Page) => { await page.getByRole('button', { name: '電子郵件' }).click(); }, false],
  ['a new account', '/register', async () => {}, false],
] as const) {
  test(`with the keyboard open on Kebbi's screen the word, the focus and the frame stay, and nothing lies over the field: ${where}`, async ({ page }) => {
    await open(page, path, KEBBI);
    if (!signedIn) {
      await page.addInitScript(() => localStorage.clear());
      await page.goto(path);
    }
    await reach(page);
    const field = page.getByRole('textbox').first();
    await field.click();
    await page.keyboard.type('abc');
    await page.setViewportSize(KEYS);
    await page.evaluate(() => (document.activeElement as HTMLElement & { scrollIntoViewIfNeeded: () => void }).scrollIntoViewIfNeeded());   // as Android's browser does
    await page.waitForTimeout(300);
    await expect(field).toBeFocused();
    await expect(field).toHaveValue('abc');
    expect(await typedInSight(page)).toEqual([true, true]);
    if (signedIn) await expect(bar(page).getByRole('listitem')).toHaveCount(5);
    else await expect(page.getByRole('banner')).toBeVisible();
  });
}

test('on Kebbi\'s screen a window that asks for words keeps its save button in sight, also with the keyboard open', async ({ page }) => {
  await open(page, '/conversations?view=memory', KEBBI);
  await page.getByRole('button', { name: '新增筆記' }).click();
  const window = page.getByRole('dialog');
  const save = window.getByRole('button', { name: '儲存' });
  await window.getByRole('textbox').first().click();
  for (const size of [KEBBI, KEYS]) {
    await page.setViewportSize(size);
    await page.waitForTimeout(200);
    await expect(save).toBeInViewport({ ratio: 1 });
    const { edge, under } = await save.evaluate(button => {
      const bottom = (element: Element) => element.getBoundingClientRect().bottom;
      return { edge: bottom(button.closest('[role=dialog]')!) - bottom(button.parentElement!), under: bottom(button.parentElement!) - bottom(button) };
    });
    expect(Math.abs(edge), 'the form shows under the buttons').toBeLessThanOrEqual(1);
    if (size === KEBBI) expect(await window.evaluate(box => box.scrollHeight - box.clientHeight), 'it fits, so it does not scroll').toBe(0);
    expect(under).toBeLessThanOrEqual(24);
  }
});

test('on Kebbi\'s screen the medicine form leaves the height to its fields: what will happen and both buttons in one row', async ({ page }) => {
  await open(page, '/medications', KEBBI);
  await page.getByRole('button', { name: '新增藥物' }).click();
  const form = page.getByRole('dialog');
  const boxes = await Promise.all([form.locator('#when-plan'), form.getByRole('button', { name: '儲存' }), form.getByRole('button', { name: '取消' })].map(async part => (await part.boundingBox())!));
  const middles = boxes.map(({ y, height }) => y + height / 2);
  for (const middle of middles) expect(Math.abs(middle - middles[1])).toBeLessThanOrEqual(2);
  const top = (await form.getByRole('textbox').first().boundingBox())!.y;
  expect(boxes[1].y - top, 'from the first field to the buttons').toBeGreaterThanOrEqual(330);
});

for (const height of [250, 210]) {
  test(`with the keyboard open, ${height} px high, a field low in the medicine form is whole with its name, and the save button is not over it`, async ({ page }) => {
    await open(page, '/medications', KEBBI);
    await page.getByRole('button', { name: '新增藥物' }).click();
    const form = page.getByRole('dialog');
    for (const [name, words] of [['每天最多吃幾次', '4'], ['警告', '不要和葡萄柚一起吃']]) {
      await page.setViewportSize(KEBBI);
      const field = form.getByLabel(name, { exact: true });
      await field.click();
      await page.setViewportSize({ width: KEBBI.width, height });
      await page.evaluate(() => (document.activeElement as HTMLElement & { scrollIntoViewIfNeeded: () => void }).scrollIntoViewIfNeeded());
      await page.keyboard.type(words);
      await page.waitForTimeout(300);
      await expect(field).toHaveValue(words);
      const free = await field.evaluate(input => {
        const label = (input as HTMLInputElement).labels![0], scroller = input.closest('form')!.getBoundingClientRect();
        return [label, input].map(element => {
          const { top, bottom, left } = element.getBoundingClientRect();
          const there = (y: number) => { const found = document.elementFromPoint(left + 20, y); return found === element || element.contains(found); };
          return top >= scroller.top && bottom <= scroller.bottom && there(top + 2) && there(bottom - 2);
        });
      });
      expect(free, `${name}: its name, the field`).toEqual([true, true]);
    }
  });
}
