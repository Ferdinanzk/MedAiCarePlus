import { expect, test, type Page } from '@playwright/test';

// Who and what 小慈 remembers, on the Conversations page (API fully mocked, invented notes): me in the middle, the
// people and topics around, their notes one tap away. Who a note is about is the server's answer (memory_people).

type Note = { kind: string; subject: string; text: string; days: number; event_date?: string; people?: string[] };
const daughter = (index: number, text: string): Note => ({ kind: 'person', subject: `d${index}`, text, days: index, people: ['女兒 淑芬'] });

const THREE: Note[] = [
  { kind: 'person', subject: 'ming', text: '孫子小明在新竹上班', days: 1, people: ['孫子 小明'] },
  { kind: 'like', subject: 'orchid', text: '喜歡在陽台種蘭花', days: 2 },
  { kind: 'event', subject: 'visit', text: '孫子小明週日要回來看我', days: 0, event_date: '2026-12-27', people: ['孫子 小明'] },
];
const TWENTY: Note[] = [
  daughter(1, '女兒淑芬住在台中，在國小當老師'),
  { ...daughter(0, '女兒淑芬週末會帶孫女美惠一起回來吃飯'), people: ['女兒 淑芬', '孫女 美惠'] },
  daughter(3, '女兒淑芬每天晚上八點會打電話回來'),
  ...['孫女 美惠', '孫子 小明', '兒子 志豪', '鄰居 陳太太', '朋友 阿輝'].map((who, index): Note =>
    ({ kind: 'person', subject: `p${index}`, text: `${who.replace(' ', '')}的近況`, days: index + 4, people: [who] })),
  ...Array.from({ length: 6 }, (_, index): Note => ({ kind: 'like', subject: `l${index}`, text: `喜歡的事第 ${index + 1} 件`, days: index })),
  ...Array.from({ length: 2 }, (_, index): Note => ({ kind: 'routine', subject: `r${index}`, text: `習慣第 ${index + 1} 件`, days: index })),
  ...Array.from({ length: 4 }, (_, index): Note => ({ kind: 'event', subject: `e${index}`, text: `日子第 ${index + 1} 件`, days: index, event_date: '2026-12-30' })),
];
const FORTY: Note[] = [...TWENTY,
  ...Array.from({ length: 7 }, (_, index) => daughter(index + 10, `女兒淑芬的往事第 ${index + 1} 件`)),
  ...['媳婦 雅婷', '外孫 Christopher', '妹妹 秀琴', '同學 林美玉', '外甥 家豪', '先生 '].map((who, index): Note =>
    ({ kind: 'person', subject: `q${index}`, text: `${who}的近況`, days: index + 12, people: [who] })),
  ...Array.from({ length: 7 }, (_, index): Note => ({ kind: 'like', subject: `m${index}`, text: `喜歡的老歌第 ${index + 1} 首`, days: index + 6 })),
];

const said = (days: number) => new Date(Date.now() - days * 24 * 3600_000);
const day = (days: number) => `${said(days).getMonth() + 1}/${said(days).getDate()}`;

/** What the server answers for these notes. */
function answer(notes: Note[], enabled = true) {
  const who = [...new Set(notes.flatMap(note => note.people ?? []))];
  const keys = (some: Note[]) => some.map(note => [note.kind, note.subject]);
  return {
    enabled,
    items: notes.map(({ kind, subject, text, days, event_date }) => ({ kind, subject, text, event_date: event_date ?? null, source: 'chat',
      learned_at: said(days).toISOString(), first_said_at: said(days).toISOString(), last_said_at: said(days).toISOString(), mentions: 1,
      conversation_ids: ['c'] })),
    groups: [
      ...who.map(name => ({ kind: 'person', relation: name.split(' ')[0], name: name.split(' ')[1], notes: keys(notes.filter(note => note.people?.includes(name))) })),
      ...['like', 'routine', 'event'].map(kind => ({ kind, relation: '', name: '', notes: keys(notes.filter(note => note.kind === kind)) })).filter(group => group.notes.length),
    ],
  };
}

