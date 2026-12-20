import { expect, test, type Page } from '@playwright/test';

// When a medicine is taken, in the form of /medications and on its list (API fully mocked, invented medicines): a clock
// time on every part of the day, a meal mark that is never a time, and no medicine without a time by accident.

type Row = Record<string, unknown>;
const SIX = (on: string[], more: Row = {}) => ({ ...Object.fromEntries(
  ['morning', 'noon', 'night', 'bedtime', 'before_meals', 'after_meals'].map((slot) => [slot, on.includes(slot)])), custom_times: [], ...more });
const row = (id: number, name: string, schedule: unknown, more: Row = {}): Row => ({
  id, name, dosage: null, is_active: true, total_pills: 30, pills_remaining: 24, instructions: null, warning: null,
  pill_description: null, use_before: null, dose_form: 'solid_oral', units_per_dose: 1, min_interval_minutes: null,
  max_daily_doses: null, schedule_time: schedule, prescription_meta: null, ...more,
});

/** The page with these medicines; what is saved is kept, so a medicine can be opened again as the server would give it. */
async function open(page: Page, rows: Row[] = []) {
  const sent: { method: string; id: number | null; body: Row }[] = [];
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url()).pathname;
    const method = route.request().method();
    const id = Number(url.match(/^\/api\/medications\/(\d+)$/)?.[1] ?? 0) || null;
    if (id !== null || (url === '/api/medications' && method === 'POST')) {
      const body = route.request().postDataJSON() as Row;
      sent.push({ method, id, body });
      // asyncpg gives the JSONB columns back as text.
      const stored = { ...body, schedule_time: body.schedule_time && JSON.stringify(body.schedule_time),
        prescription_meta: body.prescription_meta && JSON.stringify(body.prescription_meta) };
      if (id === null) rows.push({ ...stored, id: 100 + rows.length });
      else Object.assign(rows.find((medicine) => medicine.id === id) as Row, stored);
      return route.fulfill({ json: { id: id ?? 100 } });
    }
    const json = url === '/api/consent/status' ? { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} }
      : url === '/api/notify/settings' ? { overdose_protection: true }
        : url === '/api/reachy/status' ? { paired: false }
          : url === '/api/medications' ? rows : [];
    return route.fulfill({ json });
  });
  await page.goto('/medications');
  await expect(page.getByRole('button', { name: '新增藥物' })).toBeVisible();
  return sent;
}

const add = async (page: Page, name: string) => {
  await page.getByRole('button', { name: '新增藥物' }).click();
  await page.getByLabel('藥物名稱').fill(name);
};
const edit = (page: Page, name: string) => page.getByRole('button', { name: `編輯藥物: ${name}` }).click();
const save = (page: Page) => page.getByRole('button', { name: '儲存', exact: true }).click();
/** A part of the day in the form. */
const part = (page: Page, name: string) => page.getByRole('checkbox', { name });
const changeTime = async (page: Page, time: string, to: string) => {
  await page.getByRole('button', { name: `改時間：${time}` }).click();
  await page.getByRole('button', { name: to, exact: true }).click();
};
/** The sentence that says what will happen, beside the save button. */
const plan = (page: Page) => page.locator('#when-plan');
const ask = (page: Page) => page.getByRole('group', { name: '這個藥要固定時間吃，還是需要時才吃？' });
const card = (page: Page, name: string) => page.getByRole('article').filter({ has: page.getByRole('heading', { name }) });

