import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const src = fileURLToPath(new URL('../src/', import.meta.url));
const owner = join(src, 'lib', 'face-auth.ts');

function sourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return /\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

test('bearer headers have one owner', () => {
  const copies: string[] = [];
  for (const path of sourceFiles(src)) {
    const lines = readFileSync(path, 'utf8').split(/\r?\n/);
    if (path === owner) continue;
    lines.forEach((line, index) => {
      if (line.includes('Bearer ${')) {
        copies.push(`${relative(dirname(src), path)}:${index + 1}`);
      }
    });
  }
  assert.deepEqual(copies, [], 'Build bearer headers only in src/lib/face-auth.ts');
  assert.ok(readFileSync(owner, 'utf8').includes('Bearer ${'), 'The owner must build the bearer header');
});