async function open(page: Page, notes: Note[] | null, { width = 390, enabled = true } = {}) {
  await page.setViewportSize({ width, height: 844 });
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
  const state = { notes, calls: [] as string[], hold: false, release: () => undefined as void };
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    state.calls.push(`${route.request().method()} ${url.pathname}`);
    if (url.pathname === '/api/memory/fact' && route.request().method() === 'DELETE') {
      if (state.hold) await new Promise<void>(resolve => { state.release = resolve; });
      state.notes = state.notes!.filter(note => note.kind !== url.searchParams.get('kind') || note.subject !== url.searchParams.get('subject'));
      return route.fulfill({ json: { deleted: 1 } });
    }
    if (url.pathname === '/api/memory') return state.notes ? route.fulfill({ json: answer(state.notes, enabled) }) : route.fulfill({ status: 503, json: {} });
    const json = url.pathname === '/api/consent/status' ? { terms_version: '2026-10', core_current: true, robot_current: true, scopes: {} }
      : url.pathname === '/api/conversations' ? { items: [], total: 0, has_more: false }
      : url.pathname === '/api/conversations/metrics/summary' ? { days: 7, turns: 0, stages: {}, fallback_rate: null, models: [] } : [];
    return route.fulfill({ json });
  });
  await page.goto('/conversations');
  await page.getByRole('button', { name: '小慈記得的事' }).click();
  await expect(page.getByRole('region', { name: '小慈記得的事' }).or(page.getByRole('alert'))).toBeVisible();   // read when it is opened
  return state;
}

const panel = (page: Page) => page.getByRole('region', { name: '小慈記得的事' });
const picture = (page: Page) => page.getByRole('group', { name: '人和事' });
const spots = (page: Page) => picture(page).getByRole('button');
const names = async (page: Page) => (await spots(page).allInnerTexts()).map(text => text.split(/\s*\n\s*/).filter(Boolean).join(' '));

/** Nothing lies on anything else, nothing is cut off, everything is big enough for a finger. */
async function isReadable(page: Page) {
  const problems = await picture(page).evaluate(box => {
    const buttons = [...box.querySelectorAll('button')], found: string[] = [];
    const rects = buttons.map(button => button.getBoundingClientRect());
    const me = [...box.children].find(child => child.tagName === 'SPAN')!.getBoundingClientRect();
    [...rects, me].forEach((a, i, all) => all.slice(i + 1).forEach(b => {
      if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) found.push(`overlap ${i}`);
    }));
    buttons.forEach((button, i) => {
      if (rects[i].height < 56 || rects[i].width < 56) found.push(`small ${button.textContent}`);
      for (const part of [button, ...button.querySelectorAll('span')]) if (part.scrollWidth > part.clientWidth + 1 && part.clientWidth) found.push(`cut off ${button.textContent}`);
    });
    if (document.documentElement.scrollWidth > innerWidth) found.push('sideways');
    return found;
  });
  expect(problems).toEqual([]);
}

test('no notes yet, and memory switched off, are said kindly; a failed answer is not called "off"', async ({ page }) => {
  await open(page, []);
  await expect(panel(page)).toContainText('小慈還沒有記下什麼');
  await expect(panel(page).getByRole('button', { name: '新增筆記' })).toBeVisible();
  await expect(panel(page).getByRole('button', { name: '人和事' })).toHaveCount(0);

  await open(page, [], { enabled: false });
  await expect(panel(page)).toContainText('小慈的記憶目前關著');
  await expect(panel(page)).not.toContainText('多和小慈聊聊天');
  await expect(panel(page).getByRole('link', { name: '到設定打開' })).toHaveAttribute('href', '/settings/robot');

  const state = await open(page, null);
  await expect(page.getByRole('alert')).toContainText('現在讀不到小慈記得的事');
  await expect(page.getByText('目前關著')).toHaveCount(0);
  state.notes = THREE;
  await page.getByRole('button', { name: '再試一次' }).click();
  await expect(spots(page)).toHaveCount(3);
});

test('3 notes: the people and topics with the number of their notes in words, also while memory is off', async ({ page }) => {
  await open(page, THREE, { enabled: false });
  expect(await names(page)).toEqual(['明 孫子 小明 2 件事', '喜歡的事 1 件事', '重要的日子 1 件事']);
  await isReadable(page);
});

for (const width of [320, 360, 390, 1280]) {
  test(`20 notes at ${width} px: four people, the way to the others, three topics, nothing on top of anything`, async ({ page }) => {
    await open(page, TWENTY, { width });
    expect(await names(page)).toEqual(['淑 女兒 淑芬 3 件事', '美 孫女 美惠 2 件事', '明 孫子 小明 1 件事', '志 兒子 志豪 1 件事', '還有 2 位',
      '喜歡的事 6 件事', '生活習慣 2 件事', '重要的日子 4 件事']);
    await isReadable(page);
    if (width >= 360) expect((await picture(page).boundingBox())!.height).toBeLessThan(560);   // one look, no scrolling
  });
}

