import { expect, test, type Page } from '@playwright/test';

// What can be done with a medicine on "My medicines" (API fully mocked, invented medicines): refill, stop, resume,
// delete, and a list that could not be read.

type Row = Record<string, unknown>;
const row = (id: number, name: string, more: Row = {}): Row => ({
  id, name, dosage: null, is_active: true, total_pills: 30, pills_remaining: 24, instructions: null, warning: null, pill_description: null,
  use_before: null, dose_form: 'solid_oral', units_per_dose: 1, min_interval_minutes: null, max_daily_doses: null,
  schedule_time: JSON.stringify({ morning: true }), prescription_meta: null, ...more,
});

/** A gate an answer waits at: nothing comes back until it is opened. */
function gate() {
  let open = () => {};
  const passed = new Promise<void>((resolve) => { open = resolve; });
  return { open, passed };
}

/** `refuse`: what answers with this status. `hold`: what waits at its gate before it is stored and answered. `lose`: what
 *  is stored, but whose answer never arrives. As the server does, the same request_id adds nothing a second time, and gets
 *  the first answer again. */
async function open(page: Page, rows: Row[] | null, refuse: Record<string, number> = {}) {
  const state = {
    rows, sent: [] as { method: string; path: string; body: Row | null }[],
    hold: {} as Record<string, Promise<void> | undefined>, lose: {} as Record<string, boolean | undefined>,
  };
  const done = new Map<unknown, Row>();
  const first = (body: Row, answer: Row) => !done.has(body.request_id) && done.set(body.request_id, answer);
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === '/api/medications' && request.method() === 'GET') {
      await state.hold.list;
      return state.rows ? route.fulfill({ json: state.rows }) : route.fulfill({ status: 503, json: {} });
    }
    if (path === '/api/medications' && request.method() === 'POST') {
      state.sent.push({ method: 'POST', path, body: request.postDataJSON() });
      await state.hold.create;
      if (refuse.create) return route.fulfill({ status: refuse.create, json: {} });
      if (first(request.postDataJSON(), { id: 100 })) state.rows!.push({ ...row(100 + state.rows!.length, ''), ...request.postDataJSON() });
      return (state.lose.create ? route.abort() : route.fulfill({ json: { id: 100 } })).catch(() => undefined);   // the page may have given up
    }
    if (path === '/api/medications/today') return route.fulfill({ json: state.rows!.map((med) => dose(med)) });
    const one = path.match(/^\/api\/medications\/(\d+)(?:\/(\w+))?$/);
    if (one) {
      const what = one[2] ?? (request.method() === 'PATCH' ? 'change' : 'delete');
      const body = request.postDataJSON();
      state.sent.push({ method: request.method(), path, body });
      await state.hold[what];
      if (refuse[what]) return route.fulfill({ status: refuse[what], json: { detail: 'x' } });
      const med = state.rows!.find(({ id }) => id === Number(one[1]))!;
      if (what === 'archive' || what === 'reactivate') med.is_active = what === 'reactivate';
      if (what === 'supply' && first(body, { id: med.id, quantity: body.quantity })) med.pills_remaining = Number(med.pills_remaining) + Number(body.quantity);
      if (what === 'delete') state.rows = state.rows!.filter((medicine) => medicine !== med);
      if (what === 'change') Object.assign(med, body);
      return (state.lose[what] ? route.abort() : route.fulfill({ json: (what === 'supply' && done.get(body.request_id)) || {} })).catch(() => undefined);
    }
    const json = path === '/api/consent/status' ? { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} }
      : path === '/api/notify/settings' ? { overdose_protection: true }
        : path === '/api/reachy/status' ? { paired: false } : [];
    return route.fulfill({ json });
  });
  await page.goto('/medications');
  return state;
}
/** One of today's doses of a medicine, as the timetable reads it. */
const dose = (med: Row) => ({
  id: 10 + Number(med.id), med_id: med.id, name: med.name, dosage: null, status: 'pending', pills_remaining: 20, units_per_dose: 1, dose_form: 'solid_oral',
  schedule_time: null, scheduled_time: new Date().toISOString(), due_from: null, expires_at: null, taken_at: null, emotion: null, use_before_warning: null,
});
const ID = expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
const card = (page: Page, name: string) => page.getByRole('article').filter({ has: page.getByRole('heading', { name }) });

