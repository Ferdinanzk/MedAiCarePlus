"""Requests whose tool must run whatever GPT-Live decides, for the live relay's backstop (live_session.py).

GPT-Live alone decides whether to hand a request to the agent's tools, and on 14 Oct 2026 it did not always:
「你可以看到我嗎」 got 「我現在看不到你」 (0 of 3 probe sessions called the camera with the old instructions), and
「跳舞給我看」 got 「好，我來跳」 with no dance (1 of 3 with the new ones). A clear request to dance, to stop dancing or
to look must not depend on that, so the relay reads the patient's words itself, as it does for risk and body
language, and runs the tool when GPT-Live has not asked for it in time.

- `detect(text, dancing)` -> "dance", "stop_dance", "look", "time", "search", "took_medicine" or None: plain
  request forms only, in Traditional Chinese (the transcript may come in either script) or English. Talking about
  dancing or about something seen (「我年輕的時候很喜歡跳舞」, 「我昨天看到一隻狗」), a question about someone else
  (「他會跳舞嗎」) and a compliment (「你跳舞跳得很好」) are no request. 「再跳一次」 counts only after a dance.
- `stops(text, dancing, waiting, danced)`: 「不要跳舞了」, "stop dancing" or "don't dance" at any time, and while a
  dance runs or waits for the backstop a stop phrase anywhere in a clause of the words (「不要再跳了」, 「日希，停下來」,
  「停，不要跳了」,
  "Reachy, stop"; agent tool fixes, Task 5), never "don't stop" or another kind of stop (「不要停」, 「不停」, 「停車」,
  「停電」, 「我不想停」). Each clause is read by itself, so a "don't" never reaches across a comma (「不要，停下來」 is a
  stop), and a stop phrase counts only after the last dance request of the words (「停一下，跳舞給我看」 asks for a
  dance; round 3 of 17 Oct 2026).
- "took_medicine" is the patient's own word that the medicine is taken (「我吃完藥了」, "I took my medicine"): GPT-Live
  praised it itself and it often never reached record_medication_taken (agent tool fixes, Task 4, Oct 2026). It is
  a closed whole-turn match (claims_intake, round 3): the turn, without the call name and the fillers, is nothing but
  one plain first-person finished intake that names the medicine, with one closing word after it at most (再見,
  謝謝, "thanks"). Anything else in the turn is GPT-Live's own delegation to answer.
- `TOOLS` names the delegated calls that satisfy an intent (GPT-Live asked for one of them itself).
"""

import functools
import re
import unicodedata

from app.services import memory, reachy_names
from app.services.conversation import _traditional

INTENTS = ("stop_dance", "took_medicine", "take_medicine", "dance", "look", "time", "search", "memory")
TOOLS = {"dance": ("dance",), "stop_dance": ("stop_dance",),
         # a camera call alone sees nothing (a frame_id and a size; since 17 Nov 2026 only for "does the camera
         # work?"), so it leaves the look to the backstop's describe_view (review of 17 Nov 2026)
         "look": ("describe_view", "identify_medicine", "verify_medication"),
         "time": ("get_current_time",), "search": ("search_web",),
         # GPT-Live's backend took the claim: its completion flow's due check or record (reading the schedule records
         # nothing, so it no longer drops a claim nobody recorded; round 3)
         "took_medicine": ("check_medication_due", "record_medication_taken"),
         "take_medicine": ("start_pill_intake_detection",),
         "memory": ("recall_memory",)}
# While a camera watch is open, GPT-Live starting or reading it takes the claim too (round 4 of 17 Oct 2026: the
# backstop recorded on the patient's word and spent the watch GPT-Live was reading, and GPT-Live's own record of the
# camera flow then got unknown_session); get_medication_schedule never does
WATCH_TOOLS = ("start_pill_intake_detection", "get_pill_intake_result")
# A search request about these is another tool's (medicine, weather, time, reminders), never a web search
NOT_SEARCH = re.compile(r"藥|药|天氣|天气|幾點|几点|時間|时间|提醒|家人|吃飯|medicine|medication|pill|weather|time|remind|family")

_YOU = r"(你|妳|您|" + reachy_names.ZH + "|" + reachy_names.EN + ")"   # the one name list (services/reachy_names.py)
_DANCE = r"跳(個|一個|一支|一段|一下|支|段)?舞"
_MODAL = r"(可以|能|會|能不能|可不可以|會不會|要不要)"
_SEE = r"(看到|看得到|看的到|看不到|看見|看得見|看的見|看不見|看清楚)"
_ASK = r"(嗎|麼|呢|嘛|沒|不)"
_MEMORY_WH = re.compile(r"什麼|甚麼|誰|哪|幾|怎麼|為什麼|\b(what|who|which|where|when|how)\b", re.IGNORECASE)
_MEMORY_QUESTION_END = re.compile(r"(?:嗎|呢|[?？])\s*[。.!！?？…]*$")
_MEMORY_A_NOT_A = re.compile(r"(?:會不會|能不能|可不可以|是不是|有沒有|要不要|喜不喜歡|愛不愛)")
_MEMORY_MARKER = re.compile(r"我喜歡|我愛|我常|我早上|我平常|我每天|有誰|誰要來|你記得|還記得|\b(kids?)\b",
                            re.IGNORECASE)
_MEMORY_LIKE_QUESTION = re.compile(r"喜歡")
_MEMORY_UNCERTAIN_REPLY = re.compile(
    r"不知道|不記得|沒聽(?:您|你)說過|不太確定|不清楚|我好像沒|"
    r"i\s+don't\s+know|i\s+don't\s+remember|not\s+sure", re.IGNORECASE)
