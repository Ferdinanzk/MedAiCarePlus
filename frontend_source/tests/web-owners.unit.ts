import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import ts from 'typescript';
import { clockTime } from '../src/lib/doses.ts';
import { PAGES, pageOf } from '../src/lib/pages.ts';
import { isoDate } from '../src/lib/scan.ts';

const src = fileURLToPath(new URL('../src/', import.meta.url));
function sourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const path = join(directory, entry.name);
    return entry.isDirectory() ? sourceFiles(path) : /\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

test('minute clock formatting has one owner', () => {
  const copies: string[] = [];
  for (const path of sourceFiles(src)) {
    if (path === join(src, 'lib', 'doses.ts')) continue;
    const source = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest, true);
    function visit(node: ts.Node) {
      if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)
          && node.expression.name.text === 'toLocaleTimeString') {
        const options = node.arguments[1]?.getText(source) ?? '';
        if (/\bhour\s*:/.test(options) && /\bminute\s*:/.test(options) && !/\bsecond\s*:/.test(options)) {
          copies.push(relative(src, path));
        }
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
  }
  assert.deepEqual(copies, [], 'Use doses.clockTime; Settings keeps its separate seconds-inclusive clock');
});

test('padded local calendar dates have one owner', () => {
  const copies: string[] = [];
  for (const path of sourceFiles(src)) {
    if (path === join(src, 'lib', 'scan.ts')) continue;
    const source = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest, true);
    function visit(node: ts.Node) {
      if (ts.isFunctionDeclaration(node) || ts.isArrowFunction(node) || ts.isFunctionExpression(node)) {
        const text = node.getText(source);
        if (/\.getFullYear\(/.test(text) && /\.getMonth\(/.test(text)
            && /\.getDate\(/.test(text) && /\.padStart\(/.test(text)) copies.push(relative(src, path));
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
  }
  assert.deepEqual(copies, [], 'Use scan.isoDate for local YYYY-MM-DD');
});

test('saved face users and family verification requests have one owner', () => {
  for (const path of sourceFiles(src)) {
    const text = readFileSync(path, 'utf8');
    if (path !== join(src, 'lib', 'face-auth.ts')) {
      assert.doesNotMatch(text, /(?:localStorage\s*\.\s*getItem\s*\(\s*['"]face_auth_user['"]|const\s+\w+\s*=\s*['"]face_auth_user['"])/, relative(src, path));
    }
    if (path !== join(src, 'lib', 'notify-api.ts')) {
      assert.ok(!text.includes('/api/notify/generate-code'), `${relative(src, path)} must use notifyApi.generateCode`);
    }
  }
  assert.match(readFileSync(join(src, 'pages', 'Onboarding.tsx'), 'utf8'), /getFaceSession\(\)/);
  assert.match(readFileSync(join(src, 'pages', 'Family.tsx'), 'utf8'), /notifyApi\.generateCode\(contactId\)/);
});

test('clock formatting retains empty, timestamp-zero and invalid input behavior', () => {
  for (const value of [null, undefined, '']) assert.equal(clockTime(value), '');
  for (const value of [0, '2026-12-31T23:59:00+08:00', 'invalid']) {
    assert.equal(clockTime(value), new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }));
  }
  assert.equal(clockTime(new Date(2026, 11, 20, 20, 5).getTime()), '20:05');   // never 8:05 PM or 下午08:05
  assert.equal(clockTime(new Date(2026, 11, 20, 0, 5).getTime()), '00:05');
});

test('calendar dates retain local midnight, year boundaries and invalid input behavior', () => {
  assert.equal(isoDate(new Date(2026, 0, 1, 0, 1)), '2026-01-01');
  assert.equal(isoDate(new Date(2026, 11, 31, 23, 59)), '2026-12-31');
  assert.equal(isoDate(new Date(2024, 1, 29)), '2024-02-29');
  assert.equal(isoDate(new Date('invalid')), 'NaN-NaN-NaN');
});

test('the colours and text sizes have one owner: the theme in index.css', () => {
  for (const path of sourceFiles(src)) {
    assert.doesNotMatch(readFileSync(path, 'utf8'), /#0057B8|#003D82|\b(?:bg|text|border)-blue-\d/i, `${relative(src, path)}: use the theme's colours`);
  }
  assert.match(readFileSync(join(src, 'index.css'), 'utf8'), /--color-primary: #264227;/);
});

test('the shared parts and the first page use the new look only: its colours, sizes and drawings', () => {
  const rebuilt = [...sourceFiles(join(src, 'components', 'ui')), ...['pages/Dashboard.tsx', 'components/NextMedicine.tsx', 'components/TalkCard.tsx',
    'components/TodayStrip.tsx', 'components/MainMenu.tsx', 'components/Menu.tsx', 'components/Layout.tsx', 'components/FaceAgainBanner.tsx',
    'components/LinePausedBanner.tsx', 'components/LineDraftPopup.tsx', 'components/LanguageSwitcher.tsx', 'pages/Login.tsx', 'pages/Register.tsx',
    'pages/LegalPage.tsx', 'components/LegalDocument.tsx', 'components/ConsentGate.tsx', 'pages/Onboarding.tsx', 'pages/Settings.tsx',
    'pages/PrivacySettings.tsx', 'components/NotificationSettingsForm.tsx', 'components/ReachyCard.tsx', 'components/DoseResetButton.tsx',
    'components/AiConnectionsCard.tsx', 'components/LineAdminCard.tsx', 'components/LiveHoldAdminCard.tsx', 'pages/Today.tsx', 'pages/History.tsx',
    'pages/Intake.tsx', 'components/intake/CameraFrame.tsx', 'components/intake/ChooseDose.tsx', 'components/TodaySlot.tsx',
    'components/DoseBadge.tsx', 'components/DoseRow.tsx', 'components/MedicinePanel.tsx', 'components/TakenDoseDetails.tsx',
    'components/DoseEmotionChip.tsx', 'components/DoseMoodLine.tsx', 'components/RecordCalendar.tsx', 'components/RecordDay.tsx',
    'components/RecordRows.tsx', 'components/RecordWeek.tsx', 'components/InsightsPanel.tsx', 'components/MoodRecords.tsx', 'pages/Medications.tsx',
    'pages/Schedule.tsx', 'pages/Scan.tsx', 'components/MedicineCard.tsx', 'components/MedicineForm.tsx', 'components/RefillWindow.tsx',
    'components/WhenTaken.tsx', 'components/WhenPlan.tsx', 'components/MealChoice.tsx', 'components/TimeChips.tsx', 'pages/Conversations.tsx',
    'components/ChatThread.tsx', 'components/ChatTimings.tsx', 'components/MemoryPanel.tsx', 'components/MemoryPicture.tsx',
    'components/MemoryAbout.tsx', 'components/MemoryPortrait.tsx', 'pages/Emotion.tsx', 'components/MoodCamera.tsx', 'components/MoodReadings.tsx',
    'pages/Family.tsx', 'components/FamilyConnect.tsx', 'components/FamilyPerson.tsx', 'components/MessageSwitches.tsx',
    'components/DoseVideoCard.tsx'].map((name) => join(src, name))];
  for (const path of rebuilt) {
    const text = readFileSync(path, 'utf8');
    const old = /lucide-react|lib\/buttons|\b(?:bg|text|border|ring|divide)-(?:brand|sand|ink|ground|gray|red|green|amber|white)\b|\btext-(?:xs|sm|base|lg|xl|2xl|3xl|time)\b|\brounded-(?:2xl|3xl)\b/;
    assert.doesNotMatch(text, old, `${relative(src, path)}: see components/ui/README.md`);
  }
});

test('every drawing stands on the one grid that Icon.tsx shows (tools/icons.mjs brings the others to it)', () => {
  for (const [, name, path] of readFileSync(join(src, 'components', 'ui', 'icons.ts'), 'utf8').matchAll(/^ {2}(\w+): '(.+)',\r?$/gm)) {
    assert.ok((path.match(/\d+/g) ?? []).some((number) => Number(number) > 60), `${name} would not be seen`);
  }
});

test('the drawing of a mood has one owner: mood-look', () => {
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/');
    if (['components/ui/icons.ts', 'lib/mood-look.ts', 'components/InsightsPanel.tsx'].includes(name)) continue;   // Insights: "other", several moods in one
    assert.doesNotMatch(readFileSync(path, 'utf8'), /['"]sentiment_(?!satisfied(?:_fill)?['"])/, name);   // the smile is the sign of the page itself
  }
});

test('the pages of the app have one list: the tab bar, the menu and the first page\'s tiles are drawn from it', () => {
  const routes = [...readFileSync(join(src, 'App.tsx'), 'utf8').matchAll(/path="(\/[^"]+)"/g)].map(([, path]) => path.replace(/\/:.*/, ''));
  const alone = ['/terms', '/privacy', '/login', '/register', '/onboarding'];   // before the menu, or without it
  for (const path of routes) assert.equal(pageOf(path) === undefined, alone.includes(path), `${path}: give it a place in lib/pages.ts`);
  for (const { to } of PAGES) assert.ok(routes.includes(to), `${to}: no such page`);
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/');
    if (['App.tsx', 'lib/pages.ts', 'components/Layout.tsx'].includes(name)) continue;   // Layout: what stands at the top of which page
    const named = new Set(readFileSync(path, 'utf8').match(/['"`]\/(?:dashboard|today|medications|scan|emotion|history|family|conversations|settings)['"`]/g));
    assert.ok(named.size <= 3, `${name}: a second list of pages? Use PAGES`);
  }
});

test('what keeps to the bottom of the screen stands above the tab bar: on its height (--tabbar), or in a window', () => {
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/');
    if (name === 'components/ui/Dialog.tsx') continue;   // a window lies over the tab bar
    for (const [found] of readFileSync(path, 'utf8').matchAll(/(?:sticky|fixed)[^'"`]*\s(?:[\w-]+:)*-?bottom-[^\s'"`]+/g)) {
      if (found === 'sticky -bottom-px' || found.includes('inset-x-0 bottom-0')) continue;   // a form in a window; the tab bar itself
      assert.match(found, /--tabbar/, name);
    }
  }
});

test('how high the top bar is, is said once (--topbar): no distance to it by hand', () => {
  for (const path of sourceFiles(src)) {
    assert.doesNotMatch(readFileSync(path, 'utf8'), /\bscroll-mt-|\btop-(?:20|24)\b/, `${relative(src, path)}: scroll-padding-top of the page does it (index.css)`);
  }
});

test('where the menu stands has one owner: useMenuPlace', () => {
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/');
    if (name !== 'hooks/useMenuPlace.ts') assert.doesNotMatch(readFileSync(path, 'utf8'), /\buseWide\b|\(min-width: (?:64|72\.25)rem\)/, name);
  }
  // The rail, a wide and low screen (low:) and two columns (lg:) begin at the same width; a stylesheet cannot read the hook
  const width = (file: string, where: RegExp) => readFileSync(file, 'utf8').match(where)?.[1];
  const rail = width(join(src, 'hooks', 'useMenuPlace.ts'), /RAIL = '\(min-width: ([\d.]+rem)\)'/);
  assert.ok(rail);
  assert.equal(width(join(src, 'index.css'), /@custom-variant low \(@media \(min-width: ([\d.]+rem)\)/), rail, 'low: in index.css');
  assert.equal(width(join(src, '..', 'node_modules', 'tailwindcss', 'theme.css'), /--breakpoint-lg: ([\d.]+rem)/), rail, 'lg: of Tailwind');
});

test('a window over the page has one owner: ui/Dialog', () => {
  const old = ['components/ui/Dialog.tsx'];
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/');
    if (!old.includes(name)) assert.doesNotMatch(readFileSync(path, 'utf8'), /aria-modal|fixed inset-0/, name);
  }
});

test('the phone\'s back key has one owner: ui/useBackKey', () => {
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/');
    if (name === 'components/ui/useBackKey.ts') continue;
    assert.doesNotMatch(readFileSync(path, 'utf8'), /history\.(?:pushState|replaceState|back|go)\b|['"]popstate['"]/, `${name}: a step of the history beside the router? Use \`back\` of ui/Dialog`);
  }
});

test('"are you sure?" is the app\'s own window, not the browser\'s', () => {
  for (const path of sourceFiles(src)) {
    assert.doesNotMatch(readFileSync(path, 'utf8'), /(?:^|[^.\w])(?:window\.)?confirm\(/m, relative(src, path));
  }
});

/** The attributes of every <Name …> of a file: up to the `>` outside of any {…}. */
function tags(text: string, name: string): string[] {
  return text.split(new RegExp(`<${name}\\b`)).slice(1).map((rest) => {
    let depth = 0, end = 0;
    for (; end < rest.length && !(depth === 0 && rest[end] === '>'); end++) depth += rest[end] === '{' ? 1 : rest[end] === '}' ? -1 : 0;
    return rest.slice(0, end);
  });
}

test('the answer to "are you sure?" has one owner: ui/useQuestion', () => {
  let questions = 0;
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/'), text = readFileSync(path, 'utf8');
    if (['components/ui/Dialog.tsx', 'components/ui/useQuestion.ts'].includes(name)) continue;
    assert.doesNotMatch(text, /\bcountPresses\b/, name);
    for (const tag of tags(text, 'ConfirmWindow')) {
      // Either the window waits and a question answers for it, or it goes as soon as "yes" is pressed
      assert.doesNotMatch(tag, /\b(?:busy|locked)=/, `${name}: the window is busy while its question is (useQuestion.send)`);
      const question = tag.match(/\bquestion=\{(\w+)\}/)?.[1];
      if (!question) { assert.match(tag, /\bonNo=/, name); continue; }
      questions++;
      assert.doesNotMatch(tag, /\bonNo=/, name);
      assert.match(text, new RegExp(`const ${question} = useQuestion[<(]|\\b${question}: Question<`), `${name}: ${question} comes from useQuestion`);
    }
  }
  assert.ok(questions >= 6, 'the chats, the notes, a person, stopping and deleting a medicine, a LINE list');
});

test('what cannot be done on Kebbi has one owner: lib/kebbi (ReachyCard hands it its key)', () => {
  for (const path of sourceFiles(src)) {
    const name = relative(src, path).replaceAll('\\', '/'), text = readFileSync(path, 'utf8');
    if (!['lib/kebbi.ts', 'components/ReachyCard.tsx'].includes(name)) assert.doesNotMatch(text.replace(/\/\/.*|\/\*[^]*?\*\//g, ''), /window\.Kebbi/, name);
    // No button that does nothing there: each of these asks first.
    for (const [sign, ask] of [['type="file"', 'canChooseFile()'], ['target="_blank"', 'canOpenAnotherApp()'], ['icon="download"', 'canDownload()'], ['icon="cameraswitch"', 'hasSecondCamera()']]) {
      if (text.includes(sign)) assert.ok(text.includes(ask), `${name}: ${sign} without ${ask}`);
    }
  }
});

test('what to do now has one owner, read by the first page and the Today page\'s plan', () => {
  const readers = [join(src, 'components', 'NextMedicine.tsx'), join(src, 'lib', 'day-plan.ts')];
  for (const path of sourceFiles(src)) {
    if (path === join(src, 'lib', 'next-step.ts') || readers.includes(path)) continue;
    assert.doesNotMatch(readFileSync(path, 'utf8'), /\bnextStep\b/, relative(src, path));
  }
});

test('every on/off setting is a SwitchRow', () => {
  for (const name of ['ReachyCard', 'NotificationSettingsForm', 'LiveHoldAdminCard', 'LineAdminCard']) {
    assert.doesNotMatch(readFileSync(join(src, 'components', `${name}.tsx`), 'utf8'), /type="checkbox"/, name);
  }
});

test('the state of each dose on the Today page has one owner: day-plan', () => {
  for (const name of ['pages/Today.tsx', 'components/TodaySlot.tsx', 'components/DoseRow.tsx', 'components/DoseBadge.tsx', 'pages/Schedule.tsx']) {
    assert.doesNotMatch(readFileSync(join(src, name), 'utf8'), /\b(?:blockOf|isDue|isOpen|expires_at|due_from|pills_remaining)\b/, name);
  }
});

test('what a page says when the server no longer lets a dose be changed has one owner: CHANGED_SINCE in doses', () => {
  for (const path of sourceFiles(src)) {
    if (path === join(src, 'lib', 'doses.ts')) continue;
    assert.doesNotMatch(readFileSync(path, 'utf8'), /\bawaiting_caregiver_confirmation\b|\balready_taken\b/, relative(src, path));
  }
});

test('whether a dose of the camera page is taken comes only from the server\'s list (the rule at the top of Intake.tsx)', () => {
  const page = readFileSync(join(src, 'pages', 'Intake.tsx'), 'utf8'), list = readFileSync(join(src, 'hooks', 'useDoseList.ts'), 'utf8');
  assert.match(page.slice(0, 2000), /ONE RULE for what it says about a dose/);
  // One writer of the list, and the page has no hand on it; every request of both has an end.
  assert.equal(list.match(/\bsetItems\(/g)?.length, 1);
  assert.doesNotMatch(page, /\bsetItems\b|\bfetch\(/);
  assert.doesNotMatch(list, /\bfetch\(/);
  assert.doesNotMatch(page, /\.\.\.\w+, status:/, 'no copy of a dose with another status');
  // One place sends a change, and sends it again when it had no answer.
  assert.equal(list.match(/\.send\(\)/g)?.length, 1);
  assert.doesNotMatch(page, /\.send\(\)/);
  // Every request that changes a dose goes through `change`, which lets the dose go only with a proof.
  for (const url of ['/api/intake/record', '/api/intake/monitor/outcome', '/api/intake/monitor/undo', '/api/medications/intake/']) {
    const at = page.indexOf(url);
    assert.ok(at > 0 && page.indexOf(url, at + 1) === -1, `${url}: asked in one place`);
    assert.match(page.slice(at - 120, at), /change\(dose,/, url);
  }
});
