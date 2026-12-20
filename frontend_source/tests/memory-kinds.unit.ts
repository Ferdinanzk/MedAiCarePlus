import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const src = fileURLToPath(new URL('../src/', import.meta.url));
const owner = join(src, 'lib', 'memory-api.ts');
const source = readFileSync(owner, 'utf8');
// Avoid loading the browser API's extensionless imports in Node. No requests are made.
const pureSource = source.replace(/^import \{ call \} from '\.\/reachy-api';\r?\n/m, '');
const { MEMORY_KINDS, eventDay, noteDay } = await import(
  `data:text/javascript;base64,${Buffer.from(stripTypeScriptTypes(pureSource)).toString('base64')}`
);

test('memory kinds keep the union and panel display order', () => {
  assert.deepEqual(MEMORY_KINDS, ['name', 'event', 'person', 'like', 'routine']);
  // Pin the type's derivation too: the strip-types runner cannot check type equality.
  assert.match(source, /export type MemoryKind = typeof MEMORY_KINDS\[number\];/);
  assert.match(source, /export const MEMORY_KINDS = \[[^\]]+\] as const;/);
});

test('noteDay keeps the old local unpadded month/day format', () => {
  for (const value of [undefined, null, '', 'garbage']) assert.equal(noteDay(value), '');
  for (const value of ['2026-01-02T00:30:00+08:00', '2026-12-31T23:30:00Z']) {
    const date = new Date(value);
    assert.equal(noteDay(value), `${date.getMonth() + 1}/${date.getDate()}`);
  }
});

test('the day of an event says its year when it is not this one', () => {
  const year = new Date().getFullYear();
  assert.equal(eventDay(`${year}-12-05`), '12/5');
  assert.equal(eventDay(`${year + 1}-12-25`), `${year + 1}/12/25`);
  assert.equal(eventDay(`${year - 1}-01-02`), `${year - 1}/1/2`);
});

function sourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return /\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

test('memory kinds and note dates have one owner', () => {
  const copies: string[] = [];
  for (const path of sourceFiles(src)) {
    if (path === owner) continue;
    const text = readFileSync(path, 'utf8').replace(/\/\*[\s\S]*?\*\/|\/\/[^\r\n]*/g, '');
    // Lists (including Set inputs) and unions, in any order, quote style or spacing.
    const lists = text.match(/(['"`](?:name|event|person|like|routine)['"`]\s*[,|]\s*)+['"`](?:name|event|person|like|routine)['"`]/g) ?? [];
    if (lists.some(list => MEMORY_KINDS.every((kind: string) =>
      new RegExp(`['"\x60]${kind}['"\x60]`).test(list)))) {
      copies.push(`${relative(src, path)}: duplicated memory kinds`);
    }
    if (/\.getMonth\s*\(\s*\)\s*\+\s*1\s*\}\s*\/\s*\$\{/.test(text)) {
      copies.push(`${relative(src, path)}: duplicated note date format`);
    }
  }
  assert.deepEqual(copies, [], 'Use MEMORY_KINDS and noteDay from src/lib/memory-api.ts');
});
