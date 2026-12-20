"""Cuts the app's fonts into small files: src/assets/fonts/*.woff2 and src/fonts.css. Only needed for a new font version:
a text with new characters needs nothing, every character of Taiwan is already in one of the files.

    python rounded-font.py <folder>    (needs fonttools and brotli)

<folder> holds, all from github.com/google/fonts/ofl, SIL Open Font License 1.1: chiron.ttf (chirongoroundtc, the Chinese),
zenmaru-Medium.ttf and zenmaru-Bold.ttf (zenmarugothic, the Latin letters), outfit.ttf (the digits), and
common.csv (github.com/chewing/libchewing-data dict/chewing/tsi.csv: how common each character is in Taiwan).
"""
import collections
import pathlib
import sys
import tempfile

from fontTools import subset
from fontTools.varLib import instancer

SRC = pathlib.Path(__file__).resolve().parents[1] / 'src'
OUT = SRC / 'assets' / 'fonts'
FROM = pathlib.Path(sys.argv[1])
BLOCK = 180    # characters in a file that is only read for a rare character: 50 to 75 kB

# What the first page and the frame say in each weight: one small file, the only one most visits read.
FIRST = {
    700: '早午晚安您今日天服藥時程常用功能現在不吃的了都完沒有要查到紀錄無排定我物設載入中上一次',
    500: '現在和小慈聊掃描處方我的心情服藥紀錄家人天請重新登您臉部',
}
FEATURES = ['kern', 'locl', 'ccmp', 'mark', 'tnum', 'lnum']   # tnum: the design's wide 1 in 12:00
MARKS = '·–—…「」『』、。！？（）：；～／％＋'
# Surnames and the given names of people who are 60 to 90 now.
NAMES = [
    '陳林黃張李王吳劉蔡楊許鄭謝洪郭邱曾廖賴徐周葉蘇莊呂江何蕭羅高潘簡朱鍾彭游詹胡施沈余盧梁趙顏柯翁魏孫戴范方宋鄧杜傅侯曹薛丁卓阮馬董温溫唐藍蔣石古紀姚連馮歐程湯黎阿伯母爺奶公婆先生太小姐',
    '秀英美玉淑惠麗雪珠月娥桂梅蘭芬芳貞珍華雲霞鳳嬌金銀素真敏文明志雄榮俊傑宏建國家豪輝龍福壽春德義仁忠信成宗正清水木火土山川海松柏財旺添進發興隆昌瑞祥媽爸叔姨姑女兒子孫媳',
]
# The commonest characters in the names of all 25,999 licensed medicines in Taiwan (data.fda.gov.tw, set 37, 18 Dec 2026).
MEDICINES = [
    '克錠毫注射液衣膜劑膠囊公酸絲安樂膏達舒寧美生升利可糖得乳鹽康普素痛藥力平諾特信優立胃必定妥軟林西黴水明元瑞凝炎斯敏那欣華晶洛眼咳凍脈溶口保用維大卡效福血多德膚永皮靜拉艾喜性他適國腸治隆服胺化粒愛微健比芬持續',
    '感菌能東氯佳菲因布新尼頓益士爾甲單人冒鈉通歐顆粉泰長思田醇淨二速乙貝豐羅台基每合匹漿倍坦和希消阿脂杏位黃百威強嘉止心辛派縮懸莫復應沙鼻井輸點乾清非寶待氧撮正苯汀散朗培好片醯易嗽賜勝唑噴硫索質內爽衛第子氫興疫伊抗癌伏肝喘風際中氟體栓釋酮苗命壓鈣鎮洗若麻全邁三迪汎潔輝型肌麗良補加骨葡奧約氏十來宙吉庫魯冠地氨',
]


def app_text() -> str:
    """The Chinese half of i18n.ts."""
    text = (SRC / 'i18n.ts').read_text(encoding='utf8')
    return text[text.index("'zh-TW': {"):]


def hanzi(text):
    return [c for c in dict.fromkeys(text) if '\u3400' <= c <= '\u9fff']


def big5():
    for high in range(0xA4, 0xFA):
        for low in [*range(0x40, 0x7F), *range(0xA1, 0xFF)]:
            try:
                yield bytes([high, low]).decode('big5')
            except UnicodeDecodeError:
                pass


def by_use():
    count = collections.Counter()
    for line in (FROM / 'common.csv').read_text(encoding='utf8').splitlines():
        word, number = (line.split(',') + ['', ''])[:2]
        if number.isdigit():
            for c in word:
                count[c] += int(number)
    return hanzi(''.join(c for c, _ in count.most_common()))


