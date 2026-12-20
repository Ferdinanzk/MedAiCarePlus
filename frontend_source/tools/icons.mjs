// Adds drawings to src/components/ui/icons.ts, the app's only icons: Google's Material Symbols (Apache License 2.0).
//   node tools/icons.mjs delete mic:fill home:thin
// A name alone is the design's bold outline; `:fill` is the filled drawing, `:thin` the tab bar's light outline.
// Names: https://fonts.google.com/icons
import { readFileSync, writeFileSync } from 'node:fs'

const FILE = new URL('../src/components/ui/icons.ts', import.meta.url)
const FROM = 'https://raw.githubusercontent.com/google/material-design-icons/master/symbols/web'
const LOOK = { bold: '_wght700', fill: '_wght700fill1', thin: '' }

/** A few of Google's files are still drawn on 24 by 24, from the top: brought to the 960 by 960 of all the others, which
 *  ends at 0 (Icon.tsx has one viewBox). */
const PAIRS = { M: 'xy', L: 'xy', T: 'xy', Q: 'xyxy', S: 'xyxy', C: 'xyxyxy', H: 'x', V: 'y', Z: '' }
function onOneGrid(path) {
  const parts = [...path.matchAll(/([a-zA-Z])([^a-zA-Z]*)/g)].map(([, command, rest]) => [command, (rest.match(/-?(?:\d+\.?\d*|\.\d+)/g) ?? []).map(Number)])
  if (parts.some(([, numbers]) => numbers.some((number) => Math.abs(number) > 60))) return path
  return parts.map(([command, numbers], at) => {
    const axes = PAIRS[command.toUpperCase()]
    if (axes === undefined) throw new Error(`a command this does not know: ${command}`)
    const fixed = command === command.toUpperCase()
    return command + numbers.map((number, index) => {
      const down = (fixed || (at === 0 && index < 2)) && axes[index % axes.length] === 'y' ? 960 : 0
      return Math.round((number * 40 - down) * 10) / 10
    }).join(' ')
  }).join('')
}

const text = readFileSync(FILE, 'utf8')
const icons = new Map([...text.matchAll(/^ {2}(\w+): '(.+)',\r?$/gm)].map(([, name, path]) => [name, onOneGrid(path)]))
for (const wanted of process.argv.slice(2)) {
  const [name, look = 'bold'] = wanted.split(':')
  const answer = await fetch(`${FROM}/${name}/materialsymbolsoutlined/${name}${LOOK[look]}_24px.svg`)
  const path = answer.ok && (await answer.text()).match(/<path d="([^"]+)"\/>/)?.[1]
  if (path) icons.set(look === 'bold' ? name : `${name}_${look}`, onOneGrid(path))
  else console.error(`no drawing called ${wanted}`)
}
const lines = [...icons].sort(([a], [b]) => (a < b ? -1 : 1)).map(([name, path]) => `  ${name}: '${path}',`)
writeFileSync(FILE, `${text.slice(0, text.indexOf('export const ICONS'))}export const ICONS = {\n${lines.join('\n')}\n};\n\nexport type IconName = keyof typeof ICONS;\n`)
