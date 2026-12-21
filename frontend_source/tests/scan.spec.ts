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

/** The phone asks "allow the camera?" first: each opening waits for `answer`. `cameras` says how many are still on. */
async function askedCamera(page: Page) {
  await page.addInitScript(() => {
    const now = navigator.mediaDevices.getUserMedia;
    const held = window as unknown as { answers: ((allow: boolean) => void)[]; streams: MediaStream[] };
    held.answers = [];
    held.streams = [];
    navigator.mediaDevices.getUserMedia = async (wish) => {
      if (!await new Promise<boolean>((resolve) => { held.answers.push(resolve); })) throw new DOMException('no', 'NotAllowedError');
      const stream = await now.call(navigator.mediaDevices, wish);
      held.streams.push(stream);
      return stream;
    };
  });
  return {
    answer: (allow: boolean) => page.evaluate((yes) => (window as unknown as { answers: ((allow: boolean) => void)[] }).answers.shift()!(yes), allow),
    cameras: () => page.evaluate(() => (window as unknown as { streams: MediaStream[] }).streams
      .map((stream) => (stream.getTracks().some((track) => track.readyState === 'live') ? 'on' : 'off'))),
  };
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
  await page.getByRole('button', { name: /^(打開相機|Open camera)$/ }).click();
  await expect(page.getByText(/把整個藥袋放進框裡|Fit the whole bag/)).toBeVisible();
  await page.getByRole('button', { name: /^(拍照|Take the picture)$/ }).click();   // off until the camera shows a picture
  await page.getByRole('button', { name: /^(清楚，開始讀|Yes, read it)$/ }).click();
}

