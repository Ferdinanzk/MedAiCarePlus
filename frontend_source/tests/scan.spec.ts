import { expect, test, type Page, type Route } from '@playwright/test';

// The Scan page with every medicine of a paper (API fully mocked; the camera is a canvas stream, because Chrome's
// fake capture device on Windows sometimes answers NotFoundError between tests). The OCR answer is shaped like the
// server's answer for a three-row pharmacy receipt; every name and number in it is made up.
// Set SCAN_SCREENSHOTS to a folder to save screenshots of the result.

test.use({ locale: 'zh-TW' });

async function fakeCamera(page: Page) {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      const canvas = document.createElement('canvas');
      canvas.width = 640;
      canvas.height = 480;
      const ctx = canvas.getContext('2d')!;
      const draw = () => {
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, 640, 480);
        ctx.fillStyle = '#000000';
        ctx.fillText(`Rx ${Date.now()}`, 40, 60);
      };
      draw();
      setInterval(draw, 100);
      return canvas.captureStream(10);
    };
  });
}

const SIX = (on: string[]) => Object.fromEntries(
  ['morning', 'noon', 'night', 'bedtime', 'before_meals', 'after_meals'].map((slot) => [slot, on.includes(slot)]));

const medicine = (changes: Record<string, unknown>) => ({
  med_name: 'VITACOBAL CAPSULES 0', dosage: 'N/A', quantity: '15 錠', pill_count: 15, unit: '錠',
  frequency_text: '一天3次', instructions: '一天3次', times_per_day: 3, interval_hours: null, days: 5,
  amount_each_intake: 'N/A', units_per_dose: 1, form: 'capsule', dose_form: 'solid_oral', as_needed: false,
  schedule_time: SIX(['morning', 'noon', 'night']), schedule_source: 'text', stock: 15,
  total_intake: '15錠 (3次/天 × 1錠/次 × 5天)', intake_time_label: '一天3次 [早上 | 中午 | 晚上]', warning: '◎請按時服藥!!',
  pill_description: 'N/A', clinical_uses: 'N/A', manufacturer: 'N/A', ...changes,
});

function receiptScan(dispensed: string) {
  const meds = [
    medicine({}),
    medicine({ med_name: 'GASTRO F.C. TABLETS', quantity: '15 TAB', unit: 'TAB', form: 'tablet' }),
    medicine({
      med_name: 'OTOMYX OTIC DROPS.', quantity: '1 瓶', pill_count: 1, unit: '瓶', frequency_text: '一天2次',
      instructions: '一天2次', times_per_day: 2, units_per_dose: null, form: 'ear_drops', dose_form: 'other',
      schedule_time: SIX(['morning', 'night']), stock: 10, total_intake: 'N/A (partial: 2次/天 × 5天)',
    }),
  ];
  return {
    ...meds[0], hospital: 'N/A', pharmacy: '安心藥局', prescription_no: 'N/A', use_before: 'N/A', physician: 'N/A',
    pharmacist: '林小青', patient_name: '王小華', date_dispensed: dispensed, visit_date: dispensed,
    document_type: 'pharmacy_receipt', medications: meds,
  };
}

async function seedSession(page: Page) {
  await fakeCamera(page);
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Scan Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
}

type LineDraft = { id: string; created_at: string; expires_at?: string; result: Record<string, unknown> };

async function mockApi(
  page: Page, scan: Record<string, unknown>, existing: Record<string, unknown>[] = [], lineDrafts: LineDraft[] = [],
) {
  const state = {
    medicationPosts: [] as Record<string, unknown>[], lineSaved: [] as string[], lineDiscarded: [] as string[],
    renewPosts: [] as { path: string; query: string; body: Record<string, unknown> }[],
  };
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} } });
    }
    if (path === '/api/reachy/status') return route.fulfill({ json: { paired: false } });
    // The dashboard's own lists (the LINE pop-up shows there)
    if (path === '/api/conversations') return route.fulfill({ json: { items: [], total: 0, has_more: false } });
    if (path === '/api/ocr/parse') return route.fulfill({ json: scan });
    if (path === '/api/line-drafts') {
      const live = lineDrafts.filter((d) => !state.lineSaved.includes(d.id) && !state.lineDiscarded.includes(d.id));
      return route.fulfill({ json: live.map((d) => ({
        id: d.id, created_at: d.created_at, expires_at: d.expires_at,
        count: (d.result.medications as unknown[]).length })) });
    }
    const lineMatch = path.match(/^\/api\/line-drafts\/([^/]+)(\/saved|\/discard)?$/);
    if (lineMatch) {
      const draft = lineDrafts.find((d) => d.id === lineMatch[1]);
      if (!draft || state.lineSaved.includes(draft.id) || state.lineDiscarded.includes(draft.id)) {
        return route.fulfill({ status: 404, json: { detail: 'not_found' } });
      }
      if (lineMatch[2] === '/discard' && request.method() === 'POST') {
        state.lineDiscarded.push(draft.id);
        return route.fulfill({ json: { discarded: true } });
      }
      if (lineMatch[2] && request.method() === 'POST') {
        state.lineSaved.push(draft.id);
        return route.fulfill({ json: { saved: true } });
      }
      return route.fulfill({ json: draft });
    }
    if (path === '/api/medications' && request.method() === 'POST') {
      state.medicationPosts.push(request.postDataJSON());
      return route.fulfill({ json: { id: 90 + state.medicationPosts.length } });
    }
    if (path === '/api/medications' && request.method() === 'GET') return route.fulfill({ json: existing });
    const renewMatch = path.match(/^\/api\/medications\/(\d+)\/renew$/);
    if (renewMatch && request.method() === 'POST') {
      state.renewPosts.push({ path, query: new URL(request.url()).search, body: request.postDataJSON() });
      return route.fulfill({ json: { id: Number(renewMatch[1]), pills_remaining: 21, use_before: null } });
    }
    return route.fulfill({ json: [] });
  });
  return state;
}

async function scanPaper(page: Page) {
  await page.goto('/scan');
  await page.getByRole('button', { name: /^(拍照|Capture)$/ }).first().click();
  await expect(page.getByText(/請將處方對準框內|Align the prescription/)).toBeVisible();
  await page.locator('video').evaluate((video: HTMLVideoElement) =>
    new Promise<void>((resolve) => (video.readyState >= 2 ? resolve() : video.addEventListener('loadeddata', () => resolve()))));
  await page.getByRole('button', { name: /^(拍照|Capture)$/ }).click();
  await page.getByRole('button', { name: /^(確認|Confirm)$/ }).click();
}