test('stop asks first and says what happens; a stopped medicine can come back', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC')]);
  await page.getByRole('button', { name: '停用藥物: ZINC' }).click();
  const window = page.getByRole('dialog', { name: '要停用 ZINC 嗎？' });
  await expect(window).toContainText('提醒會停止，服藥紀錄會保留，之後可以恢復。');
  await expect(window.getByRole('button', { name: '先不要' })).toBeFocused();
  await window.getByRole('button', { name: '先不要' }).click();
  expect(state.sent).toHaveLength(0);

  await page.getByRole('button', { name: '停用藥物: ZINC' }).click();
  await window.getByRole('button', { name: '停用藥物' }).click();
  await expect(window).toHaveCount(0);
  expect(state.sent).toEqual([{ method: 'POST', path: '/api/medications/1/archive', body: null }]);
  await expect(page.getByRole('heading', { name: '已停用的藥物' })).toBeVisible();
  await expect(page.getByRole('button', { name: /立即服用/ })).toHaveCount(0);
  await page.getByRole('button', { name: '恢復: ZINC' }).click();
  await expect(page.getByRole('button', { name: '立即服用: ZINC' })).toBeVisible();
});

test('delete asks first; one with a dose history stays stopped, and the page says so', async ({ page }) => {
  await open(page, [row(1, 'ZINC', { is_active: false })], { delete: 409 });
  await page.getByRole('button', { name: '刪除: ZINC' }).click();
  await page.getByRole('dialog', { name: '要刪除 ZINC 嗎？' }).getByRole('button', { name: '刪除' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'ZINC 有服藥紀錄，因此保持停用而不刪除。' })).toBeVisible();
  await expect(page.getByRole('button', { name: '恢復: ZINC' })).toBeVisible();
});

test('a refill sends how much and the note, and the card shows the new amount', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4, days_left: 4, run_out_date: '2026-12-24' })]);
  await expect(card(page, 'ZINC')).toContainText('約可再用 4 天，預計 2026-12-24 左右用完');
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  const window = page.getByRole('dialog', { name: '補充藥量 — ZINC' });
  await expect(window).toContainText('目前剩餘 4。');
  await window.getByLabel('領到的數量').fill('28.5');
  await window.getByLabel('備註（可不填）').fill('藥局');
  await window.getByRole('button', { name: '補充藥量' }).click();
  await expect(window).toHaveCount(0);
  expect(state.sent).toEqual([{ method: 'POST', path: '/api/medications/1/supply', body: { quantity: 28.5, note: '藥局', request_id: ID } }]);
  await expect(page.getByText('已為 ZINC 補充 28.5。')).toBeVisible();
  await expect(card(page, 'ZINC')).toContainText('剩 32.5 顆／單位');
});

test('something that was refused says so, and the window of a refill stays open', async ({ page }) => {
  await open(page, [row(1, 'ZINC')], { supply: 422, archive: 500 });
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '補充藥量' }).click();
  await expect(page.getByRole('dialog').getByRole('alert')).toHaveText('無法儲存，請再試一次。');
  await page.getByRole('dialog').getByRole('button', { name: '取消' }).click();
  await page.getByRole('button', { name: '停用藥物: ZINC' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '停用藥物' }).click();
  await expect(page.getByRole('alert')).toContainText('無法儲存，請再試一次。');
  await expect(page.getByRole('button', { name: '立即服用: ZINC' })).toBeVisible();
});

test('a list that could not be read is never shown as an empty one, and nothing can be added to it blindly', async ({ page }) => {
  const state = await open(page, null);
  await expect(page.getByRole('alert')).toContainText('現在讀不到您的藥物');
  await expect(page.getByText('尚無藥物')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '新增藥物' })).toHaveCount(0);
  state.rows = [row(1, 'ZINC')];
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(card(page, 'ZINC')).toBeVisible();
  await expect(page.getByRole('button', { name: '新增藥物' })).toBeVisible();
});

