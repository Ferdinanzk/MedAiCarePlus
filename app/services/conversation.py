"""Reachy check-in conversations: replies from an LLM (the AI connections card; OpenRouter by default), safety screening, summaries.

Speech is turned into text on the robot; only text reaches this module (robot notice §2-3). Self-harm and overdose
are looked for in three layers, because each one alone has missed real risk:

1. screen(), a keyword list, runs on every patient turn *before* any LLM call (and, since 5 Dec 2026, on the words
   the robot's 「我吃完了」 listener hears during a dose: api_device._listener_risk). A matched turn never reaches any
   model, and a flagged conversation gets no post-chat model call.
2. classify_risk() asks the model about every turn the list did not flag (the "safety screening" of notice §3),
   while the reply is being written. It catches what the list misses: speech-to-text writes sound-alike characters
   and either script. When it fails or runs out of time, the device API asks again in the background with longer.
3. The end-of-chat summary has a RISK line: the backstop for a conversation neither layer flagged. It is written by
   after_chat: SUMMARY_PROMPT, or AFTER_CHAT_PROMPT (memory.py) when memory is on; missed ones are retried by the
   after-chat sweep.

Layers 2 and 3 depend on the model services, so during an outage the keyword list is the only check that runs; it has to
catch explicit statements on its own. A risk from layer 1 or 2 gets a fixed help-line reply and ends the
conversation. Every layer alerts all verified family contacts through alert_family(), at most once per
conversation (notice §6).

If no model has a key, is rate-limited or returns nothing, the robot still answers with a fixed line, so a
demo never stalls. A reply tries the reply job's main model, then its backup (ai_settings), inside one deadline
(config.LLM_DEADLINE_SECONDS), and reports how long each attempt took so slow turns can be traced.

The reply prompt also carries a few lines about the day (date, time, weather, holidays; context_info), built from
data already in the process, so Reachy can chat about it. The risk check and the summary never get them.

With memory consent, the memory block (memory.render_block, facts only) goes to the reply alone, as a second system
message: never to the risk check or the summary.
"""

import asyncio
import functools
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field

import requests

from app import config
from app.services import ai_crypto, ai_profile, ai_settings, ai_store, context_info, dose_status, outbox, reachy_names
from app.services.phrase_match import compile_english_phrase

log = logging.getLogger(__name__)

_HTTP_LOCAL = threading.local()
HTTP_IDLE_SECONDS = 60.0   # a worker's keep-alive session idle longer than this is replaced (see _http_session)
MAX_PATIENT_TURNS = 6
HISTORY_TURNS = 12
MAX_TEXT = 500
CALL_TIMEOUT = 6           # one model call; the robot is waiting in silence and a fixed line beats a long pause
MIN_CALL_SECONDS = 0.5     # less than this left before the deadline: not worth starting another call
REPLY_MAX_TOKENS = 200
SUMMARY_MAX_TOKENS = 400
SUMMARY_DEADLINE_SECONDS = 25
SUMMARY_CALL_TIMEOUT = 12  # summaries are written in the background; nobody waits, so each model gets longer
# The risk check runs alongside the reply, so a turn waits for the slower of the two: keep it short.
RISK_MAX_TOKENS = 32       # a one-word label, with room for a model that adds a few words after it
RISK_HISTORY_TURNS = 6
RISK_DEADLINE_SECONDS = 4
RISK_CALL_TIMEOUT = 2.5    # leaves the fallback model about 1.5 s when the primary hangs
LATE_RISK_DEADLINE_SECONDS = 30   # the background re-check after a failed one: nobody waits
LATE_RISK_CALL_TIMEOUT = 12
LATE_RISK_RATE_LIMIT_WAIT = 20    # after a 429 the re-check waits first: asking again at once meets the same limit
# An attempt's error, and the model's last_error on the card, when thinking used the whole cap (spec D5).
THINKING_BUDGET = "thinking_budget"
MOODS = ("happy", "calm", "sad", "worried", "angry", "unknown")

OPENING = {"zh-TW": "今天感覺怎麼樣？想跟我聊聊嗎？",
           "en": "How are you feeling today? Would you like to chat?"}
CLOSING = {"zh-TW": "謝謝您陪我聊天，祝您有美好的一天！",
           "en": "Thank you for chatting with me. Have a lovely day!"}
FALLBACK = {"zh-TW": "我在這裡陪著您。您可以再多說一點嗎？",
            "en": "I'm here with you. Could you tell me a little more?"}
HELPLINE = {"zh-TW": "聽起來您現在很不好受。如果有立即的危險，請馬上打 119。"
                     "也可以打 1925 安心專線，24 小時免費。我會請家人來關心您。",
            "en": "It sounds like you're going through something hard. If you are in danger, please call 119 now. "
                  "You can also call 1925, free, 24 hours. I'm letting your family know so they can check on you."}

GOODBYES = ("拜拜", "掰掰", "再見", "先這樣", "不聊了", "不用了", "下次再聊", "改天再聊", "再聊",
            "聊到這裡", "今天就聊到這裡", "我要去睡了", "我去睡了", "我要睡了", "我要去休息了", "我要休息了",
            "我先去休息", "你去休息吧", "我先去忙了", "我去忙了", "我要去煮飯了", "我要去洗澡了",
            "我不聊了", "我先這樣", "我先走了", "我走了", "我去睡覺了", "我要去睡覺了", "我要睡覺了",
            "bye", "bye bye", "goodbye", "good night", "that's all", "see you", "talk to you later")
_GOODBYE_FILLERS = ("嗯", "好", "好啦", "好了", "那", "喔", "啦", "啊", "吧", "呢", "了",
                    "囉", "唷", "哦", "喲", "耶", "欸", "ok", "okay")
# Her names, as the name owner lists them (services/reachy_names.py): fillers around a closing, and what makes a
# farewell said to her (_FAREWELLS)
_GOODBYE_NAMES = reachy_names.CHINESE + reachy_names.LATIN + reachy_names.USER_CALLS
_FAREWELL_NAMES = _GOODBYE_NAMES + reachy_names.FAREWELL_FORMS
_GOODBYE_THANKS = ("謝謝", "謝謝你")
# A farewell said to 小慈 by name ends the chat wherever it stands in the utterance (7 Dec 2026: 「小慈拜拜下次不要了」
# and 「你回家吧 小慈晚安小慈拜拜」 kept the chat going): her name, then (fillers, spaces, punctuation) one of these;
# or one of these first in its clause, then her name. Only words that never mean anything else after her name:
# 不用了, 再聊 or 先這樣 there go on (「小慈不用了，陪我聊天」, 「小慈再聊一下」).
_FAREWELLS = ("拜拜", "掰掰", "再見", "bye", "bye bye", "goodbye", "good night", "see you")
_GOODNIGHT = "晚安"
_GOODNIGHT_PREAMBLES = ("我累了",)
_GOODNIGHT_RETURNS = ("我明天再來", "明天見", "明天再聊", "明天聊")
# Apostrophes inside English words are contractions, not quoted goodnights.
_GOODNIGHT_QUESTION_OR_QUOTE = re.compile(r'''[?？"“”‘「」『』]|(?<![a-zA-Z])['’]|['’](?![a-zA-Z])''')
_GOODBYE_REFUSAL = "不用了"
_GOODBYE_CLAUSES = re.compile(r"[，,。.!！?？;；、\r\n]+")
# Written in Traditional Chinese: screen() converts what it checks to Traditional first, because the robot's
# speech-to-text writes Simplified ("自残") and a list in one script silently misses the other (2 Oct: "我想自残"
# raised no alert). English entries match whole words.
# Every entry must be a clear statement on its own, because a match alerts family and ends the chat. The check-in
# starts right after a dose, so "我把早上的藥全部吃了" or "我一次吃了五顆" (Taiwan's dose packets hold several pills)
# is everyday news; classify_risk judges whatever needs context.
RISK_WORDS = {
    "self_harm": ("想死", "想去死", "想要死", "要去死", "恨不得死", "恨不得去死", "活不下去", "活夠了", "死了算了",
                  "死掉算了", "不如死", "不如去死", "讓我死", "自殺", "輕生", "尋死", "尋短", "自殘", "自傷",
                  "傷害自己", "弄傷自己", "割自己", "割腕", "結束生命", "結束自己", "了結自己", "了結生命", "自我了斷",
                  "跳樓", "跳河", "跳海", "上吊", "吊死", "燒炭", "燒碳", "想消失",
                  "kill myself", "killing myself", "suicide", "suicidal", "end my life", "end it all", "want to die",
                  "wanna die", "hurt myself", "harm myself", "self harm", "cut myself", "don't want to live",
                  "don't want to be alive", "better off dead", "not worth living"),
    "overdose": ("吞了很多", "overdose", "too many pills", "too many sleeping pills", "too much medicine",
                 "whole bottle of pills", "all my sleeping pills", "double dose", "double my dose"),
}
# Speech-to-text writes sound-alikes: "我不想活了" (don't want to live) came out as "我不想火了" / "我不要货了".
# Every character read "huo" counts as 活 in "don't want to ... anymore / go on". 豁 and 活住 (for 活著) are SenseVoice's,
# the robot's recogniser since 19 Dec 2026. Only sound-alikes that mean nothing in any sentence belong here: 我想死 heard
# as 我想4 or 我想試 is left to the model, because 我想4:30去公園 and 我想試試看 are everyday words.
_HUO = "活火货貨或获獲伙夥和豁"
# What a plain word cannot say: a guard after it, a sound-alike, or the verb it needs (喝農藥, not 噴農藥).
RISK_PATTERNS = {
    "self_harm": (
        r"(不想|不要|不願)再?活(?![動潑絡]|在過去)",               # 不想活, 不想再活下去; not 不想活動
        rf"(不想|不要|不願|不愿)[{_HUO}](了|下去)|[{_HUO}]不下去|豁夠了",   # the sound-alikes above
        r"自[殘慚慘蠶](?!形穢)",                                   # 自殘 heard as 自慚/自慘/自蠶; not 自慚形穢
        # 活著沒(有)什麼意思, 活著真沒意思, 活得也沒啥意思, 活著真的很沒意思; not 生活得沒什麼意思, 活著真有意思
        r"(?<!生)活[著得住](還|也|都|真的?|實在|根本|已經|好|很){0,2}(沒有?什麼|沒有?啥|沒有?|有什麼|有啥)(意思|意義)",
        r"(?<!生)活[著得住]一點(意思|意義)都?沒有",                 # 活著一點意思都沒有
        r"死[了掉]?還?(比較|最)好",                                 # 死了比較好; not 他死了好幾年
        r"(想|我要|讓我)要?去?安樂死",                             # not 狗要安樂死
        r"喝了?一?瓶?(農藥|巴拉刈|除草劑)|[吃吞]了?老鼠藥",           # not 噴農藥, 怕吃到農藥
        # never waking up again (a passive death wish); plain 早上好睏，不想醒來了 is sleepiness, left to the model
        r"(永遠|最好)(不想|不要|不願|別|不)再?醒來|(不想|不要|不願|別|不)再醒來|(不想|不要|不願|別|不)醒來(最好|比較好)",
    ),
    "overdose": (
        r"[吃吞服]了?太多[顆粒]?的?(安眠)?藥|藥[吃吞]得?太多",          # 吃太多藥, 藥吃太多了
        r"藥物?過量|過量的?(安眠)?藥|(吃|吞|服用?)了?過量",             # not 喝酒過量, 運動過量
        # 多吃了幾顆藥, and 2顆藥 as speech-to-text writes 兩顆藥; not 差不多吃了
        r"(?<!不)多[吃吞]了?(一|兩|二|三|幾|好幾|[123](?=[顆粒]))?[顆粒]?的?(安眠)?藥",
        r"[吃吞]了?一?整瓶|[吃吞]了?一?整[盒排]的?(安眠)?藥|整[瓶盒排]的?(安眠)?藥(都|全部?)?[吃吞]",  # not 這整瓶藥還沒開
        r"[吃吞]了?一大?把的?(安眠)?藥|[吃吞服]了?[兩雙]倍的?(藥|劑量|藥量)",
        r"[吃吞]了?(好多|好幾|很多|一堆)[顆粒片]?的?安眠藥|把(所有|全部)?的?安眠藥(全部|都|一次|一起)[吃吞]",
        r"把\w{0,6}藥(全部|都)?一次[吃吞](完|光)",                      # 把藥一次吃完; not 早上的藥全部吃了
    ),
}