function isoDaysAgo(days: number) {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

test('every medicine on the paper is a card, and each kept one is saved', async ({ page }) => {
  await seedSession(page);
  const today = isoDaysAgo(0);
  const state = await mockApi(page, receiptScan(today));
  await scanPaper(page);

  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
  const names = page.getByLabel('藥物名稱');
  await expect(names).toHaveCount(3);
  await expect(names.nth(2)).toHaveValue('OTOMYX OTIC DROPS.');
  // The ear drops are not a tablet: the robot never records them by itself.
  await expect(page.getByLabel('劑型').nth(2)).toHaveValue('other');
  await expect(page.getByText('Reachy 無法自行記錄此藥物，將請家人協助確認。')).toHaveCount(1);
  await expect(page.getByLabel('一天幾次').nth(0)).toHaveValue('3');
  await expect(page.getByText('藥局', { exact: true })).toBeVisible();
  await expect(page.getByText('◎請按時服藥!!')).toHaveCount(1);     // the paper's note, once

  if (process.env.SCAN_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.SCAN_SCREENSHOTS}/scan-cards.png`, fullPage: true });
  }

  // The user fixes a misread name, adds a bedtime dose to the second one and leaves the drops out.
  await names.nth(0).fill('VITACOBAL CAPSULES 0.5MG');
  await page.getByRole('checkbox', { name: '睡前' }).nth(1).check();
  await expect(page.getByLabel('一天幾次').nth(1)).toHaveValue('4');
  await page.getByRole('checkbox', { name: '加入這個藥物' }).nth(2).uncheck();
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();

  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts).toHaveLength(2);
  const [first, second] = state.medicationPosts;
  expect(first).toMatchObject({
    name: 'VITACOBAL CAPSULES 0.5MG', dose_form: 'solid_oral', units_per_dose: 1, pills_remaining: 15, total_pills: 15,
    schedule_time: { morning: true, noon: true, night: true, bedtime: false, custom_times: [] },
  });
  expect(first.use_before).toBe(isoDaysAgo(-4));       // five days from the dispensing date
  expect(second).toMatchObject({ name: 'GASTRO F.C. TABLETS', schedule_time: { bedtime: true } });
  expect((first.prescription_meta as Record<string, unknown>).pharmacy).toBe('安心藥局');

  if (process.env.SCAN_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.SCAN_SCREENSHOTS}/scan-saved.png`, fullPage: true });
  }
});

// ── A medicine the patient already has: a new bag renews it (only when ticked); some cards cannot be ticked ──

const INCLUDE = '加入這個藥物';
const RENEW_TICK = '續藥（加到現有的藥）';

/**
 * GASTRO F.C. TABLETS as the patient has it: 6 left, a course that ends tomorrow, from a bag of 14 days ago. Its
 * name is written otherwise than on the paper: names match whatever the case.
 */
const gastroInList = (changes: Record<string, unknown> = {}, meta: Record<string, unknown> = {}) => ({
  id: 5, name: 'Gastro F.C. Tablets', is_active: true, dosage: null, dose_form: 'solid_oral', units_per_dose: 1,
  pills_remaining: 6, use_before: isoDaysAgo(-1),
  // asyncpg returns JSONB as text.
  schedule_time: JSON.stringify(SIX(['morning', 'noon', 'night'])),
  prescription_meta: JSON.stringify({ date_dispensed: isoDaysAgo(14), course_end: isoDaysAgo(-1), days: 14, ...meta }),
  created_at: `${isoDaysAgo(20)}T09:00:00+08:00`,
  ...changes,
});

/** The scan_token a post's body carries in its prescription_meta. */
const tokenOf = (body: Record<string, unknown>) => (body.prescription_meta as Record<string, unknown>).scan_token;

/**
 * The server as it really stores a renewal: the medicine's pills, its paper facts and the card's token. `answer`
 * decides what the page hears back (a lost answer is `route.abort`).
 */
async function storeRenewals(
  page: Page, inList: Record<string, unknown>[], answer: (route: Route, call: number) => Promise<void>, meta = {},
) {
  let calls = 0;
  await page.route('**/api/medications/5/renew*', (route) => {
    calls++;
    const body = route.request().postDataJSON();
    inList[0] = gastroInList({ pills_remaining: 6 + Number(body.pills_remaining) }, { ...meta, scan_token: tokenOf(body) });
    return answer(route, calls);
  });
  return () => calls;
}

/**
 * The server as it really stores a new medicine (the card's token is in its prescription_meta), with the answer
 * `answer` gives: OK, a refusal that stored nothing, or a lost answer after storing it.
 */
async function storeNewMedicines(
  page: Page, inList: Record<string, unknown>[], answer: (body: Record<string, unknown>) => 'ok' | 'refuse' | 'lost',
) {
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    const body = route.request().postDataJSON();
    const outcome = answer(body);
    if (outcome === 'refuse') return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });
    inList.push({
      id: 100 + inList.length, name: body.name, is_active: true, dosage: body.dosage, dose_form: body.dose_form,
      units_per_dose: body.units_per_dose, pills_remaining: body.pills_remaining, use_before: body.use_before,
      schedule_time: JSON.stringify(body.schedule_time), prescription_meta: JSON.stringify(body.prescription_meta),
      created_at: new Date().toISOString(),
    });
    return outcome === 'lost' ? route.abort('failed') : route.fulfill({ json: { id: 100 + inList.length } });
  });
}

/** One refill record as GET /api/medications/{id}/supply gives it (newest first). */
const supplyRow = (id: number, createdAt: string) => ({ id, quantity: 15, note: '續藥', created_at: createdAt });

/** The same paper with no dispensing date: the server cannot tell a new bag from an old one ("check first"). */
const undatedScan = () => ({ ...receiptScan('N/A'), visit_date: isoDaysAgo(0) });

/** GET /api/medications answers by its count of reads (1 = the read when the paper loads): a list, or a status. */
async function listReads(
  page: Page, answer: (read: number) => Record<string, unknown>[] | number | { status: number; detail: string },
) {
  let reads = 0;
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const result = answer(++reads);
    if (typeof result === 'number') return route.fulfill({ status: result, json: { detail: 'unavailable' } });
    if (!Array.isArray(result)) return route.fulfill({ status: result.status, json: { detail: result.detail } });
    return route.fulfill({ json: result });
  });
  return () => reads;
}

/** The first POST /api/medications fails, as a neighbour card that keeps the save button on screen. */
async function failFirstNewMedicine(page: Page) {
  let failOnce = true;
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST' && failOnce) {
      failOnce = false;
      return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });
    }
    return route.fallback();
  });
}

test('a new bag of a medicine in the list is a renewal: unticked, old and new shown, saved by the renew route', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);
  await page.route('**/api/medications/5/supply', (route) => route.fulfill({ json: [
    supplyRow(2, `${isoDaysAgo(15)}T12:00:00+08:00`), supplyRow(1, `${isoDaysAgo(40)}T12:00:00+08:00`),
  ] }));
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await expect(card.getByText(/^續藥：這個藥已在您的清單中/)).toBeVisible();
  const renew = card.getByRole('checkbox', { name: RENEW_TICK });
  await expect(renew).not.toBeChecked();                       // a renewal is never ticked for the patient
  await expect(renew).toBeEnabled();
  await expect(page.locator('#scan-card-1')).not.toHaveClass(/opacity-70/);   // waiting for a tick, not blocked
  await expect(card.getByText('現有顆數：6 + 15 → 21')).toBeVisible();
  await expect(card.getByLabel('這包藥的顆數')).toHaveValue('15');   // the field holds this bag's pills
  // The new days follow the old course: it ends tomorrow, so 5 days from the day after.
  await expect(card.getByText(`最後服藥日：${isoDaysAgo(-1)} → ${isoDaysAgo(-6)}`)).toBeVisible();
  await expect(card.getByLabel('最後服藥日')).toHaveCount(0);   // the new last day comes from the days
  await expect(card.getByText(`上次補藥：${isoDaysAgo(15)}`)).toBeVisible();
  await expect(page.getByRole('button', { name: '加入 2 種藥物' })).toBeEnabled();

  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['VITACOBAL CAPSULES 0', 'OTOMYX OTIC DROPS.']);
  expect(state.renewPosts).toHaveLength(1);
  expect(state.renewPosts[0]).toMatchObject({ path: '/api/medications/5/renew', query: '' });
  expect(state.renewPosts[0].body).toMatchObject({
    name: 'GASTRO F.C. TABLETS', pills_remaining: 15, use_before: isoDaysAgo(-6),
  });
  // Every card carries its own token, in both kinds of post.
  const tokens = [...state.medicationPosts, state.renewPosts[0].body].map(tokenOf);
  for (const token of tokens) expect(token).toMatch(/^[0-9a-f-]{36}$/);
  expect(new Set(tokens).size).toBe(3);
});