function isoDaysAgo(days: number) {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

/** A day in the page's words: 12月23日（星期三）. */
const day = (iso: string) => {
  const date = new Date(`${iso}T00:00:00`);
  return `${date.getMonth() + 1}月${date.getDate()}日（星期${'日一二三四五六'[date.getDay()]}）`;
};

// ── Going through the page as a patient does: step 2 shows one medicine at a time, step 3 the whole list ──

/** Medicine number `index` + 1: its own page in step 2, its line in step 3. */
const card = (page: Page, index: number) => page.locator(`#scan-card-${index}`);
const onCheck = (page: Page) => page.locator('section[id^="scan-card-"]');
const question = (page: Page) => page.locator('[aria-labelledby="scan-question"]');
const SAVE_HEADING = /^(都看過了，要儲存嗎？|都看過了，沒有要儲存的藥|有些藥沒有存好|還沒收到回覆|存好了)$/;

/** Every answer that puts a medicine on the list to save: a card without one of these cannot be ticked. */
const YES = /^(一樣，加入這個藥|對，加入這個藥|要，續藥)$/;
const RENEW = '要，續藥';
const NO = /^(不要加入這個藥|先不要續藥)$/;
const UNDERSTOOD = /^知道了/;

/** What these made-up papers do not say, answered as a patient would. */
const ANSWERS: Record<string, string> = {
  '飯前還是飯後？': '沒有寫，或不知道',
  '每次吃幾顆？': '1 顆',
  '這個藥是從今天開始用嗎？': '對，今天開始',
  '這個藥要用幾天？': '一直用，沒有最後一天',
};

/** Answers the questions about the medicine on screen, until the page asks whether to add it or says why it cannot be. */
async function answerAll(page: Page) {
  const ready = onCheck(page).getByRole('button', { name: YES }).or(onCheck(page).getByRole('button', { name: UNDERSTOOD }));
  for (;;) {
    await expect(ready.or(question(page)).first()).toBeVisible();
    if (await question(page).count() === 0) return;
    const asked = (await question(page).getByRole('heading').textContent()) ?? '';
    const answer = ANSWERS[asked];
    expect(answer, `no answer for "${asked}"`).toBeTruthy();
    await question(page).getByRole('button', { name: answer, exact: true }).click();
    await expect(question(page).getByRole('heading', { name: asked, exact: true })).toHaveCount(0);
  }
}

/** Goes on from the medicine on screen: adds each new one (but `leaveOut`), renews only those in `renew`, reads why the
 *  others cannot be added, and stops at medicine `until`, or at the list before saving. */
async function checkAll(page: Page, { until, renew = [], leaveOut = [] }: { until?: number; renew?: number[]; leaveOut?: number[] } = {}) {
  for (;;) {
    await expect(onCheck(page).or(page.getByRole('heading', { name: SAVE_HEADING })).first()).toBeVisible();
    if (await onCheck(page).count() === 0) return;
    const index = Number((await onCheck(page).getAttribute('id'))?.split('-').pop());
    if (index === until) return;
    await answerAll(page);
    const yes = onCheck(page).getByRole('button', { name: YES });
    const isRenewal = (await onCheck(page).getByRole('button', { name: RENEW }).count()) > 0;
    const title = await page.locator('#scan-title').textContent();
    if (await yes.count() === 0) await onCheck(page).getByRole('button', { name: UNDERSTOOD }).click();
    else if (isRenewal ? renew.includes(index) : !leaveOut.includes(index)) await yes.click();
    else await onCheck(page).getByRole('button', { name: NO }).click();
    await expect(page.locator('#scan-title')).not.toHaveText(title ?? '');
  }
}

/** From the list before saving: opens a medicine again. */
async function open(page: Page, index: number) {
  await card(page, index).getByRole('button').click();
  await expect(onCheck(page)).toHaveAttribute('id', `scan-card-${index}`);
}

/** Ticks the renewal of a medicine opened again from the list, and comes back to it. */
async function renewAgain(page: Page, index: number) {
  await open(page, index);
  await answerAll(page);
  await onCheck(page).getByRole('button', { name: RENEW }).click();
  await expect(page.getByRole('heading', { name: SAVE_HEADING })).toBeVisible();
}

/** Opens one line of the medicine on screen to correct it ('改好了' closes it). */
async function change(page: Page, line: RegExp) {
  if (await page.getByRole('heading', { name: '哪裡不一樣？' }).count() === 0) {
    await answerAll(page);
    await onCheck(page).getByRole('button', { name: /^(不一樣，我要改|讀錯了，我要改|還要再改)$/ }).click();
  }
  await onCheck(page).getByRole('button', { name: line }).click();
}
const changed = (page: Page) => onCheck(page).getByRole('button', { name: '改好了' }).click();

const saveButton = (page: Page, count: number) => page.getByRole('button', { name: `儲存 ${count} 種藥`, exact: true });

/** What the list says about a medicine. Ticked: 會加入 or 會續藥. Not ticked: the others. */
const LEFT_OUT = '不加入';
const ADDED = '會加入';
const RENEWED = '會續藥';
const WAITS = '可以續藥，等您決定';

test('every medicine on the paper is a card, and each kept one is saved', async ({ page }) => {
  await seedSession(page);
  const today = isoDaysAgo(0);
  const state = await mockApi(page, receiptScan(today));
  await scanPaper(page);

  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();
  await expect(card(page, 0).getByRole('heading', { name: 'VITACOBAL CAPSULES 0', exact: true })).toBeVisible();
  await expect(card(page, 0).getByText('一天 3 次')).toBeVisible();
  await expect(card(page, 0).getByText('早上 08:00、中午 12:00、晚上 20:00')).toBeVisible();
  await expect(card(page, 0).getByText('藥袋上只寫一天幾次，時間是先幫您排的，可以改。')).toBeVisible();
  await expect(page.getByText('小慈無法自行記錄此藥物，將請家人協助確認。')).toHaveCount(0);
  await expect(page.getByText('◎請按時服藥!!')).toHaveCount(1);     // the paper's note, once

  if (process.env.SCAN_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.SCAN_SCREENSHOTS}/scan-cards.png`, fullPage: true });
  }

  // The user fixes a misread name, adds a bedtime dose to the second one and leaves the drops out.
  await change(page, /^藥物名稱/);
  await page.getByLabel('藥物名稱').fill('VITACOBAL CAPSULES 0.5MG');
  await changed(page);
  await checkAll(page, { until: 1 });
  await expect(page.getByText('◎請按時服藥!!')).toHaveCount(0);     // said with the first medicine, not with each
  await change(page, /^服用時間/);
  await expect(page.getByLabel('一天幾次')).toHaveValue('3');
  await page.getByRole('checkbox', { name: '睡前' }).check();
  await expect(page.getByLabel('一天幾次')).toHaveValue('4');
  await changed(page);
  await checkAll(page, { until: 2 });
  await expect(card(page, 2).getByRole('heading', { name: 'OTOMYX OTIC DROPS.', exact: true })).toBeVisible();
  // The ear drops are not a tablet: the robot never records them by itself.
  await expect(page.getByText('小慈無法自行記錄此藥物，將請家人協助確認。')).toHaveCount(1);
  await change(page, /^每次用量/);
  await expect(page.getByLabel('劑型')).toHaveValue('other');
  await changed(page);
  await checkAll(page, { leaveOut: [2] });
  await expect(card(page, 2).getByText(LEFT_OUT, { exact: true })).toBeVisible();
  await expect(page.getByText('◎請按時服藥!!')).toHaveCount(1);
  await page.getByText('藥袋上的其他資料').click();
  await expect(page.getByText('藥局', { exact: true })).toBeVisible();
  await expect(page.getByText('安心藥局')).toBeVisible();
  await saveButton(page, 2).click();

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

// ── Checking is easier than skipping it, and what was not read is asked ──

test('nothing can be saved before every medicine was looked at, and a double tap never answers for the next one', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await scanPaper(page);
  await answerAll(page);
  await expect(page.getByRole('button', { name: /^儲存/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '回到清單' })).toHaveCount(0);
  const yes = onCheck(page).getByRole('button', { name: YES });
  await expect(yes).toBeEnabled();
  // Two taps at once: the second falls on the next medicine's button, which is not awake yet.
  await yes.evaluate((button: HTMLButtonElement) => button.click());
  await expect(page.getByRole('heading', { name: '第 2 種，共 3 種' })).toBeVisible();
  await page.evaluate(() => {
    const next = [...document.querySelectorAll('section button')].find((b) => b.textContent === '一樣，加入這個藥') as HTMLButtonElement | undefined;
    next?.click();
  });
  await expect(page.getByRole('heading', { name: '第 2 種，共 3 種' })).toBeVisible();
  await checkAll(page);
  await expect(page.getByRole('heading', { name: '都看過了，要儲存嗎？' })).toBeVisible();
  await expect(saveButton(page, 3)).toBeEnabled();
  expect(state.medicationPosts).toHaveLength(0);
});

test('what the photo did not give is asked, never shown as if it had been read', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan('N/A');
  scan.visit_date = 'N/A';
  scan.medications = [
    medicine({ med_name: 'N/A', units_per_dose: null, stock: null, pill_count: null, schedule_time: SIX([]), schedule_source: 'none', times_per_day: null }),
    medicine({ med_name: 'GASTRO F.C. TABLETS', days: null }),
  ];
  const state = await mockApi(page, scan);
  await scanPaper(page);

  // The name, then the times, the amount (one tablet is only the page's guess), meals, the first day and the tablets.
  const first = card(page, 0);
  await expect(first.getByText('沒有讀到藥名')).toBeVisible();
  await expect(first.getByText('1 顆', { exact: true })).toHaveCount(0);
  await expect(question(page)).toContainText('這個藥叫什麼名字？');
  await question(page).getByRole('button', { name: '好了' }).click();
  await expect(question(page).getByRole('alert')).toHaveText('請輸入藥名。');
  await question(page).getByLabel('藥物名稱').fill('VITACOBAL');
  await question(page).getByRole('button', { name: '好了' }).click();
  await expect(question(page)).toContainText('什麼時候吃？');
  await question(page).getByRole('checkbox', { name: '早上' }).check();
  await question(page).getByRole('checkbox', { name: '晚上' }).check();   // the question stays until it is closed
  await question(page).getByRole('button', { name: '好了' }).click();
  await expect(question(page)).toContainText('每次吃幾顆？');
  await question(page).getByRole('button', { name: '2 顆' }).click();
  await expect(first.getByText('2 顆', { exact: true })).toBeVisible();
  await expect(question(page)).toContainText('飯前還是飯後？');
  await question(page).getByRole('button', { name: '飯後' }).click();
  await expect(first.getByRole('definition').filter({ hasText: '先從今天算起' })).toContainText(day(isoDaysAgo(-4)));   // a guess, and it says so
  await expect(question(page)).toContainText('這個藥是從今天開始用嗎？');
  await question(page).getByRole('button', { name: '對，今天開始' }).click();
  await expect(first.getByText(/先從今天算起/)).toHaveCount(0);
  await expect(first.getByRole('definition').filter({ hasText: day(isoDaysAgo(-4)) })).toBeVisible();
  await expect(question(page)).toContainText('這包藥有幾顆？');
  await question(page).getByLabel('這包藥的顆數').fill('1');                              // less than one dose of two
  await question(page).getByRole('button', { name: '好了' }).click();
  await expect(question(page).getByRole('alert')).toBeVisible();
  await question(page).getByLabel('這包藥的顆數').fill('20');
  await question(page).getByRole('button', { name: '好了' }).click();
  await onCheck(page).getByRole('button', { name: YES }).click();

  // The second one gives no days, so there is no first day to ask about.
  await expect(question(page)).toContainText('飯前還是飯後？');
  await question(page).getByRole('button', { name: '沒有寫，或不知道' }).click();
  await expect(question(page)).toContainText('這個藥要用幾天？');
  await question(page).getByRole('button', { name: '一直用，沒有最後一天' }).click();
  await expect(card(page, 1).getByText('沒有最後服藥日：提醒會持續到您停用這個藥物。')).toBeVisible();
  await onCheck(page).getByRole('button', { name: YES }).click();
  await saveButton(page, 2).click();
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts[0]).toMatchObject({
    name: 'VITACOBAL', units_per_dose: 2, pills_remaining: 20, use_before: isoDaysAgo(-4),
    schedule_time: { morning: true, noon: false, night: true, bedtime: false, before_meals: false, after_meals: true },
  });
  expect(state.medicationPosts[1]).toMatchObject({ name: 'GASTRO F.C. TABLETS', use_before: null });
});

// ── What is shown is what is sent (review of 20 Dec) ──

/** One line of the check page, by its name: 每次用量, 服用時間, ... */
const fact = (page: Page, name: string) => onCheck(page).locator('dl > div').filter({ has: page.getByRole('term').filter({ hasText: name }) }).getByRole('definition');

const SLOT_WORDS = { morning: '早上 08:00', noon: '中午 12:00', night: '晚上 20:00', bedtime: '睡前 22:00' } as const;
/** The dose times a post carries, in the page's words. */
const timesIn = (body: Record<string, unknown>) => {
  const schedule = body.schedule_time as Record<string, boolean>;
  return Object.entries(SLOT_WORDS).filter(([slot]) => schedule[slot]).map(([, word]) => word).join('、');
};

test('after every field was edited, the check, the list and the post say the same; the words of the photo stand apart', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  // A syrup whose name and strength were read as 25mg, "1 unit" each time.
  scan.medications = [medicine({
    med_name: 'COUGHREL 25mg SYRUP', dosage: '25mg', amount_each_intake: '1 unit', units_per_dose: 1, dose_form: 'liquid', stock: 10,
    schedule_time: SIX(['morning', 'noon', 'night', 'after_meals']),
  })];
  const state = await mockApi(page, scan);
  await scanPaper(page);

  await change(page, /^藥物名稱/);
  await page.getByLabel('藥物名稱').fill('COUGHREL 25mg SYRUP B');
  await page.getByLabel('劑量').fill('5mg');                       // part of "25mg", and another strength
  await change(page, /^每次用量/);
  await page.getByLabel('每次用量（顆／單位）').fill('2');
  await page.getByLabel('劑型').selectOption('other');
  await change(page, /^服用時間/);
  await page.getByRole('checkbox', { name: '中午' }).uncheck();
  await page.getByRole('checkbox', { name: '睡前' }).check();
  await change(page, /^飯前飯後/);
  await page.getByRole('radio', { name: '飯前' }).check();        // one choice: it takes the place of 飯後
  await change(page, /^用到哪天/);
  await page.getByLabel('天數').fill('10');
  await page.getByLabel('最後服藥日').fill(isoDaysAgo(-20));
  await change(page, /^這包藥量/);
  await page.getByLabel('現有次數').fill('12.5');
  await changed(page);

  const name = await onCheck(page).getByRole('heading').first().innerText();
  const card0 = await onCheck(page).innerText();
  const shown: Record<string, string> = {};
  for (const line of ['每次用量', '服用時間', '飯前飯後', '用到哪天', '這包藥量']) shown[line] = (await fact(page, line).innerText()).replace(/\u00a0/g, ' ');
  await checkAll(page);
  const row = (await card(page, 0).innerText()).replace(/\u00a0/g, ' ');
  await saveButton(page, 1).click();
  await expect(page.getByText('已將 1 種藥物加入我的藥物。')).toBeVisible();

  const sent = state.medicationPosts[0];
  expect(sent).toMatchObject({
    name: 'COUGHREL 25mg SYRUP B', dosage: '5mg', units_per_dose: 2, dose_form: 'other', pills_remaining: 12.5, use_before: isoDaysAgo(-20),
    schedule_time: { morning: true, noon: false, night: true, bedtime: true, before_meals: true, after_meals: false },
  });
  expect.soft(name).toBe(sent.name);
  expect.soft(card0).toContain(`劑量：${sent.dosage}`);                 // never hidden behind the name's "25mg"
  expect.soft(shown['每次用量']).toContain(`${sent.units_per_dose} 單位`);
  expect.soft(shown['每次用量']).toContain('劑型：其他');
  expect.soft(shown['服用時間']).toContain('一天 3 次');
  expect.soft(shown['服用時間']).toContain(timesIn(sent));
  expect.soft(shown['飯前飯後']).toBe('飯前');
  expect.soft(shown['用到哪天']).toContain(day(String(sent.use_before)));
  expect.soft(shown['這包藥量']).toBe(`${sent.pills_remaining} 次`);
  // What was read stands only in its own box.
  expect.soft(card0.split('1 unit')).toHaveLength(2);
  expect.soft(card0).toMatch(/照片上讀到的字\s*15 錠，一天3次，1 unit，5 天/);
  for (const words of [sent.name, `劑量 ${sent.dosage}`, `每次 ${sent.units_per_dose} 單位`, `${timesIn(sent)}、飯前`, `用到 ${day(String(sent.use_before))}`]) {
    expect.soft(row).toContain(String(words));
  }
  expect.soft(row).not.toContain('1 unit');
});

test('a "check first" renewal without dose times on the paper keeps the stored ones, and says so', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = [medicine({ med_name: 'GASTRO F.C. TABLETS', schedule_time: SIX([]), schedule_source: 'none', times_per_day: null, frequency_text: 'N/A', instructions: 'N/A' })];
  const state = await mockApi(page, scan, [gastroInList({ schedule_time: JSON.stringify(SIX(['morning', 'noon', 'night', 'after_meals'])) })]);
  await scanPaper(page);

  // The stored times and meal marks stay: nothing to ask about meals, and no meal mark of the card's is shown.
  await expect(fact(page, '服用時間')).toHaveText('和原來的時間一樣');
  await expect(question(page)).toHaveCount(0);
  await expect(onCheck(page).getByRole('term').filter({ hasText: '飯前飯後' })).toHaveCount(0);
  await checkAll(page, { renew: [0] });
  await expect(card(page, 0)).toContainText('和原來的時間一樣');
  await expect(page.getByText('到了時間會提醒您。')).toBeVisible();   // the stored times remind
  await saveButton(page, 1).click();
  await expect(page.getByText('已將 1 種藥物加入我的藥物。')).toBeVisible();
  expect(state.renewPosts[0].body.schedule_time).toBeNull();
});

test('an answer about one medicine never answers for another', async ({ page }) => {
  await seedSession(page);
  const scan = { ...receiptScan('N/A'), visit_date: 'N/A' };      // no date was read either
  scan.medications = [medicine({}), medicine({ med_name: 'GASTRO F.C. TABLETS' })];
  await mockApi(page, scan);
  await scanPaper(page);

  for (const index of [0, 1]) {
    await expect(onCheck(page)).toHaveAttribute('id', `scan-card-${index}`);
    await expect(fact(page, '飯前飯後')).toHaveText('沒有讀到');
    await expect(question(page)).toContainText('飯前還是飯後？');
    await question(page).getByRole('button', { name: '沒有寫，或不知道' }).click();
    await expect(fact(page, '用到哪天')).toContainText('先從今天算起');
    await expect(question(page)).toContainText('這個藥是從今天開始用嗎？');
    await question(page).getByRole('button', { name: '對，今天開始' }).click();
    await onCheck(page).getByRole('button', { name: YES }).click();
  }
  await expect(page.getByRole('heading', { name: SAVE_HEADING })).toBeVisible();
});

for (const [what, times, words] of [
  ['with dose times', [['morning']], '到了時間會提醒您。'],
  ['taken only when needed', [[]], '沒有設定時間，所以不會提醒您。'],
  ['of both kinds', [['morning'], []], '有設定時間的藥會提醒您，沒有設定時間的不會。'],
] as const) {
  test(`reminders are promised only where there are dose times: medicines ${what}`, async ({ page }) => {
    await seedSession(page);
    const scan = receiptScan(isoDaysAgo(0));
    scan.medications = times.map((slots, index) => medicine({
      med_name: `PAINAWAY ${index}`, schedule_time: SIX([...slots, 'after_meals']), as_needed: slots.length === 0, warning: 'N/A',
      times_per_day: slots.length || 4, schedule_source: slots.length ? 'text' : 'none',
    }));
    const state = await mockApi(page, scan);
    await scanPaper(page);
    await checkAll(page);
    const list = page.locator('main');
    await expect(list.getByText(words)).toBeVisible();
    await expect(list.getByText(/提醒/)).toHaveCount(1);
    await saveButton(page, times.length).click();
    await expect(page.getByText(`已將 ${times.length} 種藥物加入我的藥物。`)).toBeVisible();
    await expect(list.getByText(words)).toBeVisible();
    await expect(list.getByText(/提醒/)).toHaveCount(1);
    expect(state.medicationPosts).toHaveLength(times.length);
  });
}

test('the phone\'s back button goes one step back inside the page, loses no answer, and leaves only from step 1', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/medications');
  await scanPaper(page);
  await change(page, /^藥物名稱/);
  await page.getByLabel('劑量').fill('10mg');
  await changed(page);
  await checkAll(page, { leaveOut: [1] });

  await page.goBack();                                            // from the list: the medicine before it, and so on
  await expect(page.getByRole('heading', { name: '第 3 種，共 3 種' })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('heading', { name: '第 2 種，共 3 種' })).toBeVisible();
  await expect(card(page, 1).getByText('您選了：不加入')).toBeVisible();
  await page.goBack();
  await expect(card(page, 0).getByText('劑量：10mg')).toBeVisible();
  await expect(card(page, 0).getByText('您選了：加入')).toBeVisible();
  await page.goBack();                                            // step 1, with the way back to the answers
  await expect(page).toHaveURL(/\/scan$/);
  await expect(page.getByText('您剛才選的都還在。')).toBeVisible();
  await page.getByRole('button', { name: '回去檢查' }).click();
  await expect(page.getByRole('heading', { name: SAVE_HEADING })).toBeVisible();
  await expect(card(page, 0).getByText(ADDED)).toBeVisible();
  await expect(card(page, 1).getByText(LEFT_OUT, { exact: true })).toBeVisible();
  await expect(saveButton(page, 2)).toBeEnabled();

  // The page's own way back is the same step, not one more: no press of the back button does nothing.
  await open(page, 1);
  await page.getByRole('button', { name: '回到清單' }).click();
  await expect(page.getByRole('heading', { name: SAVE_HEADING })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('button', { name: '回去檢查' })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/medications$/);
});

test('after "take a new photo" the back button leaves the page at once, and an answer that comes later does not pull it back', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/medications');
  await scanPaper(page);
  await checkAll(page, { until: 2 });
  await page.getByText('其他選項').click();
  await page.getByRole('button', { name: '重新拍一張' }).click();
  await page.getByRole('button', { name: '不拍了' }).click();
  await page.goBack();
  await expect(page).toHaveURL(/\/medications$/);

  // Left while a photo is being read: the answer comes to nobody.
  let answer = () => {};
  await page.route('**/api/ocr/parse', async (route) => {
    await new Promise<void>((resolve) => { answer = resolve; });
    return route.fulfill({ json: receiptScan(isoDaysAgo(0)) }).catch(() => undefined);
  });
  await scanPaper(page);
  await expect(page.getByText('正在讀照片上的字…')).toBeVisible();
  await page.getByRole('link', { name: '回首頁' }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  answer();
  await page.waitForTimeout(800);
  await expect(page).toHaveURL(/\/dashboard$/);
});

test('back to a paper that is no longer open shows step 1, never an empty step: after "my medicines" and after a reload', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  const camera = page.getByRole('button', { name: '打開相機' });
  await page.goto('/medications');
  await scanPaper(page);
  await checkAll(page);
  await saveButton(page, 3).click();
  await page.getByRole('link', { name: '查看我的藥物' }).click();
  await expect(page).toHaveURL(/\/medications$/);
  await page.goBack();
  await expect(camera).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/medications$/);

  await scanPaper(page);
  await checkAll(page, { until: 1 });
  await page.reload();
  await expect(camera).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/medications$/);
});

test('on the screen with the rail too, a reload on a checking step and one back leave the page, never more', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 540 });
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/medications');
  await scanPaper(page);
  await checkAll(page, { until: 1 });
  await page.reload();
  await expect(page.getByRole('button', { name: '打開相機' })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/medications$/);
  await expect(page.getByRole('heading', { level: 1, name: '我的藥物' })).toBeVisible();
});

test('the menu over a paper that is being checked: back only closes it, its own page changes nothing, another page leaves as before', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/medications');
  await scanPaper(page);
  await checkAll(page, { until: 1 });
  const first = page.getByRole('heading', { name: '第 1 種，共 3 種' }), second = page.getByRole('heading', { name: '第 2 種，共 3 種' });
  const menu = page.getByRole('button', { name: '選單' }), sheet = page.getByRole('dialog', { name: '選單' });
  await expect(second).toBeVisible();
  for (const close of [() => sheet.getByRole('button', { name: '關閉' }).click(), () => page.goBack(), () => sheet.getByRole('link', { name: '掃描處方' }).click()]) {
    await menu.click();
    await expect(sheet).toBeVisible();
    await close();
    await expect(sheet).toHaveCount(0);
    await page.waitForTimeout(200);
    await expect(second).toBeVisible();
  }
  await page.goBack();   // one step of the page, as without the menu
  await expect(first).toBeVisible();
  await page.goForward();
  await expect(second).toBeVisible();   // the step was not lost
  await menu.click();
  await sheet.getByRole('link', { name: '今天的藥' }).click();
  await expect(page).toHaveURL(/\/today$/);
  await page.goBack();
  await expect(page.getByRole('button', { name: '打開相機' })).toBeVisible();   // the paper is closed: step 1, never an empty step
  await page.goBack();
  await expect(page).toHaveURL(/\/medications$/);
});

test('no menu while the camera opens or is open, while the photo is read and while the list is saved: a wrong tap would end it', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  const phone = await askedCamera(page);
  const allow = () => phone.answer(true);
  let read = () => {}, store = () => {};
  const reading = new Promise<void>((resolve) => { read = resolve; }), storing = new Promise<void>((resolve) => { store = resolve; });
  await page.route('**/api/ocr/parse', async (route) => { await reading; return route.fallback(); });
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST') await storing;
    return route.fallback();
  });
  const menu = page.getByRole('navigation', { name: '主要導覽' }), camera = page.getByRole('button', { name: '打開相機' });
  await page.goto('/scan');
  await expect(menu).toBeVisible();
  await camera.click();
  await expect(menu).toHaveCount(0);   // it is being opened
  await allow();
  await expect(page.getByRole('button', { name: '不拍了' })).toBeVisible();
  await expect(menu).toHaveCount(0);
  await expect(page.getByRole('link', { name: '回首頁' })).toBeVisible();   // the way out that nobody taps by mistake
  await page.getByRole('button', { name: '不拍了' }).click();
  await expect(menu).toBeVisible();
  await camera.click();
  await allow();
  await page.getByRole('button', { name: '拍照' }).click();
  await expect(menu).toBeVisible();   // nothing runs: the photo is looked at
  await page.getByRole('button', { name: '重拍' }).click();   // the other way to the camera
  await expect(menu).toHaveCount(0);
  await allow();
  await page.getByRole('button', { name: '拍照' }).click();
  await expect(menu).toBeVisible();
  await page.getByRole('button', { name: '清楚，開始讀' }).click();
  await expect(page.getByText('正在讀照片上的字…')).toBeVisible();
  await expect(menu).toHaveCount(0);
  read();
  await checkAll(page);
  await expect(menu).toBeVisible();
  await saveButton(page, 3).click();
  await expect(menu).toHaveCount(0);
  store();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(menu).toBeVisible();
});

test('a camera that opens too late is switched off again, and a "no" to the phone\'s question brings the menu back', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  const phone = await askedCamera(page);
  const menu = page.getByRole('navigation', { name: '主要導覽' }), camera = page.getByRole('button', { name: '打開相機' });
  await page.goto('/scan');
  await camera.click();
  await expect(menu).toHaveCount(0);
  await phone.answer(false);
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(menu).toBeVisible();

  // A photo chosen meanwhile stays, and the camera does not stay on behind it
  await camera.click();
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 300;
    canvas.getContext('2d')!.fillRect(0, 0, 300, 300);
    return canvas.toDataURL('image/png').split(',')[1];
  });
  await page.locator('input[type="file"]').setInputFiles({ name: 'bag.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') });
  await expect(page.getByRole('img', { name: '處方照片' })).toBeVisible();
  await phone.answer(true);
  await expect.poll(phone.cameras).toEqual(['off']);
  await expect(page.getByRole('img', { name: '處方照片' })).toBeVisible();
  await expect(menu).toBeVisible();

  // The page left meanwhile
  await page.getByRole('button', { name: '重拍' }).click();
  await page.getByRole('link', { name: '回首頁' }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(menu).toBeVisible();
  await phone.answer(true);
  await expect.poll(phone.cameras).toEqual(['off', 'off']);
});

test('the back button while saving keeps the list on screen, and every medicine is posted once', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  let store = () => {};
  const held = new Promise<void>((resolve) => { store = resolve; });
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST') await held;
    return route.fallback();
  });
  await page.goto('/medications');
  await scanPaper(page);
  await checkAll(page);
  await saveButton(page, 3).click();
  await page.goBack();
  await page.waitForTimeout(300);
  await expect(page.getByRole('heading', { name: SAVE_HEADING })).toBeVisible();
  store();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(page).toHaveURL(/\/scan$/);
  expect(state.medicationPosts).toHaveLength(3);
});

test('a picture from the phone is read like one from the camera, and a file that is no picture says so', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/scan');
  const choose = page.locator('input[type="file"]');
  await choose.setInputFiles({ name: 'notes.jpg', mimeType: 'image/jpeg', buffer: Buffer.from('not a picture') });
  await expect(page.getByRole('alert')).toHaveText('無法開啟這張照片，請重新拍攝。');
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 300;
    canvas.height = 400;
    canvas.getContext('2d')!.fillRect(0, 0, 300, 400);
    return canvas.toDataURL('image/png').split(',')[1];
  });
  await choose.setInputFiles({ name: 'bag.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') });
  await expect(page.getByRole('img', { name: '處方照片' })).toBeVisible();
  const sent = page.waitForRequest('**/api/ocr/parse');
  await page.getByRole('button', { name: '清楚，開始讀' }).click();
  expect((await sent).postDataBuffer()!.includes(Buffer.from('Content-Type: image/jpeg'))).toBe(true);
  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
});

for (const [code, first] of [['ocr_no_prescription_text', '重拍'], ['ocr_provider_busy', '這張再讀一次']] as const) {
  test(`a bag that could not be read (${code}) says why and offers "${first}" first`, async ({ page }) => {
    await seedSession(page);
    await mockApi(page, receiptScan(isoDaysAgo(0)));
    await page.route('**/api/ocr/parse', (route) => route.fulfill({ status: 422, json: { error: 'raw server text', code } }));
    await scanPaper(page);
    await expect(page.getByRole('alert')).toContainText(code === 'ocr_provider_busy' ? 'AI 辨識服務忙碌中' : '無法辨識藥名');
    await expect(page.getByText('raw server text')).toHaveCount(0);
    const names = await page.locator('main section').getByRole('button').allTextContents();
    expect(names).toEqual(first === '重拍' ? ['重拍', '這張再讀一次'] : ['這張再讀一次', '重拍']);
    await expect(page.getByRole('link', { name: '到「我的藥物」自己輸入' })).toBeVisible();
  });
}

// ── A medicine the patient already has: a new bag renews it (only when ticked); some cards cannot be ticked ──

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

/** A card whose save had no answer: it may be stored. */
const UNANSWERED = '還沒收到回覆，請再按一次「儲存」，不會重複加入。';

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
  await checkAll(page, { until: 1 });

  const renewal = card(page, 1);
  await expect(renewal.getByText(/^續藥：這個藥已在您的清單中/)).toBeVisible();
  await expect(renewal.getByText(/您選了/)).toHaveCount(0);       // nothing is chosen for the patient
  await expect(renewal.getByRole('button', { name: RENEW })).toBeEnabled();
  await expect(renewal.getByText('原本還有 6 顆，加上這包 15 顆，一共 21 顆。')).toBeVisible();
  // The new days follow the old course: it ends tomorrow, so 5 days from the day after.
  await expect(renewal.getByText(`原本用到 ${day(isoDaysAgo(-1))}，續藥後用到 ${day(isoDaysAgo(-6))}。`)).toBeVisible();
  await expect(renewal.getByText(`上次補藥：${day(isoDaysAgo(15))}`)).toBeVisible();
  await change(page, /^這包藥量/);
  await expect(renewal.getByLabel('這包藥的顆數')).toHaveValue('15');   // the field holds this bag's pills
  await change(page, /^天數/);
  await expect(renewal.getByLabel('天數')).toBeVisible();
  await expect(renewal.getByLabel('最後服藥日')).toHaveCount(0);   // the new last day comes from the days
  await changed(page);
  await checkAll(page);
  await expect(card(page, 1).getByText(WAITS)).toBeVisible();   // a renewal is never ticked for the patient
  await expect(saveButton(page, 2)).toBeEnabled();

  await renewAgain(page, 1);
  await expect(card(page, 1).getByText(RENEWED)).toBeVisible();
  await saveButton(page, 3).click();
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

  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByText('已在清單中：這包藥已經加入過了，不能再加一次。')).toBeVisible();
  await expect(card(page, 1).getByRole('button', { name: YES })).toHaveCount(0);
  await checkAll(page, { until: 3 });
  await expect(card(page, 3).getByText(/^照片上重複：/)).toBeVisible();
  await expect(card(page, 3).getByRole('button', { name: YES })).toHaveCount(0);
  await checkAll(page);
  await expect(card(page, 1).getByText('不能加入：已在清單中')).toBeVisible();
  await expect(card(page, 3).getByText('不能加入：照片上重複')).toBeVisible();
  await expect(card(page, 2).getByText(ADDED)).toBeVisible();   // an archived medicine is no match
  await saveButton(page, 2).click();
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['VITACOBAL CAPSULES 0', 'OTOMYX OTIC DROPS.']);
  expect(state.renewPosts).toHaveLength(0);
});

test('an ended course cannot be ticked, and after the days are corrected it can', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(6)));
  await scanPaper(page);

  for (let index = 0; index < 3; index++) {
    await checkAll(page, { until: index });
    await expect(card(page, index).getByText(/^療程已結束：/)).toBeVisible();
    // No hint under the last day of a card that cannot be added: no reminder will come, and nothing invites clearing it.
    await expect(card(page, index).getByText(/不再提醒|提醒會持續/)).toHaveCount(0);
    await expect(card(page, index).getByRole('button', { name: YES })).toHaveCount(0);
  }
  await checkAll(page);
  await expect(page.getByText('不能加入：療程已結束')).toHaveCount(3);
  await expect(saveButton(page, 0)).toBeDisabled();

  // The days were read wrong: 10 days from the dispensing date ends in 3 days.
  await open(page, 2);
  await change(page, /^用到哪天/);
  await page.getByLabel('天數').fill('10');
  await changed(page);
  await expect(page.getByText(/^療程已結束：/)).toHaveCount(0);
  await page.getByRole('button', { name: '回到清單' }).click();
  await expect(page.getByText('不能加入：療程已結束')).toHaveCount(2);
  await expect(saveButton(page, 0)).toBeDisabled();            // it can be added now, but only the patient does it
  await open(page, 2);
  await onCheck(page).getByRole('button', { name: YES }).click();
  await saveButton(page, 1).click();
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

  await checkAll(page, { until: 2 });
  await expect(card(page, 2).getByText(/^藥品已過期：/)).toBeVisible();
  await expect(card(page, 2).getByRole('button', { name: YES })).toHaveCount(0);
  await checkAll(page);
  await expect(card(page, 2).getByText('不能加入：藥品已過期')).toBeVisible();
  await saveButton(page, 2).click();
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

    const bag = card(page, 0);
    await expect(bag.getByText(/^藥品已過期：/)).toBeVisible();
    await expect(bag.getByRole('button', { name: YES })).toHaveCount(0);
    await change(page, /^用到哪天/);
    await page.getByLabel('天數').fill('10');
    await changed(page);
    await expect(bag.getByText(/^藥品已過期：/)).toBeVisible();
    await expect(bag.getByRole('button', { name: YES })).toHaveCount(0);
    await checkAll(page);
    await expect(bag.getByText('不能加入：藥品已過期')).toBeVisible();
    await expect(saveButton(page, 0)).toBeDisabled();
    expect(state.medicationPosts).toHaveLength(0);
    expect(state.renewPosts).toHaveLength(0);
  });
}

test('a changed dose time on a renewal card shows old and new, clears the tick, and saves the confirmed way', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);
  await scanPaper(page);

  const renewal = card(page, 1);
  await checkAll(page, { renew: [1] });
  await expect(renewal.getByText(RENEWED)).toBeVisible();
  await open(page, 1);
  await change(page, /^服用時間/);
  await renewal.getByRole('checkbox', { name: '睡前' }).check();
  await changed(page);
  await expect(renewal.getByText(/^續藥前請先檢查：/)).toBeVisible();
  await expect(renewal.getByText('服用時間：原本是「早上 08:00、中午 12:00、晚上 20:00」，會改成「早上 08:00、中午 12:00、晚上 20:00、睡前 22:00」。')).toBeVisible();
  await expect(renewal.getByText('原本還有 6 顆，加上這包 15 顆，一共 21 顆。')).toBeVisible();
  await page.getByRole('button', { name: '回到清單' }).click();
  await expect(renewal.getByText(WAITS)).toBeVisible();        // a changed renewal asks for the patient again

  await renewAgain(page, 1);
  await saveButton(page, 3).click();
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

  await checkAll(page, { until: 1 });
  const renewal = card(page, 1);
  await expect(question(page)).toContainText('您有不只一個同名的藥。這包藥是哪一個的？');
  await expect(question(page)).toContainText('請先選一個，才能續藥。');
  await expect(renewal.getByRole('button', { name: YES })).toHaveCount(0);
  await question(page).getByRole('button', { name: /還有 6 顆/ }).click();
  await expect(renewal.getByText('原本還有 6 顆，加上這包 15 顆，一共 21 顆。')).toBeVisible();
  await renewal.getByRole('button', { name: '不是這一個，重新選' }).click();   // the choice can be taken back
  await question(page).getByRole('button', { name: /5mg.*還有 30 顆/ }).click();
  await expect(renewal.getByText(/^續藥前請先檢查：/)).toBeVisible();
  await expect(renewal.getByText('原本還有 30 顆，加上這包 15 顆，一共 45 顆。')).toBeVisible();
  await checkAll(page);
  await expect(renewal.getByText(WAITS)).toBeVisible();         // picked, and still not ticked
  await renewAgain(page, 1);
  await saveButton(page, 3).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.renewPosts.map((post) => post.path + post.query)).toEqual(['/api/medications/8/renew?apply_way=true']);
});

const SAME_BAG = '已在清單中：這包藥已經加入過了，不能再加一次。';
const RENEWED_BEFORE = '已在清單中：這包藥已經續過了，沒有再加一次。';
const SOME_FAILED = '有些藥物沒有儲存，請看上面紅色的說明。';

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

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  // The list read after the saves holds the bag: the same-bag notice is the answer, with no red text.
  await expect(card(page, 1).getByText('不能加入：已在清單中')).toBeVisible();
  await expect(card(page, 1).getByText(RENEWED_BEFORE)).toHaveCount(0);
  await expect(page.getByText('已加入我的藥物')).toHaveCount(1);
  await expect(page.getByText(SOME_FAILED)).toBeVisible();   // the neighbour failed
  await open(page, 1);
  await expect(card(page, 1).getByText(SAME_BAG)).toBeVisible();
  await expect(card(page, 1).getByRole('button', { name: YES })).toHaveCount(0);
  await page.getByRole('button', { name: '回到清單' }).click();
  // The neighbour that failed is tried again; the refused renewal is not.
  await saveButton(page, 1).click();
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

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(RENEWED_BEFORE)).toBeVisible();
  await expect(card(page, 1).getByText(RENEWED, { exact: true })).toHaveCount(0);   // no longer ticked
  expect(state.medicationPosts).toHaveLength(2);
});

test('a LINE list whose renewal was refused as the same bag is finished once the other cards saved', async ({ page }) => {
  await seedSession(page);
  const inList = [gastroInList()];
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), inList, [openDraft()]);
  await refuseAsSameBag(page, inList);
  await page.goto(`/scan?line=${openDraft().id}`);
  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText('不能加入：已在清單中')).toBeVisible();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  expect(state.medicationPosts).toHaveLength(2);
});

const SAVE_FAILED = '這個藥物無法儲存，請檢查內容後再試一次。';

test('a refused renewal does not end in "all added": the button stays and the page says so', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);
  await page.route('**/api/medications/5/renew', (route) => route.fulfill({ status: 422, json: { detail: 'bad_date' } }));
  await scanPaper(page);

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(SAVE_FAILED)).toBeVisible();
  await expect(page.getByText(UNANSWERED)).toHaveCount(0);
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  await expect(page.getByText(/^已將 \d+ 種藥物加入我的藥物。/)).toHaveCount(0);
  await expect(saveButton(page, 0)).toBeDisabled();             // its tick was cleared: nothing is sent again by itself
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

    await checkAll(page, { renew: [1] });
    await saveButton(page, 3).click();
    // Its token is on its medicine now: it was stored, and counts as saved.
    await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
    await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
    await expect(card(page, 1).getByText(SAVE_FAILED)).toHaveCount(0);
    expect(renewCalls()).toBe(1);
  });
}

test('a renewal without an answer keeps its tick, and the next press sends the same request again', async ({ page }) => {
  await seedSession(page);
  const inList = [gastroInList({}, { date_dispensed: undefined })];
  await mockApi(page, undatedScan(), inList);
  await failFirstNewMedicine(page);
  const sent: { url: string; body: Record<string, unknown> }[] = [];
  await page.route('**/api/medications/5/renew*', (route) => {
    const body = route.request().postDataJSON();
    sent.push({ url: route.request().url(), body });
    if (sent.length === 1) return route.abort('failed');   // the connection dropped before the server stored it
    inList[0] = gastroInList({ pills_remaining: 21 }, { date_dispensed: undefined, scan_token: tokenOf(body) });
    return route.fulfill({ json: { id: 5, pills_remaining: 21, use_before: null } });
  });
  await scanPaper(page);

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(card(page, 0).getByText(SAVE_FAILED)).toBeVisible();     // refused: nothing was stored
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();      // nobody knows
  await expect(card(page, 1).getByText('還沒收到回覆', { exact: true })).toBeVisible();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  await open(page, 1);
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();      // the medicine's own page says it too
  await expect(card(page, 1).getByText('原本還有 6 顆，加上這包 15 顆，一共 21 顆。')).toBeVisible();
  await onCheck(page).getByRole('button', { name: UNDERSTOOD }).click();

  await saveButton(page, 2).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(sent).toHaveLength(2);
  expect(sent[1]).toEqual(sent[0]);                                       // its id too: the server adds it once
  expect(sent[0].body.request_id).toMatch(/^[0-9a-f-]{36}$/);
});

test('a renewal stored with a lost answer and then refused as the same bag by its token ends saved', async ({ page }) => {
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

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();

  await saveButton(page, 1).click();
  // The token comes first: this card stored it, so it is saved, not settled as the same bag.
  await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(card(page, 1).getByText(RENEWED_BEFORE)).toHaveCount(0);
  expect(renewCalls()).toBe(2);
});

test('a new medicine stored while its answer and the list after the saves were lost is saved at the next press', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList);
  await storeNewMedicines(page, inList, (body) => (body.name === 'GASTRO F.C. TABLETS' ? 'lost' : 'ok'));
  await listReads(page, (read) => (read === 3 ? 500 : [...inList]));
  await scanPaper(page);

  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  expect(inList).toHaveLength(3);

  // The read before the next press holds the card's token on its medicine: it was stored, nothing is posted again.
  await saveButton(page, 1).click();
  await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(page.getByText(UNANSWERED)).toHaveCount(0);
  expect(inList).toHaveLength(3);
});

test('a card without an answer cannot be changed: it may be stored already, with the values it was sent with', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  // The server stores the first request late: only a request with the same id finds out.
  const posts: Record<string, unknown>[] = [];
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    posts.push(route.request().postDataJSON());
    return posts.length === 2 ? route.abort('failed') : route.fulfill({ json: { id: 90 + posts.length } });
  });
  await page.goto(`/scan?line=${openDraft().id}`);
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await expect(page.getByRole('heading', { name: '還沒收到回覆' })).toBeVisible();
  await expect(page.getByText(SOME_FAILED)).toHaveCount(0);      // nobody knows that
  await open(page, 1);
  await expect(card(page, 1).getByText('一天 3 次')).toBeVisible();
  await expect(card(page, 1).getByRole('button')).toHaveText(['知道了', '不等了，重新填寫']);   // no change, no "do not add"
  await page.getByText('其他選項').click();
  await expect(page.getByRole('button', { name: /^從這份清單移除/ })).toHaveCount(0);
  await onCheck(page).getByRole('button', { name: UNDERSTOOD }).click();

  await saveButton(page, 1).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(posts).toHaveLength(4);
  expect(posts[3]).toEqual(posts[1]);
  expect(new Set(posts.map(({ request_id }) => request_id)).size).toBe(3);   // one id for each medicine
});

/** The server adds a new medicine once for each id, as it really does; `answer` says what the page hears about GASTRO, the second
 *  one: a status, 'lost' (stored, no answer) or 'gone' (never arrived). The list returned holds every request for it. */
async function oneByOne(page: Page, inList: Record<string, unknown>[], answer: () => number | 'lost' | 'gone') {
  const posts: Record<string, unknown>[] = [];
  const done = new Set<unknown>();
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    const body = route.request().postDataJSON();
    const isGastro = body.name === 'GASTRO F.C. TABLETS';
    const says = isGastro ? answer() : 200;
    if (isGastro) posts.push(body);
    if (says === 'gone') return route.abort('failed');
    if (says !== 'lost' && says !== 200) return route.fulfill({ status: says, json: { detail: 'x' } });
    if (!done.has(body.request_id)) {
      done.add(body.request_id);
      inList.push({
        id: 100 + inList.length, name: body.name, is_active: true, dosage: body.dosage, dose_form: body.dose_form,
        units_per_dose: body.units_per_dose, pills_remaining: body.pills_remaining, use_before: body.use_before,
        schedule_time: JSON.stringify(body.schedule_time), prescription_meta: JSON.stringify(body.prescription_meta),
        created_at: new Date().toISOString(),
      });
    }
    return says === 'lost' ? route.abort('failed') : route.fulfill({ json: { id: 100 } });
  });
  return posts;
}
const gastros = (inList: Record<string, unknown>[]) => inList.filter(({ name }) => name === 'GASTRO F.C. TABLETS');
const WAY_OUT = '不等了，重新填寫';

/** The camera is open after "take a new photo": the same bag again. */
async function photographAgain(page: Page) {
  await page.getByRole('button', { name: '重新拍一張' }).click();
  await page.getByRole('button', { name: '拍照', exact: true }).click();
  await page.getByRole('button', { name: '清楚，開始讀', exact: true }).click();
}

test('a LINE list opened again, after another page, shows the medicine without an answer as it was sent, and sends the same again', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList, [openDraft()]);
  let says: 200 | 'gone' = 'gone';
  const posts = await oneByOne(page, inList, () => says);
  await page.goto(`/scan?line=${openDraft().id}`);
  await checkAll(page, { until: 1 });
  await change(page, /^服用時間/);
  await page.getByRole('checkbox', { name: '睡前' }).check();           // what the patient typed goes with it
  await changed(page);
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await page.getByRole('link', { name: '回首頁' }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await page.getByRole('dialog').getByRole('button', { name: '現在檢查' }).click();   // the first page asks about the list

  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await expect(card(page, 1).getByText('早上 08:00、中午 12:00、晚上 20:00、睡前 22:00')).toBeVisible();
  await expect(card(page, 1).getByRole('button')).toHaveText([/^知道了/, WAY_OUT]);
  await checkAll(page);
  says = 200;
  await saveButton(page, 1).click();                                    // the other two are in the list already
  await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
  expect(posts).toHaveLength(2);
  expect(posts[1]).toEqual(posts[0]);
  expect(gastros(inList)).toHaveLength(1);
});

test('the same bag photographed again after no answer is the same medicine: it is added once', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList);
  let says: 200 | 'gone' = 'gone';
  const posts = await oneByOne(page, inList, () => says);
  await scanPaper(page);
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();

  await photographAgain(page);
  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await checkAll(page);
  says = 200;
  await saveButton(page, 1).click();
  await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
  expect(posts).toHaveLength(2);
  expect(posts[1]).toEqual(posts[0]);
  expect(gastros(inList)).toHaveLength(1);
});

test('another strength of the medicine without an answer is not that medicine: it is asked about like any other', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = [medicine({ med_name: 'GASTRO F.C. TABLETS', dosage: '5mg' })];
  const posts: Record<string, unknown>[] = [];
  await mockApi(page, scan);
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    posts.push(route.request().postDataJSON());
    return posts.length === 1 ? route.abort('failed') : route.fulfill({ json: { id: 100 } });
  });
  await scanPaper(page);
  await checkAll(page);
  await saveButton(page, 1).click();
  await expect(card(page, 0).getByText(UNANSWERED)).toBeVisible();
  scan.medications = [medicine({ med_name: 'GASTRO F.C. TABLETS', dosage: '10mg' })];
  await photographAgain(page);
  await checkAll(page);
  await saveButton(page, 1).click();
  await expect(page.getByText('已將 1 種藥物加入我的藥物。')).toBeVisible();
  expect(posts.map(({ dosage }) => dosage)).toEqual(['5mg', '10mg']);
  expect(posts[1].request_id).not.toBe(posts[0].request_id);
});

test('a renewal without an answer comes back when the same undated bag is photographed again', async ({ page }) => {
  await seedSession(page);
  const inList = [gastroInList({}, { date_dispensed: undefined })];
  await mockApi(page, undatedScan(), inList);
  const sent: Record<string, unknown>[] = [];
  await page.route('**/api/medications/5/renew*', (route) => {
    sent.push(route.request().postDataJSON());
    return sent.length === 1 ? route.abort('failed') : route.fulfill({ json: { id: 5, pills_remaining: 21, use_before: null } });
  });
  await scanPaper(page);
  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await photographAgain(page);
  await checkAll(page, { leaveOut: [0, 2] });
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await saveButton(page, 1).click();
  await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
  expect(sent).toHaveLength(2);
  expect(sent[1]).toEqual(sent[0]);                                     // with another id the server would add 15 more
});

test('a medicine without an answer stays locked whatever else goes wrong, until the server speaks about it', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList);
  let says: number | 'gone' = 'gone';
  const posts = await oneByOne(page, inList, () => says);
  await scanPaper(page);
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  for (const [status, text] of [[401, '您已經登出了，還不知道有沒有存好。'], [403, '請先同意使用條款'], [429, '還沒收到回覆，'], [503, '還沒收到回覆，']] as const) {
    says = status;
    const sent = posts.length;
    await saveButton(page, 1).click();
    await expect.poll(() => posts.length).toBe(sent + 1);
    await expect(saveButton(page, 1)).toBeEnabled();                    // still ticked
    await expect(card(page, 1).getByText(text)).toBeVisible();
    await expect(page.getByRole('alert')).toContainText(text);
    await open(page, 1);
    await expect(card(page, 1).getByRole('button')).toHaveText(['知道了', WAY_OUT]);
    await onCheck(page).getByRole('button', { name: UNDERSTOOD }).click();
  }
  says = 422;                                                           // about what was sent: it can be changed
  await saveButton(page, 1).click();
  await expect(card(page, 1).getByText(SAVE_FAILED)).toBeVisible();
  await open(page, 1);
  await change(page, /^服用時間/);
  await expect(page.getByRole('checkbox', { name: '睡前' })).toBeEnabled();
  expect(new Set(posts.map((body) => JSON.stringify(body))).size).toBe(1);
});

test('a way out of a medicine without an answer: it can be changed, and unchanged it is still the same request', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), inList, [openDraft()]);
  let says: 200 | 'gone' = 'gone';
  const posts = await oneByOne(page, inList, () => says);
  await page.goto(`/scan?line=${openDraft().id}`);
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await open(page, 1);
  const out = page.getByRole('button', { name: WAY_OUT });
  // The list says first whether it was stored after all. Not read: nothing changes.
  let broken = true;
  await page.route('**/api/medications', (route) => (broken && route.request().method() === 'GET' ? route.abort('failed') : route.fallback()));
  await out.click();
  await expect(page.getByText(/^無法讀取您的藥物清單/)).toBeVisible();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  broken = false;
  await out.click();
  await expect(card(page, 1).getByText('剛才沒收到回覆，「我的藥物」裡也還沒有這包藥。您可以修改，再按「儲存」。')).toBeVisible();
  await checkAll(page);                                                 // unchanged
  await saveButton(page, 1).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  expect(posts[1]).toEqual(posts[0]);

  await open(page, 1);
  await out.click();
  await change(page, /^服用時間/);
  await page.getByRole('checkbox', { name: '睡前' }).check();
  await changed(page);
  await checkAll(page);
  says = 200;
  await saveButton(page, 1).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  expect(posts).toHaveLength(3);
  expect(posts[2].request_id).not.toBe(posts[0].request_id);
  expect(tokenOf(posts[2])).toBe(tokenOf(posts[0]));                    // still this line of the list
  expect(gastros(inList)).toHaveLength(1);
});

test('a way out of a medicine that was stored after all shows it as saved, as it was sent', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, receiptScan(isoDaysAgo(0)), inList);
  const posts = await oneByOne(page, inList, () => 'lost');
  await listReads(page, (read) => (read === 3 ? 500 : [...inList]));    // the list after the saves is not there either
  await scanPaper(page);
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(card(page, 1).getByText(UNANSWERED)).toBeVisible();
  await open(page, 1);
  await page.getByRole('button', { name: WAY_OUT }).click();
  await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
  await expect(card(page, 1).getByText('一天 3 次')).toBeVisible();
  expect(posts).toHaveLength(1);
});

test('when the server does not answer at all the page says so after ten seconds, and nothing is added twice', async ({ page }) => {
  test.setTimeout(60_000);
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, undatedScan(), inList);
  const stored = new Map<unknown, unknown>();
  let posts = 0;
  let silent = true;
  await page.route('**/api/medications', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    posts++;
    const body = route.request().postDataJSON();
    stored.set(body.request_id, body.name);                       // stored, and as the server does: once for each id
    return silent ? undefined : route.fulfill({ json: { id: 90 } });
  });
  await scanPaper(page);
  await checkAll(page);
  await saveButton(page, 3).dblclick();
  await expect(card(page, 0).getByText(UNANSWERED)).toBeVisible({ timeout: 14_000 });
  expect(posts).toBe(1);                                          // the others would have waited as long
  await expect(card(page, 1).getByText(ADDED)).toBeVisible();
  silent = false;
  await saveButton(page, 3).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(posts).toBe(4);
  expect([...stored.values()]).toEqual(['VITACOBAL CAPSULES 0', 'GASTRO F.C. TABLETS', 'OTOMYX OTIC DROPS.']);
});

test('a medicine list that does not answer before saving ends after ten seconds, and nothing is sent', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  let silent = false;
  await page.route('**/api/medications', (route) => (silent && route.request().method() === 'GET' ? undefined : route.fallback()));
  await scanPaper(page);
  await checkAll(page);
  silent = true;
  await saveButton(page, 3).click();
  await expect(page.getByRole('alert')).toContainText('無法讀取您的藥物清單', { timeout: 14_000 });
  await expect(saveButton(page, 3)).toBeEnabled();
  expect(state.medicationPosts).toHaveLength(0);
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
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  // A LINE press cut the list to its second line only: that line is now the first.
  const result = drafts[0].result as Record<string, unknown>;
  drafts[0] = { ...drafts[0], result: { ...result, medications: [(result.medications as unknown[])[1]] } };
  await page.goto(`/scan?line=${typed}`);
  await checkAll(page);
  await saveButton(page, 1).click();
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
  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByText(/^照片上重複：/)).toBeVisible();
  await change(page, /^藥物名稱/);
  await page.getByLabel('劑量').fill('10mg');
  await changed(page);
  await checkAll(page);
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
  await saveButton(page, 2).click();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();

  const [first, second] = posts.map((body) => String(tokenOf(body)));
  expect(first).toMatch(new RegExp(`^${draft.id}:[0-9a-f]{16}$`));
  expect(second).toBe(`${first}#2`);
});

test('the corrected twin whose create was lost and not stored has no answer, and is not saved by its twin\'s token', async ({ page }) => {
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
  await saveButton(page, 2).click();

  await expect(card(page, 0).getByText('已加入我的藥物')).toBeVisible();
  const second = card(page, 1);
  await expect(second.getByText(UNANSWERED)).toBeVisible();
  await expect(second.getByText('已加入我的藥物')).toHaveCount(0);
  expect(inList).toHaveLength(1);
});

test('a new medicine whose answer was lost on an undated paper ends as saved, not as a renewal to confirm', async ({ page }) => {
  await seedSession(page);
  const inList: Record<string, unknown>[] = [];
  await mockApi(page, undatedScan(), inList);
  await storeNewMedicines(page, inList, (body) => (body.name === 'GASTRO F.C. TABLETS' ? 'lost' : 'ok'));
  await scanPaper(page);

  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  await expect(card(page, 1).getByText('已加入我的藥物')).toBeVisible();
  await expect(page.getByText(/可以續藥/)).toHaveCount(0);
  await expect(card(page, 1).getByText(SAVE_FAILED)).toHaveCount(0);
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

  await checkAll(page);
  await saveButton(page, 2).click();
  await expect(card(page, 0).getByText('已加入我的藥物')).toBeVisible();
  // The medicine the first card stored has the paper's date, so the second card now reads as the same bag; it
  // was still not stored, and says so.
  await expect(card(page, 1).getByText(SAVE_FAILED)).toBeVisible();
  await expect(page.getByText(SOME_FAILED)).toBeVisible();
  await expect(page.getByText(/^已將 \d+ 種藥物加入我的藥物。/)).toHaveCount(0);
});

test('a LINE list with a renewal left is not finished, and the green box says it waits; removing it finishes', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await checkAll(page);
  await saveButton(page, 2).click();
  await expect(page.getByText('已將 2 種藥物加入我的藥物。')).toBeVisible();
  await expect(page.getByText(/^還有 1 個藥可以續藥/)).toBeVisible();
  expect(state.lineSaved).toEqual([]);
  await open(page, 1);
  await removeThis(page, 2);
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
});