test('40 notes and 12 people take no more room than 20 notes, and everybody can be reached', async ({ page }) => {
  await open(page, TWENTY);
  const height = (await picture(page).boundingBox())!.height;
  await open(page, FORTY);
  expect(Math.abs((await picture(page).boundingBox())!.height - height)).toBeLessThan(30);
  const seen = new Set<string>();
  for (const label of ['還有 8 位', '還有 4 位', '回到前面']) {
    const texts = await names(page);
    expect(texts[4]).toBe(label);
    await isReadable(page);
    texts.slice(0, 4).forEach(text => seen.add(text));
    await page.getByRole('button', { name: label }).click();
    await expect(spots(page).nth(4)).toBeFocused();   // the same button goes on
  }
  expect(seen.size).toBe(12);
  expect((await names(page))[0]).toBe('淑 女兒 淑芬 10 件事');
});

test('a person with 10 notes: whole sentences, the newest first with its day, 5 until asked for all', async ({ page }) => {
  await open(page, FORTY);
  await page.getByRole('button', { name: /女兒 淑芬/ }).click();
  await expect(page.getByRole('heading', { name: '女兒淑芬' })).toBeFocused();
  await expect(picture(page)).toBeHidden();   // on a phone the notes take the picture's place
  const notes = panel(page).getByRole('listitem');
  await expect(notes).toHaveCount(5);
  await expect(notes.first()).toContainText('女兒淑芬週末會帶孫女美惠一起回來吃飯');
  await expect(notes.first()).toContainText(`${day(0)} 說的`);
  await page.getByRole('button', { name: '顯示全部 10 則' }).click();
  await expect(notes).toHaveCount(10);
  await expect(notes.last()).toContainText(`${day(16)} 說的`);
});

test('an event shows its own day; a person with one note shows that one', async ({ page }) => {
  await open(page, THREE);
  await page.getByRole('button', { name: /重要的日子/ }).click();
  await expect(panel(page).getByRole('listitem')).toContainText(`12/27 的事 · ${day(0)} 說的`);
  await open(page, TWENTY);
  await page.getByRole('button', { name: /兒子 志豪/ }).click();
  await expect(panel(page).getByRole('listitem')).toHaveText([/兒子志豪的近況/]);
});

test('from a note that names somebody else to that person and back, with the keyboard alone', async ({ page }) => {
  await open(page, TWENTY);
  await spots(page).first().focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: '女兒淑芬' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: '看孫女美惠的事' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: '孫女美惠' })).toBeFocused();
  await expect(panel(page).getByRole('listitem').first()).toContainText('女兒淑芬週末會帶孫女美惠一起回來吃飯');
  await expect(page.getByRole('button', { name: '看孫女美惠的事' })).toHaveCount(0);   // no way to where one is
  await page.keyboard.press('Shift+Tab');
  await expect(page.getByRole('button', { name: '回到人和事' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: /孫女 美惠/ })).toBeFocused();
});

test('on a laptop the notes stand beside the picture', async ({ page }) => {
  await open(page, TWENTY, { width: 1280 });
  const who = page.getByRole('button', { name: /孫子 小明/ });
  await who.click();
  await expect(who).toHaveAttribute('aria-pressed', 'true');
  const left = (await picture(page).boundingBox())!, right = (await page.getByRole('heading', { name: '孫子小明' }).boundingBox())!;
  expect(right.x).toBeGreaterThan(left.x + left.width);
  await isReadable(page);
});

test('a note is deleted in the list, and the picture follows', async ({ page }) => {
  const state = await open(page, TWENTY);
  const back = () => page.getByRole('button', { name: '人和事', exact: true }).click();
  const yes = () => page.getByRole('dialog', { name: '要刪除這則筆記嗎？' }).getByRole('button', { name: '刪除' }).click();
  await page.getByRole('button', { name: /孫子 小明/ }).click();
  await page.getByRole('button', { name: '修改或刪除筆記' }).click();
  // the list stands open at the people, with this person's note first, and it is in view
  await expect(page.getByRole('button', { name: '全部筆記 (20)' })).toBeFocused();
  await expect(page.getByRole('button', { name: '全部筆記 (20)' })).toBeInViewport();
  const row = panel(page).getByRole('listitem').first();
  await expect(row).toContainText('孫子小明的近況');
  await row.getByRole('button', { name: '刪除' }).click();
  await expect(page.getByRole('dialog')).toContainText('孫子小明的近況');   // what would go, and what it means
  await page.getByRole('button', { name: '保留' }).click();
  expect(state.calls.filter(call => !call.startsWith('GET'))).toEqual([]);
  await row.getByRole('button', { name: '刪除' }).click();
  await yes();
  await expect(panel(page).getByText('孫子小明的近況')).toHaveCount(0);
  await back();
  expect((await names(page)).join()).not.toContain('小明');   // his only note: he is gone
  await expect(spots(page)).toHaveCount(8);                  // the five others and three topics: nobody behind a button

  await page.getByRole('button', { name: /喜歡的事/ }).click();
  await page.getByRole('button', { name: '修改或刪除筆記' }).click();
  await panel(page).getByRole('listitem').first().getByRole('button', { name: '刪除' }).click();
  await yes();
  await expect(page.getByRole('button', { name: '全部筆記 (18)' })).toBeVisible();
  await back();
  await expect(page.getByRole('button', { name: /喜歡的事/ })).toContainText('5 件事');
  expect(state.calls.filter(call => !call.startsWith('GET'))).toEqual(['DELETE /api/memory/fact', 'DELETE /api/memory/fact']);
});