test('the keyboard stays in the form, Escape closes it, and the button that opened it has the focus again', async ({ page }) => {
  await open(page, [row(1, 'ZINC')]);
  const edit = page.getByRole('button', { name: '編輯藥物: ZINC' });
  await edit.click();
  const window = page.getByRole('dialog', { name: '編輯藥物' });
  for (let presses = 0; presses < 60; presses++) {
    await page.keyboard.press('Tab');
    expect(await window.evaluate((element) => element.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(window).toHaveCount(0);
  await expect(edit).toBeFocused();
});

test('the yes of a question does nothing for a moment: a second tap of a shaking hand stops no medicine', async ({ page }) => {
  let sent = 0;
  await open(page, [row(1, 'ZINC')]);
  await page.route('**/api/medications/1/archive', route => { sent += 1; return route.fallback(); });
  await page.getByRole('button', { name: '停用藥物: ZINC' }).click();
  const yes = page.getByRole('dialog', { name: '要停用 ZINC 嗎？' }).getByRole('button', { name: '停用藥物' });
  await yes.click({ force: true });   // at once, as the same finger would
  await page.waitForTimeout(200);
  expect(sent).toBe(0);
  await yes.click();                  // read, then pressed
  await expect(page.getByRole('heading', { name: '已停用的藥物' })).toBeVisible();
  expect(sent).toBe(1);
});

test('stopping without an answer can be left, and the late answer never touches the window of another medicine', async ({ page }) => {
  await page.clock.install();
  await open(page, [row(1, 'ZINC'), row(2, 'ALLEGRA')]);
  let release = () => undefined as void;
  await page.route('**/api/medications/1/archive', async route => {
    await new Promise<void>(resolve => { release = resolve; });
    return route.fallback();
  });
  await page.getByRole('button', { name: '停用藥物: ZINC' }).click();
  const zinc = page.getByRole('dialog', { name: '要停用 ZINC 嗎？' });
  await zinc.getByRole('button', { name: '停用藥物' }).click();
  await page.keyboard.press('Escape');
  await expect(zinc).toBeVisible();
  await page.clock.fastForward(11_000);
  await expect(zinc.getByRole('alert')).toContainText('還沒收到回覆');
  await zinc.getByRole('button', { name: '關閉' }).click();
  await page.getByRole('button', { name: '停用藥物: ALLEGRA' }).click();
  const allegra = page.getByRole('dialog', { name: '要停用 ALLEGRA 嗎？' });
  release();
  await expect(page.getByRole('heading', { name: '已停用的藥物', includeHidden: true })).toBeVisible();   // ZINC was stopped after all
  await expect(allegra).toBeVisible();
  await expect(allegra.getByRole('button', { name: '停用藥物' })).toBeEnabled();
});

// ── An answer that comes late, or never (review of 20 Dec) ──

/** The browser's own way to an entry of its history that asks for this medicine's times, as the timetable's link does. */
const goBackTo = (page: Page, times: number) => page.evaluate((id) => {
  const state = { usr: { times: id }, key: 'again', idx: 9 };
  history.pushState(state, '', '/medications');
  dispatchEvent(new PopStateEvent('popstate', { state }));
}, times);

test('a medicine being typed in is never saved over another one, whatever answer comes meanwhile', async ({ page }) => {
  const state = await open(page, [row(7, 'AMLODIPINE')]);
  await page.getByRole('button', { name: '新增藥物' }).click();
  await page.getByLabel('藥物名稱').fill('ZINC');
  const read = page.waitForResponse((answer) => new URL(answer.url()).pathname === '/api/medications');
  await goBackTo(page, 7);                                              // the list is asked for again, for AMLODIPINE
  await read;
  await page.waitForTimeout(300);
  await expect(page.getByRole('dialog', { name: '新增藥物' })).toBeVisible();
  await page.getByRole('checkbox', { name: '晚上 20:00' }).check();
  await page.getByRole('button', { name: '儲存', exact: true }).click();
  await expect.poll(() => state.sent.length).toBe(1);
  expect(state.sent[0]).toMatchObject({ method: 'POST', path: '/api/medications', body: { name: 'ZINC', schedule_time: { night: true, morning: false } } });
  expect(state.rows!.find(({ id }) => id === 7)).toMatchObject({ name: 'AMLODIPINE' });
});

test('from the timetable with a slow list: nothing can be added meanwhile, and the form that opens is that medicine\'s own', async ({ page }) => {
  const state = await open(page, [row(6, 'ZINC'), row(7, 'AMLODIPINE', { schedule_time: JSON.stringify({ bedtime: true }) })]);
  await page.goto('/schedule');
  const list = gate();
  state.hold.list = list.passed;
  await page.getByRole('link', { name: '改時間: AMLODIPINE' }).click();
  await expect(page).toHaveURL(/\/medications$/);
  await expect(page.getByRole('heading', { name: '我的藥物' })).toBeVisible();
  await expect(page.getByRole('button', { name: '新增藥物' })).toHaveCount(0);
  list.open();
  const form = page.getByRole('dialog', { name: '編輯藥物' });
  await expect(form.getByLabel('藥物名稱')).toHaveValue('AMLODIPINE');
  await expect(form.getByRole('checkbox', { name: '睡前 22:00' })).toBeChecked();
  await form.getByRole('checkbox', { name: '早上 08:00' }).check();
  await form.getByRole('button', { name: '儲存', exact: true }).click();
  await expect(page).toHaveURL(/\/schedule$/);
  expect(state.sent).toHaveLength(1);
  expect(state.sent[0]).toMatchObject({ method: 'PATCH', path: '/api/medications/7', body: { name: 'AMLODIPINE', schedule_time: { morning: true, bedtime: true } } });
});

test('one form after another has its own medicine\'s values', async ({ page }) => {
  await open(page, [row(6, 'ZINC', { dosage: '15 mg' }), row(7, 'AMLODIPINE', { dosage: '5 mg', is_active: false })]);
  for (const [button, name, dosage] of [['編輯藥物: ZINC', 'ZINC', '15 mg'], ['編輯藥物: AMLODIPINE', 'AMLODIPINE', '5 mg'], ['新增藥物', '', '']]) {
    await page.getByRole('button', { name: button }).click();
    await expect(page.getByLabel('藥物名稱')).toHaveValue(name);
    await expect(page.getByLabel('劑量', { exact: true })).toHaveValue(dosage);
    await page.getByRole('button', { name: '取消' }).click();
  }
});

test('while a refill is on its way its window stays, so it cannot be sent twice', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4 })]);
  const answer = gate();
  state.hold.supply = answer.passed;
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  const window = page.getByRole('dialog', { name: '補充藥量 — ZINC' });
  await window.getByLabel('領到的數量').fill('28');
  await window.getByRole('button', { name: '補充藥量' }).click();
  await expect(window.getByRole('button', { name: '取消' })).toBeDisabled();
  await expect(window.getByRole('button', { name: '補充藥量' })).toBeDisabled();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Enter');
  await page.mouse.click(5, 5);                                         // beside the window
  await page.keyboard.press('Escape');
  await expect(window).toBeVisible();
  answer.open();
  await expect(window).toHaveCount(0);
  expect(state.sent).toHaveLength(1);
  await expect(card(page, 'ZINC')).toContainText('剩 32 顆／單位');
});