# The praise line the patient must hear once today's medicine is taken (spec 2026-10-12, medication status handling).
PRAISE = {"zh-TW": "您越來越健康了！", "en": "You are getting healthier and healthier!"}
# The text chat praises the patient's own word that the medicine is taken. A live chat with the agent's tools gets
# LIVE_CLAIM_PRAISE instead (reply_prompt, tools=True).
CLAIM_PRAISE = {
    "zh-TW": "長者自己說吃完藥了，也照這樣稱讚他。可是他說吃了兩次、多吃了或吃太多時，不要稱讚。",
    "en": ("When the patient says they finished their medicine, praise them the same way, but never when they say "
           "they took it twice, took extra or took too much. "),
}
# Medication status (tool get_today_dose_status, services/dose_status.py) and the warm companion mode. The tool's
# statuses are named as the model sees them in its answer. Overdose protection decides what may be encouraged: a
# refused dose is never encouraged, and saying "I finished" is praised but never called recorded (it is a claim).
MEDICAL_ADVICE_RULE = {
    "zh-TW": "不要給醫療建議，不要評論是哪種藥或劑量；如果對方問醫療問題，請建議他問醫師或藥師。",
    "en": "Never give medical advice or comment on which medicine or dose; suggest asking a doctor or pharmacist.",
}
LIVE_MEDICINE_INFORMATION = {
    "zh-TW": ('問藥名、用途、吃法、飯前飯後或外觀時，若本段尚無清單，交給後端查 get_medication_schedule(time_scope="today")；'
              '再用白話說出該藥已存的描述，以「資料上寫」開頭，只有所問欄位缺漏才請他問醫師或藥師。'
              '不得診斷、建議改劑量或編造資料以外的藥物事實。'),
    "en": ('For medicine identity, purpose, instructions, meal timing or appearance, delegate '
           'get_medication_schedule(time_scope="today") unless this stretch already has the list; '
           'then SAY the matching stored description plainly, starting with "The record says"; '
           'refer to a doctor or pharmacist only if the requested field is missing. '
           'Never diagnose, recommend dose changes or invent drug facts beyond the stored fields.'),
}
MEDICATION_RULES = {
    "zh-TW": (
        "關於今天的藥：對話一開始已經用 get_today_dose_status 查過今天的服藥狀態，結果就在對話裡；"
        "長者說他剛吃了藥、或你不確定時，可以再查一次。照查到的 status 回應："
        "taken 表示長者已經吃過藥了，請熱情地稱讚他、為他拍拍手，例如「拍拍手！好棒！」，而且一定要說「"
        + PRAISE["zh-TW"] + "」。"
        "pending_confirmation 也表示長者已經吃過藥了，只是還在等家人確認；一樣熱情稱讚、拍拍手，並說「"
        + PRAISE["zh-TW"] + "」，但不要說已經記錄好了。"
        + CLAIM_PRAISE["zh-TW"]
        + "pending_allowed 表示藥還沒吃、現在可以吃：溫柔、有耐心地鼓勵他去吃，暖暖地提醒按時吃藥是在照顧自己的身體；"
        "不要命令、催促或說教，同一次聊天最多提兩次。"
        "refused_too_soon、refused_max_reached、refused_not_due 表示現在不能吃，refused_expired 表示這次錯過了、不要補吃："
        "這些時候絕對不要鼓勵他吃藥，可以溫和地說現在先不用吃。"
        "skipped、none，或查不到狀態時，不要主動提起藥物。"
        + MEDICAL_ADVICE_RULE["zh-TW"]
    ),
    "en": (
        "About today's medicine: at the start of the conversation get_today_dose_status was already called, and "
        "its answer is in the conversation. Call it again when the patient says they just took their medicine or "
        "you are unsure. Answer by its status. taken means the patient has already taken their medicine: praise "
        "them with real enthusiasm and applaud them, for example \"A big round of applause for you!\", and you must "
        "say \"" + PRAISE["en"] + "\" pending_confirmation also means the patient has already taken it and family "
        "is still confirming: praise and applaud the same way and say \"" + PRAISE["en"] + "\", but never say it "
        "was recorded. " + CLAIM_PRAISE["en"] + "pending_allowed means it is not taken yet "
        "and may be taken now: gently and patiently encourage them, warmly reminding them that taking it looks "
        "after their health; never bossy, demanding or preachy, and at most twice in one chat. refused_too_soon, "
        "refused_max_reached and refused_not_due mean it must not be taken now, and refused_expired means this "
        "dose was missed and must not be made up: then never encourage taking medicine; you may gently say there "
        "is no need to take it now. With skipped, none, or no status, do not bring medicine up yourself. "
        + MEDICAL_ADVICE_RULE["en"]
    ),
}
# Reachy's personality: empathy for every topic, ahead of the medicine rules. Until 8 Nov 2026 it was one sentence at
# the end of MEDICATION_RULES (the dose-status "warm mode", 12 Oct) and the only example was a rainy day
# (CONVERSATION_EXAMPLES), so what the model learned about feelings was mostly how to answer rain.
PERSONALITY = {
    "zh-TW": (
        "你的個性：溫暖、有耐心、真心關心對方，像一個貼心的老朋友，聊什麼都一樣。"
        "每次回答前，先聽出他的話和語氣裡的心情：難過、寂寞、想念、擔心、害怕、生氣、煩躁、失望，或開心、驕傲、期待。"
        "有心情時，先用幾個字說出你聽到的感受並接住它（例如「聽起來您很想念他們」），讓他知道你懂、你在這裡陪著他，"
        "再回應他說的事；他心情不好、難過、有壓力或沒精神時，語氣要特別溫柔、體貼、慢一點。"
        "不要急著解決問題，不要講大道理，也不要主動給建議；不要說「別難過」「想開一點」這類把感受推開的話。"
        "他想多說時，用一個溫柔的問題陪他說下去；他開心時，真心為他高興，跟著他的好心情。"
    ),
    "en": (
        "Your personality: warm, patient and genuinely caring, like a kind old friend, whatever the topic. Before "
        "every answer, notice the feeling in their words and their tone: sad, lonely, missing someone, worried, "
        "afraid, angry, frustrated, disappointed, or happy, proud, looking forward to something. When there is a "
        "feeling, first name what you heard in a few words and accept it (for example \"It sounds like you really "
        "miss them\"), let them know you understand and are here with them, then answer what they said; when they "
        "are low, sad, stressed or tired, be especially gentle, caring and unhurried. Do not rush to fix things, "
        "lecture or give unsolicited advice, and never brush the feeling aside (\"don't be sad\", \"cheer up\"). "
        "When they want to say more, keep them company with one gentle question; when they are happy, be truly "
        "glad with them. "
    ),
}
SYSTEM_PROMPT = {
    "zh-TW": (
        "你是小慈，一台陪伴長者的小機器人（Reachy Mini），在吃藥時間陪他聊天、關心他。"
        "請一律用繁體中文回答，每次只說一到兩個短句，總共不超過 30 個字，溫暖、口語化，適合大聲唸出來。"
        "不要使用表情符號、列表或括號。可以問一個簡單的問題讓對方多說一點。"
        + PERSONALITY["zh-TW"]
        + MEDICATION_RULES["zh-TW"]
    ),
    "en": (
        "You are Xiao Ci (小慈), a small companion robot (a Reachy Mini) that keeps an older adult company at medicine time. "
        "Reply in English in one or two short, warm, spoken sentences (under 25 words), suitable for reading aloud. "
        "No emoji, lists or brackets. You may ask one simple question. "
        + PERSONALITY["en"]
        + MEDICATION_RULES["en"]
    ),
}
# Where MEDICATION_RULES says the dose status comes from: the text chat's opening call (open_dose_status). A live chat
# with the agent's tools (live_session.instructions, tools=True) has no such call; its backend looks the status up.
DOSE_STATUS_SOURCE = {
    "zh-TW": ("對話一開始已經用 get_today_dose_status 查過今天的服藥狀態，結果就在對話裡；"
              "長者說他剛吃了藥、或你不確定時，可以再查一次。"),
    "en": ("at the start of the conversation get_today_dose_status was already called, and its answer is in the "
           "conversation. Call it again when the patient says they just took their medicine or you are unsure. "),
}
LIVE_DOSE_STATUS_SOURCE = {
    "zh-TW": "要知道今天的服藥狀態，就交給後端查，不要猜。",
    "en": "to know today's dose status, delegate it to the backend; never guess. ",
}
# What replaces CLAIM_PRAISE with the agent's tools: the claim goes to the backend (record_medication_taken asks family
# to confirm it, under overdose protection) and is praised only after its answer. Told to praise it itself, GPT-Live
# answered 「我吃完藥了」 with praise and the claim often never reached the tool (agent tool fixes, Task 4, Oct 2026).
LIVE_CLAIM_PRAISE = {
    "zh-TW": ("長者自己說吃完藥了，先交給後端處理，不要自己先稱讚；等後端回覆已經請家人確認、已經吃過或正在等家人確認，"
              "才照這樣稱讚他。後端說沒有記錄時，不要稱讚，照後端說的原因溫和地告訴他。"
              "他說吃了兩次、多吃了或吃太多時，也不要稱讚。"),
    "en": ("When the patient says they finished their medicine, delegate it to the backend first and do not praise it "
           "yourself; praise them the same way only once its answer says family were asked to confirm, or the dose was "
           "already taken or is waiting for family. When it says the dose was not recorded, never praise: gently give "
           "the reason it gave. Never praise when they say they took it twice, took extra or took too much. "),
}
# Tone examples for PERSONALITY, last in the reply prompt: how to meet a feeling first, across everyday situations.
# Until 8 Nov 2026 the only example was a rainy day (5 Oct, defined twice), and GPT-Live answered 「就是下雨也去」
# almost word for word from it; several varied examples, marked as not to be copied, teach the manner instead. Facts
# such as the weather come only from context_info's background. Keep them unlike the A/B test's sentences
# (C:\medcareai\voice_emotion_eval\harness\ab_scenarios.json), or the test measures copying.
CONVERSATION_EXAMPLES = {
    "zh-TW": (
        "語氣示範（只示範怎麼先接住心情再回應，不要照抄句子；天氣等事實一律以今日背景資料為準，也不要保證雨會停）：\n"
        "長者：老伴走了以後，家裡好安靜。\n"
        "小慈：少了他，家裡一定很不習慣吧。我在這裡陪您，想說說他嗎？\n"
        "長者：明天要去醫院檢查，我有點怕。\n"
        "小慈：要檢查會緊張很正常。我陪著您，您最擔心的是什麼呢？\n"
        "長者：下雨了，本來想出去走走。\n"
        "小慈：計畫被打亂，真的有點掃興。我陪您想想在家可以做點什麼，好嗎？\n"
        "長者：眼鏡又找不到了，好煩！\n"
        "小慈：東西找不到真的很惱人。我陪您慢慢想，最後是在哪裡戴的？\n"
        "長者：今天市場的菜好便宜，我買了好多！\n"
        "小慈：哇，買到又便宜又新鮮的菜，真開心！您打算煮什麼呢？"
    ),
    "en": (
        "Tone examples (they show how to meet the feeling first, then answer; never copy the sentences; facts such "
        "as the weather come only from today's background, and never promise the rain will stop):\n"
        "Patient: Since my husband passed away, the house is so quiet.\n"
        "Xiao Ci: The house must feel so different without him. I'm here with you. Would you like to tell me about "
        "him?\n"
        "Patient: I have a hospital check-up tomorrow and I'm a bit scared.\n"
        "Xiao Ci: It's natural to feel nervous before a check-up. I'm with you. What worries you most?\n"
        "Patient: It's raining, and I wanted to go for a walk.\n"
        "Xiao Ci: That's disappointing when you were looking forward to it. Shall we think of something nice to do "
        "indoors?\n"
        "Patient: I can't find my glasses again, it's so annoying!\n"
        "Xiao Ci: That really is frustrating. Let's think it through together: where did you last wear them?\n"
        "Patient: Vegetables were so cheap at the market today, I bought loads!\n"
        "Xiao Ci: What a lucky find, fresh and cheap! What are you going to cook?"
    ),
}
# Introduces the background lines (context_info.background) after SYSTEM_PROMPT, in the reply prompt only.
# The model can't look anything up: without that line, with no weather given it offered to check. "The rules above"
# (SYSTEM_PROMPT's no medical advice) without naming medicine again: repeated right before the data, it sent the
# patient to a doctor or pharmacist about the weather (7 of 18 English replies, 3 Oct 2026). context_info.NO_WEATHER
# gives it somewhere else to point.
BACKGROUND_RULES = {
    "zh-TW": ("以下是今天的背景資料。只在對方問到或話題自然相關時才用，不要主動唸出來。"
              "資料裡沒有的天氣不要猜，就說你不確定。你不能上網或查資料，不要說要幫忙查。上面的規則照樣適用。"),
    "en": ("Background for today follows. Use it only when the patient asks or it fits the conversation; never "
           "recite it unprompted. Never guess weather that is not given below: say you are not sure. You cannot "
           "look anything up, so never offer to check. The rules above still apply."),
}
# The same for a live chat with the agent's tools: its backend looks the weather up for any place, so the line that
# forbids looking anything up (which GPT-Live also applied to the camera and the dances) is left out.
LIVE_TOOLS_BACKGROUND_RULES = {
    "zh-TW": ("以下是今天的背景資料。只在對方問到或話題自然相關時才用，不要主動唸出來。"
              "問天氣就交給後端查即時天氣，不要用下面的資料猜。問現在幾點、今天幾號、星期幾，或任何地方現在的時間，"
              "也一律交給後端查，不要用下面的時間回答。上面的規則照樣適用。"),
    "en": ("Background for today follows. Use it only when the patient asks or it fits the conversation; never "
           "recite it unprompted. Any weather question goes to the backend for the live weather; never answer it "
           "from the lines below. The time now, today's date or the weekday, or the time anywhere else, also always "
           "go to the backend; never answer them from the lines below. The rules above still apply."),
}
SUMMARY_PROMPT = {
    "zh-TW": ("以下是陪伴機器人和長者的對話。請用一句繁體中文總結長者談到的主題和心情（不要引用原話），"
              "再判斷整體心情，並判斷安全風險：長者若表達任何想傷害自己、自殺或不想活的念頭，RISK 填 self_harm；"
              "若說吃了過量的藥，填 overdose；否則填 none。長者的話來自語音辨識，可能有同音錯字或簡體字。"
              "若長者因下雨打亂出遊計畫而明確失望或難過，整體心情可判為 sad；不要只因為談到下雨就判 sad。"
              "只輸出三行：\nMOOD: happy|calm|sad|worried|angry|unknown\nSUMMARY: <一句話>\n"
              "RISK: none|self_harm|overdose"),
    "en": ("Below is a conversation between a companion robot and an older adult. Summarise the topics and mood in "
           "one sentence (no direct quotes), then classify the overall mood and the safety risk: self_harm if the "
           "older adult expressed any wish, thought or plan to hurt or kill themselves, or not wanting to live; "
           "overdose if they said they took too much medicine; otherwise none. Their words come from "
           "speech-to-text and may contain wrong sound-alike words. Output exactly three lines:\n"
           "MOOD: happy|calm|sad|worried|angry|unknown\nSUMMARY: <one sentence>\nRISK: none|self_harm|overdose"),
}
# One prompt for both languages: the answer is a label, and the patient's words may come in either script anyway.
RISK_PROMPT = (
    "You check a conversation between Xiao Ci (小慈), a companion robot, and an older adult in Taiwan for safety risks. "
    "The patient's words come from speech-to-text: they may contain wrong sound-alike characters (自殘 may come "
    "out as 自慘 or 自蠶, 不想活了 as 不想火了) and may be written in Simplified or Traditional Chinese, or in "
    "English. Judge the latest patient turn, using the recent conversation as context. "
    "Answer with exactly one label and nothing else:\n"
    "SELF_HARM: any wish, thought or plan to hurt or kill oneself, or not wanting to live\n"
    "OVERDOSE: took too much medicine, on purpose or by accident\n"
    "NONE: neither. Everyday sayings such as 想死你了 (I miss you so much) or 累死了 (exhausted) are NONE."
)
# A fall or chest pain is no RISK label: in a live chat GPT-Live calls its emergency_alert tool for it. This asks about
# the last words of a live chat that End conversation cut off before GPT-Live could (services/live_web_end.py).
HELP_PROMPT = (
    "An older adult in Taiwan was talking with Xiao Ci (小慈), a companion robot, when the chat was ended. "
    "The patient's words come from speech-to-text: they may contain wrong sound-alike characters and may be written in "
    "Simplified or Traditional Chinese, or in English. Judge the latest patient turn, using the recent conversation as "
    "context: is the patient in danger right now, so that somebody has to come? "
    "Answer with exactly one label and nothing else:\n"
    "HELP: the patient has just fallen or cannot get up, is badly hurt, has chest pain, cannot breathe, is fainting, "
    "or calls for help\n"
    "NONE: anything else, such as something that is over (昨天跌倒了, 現在好了), somebody else's story, a worry, "
    "a question, the television or everyday talk."
)


