import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const src = fileURLToPath(new URL('../src/', import.meta.url));
const owner = join(src, 'lib', 'download.ts');

function sourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return /\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

test('download object URLs have one owner', () => {
  const copies: string[] = [];
  for (const path of sourceFiles(src)) {
    if (path === owner) continue;
    const text = readFileSync(path, 'utf8');
    for (const match of text.matchAll(/\bURL\s*\.\s*(?:createObjectURL|revokeObjectURL)\b/g)) {
      const line = text.slice(0, match.index).split('\n').length;
      copies.push(`${relative(src, path)}:${line}`);
    }
  }
  assert.deepEqual(copies, [], 'Use downloadBlob from src/lib/download.ts');
  const source = readFileSync(owner, 'utf8');
  assert.match(source, /\bURL\s*\.\s*createObjectURL\b/);
  assert.match(source, /\bURL\s*\.\s*revokeObjectURL\b/);
});
