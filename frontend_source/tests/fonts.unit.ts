// Every character of Taiwan has its place in the app's own rounded font, in both weights: a title never shows one half in
// another font (the fault of the design's Japanese one).
import assert from 'node:assert/strict'
import { existsSync, readFileSync, statSync } from 'node:fs'
import { test } from 'node:test'
import { brotliDecompressSync } from 'node:zlib'

const src = new URL('../src/', import.meta.url)
const css = readFileSync(new URL('fonts.css', src), 'utf8')
const i18n = readFileSync(new URL('i18n.ts', src), 'utf8')
const faces = [...css.matchAll(/font-family:'([^']+)';font-weight:([\d ]+);.*?url\((.+?)\).*?unicode-range:([^}]+)\}/g)].map(([, family, weight, file, ranges]) => ({
  family, weight, file: new URL(file, src), ranges: ranges.split(',').map((range) => range.slice(2).split('-').map((point) => parseInt(point, 16))),
}))

/** The characters a .woff2 file really holds: its cmap table, the first entry of the file's table list that says so. */
function holds(file: URL): Set<number> {
  const data = readFileSync(file)
  const tables: { cmap: boolean; length: number }[] = []
  let at = 48
  const number = () => { let value = 0; for (;;) { const byte = data[at++]; value = value * 128 + (byte & 127); if (byte < 128) return value } }
  for (let left = data.readUInt16BE(12); left > 0; left--) {
    const flags = data[at++], known = flags & 63
    if (known === 63) at += 4
    const plain = number()
    const changed = known === 10 || known === 11 ? flags >> 6 !== 3 : flags >> 6 !== 0
    tables.push({ cmap: known === 0, length: changed ? number() : plain })
  }
  const fonts = brotliDecompressSync(data.subarray(at, at + data.readUInt32BE(20)))
  let start = 0
  for (const table of tables) { if (table.cmap) break; start += table.length }
  const found = new Set<number>()
  for (let index = 0; index < fonts.readUInt16BE(start + 2); index++) {
    const map = start + fonts.readUInt32BE(start + 8 + index * 8)
    if (fonts.readUInt16BE(map) === 12) {
      for (let group = 0; group < fonts.readUInt32BE(map + 12); group++) {
        for (let point = fonts.readUInt32BE(map + 16 + group * 12); point <= fonts.readUInt32BE(map + 20 + group * 12); point++) found.add(point)
      }
    } else if (fonts.readUInt16BE(map) === 4) {
      const segments = fonts.readUInt16BE(map + 6) / 2
      for (let segment = 0; segment < segments; segment++) {
        for (let point = fonts.readUInt16BE(map + 16 + (segments + segment) * 2); point <= fonts.readUInt16BE(map + 14 + segment * 2); point++) found.add(point)
      }
    }
  }
  return found
}

const held = new Map(faces.map(({ file }) => [file.href, holds(file)]))
/** As a browser chooses: the last rule whose range has the character. */
const missing = (characters: Iterable<string>, weight: string) => [...characters].filter((character) => {
  const point = character.codePointAt(0)!
  const face = faces.findLast((one) => one.family === 'MedCare Rounded' && one.weight === weight && one.ranges.some(([from, to = from]) => point >= from && point <= to))
  return !face || !held.get(face.file.href)!.has(point)
})

const chinese = new Set(i18n.slice(i18n.indexOf("'zh-TW': {")).match(/[㐀-鿿，。、？！：；「」（）·…—]/g))
const common = new Set<string>()   // Big5's first level: the 5,401 characters in daily use
for (let high = 0xA4; high <= 0xC6; high++) {
  for (let low = 0x40; low <= 0xFE; low++) {
    if ((low > 0x7E && low < 0xA1) || (high === 0xC6 && low > 0x7E)) continue
    common.add(new TextDecoder('big5').decode(Uint8Array.of(high, low)))
  }
}

for (const weight of ['500', '700']) {
  test(`weight ${weight}: every character of the Chinese texts, and the 5,401 of daily use`, () => {
    assert.ok(chinese.size > 600 && common.size === 5401, `${chinese.size} and ${common.size} characters`)
    assert.deepEqual(missing(chinese, weight), [])
    assert.deepEqual(missing(common, weight), [])
    assert.deepEqual(missing('MedAiCarePlus 500 mg 0123456789', weight), [])
  })
}

test('the files are small, and their licences go with the app', () => {
  for (const { file } of faces) assert.ok(statSync(file).size < 80_000, file.pathname)
  for (const name of ['chiron-goround-tc', 'zen-maru-gothic', 'outfit', 'material-symbols']) {
    assert.ok(existsSync(new URL(`../public/licences/${name}.txt`, import.meta.url)), name)
  }
  assert.doesNotMatch(css + readFileSync(new URL('index.css', src), 'utf8'), /https?:/)   // nothing is asked of Google
})