test('a same-bag card and a repeated card cannot be ticked and say why; an archived medicine is no match', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = [...scan.medications, medicine({})];   // the first medicine printed twice
  const state = await mockApi(page, scan, [
    gastroInList({}, { date_dispensed: isoDaysAgo(0) }),     // this very bag was saved already
    { id: 6, name: 'OTOMYX OTIC DROPS.', is_active: false },
  ]);
  await scanPaper(page);

  await expect(page.locator('#scan-card-1').getByText('已在清單中：這包藥已經加入過了，不能再加一次。')).toBeVisible();
  await expect(page.locator('#scan-card-3').getByText(/^照片上重複：/)).toBeVisible();
  const boxes = page.getByRole('checkbox', { name: INCLUDE });
  for (const index of [1, 3]) {
    await expect(boxes.nth(index)).toBeDisabled();
    await expect(boxes.nth(index)).not.toBeChecked();
  }
  await expect(boxes.nth(2)).toBeChecked();                   // an archived medicine is no match
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['VITACOBAL CAPSULES 0', 'OTOMYX OTIC DROPS.']);
  expect(state.renewPosts).toHaveLength(0);
});

test('an ended course cannot be ticked, and after the days are corrected it can', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(6)));
  await scanPaper(page);

  await expect(page.getByText(/^療程已結束：/)).toHaveCount(3);
  // No hint under the last day of a card that cannot be added: no reminder will come, and nothing invites clearing it.
  await expect(page.getByText(/^提醒到|這個療程已在/)).toHaveCount(0);
  const boxes = page.getByRole('checkbox', { name: INCLUDE });
  for (let index = 0; index < 3; index++) {
    await expect(boxes.nth(index)).not.toBeChecked();
    await expect(boxes.nth(index)).toBeDisabled();
  }
  await expect(page.getByRole('button', { name: '加入 0 種藥物' })).toBeDisabled();

  // The days were read wrong: 10 days from the dispensing date ends in 3 days.
  await page.getByLabel('天數').nth(2).fill('10');
  await expect(page.getByText(/^療程已結束：/)).toHaveCount(2);
  await expect(boxes.nth(2)).toBeEnabled();
  await expect(boxes.nth(2)).not.toBeChecked();
  await boxes.nth(2).check();
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.getByText('已將 1 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts).toEqual([expect.objectContaining({
    name: 'OTOMYX OTIC DROPS.', dose_form: 'other', pills_remaining: 10, use_before: isoDaysAgo(-3),
    schedule_time: expect.objectContaining({ morning: true, night: true, noon: false }),
  })]);
});

test('a medicine past its own date cannot be ticked', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = scan.medications.map((med, index) => (index === 2 ? { ...med, med_use_before: isoDaysAgo(3) } : med));
  const state = await mockApi(page, scan);
  await scanPaper(page);

  const card = page.locator('#scan-card-2');
  await expect(card.getByText(/^藥品已過期：/)).toBeVisible();
  await expect(card.getByRole('checkbox', { name: INCLUDE })).toBeDisabled();
  await expect(card.getByRole('checkbox', { name: INCLUDE })).not.toBeChecked();
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['VITACOBAL CAPSULES 0', 'GASTRO F.C. TABLETS']);
});

/** A medicine bag with one medicine whose use-before date (printed for the whole bag) has passed. */
const expiredBag = () => ({
  ...receiptScan(isoDaysAgo(0)), document_type: 'medicine_bag', use_before: isoDaysAgo(3), medications: [medicine({})],
});

for (const path of ['a camera scan', 'a LINE list'] as const) {
  test(`a one-medicine bag past its date cannot be ticked, also after an edit (${path})`, async ({ page }) => {
    await seedSession(page);
    const draft = { ...openDraft(), result: expiredBag() };
    const state = await mockApi(page, expiredBag(), [], [draft]);
    if (path === 'a camera scan') await scanPaper(page);
    else await page.goto(`/scan?line=${draft.id}`);

    const card = page.locator('#scan-card-0');
    const box = card.getByRole('checkbox', { name: INCLUDE });
    await expect(card.getByText(/^藥品已過期：/)).toBeVisible();
    await expect(box).toBeDisabled();
    await expect(box).not.toBeChecked();
    await page.getByLabel('天數').first().fill('10');
    await expect(card.getByText(/^藥品已過期：/)).toBeVisible();
    await expect(box).toBeDisabled();
    await expect(page.getByRole('button', { name: '加入 0 種藥物' })).toBeDisabled();
    expect(state.medicationPosts).toHaveLength(0);
    expect(state.renewPosts).toHaveLength(0);
  });
}

test('a changed dose time on a renewal card shows old and new, clears the tick, and saves the confirmed way', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  const renew = card.getByRole('checkbox', { name: RENEW_TICK });
  await renew.check();
  await card.getByRole('checkbox', { name: '睡前' }).check();
  await expect(renew).not.toBeChecked();                       // a changed renewal asks for the patient again
  await expect(card.getByText(/^續藥前請先檢查：/)).toBeVisible();
  await expect(card.getByText('服用時間：早上 · 中午 · 晚上 → 早上 · 中午 · 晚上 · 睡前')).toBeVisible();
  await expect(card.getByText('現有顆數：6 + 15 → 21')).toBeVisible();

  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.renewPosts).toHaveLength(1);
  expect(state.renewPosts[0]).toMatchObject({ path: '/api/medications/5/renew', query: '?apply_way=true' });
  expect(state.renewPosts[0].body).toMatchObject({ schedule_time: { morning: true, noon: true, night: true, bedtime: true } });
});

test('two medicines with the name ask which one, and the card cannot be ticked before', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)),
    [gastroInList(), gastroInList({ id: 8, pills_remaining: 30, dosage: '5mg' })]);
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  const renew = card.getByRole('checkbox', { name: RENEW_TICK });
  await expect(renew).toBeDisabled();
  await expect(card.getByText(/^您有不只一個同名的藥。請先在下面選擇/)).toBeVisible();
  await card.getByLabel('您有不只一個同名的藥。這包藥是哪一個的？').selectOption('8');
  await expect(renew).toBeEnabled();
  await expect(renew).not.toBeChecked();
  await expect(card.getByText(/^續藥前請先檢查：/)).toBeVisible();
  await expect(card.getByText('現有顆數：30 + 15 → 45')).toBeVisible();
  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.renewPosts.map((post) => post.path + post.query)).toEqual(['/api/medications/8/renew?apply_way=true']);
});

const SAME_BAG = '已在清單中：這包藥已經加入過了，不能再加一次。';
const RENEWED_BEFORE = '已在清單中：這包藥已經續過了，沒有再加一次。';
const SOME_FAILED = '有些藥物沒有儲存，請看卡片上的紅色說明。';

/** The renew route refuses the bag as the same bag: by then the list holds this bag's dispensing date. */
async function refuseAsSameBag(page: Page, inList: Record<string, unknown>[]) {
  let calls = 0;
  await page.route('**/api/medications/5/renew', (route) => {
    calls++;
    inList[0] = gastroInList({}, { date_dispensed: isoDaysAgo(0) });
    return route.fulfill({ status: 409, json: { detail: 'same_bag' } });
  });
  return () => calls;
}