test('a LINE list with a renewal left is finished once the renewal is ticked and saved', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await checkAll(page);
  await saveButton(page, 2).click();
  await expect(page.getByText(/^還有 1 個藥可以續藥/)).toBeVisible();
  await renewAgain(page, 1);
  await saveButton(page, 1).click();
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
  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
});

test('a check-first card that changes the dose times shows the limits the confirmation resets', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList({ min_interval_minutes: 360, max_daily_doses: 3 })]);
  await scanPaper(page);

  await checkAll(page, { until: 1 });
  const renewal = card(page, 1);
  await expect(renewal.getByText(/^續藥：這個藥已在您的清單中/)).toBeVisible();   // the same way: a plain renewal
  await expect(renewal.getByText(/^兩次服藥至少間隔幾小時：/)).toHaveCount(0);
  await change(page, /^服用時間/);
  await renewal.getByRole('checkbox', { name: '睡前' }).check();
  await changed(page);
  await expect(renewal.getByText('兩次服藥至少間隔幾小時：原本是「6」，會改成「依服用時間計算」。')).toBeVisible();
  await expect(renewal.getByText('每天最多吃幾次：原本是「3」，會改成「依服用時間計算」。')).toBeVisible();
});

test('a medicine never refilled shows the day it was added', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList()]);   // the supply route answers no record
  await scanPaper(page);
  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByText(`加入日期：${day(isoDaysAgo(20))}`)).toBeVisible();
  await expect(card(page, 1).getByText(/^上次補藥/)).toHaveCount(0);
});