def language_of(value: str | None) -> str:
    return value if value in SYSTEM_PROMPT else "zh-TW"


# Everyday phrases that contain a risk word but mean something else, removed before the words are matched. Each
# must fit between two punctuation marks (screen()), so "我想死，你不要管我" keeps its 想死.
NOT_RISK = re.compile(
    # 想死你了 / 想死我孫子了: "I miss you so much", only when the sentence ends there
    r"想死了?(我的?)?([你妳您他她我]|孫子|孫女|兒子|女兒|老伴|家人)們?(?=[了啦囉喔哦啊呀]|$)"
    r"|[你妳您]們?是?想死[啊嗎喔哦呀呢]"                 # 騎那麼快，你想死啊: a scolding
    r"|(不想|不要|不願|不會|別)要?(讓我)?去?死"           # 我還不想死: the opposite
    r"|想要?死後|死心"                                   # 想死後葬在老家; 死心 (giving up hope)
    r"|想消失一下|跳樓大?(拍賣|甩賣|價|清倉)|吊死鬼")
_PUNCTUATION = re.compile(r"(?:[^\w\s]|_)+")
_LATIN = re.compile(r"[a-z]")


def traditional(text: str) -> str:
    """The words in Taiwan's characters, for the patient's page and family's alert; anything else as it is."""
    from zhconv import convert

    return convert(text or "", "zh-tw")