test('a renewal the server finds to be the same bag ends as a same-bag card, unticked and not sent again', async ({ page }) => {
  await seedSession(page);
  const inList = [gastroInList()];
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), inList);
  await failFirstNewMedicine(page);
  const renewCalls = await refuseAsSameBag(page, inList);
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await card.getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  // The list read after the saves holds the bag: the amber notice is the answer, with no red text.
  await expect(card.getByText(SAME_BAG)).toBeVisible();
  await expect(card.getByText(RENEWED_BEFORE)).toHaveCount(0);
  await expect(card.getByRole('checkbox', { name: INCLUDE })).not.toBeChecked();
  await expect(card.getByRole('checkbox', { name: INCLUDE })).toBeDisabled();
  await expect(page.getByText('已加入我的藥物')).toHaveCount(1);
  await expect(page.getByText(SOME_FAILED)).toBeVisible();   // the neighbour failed
  // The neighbour that failed is tried again; the refused renewal is not.
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(renewCalls()).toBe(1);
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['OTOMYX OTIC DROPS.', 'VITACOBAL CAPSULES 0']);
});

test('a renewal refused as the same bag says so on its card when the list cannot be read after the saves', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read <= 2 ? [gastroInList()] : 500));
  await page.route('**/api/medications/5/renew', (route) => route.fulfill({ status: 409, json: { detail: 'same_bag' } }));
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await card.getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(card.getByText(RENEWED_BEFORE)).toBeVisible();
  await expect(card.getByRole('checkbox', { name: RENEW_TICK })).not.toBeChecked();
  expect(state.medicationPosts).toHaveLength(2);
});

test('a LINE list whose renewal was refused as the same bag is finished once the other cards saved', async ({ page }) => {
  await seedSession(page);
  const inList = [gastroInList()];
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), inList, [openDraft()]);
  await refuseAsSameBag(page, inList);
  await page.goto(`/scan?line=${openDraft().id}`);
  await page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.locator('#scan-card-1').getByText(SAME_BAG)).toBeVisible();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts).toHaveLength(2);
});

const SAVE_FAILED = '這個藥物無法儲存，請檢查內容後再試一次。';

test('a failed renewal does not end in "all added": the button stays and the page says so', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);
  await page.route('**/api/medications/5/renew', (route) => route.fulfill({ status: 502, json: { detail: 'bad gateway' } }));
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await card.getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  // The list read after the saves does not hold the card's token: it was not stored, said in the ordinary words.
  await expect(card.getByText(SAVE_FAILED)).toBeVisible();
  await expect(card.getByText(/^沒有收到回覆/)).toHaveCount(0);
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  await expect(page.getByText(/^已將 \d+ 種藥物加入我的藥物。/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^加入 \d+ 種藥物$/ })).toBeVisible();
  expect(state.medicationPosts).toHaveLength(2);
});

for (const paper of ['a dated', 'an undated'] as const) {
  test(`a renewal whose answer was lost after it was stored ends as saved (${paper} paper)`, async ({ page }) => {
    await seedSession(page);
    const dated = paper === 'a dated';
    const meta = dated ? { date_dispensed: isoDaysAgo(0) } : { date_dispensed: undefined };
    const inList = [gastroInList({}, dated ? {} : { date_dispensed: undefined })];
    await mockApi(page, dated ? receiptScan(isoDaysAgo(0)) : undatedScan(), inList);
    const renewCalls = await storeRenewals(page, inList, (route) => route.abort('failed'), meta);
    await scanPaper(page);

    const card = page.locator('#scan-card-1');
    await card.getByRole('checkbox', { name: RENEW_TICK }).check();
    await page.getByRole('button', { name: '加入 3 種藥物' }).click();
    // Its token is on its medicine now: it was stored, and counts as saved.
    await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
    await expect(card.getByText('已加入我的藥物')).toBeVisible();
    await expect(card.getByText(SAVE_FAILED)).toHaveCount(0);
    expect(renewCalls()).toBe(1);
  });
}

test('a renewal whose answer was lost and that was not stored fails in the ordinary words; the retry posts once', async ({ page }) => {
  await seedSession(page);
  const inList = [gastroInList({}, { date_dispensed: undefined })];
  await mockApi(page, undatedScan(), inList);
  await failFirstNewMedicine(page);   // a neighbour that keeps the save button on screen
  let renewCalls = 0;
  await page.route('**/api/medications/5/renew*', (route) => {
    renewCalls++;
    if (renewCalls === 1) return route.abort('failed');   // the connection dropped before the server stored it
    const body = route.request().postDataJSON();
    inList[0] = gastroInList({ pills_remaining: 21 }, { date_dispensed: undefined, scan_token: tokenOf(body) });
    return route.fulfill({ json: { id: 5, pills_remaining: 21, use_before: null } });
  });
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  const renew = card.getByRole('checkbox', { name: RENEW_TICK });
  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(card.getByText(SAVE_FAILED)).toBeVisible();
  await expect(renew).not.toBeChecked();
  await expect(card.getByText('現有顆數：6 + 15 → 21')).toBeVisible();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();

  // A second press for the neighbour's sake posts no renewal: the renewal's tick was cleared (ruling A.1).
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.locator('#scan-card-0').getByText('已加入我的藥物')).toBeVisible();
  expect(renewCalls).toBe(1);

  await renew.check();
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(renewCalls).toBe(2);
});

test('a renewal whose answer was lost says the outcome is unknown when the list cannot be read afterwards', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read <= 2 ? [gastroInList()] : 500));
  await page.route('**/api/medications/5/renew', (route) => route.abort('failed'));
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await card.getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(card.getByText(/^沒有收到回覆，不確定這次續藥有沒有加進去。/)).toBeVisible();
  await expect(card.getByRole('checkbox', { name: RENEW_TICK })).not.toBeChecked();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
});

test('a renewal stored with a lost answer, ticked again and refused as the same bag by its token, ends saved', async ({ page }) => {
  await seedSession(page);
  const undated = { date_dispensed: undefined };
  const inList = [gastroInList({}, undated)];
  await mockApi(page, undatedScan(), inList);
  const renewCalls = await storeRenewals(page, inList, (route, call) => (call === 1
    ? route.abort('failed')                                                  // stored, the answer lost
    : route.fulfill({ status: 409, json: { detail: 'same_bag' } })), undated); // its token is stored already
  // The read after the first press fails; the read before the second is a stale copy without the token.
  await listReads(page, (read) => (read === 3 ? 500 : read <= 4 ? [gastroInList({}, undated)] : inList));
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  const renew = card.getByRole('checkbox', { name: RENEW_TICK });
  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(card.getByText(/^沒有收到回覆/)).toBeVisible();

  await renew.check();
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  // The token comes first: this card stored it, so it is saved, not settled as the same bag.
  await expect(card.getByText('已加入我的藥物')).toBeVisible();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(card.getByText(RENEWED_BEFORE)).toHaveCount(0);
  expect(renewCalls()).toBe(2);
});

test('a new medicine stored while its answer and the list after the saves were lost is saved at the next press', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList);
  await storeNewMedicines(page, inList, (body) => (body.name === 'GASTRO F.C. TABLETS' ? 'lost' : 'ok'));
  await listReads(page, (read) => (read === 3 ? 500 : [...inList]));
  await scanPaper(page);

  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  const card = page.locator('#scan-card-1');
  await expect(card.getByText(SAVE_FAILED)).toBeVisible();
  expect(inList).toHaveLength(3);

  // The read before the next press holds the card's token on its medicine: it was stored, nothing is posted again.
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(card.getByText('已加入我的藥物')).toBeVisible();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(card.getByText(SAVE_FAILED)).toHaveCount(0);
  await expect(page.getByText(SOME_FAILED)).toHaveCount(0);
  await expect(card.getByText(SAVED_AS_SENT)).toHaveCount(0);   // not changed since it was sent: no note
  expect(inList).toHaveLength(3);
});