test('missing consent at the read before saving says so and posts nothing', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? [] : { status: 403, detail: 'consent_required' }));
  await scanPaper(page);

  await checkAll(page);
  await saveButton(page, 3).click();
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

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(page.getByText('您的藥物清單有變動，有些藥已經更新，所以還沒有儲存。請按那個藥再看一次，確認後再按儲存。')).toBeVisible();
  await expect(card(page, 1).getByText('請再看一次')).toBeVisible();   // a new medicine now, and not ticked
  await expect(saveButton(page, 2)).toBeVisible();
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

  await checkAll(page, { renew: [0, 1] });
  await saveButton(page, 2).click();
  await expect(page.getByText(/^有兩種藥要續到同一個藥，一次只能續一種/)).toBeVisible();
  await expect(card(page, 1).getByText(WAITS)).toBeVisible();
  await expect(card(page, 0).getByText(RENEWED)).toBeVisible();
  expect(renewCalls).toBe(0);

  await saveButton(page, 1).click();
  await expect(page.getByText('已將 1 種藥物加入我的藥物。')).toBeVisible();
  expect(renewCalls).toBe(1);
  await open(page, 1);
  await expect(card(page, 1).getByText('原本還有 21 顆，加上這包 10 顆，一共 31 顆。')).toBeVisible();
});