_NOT_MEMORY_TOPIC = re.compile(r"新聞|天氣|天候|跳舞|\bnews\b|\bweather\b|\bdance\b", re.IGNORECASE)
_START = r"(?:^|(?<=\s))"   # a clause's start: the forms without a subject (「可以跳舞嗎」), never 「他會跳舞嗎」
# A 不要 that is no "don't": never the 不要 of a 要不要 question (「你要不要繼續跳」, 「要不要再跳舞」 ask whether Reachy
# wants to go on; round 3 review, and round 4 for the always-on 「不要再跳舞」), but 不要不要 is still a no
# (「不要不要跳了」, 「不要不要跳」)
_NOT_ASKED = r"(?<!(?<!不)要)"
# The day's news asked for (PATTERNS["search"]): a word asking to be told it, 「跟我講」, 「告訴我」, 「說一下」 (NEWS_TELL),
# with nothing but the call name, 你, 請 (or 親, how the transcript wrote 請 in chat 8ea88525), a modal or the clause's
# start before it (_NEWS_ASKER), so 「他跟我說今天的新聞說要下雨」 and 「媽媽告訴我今天的新聞」 are no request; then the
# day (_NEWS_DAY) and its news with at most 6 words between, none of them 我, 看, 聽 or 沒 (_NEWS_OF: 「今天我看了新聞」)
NEWS_TELL = r"((跟|給|和|對|幫|為)我們?(講|說|唸|念|報|讀|播|查)|告訴我們?|(講|說|唸|念|報|讀|播|查)(一下|看看))(一下)?"
_NEWS_ASKER = r"(?:^|(?<=\s)|" + _YOU + r"親?|請|麻煩|可以|能不能|可不可以|(?<![可不])能|要不要)"
_NEWS_DAY = r"(今天|最近|這幾天)"
_NEWS_OF = r"(的)?[^我看聽沒]{0,6}?新聞"
# Patterns on the compact text (Traditional, lower case, no spaces or punctuation) and on the spaced text (punctuation
# as spaces, so a clause starts after a space); a form without a subject must start its clause.
PATTERNS = {
    # 「不要跳舞了」, 「不要再跳舞」 and, round 4 of 17 Oct 2026, 「不要繼續跳舞了」, 「你不要再繼續跳舞了」, 「別繼續跳舞了」
    # and 「我不要你跳舞給我看」; "stop dancing" and "don't dance" said to Reachy (a clause that starts with it: "please
    # don't dance for me anymore", "Reachy, don't dance"; never "I don't dance")
    "stop_dance": (re.compile(r"(停止|" + _NOT_ASKED + r"不要(你|妳|您)?再?(繼續)?|別再?(繼續)?|不用再?(繼續)?)跳舞|跳舞停"),
                   re.compile(r"(?<![a-z])stop dancing"),
                   re.compile(r"^((please|" + reachy_names.EN + r"|ok|okay|no|oh|now) )*(don't|dont|do not) dance(?![a-z])")),
    "dance": (
        re.compile(_YOU + r"(" + _MODAL + r"再?)?(幫我|給我|為我|來)?" + _DANCE + r"(?!的|得|了|過|跳)"),  # 你可以跳舞,
        # 你要不要再跳舞 (not 你跳舞跳得好)
        re.compile(_START + r"(要不要|能不能|可不可以|會不會)再?(幫我|給我|為我)?" + _DANCE),   # 要不要(再)跳個舞
        re.compile(_START + r"(可以|能|會)(幫我|給我|為我)?" + _DANCE + _ASK),              # 可以跳舞嗎
        re.compile(_DANCE + r"給(我|我們)看"),                                        # 跳舞給我看
        re.compile(r"再跳一(支|段|個)舞|再來一(支|段|個)舞"),                             # 再跳一支舞
        re.compile(r"^(來|請|快)?" + _DANCE + r"(吧|啦|嘛|喔|哦)?$"),                    # 跳舞 / 跳舞吧, the whole turn
        # (and DANCE_CLAUSE: 「雨停了，跳個舞吧」)
        re.compile(r"(?<![a-z])(can|could|will|would) you (please )?dance(?![a-z])"),
        re.compile(r"(?<![a-z])dance for (me|us)(?![a-z])"),
        re.compile(r"(?<![a-z])(do|show me) a (little )?dance(?![a-z])"),
        re.compile(r"(?<![a-z])dance again(?![a-z])"),
        re.compile(r"^(please )?dance( for me| now| again| please)?$"),
    ),
    "look": (
        re.compile(_YOU + r"(有沒有|可以|能|能不能|可不可以|有)?" + _SEE + r"(我|我們|這個|這裡|那個|什麼)"),  # 你看得到我
        re.compile(_START + r"(可以|能|有沒有)?" + _SEE + r"我" + _ASK),                # 看得到我嗎
        re.compile(_YOU + r"看(一下|一看|看)(我|這個|這裡|我的)"),                          # 你看看我
        re.compile(_START + r"看(一下|一看|看)(我|這個|這裡)"),                           # 看看我 (not 我看看我的)
        re.compile(_YOU + r"看我(穿|拿|手上|今天|的)"),                                    # 你看我穿什麼
        re.compile(r"(?<![a-z])(can|could) you see (me|us|this|that)(?! (i|you) mean)(?![a-z])"),
        re.compile(r"(?<![a-z])do you see (me|us|this|that)(?![a-z])"),
        re.compile(r"(?<![a-z])what (do|can) you see(?![a-z])"),
        re.compile(r"(?<![a-z])look at (me|this|that)(?![a-z])"),
    ),
    "time": (
        re.compile(r"現在(是)?(幾點|幾點鐘|什麼時間|什麼時候)|幾點(了|鐘了|鐘)$|幾點(了|鐘)[嗎呢啊呀]?$|(現在|今天)(的)?(時間|日期)[是呢]?"
                   r"|今天(是)?(幾號|幾月幾號|星期幾|禮拜幾|什麼日子)|(現在|今天)(幾號|星期幾|禮拜幾)"),
        re.compile(r"(?<![a-z])what('s| is) the (time|date)(?![a-z])|(?<![a-z])what time is it(?![a-z])"
                   r"|(?<![a-z])what day (is it|is today|of the week)(?![a-z])|(?<![a-z])what('s| is) today'?s date(?![a-z])"
                   r"|(?<![a-z])(do you )?know what time it is(?![a-z])|(?<![a-z])tell me the time(?![a-z])"),
    ),
    # 16 Nov 2026: 「…他只會這樣講，我今天發生什麼事」 (reported speech about the patient's own day) ran an 8.4 s search
    # with the whole sentence as the query, so the bare 事 and the patient's own day (我今天…) are no request any more:
    # 「今天發生什麼事」 is left to GPT-Live's own delegation. 「跟我講今天的AI新聞」 and 「有什麼新聞」 had no form at
    # all. A bare mention of the day's news is no request (review of 16 Nov: 「今天的新聞好可怕」, 「最近新聞都在講選舉」
    # and 「我沒有什麼新聞可以跟你說」 searched): the day's news counts only after a word asking to be told it
    # (NEWS_TELL), said to Reachy (never 「他跟我說今天的新聞…」, reported speech), or as the whole of a clause that asks
    # with 呢 or 嗎 (「這幾天的國際新聞呢」). detect() runs on every transcript fragment and the first match decides, so
    # a bare 「今天的新聞」 never counts (it may be the start of 「今天的新聞好可怕」); 「今天的新聞呢，說…」, 呢 as a
    # pause, still does. 沒有 is never 有 (「今天沒有什麼大事」)
    "search": (
        re.compile(r"(上網|網路上|網上|用網路)(幫我)?(查|搜尋|搜|找)(?!到)|(幫我|請你|可以|能不能|可不可以)(上網)?(查一下|查查|搜尋|搜一下|找一下|查)"
                   r"|(搜尋|查詢|查一下)(一下)?(關於)?|最新(的)?.{0,6}?(新聞|消息|資訊|動態|發展)"
                   r"|(?<!我)" + _NEWS_DAY + r".{0,8}?((?<!沒)有什麼|(?<!沒)(?<!沒有)發生了?什麼)(新聞|大事|消息)"
                   r"|(新聞|消息)(是什麼|有哪些|怎麼樣)"
                   r"|" + _NEWS_ASKER + NEWS_TELL + _NEWS_DAY + _NEWS_OF
                   + r"|(?:^|(?<=\s))" + _YOU + r"?(那|那麼)?" + _NEWS_DAY + _NEWS_OF + r"(呢|嗎)$"
                   r"|(?<!沒)有(什麼|哪些)新聞"),
        re.compile(r"(?<![a-z])search (the web|online|the internet|google|for)(?![a-z])|(?<![a-z])look (it |that |this )?up(?![a-z])"
                   r"|(?<![a-z])google (it|that|this|for)?(?![a-z])|(?<![a-z])(latest|newest|recent|today'?s) (\w+ ){0,3}(news|headlines|updates?|developments?)(?![a-z])"
                   r"|(?<![a-z])what('s| is) (new|happening|going on) (in|with|about)(?![a-z])|(?<![a-z])what happened (today|recently|this week) (in|with|to)(?![a-z])"
                   r"|(?<![a-z])(any |the )?news (about|on|from)(?![a-z])"),
    ),
}
# A clause that is a dance request by itself, with a word that asks (「雨停了，跳個舞吧」, 「好，跳舞吧」, 「來跳舞」;
# round 3 of 17 Oct 2026): never a bare 跳舞 in a list (「跳舞、唱歌」)
DANCE_CLAUSE = re.compile(r"(來|請|快)" + _DANCE + r"(吧|啦|嘛|喔|哦)?|(來|請|快)?" + _DANCE + r"(吧|啦|嘛)")
# 「再跳一次」 by itself (also "jump again") is a dance only after one in this chat (the relay asks the registry), and so
# is the patient asking the dance to go on (「繼續跳」, 「算了，你繼續跳吧」, "keep dancing", "go on dancing"; round 3:
# after a stop, only a dance request ends its hold), never 「不要繼續跳了」 or "don't keep dancing"
AGAIN = (re.compile(r"再跳一?(次|下|遍)|再來一(次|遍)"
                    r"|(?<!不要)(?<!不用)(?<!不想)(?<![不別])(?<!不要再)(?<!別再)(?<!不再)繼續跳"),
         re.compile(r"(?<!don't )(?<!not )(?<![a-z'])(keep|go on|continue|carry on) dancing(?![a-z])"))