const SAVED_AS_SENT = '這個藥已經儲存了，內容是第一次送出時的樣子。您之後的修改沒有儲存；要修改請到「我的藥物」。';

test('a stored card the patient edited after its answer was lost shows what was sent, and says so', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList);
  await storeNewMedicines(page, inList, (body) => (body.name === 'GASTRO F.C. TABLETS' ? 'lost' : 'ok'));
  await listReads(page, (read) => (read === 3 ? 500 : [...inList]));
  await scanPaper(page);

  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  const card = page.locator('#scan-card-1');
  await expect(card.getByText(SAVE_FAILED)).toBeVisible();
  const bedtime = card.getByRole('checkbox', { name: '睡前' });
  await bedtime.check();                                    // an edit after the lost answer, never stored
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();

  await expect(card.getByText('已加入我的藥物')).toBeVisible();
  await expect(card.getByText(SAVED_AS_SENT)).toBeVisible();
  await expect(bedtime).not.toBeChecked();                  // the dose times first sent, as stored
  await expect(card.getByLabel('一天幾次')).toHaveValue('3');
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(inList).toHaveLength(3);                           // nothing posted a second time
});

test('a LINE line keeps its token when the list is opened again, also when an earlier line left the list', async ({ page }) => {
  await seedSession(page);
  const drafts = [{ ...openDraft(), id: 'abcdef12-3456-4789-8abc-def012345678' }];
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], drafts);
  // The address bar names the list in capitals; the server's answer gives its canonical id.
  const typed = drafts[0].id.toUpperCase();
  await page.route(`**/api/line-drafts/${typed}`, (route) => route.fulfill({ json: drafts[0] }));
  const posts: Record<string, unknown>[] = [];
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    posts.push(route.request().postDataJSON());
    return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });   // the list stays open
  });

  await page.goto(`/scan?line=${typed}`);
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  // A LINE press cut the list to its second line only: that line is now the first.
  const result = drafts[0].result as Record<string, unknown>;
  drafts[0] = { ...drafts[0], result: { ...result, medications: [(result.medications as unknown[])[1]] } };
  await page.goto(`/scan?line=${typed}`);
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();

  expect(posts).toHaveLength(4);
  const tokens = posts.map((body) => String(tokenOf(body)));
  for (const token of tokens) expect(token.startsWith(`${drafts[0].id}:`)).toBe(true);
  expect(new Set(tokens.slice(0, 3)).size).toBe(3);         // three different lines, three tokens
  expect(posts[3].name).toBe(posts[1].name);
  expect(tokens[3]).toBe(tokens[1]);                        // the same line, the same token
});

/** A LINE list whose two lines were read the same: GASTRO 5mg twice. */
function twinLines() {
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = [0, 1].map(() => medicine({ med_name: 'GASTRO F.C. TABLETS', dosage: '5mg' }));
  return { ...openDraft(), result: scan };
}

/** The patient corrects the second line's strength by hand (no longer printed twice) and ticks it. */
async function correctTwin(page: Page) {
  const second = page.locator('#scan-card-1');
  await second.getByLabel('劑量').fill('10mg');
  await second.getByRole('checkbox', { name: INCLUDE }).check();
}

test('two identical lines of a LINE list carry different tokens; the first has no suffix', async ({ page }) => {
  await seedSession(page);
  const draft = twinLines();
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [draft]);
  const posts: Record<string, unknown>[] = [];
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    posts.push(route.request().postDataJSON());
    return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });
  });
  await page.goto(`/scan?line=${draft.id}`);
  await correctTwin(page);
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();

  const [first, second] = posts.map((body) => String(tokenOf(body)));
  expect(first).toMatch(new RegExp(`^${draft.id}:[0-9a-f]{16}$`));
  expect(second).toBe(`${first}#2`);
});

test('the corrected twin whose create was lost and not stored is failed, not saved by its twin\'s token', async ({ page }) => {
  await seedSession(page);
  const draft = twinLines();
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList, [draft]);
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    const body = route.request().postDataJSON();
    if (body.dosage === '10mg') return route.abort('failed');   // no answer, and nothing stored
    inList.push({
      id: 100 + inList.length, name: body.name, is_active: true, dosage: body.dosage, dose_form: body.dose_form,
      units_per_dose: body.units_per_dose, pills_remaining: body.pills_remaining, use_before: body.use_before,
      schedule_time: JSON.stringify(body.schedule_time), prescription_meta: JSON.stringify(body.prescription_meta),
      created_at: new Date().toISOString(),
    });
    return route.fulfill({ json: { id: 100 + inList.length } });
  });
  await page.goto(`/scan?line=${draft.id}`);
  await correctTwin(page);
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();

  await expect(page.locator('#scan-card-0').getByText('已加入我的藥物')).toBeVisible();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  const second = page.locator('#scan-card-1');
  await expect(second.getByText(SAVE_FAILED)).toBeVisible();
  await expect(second.getByText('已加入我的藥物')).toHaveCount(0);
  expect(inList).toHaveLength(1);
});

test('a new medicine whose answer was lost on an undated paper ends as saved, not as a renewal to confirm', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, undatedScan(), inList);
  await storeNewMedicines(page, inList, (body) => (body.name === 'GASTRO F.C. TABLETS' ? 'lost' : 'ok'));
  await scanPaper(page);

  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  const card = page.locator('#scan-card-1');
  await expect(card.getByText('已加入我的藥物')).toBeVisible();
  await expect(card.getByRole('checkbox', { name: RENEW_TICK })).toHaveCount(0);
  await expect(card.getByText(SAVE_FAILED)).toHaveCount(0);
});

test('one name in two strengths, the second post refused: its card keeps the red text, no "all added"', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = [
    medicine({ med_name: 'GASTRO F.C. TABLETS', dosage: '5mg' }),
    medicine({ med_name: 'GASTRO F.C. TABLETS', dosage: '10mg', stock: 10, pill_count: 10 }),
  ];
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, scan, inList);
  await storeNewMedicines(page, inList, (body) => (body.dosage === '10mg' ? 'refuse' : 'ok'));
  await scanPaper(page);

  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect(page.locator('#scan-card-0').getByText('已加入我的藥物')).toBeVisible();
  // The medicine the first card stored has the paper's date, so the second card now reads as the same bag; it
  // was still not stored, and says so.
  await expect(page.locator('#scan-card-1').getByText(SAVE_FAILED)).toBeVisible();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  await expect(page.getByText(/^已將 \d+ 種藥物加入我的藥物。/)).toHaveCount(0);
});

test('a LINE list with a renewal left is not finished, and the green box says it waits; removing it finishes', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  await expect(page.getByText('還有 1 個藥可以續藥，等您勾選。')).toBeVisible();
  expect(state.lineSaved).toEqual([]);
  await page.getByRole('button', { name: '從這份清單移除第 2 個藥物' }).click();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
});

test('a LINE list with a renewal left is finished once the renewal is ticked and saved', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect(page.getByText('還有 1 個藥可以續藥，等您勾選。')).toBeVisible();
  await page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(page.getByText(/^還有 \d+ 個藥可以續藥/)).toHaveCount(0);
});

test('a LINE list whose renewal answer was lost but whose token is found is finished', async ({ page }) => {
  await seedSession(page);
  const inList = [gastroInList()];
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), inList, [openDraft()]);
  await storeRenewals(page, inList, (route) => route.abort('failed'), { date_dispensed: isoDaysAgo(0) });
  await page.goto(`/scan?line=${openDraft().id}`);
  await page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
});

