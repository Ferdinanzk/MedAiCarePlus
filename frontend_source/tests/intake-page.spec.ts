import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';

// The camera page (API mocked, the vision worker replaced): every word in the page's language, and no text that claims
// the camera sees more than a hand moving to a mouth.

const NOW = Date.now();                                                             // one moment: doses of the same time have the same time
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();
const dose = (id: number, name: string, status: string, more = {}) => ({
  id, med_id: id, name, dosage: null, status, pills_remaining: 24, units_per_dose: 1, scheduled_time: at(-5),
  due_from: at(-30), expires_at: at(180), warning: null, ...more,
});
const DAY = [dose(1, '脈優錠', 'pending'), dose(2, '鋅', 'taken'), dose(3, '維他命', 'missed', { pills_remaining: 0 }), dose(4, '鈣片', 'skipped'),
  dose(5, '魚油', 'pending_confirmation'), dose(6, '胃藥', 'pending', { due_from: at(60), scheduled_time: at(90) }),
  dose(7, '魚肝油', 'missed', { scheduled_time: at(-300), expires_at: at(-30) })];
const session = (more: object) => ({ session_id: 's', generation: 'g', name: '王秀英', intk_id: 1, frame_seq: 1,
  identity_status: 'searching', identity_distance: null, emotion: null, detector: null, candidate: null, recorded: null, ...more });

type Answer = { status?: number; json: unknown };

async function open(page: Page, options: { path?: string; refusal?: object; camera?: 'denied'; recent?: object[]; unread?: boolean; day?: object[]; clock?: boolean; beside?: object } = {}) {
  const held: Record<string, Promise<Answer | undefined>[]> = {};
  const own = { status: session({}), frame: 1, works: !options.unread, sent: [] as string[], day: options.day ?? DAY, recent: options.recent ?? [],
    recentWorks: true,
    /** The next request to this path waits; the answer it gets is given when it is let go (without one: the usual one, as it is then). */
    held,
    hold(path: string) {
      let letGo: (answer?: Answer) => void = () => {};
      (held[path] ??= []).push(new Promise(done => { letGo = done; }));
      return (answer?: Answer) => letGo(answer);
    } };
  const state = (options.beside as typeof own | undefined) ?? own;                   // a second page at the same server
  let dose = 1;
  if (options.clock) await page.clock.install({ time: new Date() });                 // runs on by itself, and can be put forward
  await page.addInitScript(denied => {
    for (const key of ['onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, '1');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: '王秀英', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
    if (denied) navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('Permission denied', 'NotAllowedError'));
    // Every camera picture that was ever asked for, to see whether one still runs.
    const own = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    const streams: MediaStream[] = (window as unknown as { streams: MediaStream[] }).streams = [];
    navigator.mediaDevices.getUserMedia = async wanted => { const stream = await own(wanted); streams.push(stream); return stream; };
    window.Worker = class {
      onmessage: ((event: { data: object }) => void) | null = null;
      postMessage(message: { type: string; frame_seq?: number; generation?: string }) {
        setTimeout(() => this.onmessage?.({ data: message.type === 'init' ? { type: 'ready' } : { type: 'result',
          frame_seq: message.frame_seq, generation: message.generation, timestamp: 1, width: 640, height: 480, faces: [], hands: [], poses: [] } }), 20);
      }
      terminate() { this.onmessage = null; }
    } as unknown as typeof Worker;
  }, options.camera === 'denied');
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() !== 'GET' && !/landmarks|vision/.test(path)) state.sent.push(`${path} ${route.request().postData() ?? ''}`);
    const waits = state.held[path]?.shift();
    const given = waits && await waits;
    if (given) return route.fulfill({ status: given.status ?? 200, json: given.json });
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} } });
    }
    if (path === '/api/medications/today') return state.works ? route.fulfill({ json: state.day }) : route.fulfill({ status: 503, json: {} });
    if (path === '/api/notify/settings') return route.fulfill({ json: { overdose_protection: true } });
    if (path === '/api/reachy/status') return route.fulfill({ json: { paired: true } });
    if (path === '/api/intake/monitor/start' && options.refusal) return route.fulfill({ status: 409, json: options.refusal });
    if (path === '/api/intake/monitor/recent') return state.recentWorks ? route.fulfill({ json: state.recent }) : route.fulfill({ status: 503, json: {} });
    if (path === '/api/intake/monitor/start') {
      dose = (route.request().postDataJSON() as { intk_id: number }).intk_id;
      return route.fulfill({ json: session({ intk_id: dose, generation: `g${state.frame += 1000}`, frame_seq: 0 }) });
    }
    if (path.startsWith('/api/intake/monitor/')) return route.fulfill({ json: { ...state.status, intk_id: dose, frame_seq: state.frame += 1000 } });
    return route.fulfill({ json: [] });
  });
  await page.goto(options.path ?? '/intake');
  return state;
}

const words = async (page: Page) => (await page.locator('main').innerText());
const latin = async (page: Page) => (await words(page)).match(/[A-Za-z]{2,}/g) ?? [];

test('the list, the running camera and its question are all in Chinese, and then all in English', async ({ page }) => {
  const state = await open(page);
  await expect(page.getByRole('heading', { name: '請問您現在要吃哪一種藥？' })).toBeVisible();
  // Due but held back stands open, the rest of the day behind its button; each in the words of the Today page.
  for (const label of ['等待家人確認', '無法服用 — 沒有剩餘藥量']) await expect(page.getByText(label)).toBeVisible();
  await page.getByRole('button', { name: '今天其他的藥（4）' }).click();
  for (const label of ['已服用', '已錯過，請勿補吃', '已跳過，沒有吃', /起可記錄/]) await expect(page.getByText(label)).toBeVisible();
  expect(await latin(page)).toEqual([]);
  await expect(page.getByRole('button', { name: '開啟相機' })).toHaveCount(1);       // only the one that may be taken now
  await page.getByRole('button', { name: '開啟相機' }).click();
  for (const [status, text] of [
    [{}, '正在找您的臉'], [{ identity_status: 'mismatch' }, '認不出這張臉'], [{ identity_status: 'ambiguous' }, '請正對著相機'],
    [{ identity_status: 'new_server_word' }, '正在找您的臉'],
    [{ identity_status: 'verified' }, '等待手部靠近嘴巴的動作'],
    ...[['APPROACHING', '手正靠近嘴巴'], ['AT_MOUTH', '手在嘴巴旁邊'], ['OCCLUDED', '手在臉附近，繼續觀察'], ['WITHDRAWING', '手正離開嘴巴']]
      .map(([stage, said]) => [{ identity_status: 'verified', detector: { stage, decision: '', event_confidence: 0 } }, said]),
    [{ candidate: { event_id: 'e', decision: 'uncertain', confidence: 0.5, ready: true } }, '您吃了這個藥嗎？'],
  ] as [object, string][]) {
    state.status = session(status);
    await expect(page.getByText(text)).toBeVisible();
    expect(await latin(page)).toEqual([]);
  }
  await page.getByRole('button', { name: '中文' }).click();
  await expect(page.getByText('Did you take this medicine?')).toBeVisible();   // the session runs on
  const names = [...DAY.map(item => item.name), '王秀英', '小慈'];
  expect(names.reduce((text, name) => text.replaceAll(name, ''), await words(page))).not.toMatch(/[\u4e00-\u9fff]/);
});