for (const [what, lost] of [['no answer comes', false], ['the answer is lost', true]] as const) {
  test(`a refill of which ${what} is sent again as it was, and adds nothing twice`, async ({ page }) => {
    const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4 })]);
    const never = gate();
    if (lost) state.lose.supply = true;
    else state.hold.supply = never.passed;
    await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
    const window = page.getByRole('dialog', { name: '補充藥量 — ZINC' });
    const quantity = window.getByLabel('領到的數量');
    await quantity.fill('28');
    await window.getByRole('button', { name: '補充藥量' }).click();
    if (!lost) await expect(quantity).toBeDisabled();                    // locked while it is on its way
    await expect(window.getByRole('alert')).toHaveText('還沒收到回覆，請再按一次「補充藥量」，不會重複加入。不等了，重新填寫', { timeout: 13_000 });
    await expect(quantity).toBeDisabled();                               // it may be stored with this amount
    never.open();                                                       // it was only slow: the server stores it now
    await expect.poll(() => state.rows![0].pills_remaining).toBe(32);
    state.lose.supply = false;
    await window.getByRole('button', { name: '補充藥量' }).click();
    await expect(window).toHaveCount(0);
    await expect(page.getByText('已為 ZINC 補充 28。')).toBeVisible();
    await expect(card(page, 'ZINC')).toContainText('剩 32 顆／單位');
    expect(state.sent).toHaveLength(2);
    expect(state.sent[1]).toEqual(state.sent[0]);
  });
}