test('a check-first card that changes the dose times shows the limits the confirmation resets', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList({ min_interval_minutes: 360, max_daily_doses: 3 })]);
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await expect(card.getByText(/^續藥：這個藥已在您的清單中/)).toBeVisible();   // the same way: a plain renewal
  await expect(card.getByText(/^兩次服藥至少間隔幾小時：/)).toHaveCount(0);
  await card.getByRole('checkbox', { name: '睡前' }).check();
  await expect(card.getByText('兩次服藥至少間隔幾小時：6 → 依服用時間計算')).toBeVisible();
  await expect(card.getByText('每天最多吃幾次：3 → 依服用時間計算')).toBeVisible();
});

test('a medicine never refilled shows the day it was added', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);   // the supply route answers no record
  await scanPaper(page);
  const card = page.locator('#scan-card-1');
  await expect(card.getByText(`加入日期：${isoDaysAgo(20)}`)).toBeVisible();
  await expect(card.getByText(/^上次補藥/)).toHaveCount(0);
});

test('missing consent at the read before saving says so and posts nothing', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? [] : { status: 403, detail: 'consent_required' }));
  await scanPaper(page);

  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  // The app's consent watcher (App.tsx, watchConsentRequired) sees every 403 consent_required and puts its terms gate
  // in place of the page, so the gate is what says so; the page's own scan.errors.consent_required is under it.
  await expect(page.getByRole('heading', { name: '請閱讀更新後的條款' })).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('a ticked renewal whose medicine left the list is not posted as a new medicine', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? [gastroInList()] : []));   // archived elsewhere before the press
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await card.getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('您的藥物清單有變動，有些卡片已經更新並取消勾選。請再看一次，確認後再按一次。')).toBeVisible();
  await expect(card.getByRole('checkbox', { name: INCLUDE })).not.toBeChecked();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('one renewal per medicine in a press: a second card for the same medicine waits for the first', async ({ page }) => {
  await seedSession(page);
  // One name in two strengths on an undated paper, and one medicine of that name in the list.
  const scan = undatedScan();
  scan.medications = [
    medicine({ med_name: 'GASTRO F.C. TABLETS', dosage: '5mg' }),
    medicine({ med_name: 'GASTRO F.C. TABLETS', dosage: '10mg', stock: 10, pill_count: 10 }),
  ];
  const inList = [gastroInList({ dosage: '5mg' }, { date_dispensed: undefined })];
  await mockApi(page, scan, inList);
  let renewCalls = 0;
  await page.route('**/api/medications/5/renew?apply_way=true', (route) => {
    renewCalls++;
    inList[0] = gastroInList({ dosage: '5mg', pills_remaining: 21 }, { date_dispensed: undefined });
    return route.fulfill({ json: { id: 5, pills_remaining: 21, use_before: null } });
  });
  await scanPaper(page);

  const first = page.locator('#scan-card-0').getByRole('checkbox', { name: RENEW_TICK });
  const second = page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK });
  await first.check();
  await second.check();
  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect(page.getByText(/^有兩張卡片要續同一個藥，一次只能續一張。/)).toBeVisible();
  await expect(second).not.toBeChecked();
  await expect(first).toBeChecked();
  expect(renewCalls).toBe(0);

  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.getByText('已將 1 種藥物加入我的藥物。')).toBeVisible();
  expect(renewCalls).toBe(1);
  await expect(page.locator('#scan-card-1').getByText('現有顆數：21 + 10 → 31')).toBeVisible();
});

test('a renewal card past its own date says so and does not invite a tick', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = scan.medications.map((med, index) => (index === 1 ? { ...med, med_use_before: isoDaysAgo(3) } : med));
  await mockApi(page, scan, [gastroInList()]);
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await expect(card.getByText(/^藥品已過期：/)).toBeVisible();
  await expect(card.getByRole('checkbox', { name: RENEW_TICK })).toBeDisabled();
  await expect(card.getByText(/勾選「續藥」/)).toHaveCount(0);
  await expect(card.getByText('現有顆數：6 + 15 → 21')).toBeVisible();   // the figures stay
});

test('an expired login at the read before saving says so, not a connection problem', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? [] : 401));
  await scanPaper(page);

  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('請重新登入後再加入藥物。')).toBeVisible();
  await expect(page.getByText(/^無法讀取您的藥物清單/)).toHaveCount(0);
  expect(state.medicationPosts).toHaveLength(0);
});


test('a renewal whose figures changed before the press is unticked and nothing is posted', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  // Between the tick and the press the medicine's stock changed (a dose taken, a refill typed elsewhere).
  await listReads(page, (read) => [gastroInList(read === 1 ? {} : { pills_remaining: 10 })]);
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  const renew = card.getByRole('checkbox', { name: RENEW_TICK });
  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('您的藥物清單有變動，有些卡片已經更新並取消勾選。請再看一次，確認後再按一次。')).toBeVisible();
  await expect(renew).not.toBeChecked();
  await expect(card.getByText('現有顆數：10 + 15 → 25')).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);

  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.renewPosts).toHaveLength(1);
  expect(state.medicationPosts).toHaveLength(2);
});

test('a list that could not be read when the paper loaded: the read before saving makes the card a renewal', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? 500 : [gastroInList()]));
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await expect(card.getByRole('checkbox', { name: INCLUDE })).toBeChecked();   // nothing known yet: a new medicine
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('您的藥物清單有變動，有些卡片已經更新並取消勾選。請再看一次，確認後再按一次。')).toBeVisible();
  await expect(card.getByRole('checkbox', { name: RENEW_TICK })).not.toBeChecked();
  await expect(card.getByText(/^續藥：這個藥已在您的清單中/)).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('no list read before saving, no save: a ticked renewal stays ticked and nothing is posted', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? [gastroInList()] : 500));
  await scanPaper(page);

  const renew = page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK });
  await renew.check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText(/^無法讀取您的藥物清單，沒辦法確認這些藥是不是已經在清單中/)).toBeVisible();
  await expect(renew).toBeChecked();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('a list that can never be read saves nothing', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, () => 500);
  await scanPaper(page);

  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText(/^無法讀取您的藥物清單/)).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('a second load whose read fails keeps the list read before', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  const reads = await listReads(page, (read) => (read === 1 ? [gastroInList()] : 500));
  await page.goto('/scan');
  await page.getByRole('button', { name: '開啟', exact: true }).click();
  await expect(page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK })).toBeVisible();
  await page.getByLabel('藥物名稱').nth(0).fill('SOMETHING ELSE');
  // The same list opened again: its cards are made anew, and the list cannot be read this time.
  await page.getByRole('button', { name: '開啟', exact: true }).click();
  await expect.poll(reads).toBe(2);
  await expect(page.getByLabel('藥物名稱').nth(0)).toHaveValue('VITACOBAL CAPSULES 0');
  await expect(page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK })).toBeVisible();
  await expect(page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK })).not.toBeChecked();
});

test('after a renewal on the page, the same paper opened again shows the new refill day', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()], [openDraft()]);
  let supplyReads = 0;
  await page.route('**/api/medications/5/supply', (route) => {
    supplyReads++;
    return route.fulfill({ json: state.renewPosts.length > 0
      ? [supplyRow(3, `${isoDaysAgo(0)}T12:00:00+08:00`), supplyRow(2, `${isoDaysAgo(15)}T12:00:00+08:00`)]
      : [supplyRow(2, `${isoDaysAgo(15)}T12:00:00+08:00`)] });
  });
  await scanPaper(page);
  await expect(page.locator('#scan-card-1').getByText(`上次補藥：${isoDaysAgo(15)}`)).toBeVisible();
  await page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();

  const before = supplyReads;
  await page.getByRole('button', { name: '開啟', exact: true }).click();   // the LINE list of the same paper
  await expect(page.locator('#scan-card-1').getByText(`上次補藥：${isoDaysAgo(0)}`)).toBeVisible();
  expect(supplyReads).toBeGreaterThan(before);
});