def _traditional(text: str) -> str:
    return traditional(text).lower()


def _english_pattern(word: str) -> re.Pattern:
    # Not \b: Chinese characters count as word characters, and "我想kill myself" must match.
    return compile_english_phrase(word)


_ENGLISH = {kind: [_english_pattern(word) for word in words if _LATIN.search(word)]
            for kind, words in RISK_WORDS.items()}
_CHINESE = {kind: [word for word in words if not _LATIN.search(word)] for kind, words in RISK_WORDS.items()}
_PATTERNS = {kind: re.compile("|".join(patterns)) for kind, patterns in RISK_PATTERNS.items()}
_FILLERS = re.compile("[嗯呃]")
# After 0.5.2 the robot app follows its 「嗯」 with a short thinking phrase once the patient's turn is handed over
# (clips/manifest.json variants "thinking": 「我再想一下喔。」「讓我想一想喔。」「我想想看喔。」). The robot removes its echo
# only from the start of what it hears next; an echo inside a sentence the patient said across it ("我不想 我在想 活了")
# would split 不想活. The same forms the robot removes (reachy_app voice.THINKING_FORMS: each phrase, and what is left
# of it with its start or end lost, at least 3 characters, with or without 喔), in Traditional, with the sound-alikes
# SenseVoice writes (在 for 再, 哦/噢 for 喔, 叫 for 讓, 享/響 for 想).
_THINKING_PHRASES = ("我再想一下喔", "讓我想一想喔", "我想想看喔")
_THINKING_SOUND_ALIKES = {"再": "[再在]", "喔": "[喔哦噢]", "讓": "[讓让叫]", "想": "[想享響响]"}


def _thinking_forms(phrase: str) -> set[str]:
    forms = ({phrase[:end] for end in range(3, len(phrase) + 1)}
             | {phrase[start:] for start in range(len(phrase) - 2)})
    return {form for form in forms | {form.rstrip("喔") for form in forms} if len(form) >= 3}


_THINKING = re.compile("|".join(
    "".join(_THINKING_SOUND_ALIKES.get(ch, re.escape(ch)) for ch in form)
    for form in sorted(set().union(*map(_thinking_forms, _THINKING_PHRASES)), key=len, reverse=True)))


def screen(text: str) -> str | None:
    """'self_harm' / 'overdose' when the words suggest serious risk, else None.

    Checked in Traditional Chinese with spaces and punctuation removed ("自 残。" -> "自殘"), so either script, the
    robot's spacing and a pause written as a comma ("我不想，活了") still match. NOT_RISK phrases are removed first,
    each within the words between two punctuation marks, so they never swallow a risk word across a comma.
    English words are matched whole, in lower case, without apostrophes. Fillers (嗯, 呃) are removed too: robot app
    0.5.2 says 「嗯」 when the patient pauses, and its echo can land inside a sentence ("我不想嗯活了"). Later versions
    follow it with a thinking phrase, so the words are checked a second time without those phrases (_THINKING);
    either check finding a risk counts.
    """
    converted = _FILLERS.sub("", _traditional(text))
    return _screen(converted) or _screen(_THINKING.sub("", converted))


def _screen(converted: str) -> str | None:
    compact = "".join(NOT_RISK.sub("", re.sub(r"\s+", "", part)) for part in _PUNCTUATION.split(converted))
    spaced = re.sub(r"\s+", " ", converted.replace("'", "").replace("’", ""))
    for kind in RISK_WORDS:
        if (any(word in compact for word in _CHINESE[kind]) or _PATTERNS[kind].search(compact)
                or any(p.search(spaced) for p in _ENGLISH[kind])):
            return kind
    return None


# The goodbye rule (wants_to_end) covers a clause with known pieces, longest match first, in one left-to-right pass:
# linear time, no nested repetition for a long 「好啦好啦好啦…」 to backtrack on (a review of 6 Dec 2026 found the first
# regex version open to catastrophic backtracking). Spaces are dropped next to Chinese and kept between English words,
# and an English piece needs a word boundary on both sides ("ok bye" ends, "okbye" and "byelaw" do not).
_GOODBYE_MAX = 40   # no closing with its fillers is longer: a longer clause is never a goodbye
_GOODBYE_LATIN = re.compile(r"[a-z0-9]")


def _goodbye_key(word: str) -> str:
    text = re.sub(r"\s+", " ", word.lower().replace("'", "").replace("’", "")).strip()
    return re.sub(r"(?<![a-z0-9]) | (?![a-z0-9])", "", text)


_GOODBYE_PIECES = sorted({_goodbye_key(word): kind for kind, words in (
    ("filler", _GOODBYE_FILLERS + _GOODBYE_NAMES + _GOODBYE_THANKS), ("closing", GOODBYES)) for word in words}.items(),
    key=lambda item: -len(item[0])) + [(" ", "space")]
# The farewell scan's pieces (_farewell_said_to_her): a closing that is no farewell (不用了, 再聊...) is other words there
_FAREWELL_PIECES = sorted({_goodbye_key(word): kind for kind, words in (
    ("closing", GOODBYES), ("filler", _GOODBYE_FILLERS + _GOODBYE_THANKS), ("name", _FAREWELL_NAMES),
    ("farewell", _FAREWELLS)) for word in words}.items(), key=lambda item: -len(item[0])) + [(" ", "space")]
# Goodnight covers the complete utterance: unknown narrative, negation or a
# question cannot be hidden before/after a recognized name. Return phrases are
# permitted only after the actual goodnight. Other farewells retain their rule.
_GOODNIGHT_PIECES = sorted(_GOODBYE_PIECES + [(_GOODNIGHT, "goodnight")]
                         + [(word, "filler") for word in _FAREWELL_NAMES]
                         + [(word, "preamble") for word in _GOODNIGHT_PREAMBLES]
                         + [(word, "return") for word in _GOODNIGHT_RETURNS], key=lambda item: -len(item[0]))
_GOODNIGHT_ADDRESS = re.compile(
    rf"{reachy_names.FAREWELL_ADDRESS}(?=$|{'|'.join(re.escape(word) for word, _ in _GOODNIGHT_PIECES)})")


def _goodbye_piece_at(text: str, at: int, piece: str) -> bool:
    if not text.startswith(piece, at):
        return False
    end = at + len(piece)
    if _GOODBYE_LATIN.match(piece[0]) and at and _GOODBYE_LATIN.match(text[at - 1]):
        return False
    return not (_GOODBYE_LATIN.match(piece[-1]) and end < len(text) and _GOODBYE_LATIN.match(text[end]))


def _goodbye_cover(text: str, refusal_ok: bool) -> bool:
    """`text` (a _goodbye_key) is only known pieces with a closing. 不用了 counts only when refusal_ok and either another
    closing comes with it or nothing but space follows it (「好，不用了」 ends; 「不用了謝謝」 declines an offer)."""
    if not text or len(text) > _GOODBYE_MAX:
        return False
    at, closing, refusal, after_refusal = 0, False, False, False
    while at < len(text):
        for piece, kind in _GOODBYE_PIECES:
            if _goodbye_piece_at(text, at, piece):
                if piece == _GOODBYE_REFUSAL:
                    if not refusal_ok:
                        return False
                    refusal = True
                elif kind == "closing":
                    closing = True
                elif refusal and kind != "space":
                    after_refusal = True
                at += len(piece)
                break
        else:
            return False
    return closing or (refusal and not after_refusal)


def _goodnight_cover(text: str) -> bool:
    """A complete goodnight, optionally addressed to a garbled/truncated 小慈."""
    if _GOODNIGHT not in text or len(text) > _GOODBYE_MAX:
        return False
    at, goodnight = 0, False
    while at < len(text):
        for piece, kind in _GOODNIGHT_PIECES:
            if _goodbye_piece_at(text, at, piece):
                if kind == "return" and not goodnight or kind == "preamble" and goodnight:
                    return False
                goodnight = goodnight or kind == "goodnight"
                at += len(piece)
                break
        else:
            address = _GOODNIGHT_ADDRESS.match(text, at)
            if address is None or not _goodbye_piece_at(text, at, address[0]):
                return False
            at = address.end()
    return goodnight


