// Kebbi's browser is Chrome 88 (its Android 9 cannot take a newer one by itself). Tailwind 4 writes for Chrome 111, so
// two steps translate for it; vite.config.ts's `target` does the rest (colours, screen sizes). Newer browsers read the
// same result.
import tailwindcss from '@tailwindcss/postcss'
import cascadeLayers from '@csstools/postcss-cascade-layers'
import autoprefixer from 'autoprefixer'

/** `translate`, `scale` and `rotate` (Chrome 104) written as `transform`, and gradients without the colour space they
 *  are mixed in (Chrome 111), each only for a browser without the newer form. */
const asTransform = {
  translate: (value) => `translate(${value.trim().split(/\s+(?![^(]*\))/).join(', ')})`,
  scale: (value) => `scale(${value.trim().split(/\s+(?![^(]*\))/).join(', ')})`,
  rotate: (value) => `rotate(${value})`,
}

const olderForms = {
  postcssPlugin: 'older-forms',
  OnceExit(root, { AtRule, Rule }) {
    const without = (newer, decl, prop, value) => {
      const old = new AtRule({ name: 'supports', params: `not (${newer})` })
      old.append(new Rule({ selector: decl.parent.selector }).append({ prop, value }))
      decl.parent.after(old)
    }
    root.walkDecls(/^(translate|scale|rotate)$/, (decl) => {
      if (decl.value === 'none' || decl.parent.type !== 'rule') return
      without('translate: none', decl, 'transform', asTransform[decl.prop](decl.value))
    })
    root.walkDecls('--tw-gradient-position', (decl) => {
      const plain = decl.value.replace(/ in [a-z]+$/, '')
      if (plain !== decl.value) without('background-image: linear-gradient(in lab, red, red)', decl, decl.prop, plain)
    })
  },
}

export default {
  plugins: [tailwindcss(), cascadeLayers(), olderForms, autoprefixer()],
}