test('every part of the day shows its clock time, and the sentence says what will happen', async ({ page }) => {
  const sent = await open(page);
  await add(page, '脈優錠');
  for (const name of ['早上 08:00', '中午 12:00', '晚上 20:00', '睡前 22:00']) await expect(part(page, name)).not.toBeChecked();
  await expect(plan(page)).toHaveText('還沒有選時間，小慈不會提醒您。');
  await part(page, '早上 08:00').check();
  await expect(plan(page)).toHaveText('小慈每天 08:00 提醒您。');
  await part(page, '晚上 20:00').check();
  await page.getByRole('radio', { name: '飯後' }).check();
  await expect(plan(page)).toHaveText('小慈每天 08:00、20:00 提醒您，飯後吃。');
  await expect(plan(page)).toBeInViewport();                         // beside the save button, wherever the form stands
  await page.getByRole('radio', { name: '只有幾天' }).check();
  for (const day of ['週二', '週四', '週六', '週日']) await page.getByRole('checkbox', { name: day }).uncheck();
  await expect(plan(page)).toHaveText('小慈每週一、三、五 08:00、20:00 提醒您，飯後吃。');
  await save(page);
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].body).toMatchObject({ name: '脈優錠', prescription_meta: null });
  expect(sent[0].body.schedule_time).toEqual({ ...SIX(['morning', 'night', 'after_meals']), weekdays: [1, 3, 5] });
  await expect(card(page, '脈優錠')).toContainText('每週一、三、五 08:00、20:00，飯後吃');
});

test('before or after meals is one choice, never two', async ({ page }) => {
  const sent = await open(page);
  await add(page, '脈優錠');
  await expect(page.getByRole('radio', { name: '沒有寫，或不知道' })).toBeChecked();
  await page.getByRole('radio', { name: '飯後' }).check();
  await page.getByRole('radio', { name: '飯前' }).check();
  await expect(page.getByRole('radio', { name: '飯後' })).not.toBeChecked();
  await part(page, '中午 12:00').check();
  await expect(plan(page)).toHaveText('小慈每天 12:00 提醒您，飯前吃。');
  await save(page);
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].body.schedule_time).toEqual(SIX(['noon', 'before_meals']));   // the clock time does not move
});

test('a medicine with only a meal mark is not saved until somebody says it is taken only when needed', async ({ page }) => {
  const sent = await open(page);
  await add(page, '止痛藥');
  await page.getByRole('radio', { name: '飯後' }).check();
  await save(page);
  await expect(ask(page)).toBeVisible();
  expect(sent).toHaveLength(0);

  // The first answer goes to the times and saves nothing.
  await ask(page).getByRole('button', { name: /^固定時間吃/ }).click();
  await expect(ask(page)).toHaveCount(0);
  await expect(part(page, '早上 08:00')).toBeInViewport();
  await page.keyboard.press('Enter');                                // a stray key on the form does not save either
  expect(sent).toHaveLength(0);
  if (await ask(page).count() === 0) await save(page);

  await ask(page).getByRole('button', { name: /^需要時才吃/ }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].body).toMatchObject({ schedule_time: SIX(['after_meals']), prescription_meta: { as_needed: true } });
  await expect(card(page, '止痛藥')).toContainText('需要時才吃，不會提醒');
  await expect(card(page, '止痛藥').getByRole('button', { name: /設定時間/ })).toHaveCount(0);

  // Opened again it is what was answered, and it is not asked twice.
  await edit(page, '止痛藥');
  await expect(page.getByRole('checkbox', { name: /^需要時才吃/ })).toBeChecked();
  await expect(plan(page)).toHaveText('需要時才吃，飯後吃。小慈不會提醒您。');
  await save(page);
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1].body).toMatchObject({ schedule_time: SIX(['after_meals']), prescription_meta: { as_needed: true } });
});

test('a second tap of a shaking hand does not answer the question that has just come up', async ({ page }) => {
  const sent = await open(page);
  await add(page, '止痛藥');
  await page.getByRole('button', { name: '儲存', exact: true }).click();
  await expect(ask(page).getByRole('button', { name: /^需要時才吃/ })).toBeDisabled();
  await expect(ask(page).getByRole('button', { name: /^需要時才吃/ })).toBeEnabled();
  expect(sent).toHaveLength(0);
});