# While a dance may still run (the relay asks the tool registry and its own waiting request), a stop phrase anywhere in
# the patient's words is a stop (agent tool fixes, Task 5: 「不要再跳了」, 「日希，停下來」 and "Reachy, stop" were missed):
# 停 in any form (「停」, 「停下來」, 「停止」, 「好了，停」, 「你可以停下來嗎」, 「暫停」, 「你要不要停下來」), 「不要再跳了」,
# 「別跳了」, 「不跳了」, a clause that ends with 不要跳, 別跳 or 不要再跳 (and 了, 啦 or nothing: 「不要再跳啦」), "stop"
# ("please stop", "Reachy, stop"); 「夠了」, 「夠啦」 and "enough" only as a whole clause (「日希，夠了」). Each clause is
# read by itself (stops), so 「停，不要跳了」 and 「不要，停下來」 are stops. The clause-end form is never the 不要 of a
# 要不要 question (「你要不要繼續跳」, 「要不要再跳」 ask whether Reachy wants to go on; round 3 review), but 不要不要
# is still a no (「不要不要跳了」): _NOT_ASKED
STOP_WORDS = (re.compile(r"停|(不要|別|不用|不)再?跳了|" + _NOT_ASKED + r"(不要|別|不用)再?(繼續)?跳(了|啦)?$"
                         r"|^((夠了|夠啦)(吧|啦)?)+$"),
              re.compile(r"(?<![a-z])stop(?![a-z])|^(ok |okay )?(enough|that's enough)( now| please)?$"))