def cut(font, chars, name):
    options = subset.Options(flavor='woff2', hinting=False)
    options.layout_features = FEATURES
    cutter = subset.Subsetter(options)
    cutter.populate(text=''.join(chars))
    cutter.subset(font)
    font.flavor = 'woff2'
    font.save(OUT / name)


def ranges(chars):
    points = sorted(ord(c) for c in chars)
    runs = []
    for point in points:
        if runs and runs[-1][1] == point - 1:
            runs[-1][1] = point
        else:
            runs.append([point, point])
    return ','.join(f'U+{a:X}' if a == b else f'U+{a:X}-{b:X}' for a, b in runs)


def face(family, weight, name, span):
    return (f"@font-face{{font-family:'{family}';font-weight:{weight};font-display:swap;"
            f"src:url(./assets/fonts/{name}) format('woff2');unicode-range:{span}}}")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='rounded-font-', dir=FROM))   # two whole fonts of 9 MB: delete it afterwards
    for old in OUT.glob('*.woff2'):
        old.unlink()
    latin = [*map(chr, range(0x20, 0x7F)), *'‘’“”–']   # the quotes as wide as English wants them
    common, app = by_use(), hanzi(app_text())
    everything = sorted({*hanzi(''.join(big5())), *common[:9000], *app})
    rules = ['/* Made by tools/rounded-font.py: do not edit. Later rules win, so a common character is read from its small file. */']
    for weight, zen in ((500, 'Medium'), (700, 'Bold')):
        whole = subset.load_font(str(FROM / 'chiron.ttf'), subset.Options())
        cover = whole.getBestCmap()
        missing = [c for c in everything if ord(c) not in cover]
        print(weight, 'characters', len(everything), 'not in the font', ''.join(missing))
        assert not set(missing) & {*common[:5000], *app}
        options = subset.Options(hinting=False, drop_tables=['BASE', 'GDEF', 'vhea', 'vmtx', 'VORG', 'DSIG', 'VVAR', 'MVAR'])
        options.layout_features = FEATURES
        first = subset.Subsetter(options)
        first.populate(text=''.join(everything) + MARKS + '，')
        first.subset(whole)
        whole = instancer.instantiateVariableFont(whole, {'wght': weight}, inplace=True, overlap=instancer.OverlapMode.KEEP_AND_DONT_SET_FLAGS)
        source = work / f'whole-{weight}.ttf'
        whole.save(source)
        done: set[str] = set()

        def fresh(chars):
            kept = [c for c in dict.fromkeys(chars) if c not in done and ord(c) in cover]
            done.update(kept)
            return kept

        named = [('first', fresh(FIRST[weight] + '，')), ('marks', fresh(MARKS)), ('names-1', fresh(NAMES[0])), ('names-2', fresh(NAMES[1])),
                 ('medicine-1', fresh(MEDICINES[0])), ('medicine-2', fresh(MEDICINES[1]))]
        rest = fresh(sorted(app, key=lambda c: common.index(c) if c in common else 99999))
        named += [(f'app-{i // 100 + 1}', rest[i:i + 100]) for i in range(0, len(rest), 100)]
        rare = fresh(everything)
        blocks = [rare[i:i + BLOCK] for i in range(0, len(rare), BLOCK)]
        for i, block in enumerate(blocks):
            name = f'rounded-{weight}-{i + 1:02d}.woff2'
            cut(subset.load_font(str(source), subset.Options()), block, name)
            last = ord(blocks[i + 1][0]) - 1 if i + 1 < len(blocks) else ord(block[-1])
            rules.append(face('MedCare Rounded', weight, name, f'U+{ord(block[0]):X}-{last:X}'))
        for label, chars in reversed(named):
            name = f'rounded-{weight}-{label}.woff2'
            cut(subset.load_font(str(source), subset.Options()), chars, name)
            rules.append(face('MedCare Rounded', weight, name, ranges(chars)))
        name = f'rounded-{weight}-latin.woff2'
        cut(subset.load_font(str(FROM / f'zenmaru-{zen}.ttf'), subset.Options()), latin, name)
        rules.append(face('MedCare Rounded', weight, name, ranges(latin)))
    digits = subset.load_font(str(FROM / 'outfit.ttf'), subset.Options())
    digits = instancer.instantiateVariableFont(digits, {'wght': (600, 700)}, inplace=True)
    cut(digits, latin, 'outfit.woff2')
    rules.append(face('Outfit', '600 700', 'outfit.woff2', ranges(latin)))
    (SRC / 'fonts.css').write_text('\n'.join(rules) + '\n', encoding='utf8', newline='\n')


if __name__ == '__main__':
    main()