test('a refill left without an answer is still there when its window is opened again, also after another page: it is added once', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4 }), row(2, 'ALLEGRA')]);
  const never = gate();
  state.hold.supply = never.passed;
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  const window = page.getByRole('dialog', { name: '補充藥量 — ZINC' });
  await window.getByLabel('領到的數量').fill('28');
  await window.getByLabel('備註（可不填）').fill('藥局');
  await window.getByRole('button', { name: '補充藥量' }).click();
  await expect(window.getByRole('alert')).toBeVisible({ timeout: 13_000 });
  await window.getByRole('button', { name: '關閉' }).click();
  await expect(card(page, 'ZINC')).toContainText('剩 4 顆／單位');       // the list cannot know: the first is still on its way
  await page.getByRole('link', { name: /服藥時間表/ }).first().click();
  await expect(page.getByRole('heading', { level: 1, name: '每日服藥時間表' })).toBeVisible();
  await page.goBack();

  await page.getByRole('button', { name: '補充藥量: ALLEGRA' }).click();   // another medicine's window is its own
  await expect(page.getByRole('dialog').getByLabel('領到的數量')).toHaveValue('30');
  await expect(page.getByRole('dialog').getByLabel('領到的數量')).toBeEnabled();
  await page.getByRole('dialog').getByRole('button', { name: '取消' }).click();
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  await expect(window.getByLabel('領到的數量')).toHaveValue('28');
  await expect(window.getByLabel('領到的數量')).toBeDisabled();
  await expect(window.getByLabel('備註（可不填）')).toHaveValue('藥局');
  await expect(window.getByRole('alert')).toContainText('還沒收到回覆，請再按一次「補充藥量」，不會重複加入。');
  never.open();
  await window.getByRole('button', { name: '補充藥量' }).click();
  await expect(window).toHaveCount(0);
  await expect(card(page, 'ZINC')).toContainText('剩 32 顆／單位');
  expect(state.sent).toHaveLength(2);
  expect(state.sent[1]).toEqual(state.sent[0]);

  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();      // answered: the next one is a new one
  await expect(window.getByLabel('領到的數量')).toHaveValue('30');
  await window.getByRole('button', { name: '補充藥量' }).click();
  await expect(card(page, 'ZINC')).toContainText('剩 62 顆／單位');
});

test('the page left while a refill is on its way: its window shows it again', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4 })]);
  await page.getByRole('link', { name: /服藥時間表/ }).first().click();
  await expect(page.getByRole('heading', { level: 1, name: '每日服藥時間表' })).toBeVisible();
  await page.goBack();
  const never = gate();
  state.hold.supply = never.passed;
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  const window = page.getByRole('dialog', { name: '補充藥量 — ZINC' });
  await window.getByLabel('領到的數量').fill('28');
  await window.getByRole('button', { name: '補充藥量' }).click();
  await expect.poll(() => state.sent.length).toBe(1);
  await page.goForward();                                               // the phone's own button
  await expect(page.getByRole('heading', { level: 1, name: '每日服藥時間表' })).toBeVisible();
  await page.goBack();
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  await expect(window.getByLabel('領到的數量')).toHaveValue('28');
  await expect(window.getByLabel('領到的數量')).toBeDisabled();
  never.open();
  await window.getByRole('button', { name: '補充藥量' }).click();
  await expect(card(page, 'ZINC')).toContainText('剩 32 顆／單位');
  expect(state.sent[1]).toEqual(state.sent[0]);
});

