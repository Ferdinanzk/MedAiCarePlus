import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import ts from 'typescript';
import { clockTime } from '../src/lib/doses.ts';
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
    assert.equal(clockTime(value), new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
  }
});

test('calendar dates retain local midnight, year boundaries and invalid input behavior', () => {
  assert.equal(isoDate(new Date(2026, 0, 1, 0, 1)), '2026-01-01');
  assert.equal(isoDate(new Date(2026, 11, 31, 23, 59)), '2026-12-31');
  assert.equal(isoDate(new Date(2024, 1, 29)), '2024-02-29');
  assert.equal(isoDate(new Date('invalid')), 'NaN-NaN-NaN');
});
