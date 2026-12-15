"""小慈's names: one list for everything that reads a transcript for them (16 Nov 2026, the wake call).

The robot is 小慈 (Xiao Ci); it also answers to 日希 and "Reachy" (and so "Reachy Mini": a transcript of it starts with
the Reachy form). Three readers share this list:
- attention.has_name and confirm_name, which confirm the keyword spotter's hit (services/side_talk.py) on SenseVoice's
  transcript of the utterance: in a live chat (the attention gate) and for the wake call (services/wake.py);
- tool_intents, which drops the call name around the patient's words in GPT-Live's transcript (NAME_LEAD, ...);
- current_time, which drops it from a place asked about.

CHINESE: both scripts where they differ (SenseVoice writes Simplified, GPT-Live's transcript either script); 小茨 and
小瓷 are how SenseVoice wrote 小慈 (15 Nov 2026), 瑞奇 and 瑞希 how GPT-Live wrote Reachy. LATIN: lower case; 'rachie',
'richi' and 'regy' are how SenseVoice wrote "Reachy" and "Reachy Mini" (16 Nov 2026: 'Richi Min', 'Regy Min', 'Rachie
many', 'Rachie,你在吗'), 'ricie', 'rici', 'rci', 'richie', 'ritchie' and 'ricchi' earlier ones, 'rishi' and 'richy'
GPT-Live's. "Richie" cannot be told from "Reachy" by its sound, so it counts. Never 小词 / 小詞 (小詞典), 消磁, 日系 or
日期: sound-alikes the spotter fires on (models/attention/SOURCE.md).

RI_XI: every rì xī SenseVoice may write for 日希 (it wrote 日西 and 日息). Only the confirm step reads it, where the
spotter has already heard rì xī: elsewhere 日夕 or 日吸 in a sentence are ordinary words.

The sound of 小慈 (17 Nov 2026, measured on this user's own voice: 10 calls sent as Telegram voice messages):
SenseVoice never wrote her 小慈 as any form of CHINESE. It wrote 小次, 小池, 小吃, 小车, 小吃, 小池, 'Xzi', '小ia池',
「小次，你知道谁在讲话吗？」 and 「小次，你听到我的声音吗？」 (her cí is heard as cì, chī, chí or chē; synthetic calls also
gave 小辞, and GPT-Live wrote 小刺), so the strict list confirmed 0 of 10 and every real call was taken back as a
sound-alike. So, only where the keyword spotter heard 小慈 (its word, never 日希 or Reachy), the confirm step also takes
a call that sounds like xiǎo cí, decided by sound rather than a list of spellings (attention.SOUND_CALL, sound_call):
XIAO (or a Latin x / xiao) and one ci, chi or che syllable in any tone (SOUND_SYLLABLES, every character of those
syllables in both scripts, written by hand: the image has no pinyin library; LATIN_XIAO and LATIN_SYLLABLE for
SenseVoice's Latin spellings), at the utterance's start (after greetings such as 喂 or 你好) and followed by
punctuation, 你 / 妳 / 您, 拜 / 掰 or the end (the call said twice, 「小次小次」, is one call). That boundary keeps out
小词典, 小吃店, 小池塘, 小车子, 小次郎, 小刺猬 and 小磁铁. On 21 Nov 2026 the user explicitly added 小四 (sì):
that spelling now confirms in the same call position after the spotter heard 小慈. Other si / shi and zi Chinese
spellings stay excluded (小子 / 小紫 / 小时候). The earlier calibration below predates this expansion. Measured end to end with the
four-tone keywords (side_talk.KEYWORDS): 9 of her 10 calls confirmed on the clean recording, no false accept in
1.85 h of ordinary speech (the spotter never fired on it), 2 of 1056 engineered sentences (「小词，你查一下」). The
ambiguity that remains, accepted: an utterance that starts 「小吃，」 or 「小车？」, or calls someone 小池 / 小迟 / 小赤,
wakes 小慈 when the spotter also fires on it (it never did in 100 such synthetic clips). The sound is never in
CHINESE: tool_intents, current_time, wake._CALL and a name the spotter missed (the relay's no-spotter check) read the
strict list alone. GPT-Live's own transcript of a named utterance, the second confirm of a name SenseVoice rejected
(live_session, in a chat only), reads the same two rules in call position (attention.gpt_live_call).

USER_CALLS (7 Dec 2026, the user: "小紫, 小池 add alternate words"): in a chat with people around, SenseVoice wrote the
user's 小慈 as 小紫 (excluded until then) and as 小池 said in one breath with a request (「小池跳舞给我看」, which the
boundary above refused), so 小慈 stayed quiet. These two count as a call at the utterance's start whatever follows,
except a word they begin (USER_CALL_NOT: 小池塘, 小池子, 小紫色), still only after the spotter heard 小慈 (SOUND_CALL,
the same readers). The goodbye rule (conversation.wants_to_end) reads every name here as her name too.
"""

CHINESE = ("小慈", "曉慈", "晓慈", "筱慈", "小茨", "小瓷", "日希", "瑞希", "瑞奇")
LATIN = ("reachy", "rachie", "richi", "regy", "ricie", "rici", "rci", "richie", "ritchie", "ricchi", "rishi", "richy")
RI_XI = "日[希西息夕曦溪熙惜昔吸析嬉犀稀悉]"
XIAO = "小晓曉筱"
SOUND_SYLLABLES = ("疵呲跐" "慈辞辭词詞磁瓷茨雌祠糍餈鹚鷀鶿" "此泚玼" "次刺赐賜佽莿"   # cī cí cǐ cì
                   "吃喫痴癡嗤蚩笞鸱鴟眵媸螭魑哧" "池迟遲持驰馳匙弛墀踟篪坻茌"    # chī chí
                   "尺齿齒耻恥侈豉褫" "赤斥翅炽熾叱饬飭敕勅啻"                    # chǐ chì
                   "车車砗硨" "扯" "彻徹撤澈掣坼" "四")                           # chē chě chè; user-added sì
LATIN_XIAO = r"x(?:iao|iau|yao)?"                                   # 'Xzi', 'Xiao次i'
LATIN_SYLLABLE = r"(?:ts|tz|c|z)(?:ih|i|u|y)?|ch(?:ih|i|y)?|ch(?:e|eh)"
USER_CALLS = ("小池", "小紫")   # the user's own spellings (7 Dec 2026): a call whatever follows, see above
USER_CALL_NOT = "塘子色"        # ... except a word they begin: 小池塘, 小池子, 小紫色

ZH = "|".join(CHINESE)                       # an alternation, for a regular expression
EN = "|".join(LATIN)
EN_WORD = rf"(?<![a-z'])(?:{EN})(?![a-z'])"  # a Latin form as a whole word (case-insensitive patterns)

# Closing-only recognizer variants; only the farewell parser reads these, never wake/attention.
FAREWELL_FORMS = ("小吃", "小陈", "小陳", "小时", "小時")
# A short address beside an explicit goodnight may be truncated or mistranscribed.
# This fragment is closing-only, never evidence for waking or accepting side talk.
FAREWELL_ADDRESS = rf"(?:[{XIAO}][\u3400-\u9fff]?|{LATIN_XIAO}(?: ?(?:{LATIN_SYLLABLE}|si))?)"
