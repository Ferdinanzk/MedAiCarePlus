import { expect, test, type Page } from '@playwright/test';

// The "Taken" details of a dose (API fully mocked): opened from the Dashboard's and the History page's taken rows,
// in plain sentences.

async function seedSession(page: Page) {
  await page.addInitScript(() => {
    for (const key of ['face_auth_session', 'onboarding_complete', 'onboarding_face_done']) localStorage.setItem(key, 'true');
    localStorage.setItem('face_auth_user', JSON.stringify({ name: 'Dose Test', u_id: 7, loginAt: new Date().toISOString() }));
    localStorage.setItem('face_auth_token', 'test-face-token');
  });
}

const at = (hours: number, minutes: number) => {
  const day = new Date();
  day.setHours(hours, minutes, 0, 0);
  return day.toISOString();
};

const takenDose = {
  id: 71, med_id: 9, name: 'Acetal 500mg', dosage: '500mg', status: 'taken', pills_remaining: 27, units_per_dose: 1,
  scheduled_time: at(8, 0), due_from: at(7, 30), taken_at: at(8, 8),
  emotion: { dominant: 'neutral', score: 0.66, occluded_share: 0.2, mostly_occluded: false, uncertain: false,
    basis: 'event', basis_samples: 13, samples: 40, unoccluded_samples: 30, outcome: 'recorded' },
};

const phase = (dominant: string | null, score: number | null) => ({
  n: 8, n_unoccluded: 8, occluded_share: 0, probabilities: null, dominant, score, occluded: false, uncertain: false,
});

const details = {
  id: 71, medication_name: 'Acetal 500mg', dosage: '500mg', dose_form: 'solid_oral', status: 'taken',
  scheduled_time: at(8, 0), taken_at: at(8, 8), detection_method: 'caregiver_confirmed',
  units_per_dose: 1, units_taken: 1, pills_remaining: 27,
  recorded: {
    method_zh: '媽媽 在 LINE 確認', method_en: 'Mom on LINE', ai_zh: '88%（高）', ai_en: '88% (high)',
    notes_zh: ['本人有說「吃完了」'], notes_en: ['the patient said they had finished'], scored: true,
    footnote_zh: '（AI 只看得到手把東西送到嘴邊的動作，看不到藥丸本身。）',
    footnote_en: '(The AI sees hand-to-mouth movement only; it cannot see the pill itself.)',
  },
  label_check: { zh: '標籤符合預期藥物', en: 'the label matches the expected medicine' },
  family: [{ asked_at: at(8, 9), reason: 'auto_record_off', answer: 'confirmed', answered_at: at(8, 12), answered_by: 'Mom' }],
  emotion: { ...takenDose.emotion, not_taken: false,
    phases: { before: phase('neutral', 0.7), during: phase('happy', 0.62), after: phase(null, null), event_seconds: 12 },
    mood: { label: 'sad', confidence: 0.86, sources: ['voice', 'words'] } },
  videos: [{ source: 'reachy', created_at: at(8, 9), sent: true, watched_by: ['Mom'] }],
};

async function mockApi(page: Page, options: { detailsStatus?: number } = {}) {
  const detailCalls: string[] = [];
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/consent/status') {
      return route.fulfill({ json: { terms_version: '2026-10', core_current: true, robot_current: false, scopes: {} } });
    }
    if (path === '/api/reachy/status') return route.fulfill({ json: { paired: false } });
    if (path === '/api/conversations') return route.fulfill({ json: { items: [], total: 0, has_more: false } });
    if (path === '/api/notify/settings') return route.fulfill({ json: { overdose_protection: true } });
    // The Insights panel is not under test: it shows its own error state.
    if (path === '/api/history/insights') return route.fulfill({ status: 503, json: { detail: 'unavailable' } });
    if (path === '/api/medications/today') return route.fulfill({ json: [takenDose] });
    if (path === '/api/history/intakes/71') {
      detailCalls.push(path);
      return options.detailsStatus
        ? route.fulfill({ status: options.detailsStatus, json: { detail: 'boom' } })
        : route.fulfill({ json: details });
    }
    if (path === '/api/history/intakes') {
      return route.fulfill({ json: { items: [{ id: 71, medication_name: 'Acetal 500mg', dosage: '500mg', status: 'taken',
        scheduled_time: at(8, 0), taken_at: at(8, 8), emotion: takenDose.emotion }], total: 1, limit: 50, offset: 0,
        has_more: false } });
    }
    if (path === '/api/history/summary') {
      return route.fulfill({ json: { start: '', end: '', due: 1, taken: 1, missed: 0, adherence: 100, streak_days: 1, days: [{ day: new Date().toLocaleDateString('sv'),
        due: 1, taken: 1, missed: 0, skipped: 0, awaiting: 0, overdue: 0 }] } });
    }
    return route.fulfill({ json: [] });
  });
  return detailCalls;
}

test('a taken dose on the dashboard opens its details in plain sentences (the app starts in Chinese)', async ({ page }) => {
  await seedSession(page);
  const calls = await mockApi(page);
  await page.goto('/today');
  const toggle = page.getByRole('button', { name: '詳情', exact: true });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(calls).toHaveLength(0);                       // nothing is fetched until the row is opened
  await toggle.click();
  const panel = page.locator('main dl');
  await expect(panel).toContainText('比預定時間晚 8 分鐘');
  await expect(panel).toContainText('媽媽 在 LINE 確認');
  await expect(panel).toContainText('88%（高）');
  await expect(panel).toContainText('本人有說「吃完了」');
  await expect(panel).toContainText('標籤符合預期藥物');
  await expect(panel).toContainText('吃了 1 單位 · 目前剩 27');
  await expect(panel).toContainText('請家人確認，因為自動記錄已關閉');
  await expect(panel).toContainText('Mom 在');
  await expect(panel).toContainText('服藥中: 開心 62%');
  await expect(panel).toContainText('綜合聲音和說話內容：難過（86%）');   // the voice and the words: app only
  await expect(panel).toContainText('Mom 已觀看');
  await panel.scrollIntoViewIfNeeded();
  await page.screenshot({ path: 'test-results/dose-details-dashboard.png', fullPage: true });
  await toggle.click();
  await expect(panel).toHaveCount(0);
});

test('the history page opens the same details, and a failed load can be retried', async ({ page }) => {
  await seedSession(page);
  await mockApi(page, { detailsStatus: 500 });
  await page.goto('/history');
  await page.getByRole('button', { name: '中文' }).click();     // to English
  await page.getByRole('button', { name: /today, not over yet/ }).click();   // one day at a time
  await page.getByRole('button', { name: /Details$/ }).click();
  await expect(page.getByRole('alert')).toContainText('Could not load the details');
  await page.unroute('**/api/**');
  await mockApi(page);
  await page.getByRole('button', { name: 'Try again' }).click();
  const panel = page.locator('main dl');
  await expect(panel).toContainText('Mom on LINE');
  await expect(panel).toContainText('8 min after its time');
  await expect(panel).toContainText('88% (high)');
  await expect(panel).toContainText('1 unit taken · 27 left now');
  await expect(panel).toContainText('Asked at');
  await expect(panel).toContainText('because automatic recording is off');
  await expect(panel).toContainText('Mom answered "taken"');
  await expect(panel).toContainText('While taking: Happy 62%');
  await expect(panel).toContainText('From voice and words: Sad (86%)');
  await expect(panel).toContainText('watched by Mom');
  await page.screenshot({ path: 'test-results/dose-details-history.png', fullPage: true });
});