test('breakfast at seven: a changed time survives saving, opening again and another change', async ({ page }) => {
  const sent = await open(page);
  await add(page, '脈優錠');
  await part(page, '早上 08:00').check();
  await changeTime(page, '早上 08:00', '07:00');
  await part(page, '晚上 20:00').check();
  await expect(part(page, '早上 07:00')).toBeChecked();
  await expect(plan(page)).toHaveText('小慈每天 07:00、20:00 提醒您。');
  await save(page);
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].body.schedule_time).toEqual(SIX(['night'], { custom_times: ['07:00'] }));

  // Opened again: still the morning's time, not a loose extra one.
  await edit(page, '脈優錠');
  await expect(part(page, '早上 07:00')).toBeChecked();
  await expect(part(page, '晚上 20:00')).toBeChecked();
  await expect(page.getByRole('button', { name: /^移除/ })).toHaveCount(0);
  await save(page);
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1].body.schedule_time).toEqual(sent[0].body.schedule_time);

  // Back to eight is the plain morning again, and an exact time of one's own can be typed.
  await edit(page, '脈優錠');
  await changeTime(page, '早上 07:00', '08:00');
  await page.getByRole('button', { name: '改時間：晚上 20:00' }).click();
  await page.getByLabel('或自己填').fill('18:10');
  await page.getByRole('button', { name: '改好了' }).click();
  await expect(plan(page)).toHaveText('小慈每天 08:00、18:10 提醒您。');
  await save(page);
  await expect.poll(() => sent.length).toBe(3);
  expect(sent[2].body.schedule_time).toEqual(SIX(['morning'], { custom_times: ['18:10'] }));
});

test('a time can be taken away again, and the last one brings the question', async ({ page }) => {
  const sent = await open(page, [row(1, '脈優錠', JSON.stringify(SIX([], { custom_times: ['07:00', '16:00'] })))]);
  await edit(page, '脈優錠');
  await page.getByRole('button', { name: '移除 下午 16:00' }).click();
  await expect(plan(page)).toHaveText('小慈每天 07:00 提醒您。');
  await part(page, '早上 07:00').uncheck();
  await save(page);
  await expect(ask(page)).toBeVisible();
  expect(sent).toHaveLength(0);
});

const META = { pharmacy: '安心藥局', date_dispensed: '2026-12-01', days: 28 };
for (const [what, stored, more] of [
  ['three times a day after meals', SIX(['morning', 'noon', 'night', 'after_meals']), { prescription_meta: JSON.stringify(META) }],
  ['every part of the day with both meal marks, as older ones have', SIX(['morning', 'noon', 'night', 'bedtime', 'before_meals', 'after_meals']), {}],
  ['many times of its own beside the parts of the day',
    SIX(['morning', 'noon', 'after_meals'], { custom_times: ['05:40', '06:40', '06:50', '07:00', '07:09', '12:22', '23:17'] }), {}],
  ['only a time of its own', SIX([], { custom_times: ['09:53'] }), {}],
  ['some days of the week', SIX(['night'], { weekdays: [1, 4] }), {}],
  ['only when needed, with times too', SIX(['morning', 'night', 'after_meals']), { prescription_meta: JSON.stringify({ ...META, as_needed: true }) }],
  ['only when needed', SIX(['after_meals']), { prescription_meta: JSON.stringify({ as_needed: true }), max_daily_doses: 4, min_interval_minutes: 360 }],
  ['drops', SIX(['morning', 'night']), { dose_form: 'other', units_per_dose: 2 }],
  ['the practice medicine', SIX(['after_meals']), { prescription_meta: JSON.stringify({ demo: 'acetal' }) }],
] as const) {
  test(`an old medicine opens and saves unchanged: ${what}`, async ({ page }) => {
    const medicine = row(1, 'VITACOBAL', JSON.stringify(stored), more);
    const before = { ...medicine };
    const sent = await open(page, [medicine]);
    await edit(page, 'VITACOBAL');
    await save(page);
    await expect.poll(() => sent.length).toBe(1);
    expect(sent[0].body.schedule_time).toEqual(stored);
    expect(sent[0].body.prescription_meta).toEqual(JSON.parse((before.prescription_meta as string | null) ?? 'null'));
    for (const key of ['name', 'dose_form', 'units_per_dose', 'max_daily_doses', 'min_interval_minutes', 'pills_remaining', 'is_active']) {
      expect(sent[0].body[key], key).toEqual(before[key]);
    }
  });
}