test('a renewal card past its own date says so and does not invite a tick', async ({ page }) => {
  await seedSession(page);
  const scan = receiptScan(isoDaysAgo(0));
  scan.medications = scan.medications.map((med, index) => (index === 1 ? { ...med, med_use_before: isoDaysAgo(3) } : med));
  await mockApi(page, scan, [gastroInList()]);
  await scanPaper(page);

  await checkAll(page, { until: 1 });
  const renewal = card(page, 1);
  await expect(renewal.getByText(/^藥品已過期：/)).toBeVisible();
  await expect(renewal.getByRole('button', { name: YES })).toHaveCount(0);
  await expect(renewal.getByText(/按「要，續藥」/)).toHaveCount(0);
  await expect(renewal.getByText('原本還有 6 顆，加上這包 15 顆，一共 21 顆。')).toBeVisible();   // the figures stay
});

test('an expired login at the read before saving says so, not a connection problem', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? [] : 401));
  await scanPaper(page);

  await checkAll(page);
  await saveButton(page, 3).click();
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

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(page.getByText('您的藥物清單有變動，有些藥已經更新，所以還沒有儲存。請按那個藥再看一次，確認後再按儲存。')).toBeVisible();
  await expect(card(page, 1).getByText(WAITS)).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);

  await open(page, 1);
  await expect(card(page, 1).getByText('原本還有 10 顆，加上這包 15 顆，一共 25 顆。')).toBeVisible();
  await page.getByRole('button', { name: '回到清單' }).click();
  await renewAgain(page, 1);
  await saveButton(page, 3).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();
  expect(state.renewPosts).toHaveLength(1);
  expect(state.medicationPosts).toHaveLength(2);
});