test('a refill without an answer stays locked whatever else goes wrong, and only the server\'s word about it settles it', async ({ page }) => {
  const refuse: Record<string, number> = {};
  const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4 })], refuse);
  state.lose.supply = true;
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  const window = page.getByRole('dialog', { name: '補充藥量 — ZINC' });
  const quantity = window.getByLabel('領到的數量');
  const again = window.getByRole('button', { name: '補充藥量' });
  await quantity.fill('28');
  await again.click();
  await expect(window.getByRole('alert')).toContainText('還沒收到回覆');
  for (const [status, says] of [[401, '您已經登出了，還不知道有沒有存好。'], [403, '請先同意使用條款'], [408, '還沒收到回覆'], [429, '還沒收到回覆'], [503, '還沒收到回覆']] as const) {
    refuse.supply = status;
    const sent = state.sent.length;
    await again.click();
    await expect.poll(() => state.sent.length).toBe(sent + 1);
    await expect(again).toBeEnabled();
    await expect(window.getByRole('alert')).toContainText(says);
    await expect(quantity).toBeDisabled();
  }
  delete refuse.supply;
  state.lose.supply = false;
  await again.click();
  await expect(page.getByText('已為 ZINC 補充 28。')).toBeVisible();
  await expect(card(page, 'ZINC')).toContainText('剩 32 顆／單位');
  expect(new Set(state.sent.map(({ body }) => JSON.stringify(body))).size).toBe(1);
});

test('what a refill added is what the server says, not what the field says', async ({ page }) => {
  await open(page, [row(1, 'ZINC')]);
  await page.route('**/api/medications/1/supply', (route) => route.fulfill({ json: { id: 1, pills_remaining: 52, quantity: 14.5 } }));
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '補充藥量' }).click();
  await expect(page.getByText('已為 ZINC 補充 14.5。')).toBeVisible();
});

test('a way out of a refill without an answer: the amount left first, and the same amount is still the same refill', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4 })]);
  state.lose.supply = true;
  const window = page.getByRole('dialog', { name: '補充藥量 — ZINC' });
  const refill = async (quantity: string) => {
    await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
    await expect(window.getByLabel('領到的數量')).toHaveValue('30');      // empty again
    await window.getByLabel('領到的數量').fill(quantity);
    await window.getByRole('button', { name: '補充藥量' }).click();
  };
  await refill('28');
  await window.getByRole('button', { name: '不等了，重新填寫' }).click();
  await expect(window).toHaveCount(0);
  await expect(page.getByRole('alert')).toContainText('剛才為 ZINC 補充的 28 還沒收到回覆，可能已經加入了。');
  await expect(card(page, 'ZINC')).toContainText('剩 32 顆／單位');       // the list was read again
  state.lose.supply = false;
  await refill('28');
  await expect(page.getByText('已為 ZINC 補充 28。')).toBeVisible();
  await expect(card(page, 'ZINC')).toContainText('剩 32 顆／單位');       // it was stored before: the server said so
  await refill('14');
  await expect(card(page, 'ZINC')).toContainText('剩 46 顆／單位');
  const ids = state.sent.map(({ body }) => body!.request_id);
  expect(ids[1]).toBe(ids[0]);
  expect(ids[2]).not.toBe(ids[0]);
});

test('a list that never answers ends after ten seconds with a way to try again', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC', { pills_remaining: 4 })]);
  state.lose.supply = true;
  await page.getByRole('button', { name: '補充藥量: ZINC' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '補充藥量' }).click();
  await expect(page.getByRole('dialog').getByRole('alert')).toBeVisible();
  state.hold.list = new Promise(() => {});
  await page.getByRole('dialog').getByRole('button', { name: '關閉' }).click();
  await expect(page.getByRole('alert')).toContainText('現在讀不到您的藥物', { timeout: 13_000 });
  state.hold.list = undefined;
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(card(page, 'ZINC')).toContainText('剩 34 顆／單位');
});

/** A new medicine, filled in and sent. */
async function addZinc(page: Page) {
  await page.getByRole('button', { name: '新增藥物' }).click();
  await page.getByLabel('藥物名稱').fill('ZINC');
  await page.getByRole('checkbox', { name: '早上 08:00' }).check();
  await page.getByRole('button', { name: '儲存', exact: true }).click();
}