test('looking around in the picture sends nothing', async ({ page }) => {
  const state = await open(page, FORTY);
  await expect(spots(page)).toHaveCount(8);
  const before = state.calls.filter(call => call.includes('memory')).length;
  await page.getByRole('button', { name: '還有 8 位' }).click();
  await page.getByRole('button', { name: /外孫 Christopher/ }).click();
  await page.getByRole('button', { name: '回到人和事' }).click();
  expect(state.calls.filter(call => call.includes('memory'))).toHaveLength(before);
});

test('with the text at 200 % the people stand one under the other, with nothing cut off', async ({ page }) => {
  await open(page, FORTY);
  await page.addStyleTag({ content: 'html{font-size:200%}' });
  await expect(picture(page).locator('svg[preserveAspectRatio]')).toHaveCount(0);
  await isReadable(page);
  await page.getByRole('button', { name: /女兒 淑芬/ }).click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test('in English', async ({ page }) => {
  await open(page, THREE);
  await page.getByRole('button', { name: '中文' }).first().click();
  const group = page.getByRole('group', { name: 'People and things' });
  await expect(group.getByRole('button')).toHaveText([/小明\s*2 things/, /Things you like\s*1 thing$/, /Important days\s*1 thing$/]);
});

test('an event of another year says its year, in the picture and in the list', async ({ page }) => {
  const year = new Date().getFullYear();
  await open(page, [
    { kind: 'event', subject: 'next', text: '孫子小明結婚', days: 0, event_date: `${year + 1}-12-25` },
    { kind: 'event', subject: 'this', text: '老同學聚會', days: 1, event_date: `${year}-12-30` },
  ]);
  await page.getByRole('button', { name: /重要的日子/ }).click();
  await expect(panel(page).getByRole('listitem').filter({ hasText: '結婚' })).toContainText(`${year + 1}/12/25 的事`);
  await expect(panel(page).getByRole('listitem').filter({ hasText: '聚會' })).toContainText(/聚會12\/30 的事/);
  await page.getByRole('button', { name: '修改或刪除筆記' }).click();
  await expect(panel(page).getByRole('listitem').filter({ hasText: '結婚' })).toContainText(`${year + 1}/12/25 的事`);
});

test('a note being deleted keeps its window; its late answer never touches the note opened after it', async ({ page }) => {
  await page.clock.install();
  const state = await open(page, THREE);
  await page.getByRole('button', { name: '全部筆記 (3)' }).click();
  const note = (text: string) => panel(page).getByRole('listitem').filter({ hasText: text });
  state.hold = true;
  await note('種蘭花').getByRole('button', { name: '刪除' }).click();
  const asked = page.getByRole('dialog', { name: '要刪除這則筆記嗎？' });
  await asked.getByRole('button', { name: '刪除' }).click();
  await expect(asked.getByRole('button', { name: '保留' })).toBeDisabled();
  await page.clock.fastForward(11_000);
  await expect(asked.getByRole('alert')).toContainText('還沒收到回覆');
  await asked.getByRole('button', { name: '關閉' }).click();
  await note('在新竹上班').getByRole('button', { name: '編輯' }).click();
  await page.getByRole('textbox').fill('孫子小明在新竹當工程師');
  const answered = page.waitForResponse('**/api/memory/fact**');
  state.release();
  await answered;
  await expect(page.getByRole('button', { name: '全部筆記 (2)', includeHidden: true })).toBeVisible();
  await expect(page.getByRole('textbox')).toHaveValue('孫子小明在新竹當工程師');   // nothing typed here is lost
});