const step = (page: Page) => page.getByRole('list', { name: '記錄服藥的步驟' }).locator('[aria-current=step]');
const records = (sent: string[]) => sent.filter(line => /record|outcome|undo/.test(line));

test('the steps follow the session, and the camera is called on only while it is', async ({ page }) => {
  const state = await open(page);
  await expect(step(page)).toHaveText('1. 選藥物');
  await expect(page.getByText('相機沒有開')).toBeVisible();
  const menu = page.getByRole('navigation', { name: '主要導覽' });
  await expect(menu).toBeVisible();
  await page.getByRole('button', { name: '開啟相機' }).click();
  await expect(step(page)).toHaveText('2. 相機觀察');
  await expect(menu).toHaveCount(0);   // one wrong tap would end the watching; the way back at the top stays
  await expect(page.getByRole('link', { name: '回首頁' })).toBeVisible();
  await expect(page.getByText('相機開著')).toBeVisible();
  state.status = session({ candidate: { event_id: 'e', decision: 'uncertain', confidence: 0.5, ready: true } });
  await expect(step(page)).toHaveText('3. 確認服藥');
  await page.getByRole('button', { name: '有，吃了' }).click();
  expect(records(state.sent)).toEqual([expect.stringContaining('"outcome":"taken_confirmed"')]);
  state.status = session({ recorded: { event_id: 'e', status: 'taken' } });
  await expect(step(page)).toHaveText('4. 已記錄');
  await expect(page.getByRole('heading', { name: '已記錄這次服藥' })).toBeVisible();
  await expect(menu).toBeVisible();
  await expect(page.getByRole('link', { name: '看今天的藥' })).toHaveAttribute('href', '/today');
  await page.getByRole('button', { name: '記錄別的藥' }).click();
  await expect(step(page)).toHaveText('1. 選藥物');
  await expect(page.getByText('相機沒有開')).toBeVisible();
});

test('"I have taken it" asks once more, and only the second answer records', async ({ page }) => {
  const state = await open(page, { path: '/intake?intake=1&start=1' });
  const taken = page.getByRole('button', { name: '我已經吃藥了' });
  await taken.click();
  await expect(page.getByRole('heading', { name: '您吃了這個藥嗎？' })).toBeVisible();
  await page.getByRole('button', { name: '還沒，回到相機' }).click();
  await expect(taken).toBeVisible();
  expect(records(state.sent)).toEqual([]);
  await taken.click();
  state.day = DAY.map(one => (one.id === 1 ? { ...one, status: 'taken', taken_at: at(-3) } : one));
  await page.getByRole('button', { name: '有，吃了' }).click();
  await expect(page.getByRole('heading', { name: '已記錄這次服藥' })).toBeVisible();
  await expect(page.getByText(/^已服用，\d\d:\d\d 吃的$/)).toBeVisible();
  expect(records(state.sent)).toEqual(['/api/intake/record {"intk_id":1,"detection_method":"manual"}']);
});

test('the last record names its medicine and its day, and is taken back only after a question', async ({ page }) => {
  const state = await open(page, { recent: [{ event_id: 'old', intk_id: 2, recorded_at: at(-60 * 26) }] });
  const last = page.getByRole('region', { name: '上一次用相機記錄的藥' });
  await expect(last).toContainText('鋅');
  await expect(last).toContainText(new Date(NOW - 26 * 3_600_000).toLocaleDateString('zh-TW', { month: 'long', day: 'numeric' }));
  await last.getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  const asks = page.getByRole('dialog', { name: '真的沒有吃嗎？' });
  await expect(asks).toContainText('鋅');
  await asks.getByRole('button', { name: '有吃，保留紀錄' }).click();
  expect(records(state.sent)).toEqual([]);
  await last.getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  state.recent = [];                                                                // the server names no record that was taken back
  await asks.getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  await expect(last).toHaveCount(0);
  expect(records(state.sent)).toEqual(['/api/intake/monitor/undo {"event_id":"old"}']);
});