test('a check-first card shows each value the confirmed renewal replaces, and none it keeps', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList({
    dose_form: 'liquid', dosage: '5mg',
    schedule_time: JSON.stringify({ ...SIX(['morning', 'noon', 'night']), weekdays: [1, 3, 5] }),
  })]);
  await scanPaper(page);

  const card = page.locator('#scan-card-1');
  await expect(card.getByText(/^續藥前請先檢查：/)).toBeVisible();
  await expect(card.getByText('劑型：液體 → 錠劑／膠囊')).toBeVisible();
  // The card's strength is empty, so the server keeps 5mg: no strength line.
  await expect(card.getByText(/^劑量：/)).toHaveCount(0);
  await expect(card.getByText('服藥的星期不變（只在指定的星期服用）。')).toBeVisible();
  await expect(card.getByText('這包藥的次數')).toHaveCount(0);   // a tablet card says pills
});

test('a renewal is posted once, also when a neighbour failed and the button is pressed again', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);
  let failOnce = true;
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST' && failOnce) {
      failOnce = false;
      return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });
    }
    return route.fallback();
  });
  await scanPaper(page);

  await page.locator('#scan-card-1').getByRole('checkbox', { name: RENEW_TICK }).check();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  await expect(page.getByText('已加入我的藥物')).toHaveCount(2);
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.renewPosts).toHaveLength(1);
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['OTOMYX OTIC DROPS.', 'VITACOBAL CAPSULES 0']);
});

test('a failed save is shown on its card in the page language and can be retried', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  let failOnce = true;
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST' && failOnce) {
      failOnce = false;
      return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });
    }
    return route.fallback();
  });
  await scanPaper(page);
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  await expect(page.getByText('database unavailable')).toHaveCount(0);   // the server's text stays in the console
  await expect(page.getByText('已加入我的藥物')).toHaveCount(2);
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts).toHaveLength(3);
});

test('a scanned course says when it ends, not that it expires, and an edit keeps what the scan read', async ({ page }) => {
  await seedSession(page);
  const end = isoDaysAgo(-3);
  const meta = { pharmacy: '安心藥局', course_end: end, days: 5 };
  await mockApi(page, receiptScan(isoDaysAgo(0)), [{
    id: 5, name: 'GASTRO F.C. TABLETS', is_active: true, use_before: end, total_pills: 15, pills_remaining: 15,
    dose_form: 'solid_oral', units_per_dose: 1,
    // asyncpg returns JSONB as text.
    schedule_time: JSON.stringify({ morning: true }), prescription_meta: JSON.stringify(meta),
  }]);
  const patches: Record<string, unknown>[] = [];
  await page.route('**/api/medications/5', async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback();
    patches.push(route.request().postDataJSON());
    return route.fulfill({ json: { id: 5 } });
  });
  await page.goto('/medications');
  await expect(page.getByText(`療程到 ${end} 結束`)).toBeVisible();
  await expect(page.getByText(/天後到期|過期/)).toHaveCount(0);
  await page.getByRole('button', { name: '編輯藥物: GASTRO F.C. TABLETS' }).first().click();
  await page.getByRole('button', { name: /^(Save|儲存)$/ }).click();
  await expect.poll(() => patches.length).toBe(1);
  expect(patches[0].prescription_meta).toEqual(meta);
});

function clock(iso: string) {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

const LINE_AT = new Date(Date.now() - 3600_000).toISOString();
const lineDraft = () => ({ id: '11111111-1111-4111-8111-111111111111', created_at: LINE_AT, result: receiptScan(isoDaysAgo(0)) });
const FROM_LINE = `來自 LINE：3 種藥，${clock(LINE_AT)}`;

test('a LINE list shows and opens into cards', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });   // a phone: the cards come below the camera box
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [lineDraft()]);
  await page.goto('/scan');
  await expect(page.getByText(FROM_LINE)).toBeVisible();
  await expect(page.getByLabel('藥物名稱')).toHaveCount(0);
  await page.getByRole('button', { name: '開啟', exact: true }).click();
  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
  await expect(page.getByAltText('處方照片')).toHaveCount(0);   // the photo is never kept: no preview
  // Opening scrolls the cards up to just below the sticky phone header, so the press visibly did something.
  const belowHeader = async () => {
    const header = await page.locator('header').first().boundingBox();
    const heading = await page.getByText('找到 3 種藥物').boundingBox();
    return heading!.y - (header!.y + header!.height);
  };
  await expect.poll(belowHeader).toBeLessThan(100);
  expect(await belowHeader()).toBeGreaterThanOrEqual(0);
  await expect(page.getByText('找到 3 種藥物')).toBeInViewport();
  await expect(page.locator('#scan-card-0')).toBeInViewport();
  if (process.env.SCAN_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.SCAN_SCREENSHOTS}/scan-line-open-phone.png` });
  }
});

for (const reducedMotion of ['no-preference', 'reduce'] as const) {
  test(`opening a LINE list scrolls ${reducedMotion === 'reduce' ? 'at once with reduced motion' : 'smoothly'}`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion });
    await page.addInitScript(() => {
      const scrolls: unknown[] = [];
      (window as unknown as { scrolls: unknown[] }).scrolls = scrolls;
      const original = Element.prototype.scrollIntoView;
      Element.prototype.scrollIntoView = function (options?: boolean | ScrollIntoViewOptions) {
        scrolls.push({ id: this.id, options });
        return original.call(this, options);
      };
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await seedSession(page);
    await mockApi(page, receiptScan(isoDaysAgo(0)), [], [lineDraft()]);
    await page.goto('/scan');
    await page.getByRole('button', { name: '開啟', exact: true }).click();
    await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
    await expect.poll(() => page.evaluate(() => (window as unknown as { scrolls: unknown[] }).scrolls)).toEqual([
      { id: 'scan-cards', options: { behavior: reducedMotion === 'reduce' ? 'auto' : 'smooth', block: 'start' } },
    ]);
  });
}

test('in English a LINE row with one medicine says "1 medicine"', async ({ page }) => {
  await seedSession(page);
  const one = { ...lineDraft(), result: { ...receiptScan(isoDaysAgo(0)), medications: [medicine({})] } };
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [one]);
  await page.goto('/scan');
  await expect(page.getByText(`來自 LINE：1 種藥，${clock(LINE_AT)}`)).toBeVisible();   // Chinese: unchanged
  // The app starts in Traditional Chinese (i18n.ts sets lng), so switch to English.
  await page.getByRole('button', { name: '中文' }).first().click();
  await expect(page.getByText(`From LINE: 1 medicine, ${clock(LINE_AT)}`)).toBeVisible();
});

test('saving every card marks the LINE list saved', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [lineDraft()]);
  await page.goto('/scan');
  await page.getByRole('button', { name: '開啟', exact: true }).click();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect.poll(() => state.lineSaved).toEqual([lineDraft().id]);
  await expect(page.getByText(FROM_LINE)).toHaveCount(0);
  expect(state.medicationPosts).toHaveLength(3);
});

test('a failed card keeps the LINE list', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [lineDraft()]);
  let failOnce = true;
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST' && failOnce) {
      failOnce = false;
      return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });
    }
    return route.fallback();
  });
  await page.goto('/scan');
  await page.getByRole('button', { name: '開啟', exact: true }).click();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  expect(state.lineSaved).toEqual([]);
  await expect(page.getByText(FROM_LINE)).toBeVisible();
  // Retrying the failed card finishes the list.
  await page.getByRole('button', { name: '加入 1 種藥物' }).click();
  await expect.poll(() => state.lineSaved).toEqual([lineDraft().id]);
});

// ── One LINE photo is one session: the dashboard announces it, the Scan page edits, saves or discards it ──

const openDraft = () => ({ ...lineDraft(), expires_at: new Date(Date.now() + (5 * 60 + 30) * 60_000).toISOString() });

test('the dashboard announces a waiting LINE list and opens it on the Scan page', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto('/dashboard');
  const popup = page.getByRole('dialog');
  await expect(popup.getByText('LINE 的清單：3 種藥等您檢查')).toBeVisible();
  await expect(popup.getByRole('button', { name: '現在檢查' })).toBeFocused();
  await expect(popup.getByText(/清單還會保留 5 小時 (29|30) 分鐘。/)).toBeVisible();
  const box = await popup.boundingBox();
  expect(box!.width).toBeLessThanOrEqual(384);   // smaller than the page, not a full screen
  if (process.env.SCAN_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.SCAN_SCREENSHOTS}/line-popup-phone.png` });
  }
  await popup.getByRole('button', { name: '現在檢查' }).click();
  await expect(page).toHaveURL(/\/scan$/);   // the list id leaves the address once it is open
  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
  await expect(page.getByText(/這份 LINE 清單還會保留 5 小時 (29|30) 分鐘。/)).toBeVisible();
});