# 「好了」 and 「好啦」 as a whole clause only while a dance actually runs (stops' `dancing`): while a dance request only
# waits for the backstop, 「好了，開始跳吧」 agrees to it (round 3; 「我吃好了」 is never a stop)
OKAY_WORDS = re.compile(r"^((好了|好啦|夠了|夠啦)(吧|啦)?)+$")
# ... but never "don't stop" or another kind of stop, removed from the clause before any stop pattern reads it (so
# 「不要停止跳舞」 and "don't stop dancing" are no stop either): 「不要停」, 「別停」, 「不停」, 「跳個不停」, 「停不下來」,
# 「停不了」, 「停車」, 「停電」, 「停藥」, 「我不想停」, "non-stop", "can't stop laughing", "bus stop" (「停不要跳了」 is a
# stop: only 「停不下」, 「停不了」, 「停不住」 and 「停不得」 say "can't stop"). Round 3: 要不要停 asks to stop (「你要不要停
# 下來」), and so do the complaints 還沒停 and 還不停 (「你怎麼還沒停」, 「你還不停」); 「不要不要停」 is still "no, don't
# stop" (_NOT_ASKED, round 3 review)
NOT_STOP = (re.compile(_NOT_ASKED + r"不要停|不用停|別停|(?<!還)沒有?停|不想停|(?<!還)不停"
                       r"|停(不[下了住得]|車|電|水|留|課|班|工|業|靠|經|藥|用|頓)"),
            re.compile(r"(?<![a-z])(don't|dont|do not|never|not|can't|cannot|couldn't|won't|wouldn't|didn't|non) stop"
                       r"(?![a-z])|(?<![a-z])stop (by|over)(?![a-z])|(?<![a-z])bus stop(?![a-z])"))
_PUNCTUATION = re.compile(r"(?:[^\w\s]|_)+")
# The patient's own intake, done (took_medicine): a CLOSED whole-turn match (round 3 of 17 Oct 2026). Three review
# rounds each found phrases an open-ended reader got wrong (conditions across a comma, other people, clock times such
# as 「我吃過藥了，八點吃的」, retractions, transcript fragments that dropped a real claim for good), and that set never
# ends. So a turn is a claim only when, once the call name and the fillers around each clause are dropped (CLAIM_LEAD,
# CLAIM_TRAIL), nothing is left but one plain first-person finished intake that names the medicine (CLAIM_ZH,
# CLAIM_EN), with at most one closing word after it (CLOSING_ZH, CLOSING_EN). Anything else in the turn (another
# clause, a time, a person, a question, a plan, a doubt) is no backstop claim, and GPT-Live's own delegation (the
# tools prompt) answers it: a false claim files a request for the current dose and makes overdose protection refuse
# the real one for up to 2 h, while a missed one only leaves GPT-Live's own call as the path.
CLAIM_LEAD = re.compile(r"^(?:\s*(?:" + reachy_names.ZH + r"|嗯|喔|哦|欸|誒|啊|呀|好|對|那個|我跟你說|跟你說"
                        r"|(?:" + reachy_names.EN + r"|um|uh|oh|okay|ok|well|so|yes|yeah)(?![a-z'])))+")
CLAIM_TRAIL = re.compile(r"(?:\s*(?:" + reachy_names.ZH + r"|嗯|喔|哦|欸|誒|啊|呀"
                         r"|(?<![a-z'])(?:" + reachy_names.EN + r"|um|uh|oh|okay|ok)))+$")
# The same claim in a later turn (claims_again) drops only the call name around a clause: an answer word in front
# (對, 嗯, 好, 是, yes, yeah, ok, uh) answers GPT-Live's question too (round 4 of 17 Oct 2026: after 「我吃過藥了」 and
# 「是昨天晚上吃的嗎？」, 「對，我吃過藥了」 kept the claim and filed today's dose on last night's pill)
NAME_LEAD = re.compile(r"^(?:\s*(?:" + reachy_names.ZH + r"|(?:" + reachy_names.EN + r")(?![a-z'])))+")
NAME_TRAIL = re.compile(r"(?:\s*(?:" + reachy_names.ZH + r"|(?<![a-z'])(?:" + reachy_names.EN + r")))+$")
_PILLS = r"(藥|藥物|藥丸|藥片)"
_JUST = r"(已經|剛剛|剛才|剛|有)*"
_SINCE = r"(已經|剛剛|剛才|剛|有)?"
CLOSING_ZH = r"(再見|拜拜|謝謝|囉|啦)"
CLOSING_EN = r"(bye|goodbye|thanks|thank you)"
_CALL_NAME = re.compile(reachy_names.ZH + "|" + reachy_names.EN_WORD)
# The Chinese forms (compact), each with what makes it done in its own words (None: the form says it): 我 with at
# most a "just" or "already" word before 吃 (我吃完藥了, 我已經吃藥了, 我剛剛吃藥了, 我吃了藥; never 「我有吃藥」, "I'm on
# medication", nor 「我吃藥囉」, "I'm taking it now"); no subject, with 完/過/好/掉 or 已經/剛 (吃完藥了; never 「吃藥了」,
# "medicine time!"); or the medicine first (藥吃了, 藥我吃過了, 我把藥吃完了; never 「把藥吃了」, an order, and 吃完了
# only after 我把: 「藥吃完了」 and 「我的藥吃完了」 say it ran out). No 今天的: 「我吃完今天的藥了」 can be every dose of
# the day
CLAIM_ZH = tuple((re.compile(r"(?P<claim>" + form + r")" + CLOSING_ZH + "?"), done) for form, done in (
    (r"我" + _JUST + r"吃(完|過|好|掉)?了?(這次的|我的)?" + _PILLS + r"了?", re.compile(r"已經|剛|完|過|好|掉|了")),
    (_JUST + r"吃(完|過|好|掉)?了?(這次的|我的)?" + _PILLS + r"了?", re.compile(r"已經|剛|完|過|好|掉")),
    (r"(我把?)?" + _PILLS + r"我?" + _SINCE + r"吃(了|過了|好了|掉了)|我把" + _PILLS + _SINCE + r"吃完了", None)))