test('an older medicine without times, whose schedule has no custom_times at all, opens too', async ({ page }) => {
  const sent = await open(page, [row(1, 'VITACOBAL', JSON.stringify({ morning: true, night: true }))]);
  await edit(page, 'VITACOBAL');
  await expect(plan(page)).toHaveText('小慈每天 08:00、20:00 提醒您。');
  await save(page);
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].body.schedule_time).toEqual(SIX(['morning', 'night']));
});

test('the list says which medicine nobody is reminded of, with a button to its times; the practice medicine is left alone', async ({ page }) => {
  const sent = await open(page, [
    row(1, 'ZINC', JSON.stringify(SIX(['after_meals']))), row(2, 'CALCIUM', null),
    row(3, 'PANADOL', JSON.stringify(SIX([])), { prescription_meta: JSON.stringify({ as_needed: true }) }),
    row(4, 'Acetal 500mg', JSON.stringify(SIX(['after_meals'])), { prescription_meta: JSON.stringify({ demo: 'acetal' }), instructions: '示範藥物（飯後服用），用來測試服藥流程' }),
  ]);
  for (const name of ['ZINC', 'CALCIUM']) {
    await expect(card(page, name)).toContainText('還沒有設定時間，不會提醒');
    await expect(card(page, name).getByRole('button', { name: `設定時間: ${name}` })).toBeVisible();
  }
  for (const name of ['PANADOL', 'Acetal 500mg']) {
    await expect(card(page, name)).not.toContainText('還沒有設定時間');
    await expect(card(page, name).getByRole('button', { name: /設定時間/ })).toHaveCount(0);
  }
  await card(page, 'ZINC').getByRole('button', { name: /設定時間/ }).click();
  await expect(part(page, '早上 08:00')).toBeInViewport();            // straight at the times, not at the name
  await part(page, '早上 08:00').check();
  await expect(page.getByRole('radio', { name: '飯後' })).toBeChecked();
  await save(page);
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toMatchObject({ method: 'PATCH', id: 1, body: { schedule_time: SIX(['morning', 'after_meals']) } });
  await expect(card(page, 'ZINC')).toContainText('每天 08:00，飯後吃');
});

test('the sentence does not promise a reminder that will not come', async ({ page }) => {
  await open(page, [
    row(1, 'ENDED', JSON.stringify(SIX(['morning'])), { use_before: '2020-01-31' }),
    row(2, 'UNTIL', JSON.stringify(SIX(['morning'])), { use_before: '民國199年08月22日' }),
  ]);
  await edit(page, 'ENDED');
  await expect(plan(page)).toHaveText('2020-01-31 已經過了，小慈不會再提醒您。');
  await page.getByRole('button', { name: '取消' }).click();
  await edit(page, 'UNTIL');
  await expect(plan(page)).toHaveText('小慈每天 08:00 提醒您，提醒到 2110-08-22。');
  await page.getByRole('checkbox', { name: '使用中' }).uncheck();
  await expect(plan(page)).toHaveText('這個藥已停用，小慈不會提醒您。');
});

for (const width of [320, 390]) {
  test(`at ${width} px the times are large enough to tap and nothing runs off the side, also with very large text`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await open(page);
    await add(page, '脈優錠');
    for (const name of ['早上 08:00', '睡前 22:00']) {
      await part(page, name).check();
      const box = await page.locator('label').filter({ has: part(page, name) }).boundingBox();
      expect(box!.height).toBeGreaterThanOrEqual(56);
    }
    await page.getByRole('button', { name: '改時間：早上 08:00' }).click();
    const choice = await page.getByRole('button', { name: '07:00', exact: true }).boundingBox();
    expect(choice!.height).toBeGreaterThanOrEqual(56);
    for (const size of ['100%', '200%']) {
      await page.addStyleTag({ content: `html{font-size:${size}}` });
      for (const selector of ['form', '#when-plan']) {
        const over = await page.locator(selector).evaluate((element) => element.scrollWidth - element.clientWidth);
        expect(over, `${selector} at ${size}`).toBeLessThanOrEqual(0);
      }
    }
  });
}
