// The dashboard must also work on Kebbi, whose browser is Chrome 88 (postcss.config.js, vite.config.ts).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import postcss from 'postcss'
import config from '../postcss.config.js'
import { build } from 'vite'

const SOURCE = `@import "tailwindcss" source(none);
@source inline("translate-x-5 scale-95 rotate-180 bg-gradient-to-r from-[#0057B8] to-[#003D82] md:flex");
.by-hand { color: red }`

const css = (await postcss(config.plugins).process(SOURCE, { from: import.meta.filename })).css

test('no cascade layer is left, and a class of our own still wins over the reset', () => {
  assert.doesNotMatch(css, /@layer/)
  assert.match(css, /\.by-hand/)
})

test('a browser without translate, scale and rotate gets them as transform', () => {
  for (const form of ['translate(var(--tw-translate-x), var(--tw-translate-y))', 'scale(var(--tw-scale-x), var(--tw-scale-y))', 'rotate(180deg)'])
    assert.ok(css.includes(`transform: ${form}`), form)
  assert.equal(css.split('@supports not (translate: none)').length - 1, 3)
})

test('a browser that cannot mix colours in oklab still gets the gradient', () => {
  assert.match(css, /@supports not \(background-image: linear-gradient\(in lab, red, red\)\)[^}]*--tw-gradient-position: to right;/)
})

test('the build aims at Chrome 88', async () => {
  const result = await build({ root: new URL('..', import.meta.url).pathname.replace(/^\/(\w:)/, '$1'), logLevel: 'silent', build: { write: false } })
  const files = (Array.isArray(result) ? result[0] : result) as { output: { fileName: string; source?: unknown }[] }
  const sheet = String(files.output.find((file) => file.fileName.endsWith('.css'))?.source)
  assert.doesNotMatch(sheet, /oklch\(|width\s*>=/)
})