# "I took my medicine", "I've taken my pills", "I have had my meds", "I just took my medication", "I already took my
# pills" (spaced), with one closing word at most
CLAIM_EN = re.compile(r"i( have|'ve)?( already| just)? (took|taken|had|finished taking) (my|the) "
                      r"(medicine|medicines|medication|medications|pills?|meds|tablets?)( already| now| just now)?"
                      r"( (bye|goodbye|thanks|thank you))?")
_CLAUSE_END = re.compile(r"([，,。.!！?？；;：:、…~～\n]+)")
_ASKED = re.compile(r"[?？]")


def _normal(text: str) -> str:
    """The words in Traditional Chinese, lower case. Curly apostrophes are made straight first: the script
    conversion turns ’ into 』, so "I’ve taken my pills" was never read."""
    return _traditional(text.replace("’", "'").replace("‘", "'")).lower()


def _prepare(text: str) -> tuple[str, str]:
    """(compact, spaced): the words in Traditional Chinese, lower case; compact without spaces or punctuation for
    the Chinese patterns, spaced (punctuation as spaces) for the English ones."""
    converted = _normal(text)
    compact = re.sub(r"\s+", "", _PUNCTUATION.sub("", converted.replace("'", "")))
    spaced = re.sub(r"\s+", " ", re.sub(r"[^\w\s']+", " ", converted)).strip()
    return compact, spaced


def _claim_words(text: str, lead: re.Pattern = CLAIM_LEAD, trail: re.Pattern = CLAIM_TRAIL) -> tuple[str, str]:
    """(compact, spaced): the turn as the claim reader sees it (_normal), each clause without the call name and the
    fillers around it (`lead`, `trail`: CLAIM_LEAD, CLAIM_TRAIL; a clause of nothing else is dropped), the
    punctuation dropped."""
    clauses = []
    for clause in _CLAUSE_END.split(_normal(text))[::2]:
        words = re.sub(r"\s+", " ", re.sub(r"[^\w\s']+|_", " ", clause)).strip()
        words = trail.sub("", lead.sub("", words)).strip()
        if words:
            clauses.append(words)
    spaced = " ".join(clauses)
    return re.sub(r"[\s']+", "", spaced), spaced


# 「這樣子」 and 「看樣子」 are fillers, not a question about a pill.
_PILL_LOOK_ZH = re.compile(r"(?<![這那看一])樣子|外觀|長(什麼|甚麼|怎)|(什麼|甚麼|哪種)(顏色|形狀)")
_PILL_LOOK_EN = re.compile(r"\bwhat\b.*\blooks? like\b|\bwhat (colou?r|shape)\b")


def asks_pill_look(text: str) -> bool:
    """The patient, while they take a medicine, asks what it looks like (「可以跟我講這個藥的樣子嗎」)."""
    compact, spaced = _prepare(text)
    return bool(_PILL_LOOK_ZH.search(compact) or _PILL_LOOK_EN.search(spaced))


def claims_intake(text: str) -> bool:
    """Whether the whole turn is the patient's word that they took their medicine (took_medicine): with the call
    name and the fillers dropped, nothing but one plain first-person finished intake that names the medicine
    (CLAIM_ZH, CLAIM_EN), and at most one closing word after it. Never with a question mark."""
    return _claims(text, CLAIM_LEAD, CLAIM_TRAIL)


def claims_again(text: str) -> bool:
    """Whether a later turn of the patient's is the same claim again, which leaves a waiting claim standing: as
    claims_intake, but only the call name is dropped (NAME_LEAD, NAME_TRAIL), so an answer word or a filler in front
    (「對，我吃過藥了」, 「嗯，我吃過藥了」, "Yes, I took my medicine") makes it no claim: it can answer GPT-Live's
    question (「是昨天晚上吃的嗎？」) as well (round 4 of 17 Oct 2026)."""
    return _claims(text, NAME_LEAD, NAME_TRAIL)


def _claims(text: str, lead: re.Pattern, trail: re.Pattern) -> bool:
    if not text or not text.strip() or _ASKED.search(text):
        return False
    compact, spaced = _claim_words(text, lead, trail)
    if CLAIM_EN.fullmatch(spaced):
        return True
    for form, done in CLAIM_ZH:
        match = form.fullmatch(compact)
        if match and (done is None or done.search(match.group("claim"))):
            return True
    return False


def closes(text: str) -> bool:
    """Whether the patient's words after a claim leave it standing: one closing word (CLOSING_ZH, CLOSING_EN: 再見,
    拜拜, 謝謝, 囉, 啦, bye, goodbye, thanks, thank you), with at most the call name around it. Never words without a
    closing word, and no filler is dropped here: 對, 好, 嗯, "yes" and "ok" can answer GPT-Live's question
    (「我吃過藥了」, 「是昨天晚上吃的嗎？」, 「對」 or 「對，謝謝」), and the claim would then file today's dose on last
    night's pill (round 3 review of 17 Oct 2026)."""
    if not text or _ASKED.search(text):
        return False
    compact, spaced = (_CALL_NAME.sub(" ", words) for words in _prepare(text))
    return bool(re.fullmatch(CLOSING_ZH, compact.replace(" ", ""))
                or re.fullmatch(CLOSING_EN, re.sub(r"\s+", " ", spaced).strip()))