test('while a new medicine is being saved its form stays, so it cannot be added twice', async ({ page }) => {
  const state = await open(page, []);
  const answer = gate();
  state.hold.create = answer.passed;
  await addZinc(page);
  const form = page.getByRole('dialog', { name: '新增藥物' });
  await expect(form.getByRole('button', { name: '取消' })).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(form).toBeVisible();
  answer.open();
  await expect(form).toHaveCount(0);
  await expect(card(page, 'ZINC')).toHaveCount(1);
  expect(state.sent).toHaveLength(1);
});

test('a new medicine without an answer is sent again as it was: there is one, with the values that were sent', async ({ page }) => {
  const state = await open(page, []);
  const never = gate();
  state.hold.create = never.passed;
  await addZinc(page);
  const form = page.getByRole('dialog', { name: '新增藥物' });
  const units = form.getByLabel('每次用量（顆／單位）');
  await expect(units).toBeDisabled();
  await expect(form.getByRole('alert')).toHaveText('還沒收到回覆，請再按一次「儲存」，不會重複加入。不等了，重新填寫', { timeout: 13_000 });
  for (const field of [units, form.getByLabel('藥物名稱'), form.getByRole('checkbox', { name: '早上 08:00' }), form.getByRole('button', { name: '加別的時間' })]) {
    await expect(field).toBeDisabled();
  }
  never.open();
  await form.getByRole('button', { name: '儲存', exact: true }).click();
  await expect(form).toHaveCount(0);
  await expect(card(page, 'ZINC')).toHaveCount(1);
  expect(state.sent).toHaveLength(2);
  expect(state.sent[0].body).toMatchObject({ name: 'ZINC', request_id: ID });
  expect(state.sent[1]).toEqual(state.sent[0]);
});

test('a new medicine left without an answer is still there under "add a medicine": there is one', async ({ page }) => {
  const state = await open(page, []);
  const never = gate();
  state.hold.create = never.passed;
  await addZinc(page);
  const form = page.getByRole('dialog', { name: '新增藥物' });
  await expect(form.getByRole('alert')).toBeVisible({ timeout: 13_000 });
  await form.getByRole('button', { name: '關閉' }).first().click();
  await expect(page.getByRole('article')).toHaveCount(0);
  await page.getByRole('button', { name: '新增藥物' }).click();
  await expect(form.getByLabel('藥物名稱')).toHaveValue('ZINC');
  await expect(form.getByLabel('藥物名稱')).toBeDisabled();
  await expect(form.getByRole('checkbox', { name: '早上 08:00' })).toBeChecked();
  await expect(form.getByRole('alert')).toContainText('還沒收到回覆，請再按一次「儲存」，不會重複加入。');
  never.open();
  await form.getByRole('button', { name: '儲存', exact: true }).click();
  await expect(form).toHaveCount(0);
  await expect(card(page, 'ZINC')).toHaveCount(1);
  expect(state.sent).toHaveLength(2);
  expect(state.sent[1]).toEqual(state.sent[0]);
  await page.getByRole('button', { name: '新增藥物' }).click();
  await expect(form.getByLabel('藥物名稱')).toHaveValue('');
});