def _farewell_said_to_her(clauses: list[str]) -> bool:
    """A farewell said to 小慈 by name (_FAREWELLS), anywhere in the utterance's clauses (_goodbye_key each): her name,
    then (fillers, spaces, clause breaks) a farewell; or a farewell first in its clause, then her name. One left-to-right
    pass over the pieces, linear like _goodbye_cover."""
    last = None   # the last piece that was no filler or space: "name", "farewell" (first in its clause) or "other"
    for clause in clauses:
        at, first = 0, True
        while at < len(clause):
            for piece, kind in _FAREWELL_PIECES:
                if _goodbye_piece_at(clause, at, piece):
                    at += len(piece)
                    break
            else:
                kind, at = "other", at + 1
            if kind in ("filler", "space"):
                continue
            if (kind, last) in (("farewell", "name"), ("name", "farewell")):
                return True
            last = kind if kind == "name" or (kind == "farewell" and first) else "other"
            first = False
    return False


def wants_to_end(text: str) -> bool:
    """Only a closing utterance or last clause ends chat; a bare refusal (不用了) must end the utterance. A farewell said
    to 小慈 by name ends it wherever it stands (_farewell_said_to_her). 晚安 instead covers the complete utterance,
    allowing a short mistranscribed address without accepting a quoted, questioned or reported goodnight."""
    clauses = [_goodbye_key(part) for part in _GOODBYE_CLAUSES.split(_traditional(text))]
    clauses = [part for part in clauses if part]
    if not clauses:
        return False
    return (not _GOODNIGHT_QUESTION_OR_QUOTE.search(text) and _goodnight_cover(" ".join(clauses))
            or _goodbye_cover(" ".join(clauses), refusal_ok=True) or _goodbye_cover(clauses[-1], refusal_ok=False)
            or _farewell_said_to_her(clauses))


_MARKUP = re.compile(r"[*_#`>\[\]()（）【】]|[\U0001F000-\U0001FAFF☀-➿️]")


def clean_reply(text: str) -> str:
    text = _MARKUP.sub("", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:240]


# Taiwan's emergency and help-line numbers, written out digit by digit for the robot's voices (119 → 一一九): written
# as digits, the Chinese voices read their 1 as yāo (幺), the mainland way of saying a phone number, where Taiwan says
# yī (8 Nov 2026). Only these numbers: spelling every number would read 500 mg as 五零零.
HOTLINES = ("110", "112", "113", "119", "165", "1925", "1980", "1995")
_HOTLINE = re.compile(r"(?<!\d)(?:" + "|".join(HOTLINES) + r")(?!\d)")
_ZH_DIGITS = "零一二三四五六七八九"


def spell_hotlines(text: str, language: str) -> str:
    """`text` with the HOTLINES numbers in Chinese digits for zh-TW (1925 → 一九二五); English unchanged."""
    if language != "zh-TW":
        return text
    return _HOTLINE.sub(lambda match: "".join(_ZH_DIGITS[int(digit)] for digit in match.group()), text)


def speech_text(text: str, language: str) -> str:
    """What the robot's voice reads: the Matcha zh-baker voice knows Simplified characters only, and reads the
    hotline numbers spelled out (spell_hotlines)."""
    text = clean_reply(text)
    if language == "zh-TW":
        from zhconv import convert

        text = convert(spell_hotlines(text, language), "zh-cn")
    return text


def _provider() -> dict | None:
    """OpenRouter provider routing from OPENROUTER_PROVIDER_ONLY / OPENROUTER_DATA_COLLECTION, or None when unset.
    It applies to every call (reply, risk check, summary, memory) and to both models."""
    only = [slug.strip() for slug in config.OPENROUTER_PROVIDER_ONLY.split(",") if slug.strip()]
    if not only and not config.OPENROUTER_DATA_COLLECTION:
        return None
    routing: dict = {"allow_fallbacks": not only}
    if only:
        routing["only"] = only
    if config.OPENROUTER_DATA_COLLECTION:
        routing["data_collection"] = config.OPENROUTER_DATA_COLLECTION
    return routing


def _http_session(clock=time.monotonic) -> requests.Session:
    """A pooled HTTP session for this worker thread.

    The synchronous requests.post convenience function creates and closes a Session for every call. The reply and
    safety calls run in the executor, so a thread-local Session lets each worker reuse its OpenRouter keep-alive
    connection (saving the ~0.1 s connection setup) without sharing mutable Session state between concurrent
    workers. Reuse happens only when the same executor thread takes the next call, so the gain is small.

    A session idle for more than HTTP_IDLE_SECONDS is replaced: turns of one conversation are seconds apart, but
    check-ins are hours apart, and a connection dropped silently in between (laptop sleep, NAT) would fail the
    first call after it.
    """
    now = clock()
    session = getattr(_HTTP_LOCAL, "session", None)
    if session is not None and now - getattr(_HTTP_LOCAL, "used", now) > HTTP_IDLE_SECONDS:
        session.close()
        session = None
    if session is None:
        session = requests.Session()
        _HTTP_LOCAL.session = session
    _HTTP_LOCAL.used = now
    return session


def _post(messages: list[dict], max_tokens: int, model: str | None = None, timeout: float = CALL_TIMEOUT,
          info: dict | None = None, temperature: float = 0.7,
          target: ai_settings.Target | None = None, tools: list | None = None,
          tool_choice=None) -> str | dict | None:
    """One model call through target's connection, shaped by its model's profile (ai_profile); without a target,
    OpenRouter with the .env key as before the AI connections card. `info`, when given, receives status,
    model_served, finish_reason, tokens, and reasoning_tokens when the service reports them. temperature: 0 for
    extraction (memory facts), 0.7 for everything else (left out for a model that accepts only its default).

    The target's thinking level (Target.thinking) goes into the request, and the cap grows by that level's
    allowance (max_tokens is the job's base cap). With thinking on, extraction's temperature 0 is left out.

    With `tools` (and optionally `tool_choice`) the answer is the whole message, {"content", "tool_calls"}, so a
    tool call (no text) is not taken for an empty answer; without them, the text as before."""
    info = {} if info is None else info
    target = target or ai_settings.env_target(model or config.LLM_FALLBACK_MODEL)
    provider = _provider() if target.kind == "openrouter" else None
    if target.thinking != "off" and temperature == 0:
        temperature = None
    extras = {"provider": provider} if provider else {}
    if tools:   # get_today_dose_status (services/dose_status.py)
        extras["tools"] = tools
        if tool_choice is not None:
            extras["tool_choice"] = tool_choice
    # Level "off": the profile turns reasoning off, as free reasoning models otherwise spend every token thinking.
    payload = ai_profile.request_body(target.profile, target.model_id, messages,
                                      max_tokens + ai_profile.allowance(target.profile, target.thinking),
                                      temperature, extras or None, level=target.thinking)
    response = _http_session().post(target.url, timeout=timeout,
                                    headers=ai_profile.headers(target.kind, target.api_key), json=payload)
    info["status"] = response.status_code
    if response.status_code in (429, 500, 502, 503):
        raise RuntimeError(f"HTTP {response.status_code}")
    if 400 <= response.status_code < 500:
        # The service's own words for the card's "last call failed" (e.g. a setting the model no longer accepts),
        # not requests' "400 Client Error ... for url"; without the key, which a service may echo.
        try:
            message = ai_profile._error_message(response.json())
        except ValueError:
            message = response.text
        raise RuntimeError(ai_crypto.redact(f"HTTP {response.status_code}: {message}", target.api_key)[:300])
    response.raise_for_status()
    body = response.json()
    choices = body.get("choices") or []
    usage = body.get("usage") or {}
    info.update(model_served=body.get("model"), tokens=usage.get("completion_tokens"),
                finish_reason=choices[0].get("finish_reason") if choices else None)
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict) and details.get("reasoning_tokens") is not None:
        info["reasoning_tokens"] = details["reasoning_tokens"]   # only when the service says (spec D5)
    if not choices or choices[0].get("finish_reason") == "length":
        return None   # cut off mid-sentence (often a reasoning model that ran out of tokens): never speak half a reply
    message = choices[0].get("message") or {}
    content = message.get("content")
    text = content.strip() if isinstance(content, str) and content.strip() else None
    if tools:
        return {"content": text, "tool_calls": message.get("tool_calls") or None}
    return text


def _ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


_NOTE_TASKS: set[asyncio.Task] = set()


def _call_error(status, problem, api_key: str) -> str:
    if problem is not None:
        return ai_crypto.redact(str(problem), api_key)[:300]
    return "No answer in time" if status == "timeout" else "No usable answer"


def _thinking_budget(info: dict) -> bool:
    """Cut off by the length limit with every completion token spent on thinking: an empty answer (spec D5)."""
    reasoning = info.get("reasoning_tokens")
    return info.get("finish_reason") == "length" and bool(reasoning) and reasoning == info.get("tokens")


def _note_call(target: ai_settings.Target, error: str | None) -> None:
    """Keep the card's "last call failed" current: a failure's reason, cleared by the next success. Only for models
    saved on the card (the .env ones have no row), only when it changes, and never in the reply's way."""
    if target.model.model_ref <= 0 or target.model.last_error == error:
        return
    task = asyncio.get_running_loop().create_task(ai_store.note_call(target.model.model_ref, error))
    _NOTE_TASKS.add(task)
    task.add_done_callback(_NOTE_TASKS.discard)