@functools.lru_cache(maxsize=64)
def _forms(text: str) -> tuple[tuple[str, str, int], ...]:
    """Each clause of the words (between two punctuation marks, _CLAUSE_END) as (compact, spaced, offset): its two
    forms (_prepare) and where its compact form starts in the turn's (the clauses' compact forms joined)."""
    forms, offset = [], 0
    for clause in _CLAUSE_END.split(text)[::2]:
        compact, spaced = _prepare(clause)
        forms.append((compact, spaced, offset))
        offset += len(compact)
    return tuple(forms)


def _compact_at(spaced: str, index: int) -> int:
    """The position in the compact form that a position in the spaced form falls on (the compact form is the spaced
    one without its spaces, apostrophes and underscores)."""
    return len(re.sub(r"[\s'_]", "", spaced[:index]))


def _dance_end(text: str, danced: bool = False) -> int:
    """Where the last dance request of the words ends, as a position in the turn's compact form (the clauses'
    compact forms joined), or -1 without one: the dance PATTERNS, a whole clause that asks (DANCE_CLAUSE), and after a
    dance in this chat (`danced`) 「再跳一次」 or the dance asked to go on (AGAIN). A dance form that starts inside a
    "don't dance" stop phrase (PATTERNS["stop_dance"], as stops reads it: NOT_STOP removed first) is part of that
    stop, never a request: 「你不要再跳舞給我看了」 holds 跳舞給我看, which hid the stop (round 3 review), and "please
    don't dance for me anymore" holds "dance for me" (round 4)."""
    forms = _forms(text)
    compact = "".join(clause for clause, _, _ in forms)
    spaced = " ".join(words for _, words, _ in forms if words)
    stops_at = [range(offset + match.start(), offset + match.end()) for clause, _, offset in forms
                for match in PATTERNS["stop_dance"][0].finditer(_blank(NOT_STOP[0], clause))]
    stops_at += [range(offset + _compact_at(words, match.start()), offset + _compact_at(words, match.end()))
                 for _, words, offset in forms for pattern in PATTERNS["stop_dance"][1:]
                 for match in pattern.finditer(_blank(NOT_STOP[1], words))]

    def request(start: int) -> bool:
        return not any(start in span for span in stops_at)

    again = AGAIN if danced else ()
    ends = [match.end() for pattern in PATTERNS["dance"] + again[:1] for match in pattern.finditer(compact)
            if request(match.start())]
    ends += [_compact_at(spaced, match.end()) for pattern in PATTERNS["dance"] + again[1:]
             for match in pattern.finditer(spaced) if request(_compact_at(spaced, match.start()))]
    ends += [offset + len(clause) for clause, _, offset in forms if DANCE_CLAUSE.fullmatch(clause)]
    return max(ends, default=-1)


def _blank(pattern: re.Pattern, words: str) -> str:
    """The words with what `pattern` matches made spaces of the same length, so positions stay where they were."""
    return pattern.sub(lambda match: " " * len(match.group()), words)


def stops(text: str, dancing: bool = False, waiting: bool = False, danced: bool = False) -> bool:
    """Whether the patient asks the dance to stop: 「不要跳舞了」 or "stop dancing" at any time (PATTERNS), and while a
    dance actually runs (`dancing`: ToolRegistry.dancing) or a dance request waits for the backstop (`waiting`) a
    stop phrase anywhere in a clause (STOP_WORDS; 「好了」 and 「好啦」 as a whole clause only while one runs,
    OKAY_WORDS), never "don't stop" or another kind of stop (NOT_STOP). Each clause (between two punctuation marks,
    _CLAUSE_END) is read by itself, so a "don't" never reaches across a comma: 「不要，停下來」 is a stop, 「不要停，繼續
    跳」 is not. A stop phrase counts only after the last dance request of the words (_dance_end; `danced`: this chat
    had a dance, so 「再跳一次」 and 「繼續跳」 are requests), so 「停一下，跳舞給我看」 and 「雨停了，跳個舞吧」 ask for a
    dance (round 3 of 17 Oct 2026).
    The relay reads the words at every transcript fragment and stops at the first one that holds a stop, so a
    fragment that ends right after 停 (「停」 then 「車場在哪裡」, 「停」 then 「電了」) stops the dance: that is the
    cost of stopping at once, accepted (round 3); the hold then ends when the patient asks to dance again."""
    if not text or not text.strip():
        return False
    after = _dance_end(text, danced)
    near = dancing or waiting
    chinese = PATTERNS["stop_dance"] + ((STOP_WORDS[0],) if near else ()) + ((OKAY_WORDS,) if dancing else ())
    english = PATTERNS["stop_dance"] + ((STOP_WORDS[1],) if near else ())
    for compact, spaced, offset in _forms(text):
        if offset + len(compact) <= after:
            continue   # the whole clause comes before the last dance request
        unblanked = spaced
        for pattern in NOT_STOP:
            compact, spaced = _blank(pattern, compact), _blank(pattern, spaced)
        if any(offset + match.start() >= after for pattern in chinese for match in pattern.finditer(compact)):
            return True
        if any(offset + _compact_at(unblanked, match.start()) >= after
               for pattern in english for match in pattern.finditer(spaced)):
            return True
    return False