test('Later hides the pop-up for this browser session; no list, no pop-up', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto('/dashboard');
  await page.getByRole('dialog').getByRole('button', { name: '稍後' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const listed = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/line-drafts');
  await page.reload();
  await listed;
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.goto('/scan');   // it still waits on the Scan page
  await expect(page.getByText(FROM_LINE)).toBeVisible();
});

test('without a waiting LINE list the dashboard shows no pop-up', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  const listed = page.waitForResponse((res) => new URL(res.url()).pathname === '/api/line-drafts');
  await page.goto('/dashboard');
  await listed;
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('a LINE list can lose a medicine and gain one before it is saved', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);   // LINE's Change items button opens this address
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
  await page.getByRole('button', { name: '從這份清單移除第 2 個藥物' }).click();
  await expect(page.getByLabel('藥物名稱')).toHaveCount(2);
  await expect(page.getByLabel('藥物名稱').nth(1)).toHaveValue('OTOMYX OTIC DROPS.');

  await page.getByRole('button', { name: '新增一種藥' }).click();
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
  await expect(page.getByLabel('藥物名稱').nth(2)).toHaveValue('');
  // An empty card cannot be saved: nothing is posted and the list stays open.
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  await page.getByRole('button', { name: '從這份清單移除第 3 個藥物' }).click();

  await page.getByRole('button', { name: '加入 2 種藥物' }).click();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['VITACOBAL CAPSULES 0', 'OTOMYX OTIC DROPS.']);
  await expect(page.getByRole('button', { name: '全部刪除' })).toHaveCount(0);   // the session is over
});

test('Discard all asks first, then ends the session and saves nothing', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);

  await page.getByRole('button', { name: '全部刪除' }).click();
  await expect(page.getByText('要刪除這份 LINE 清單嗎？清單裡還沒儲存的藥不會加入，您現有的藥物不受影響。')).toBeVisible();
  await expect(page.getByRole('button', { name: '保留清單' })).toBeFocused();
  if (process.env.SCAN_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.SCAN_SCREENSHOTS}/scan-line-discard-phone.png`, fullPage: true });
  }
  await page.getByRole('button', { name: '保留清單' }).click();
  expect(state.lineDiscarded).toEqual([]);
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);

  await page.getByRole('button', { name: '全部刪除' }).click();
  await page.getByRole('button', { name: '是，刪除' }).click();
  await expect.poll(() => state.lineDiscarded).toEqual([openDraft().id]);
  await expect(page.getByLabel('藥物名稱')).toHaveCount(0);
  await expect(page.getByText(FROM_LINE)).toHaveCount(0);
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.lineSaved).toEqual([]);
});

test('a fresh camera scan has no Remove, Add a medicine or Discard all', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await scanPaper(page);
  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
  await expect(page.getByRole('button', { name: /從這份清單移除/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '新增一種藥' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '全部刪除' })).toHaveCount(0);
});

test('Escape puts the pop-up off like Later', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto('/dashboard');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('a list asked for by the LINE link is offered on the dashboard even after Later', async ({ page }) => {
  // The browser was not logged in: /scan?line=<id> went to the login page and then to the dashboard.
  await seedSession(page);
  await page.addInitScript((id) => {
    sessionStorage.setItem('medcare.lineDraftLater', JSON.stringify([id]));
    sessionStorage.setItem('medcare.lineDraftWanted', id);
  }, openDraft().id);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto('/dashboard');
  await page.getByRole('dialog').getByRole('button', { name: '現在檢查' }).click();
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
  expect(await page.evaluate(() => sessionStorage.getItem('medcare.lineDraftWanted'))).toBeNull();
});

test('a link to a LINE list that is already over says so', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));   // no list waits any more
  await page.goto('/scan?line=11111111-1111-4111-8111-111111111111');
  await expect(page.getByRole('alert')).toHaveText('這張 LINE 照片已無法開啟，可能已過期、已加入或已刪除。');
  await expect(page.getByLabel('藥物名稱')).toHaveCount(0);
});

test('Discard all on a list that ended on LINE meanwhile closes it and says so', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
  state.lineSaved.push(openDraft().id);   // Save all was pressed on LINE meanwhile
  await page.getByRole('button', { name: '全部刪除' }).click();
  await page.getByRole('button', { name: '是，刪除' }).click();
  await expect(page.getByRole('alert')).toHaveText('這張 LINE 照片已無法開啟，可能已過期、已加入或已刪除。');
  await expect(page.getByLabel('藥物名稱')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '全部刪除' })).toHaveCount(0);
});

test('removing the card that failed to save ends the LINE session', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  let failOnce = true;
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST' && failOnce) {
      failOnce = false;
      return route.fulfill({ status: 400, json: { detail: 'database unavailable' } });
    }
    return route.fallback();
  });
  await page.goto(`/scan?line=${openDraft().id}`);
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  expect(state.lineSaved).toEqual([]);
  await page.getByRole('button', { name: '從這份清單移除第 1 個藥物' }).click();   // the failed one
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  expect(state.medicationPosts).toHaveLength(2);
});

test('the discard question is closed by a save and cannot be confirmed while saving', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await page.getByRole('button', { name: '全部刪除' }).click();
  await expect(page.getByRole('button', { name: '是，刪除' })).toBeVisible();
  await page.getByRole('button', { name: '加入 3 種藥物' }).click();
  await expect(page.getByRole('button', { name: '是，刪除' })).toHaveCount(0);
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  expect(state.lineDiscarded).toEqual([]);
});

test('an added medicine does not inherit a past use-before date from the photo', async ({ page }) => {
  await seedSession(page);
  const old = { ...openDraft(), result: { ...receiptScan(isoDaysAgo(0)), use_before: isoDaysAgo(30) } };
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [old]);
  await page.goto(`/scan?line=${old.id}`);
  await expect(page.getByLabel('藥物名稱')).toHaveCount(3);
  await page.getByRole('button', { name: '新增一種藥' }).click();
  await expect(page.getByLabel('藥物名稱')).toHaveCount(4);
  await expect(page.getByText('最後服藥日已經過了。請修改或清除日期後再加入。')).toHaveCount(0);
});