test('a list that could not be read when the paper loaded: the read before saving makes the card a renewal', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? 500 : [gastroInList()]));
  await scanPaper(page);

  await checkAll(page);
  await expect(card(page, 1).getByText(ADDED)).toBeVisible();   // nothing known yet: a new medicine
  await saveButton(page, 3).click();
  await expect(page.getByText('您的藥物清單有變動，有些藥已經更新，所以還沒有儲存。請按那個藥再看一次，確認後再按儲存。')).toBeVisible();
  await expect(card(page, 1).getByText(WAITS)).toBeVisible();
  await open(page, 1);
  await expect(card(page, 1).getByText(/^續藥：這個藥已在您的清單中/)).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('no list read before saving, no save: a ticked renewal stays ticked and nothing is posted', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, (read) => (read === 1 ? [gastroInList()] : 500));
  await scanPaper(page);

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(page.getByText(/^無法讀取您的藥物清單，沒辦法確認這些藥是不是已經在清單中/)).toBeVisible();
  await expect(card(page, 1).getByText(RENEWED)).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('a list that can never be read saves nothing', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
  await listReads(page, () => 500);
  await scanPaper(page);

  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(page.getByText(/^無法讀取您的藥物清單/)).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.renewPosts).toHaveLength(0);
});

test('a second load whose read fails keeps the list read before', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  const reads = await listReads(page, (read) => (read === 1 ? [gastroInList()] : 500));
  await page.goto('/scan');
  await page.getByRole('button', { name: '現在檢查', exact: true }).click();
  await change(page, /^藥物名稱/);
  await page.getByLabel('藥物名稱').fill('SOMETHING ELSE');
  await changed(page);
  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByRole('button', { name: RENEW })).toBeVisible();
  // The same list opened again: its cards are made anew, and the list cannot be read this time.
  await page.getByText('其他選項').click();
  await page.getByRole('button', { name: '重新拍一張' }).click();
  await page.getByRole('button', { name: '不拍了' }).click();
  await page.getByRole('button', { name: '現在檢查', exact: true }).click();
  await expect.poll(reads).toBe(2);
  await expect(card(page, 0).getByRole('heading', { name: 'VITACOBAL CAPSULES 0', exact: true })).toBeVisible();
  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByRole('button', { name: RENEW })).toBeVisible();
  await checkAll(page);
  await expect(card(page, 1).getByText(WAITS)).toBeVisible();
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
  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByText(`上次補藥：${day(isoDaysAgo(15))}`)).toBeVisible();
  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(page.getByText('已將 3 種藥物加入我的藥物。')).toBeVisible();

  const before = supplyReads;
  await page.getByRole('button', { name: '現在檢查', exact: true }).click();   // the LINE list of the same paper
  await checkAll(page, { until: 1 });
  await expect(card(page, 1).getByText(`上次補藥：${day(isoDaysAgo(0))}`)).toBeVisible();
  expect(supplyReads).toBeGreaterThan(before);
});