def medication_request(text: str, medicine_names=()) -> bool:
    """A current first-person request to start, not a dose claim, reminder, question or refusal."""
    if re.search(r"[?？]", text or ""):
        return False
    compact, spaced = _prepare(text or "")
    if re.search(r"[?？]|嗎|吗|呢|是不是|可不可以|能不能|行不行|好不好|不想|不要|不吃|不能|不會|不会|不打算|不是現在|不是现在|別|别|還沒要|还没要|提醒|明天|等一下|之後|之后|什麼|什么|為什麼|为什么|怎麼|怎么|幾點|几点|"
                 r"如果|假如|昨天|他說|她說|他説|她説|"
                 r"\b(?:not|don't|dont|later|tomorrow|yesterday|remind|what|why|when|how|if|said)\b|"
                 r"\b(?:should|can|could|may) i\b|\bis it\b", compact + " " + spaced, re.I):
        return False
    wanting = re.search(r"我(?:現在|现在)?(?:(?:選擇|选择|決定|决定)要|想要|想|要|準備|准备|需要)(?:現在|现在|來|来)?(?:吃|服用)|"
                        r"(?:請|请)(?:陪|幫|帮)我(?:吃|服)|"
                        r"\bi(?:'m| am)? (?:want(?: to)?|need to|am ready to|ready to|would like to) take\b",
                        compact + " " + spaced, re.I)
    medicine = re.search(r"藥|药|\b(?:medicine|medication|pills?|meds|tablets?)\b", compact + " " + spaced, re.I)
    matches = _medication_matches(text, medicine_names)
    return bool(wanting and len(matches) <= 1 and (medicine or matches))


def requested_medication(text: str, medicine_names=()) -> str | None:
    matches = _medication_matches(text, medicine_names)
    return next(iter(matches)) if len(matches) == 1 else None


def _medicine_text(text: str) -> str:
    # Exact script variants, never phonetic/fuzzy matching. Keep Latin word boundaries.
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold()).replace("雙", "双")


def _medication_matches(text: str, medicine_names) -> set[str]:
    text = _medicine_text(text or "")
    hits = []
    for name in medicine_names:
        full = _medicine_text(name)
        no_strength = re.sub(r"\s*\d+(?:\.\d+)?\s*(?:mcg|mg|gm|g|ml|毫克|微克)\b", "", full).strip()
        latin = re.findall(r"[a-z]{4,}(?:[ -]+[a-z]{4,})*", no_strength)
        aliases = {full, no_strength, *latin, *re.findall(r"[\u3400-\u9fff]{2,}", no_strength)}
        aliases.update(word for phrase in latin for word in re.findall(r"[a-z]{4,}", phrase))
        for alias in aliases - {"", "milligrams", "tablets", "tablet", "capsules", "capsule"}:
            if not re.search(r"[a-z]{4,}|[\u3400-\u9fff]{2,}", alias):
                continue
            pattern = (r"(?<![a-z0-9_])" if alias[0].isascii() and alias[0].isalnum() else "")
            pattern += re.escape(alias)
            pattern += r"(?![a-z0-9_])" if alias[-1].isascii() and alias[-1].isalnum() else ""
            hits.extend((m.start(), m.end(), name) for m in re.finditer(pattern, text))
    # A full/longer name consumes its shorter aliases. Separate mentions remain ambiguous.
    return {name for a, b, name in hits
            if not any(c <= a and b <= d and d - c > b - a for c, d, _ in hits)}


def medication_affirmative(text: str) -> bool:
    """A whole short yes; never a question or an unfinished yes followed by a refusal."""
    if re.search(r"[?？]", text):
        return False
    words = re.sub(r"[\s,，。.!！、]", "", text).casefold()
    return bool(re.fullmatch(r"(?:小慈|我要)*(?:好|好啊|好的|要|我要|對|对|可以|嗯好|ok|yes)(?:小慈|我要)*", words))


def offered_medication(text: str, doses: list[dict], medicine_names=()) -> str | None:
    """Resolve a spoken question to exactly one eligible medicine, never a whole ambiguous slot."""
    if not re.search(r"[?？]|嗎|吗|要不要|好不好", text):
        return None
    # In 'it is Acetal, not Amlodipine; want another look?', only Acetal is offered.
    offer = re.sub(r"(?:不是|不是要吃|not\b)[^，,。.!！?？;；]*", "", text, flags=re.I)
    if re.search(r"不要|不能|別吃|别吃|吃完|吃過|吃过|什麼|什么|為什麼|为什么|怎麼|怎么|"
                 r"\b(?:don't|do not|must not|already|what|why|how)\b", text, re.I):
        return None
    names = set(medicine_names) | {d.get("med_name") or d.get("medication_name") for d in doses}
    names.discard(None)
    matches = _medication_matches(offer, names)
    allowed = {d.get("med_name") or d.get("medication_name") for d in doses if d.get("status") == "pending_allowed"}
    allowed.discard(None)
    if matches:
        return next(iter(matches)) if len(matches) == 1 and matches <= allowed else None
    if re.search(r"(?:吃|服用).{0,6}(?:藥|药)|要(?:現在|现在)?吃[嗎吗?？]|"
                 r"\btake\b.{0,20}\b(?:medicine|medication|pills?)\b", offer, re.I):
        return next(iter(allowed)) if len(allowed) == 1 else None
    return None