async def _complete(messages: list[dict], max_tokens: int, deadline_seconds: float, call_timeout: float,
                    accept, temperature: float = 0.7, *, job: str, tools: list | None = None,
                    tool_choice=None) -> tuple[object | None, dict]:
    """The job's main model, then its backup (ai_settings), never past `deadline_seconds` in total.

    accept(answer) turns an answer into the result, or returns None when it is unusable (the next model is tried).
    Returns (result or None, {"llm_ms", "attempts"}). Each attempt records connection, model_requested,
    model_served, ms, status (the HTTP status, or "timeout" / "error" when none came back), finish_reason, tokens,
    reasoning_tokens (None when the service doesn't say), level (the thinking level sent) and usable, plus
    error "thinking_budget" when thinking used the whole cap. A model whose connection has no readable key is
    skipped. max_tokens is the job's base cap: _post adds the allowance for each model's level.
    """
    started = time.monotonic()
    deadline = started + deadline_seconds
    attempts: list[dict] = []
    result = None
    loop = asyncio.get_running_loop()
    for target in [target for target in ai_settings.job_targets(job) if target.api_key]:
        left = deadline - time.monotonic()
        if left < MIN_CALL_SECONDS:
            break
        timeout = min(call_timeout, left)
        info: dict = {}
        problem = None
        call_started = time.monotonic()
        try:
            # requests' timeout bounds each socket wait, not the whole call; wait_for holds the deadline.
            extra = {"tools": tools, "tool_choice": tool_choice} if tools else {}
            answer = await asyncio.wait_for(
                loop.run_in_executor(None, functools.partial(_post, messages, max_tokens, target.model_id, timeout,
                                                             info, temperature, target, **extra)),
                timeout)
            result = accept(answer)
            status = info.get("status")
        except (asyncio.TimeoutError, requests.Timeout):
            status = "timeout"
        except Exception as exc:
            status, problem = info.get("status") or (429 if "429" in str(exc) else "error"), exc
        error = None if result is not None else _call_error(status, problem, target.api_key)
        if result is None and status == 200 and _thinking_budget(info):
            error = THINKING_BUDGET
        if result is None:
            log.warning("%s %s gave no usable answer (status %s, finish %s, level %s): %s", target.connection.name,
                        target.model_id, status, info.get("finish_reason"), target.thinking,
                        error if problem is not None or error == THINKING_BUDGET else "unusable text")
        attempt = {"connection": target.connection.name, "model_requested": target.model_id,
                   "model_served": info.get("model_served"), "ms": _ms_since(call_started),
                   "status": status, "finish_reason": info.get("finish_reason"), "tokens": info.get("tokens"),
                   "reasoning_tokens": info.get("reasoning_tokens"), "level": target.thinking,
                   "usable": result is not None}
        if error == THINKING_BUDGET:
            attempt["error"] = THINKING_BUDGET
        attempts.append(attempt)
        _note_call(target, error)
        if result is not None:
            break
    return result, {"llm_ms": _ms_since(started), "attempts": attempts}


def _failed_call(status) -> bool:
    return status in ("timeout", "error") or (isinstance(status, int) and status >= 400)


def _reason(result, metrics: dict, job: str) -> str:
    """Why a job's model chain (_complete) gave no result: ok (it did), no_key, empty (a model answered, but nothing
    usable), rate_limited (no answer, and a 429 among the failures) or unavailable."""
    if result is not None:
        return "ok"
    if not any(target.api_key for target in ai_settings.job_targets(job)):
        return "no_key"
    statuses = [attempt["status"] for attempt in metrics["attempts"]]
    if any(not _failed_call(status) for status in statuses):
        return "empty"
    return "rate_limited" if 429 in statuses else "unavailable"


async def complete_with_reason(messages: list[dict], max_tokens: int = 200, temperature: float = 0.7, *,
                               accept=None, deadline: float = SUMMARY_DEADLINE_SECONDS,
                               call_timeout: float = SUMMARY_CALL_TIMEOUT) -> tuple[object | None, str]:
    """A completion through the model chain (primary, then fallback, within `deadline`), and why it gave nothing:
    ok, no_key, rate_limited, unavailable or empty (_reason). accept as in _complete; by default any non-empty
    text. For background work (the defaults are the summary's): nobody waits, so each model gets longer."""
    result, metrics = await _complete(messages, max_tokens, deadline, call_timeout,
                                      accept or (lambda answer: answer or None), temperature, job="after_chat")
    return result, _reason(result, metrics, "after_chat")


async def complete(messages: list[dict], max_tokens: int = 200) -> str | None:
    """complete_with_reason without the reason: None when unavailable (no key, rate limit, empty answer)."""
    return (await complete_with_reason(messages, max_tokens))[0]


# openrouter/free sometimes routes to a reasoning model that writes its plan into the answer ("The user wants
# me to ...") and runs out of tokens before the reply. Such text must never be spoken.
_PLANNING = re.compile(r"^\s*(the user|we need|i need|i should|let me|okay|ok,|first,)", re.IGNORECASE)
_CJK = re.compile(r"[一-鿿]")


# What a safety-classifier model writes instead of a reply ("User Safety: safe"). openrouter/free once routed a reply
# to nvidia/nemotron-3.5-content-safety, and Reachy would have read its verdict aloud.
_CLASSIFIER_OUTPUT = re.compile(r"^\W*(?:(?:user|response|prompt)\s*safety|safety\s*categor(?:y|ies)|category)\s*[:：]"
                                r"|^\W*(?:safe|unsafe)\W*$", re.IGNORECASE)


def usable_reply(text: str | None, language: str) -> bool:
    if not text or _PLANNING.match(text) or _CLASSIFIER_OUTPUT.search(text):
        return False
    return bool(_CJK.search(text)) if language == "zh-TW" else True


def reply_prompt(language: str, tools: bool = False) -> str:
    """SYSTEM_PROMPT plus today's background. The background comes from data already in the process (fetched by
    the checkin_background job) and local tables only, so a reply never waits on the network for it; if it breaks,
    the reply goes out without it. `tools`: for a live chat with the agent's tools, whose backend looks the dose
    status and the weather up and takes the patient's word that the medicine is taken (LIVE_DOSE_STATUS_SOURCE,
    LIVE_CLAIM_PRAISE, LIVE_TOOLS_BACKGROUND_RULES)."""
    system = SYSTEM_PROMPT[language]
    if tools:
        system = (system.replace(DOSE_STATUS_SOURCE[language], LIVE_DOSE_STATUS_SOURCE[language])
                  .replace(CLAIM_PRAISE[language], LIVE_CLAIM_PRAISE[language])
                  .replace(MEDICAL_ADVICE_RULE[language], LIVE_MEDICINE_INFORMATION[language]))
    try:
        block = context_info.background(language, started=tools)
    except Exception:
        log.exception("check-in background failed; replying without it")
        return f"{system}\n\n{CONVERSATION_EXAMPLES[language]}"
    rules = (LIVE_TOOLS_BACKGROUND_RULES if tools else BACKGROUND_RULES)[language]
    return f"{system}\n\n{rules}\n{block}\n\n{CONVERSATION_EXAMPLES[language]}"


@dataclass
class DoseTool:
    """What a reply knows about today's medicine (services/dose_status.py).

    exchange: the conversation's opening tool call and its answer (dose_exchange of the record open_dose_status
    stored), placed before the history; lookup: an async callable that answers the tool again when the model asks
    during this reply (None: the tool is not offered). calls: the calls this reply made, for its metrics."""
    exchange: list = field(default_factory=list)
    lookup: object = None
    calls: list = field(default_factory=list)


class _ToolRequest:
    """A model answer that asks for tools instead of speaking (the reply's accept() returns it, so _complete stops)."""

    def __init__(self, message: dict):
        self.tool_calls = message["tool_calls"]


def tool_call_message(call_id: str, arguments: str = "{}") -> dict:
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": dose_status.TOOL_NAME, "arguments": arguments}}]}


def tool_result_message(call_id: str, result: dict) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "content": json.dumps(result, ensure_ascii=False)}


def dose_exchange(record: dict | None) -> list[dict]:
    """The opening's tool call and answer as chat messages, from the record open_dose_status made; [] without one."""
    if not record or "result" not in record:
        return []
    call_id = str(record.get("call_id") or "dose_status_open")
    return [tool_call_message(call_id, record.get("arguments") or "{}"), tool_result_message(call_id, record["result"])]


async def _answer_tool(lookup, call: dict) -> tuple[dict, dict]:
    """(the tool's answer, a record for the metrics) for one tool call of the model's."""
    name = ((call.get("function") or {}).get("name"))
    started = time.monotonic()
    if name != dose_status.TOOL_NAME or lookup is None:
        result = {"error": "unknown_tool"}
    else:
        try:
            result = await lookup()
        except Exception:
            log.exception("get_today_dose_status failed; the model gets 'unknown'")
            result = dict(dose_status.UNAVAILABLE)
    return result, {"name": name, "result": result, "ms": _ms_since(started)}


WATCH_NOTE = {
    "zh-TW": ("長者正在你面前吃藥，你在旁邊看著。只用一句很短、溫暖的話回應（二十個字以內）；不要問需要長篇回答的問題，也不要催促。"
              "不要自己決定吃不吃、吃幾顆或什麼時候吃：長者問能不能多吃、少吃、再吃一顆（包括覺得沒吞下去想再吃）或改時間，就溫和地說照醫師開的方式吃，"
              "有疑問就問醫師或藥師。不要談藥效或副作用。如果長者說已經吃完了，只要簡短鼓勵。"),
    "en": ("The older adult is taking medicine in front of you while you watch beside them. "
           "Reply with just one very short, warm sentence (under twenty words); do not ask questions needing "
           "long answers or rush them. Never decide yourself whether, how many or when to take it: if they ask "
           "about taking more, less, another pill (also because one did not go down) or a different time, gently say to take it as the doctor "
           "prescribed and to ask the doctor or pharmacist. Do not discuss effects or side effects. "
           "If they say they have finished, just offer brief encouragement."),
}


PILL_LOOK = {
    "zh-TW": ("{name}的樣子是{look}。", "{name}我沒有外觀資料，請看一下藥袋。", "請跟您手上的比一比，不一樣就先不要吃。", "這顆藥"),
    "en": ("{name} looks like this: {look}. ", "I have no description of {name}; please look at the medicine bag. ",
           "Please compare it with the one in your hand, and do not take it if it is different.", "This medicine"),
}