test('a check-first card shows each value the confirmed renewal replaces, and none it keeps', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [gastroInList({
    dose_form: 'liquid', dosage: '5mg',
    schedule_time: JSON.stringify({ ...SIX(['morning', 'noon', 'night']), weekdays: [1, 3, 5] }),
  })]);
  await scanPaper(page);

  await checkAll(page, { until: 1 });
  const renewal = card(page, 1);
  await expect(renewal.getByText(/^續藥前請先檢查：/)).toBeVisible();
  await expect(renewal.getByText('劑型：原本是「液體」，會改成「錠劑／膠囊」。')).toBeVisible();
  // The card's strength is empty, so the server keeps 5mg: no strength line.
  await expect(renewal.getByText(/^劑量：/)).toHaveCount(0);
  await expect(renewal.getByText('服藥的星期不變（只在指定的星期服用）。')).toBeVisible();
  await expect(renewal.getByText(/這包 15 次/)).toHaveCount(0);   // a tablet card says pills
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

  await checkAll(page, { renew: [1] });
  await saveButton(page, 3).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  await expect(page.getByText('已加入我的藥物')).toHaveCount(2);
  await saveButton(page, 1).click();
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
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  await expect(page.getByText('database unavailable')).toHaveCount(0);   // the server's text stays in the console
  await expect(page.getByText('已加入我的藥物')).toHaveCount(2);
  await saveButton(page, 1).click();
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
const FROM_LINE = `3 種藥，${clock(LINE_AT)} 傳來`;

test('a LINE list shows and opens into cards', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });   // a phone: the cards come below the camera box
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [lineDraft()]);
  await page.goto('/scan');
  await expect(page.getByText(FROM_LINE)).toBeVisible();
  await expect(onCheck(page)).toHaveCount(0);
  await page.getByRole('button', { name: '現在檢查', exact: true }).click();
  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();
  await expect(page.getByAltText('處方照片')).toHaveCount(0);   // the photo is never kept: no preview
  // Opening scrolls the cards up to just below the sticky phone header, so the press visibly did something.
  const belowHeader = async () => {
    const header = await page.locator('header').first().boundingBox();
    const heading = await page.getByRole('heading', { name: '第 1 種，共 3 種' }).boundingBox();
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
    await page.getByRole('button', { name: '現在檢查', exact: true }).click();
    await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();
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
  await expect(page.getByText(`1 種藥，${clock(LINE_AT)} 傳來`)).toBeVisible();
  await expect(page.getByText('有 1 份來自 LINE 的藥單')).toBeVisible();
  // The app starts in Traditional Chinese (i18n.ts sets lng), so switch to English.
  await page.getByRole('button', { name: '中文' }).first().click();
  await expect(page.getByText(`1 medicine, sent at ${clock(LINE_AT)}`)).toBeVisible();
});

test('saving every card marks the LINE list saved', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [lineDraft()]);
  await page.goto('/scan');
  await page.getByRole('button', { name: '現在檢查', exact: true }).click();
  await checkAll(page);
  await saveButton(page, 3).click();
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
  await page.getByRole('button', { name: '現在檢查', exact: true }).click();
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  expect(state.lineSaved).toEqual([]);
  await expect(page.getByText(FROM_LINE)).toBeVisible();
  // Retrying the failed card finishes the list.
  await saveButton(page, 1).click();
  await expect.poll(() => state.lineSaved).toEqual([lineDraft().id]);
});

// ── One LINE photo is one session: the dashboard announces it, the Scan page edits, saves or discards it ──

/** Removes the medicine on screen from its LINE list. */
async function removeThis(page: Page, n: number) {
  if (!(await page.getByRole('button', { name: /^從這份清單移除/ }).isVisible())) await page.getByText('其他選項').click();
  await page.getByRole('button', { name: `從這份清單移除第 ${n} 個藥物` }).click();
}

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
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();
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
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();
  await checkAll(page, { until: 1 });
  await removeThis(page, 2);
  await expect(page.getByRole('heading', { name: '第 2 種，共 2 種' })).toBeVisible();
  await expect(card(page, 1).getByRole('heading', { name: 'OTOMYX OTIC DROPS.' })).toBeVisible();

  await checkAll(page);
  await page.getByRole('button', { name: '新增一種藥' }).click();
  await expect(page.getByRole('heading', { name: '第 3 種，共 3 種' })).toBeVisible();
  await expect(page.getByLabel('藥物名稱')).toHaveValue('');
  // An empty card cannot be saved: nothing is posted and the list stays open.
  await expect(onCheck(page).getByRole('button', { name: YES })).toHaveCount(0);
  await page.getByRole('button', { name: '回到清單' }).click();
  await saveButton(page, 3).click();
  await expect(page.getByRole('alert')).toBeVisible();
  expect(state.medicationPosts).toHaveLength(0);
  await open(page, 2);
  await removeThis(page, 3);

  await saveButton(page, 2).click();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  expect(state.medicationPosts.map((post) => post.name)).toEqual(['VITACOBAL CAPSULES 0', 'OTOMYX OTIC DROPS.']);
  await expect(page.getByRole('button', { name: '全部刪除' })).toHaveCount(0);   // the session is over
});