test('a way out of a new medicine without an answer: look in the list first, and the same medicine is still the same one', async ({ page }) => {
  const refuse: Record<string, number> = { create: 503 };
  const state = await open(page, [], refuse);
  await addZinc(page);
  const form = page.getByRole('dialog', { name: '新增藥物' });
  await expect(form.getByRole('alert')).toContainText('還沒收到回覆');
  refuse.create = 401;                                                  // asked again, signed out meanwhile
  await form.getByRole('button', { name: '儲存', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('您已經登出了');
  await expect(form.getByLabel('藥物名稱')).toBeDisabled();
  await form.getByRole('button', { name: '不等了，重新填寫' }).click();
  await expect(form).toHaveCount(0);
  await expect(page.getByRole('alert')).toContainText('剛才的新藥 ZINC 還沒收到回覆，可能已經加入了。');
  delete refuse.create;
  await addZinc(page);
  await expect(card(page, 'ZINC')).toHaveCount(1);
  await addZinc(page);                                                  // answered: the next one is another medicine
  await expect(page.getByRole('article')).toHaveCount(2);
  const ids = state.sent.map(({ body }) => body!.request_id);
  expect(new Set(ids.slice(0, 3)).size).toBe(1);
  expect(ids[3]).not.toBe(ids[0]);
});

test('signed out before saving: the form says so', async ({ page }) => {
  await open(page, [], { create: 401 });
  await page.evaluate(() => { for (const key of ['face_auth_token', 'face_auth_user']) localStorage.removeItem(key); });
  await addZinc(page);
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('請重新登入後再加入藥物。');
  await expect(page.getByLabel('藥物名稱')).toBeEnabled();              // nothing was stored
});

test('a new medicine that was refused can be corrected and saved, and two medicines have two ids', async ({ page }) => {
  const refuse: Record<string, number> = { create: 400 };
  const state = await open(page, [], refuse);
  await addZinc(page);
  const form = page.getByRole('dialog', { name: '新增藥物' });
  await expect(form.getByRole('alert')).toHaveText('無法儲存這個藥，請檢查內容後再試一次。');
  await form.getByLabel('藥物名稱').fill('ZINC 15');
  delete refuse.create;
  await form.getByRole('button', { name: '儲存', exact: true }).dblclick();
  await expect(card(page, 'ZINC 15')).toHaveCount(1);
  await addZinc(page);
  await expect(page.getByRole('article')).toHaveCount(2);
  const ids = state.sent.map(({ body }) => body!.request_id);
  expect(ids).toHaveLength(3);
  expect(ids[1]).toBe(ids[0]);
  expect(ids[2]).not.toBe(ids[0]);
});

test('a changed medicine without an answer is saved again: it is the same medicine and the same values', async ({ page }) => {
  const state = await open(page, [row(1, 'ZINC')]);
  state.lose.change = true;
  await page.getByRole('button', { name: '編輯藥物: ZINC' }).click();
  const form = page.getByRole('dialog', { name: '編輯藥物' });
  await form.getByLabel('劑量', { exact: true }).fill('15 mg');
  await form.getByRole('button', { name: '儲存', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('還沒收到回覆');
  await expect(form.getByLabel('劑量', { exact: true })).toBeDisabled();
  await form.getByRole('button', { name: '關閉' }).first().click();      // left like this, the list is read again
  await expect(card(page, 'ZINC')).toContainText('15 mg');
  state.lose.change = false;
  await page.getByRole('button', { name: '編輯藥物: ZINC' }).click();
  await page.getByRole('button', { name: '儲存', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(state.sent.every(({ path, body }) => path === '/api/medications/1' && body!.dosage === '15 mg' && !('request_id' in body!))).toBe(true);
});

test('an answer that comes after the person went back to the timetable does not move the page', async ({ page }) => {
  const state = await open(page, [row(7, 'AMLODIPINE')]);
  await page.goto('/dashboard');
  await page.goto('/schedule');
  await page.getByRole('link', { name: '改時間: AMLODIPINE' }).click();
  const answer = gate();
  state.hold.change = answer.passed;
  await page.getByRole('button', { name: '儲存', exact: true }).click();
  await expect.poll(() => state.sent.length).toBe(1);
  await page.goBack();                                                  // the phone's own back button
  await expect(page).toHaveURL(/\/schedule$/);
  answer.open();
  await page.waitForTimeout(600);
  await expect(page).toHaveURL(/\/schedule$/);
});

test('on Kebbi\'s screen: adding a medicine stands beside the title, and the first medicine can be taken without scrolling', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 540 });
  await open(page, [row(1, '脈優錠 5 毫克', { instructions: '飯前或飯後都可以' }), row(2, '庫魯化 500 毫克')]);
  const title = (await page.getByRole('heading', { name: '我的藥物', level: 1 }).boundingBox())!, add = (await page.getByRole('button', { name: '新增藥物' }).boundingBox())!;
  expect(add.y).toBeLessThan(title.y + title.height);
  expect(add.x).toBeGreaterThan(title.x + title.width);
  for (const name of ['脈優錠 5 毫克', '庫魯化 500 毫克']) await expect(card(page, name).getByRole('button', { name: /立即服用/ })).toBeInViewport({ ratio: 1 });
});