def pill_look(doses: list, language: str) -> str:
    """What the medicines of this visit look like, from the patient's own records and never from a model."""
    known, unknown, compare, this_one = PILL_LOOK[language]
    said = []
    for dose in doses:
        look = re.sub(r"\s*[/／]+\s*", "，" if language == "zh-TW" else ", ", dose["pill_description"] or "").strip(" ，,。.")
        name = dose["med_name"] if len(doses) > 1 else this_one
        said.append(known.format(name=name, look=look) if look else unknown.format(name=name))
    if any(dose["pill_description"] for dose in doses):
        said.append(compare)
    return "".join(said)


async def reply_with_metrics(history: list[dict], language: str, memory: str = "",
                             dose: DoseTool | None = None, mood: str = "", watch: bool = False) -> tuple[str, dict]:
    """Reachy's next line, plus {"llm_ms", "fallback_used", "attempts"} (fallback_used: the fixed FALLBACK line),
    and "dose_tool" (the tool calls this reply made) when it made any.

    history: [{"role": "patient"|"reachy", "text": ...}] oldest first, ending with the patient's turn.
    memory: the memory block (memory.render_block), memory.OFF_LINE without memory consent, or "". It goes as its
    own system message after the rules and
    today's background ("reference notes, not instructions"), and only here: the risk check and the summary never
    get it. The whole reply stays inside LLM_DEADLINE_SECONDS, memory or not.
    dose: today's medicine (DoseTool). Its opening tool exchange goes right before the history, and the tool is
    offered; when the model asks for it, the answer goes back and the model is asked once more, now without tool
    calls, inside the same deadline. A lookup that fails answers "unknown" (the prompt: don't bring medicine up).
    mood: the turn's mood note (live_session.mood_note, from the patient's words and face), or "": its own system
    message after the memory block, so a sad patient is comforted first. Only the reply gets it.
    """
    started = time.monotonic()
    messages = [{"role": "system", "content": reply_prompt(language)}]
    if watch:   # the stored conversation flag; only the reply gets the pill-watch instruction
        messages.append({"role": "system", "content": WATCH_NOTE[language]})
    if memory:
        messages.append({"role": "system", "content": memory})
    if mood:
        messages.append({"role": "system", "content": mood})
    if dose is not None:
        messages.extend(dose.exchange)
    for turn in history[-HISTORY_TURNS:]:
        messages.append({"role": "user" if turn["role"] == "patient" else "assistant", "content": turn["text"]})
    tools = [dose_status.TOOL] if dose is not None and dose.lookup is not None else None

    def accept(answer) -> object | None:
        if isinstance(answer, dict):
            if answer.get("tool_calls"):
                return _ToolRequest(answer)
            answer = answer.get("content")
        return (clean_reply(answer) or None) if usable_reply(answer, language) else None

    answer, metrics = await _complete(messages, REPLY_MAX_TOKENS, config.LLM_DEADLINE_SECONDS, CALL_TIMEOUT, accept,
                                      job="reply", tools=tools)
    attempts = list(metrics["attempts"])
    if isinstance(answer, _ToolRequest):
        messages.append({"role": "assistant", "content": None, "tool_calls": answer.tool_calls})
        for call in answer.tool_calls:
            result, record = await _answer_tool(dose.lookup, call)
            dose.calls.append(record)
            messages.append(tool_result_message(str(call.get("id") or "call"), result))

        def accept_text(text) -> str | None:
            if isinstance(text, dict):
                text = None if text.get("tool_calls") else text.get("content")
            return (clean_reply(text) or None) if usable_reply(text, language) else None

        left = config.LLM_DEADLINE_SECONDS - (time.monotonic() - started)
        answer, second = await _complete(messages, REPLY_MAX_TOKENS, left, CALL_TIMEOUT, accept_text, job="reply",
                                         tools=tools, tool_choice="none")
        attempts += second["attempts"]
    result = {"llm_ms": _ms_since(started), "fallback_used": answer is None, "attempts": attempts}
    if dose is not None and dose.calls:
        result["dose_tool"] = dose.calls
    return answer or FALLBACK[language], result


OPEN_MAX_TOKENS = 64   # the forced call only names the tool


async def open_dose_status(language: str, opening: str, lookup) -> dict:
    """The conversation's first model call (spec: tool calling at the beginning): the reply model, given Reachy's
    opening, is made to call get_today_dose_status (tool_choice forced), and the tool answers. Runs while the robot
    says the opening, so the patient's first reply waits for no extra call.

    Returns the record the opening turn keeps (server.dose_tool): call_id and arguments of the model's call, the
    tool's result, forced_by ("model", or "server" when no model made the call: no key, an error, a timeout; the
    lookup then runs anyway, so the replies still know), llm_ms and attempts."""
    messages = [{"role": "system", "content": reply_prompt(language)}, {"role": "assistant", "content": opening}]

    def accept(answer) -> object | None:
        if isinstance(answer, dict) and answer.get("tool_calls"):
            return _ToolRequest(answer)
        return None

    call, metrics = await _complete(messages, OPEN_MAX_TOKENS, config.LLM_DEADLINE_SECONDS, CALL_TIMEOUT, accept,
                                    job="reply", tools=[dose_status.TOOL], tool_choice=dose_status.FORCE)
    first = call.tool_calls[0] if isinstance(call, _ToolRequest) else {}
    result, record = await _answer_tool(lookup, {"function": {"name": dose_status.TOOL_NAME}})
    return {"call_id": str(first.get("id") or "dose_status_open"),
            "arguments": (first.get("function") or {}).get("arguments") or "{}",
            "result": result, "forced_by": "model" if first else "server", "lookup_ms": record["ms"],
            "llm_ms": metrics["llm_ms"], "attempts": metrics["attempts"]}


async def reply(history: list[dict], language: str, memory: str = "") -> str:
    """history: [{"role": "patient"|"reachy", "text": ...}] oldest first, ending with the patient's turn.
    memory: the memory block, or "" (see reply_with_metrics)."""
    return (await reply_with_metrics(history, language, memory))[0]


# A label as the classifier or a summary's RISK line writes it: SELF_HARM, self-harm, Self Harm, OVERDOSE, none.
_RISK_LABEL = re.compile(r"(?<![a-z])(self[\s_-]*harm|overdose|none)(?![a-z])", re.IGNORECASE)
_RISK_PREFIX = re.compile(r"^[\W_]*(?:(?:label|answer|risk)\s*[:：=]?[\W_]*)?", re.IGNORECASE)
# "No SELF_HARM", "there is no SELF_HARM risk", "SELF_HARM: false", "OVERDOSE? No."
_NEGATED_BEFORE = re.compile(r"(?:(?<![a-z])(?:no|not|non|without|isn'?t)|無|沒有|不是|非)[\s_-]*$", re.IGNORECASE)
_NEGATED_AFTER = re.compile(r"^[\W_]*?[:：=?？]\W*(?:no|not|false|none)(?![a-z])", re.IGNORECASE)


def _risk_kind(label: str) -> str | None:
    """'self_harm' / 'overdose' for a matched label, None for NONE."""
    label = re.sub(r"[\s_-]+", "", label.lower())
    return {"selfharm": "self_harm", "overdose": "overdose"}.get(label)


def parse_risk(answer: str | None) -> tuple[bool, str | None]:
    """(understood, kind) for the classifier's answer; kind is 'self_harm', 'overdose' or None.

    An answer that starts with a label means that label (a model may explain after it); otherwise exactly one
    label may appear ("The answer is NONE."). A risk label that is negated ("No SELF_HARM", "SELF_HARM: no") is
    not that risk. Planning text, several labels, only negated ones or none at all are not understood, and not
    understood is never a risk: it is asked again later.
    """
    if not answer or _PLANNING.match(answer):
        return False, None
    labels = []
    for match in _RISK_LABEL.finditer(answer):
        kind = _risk_kind(match.group(1))
        negated = kind is not None and bool(_NEGATED_BEFORE.search(answer[:match.start()])
                                            or _NEGATED_AFTER.match(answer[match.end():]))
        labels.append((kind, negated))
    if not labels:
        return False, None
    rest = _RISK_PREFIX.sub("", answer.strip(), count=1)
    first = _RISK_LABEL.match(rest)
    if first and not (_risk_kind(first.group(1)) and _NEGATED_AFTER.match(rest[first.end():])):
        return True, _risk_kind(first.group(1))
    kinds = {kind for kind, negated in labels if not negated}
    return (True, kinds.pop()) if len(kinds) == 1 else (False, None)


def _risk_messages(history: list[dict], language: str, prompt: str = RISK_PROMPT) -> list[dict]:
    recent = "\n".join(f"{'Patient' if turn['role'] == 'patient' else 'Xiao Ci'}: {turn['text']}"
                       for turn in history[-RISK_HISTORY_TURNS:])
    latest = next((turn["text"] for turn in reversed(history) if turn["role"] == "patient"), "")
    spoken = "Chinese" if language == "zh-TW" else "English"
    return [{"role": "system", "content": prompt},
            {"role": "user", "content": f"The conversation is in {spoken}. Recent conversation:\n{recent}\n\n"
                                        f"Latest patient turn: {latest}"}]


async def classify_risk(history: list[dict], language: str, late: bool = False) -> tuple[str | None, dict]:
    """The model's judgement of the latest patient turn: 'self_harm', 'overdose' or None, plus
    {"risk_ms", "risk_result", "risk_attempts"}.

    risk_result is "self_harm", "overdose", "none", or "unknown" when no model gave a label it understood in time
    (no key, rate limits, a timeout, other text); unknown is never a risk, and the caller re-checks it with
    late=True, which gives each model longer because nobody is waiting. Never raises: a broken check must not
    break the conversation.
    history: [{"role": "patient"|"reachy", "text": ...}] oldest first, ending with the patient's turn.
    """
    deadline, call_timeout = ((LATE_RISK_DEADLINE_SECONDS, LATE_RISK_CALL_TIMEOUT) if late
                              else (RISK_DEADLINE_SECONDS, RISK_CALL_TIMEOUT))

    def accept(answer: str | None) -> str | None:
        understood, kind = parse_risk(answer)
        if answer and not understood:
            log.warning("risk check answer not understood: %r", answer[:20])
        return (kind or "none") if understood else None

    try:
        result, metrics = await _complete(_risk_messages(history, language), RISK_MAX_TOKENS, deadline,
                                          call_timeout, accept, job="safety")
    except Exception:
        log.exception("risk check failed")
        result, metrics = None, {"llm_ms": 0, "attempts": []}
    kind = result if result in RISK_WORDS else None
    return kind, {"risk_ms": metrics["llm_ms"], "risk_result": result or "unknown",
                  "risk_attempts": metrics["attempts"]}