test('Discard all asks first, then ends the session and saves nothing', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();

  await page.getByText('其他選項').click();
  await page.getByRole('button', { name: '全部刪除' }).click();
  await expect(page.getByRole('dialog', { name: '要刪除這份 LINE 清單嗎？' })).toContainText('清單裡還沒儲存的藥不會加入，您現有的藥物不受影響。');
  await expect(page.getByRole('button', { name: '保留清單' })).toBeFocused();
  if (process.env.SCAN_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.SCAN_SCREENSHOTS}/scan-line-discard-phone.png`, fullPage: true });
  }
  await page.getByRole('button', { name: '保留清單' }).click();
  expect(state.lineDiscarded).toEqual([]);
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();

  await page.getByRole('button', { name: '全部刪除' }).click();
  await page.getByRole('button', { name: '是，刪除' }).click();
  await expect.poll(() => state.lineDiscarded).toEqual([openDraft().id]);
  await expect(onCheck(page)).toHaveCount(0);
  await expect(page.getByRole('button', { name: '打開相機' })).toBeVisible();
  await expect(page.getByText(FROM_LINE)).toHaveCount(0);
  expect(state.medicationPosts).toHaveLength(0);
  expect(state.lineSaved).toEqual([]);
});

test('a fresh camera scan has no Remove, Add a medicine or Discard all', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await scanPaper(page);
  await expect(page.getByText('找到 3 種藥物')).toBeVisible();
  await page.getByText('其他選項').click();
  await expect(page.getByRole('button', { name: '重新拍一張' })).toBeVisible();
  for (const step of ['check', 'save']) {
    if (step === 'save') await checkAll(page);
    await expect(page.getByRole('button', { name: /從這份清單移除/ })).toHaveCount(0);
    await expect(page.getByRole('button', { name: '新增一種藥' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: '全部刪除' })).toHaveCount(0);
  }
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
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem('medcare.lineDraftWanted'))).toBeNull();
});

test('a link to a LINE list that is already over says so', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));   // no list waits any more
  await page.goto('/scan?line=11111111-1111-4111-8111-111111111111');
  await expect(page.getByRole('alert')).toHaveText('這張 LINE 照片已無法開啟，可能已過期、已加入或已刪除。');
  await expect(onCheck(page)).toHaveCount(0);
});

test('Discard all on a list that ended on LINE meanwhile closes it and says so', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();
  state.lineSaved.push(openDraft().id);   // Save all was pressed on LINE meanwhile
  await page.getByText('其他選項').click();
  await page.getByRole('button', { name: '全部刪除' }).click();
  await page.getByRole('button', { name: '是，刪除' }).click();
  await expect(page.getByRole('alert')).toHaveText('這張 LINE 照片已無法開啟，可能已過期、已加入或已刪除。');
  await expect(onCheck(page)).toHaveCount(0);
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
  await checkAll(page);
  await saveButton(page, 3).click();
  await expect(page.getByText('這個藥物無法儲存，請檢查內容後再試一次。')).toBeVisible();
  expect(state.lineSaved).toEqual([]);
  await open(page, 0);
  await removeThis(page, 1);                                                          // the failed one
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  expect(state.medicationPosts).toHaveLength(2);
});

test('Discard all without an answer can be left; when the answer comes after all, the list is gone', async ({ page }) => {
  await page.clock.install();
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  let release = () => undefined as void;
  await page.route('**/api/line-drafts/*/discard', async route => {
    await new Promise<void>(resolve => { release = resolve; });
    return route.fallback();
  });
  await page.goto(`/scan?line=${openDraft().id}`);
  await page.getByText('其他選項').click();
  await page.getByRole('button', { name: '全部刪除' }).click();
  await page.getByRole('button', { name: '是，刪除' }).click();
  await expect(page.getByRole('button', { name: '保留清單' })).toBeDisabled();
  await page.clock.fastForward(11_000);
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('還沒收到回覆');
  await page.getByRole('dialog').getByRole('button', { name: '關閉' }).click();
  await expect(page.getByRole('heading', { name: '第 1 種，共 3 種' })).toBeVisible();   // the page can be used again
  await expect(page.getByRole('button', { name: '全部刪除' })).toBeEnabled();
  release();
  await expect(onCheck(page)).toHaveCount(0);
  await expect(page.getByRole('button', { name: '打開相機' })).toBeVisible();
});

test('a save and "discard all" never cross: the question stands over the save button, and while saving it cannot be asked', async ({ page }) => {
  await seedSession(page);
  const state = await mockApi(page, receiptScan(isoDaysAgo(0)), [], [openDraft()]);
  await page.goto(`/scan?line=${openDraft().id}`);
  await checkAll(page);
  await page.getByRole('button', { name: '全部刪除' }).click();
  await expect(page.getByRole('button', { name: '是，刪除' })).toBeVisible();
  await expect(saveButton(page, 3).click({ timeout: 800 })).rejects.toThrow();   // behind the window
  expect(state.medicationPosts).toHaveLength(0);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);

  let store = () => {};
  const held = new Promise<void>((resolve) => { store = resolve; });
  await page.route('**/api/medications', async (route) => {
    if (route.request().method() === 'POST') await held;
    return route.fallback();
  });
  await saveButton(page, 3).click();
  await expect(page.getByRole('button', { name: '全部刪除' })).toBeDisabled();
  store();
  await expect.poll(() => state.lineSaved).toEqual([openDraft().id]);
  expect(state.lineDiscarded).toEqual([]);
});

test('an added medicine does not inherit a past use-before date from the photo', async ({ page }) => {
  await seedSession(page);
  const old = { ...openDraft(), result: { ...receiptScan(isoDaysAgo(0)), use_before: isoDaysAgo(30) } };
  await mockApi(page, receiptScan(isoDaysAgo(0)), [], [old]);
  await page.goto(`/scan?line=${old.id}`);
  await checkAll(page);
  await page.getByRole('button', { name: '新增一種藥' }).click();
  await expect(page.getByRole('heading', { name: '第 4 種，共 4 種' })).toBeVisible();
  await expect(page.getByText('最後服藥日已經過了。請修改或清除日期後再加入。')).toHaveCount(0);
  await expect(page.getByText(/^療程已結束：/)).toHaveCount(0);
  await expect(question(page)).toContainText('這個藥叫什麼名字？');          // it can be filled in
});

test('on Kebbi\'s screen: opening the camera, taking the picture and having it read need no scrolling, and the whole picture is shown', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 540 });
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/scan');
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  await expect(button('打開相機')).toBeInViewport({ ratio: 1 });
  await button('打開相機').click();
  const video = page.locator('video');
  for (const part of [page.getByText('把整個藥袋放進框裡'), video, button('拍照'), button('換鏡頭'), button('不拍了')]) await expect(part).toBeInViewport({ ratio: 1 });
  const { width, height } = (await video.boundingBox())!;
  expect(width / height).toBeCloseTo(4 / 3, 1);   // the shape of its camera: nothing of the picture is outside the frame
  await button('拍照').click();
  for (const part of [page.getByRole('img', { name: '藥袋照片' }).or(page.locator('main img')).first(), button('清楚，開始讀'), button('重拍')]) await expect(part).toBeInViewport({ ratio: 1 });
});

test('on Kebbi no picture can be chosen, and a camera that does not open sends to the phone', async ({ page }) => {
  await page.addInitScript(() => { Object.assign(window, { Kebbi: { state: () => 'ready', connect: () => true } }); });   // its app gives the pages this, and opens no file chooser
  await seedSession(page);
  await page.addInitScript(() => { navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('no', 'NotAllowedError')); });
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/scan');
  await page.getByRole('button', { name: '打開相機' }).click();
  await expect(page.getByRole('alert')).toHaveText('相機打不開，請再試一次。還是不行的話，請用手機掃描。');
  await expect(page.getByRole('button', { name: '選一張拍好的照片' })).toHaveCount(0);
  await expect(page.locator('input[type=file]')).toHaveCount(0);
});

test('on Kebbi, which has one camera, there is none to change to', async ({ page }) => {
  await page.addInitScript(() => { Object.assign(window, { Kebbi: { state: () => 'ready', connect: () => true } }); });
  await seedSession(page);
  await mockApi(page, receiptScan(isoDaysAgo(0)));
  await page.goto('/scan');
  await page.getByRole('button', { name: '打開相機' }).click();
  await expect(page.getByRole('button', { name: '不拍了' })).toBeVisible();
  await expect(page.getByRole('button', { name: '換鏡頭' })).toHaveCount(0);
});

for (const [where, size] of [['on Kebbi\'s screen', { width: 1024, height: 540 }], ['on a phone', { width: 390, height: 844 }]] as const) {
  test(`a shaking finger ${where}: the second tap neither reads a photo nobody looked at, nor saves a list nobody read`, async ({ page }) => {
    await page.setViewportSize(size);
    await seedSession(page);
    const state = await mockApi(page, receiptScan(isoDaysAgo(0)));
    const read: string[] = [];
    page.on('request', (request) => { if (request.url().includes('/api/ocr/parse')) read.push(request.url()); });
    /** Presses the button, and at once the one that comes up. */
    const both = (first: string, next: string) => page.evaluate(async ([one, two]) => {
      const named = (words: string) => [...document.querySelectorAll('button')].find((button) => new RegExp(words).test(button.textContent!));
      named(one)!.click();
      for (let i = 0; i < 40 && !named(two); i += 1) await new Promise((done) => { setTimeout(done, 10); });
      named(two)!.click();
      await new Promise((done) => { setTimeout(done, 100); });
    }, [first, next] as const);
    await page.goto('/scan');
    await page.getByRole('button', { name: '打開相機' }).click();
    await expect(page.getByRole('button', { name: '拍照', exact: true })).toBeEnabled();
    await both('^拍照$', '^清楚，開始讀$');
    expect(read).toEqual([]);
    await expect(page.getByRole('button', { name: '重拍' })).toBeEnabled();
    await both('^重拍$', '^不拍了$');
    await expect(page.getByRole('button', { name: '拍照', exact: true })).toBeVisible();   // the camera is still open
    await page.getByRole('button', { name: '拍照', exact: true }).click();
    await page.getByRole('button', { name: '清楚，開始讀' }).click();                // after the pause it reads
    await expect.poll(() => read.length).toBe(1);
    await checkAll(page, { until: 2 });
    await answerAll(page);
    const last = onCheck(page).getByRole('button', { name: YES });
    await expect(last).toBeEnabled();                                                 // it has its own pause
    await both(`^${(await last.textContent())!.trim()}$`, '^儲存 3 種藥$');
    expect(state.medicationPosts).toEqual([]);
    await saveButton(page, 3).click();
    await expect.poll(() => state.medicationPosts.length).toBe(3);
  });
}