def detect(text: str, dancing: bool = False, danced: bool = False, claims: bool = True, waiting: bool = False,
           stop: bool = True, medicine_names=()) -> str | None:
    """The tool request in the patient's words: "stop_dance", "took_medicine", "dance", "look", "time", "search", or
    None. `dancing`: a dance actually runs, and `waiting`: a dance request waits for the backstop, so a stop phrase
    anywhere in the words (停, 不要再跳了, stop) is a stop too (stops); `danced`: this chat had a dance, so 「再跳一次」
    and 「繼續跳」 are another; `claims` False leaves the patient's word that the medicine is taken to the caller (the
    relay reads it with claims_intake, beside any other request of the same words), and `stop` False leaves a stop to
    the caller (the relay runs it at once) and reads the words for the other requests (round 3: 「停，你看得到我嗎」
    looks too). A dance asked for before a stop in the same words is no request."""
    if not text or not text.strip():
        return None
    compact, spaced = _prepare(text)
    stopped = stops(text, dancing, waiting, danced)
    memory_question = (_MEMORY_QUESTION_END.search(text.strip()) or _MEMORY_A_NOT_A.search(compact)
                       or _MEMORY_WH.search(compact))
    memory_topic = memory._RELATION.search(compact) or _MEMORY_MARKER.search(compact)
    likes_question = _MEMORY_LIKE_QUESTION.search(compact) and _MEMORY_WH.search(compact)
    if ((memory_question and memory_topic or likes_question) and not _NOT_MEMORY_TOPIC.search(compact)):
        return "memory"
    for intent in INTENTS:
        if intent == "memory":
            continue   # handled above with the shared relation/question reader
        if intent == "stop_dance":
            if stop and stopped:
                return intent
            continue
        if intent == "took_medicine":
            if claims and claims_intake(text):
                return intent
            continue
        if intent == "take_medicine":
            if medication_request(text, medicine_names):
                return intent
            continue
        if intent == "dance":
            if not stopped and _dance_end(text) >= 0:
                return intent
            continue
        if intent == "search" and (NOT_SEARCH.search(compact) or NOT_SEARCH.search(spaced)):
            continue   # 「幫我查一下我今天要吃什麼藥」 is the medicine tool's, 「查一下天氣」 the weather's
        if any(pattern.search(compact) or pattern.search(spaced) for pattern in PATTERNS[intent]):
            return intent
    if danced and not stopped and _dance_end(text, danced) >= 0:
        return "dance"   # 「再跳一次」, 「繼續跳」 (AGAIN)
    return None


def memory_uncertain_reply(text: str) -> bool:
    """Whether GPT-Live's reply transcript explicitly says it lacks a memory answer."""
    return bool(_MEMORY_UNCERTAIN_REPLY.search(text or ""))


_DOSE_PRAISE = re.compile(
    r"拍拍手|越來越健康|\b(?:getting healthier|well done)\b", re.IGNORECASE)
_DOSE_STATUS = re.compile(
    r"(?:已經(?:在)?|正在)?等家人確認|已經請家人確認|已經記錄|記錄好了|"
    r"(?:藥|這次的劑量)(?:已經)?吃(?:過|完)了|"
    r"\b(?:asked your family to confirm|waiting for your family to confirm|"
    r"recorded as taken|you(?:'ve| have) taken (?:your |the )?(?:medicine|medication|pills?))\b", re.IGNORECASE)
_PRAISE_FUTURE = re.compile(
    r"(?:吃|服用).*(?:後|以後|之後)|如果|等到|(?:我|我們)(?:會|再|可以)|"
    r"\b(?:once|after|when|if|will|would|can|could)\b|\bi['’]ll\b", re.IGNORECASE)
_PRAISE_QUOTED = re.compile(r"(?:您|你)(?:剛剛)?說|\byou (?:said|say|told me)\b", re.IGNORECASE)
_PRAISE_NEGATED = re.compile(r"(?:沒有|還沒|尚未|不是|不要|不能|不會|並未)\s*$|"
                            r"\b(?:not|never|haven['’]t|hasn['’]t)\s+(?:been\s+)?$", re.IGNORECASE)
_PRAISE_MEDICINE = re.compile(r"藥|服用|劑量|\b(?:medicine|medication|pill|pills|dose|taken)\b", re.IGNORECASE)


def dose_praise(text: str, *, ended: bool = False, praise: bool = True, claims: bool = True) -> str | None:
    """Return only GPT-Live's matched claim/praise, never the patient's words or the surrounding reply.

    On 29 Nov 2026 chat 8f5c9926 praised a pending_allowed dose after only reading its schedule. Read the
    accumulated output so 「拍拍」 + 「手」 is caught, but leave future offers and a patient's quoted claim alone:
    「您吃了以後，我再請家人確認」 promises a later step, not a record already made. Commas keep that condition
    with its clause; sentence endings stop it from excusing a later, unconditional claim. Bare "well done" needs
    medicine context; "getting healthier" is the live medication celebration itself. This is deliberately a
    phrase guard, not a general judgement of the reply's truth. Review of that incident: 「藥吃過了」 can still
    become 「藥吃過了嗎？」 in the next delta. Praise is immediate; status claims wait for a sentence delimiter or
    ended=True, and questions never count as claims. The relay selects praise/claims independently because an
    older taken dose permits a status statement but does not justify celebrating a different, untaken dose.
    """
    for part in re.finditer(r"([^。.!！?？;；\n]+)([。.!！?？;；\n]+|$)", text or ""):
        sentence, delimiter = part.groups()
        question = "?" in delimiter or "？" in delimiter or re.search(r"[嗎吗呢嘛][\s」』\"'”’]*$", sentence)
        matches = list(_DOSE_PRAISE.finditer(sentence)) if praise else []
        if claims and (delimiter or ended) and not question:
            matches.extend(_DOSE_STATUS.finditer(sentence))
        for match in sorted(matches, key=lambda item: item.start()):
            before = sentence[:match.start()]
            if (_PRAISE_FUTURE.search(before) or _PRAISE_QUOTED.search(before)
                    or _PRAISE_NEGATED.search(before)):
                continue
            if match.group().lower() == "well done" and not _PRAISE_MEDICINE.search(text):
                continue
            return match.group()
    return None