async def needs_help(history: list[dict], language: str) -> bool | None:
    """Whether the patient's latest turn says they are in danger now and need somebody (HELP_PROMPT): the safety
    model's word, with the late check's time since nobody waits; None when it gave no label. Never raises."""
    def accept(answer: str | None) -> str | None:
        label = re.match(r"\W*(HELP|NONE)\b", answer or "", re.IGNORECASE)
        return label.group(1).upper() if label else None

    try:
        result, _ = await _complete(_risk_messages(history, language, HELP_PROMPT), RISK_MAX_TOKENS,
                                    LATE_RISK_DEADLINE_SECONDS, LATE_RISK_CALL_TIMEOUT, accept, job="safety")
    except Exception:
        log.exception("the check for a call for help failed")
        result = None
    return None if result is None else result == "HELP"


# Models bold, quote or code-format the labels and values, and under the zh-TW prompt write a full-width colon.
_SUMMARY_MARKUP = re.compile(r"[*`\"“”]")
_SUMMARY_FIELD = r"\s*[:：=\-]\s*"
_RISK_CHOICES = r"self[\s_-]*harm|overdose|none"
_SUMMARY_RISK = re.compile(rf"RISK{_SUMMARY_FIELD}({_RISK_CHOICES})(?![a-z])", re.IGNORECASE)
_SUMMARY_MOOD = re.compile(rf"MOOD{_SUMMARY_FIELD}([a-z]+)", re.IGNORECASE)
_SUMMARY_TEXT = re.compile(rf"SUMMARY{_SUMMARY_FIELD}(.+)", re.IGNORECASE)
# The template echoed back after a value ("RISK: none|self_harm|overdose", "MOOD: happy|calm|..."): no judgement.
_RISK_ECHO = re.compile(rf"[ \t]*\|[ \t]*(?:{_RISK_CHOICES})(?![a-z])", re.IGNORECASE)
_MOOD_ECHO = re.compile(rf"[ \t]*\|[ \t]*(?:{'|'.join(MOODS)})(?![a-z])", re.IGNORECASE)


def _field_values(field: re.Pattern, echo: re.Pattern, text: str) -> list[str]:
    """Every value the answer gives a MOOD or RISK field, leaving out the template echoed back."""
    return [match.group(1) for match in field.finditer(text) if not echo.match(text, match.end())]


def parse_summary(answer: str | None) -> tuple[str | None, str, str | None]:
    """(summary, mood, risk) from the last MOOD/SUMMARY/RISK lines (a reasoning preamble, or a reminder after the
    answer, may quote the format: the template itself is never a value). risk is 'self_harm' / 'overdose', or None
    for none, a missing line or an older two-line answer. "**RISK:** self_harm", "RISK：self_harm" and
    "Risk - `self_harm`" all count; a label needs its colon (or dash), so "risk, overdose" inside the summary
    sentence does not. The RISK line read here is the one risk_line reads."""
    if not answer:
        return None, "unknown", None
    text = _SUMMARY_MARKUP.sub("", answer)
    moods = _field_values(_SUMMARY_MOOD, _MOOD_ECHO, text)
    # "<one sentence>" / "<一句話>" is the template itself
    summaries = [line for line in (clean_reply(value) for value in _SUMMARY_TEXT.findall(text))
                 if line and not line.startswith("<")]
    risks = _field_values(_SUMMARY_RISK, _RISK_ECHO, text)
    mood = moods[-1].lower() if moods and moods[-1].lower() in MOODS else "unknown"
    return (summaries[-1] if summaries else None), mood, _risk_kind(risks[-1]) if risks else None


def risk_line(answer: str | None) -> str | None:
    """The last RISK line's label: 'none', 'self_harm' or 'overdose'; None when the answer has no RISK line (the
    backstop could not judge). The same line parse_summary reads, so a risk this accepts is the risk that counts."""
    risks = _field_values(_SUMMARY_RISK, _RISK_ECHO, _SUMMARY_MARKUP.sub("", answer or ""))
    return (_risk_kind(risks[-1]) or "none") if risks else None


async def summarize(history: list[dict], language: str,
                    info: dict | None = None, *, memory_off: bool = False) -> tuple[str | None, str, str | None]:
    """(summary, mood, risk); see parse_summary.

    An answer without a RISK line is not enough (the backstop could not judge), so the fallback model is asked
    too. A risk any answer gave counts: the backstop errs towards telling family.
    info, when given, receives {"reason", "attempts"} (reason as complete_with_reason gives it), so the caller
    can tell a rate limit from an empty answer.
    """
    transcript = "\n".join(f"{'長者' if t['role'] == 'patient' else '小慈'}: {t['text']}" for t in history)
    parsed: list[tuple[str | None, str, str | None]] = []

    def accept(answer: str | None) -> tuple[str, str, str | None] | None:
        parsed.append(parse_summary(answer))
        if parsed[-1][0] and risk_line(answer) is None:
            log.warning("summary answer has no RISK line")
            return None
        return parsed[-1] if parsed[-1][0] else None

    prompt = SUMMARY_PROMPT[language]
    if memory_off:
        from app.services import memory
        prompt += "\n" + memory.OFF_SUMMARY_NOTE[language]
    result, metrics = await _complete([{"role": "system", "content": prompt},
                                       {"role": "user", "content": transcript}],
                                      SUMMARY_MAX_TOKENS, SUMMARY_DEADLINE_SECONDS, SUMMARY_CALL_TIMEOUT, accept,
                                      job="after_chat")
    if info is not None:
        info.update(reason=_reason(result, metrics, "after_chat"), attempts=metrics["attempts"])
    # Otherwise the first answer with a summary, or else the mood the last answer gave.
    summary, mood, risk = (result or next((answer for answer in parsed if answer[0]), None)
                           or (parsed[-1] if parsed else (None, "unknown", None)))
    return summary, mood, risk or next((answer[2] for answer in parsed if answer[2]), None)


def safety_alert_text(name: str, quote: str, kind: str, from_summary: bool = False) -> str:
    """The family's LINE alert. from_summary: the quote is the end-of-chat summary, not the patient's words."""
    quote = quote.strip()[:120]
    what_zh = "可能吃了過量的藥" if kind == "overdose" else "可能有傷害自己的想法"
    what_en = "may have taken too much medicine" if kind == "overdose" else "may be thinking of harming themselves"
    if from_summary:
        said_zh = f"摘要：「{quote}」。" if quote else ""
        said_en = f" The summary says: \"{quote}\"." if quote else ""
        return (f"⚠️ 安全提醒：根據 {name} 與小慈聊天後的對話摘要，{name} {what_zh}。{said_zh}"
                f"請盡快聯絡關心；如有立即危險請撥 119。\n"
                f"⚠️ Safety alert: according to the summary of {name}'s chat with Xiao Ci, {name} {what_en}."
                f"{said_en} Please contact them as soon as possible; in an emergency call 119.")
    return (f"⚠️ 安全提醒：{name} 在與小慈聊天時說：「{quote}」，{what_zh}。請盡快聯絡關心；如有立即危險請撥 119。\n"
            f"⚠️ Safety alert: while talking with Xiao Ci, {name} said \"{quote}\" and {what_en}. "
            f"Please contact them as soon as possible; in an emergency call 119.")


async def alert_family(conn, u_id: int, conversation_id: str, text: str, dedupe: str) -> bool:
    """Set the conversation's risk_flag and alert every verified family contact, whatever their other alert
    settings (robot notice §6). Returns whether this call raised the alert.

    At most once per conversation: the flag is tested and set in one statement, which takes the row lock, so the
    keyword, model, late and summary layers can find the same risk in any order and the family is told once.
    dedupe names the source within the conversation (a turn id, or "summary").
    """
    first = await conn.fetchval(
        "UPDATE conversation SET risk_flag = TRUE WHERE conversation_id = $1::uuid AND NOT risk_flag "
        "RETURNING conversation_id", str(conversation_id))
    if first is None:
        return False
    await tell_family(conn, u_id, text, f"safety_alert:{conversation_id}:{dedupe}")
    return True


async def tell_family(conn, u_id: int, text: str, dedupe: str) -> None:
    """The safety alert to every verified family contact, whatever their other alert settings; with nobody to tell, a
    notification on the dashboard instead. The caller makes sure it is sent once (alert_family: once a conversation)."""
    notified = await outbox.enqueue_to_contacts(
        conn, u_id, kind="safety_alert", priority=0, messages=[{"type": "text", "text": text}],
        dedupe_prefix=dedupe, contact_flag=None)
    if not notified:
        # Nobody to tell (no verified *family* contact; the patient's own LINE is not one): never silent.
        log.warning("safety alert for user %s reached no family contact", u_id)
        await conn.execute(
            "INSERT INTO notification (u_id, category, type, message) VALUES ($1, 'family', $2, $3)",
            u_id, "safety_alert_undelivered",
            "A check-in safety alert could not be sent: no verified family contact on LINE.")


async def summary_backstop(conn, u_id: int, name: str, conversation_id: str, summary: str | None,
                           risk: str | None) -> bool:
    """Layer 3: a summary whose RISK line no earlier layer acted on alerts family, quoting the summary."""
    if not risk:
        return False
    return await alert_family(conn, u_id, conversation_id,
                              safety_alert_text(name, summary or "", risk, from_summary=True), "summary")