test('a list that cannot be read never looks like a day without medicines', async ({ page }) => {
  const state = await open(page, { unread: true });
  await expect(page.getByRole('alert')).toContainText('無法載入您的藥，請再試一次。');
  await expect(page.getByText('今天沒有排定的藥。')).toHaveCount(0);
  state.works = true;
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(page.getByRole('button', { name: '開啟相機' })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
});

// ---- The second review of 20 Dec 2026: one record, its own time and its own undo, also when an answer is late ----

const clock = (minutes: number) => new Date(at(minutes)).toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const taken = (minutes: number, day: typeof DAY = DAY) => day.map(one => (one.id === 1 ? { ...one, status: 'taken', taken_at: at(minutes), pills_remaining: 23 } : one));
const TWO = [dose(1, '脈優錠', 'pending'), dose(8, '庫魯化', 'pending'), dose(2, '鋅', 'taken')];
const openCamera = (page: Page, name: string) => page.getByRole('article', { name }).getByRole('button', { name: '開啟相機' }).click();
const liveCameras = (page: Page) => page.evaluate(() => (window as unknown as { streams: MediaStream[] }).streams
  .flatMap(stream => stream.getTracks()).filter(track => track.readyState === 'live').length);
const recordedNow = { recorded: { event_id: 'e', status: 'taken' } };
const asked = { candidate: { event_id: 'e', decision: 'uncertain', confidence: 0.5, ready: true } };
const recording = (page: Page, name: string) => expect(page.getByRole('article').filter({ hasText: '正在記錄的藥物' })).toContainText(name);

test('review 1: an old answer about the last record never puts its time or its undo on the dose that was just recorded', async ({ page }) => {
  const other = { event_id: 'other', intk_id: 2, recorded_at: at(-200) };
  const state = await open(page, { recent: [other], day: TWO });
  await expect(page.getByRole('region', { name: '上一次用相機記錄的藥' })).toContainText('鋅');
  await page.getByRole('article', { name: '庫魯化' }).getByRole('button', { name: '其他選擇' }).click();
  const late = state.hold('/api/intake/monitor/recent');
  await page.getByRole('button', { name: '跳過 庫魯化' }).click();                     // reads the list and the last record again
  await expect.poll(() => state.sent.some(line => line.includes('skipped'))).toBe(true);
  await openCamera(page, '脈優錠');
  state.day = taken(-1, TWO);
  state.recent = [{ event_id: 'e', intk_id: 1, recorded_at: at(-1) }, other];
  state.status = session(recordedNow);
  const card = page.getByRole('article').filter({ hasText: '已記錄這次服藥' });
  await expect(card).toContainText('脈優錠');
  await card.getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  const asks = page.getByRole('dialog', { name: '真的沒有吃嗎？' });
  const again = state.hold('/api/intake/monitor/recent');                           // nothing puts it right behind the test's back
  late({ json: [other] });                                                          // the old answer arrives while the question stands
  await expect(card).toContainText(`已服用，${clock(-1)} 吃的`);
  await page.waitForTimeout(400);
  await expect(card).not.toContainText(clock(-200));
  await expect(asks).toContainText('脈優錠');
  await expect(asks).not.toContainText('鋅');
  await asks.getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  await expect.poll(() => records(state.sent)).toEqual(['/api/intake/monitor/undo {"event_id":"e"}']);
  again();
});

for (const how of ['the camera', 'the person']) {
  test(`review 2: a dose recorded by ${how} says the saved time, and no time until it is known`, async ({ page }) => {
    const state = await open(page, { path: '/intake?intake=1&start=1' });
    await expect(step(page)).toHaveText('2. 相機觀察');
    const reads = state.hold('/api/medications/today');
    state.day = taken(-17);
    if (how === 'the camera') state.status = session(recordedNow);
    else {
      await page.getByRole('button', { name: '我已經吃藥了' }).click();
      await page.getByRole('button', { name: '有，吃了' }).click();
    }
    const card = page.getByRole('article').filter({ hasText: '已記錄這次服藥' });
    await expect(card.getByText('已服用', { exact: true })).toBeVisible();
    await expect(card).not.toContainText(/\d\d:\d\d|剩/);
    reads();
    await expect(card.getByText(`已服用，${clock(-17)} 吃的`)).toBeVisible();
    await expect(card).toContainText('剩 23 顆');
  });
}

test('review 3: the camera can be stopped in every step, also while a question is open or its answer failed', async ({ page }) => {
  const state = await open(page, { path: '/intake?intake=1&start=1' });
  const stop = page.getByRole('button', { name: /關掉相機/ });
  await expect(stop).toHaveCount(1);
  state.status = session(asked);
  await expect(page.getByRole('heading', { name: '您吃了這個藥嗎？' })).toBeVisible();
  await expect(stop).toHaveCount(1);
  state.hold('/api/intake/monitor/outcome')({ status: 409, json: { detail: 'something else' } });
  await page.getByRole('button', { name: '有，吃了' }).click();
  await expect(page.getByRole('alert')).toHaveText('您的回答沒有存好，請再試一次。');
  await stop.click();
  await expect(step(page)).toHaveText('1. 選藥物');
  await expect.poll(() => liveCameras(page)).toBe(0);
  expect(state.sent.filter(line => line.startsWith('/api/intake/monitor/end'))).toHaveLength(1);
  state.status = session(recordedNow);
  await page.getByRole('button', { name: '開啟相機' }).click();
  await expect(step(page)).toHaveText('4. 已記錄');
  await expect(stop).toHaveCount(1);
});

test('review 4: when the earlier records cannot be read, one sentence says so and the medicines stay usable', async ({ page }) => {
  const state = await open(page);
  state.recentWorks = false;
  await page.reload();
  await expect(page.getByText('以前用相機記錄的，現在讀不到。')).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await page.getByRole('button', { name: '開啟相機' }).click();
  await expect(step(page)).toHaveText('2. 相機觀察');
});

test('late: a session that the server opens after "stop" is closed again, and no camera runs behind the list', async ({ page }) => {
  const state = await open(page, { day: TWO });
  const late = state.hold('/api/intake/monitor/start');
  await openCamera(page, '脈優錠');
  await page.getByRole('button', { name: /關掉相機/ }).click();
  await expect(step(page)).toHaveText('1. 選藥物');
  late();
  await expect.poll(() => state.sent.filter(line => line.startsWith('/api/intake/monitor/end')).length).toBe(1);
  await openCamera(page, '庫魯化');                                                   // waits until it can be pressed again
  await recording(page, '庫魯化');
  await expect.poll(() => liveCameras(page)).toBe(1);
});

test('late: the answer of a dose one has left neither ends the next session nor shows its success there', async ({ page }) => {
  const state = await open(page, { day: TWO });
  await openCamera(page, '脈優錠');
  await page.getByRole('button', { name: '我已經吃藥了' }).click();
  const late = state.hold('/api/intake/record');
  await page.getByRole('button', { name: '有，吃了' }).click();
  await page.getByRole('button', { name: /關掉相機/ }).click();
  await openCamera(page, '庫魯化');
  await recording(page, '庫魯化');
  state.day = TWO.map(one => (one.id === 1 ? { ...one, status: 'taken', taken_at: at(-1) } : one));
  late({ json: { success: true } });
  await page.waitForTimeout(400);
  await recording(page, '庫魯化');
  await expect(page.getByText('已記錄這次服藥')).toHaveCount(0);
  await page.getByRole('button', { name: /關掉相機/ }).click();
  await expect(page.getByRole('article', { name: '庫魯化' })).toBeVisible();
  await expect(page.getByRole('article', { name: '脈優錠' })).toHaveCount(0);         // recorded: it is not offered again
});

test('late: an answer that was not saved is said with the name of its medicine, and the next session runs on', async ({ page }) => {
  const state = await open(page, { day: TWO });
  state.status = session(asked);
  await openCamera(page, '脈優錠');
  const late = state.hold('/api/intake/monitor/outcome');
  await page.getByRole('button', { name: '有，吃了' }).click();
  await page.getByRole('button', { name: /關掉相機/ }).click();
  state.status = session({});
  await openCamera(page, '庫魯化');
  await recording(page, '庫魯化');
  late({ status: 409, json: { detail: 'dose_too_soon', med_name: '脈優錠', reply: '脈優錠請先不要再吃。', language: 'zh-TW', next_allowed_at: at(60) } });
  await expect(page.getByRole('alert')).toHaveText('脈優錠：脈優錠請先不要再吃。');
  await recording(page, '庫魯化');
  expect(state.sent.filter(line => line.startsWith('/api/intake/monitor/end'))).toHaveLength(1);   // only the first one's
});

test('late: taking back an earlier record leaves a session that has begun since alone', async ({ page }) => {
  const state = await open(page, { recent: [{ event_id: 'old', intk_id: 2, recorded_at: at(-200) }] });
  await page.getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  const late = state.hold('/api/intake/monitor/undo');
  await page.getByRole('dialog').getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  await page.getByRole('button', { name: '開啟相機' }).click();
  await recording(page, '脈優錠');
  late({ json: { event_id: 'old', status: 'rejected' } });
  await page.waitForTimeout(400);
  await recording(page, '脈優錠');
  expect(state.sent.some(line => line.startsWith('/api/intake/monitor/end'))).toBe(false);
});

test('late: a dose the server prepared after another one was chosen does not open a second session', async ({ page }) => {
  const late = { json: { ...dose(9, '普拿疼', 'pending'), med_id: 9 } };
  const state = await open(page);
  const letGo = state.hold('/api/medications/9/intake-now');
  await page.goto('/intake?med=9&start=1');
  await expect.poll(() => state.sent.some(line => line.includes('intake-now'))).toBe(true);
  const start = state.hold('/api/intake/monitor/start');
  await openCamera(page, '脈優錠');
  letGo(late);
  await page.waitForTimeout(400);
  start();
  await recording(page, '脈優錠');
  expect(state.sent.filter(line => line.startsWith('/api/intake/monitor/start'))).toEqual(['/api/intake/monitor/start {"intk_id":1}']);
});

test('late: a dose that is being skipped cannot be started; another one can, and the list never offers the first again', async ({ page }) => {
  const state = await open(page, { day: TWO });
  const card = page.getByRole('article', { name: '脈優錠' });
  await card.getByRole('button', { name: '其他選擇' }).or(card.getByRole('button', { name: '這次不吃' })).first().click();
  const late = state.hold('/api/medications/intake/1');
  await page.getByRole('button', { name: '跳過 脈優錠' }).click();
  await expect(card).toContainText('正在查看紀錄…');
  await expect(card.getByRole('button')).toHaveCount(0);
  await expect(page.getByRole('article', { name: '庫魯化' }).getByRole('button', { name: '開啟相機' })).toBeEnabled();
  state.day = TWO.map(one => (one.id === 1 ? { ...one, status: 'skipped' } : one));
  late({ json: { success: true } });
  await expect(card).toHaveCount(0);
});

test('a skip that comes too late says that the dose was taken, and the dose is not offered any more', async ({ page }) => {
  const state = await open(page, { day: TWO });
  const card = page.getByRole('article', { name: '脈優錠' });
  await card.getByRole('button', { name: '這次不吃' }).click();
  const answer = state.hold('/api/medications/intake/1');
  await page.getByRole('button', { name: '跳過 脈優錠' }).click();
  state.day = taken(-1, TWO);                                                       // 小慈 recorded it after the page read its list
  answer({ status: 409, json: { detail: 'already_taken' } });
  await expect(page.getByRole('alert')).toHaveText('這次的藥已經記錄吃過了，所以沒有跳過。');
  await expect(card).toHaveCount(0);
  await expect(offered(page, '庫魯化')).toBeEnabled();
});

test('late: a dose the camera recorded in the moment of "stop" is not offered again', async ({ page }) => {
  const state = await open(page, { day: TWO });
  await openCamera(page, '脈優錠');
  await expect(page.getByText('正在找您的臉')).toBeVisible();
  const late = state.hold('/api/intake/monitor/landmarks');
  await page.waitForTimeout(300);                                                   // the next picture is on its way
  await page.getByRole('button', { name: /關掉相機/ }).click();
  const card = page.getByRole('article', { name: '脈優錠' });
  await expect(card).toBeVisible();                                                 // the list was read before the record
  state.day = TWO.map(one => (one.id === 1 ? { ...one, status: 'taken', taken_at: at(-1) } : one));
  late({ json: session(recordedNow) });
  await expect(card).toHaveCount(0);
});

// ---- The rule at the top of Intake.tsx: what became of a dose comes only from the list, read after the newest change ----

const GIVEN_UP = 10_500;                                                             // past lib/api-deadline.ts's end
const offered = (page: Page, name: string) => page.getByRole('article', { name }).getByRole('button', { name: '開啟相機' });
const nobodyKnows = (page: Page) => page.getByText('不知道這次有沒有記錄到。看清楚以前，請先不要再吃。');
const success = (page: Page) => page.getByRole('article').filter({ hasText: '已記錄這次服藥' });
const stopCamera = (page: Page) => page.getByRole('button', { name: /關掉相機/ }).click();
type State = Awaited<ReturnType<typeof open>>;
const skipped = () => TWO.map(one => (one.id === 1 ? { ...one, status: 'skipped' } : one));

const requests = (state: State, path: string) => state.sent.filter(line => line.startsWith(path)).length;

/** Each way to change the first dose: how it is done, what the list says when it was saved, what is said when it was not, and
 *  what the server answers to the same request again when the first one was done (tests/test_dose_requests_db.py). */
const CHANGES = {
  'the answer to the camera': { path: '/api/intake/monitor/outcome', saved: () => taken(-3, TWO), problem: '您的回答沒有存好，請再試一次。', session: true,
    proof: { status: 409, json: { detail: 'Event is not ready for confirmation' } } as Answer,
    async press(page: Page, state: State) {
      state.status = session(asked);
      await openCamera(page, '脈優錠');
      await page.getByRole('button', { name: '有，吃了' }).click();
    } },
  '"I have taken it"': { path: '/api/intake/record', saved: () => taken(-3, TWO), problem: '這次服藥沒有記錄好，請再試一次。', session: true,
    proof: { json: { success: true, intk_id: 1, status: 'taken', changed: false } } as Answer,
    async press(page: Page) {
      await openCamera(page, '脈優錠');
      await page.getByRole('button', { name: '我已經吃藥了' }).click();
      await page.getByRole('button', { name: '有，吃了' }).click();
    } },
  'skipping': { path: '/api/medications/intake/1', saved: skipped, problem: '這次的藥沒有跳過，請再試一次。', session: false,
    proof: { json: { intk_id: 1, status: 'skipped', changed: false } } as Answer,
    async press(page: Page) {
      const card = page.getByRole('article', { name: '脈優錠' });
      await card.getByRole('button', { name: '這次不吃' }).click();
      await card.getByRole('button', { name: '跳過 脈優錠' }).click();
    } },
};

for (const [what, { path, saved, problem, session: inSession, proof, press }] of Object.entries(CHANGES)) {
  for (const end of ['never', 'failed'] as const) {
    /** The first request has no answer; `then` is what has become of the dose when the list is read after it. */
    const lose = async (page: Page, state: State, then: (state: State) => void) => {
      const letGo = state.hold(path);
      await press(page, state);
      await expect.poll(() => requests(state, path)).toBe(1);
      // Nothing can be done with the dose while its answer is missing.
      if (inSession) await expect(page.getByRole('button', { name: '有，吃了' })).toBeDisabled();
      else await expect(offered(page, '脈優錠')).toHaveCount(0);
      then(state);
      if (end === 'never') await page.clock.fastForward(GIVEN_UP);
      else letGo({ status: 502, json: {} });
    };
    const isOver = async (page: Page) => {
      if (inSession) {
        await expect(success(page)).toContainText('脈優錠');
        await expect(success(page)).toContainText(`已服用，${clock(-3)} 吃的`);
        await page.getByRole('button', { name: /記錄別的藥$/ }).click();
      }
      await expect(offered(page, '庫魯化')).toBeEnabled();
      await expect(page.getByRole('article', { name: '脈優錠' })).toHaveCount(0);
      await expect(page.getByRole('alert')).toHaveCount(0);
    };
    const notOffered = async (page: Page) => {
      for (const name of ['有，吃了', '我已經吃藥了']) await expect(page.getByRole('button', { name })).toHaveCount(0);
      await expect(offered(page, '脈優錠')).toHaveCount(0);
    };

    test(`${end}: ${what}, and the list says it was saved: it counts as saved, and is not sent again`, async ({ page }) => {
      const state = await open(page, { day: TWO, clock: true });
      await lose(page, state, () => { state.day = saved(); });
      await isOver(page);
      expect(requests(state, path)).toBe(1);
    });

    test(`${end}, again: ${what}, and the server saves it after the list was read: not offered in between, sent once more, saved`, async ({ page }) => {
      const state = await open(page, { day: TWO, clock: true });
      let answer: ReturnType<State['hold']> = () => {};
      await lose(page, state, () => { answer = state.hold(path); });
      await expect.poll(() => requests(state, path)).toBe(2);                            // the list said "open" before this
      await page.waitForTimeout(300);
      if (inSession) await expect(page.getByRole('button', { name: '有，吃了' })).toBeDisabled();
      else await expect(page.getByRole('article', { name: '脈優錠' })).toContainText('正在查看紀錄…');
      await expect(offered(page, '脈優錠')).toHaveCount(0);
      state.day = saved();                                                            // only now the server has done the first one
      answer(proof);
      await isOver(page);
      const bodies = state.sent.filter(line => line.startsWith(path));
      expect(bodies).toHaveLength(2);
      expect(bodies[1]).toBe(bodies[0]);
    });

    test(`${end}, again: ${what}, and the server refuses the second one: that is said, and the dose is open again`, async ({ page }) => {
      const state = await open(page, { day: TWO, clock: true });
      await lose(page, state, () => { state.hold(path)({ status: 409, json: { detail: 'something else' } }); });
      await expect(page.getByRole('alert')).toHaveText(problem);
      await expect(success(page)).toHaveCount(0);
      if (inSession) {
        await expect(page.getByRole('button', { name: '有，吃了' })).toBeEnabled();
        await stopCamera(page);
      }
      await expect(offered(page, '脈優錠')).toBeEnabled();
      expect(requests(state, path)).toBe(2);
    });

    test(`${end}, again: ${what}, and the second one is lost too: nobody knows, although the list says it is open`, async ({ page }) => {
      const state = await open(page, { day: TWO, clock: true });
      const loseNext = () => state.hold(path)({ status: 504, json: {} });
      await lose(page, state, loseNext);
      await expect(nobodyKnows(page)).toBeVisible();
      await notOffered(page);
      if (inSession) {
        await stopCamera(page);
        await expect(nobodyKnows(page)).toBeVisible();
        await notOffered(page);
      }
      await expect(offered(page, '庫魯化')).toBeEnabled();                            // another medicine can be taken meanwhile
      loseNext();
      await page.getByRole('button', { name: '再看一次' }).click();                   // the list, and the same request once more
      await expect.poll(() => requests(state, path)).toBe(3);
      await expect(page.getByRole('button', { name: '再看一次' })).toBeEnabled();
      await expect(nobodyKnows(page)).toBeVisible();
      await notOffered(page);
      const answer = state.hold(path);
      await page.getByRole('button', { name: '再看一次' }).click();
      await expect.poll(() => requests(state, path)).toBe(4);
      state.day = saved();
      answer(proof);
      await expect(nobodyKnows(page)).toHaveCount(0);
      await expect(offered(page, '庫魯化')).toBeEnabled();
    });

    test(`${end}: ${what}, and the list cannot be read: nobody knows, and it is not offered`, async ({ page }) => {
      const state = await open(page, { day: TWO, clock: true });
      await lose(page, state, () => { state.works = false; });
      const none = async () => {
        await expect(nobodyKnows(page)).toBeVisible();
        for (const name of ['有，吃了', '我已經吃藥了', '開啟相機']) await expect(page.getByRole('button', { name })).toHaveCount(0);
      };
      await none();
      if (inSession) {
        await stopCamera(page);
        await none();
      }
      await page.getByRole('button', { name: '再看一次' }).click();                   // still no list
      await none();
      state.works = true;
      state.day = saved();
      await page.getByRole('button', { name: '再看一次' }).click();
      await expect(offered(page, '庫魯化')).toBeEnabled();
      await expect(page.getByRole('article', { name: '脈優錠' })).toHaveCount(0);
      await expect(nobodyKnows(page)).toHaveCount(0);
    });
  }
}

test('failed: a "no" that was not saved is said, and the question stays', async ({ page }) => {
  const state = await open(page, { day: TWO });
  state.status = session(asked);
  await openCamera(page, '脈優錠');
  state.hold('/api/intake/monitor/outcome')({ status: 502, json: {} });
  state.hold('/api/intake/monitor/outcome')({ status: 409, json: { detail: 'something else' } });
  await page.getByRole('button', { name: '沒有', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('您的回答沒有存好，請再試一次。');
  await expect(page.getByRole('button', { name: '沒有', exact: true })).toBeEnabled();
});

/** A dose the camera recorded, and the press that takes it back. */
async function takeBack(page: Page, state: State) {
  await openCamera(page, '脈優錠');
  state.day = taken(-1, TWO);
  state.status = session(recordedNow);
  await expect(success(page)).toContainText('脈優錠');
  await success(page).getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '沒有吃，取消紀錄' }).click();
}

for (const end of ['never', 'failed'] as const) {
  const UNDO = '/api/intake/monitor/undo';
  const lose = async (page: Page, state: State, then: () => void) => {
    const letGo = state.hold(UNDO);
    await takeBack(page, state);
    await expect.poll(() => requests(state, UNDO)).toBe(1);
    then();
    if (end === 'never') await page.clock.fastForward(GIVEN_UP);
    else letGo({ status: 502, json: {} });
  };

  test(`${end}: taking back, and the list says the dose is open: its card goes and it can be taken`, async ({ page }) => {
    const state = await open(page, { day: TWO, clock: true });
    await lose(page, state, () => { state.day = TWO; });                              // the pictures still say "recorded"
    await expect(offered(page, '脈優錠')).toBeEnabled();
    await expect(success(page)).toHaveCount(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
    expect(requests(state, UNDO)).toBe(1);
  });

  test(`${end}, again: taking back, and the server does it after the list was read: sent once more, then the dose is open`, async ({ page }) => {
    const state = await open(page, { day: TWO, clock: true });
    let answer: ReturnType<State['hold']> = () => {};
    await lose(page, state, () => { answer = state.hold(UNDO); });
    await expect.poll(() => requests(state, UNDO)).toBe(2);                           // the list said "taken" before this
    await page.waitForTimeout(300);
    await expect(page.getByRole('alert')).toHaveCount(0);                             // nothing is claimed yet
    state.day = TWO;
    answer({ json: { event_id: 'e', status: 'rejected', already_corrected: true } });
    await expect(offered(page, '脈優錠')).toBeEnabled();
    await expect(success(page)).toHaveCount(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
  });

  test(`${end}, again: taking back, and the server refuses the second one: that is said, and the dose stays taken`, async ({ page }) => {
    const state = await open(page, { day: TWO, clock: true });
    await lose(page, state, () => { state.hold(UNDO)({ status: 409, json: { detail: 'Dose status changed after this event' } }); });
    await expect(page.getByRole('alert')).toHaveText('紀錄沒有取消，請再試一次。');
    await expect(success(page)).toContainText(`已服用，${clock(-1)} 吃的`);
    await stopCamera(page);
    await expect(page.getByRole('article', { name: '脈優錠' })).toHaveCount(0);
  });

  test(`${end}, again: taking back, and the second one is lost too: neither taken nor open is said, until an answer comes`, async ({ page }) => {
    const state = await open(page, { day: TWO, clock: true });
    await lose(page, state, () => { state.hold(UNDO)({ status: 504, json: {} }); });
    await expect(nobodyKnows(page)).toBeVisible();
    await expect(success(page)).toHaveCount(0);
    await expect(offered(page, '脈優錠')).toHaveCount(0);
    await expect(offered(page, '庫魯化')).toBeEnabled();
    const answer = state.hold(UNDO);
    await page.getByRole('button', { name: '再看一次' }).click();
    await expect.poll(() => requests(state, UNDO)).toBe(3);
    state.day = TWO;
    answer({ json: { event_id: 'e', status: 'rejected', already_corrected: true } });
    await expect(offered(page, '脈優錠')).toBeEnabled();
    await expect(nobodyKnows(page)).toHaveCount(0);
  });

  test(`${end}: taking back, and the list cannot be read: neither taken nor open is said`, async ({ page }) => {
    const state = await open(page, { day: TWO, clock: true });
    await lose(page, state, () => { state.works = false; });
    await expect(nobodyKnows(page)).toBeVisible();
    await expect(success(page)).toHaveCount(0);
    await expect(page.getByRole('button', { name: '開啟相機' })).toHaveCount(0);
  });
}

test('late after taking back: a picture that still says "recorded" does not make the dose taken again', async ({ page }) => {
  const state = await open(page, { day: TWO });
  await openCamera(page, '脈優錠');
  state.day = taken(-1, TWO);
  state.status = session(recordedNow);
  await expect(success(page)).toContainText('脈優錠');
  const late = state.hold('/api/intake/monitor/landmarks');
  await page.waitForTimeout(300);                                                   // the next picture is on its way
  await success(page).getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  state.day = TWO;
  await page.getByRole('dialog').getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  await expect(offered(page, '脈優錠')).toBeEnabled();
  const list = state.hold('/api/medications/today');                                // so that no list can put it right
  late({ json: session(recordedNow) });
  await page.waitForTimeout(400);
  await expect(offered(page, '脈優錠')).toBeEnabled();
  list();
  await expect(offered(page, '脈優錠')).toBeEnabled();
});

test('late after taking back: the first "yes" that is answered only now does not make the dose taken again', async ({ page }) => {
  const state = await open(page, { day: TWO });
  state.status = session(asked);
  const late = state.hold('/api/intake/monitor/outcome');
  await openCamera(page, '脈優錠');
  await page.getByRole('button', { name: '有，吃了' }).click();
  state.day = taken(-1, TWO);
  state.status = session(recordedNow);                                              // the pictures say it first
  await success(page).getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  state.day = TWO;
  await page.getByRole('dialog').getByRole('button', { name: '沒有吃，取消紀錄' }).click();
  await expect(page.getByRole('article', { name: '脈優錠' })).toContainText('正在查看紀錄…');   // one answer is still missing
  late({ json: session(recordedNow) });
  await expect(offered(page, '脈優錠')).toBeEnabled();
  await expect(success(page)).toHaveCount(0);
});

for (const how of ['the answer to the camera', '"I have taken it"'] as const) {
  test(`late after "stop": ${how} is settled by the list, and until then the dose is not offered`, async ({ page }) => {
    const state = await open(page, { day: TWO });
    const late = state.hold(CHANGES[how].path);
    await CHANGES[how].press(page, state);
    await stopCamera(page);
    const card = page.getByRole('article', { name: '脈優錠' });
    await expect(card).toContainText('正在查看紀錄…');
    await expect(card.getByRole('button')).toHaveCount(0);
    await expect(offered(page, '庫魯化')).toBeEnabled();
    state.day = taken(-1, TWO);
    late({ json: session(recordedNow) });
    await expect(card).toHaveCount(0);
    await expect(success(page)).toHaveCount(0);
  });
}

test('never: the end of a session without an answer holds its dose back only for so long', async ({ page }) => {
  const state = await open(page, { day: TWO, clock: true });
  await openCamera(page, '脈優錠');
  await expect(page.getByText('相機開著')).toBeVisible();
  state.hold('/api/intake/monitor/end');
  await stopCamera(page);
  await expect(page.getByRole('article', { name: '脈優錠' })).toContainText('正在查看紀錄…');   // a picture on its way can still record it
  await expect(offered(page, '庫魯化')).toBeEnabled();
  const answer = state.hold('/api/intake/monitor/end');                             // asked again: it waits until no picture can record
  await page.clock.fastForward(GIVEN_UP);
  await expect.poll(() => requests(state, '/api/intake/monitor/end')).toBe(2);
  await expect(page.getByRole('article', { name: '脈優錠' })).toContainText('正在查看紀錄…');
  await expect(offered(page, '脈優錠')).toHaveCount(0);
  answer({ status: 409, json: { detail: 'Session expired or belongs to another account' } });
  await expect(offered(page, '脈優錠')).toBeEnabled();
});

for (const became of ['open', 'taken'] as const) {
  test(`never, again: both ends of a session without an answer: nobody knows, and then the dose is ${became}`, async ({ page }) => {
    const state = await open(page, { day: TWO, clock: true });
    await openCamera(page, '脈優錠');
    await expect(page.getByText('相機開著')).toBeVisible();
    for (let i = 0; i < 2; i += 1) state.hold('/api/intake/monitor/end')({ status: 504, json: {} });
    await stopCamera(page);
    await expect(nobodyKnows(page)).toBeVisible();
    await expect(offered(page, '脈優錠')).toHaveCount(0);
    await expect(offered(page, '庫魯化')).toBeEnabled();
    if (became === 'taken') state.day = taken(-1, TWO);                               // a picture recorded it after all
    await page.getByRole('button', { name: '再看一次' }).click();
    await expect(nobodyKnows(page)).toHaveCount(0);
    await expect(offered(page, '脈優錠')).toHaveCount(became === 'open' ? 1 : 0);
  });
}

test('again: two pages. One records the dose and gets no answer, the other one still shows it and skips it', async ({ page, context }) => {
  const state = await open(page, { day: TWO, clock: true });
  await openCamera(page, '脈優錠');
  await page.getByRole('button', { name: '我已經吃藥了' }).click();
  const other = await context.newPage();
  await open(other, { beside: state });
  await expect(offered(other, '脈優錠')).toBeEnabled();
  for (let i = 0; i < 2; i += 1) state.hold('/api/intake/record')({ status: 504, json: {} });
  await page.getByRole('button', { name: '有，吃了' }).click();
  await expect(nobodyKnows(page)).toBeVisible();
  // The server did it all the same, after both pages had read their list.
  state.day = taken(-1, TWO);
  const card = other.getByRole('article', { name: '脈優錠' });
  await card.getByRole('button', { name: '這次不吃' }).click();
  state.hold('/api/medications/intake/1')({ status: 409, json: { detail: 'already_taken' } });
  await card.getByRole('button', { name: '跳過 脈優錠' }).click();
  await expect(other.getByRole('alert')).toHaveText('這次的藥已經記錄吃過了，所以沒有跳過。');
  await expect(card).toHaveCount(0);
  await page.getByRole('button', { name: '再看一次' }).click();
  await expect(success(page)).toContainText(`已服用，${clock(-1)} 吃的`);
  expect(requests(state, '/api/intake/record')).toBe(2);                            // the list was enough this time
});

test('again: a skip without an answer, and 小慈 recorded the dose meanwhile: it is not undone, and that is said', async ({ page }) => {
  const state = await open(page, { day: TWO });
  state.hold('/api/medications/intake/1')({ status: 502, json: {} });
  state.hold('/api/medications/intake/1')({ status: 409, json: { detail: 'already_taken' } });
  const card = page.getByRole('article', { name: '脈優錠' });
  await card.getByRole('button', { name: '這次不吃' }).click();
  state.day = taken(-1, TWO);
  await card.getByRole('button', { name: '跳過 脈優錠' }).click();
  await expect(page.getByRole('alert')).toHaveText('這次的藥已經記錄吃過了，所以沒有跳過。');
  await expect(card).toHaveCount(0);
  expect(requests(state, '/api/medications/intake/1')).toBe(2);
});

test('never: a camera session that does not open is given up, and the list is read before the dose is offered again', async ({ page }) => {
  const state = await open(page, { day: TWO, clock: true });
  state.hold('/api/intake/monitor/start');
  await openCamera(page, '脈優錠');
  await expect.poll(() => state.sent.some(line => line.includes('/start'))).toBe(true);
  const list = state.hold('/api/medications/today');
  await page.clock.fastForward(GIVEN_UP);
  await expect(page.getByRole('alert')).toHaveText('相機觀察無法開始，請再試一次。');
  await expect(offered(page, '脈優錠')).toHaveCount(0);
  list();
  await expect(offered(page, '脈優錠')).toBeEnabled();
  expect(await liveCameras(page)).toBe(0);
});

test('never: a dose that could not be prepared opens no session', async ({ page }) => {
  const state = await open(page, { clock: true });
  state.hold('/api/medications/9/intake-now');
  await page.goto('/intake?med=9&start=1');
  await expect.poll(() => state.sent.some(line => line.includes('intake-now'))).toBe(true);
  await page.clock.fastForward(GIVEN_UP);
  await expect(page.getByRole('alert')).toHaveText('無法準備這次的藥，請再試一次。');
  expect(state.sent.some(line => line.includes('/start'))).toBe(false);
});

test('never: a picture without an answer does not stop the camera from watching', async ({ page }) => {
  const state = await open(page, { path: '/intake?intake=1&start=1', clock: true });
  await expect(page.getByText('正在找您的臉')).toBeVisible();
  state.hold('/api/intake/monitor/landmarks');
  await page.waitForTimeout(300);
  state.status = session({ identity_status: 'verified' });
  await page.clock.fastForward(GIVEN_UP);
  await expect(page.getByText('等待手部靠近嘴巴的動作')).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);                             // the next pictures arrived
});

test('never: a list that hangs counts as one that cannot be read', async ({ page }) => {
  const state = await open(page, { day: TWO, clock: true });
  await openCamera(page, '脈優錠');
  await page.getByRole('button', { name: '我已經吃藥了' }).click();
  state.hold('/api/intake/record')({ status: 502, json: {} });
  state.hold('/api/intake/record')({ status: 409, json: { detail: 'something else' } });
  state.hold('/api/medications/today');
  await page.getByRole('button', { name: '有，吃了' }).click();
  await expect(page.getByRole('button', { name: '有，吃了' })).toBeDisabled();
  await page.waitForTimeout(300);
  await page.clock.fastForward(GIVEN_UP);
  await expect(nobodyKnows(page)).toBeVisible();
  await page.getByRole('button', { name: '再看一次' }).click();
  await expect(page.getByRole('button', { name: '有，吃了' })).toBeEnabled();        // the list says it is open
});

test('an answer of the server or the browser is said in the page\'s words, never in raw English', async ({ page }) => {
  await open(page, { path: '/intake?intake=1&start=1', refusal: { detail: 'No pills remain for this medication' } });
  await expect(page.getByRole('alert')).toHaveText('無法服用 — 沒有剩餘藥量');
  await page.getByRole('button', { name: '中文' }).click();   // a message on the page follows the language
  await expect(page.getByRole('alert')).toHaveText('Cannot take — no pills left');
});

test('an unknown refusal says which step failed', async ({ page }) => {
  await open(page, { path: '/intake?intake=1&start=1', refusal: { detail: 'Identity or seed 43 emotion model is not ready' } });
  await expect(page.getByRole('alert')).toHaveText('相機觀察無法開始，請再試一次。');
});

test('a blocked camera says what to do', async ({ page }) => {
  await open(page, { path: '/intake?intake=1&start=1', camera: 'denied' });
  await expect(page.getByRole('alert')).toContainText('請在瀏覽器設定中允許相機存取');
});

test('the camera page has the same keys in both languages, and claims nothing about pills', () => {
  const source = readFileSync(new URL('../src/i18n.ts', import.meta.url), 'utf8');
  const blocks = [...source.matchAll(/^ {6}intakePage: \{\r?\n([\s\S]*?)^ {6}\},/gm)].map(match => match[1]);
  expect(blocks).toHaveLength(2);
  const keys = blocks.map(block => [...block.matchAll(/(?:^ {8}|, )(\w+): ['"]/gm)].map(match => match[1]).sort());
  expect(keys[0].length).toBeGreaterThan(40);
  expect(keys[0]).toEqual(keys[1]);
  // The notice's own words (app/legal/core): what the camera observes, and what it cannot.
  expect(blocks[0]).toContain('observes hand-to-mouth movement. It cannot identify which pill you took or how many.');
  expect(blocks[1]).toContain('觀察手部靠近嘴巴的動作。相機無法辨識您吃的是哪一顆藥或吃了幾顆。');
  for (const key of ['approaching', 'atMouth', 'occluded', 'withdrawing', 'movementSeen', 'waitingMovement', 'watching']) {
    for (const block of blocks) {
      const text = block.match(new RegExp(`\\b${key}: '([^']*)'`))?.[1] ?? '';
      expect(text).not.toBe('');
      expect(text).not.toMatch(/pill|medicine|swallow|藥|吞/i);
    }
  }
});

// ---- On Kebbi's screen: 1024x540, the rail on the left ----

const onKebbi = (page: Page) => page.setViewportSize({ width: 1024, height: 540 });
const whole = async (...things: ReturnType<Page['locator']>[]) => { for (const thing of things) await expect(thing).toBeInViewport({ ratio: 1 }); };

test('on Kebbi\'s screen: the first medicine has its three choices beside it', async ({ page }) => {
  await onKebbi(page);
  await open(page, { day: TWO });
  const card = page.getByRole('article', { name: '脈優錠' });
  await whole(card, card.getByRole('button', { name: '開啟相機' }), card.getByRole('button', { name: '請小慈協助' }), card.getByRole('button', { name: '這次不吃' }));
});

test('on Kebbi\'s screen: while the camera watches, its sentence and both buttons are in sight, and a warning stands above them', async ({ page }) => {
  await onKebbi(page);
  const state = await open(page, { day: [dose(1, '脈優錠', 'pending', { warning: '不要配葡萄柚汁' })] });
  state.status = session({ identity_status: 'verified' });
  await openCamera(page, '脈優錠');
  const warning = page.getByText('不要配葡萄柚汁'), taken = page.getByRole('button', { name: '我已經吃藥了' });
  await whole(page.getByText('等待手部靠近嘴巴的動作'), warning, taken, page.getByRole('button', { name: '先不記錄，關掉相機' }));
  expect((await warning.boundingBox())!.y).toBeLessThan((await taken.boundingBox())!.y);
});

test('on Kebbi\'s screen: every answer to the question and everything of a recorded dose is in sight, with a long name too', async ({ page }) => {
  await onKebbi(page);
  const long = [dose(1, 'Amoxicillin/Clavulanate 500mg 複方膜衣錠', 'pending')];
  const state = await open(page, { day: long });
  state.status = session(asked);
  await page.getByRole('button', { name: '開啟相機' }).click();
  await whole(...['有，吃了', '沒有', '先不記錄，關掉相機'].map(name => page.getByRole('button', { name, exact: true })));
  state.day = taken(-1, long);
  state.status = session(recordedNow);
  await whole(page.getByRole('heading', { name: '已記錄這次服藥' }), page.getByText(`已服用，${clock(-1)} 吃的`), page.getByRole('main').getByRole('link', { name: '回首頁' }),
    page.getByRole('link', { name: '看今天的藥' }), page.getByRole('button', { name: '關掉相機，記錄別的藥' }), page.getByRole('button', { name: '沒有吃，取消紀錄' }));
  await page.getByRole('button', { name: '中文' }).click();                           // the English words are longer
  await whole(page.getByRole('button', { name: 'Not taken — undo' }));
});

/** Taps where `first` stands, and once more at the same point while what comes next has only just appeared; then, as quickly, on
 *  each of `then` wherever it stands. Gives what stood under the second tap. */
const tapTwice = (page: Page, first: string, then: string[]) => page.evaluate(async ([name, others]) => {
  const named = (words: string) => [...document.querySelectorAll('button')].filter(one => one.textContent!.trim() === words).pop()!;
  const pause = (ms: number) => new Promise(done => { setTimeout(done, ms); });
  named(name).scrollIntoView({ block: 'nearest', behavior: 'instant' });            // only if it must, and at once: the finger taps where the button stands
  const { left, top, width, height } = named(name).getBoundingClientRect();
  const tap = () => { const under = document.elementFromPoint(left + width / 2, top + height / 2)?.closest('button'); under?.click(); return under?.textContent ?? ''; };
  tap();
  await pause(150);
  const under = tap();
  for (const other of others) named(other).click();
  await pause(150);
  return under;
}, [first, then] as const);

for (const [where, size] of [['on Kebbi\'s screen', { width: 1024, height: 540 }], ['on a phone', { width: 390, height: 844 }]] as const) {
  test(`a shaking finger ${where}: the second tap on "I have taken it" does not answer the question that came up under it`, async ({ page }) => {
    await page.setViewportSize(size);
    const state = await open(page, { day: TWO });
    await openCamera(page, '脈優錠');
    await expect(page.getByRole('button', { name: '我已經吃藥了' })).toBeVisible();
    const under = await tapTwice(page, '我已經吃藥了', ['有，吃了', '還沒，回到相機']);
    if (size.width === 1024) expect(under).toBe('有，吃了');
    expect(records(state.sent)).toEqual([]);
    await expect(page.getByRole('heading', { name: '您吃了這個藥嗎？' })).toBeVisible();
    state.day = taken(-1, TWO);
    await page.getByRole('button', { name: '有，吃了' }).click();                     // after the pause it answers
    await expect(success(page)).toContainText('脈優錠');
    expect(records(state.sent)).toHaveLength(1);
  });

  test(`a shaking finger ${where}: the second tap never takes a recorded dose back`, async ({ page }) => {
    await page.setViewportSize(size);
    const state = await open(page, { day: TWO });
    await openCamera(page, '脈優錠');
    state.day = taken(-1, TWO);
    state.status = session(recordedNow);
    await expect(success(page)).toContainText('脈優錠');
    await tapTwice(page, '沒有吃，取消紀錄', ['沒有吃，取消紀錄']);                  // the last one of this name is the window's
    expect(requests(state, '/api/intake/monitor/undo')).toBe(0);
    await page.waitForTimeout(800);                                                  // the window's button does not say that it sleeps
    await page.getByRole('dialog').getByRole('button', { name: '沒有吃，取消紀錄' }).click();
    await expect.poll(() => requests(state, '/api/intake/monitor/undo')).toBe(1);
  });

  test(`a shaking finger ${where}: whoever asks 小慈 to come does not open the camera with the second tap`, async ({ page }) => {
    await page.setViewportSize(size);
    const state = await open(page, { day: TWO });
    await expect(page.getByRole('button', { name: '請小慈協助' }).first()).toBeEnabled();
    const called = page.waitForRequest('**/api/reachy/tasks');
    expect(await tapTwice(page, '請小慈協助', [])).toBe('開啟相機');                 // the notice above pushed the page down
    await called;
    await page.waitForTimeout(300);
    expect(requests(state, '/api/intake/monitor/start')).toBe(0);
    expect(await liveCameras(page)).toBe(0);
  });
}
