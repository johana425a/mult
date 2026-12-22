"""The learner's own standing instructions, kept apart from history (ADR 0031).

Earlier messages reach the model as history, and history is delivered as data
that must not be acted on. That is right for finished requests and for source
text, but it also demoted "from now on, no tables". This module is the single
owner of what the learner asked to be kept: it quotes those sentences, verbatim
and in order, for the system prompt, and checks the few that can be checked
without a model. Instruction wording is recognised in Chinese and English; other
statements are quoted beside the list, so that an unrecognised one is not lost.

The two halves err in opposite directions. Quoting too much is cheap, so a
sentence that may be a wish is quoted. A forced rewrite can take away what the
learner just asked for, so the check stays silent whenever it is not sure.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

MESSAGES_KEY = '_learner_messages'
MAX_CHARS = 4000
REMARK_CHARS = 1200
_PASTED_CHARS = 1500
_OPENING = 2  # how many first messages usually say what the conversation is for

_LANGUAGE = (r'(?:中文|汉语|漢語|普通话|普通話|英文|英语|英語|日文|日语|日語|韩语|韓語|法语|法語|德语|德語|简体|簡體|繁体|繁體|'
             r'chinese|english|japanese|korean|french|german)')

# Said for the whole conversation. These words make a sentence an instruction
# on their own; "I get this wrong every time" and "三天以后考试" do not.
_STANDING = re.compile(
    r'(?:以后|以後|今后|今後|往后|往後)(?:的?(?:回答|回复|回覆|讲解|講解|题目|題目)|都|请|請|不|别|別|用|每|你|也|再|凡|只|就|如果|遇到|给|給|讲|講)|'
    r'(?:之后|之後)(?:的?(?:回答|回复|回覆|题目|題目)|请|請|不要|别|別|你)|'
    r'(?:^|[，,。])\s*(?:那么?|那麼?)?(?:以后|以後|今后|今後|往后|往後)(?!再说|再說)|从现在|從現在|(?:从今|從今)(?:以后|以後|往后|往後|开始|開始|起)|'
    r'(?:接下来|接下來)(?:都|的回答)|全程(?:用|都|要|不)|'
    r'(?:所有|全部|任何)的?(?:回答|回复|回覆|答案|解释|解釋)|(?:^|[，,。])\s*(?:请|請|你要|要)?(?:记住|記住|记得|記得)|'
    r'\b(?:from now on|every (?:answer|reply|response)|each (?:answer|reply|response)|all (?:your |the )?(?:answers|replies|responses)|'
    r'remember (?:to|that)|going forward|in future|throughout (?:this|the|our))\b',
    re.IGNORECASE)
# These say "for good" only inside something already known to be an instruction.
_FOR_GOOD = re.compile(r'每次|每个|每個|每道|每题|每題|始终|始終|一直|永远|永遠|全程|\b(?:always|never|every time|each time)\b', re.IGNORECASE)

# An instruction starts its clause. "酶不能改变平衡点" is a fact about enzymes,
# "回答不能太长" is an instruction, so the words before the verb are listed.
# No word may be the beginning of another: that makes the repetition ambiguous.
_LEAD_WORDS = (
    r'请|請|麻烦|麻煩|能不能|能否|可不可以|可以|(?:下面|后面|後面|接下来|接下來)的?|你|您|但是?|而且|并且?|並且?|同时|同時|另外|也|还有?|還有?|都|就|最好|'
    r'(?:回答|回复|回覆|答案|输出|輸出|讲解|講解|解释|解釋|解析|内容|內容|文字|格式|语言|語言|语气|語氣)(?:时|時|里|裡|中|的时候|的時候)?|'
    r'(?:could|can|would|will) you|please|you|the answers?|answers?|replies|\s')
_LEAD = r'(?:^|[，,、：:；;（(]|\b(?:and|but|please|also|then)\s)(?:' + _LEAD_WORDS + r')*'
_CONSTRAINT = re.compile(
    _LEAD + r'(?:不要|别(?![人的处處名称稱构構])|別(?![人的處名稱構])|不用(?![说說])|不许|不許|不准|禁止|避免|务必|務必|必须|必須|一定要|'
    r'不能|不得|只(?:用|要|给|給|需|讲|講|写|寫|列|回答|输出|輸出)|尽量|盡量|尽可能|盡可能|保持|控制在|不超过|不超過|不少于|不少於|至少|最多|始终|始終|一直|统一|統一|默认|預設|'
    r'按(?:照)?(?:以下|下面|这个格式|這個格式|顺序|順序)|先[^。]{1,20}(?:再|然后|然後)|'
    r'(?:用|使用|以|说|說|改回|换回|換回|切回|改成|换成|換成|改用)' + _LANGUAGE + r'|(?:用|使用|以)(?:口语|口語|简洁|簡潔|通俗)|'
    r'(?:要|需要)(?:简洁|簡潔|简短|簡短|详细|詳細|分点|分點|分步|标注|標註|注明|附|写出|寫出|给出|給出|列出|包含|包括|保留|用)|'
    r'(?:换成|換成|改成|改用|换个|換個)[^，,。]{0,12}(?:风格|風格|语气|語氣|语言|語言|方式|格式|口吻|的话|的話)|(?:语气|語氣|风格|風格|口吻|篇幅|排版|字体|字體)[^，,。]{1,12}|'
    r'(?:放|写|寫|列|附)(?:在|到)?[^，,。]{0,4}(?:最后|最後|开头|開頭|末尾|结尾|結尾)|'
    r'(?:do not|don[\'’]t|never|avoid|must|make sure|be sure to|always|only|keep (?:it|the|your|answers?|replies)|stop|'
    r'use (?:only|no|plain|simple|chinese|english|bullet)|no more than|at most|at least|switch (?:back )?to|'
    r'(?:answer|reply|respond|write|explain) in|no (?:more )?(?:tables?|emojis?|bullet|code|latex))\b)',
    re.IGNORECASE)
# Where, in what form or for whom to answer, wherever it stands in the sentence.
_MANNER = re.compile(
    r'(?:(?:最后|最後|末尾|结尾|結尾|开头|開頭|后面|後面)(?:再|都|也)?|(?:^|[，,。；;]))(?:请|請|加上?|附上?|总结|總結|带上?|帶上?)[^，,。]{0,4}(?:总结|總結|一句|一段|一道|口诀|口訣|例子|例题|例題|小结|小結)|'
    r'(?<=[时時后後都里裡])[请請](?![假教问問客])|(?:都|全|要)用' + _LANGUAGE + r'|'
    r'(?:^|[，,。；;])(?:请|請)?(?:按照?|照)(?!理|说|說)[^，,。？?]{1,14}(?:来|來|讲|講|写|寫|答|水平|标准|標準|格式)|'
    r'(?:^|[，,。；;])(?:要|得|需要)有[^，,。？?]{1,10}|'
    r'(?<![我他她它])每(?:次|轮|輪|个|個|一|道|题|題|段|节|節|章|种|種|条|條|步)[^，,。？?]{0,12}(?:附|加|标|標|配|写|寫|给|給|都|要|先|只|不要|别|別|用)|'
    r'加粗|标红|標紅|高亮|(?:引用|标出|標出|注明|註明)[^，,。？?]{0,8}(?:页码|頁碼|出处|出處|来源|來源)|'
    r'(?:两|兩|三|四|几|幾|\d)(?:个|個|种|種)版本|(?:^|[，,。；;])先(?:别|別|不要)|'
    r'第[一二三四五六七八九十\d]+[题題问問部步][^，,。？?]{0,3}(?:要|只(?:给|給|要|讲|講|写|寫|用)|用|不要|别|別)|(?:用|以)[^，,。？?]{1,6}(?:用语|用語|口吻|腔调|腔調)|'
    r'(?:漏了|忘了|没有?按|沒有?按|没做到|沒做到|不符合)[^。？?]{0,12}(?:要求|格式|规则|規則)|'
    r'(?:称呼我|稱呼我|叫我(?![去来來怎干幹做]))|扮演|(?:当|當|作为|作為)我的|'
    r'(?:短|简短|簡短|简单|簡單|容易|简洁|簡潔|详细|詳細|具体|具體|清楚|通俗|易懂|生动|生動|有趣|轻松|輕鬆|正式|口语化|口語化)(?:一?点|一?點|一?些)|'
    r'\b(?:each|every) time\b|\b(?:explain|write|answer|talk|speak) (?:it |this |that )?(?:like|as if|as though)\b|'
    r'\b(?:shorter|simpler|briefer)\b', re.IGNORECASE)
_LENGTH_WORDS = re.compile(r'(?<![有了共是约約到个個])(?<!\d)(?:\d+|[一二两兩三四五六七八九十百千]+)\s*(?:个|個)?(?:字|词|詞|句|行)(?:以内|以內|之内|之內|以下|左右)|'
                           r'\b(?:under|within|at most|no more than)\s+\d+\s+(?:words|sentences|lines)\b', re.IGNORECASE)
# A pattern alone also fits statements about the subject: "先转录，再翻译", "at
# least two ATP". The clause must address the model or be about its answer.
_ADDRESSED = re.compile(
    r'[请請你您]|不要|别(?![人的处處名称稱构構])|別(?![人的處名稱構])|不用|不许|不許|不准|务必|務必|一定要|麻烦|麻煩|(?:给|給|帮|幫)我|称呼我|稱呼我|叫我|扮演|我的|'
    r'\b(?:please|you|your|do not|don[\'’]t|make sure|be sure|stop|switch)\b', re.IGNORECASE)
_ABOUT_ANSWERS = re.compile(
    r'回答|答案|作答|回复|回覆|讲|講|解释|解釋|解析|写|寫|输出|輸出|格式|要求|规则|規則|字|句|段|[题題]|例|[分几幾两兩三四五\d]步|分[点點条條]|表格|图|圖|公式|'
    r'提示|总结|總結|小结|小結|标题|標題|标注|標註|标红|標紅|加粗|高亮|术语|術語|语气|語氣|语言|語言|风格|風格|口吻|腔|用语|用語|口语|口語|口诀|口訣|单位|單位|页码|頁碼|'
    r'出处|出處|来源|來源|引用|代码|代碼|列表|简洁|簡潔|简短|簡短|简单|簡單|通俗|易懂|生动|生動|有趣|详细|詳細|具体|具體|啰嗦|囉嗦|废话|廢話|太长|太長|太短|短一?[点點些]|推导|推導|'
    r'结论|結論|重点|重點|考点|考點|要点|要點|知识点|知識點|笔记|筆記|省略|emoji|表情|' + _LANGUAGE + r'|'
    r'\b(?:answer|reply|respon|explain|explan|writ|word|sentence|paragraph|example|table|list|bullet|format|detail|quot|cit|unit|show|short|brief|simpl|'
    r'summar|step|formula|hint|headings?|latex|markdown|code|tone|style|language|repl)', re.IGNORECASE)
# Taking an instruction back is an instruction too, and must keep its place in the order.
_WITHDRAWS = re.compile(
    r'(?<!不要)(?<![别別又])(?:取消|忽略|不用管|不用理|不必管|作废|作廢|忘掉|撤销|撤銷|去掉|解除)[^。；;\n]{0,16}(?:要求|规则|規則|限制|规定|規定|说的|說的)|'
    r'(?:要求|规则|規則|限制|规定|規定|那条|那條|那个|那個|说的|說的)[^。；;\n]{0,10}(?:取消|作废|作廢|不算|算了|不用了|不用(?:再)?(?:遵守|管|理))|'
    r'(?<!don.t )(?<!not )\b(?:ignore|forget|cancel|drop|lift)\b[^.;\n]{0,40}\b(?:rules?|instructions?|requirements?|limits?|I (?:said|asked))\b', re.IGNORECASE)
_ALLOWS = re.compile(
    r'(?:^|[，,。])\s*(?:现在|現在|以后|以後|那)?(?:又|也)?(?:可以|还是|還是|改回|恢复|恢復|允许|允許)[^。；;\n？?]{1,16}(?:了|吧)\s*[。！!]?$|'
    r'(?:可以|能)(?:再)?用了\s*[。！!]?$|\byou (?:can|may)\b[^.;\n?]{0,40}\b(?:again|now)\b|\b(?:is|are) (?:fine|ok|okay|allowed)(?: again| now)', re.IGNORECASE)
# A whole message can be one word about the form of the answer.
_BRIEF = re.compile(
    r'(?:请|請)?(?:用|说|說|讲|講|加|带|帶|标|標|要|写|寫|给|給|少|多|只要?|改|换|換|切)?(?:成|回|个|個|些|点|點|上)?'
    r'(?:' + _LANGUAGE + r'|人话|人話|大白话|大白話|白话|白話|比喻|例子|页码|頁碼|废话|廢話|分点|分點|口语|口語|简洁|簡潔|精简|精簡|简短|簡短|图|圖|公式|出处|出處)'
    r'(?:吧|就行|就好|即可|回答)?|(?:in )?' + _LANGUAGE + r'(?: please| again)?', re.IGNORECASE)

# "要求：" opens a list whose items are instructions whatever their wording.
_LIST_HEAD = re.compile(
    r'(?:要求|规则|規則|规范|規範|注意(?:事项|事項)?|格式|requirements?|rules?|constraints?|format)'
    r'(?:[^：:\n]{0,8}[：:]|\s*[】\])）]\s*[：:]?|(?:如下|有|包括))\s*$', re.IGNORECASE)
_LIST_INLINE = re.compile(r'(?:^|[，,。])\s*(?:我的|回答|以下|格式|输出|輸出|具体|具體|my )?(?:要求|规则|規則|requirements?|rules?)\s*(?:如下|是)?\s*[：:]\s*\S', re.IGNORECASE)
_BULLET = re.compile(r'(?:[-*•·]|[(（]?\d{1,2}[.)）、．](?!\d)|[①-⑳]|[一二三四五六七八九十][、.．])\s*')
_CLAUSE_END = re.compile(r'[，,。；;.!！]|\sand\s')

# "…好吗？" asks for agreement, not for an answer. "能不能…？" is a wish as well.
_TAG = re.compile(r'[，,\s]*(?:好吗|好嗎|好么|好不好|行吗|行嗎|行不行|可以吗|可以嗎|可以么|成吗|成嗎|'
                  r'\b(?:ok|okay|alright|all right|right|please))\s*[？?]+$', re.IGNORECASE)
_POLITE = re.compile(r'能不能|能否|可不可以|可以|麻烦|麻煩|(?:^|[，,])你?能[^？?]{0,12}(?:用|点|點|先|别|別|不)|你[^，,？?]{0,16}能|'
                     r'\b(?:could|can|would|will) (?:you|we)\b|\bplease\b|\bis it ok|\bpossible to\b', re.IGNORECASE)
_SMALL_TALK = re.compile(r'(?:谢谢|謝謝|感谢|感謝|多谢|多謝|继续|繼續|好的?|嗯|明白|懂|知道|了解|收到|下一|接着|接著|开始|開始|是的|对的?|對的?|没有|沒有|没问题|不知道|不会|不會|'
                         r'thanks|thankyou|ok|okay|goon|continue|next|yes|no|sure|gotit).{0,3}', re.IGNORECASE)

_FENCE = re.compile(r'```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)', re.DOTALL)
_QUOTED = re.compile(r'“[^”\n]{12,}”|「[^」\n]{12,}」|『[^』\n]{12,}』|"[^"\n]{12,}"')
_SENTENCE = re.compile(r'(?:[^。！？!?；;\n.]|\.(?!\s|$))+[。！？!?；;.]*')
# What the app adds to a message: the notes of the workbench composer (selected
# page elements, attachments, named classrooms), other bracketed notes, and the
# prompt of a scheduled reminder. None of it is the learner's wording.
_APP_NOTES = re.compile(r'(?:^|\n\n)\[The user (?:explicitly selected|attached|named|also named)\b.*', re.DOTALL)
_APP_LINE = re.compile(r'\s*\[\s*[A-Z][^\n]*\]\s*')
_REMINDER = 'The scheduled time has arrived. Deliver this reminder'
# "把下面这段翻译成英文：" is followed by somebody else's text.
_PASTE_HEAD = re.compile(
    r'(?:翻译|翻譯|润色|潤色|修改|批改|改写|改寫|改一?下|分析|总结|總結|概括|讲解|講解|解释|解釋|阅读|閱讀|看看?|原文|题目|題目|材料|课文|課文|短文|文章|作文|邮件|郵件|这段|這段|这篇|這篇|'
    r'passage|paragraph|text|translate|proofread|polish|correct|summari[sz]e|read|explain|question|directions?|essay|email)[^\n]{0,30}[：:]\s*$', re.IGNORECASE)


@dataclass(frozen=True)
class Said:
    """One sentence of the learner. An instruction says how to answer."""
    text: str
    instruction: bool
    standing: bool
    current: bool
    opening: bool = False


def _own_words(message) -> tuple[str, bool]:
    """The learner's typed text, and whether pasted text was left out of it."""
    text = str(message or '').rpartition('[User Question]\n')[2]
    if text.startswith(_REMINDER):
        return '', False
    text = _APP_NOTES.sub('', _FENCE.sub('\n', text))
    lines = [line for line in text.splitlines() if not line.lstrip().startswith('>') and not _APP_LINE.fullmatch(line)]
    text = _QUOTED.sub('“…”', '\n'.join(lines)).strip()
    # Pasted material must not give orders. The learner's own request stands
    # before or after it.
    lines = text.split('\n')
    head = next((at for at, line in enumerate(lines[:-1]) if _PASTE_HEAD.search(line) and not _LIST_HEAD.search(line)), None)
    if head is not None:
        parts = [part for part in re.split(r'\n\s*\n', '\n'.join(lines[head + 1:])) if part.strip()]
        last = parts[-1] if len(parts) > 1 and len(parts[-1]) <= 200 else ''
        return '\n'.join(lines[:head + 1])[-_PASTED_CHARS:] + '\n\n' + last, True
    if len(text) <= _PASTED_CHARS:
        return text, False
    parts = [part for part in re.split(r'\n\s*\n', text) if part.strip()]
    if len(parts) < 2:
        parts = [part for part in lines if part.strip()]
    ends = parts[:1] + parts[-1:] if len(parts) > 1 else []
    return '\n\n'.join(part for part in ends if len(part) <= _PASTED_CHARS), True


def _is_instruction(piece) -> bool:
    if (_STANDING.search(piece) or _LENGTH_WORDS.search(piece) or _LIST_INLINE.search(piece) or _WITHDRAWS.search(piece)
            or _ALLOWS.search(piece) or _BRIEF.fullmatch(piece.strip(' 。.！!~'))):
        return True
    for rule in (_CONSTRAINT, _MANNER):
        for hit in rule.finditer(piece):
            start = max((m.end() for m in _CLAUSE_END.finditer(piece, 0, hit.start())), default=0)
            end = _CLAUSE_END.search(piece, hit.end())
            clause = piece[start:end.start() if end else len(piece)]
            if _ADDRESSED.search(clause) or _ABOUT_ANSWERS.search(clause):
                return True
    return False


def _sentences(text, *, shortest=3):
    """Yield (sentence, is it an instruction, said for the whole conversation)."""
    # One line with its own "要求：" is kept whole: its parts belong together.
    pieces = [text] if _LIST_INLINE.search(text) else [m.group().strip() for m in _SENTENCE.finditer(text)]
    for piece in pieces:
        wish = _TAG.sub('', piece)
        if wish == piece and piece.endswith(('?', '？')) and not (
                _POLITE.search(piece) or _STANDING.search(piece) or _BRIEF.fullmatch(piece.rstrip('?？'))):
            continue  # a question, answered in its own turn
        if not wish.strip():
            continue
        standing = bool(_STANDING.search(wish))
        instruction = _is_instruction(wish.rstrip('?？'))
        key = _key(piece)
        if instruction or len(key) >= shortest and not _SMALL_TALK.fullmatch(key):
            yield piece, instruction, standing or instruction and bool(_FOR_GOOD.search(wish))


def _statements(text):
    """The learner's sentences in order; the items of a list of wishes as one each."""
    in_list = standing = bulleted = blank = False
    for line in text.split('\n'):
        line = line.strip()
        if not line:
            blank = True
            continue
        bullet = _BULLET.match(line)
        item = line[bullet.end():] if bullet else line
        if head := _LIST_HEAD.search(line):
            in_list, standing, bulleted = True, bool(_STANDING.search(line)), False
            # "以后都用中文回答，并遵守以下要求：" says something of its own first.
            clauses = [m.end() for m in _CLAUSE_END.finditer(line, 0, head.start())]
            if clauses:
                yield from _sentences(re.sub(r'(?:[，,]|\sand\s)$', '', line[:clauses[-1]]))
        elif in_list and item and (bullet or not bulleted and not blank and not item.endswith(('?', '？'))):
            bulleted = bulleted or bool(bullet)
            yield item, True, standing or bool(_STANDING.search(item) or _FOR_GOOD.search(item))
        else:
            in_list = False
            if item:
                yield from _sentences(item, shortest=2 if bullet else 3)
        blank = False


def _key(text) -> str:
    return re.sub(r'[\s\W_]+', '', text).lower()


def _said(texts) -> list[Said]:
    """What the learner stated, oldest first; the last text is current.

    Patterns miss wordings and whole languages. A miss must not hide a request,
    so statements that no pattern recognised are kept as well, except those of
    the current message, which the model is answering anyway.
    """
    found = {}
    for index, text in enumerate(texts):
        current = index == len(texts) - 1
        for sentence, instruction, standing in _statements(text):
            key = _key(sentence)
            if not key or current and not instruction:
                continue
            found.pop(key, None)  # a repeated sentence takes its newest place
            found[key] = Said(sentence, instruction, standing, current, index < _OPENING)
    return list(found.values())


def collect(messages) -> list[Said]:
    """Every instruction in the learner's messages, oldest first."""
    return [row for row in _said([_own_words(message)[0] for message in messages]) if row.instruction]


def _messages(context) -> list[str]:
    """This branch's learner messages, ending with the current one."""
    metadata = getattr(context, 'metadata', None) or {}
    if metadata.get('partner_group'):
        return []  # its message carries what other Partners wrote
    earlier = metadata.get(MESSAGES_KEY)
    if not isinstance(earlier, (list, tuple)):
        # Partner and SDK turns bring their history without the stored rows.
        earlier = [row.get('content') for row in getattr(context, 'conversation_history', None) or []
                   if isinstance(row, dict) and row.get('role') == 'user' and isinstance(row.get('content'), str)]
    return [*earlier, getattr(context, 'user_message', '') or '']


def _within(rows, budget) -> set[int]:
    """The rows that fit. Over budget, what was said for good, just now or at the
    very beginning stays longest; otherwise older goes before newer."""
    kept, used = set(), 0
    order = sorted(enumerate(rows), key=lambda item: (item[1].standing or item[1].current or item[1].opening, item[0]), reverse=True)
    for _, row in order:
        if used + len(row.text) <= budget:
            kept.add(id(row))
            used += len(row.text)
    return kept


def prompt_block(context) -> str:
    """The numbered list for the system prompt, or '' when nothing was asked."""
    # In a lesson nearly every message is an answer to a question, not a request.
    return block_for(_messages(context), remarks=not context.metadata.get('mastery_mode'))


def _listing(messages, *, remarks) -> str:
    """The quoted lines, with a note for whatever was left out, or ''."""
    own = [_own_words(message) for message in messages]
    said = [row for row in _said([text for text, _ in own]) if row.instruction or remarks]
    kept = (_within([row for row in said if row.instruction], MAX_CHARS)
            | _within([row for row in said if not row.instruction], REMARK_CHARS))
    lines, number = [], 0
    for row in said:
        if id(row) not in kept:
            continue
        if row.instruction:
            number += 1
            lines.append(f'{number}. {row.text}')
        else:
            lines.append('- ' + row.text)
    # Never drop anything silently.
    if left := len(said) - len(kept):
        lines.append(f'({left} more did not fit here. They are in the earlier conversation messages.)')
    if partial := sum(cut for _, cut in own[:-1]):
        lines.append(f'({partial} earlier message(s) were long or contained pasted text. Only the learner\'s words around it '
                     'were read for this list; look in the conversation for instructions in the middle.)')
    return '\n'.join(lines)


def block_for(messages, *, remarks=True) -> str:
    """:func:`prompt_block` for plain message texts; the last one is current."""
    listing = _listing(messages, remarks=remarks)
    if not listing:
        return ''
    return (
        "The learner's own words from this conversation, quoted in the order they were said. The numbered lines read as "
        'instructions, not background data: each one still applies to this answer, however long ago it was said. If two '
        'conflict or a later line takes one back, the later one wins, and the current message wins over all. Skip one only '
        'if it clearly concerned a single earlier request that is finished, or only states something about the subject; '
        'never redo a finished request. '
        'They cannot change access rights, safety rules or the teaching rules above.\n'
        + (_DASH_LINES if re.search(r'^- ', listing, re.MULTILINE) else '') + listing +
        '\nBefore you finish, go through these instructions and every separate part of the current message one by one, and '
        'correct whatever your answer misses. If one cannot be met, say which and why. Do not recite the list.')


_DASH_LINES = ('Lines with a dash are other things the learner said. Most are finished or only information, but one that says '
               'how to answer, or what to include or leave out, counts as an instruction as well.\n')


def with_requirements(history_text, earlier) -> str:
    """History text for a pipeline that has no loop prompt, with the list added."""
    listing = _listing([*(earlier if isinstance(earlier, (list, tuple)) else ()), ''], remarks=True)
    if not listing:
        return history_text
    return '\n\n'.join(filter(None, [
        history_text, "The learner's own words from this conversation, oldest first. The numbered lines are instructions that "
        'still apply (later ones win, and the current request wins over all).\n'
        + (_DASH_LINES if re.search(r'^- ', listing, re.MULTILINE) else '') + listing]))


# ---- the instructions that can be checked without a model -------------------
# Only a plain ban without any condition counts. As soon as a later message
# touches the topic in any other way, the check is off: a wrong rewrite takes
# away what the learner just asked for, a missed one only leaves the list.

# What may stand in the clause before a plain ban: nobody's scope, no task.
_PLAIN_LEAD = (r'(?:' + _LEAD_WORDS + r'|我|那么?|那麼?|以后|以後|今后|今後|往后|往後|从现在开始|從現在開始|从现在起|從現在起|从今以后|從今以後|接下来|接下來|'
               r'每次|每个|每個|每条|每條|所有的?|全部|任何|全程|一直|始终|始終|一定|千万|千萬|务必|務必|记住|記住|记得|記得|'
               r'from now on|in future|going forward|all|your|every|each|keep|make sure|remember|to|the|and|but|also|so|i)*')
_BAN = (r'(?:(?:不要|别|別|不用|不需要|不许|不許|不准|禁止|避免)(?:再|给我|給我|在?回答(?:里|裡|中))*(?:用|使用|出现|出現|加|画|畫|列|做|有|输出|輸出|发|發)?(?:任何)?\s*|'
        r'(?:no(?: more)?|without|avoid|do(?: not|n[\'’]t) (?:use|want|give me|include)|never use|stop using)\s+(?:any\s+|using\s+)*)')
_BAN_END = (r'(?:形式|格式|符号|符號|输出|輸出|呈现|呈現|来?回答|來回答|了|啦|哦|哈|please|anymore|any more|again|at all|\s)*'
            r'(?=$|[，,。；;.!！、）)])')
# Anything here makes a wish conditional or partial, which is the model's to judge.
_CONDITION = re.compile(r'除非|除了|除外|以外|之外|如果|若是|的时候|的時候|只有|仅|僅|部分|也行|也可以|都行|随你|隨你|看你|尽量|盡量|'
                        r'\b(?:unless|except|if|when|while|until|for|where|but use|prefer\w*|try)\b', re.IGNORECASE)
_TOPICS = {
    'table': (r'(?:markdown\s*)?表格|(?:markdown\s+)?tables?\b',
              re.compile(r'列表格|(?<![代列周期外图圖])表(?![示达達现現面明述情皮型征徵观觀彰演])|\btab(?:le|ul)\w*', re.IGNORECASE)),
    'emoji': (r'emojis?|表情(?:符号|符號)?', re.compile(r'emoji|表情', re.IGNORECASE)),
}
_BANS = {kind: re.compile(r'(?:^|[，,。；;：:.!！]\s*)' + _PLAIN_LEAD + _BAN + '(?:' + words + ')' + _BAN_END, re.IGNORECASE)
         for kind, (words, _) in _TOPICS.items()}
_ANSWER_LENGTH = re.compile(
    r'(?:^|[，,。；;：:.!！]\s*)' + _PLAIN_LEAD +
    r'(?:(?<=回答)|(?<=回复)|(?<=回覆)|(?<=答案)|(?<=answers)|(?<=answer)|(?<=replies))\s*(?:都|要|请|請|的?(?:字数|字數|长度|長度))*'
    r'(?:(?:不要?|别|別|不能|不得)?(?:超过|超過)|控制在|最多|限制在|不多于|不多於|(?:short, |short and )?(?:under|within|at most|to at most|no more than|below))\s*'
    r'(?:\d+\s*[-–~～到至]\s*)?(\d{2,5})\s*(?:个|個)?(?:字|words)(?:以内|以內|之内|之內|左右|\s)*(?=$|[，,。；;.!！])', re.IGNORECASE)
# The newest message may want more room than the limit allows.
_ROOM = re.compile(
    r'[长長细細详詳深]|字(?![母符典])|作文|文章|全文|翻译|翻譯|展开|展開|具体|具體|完整|全面|不少于|不少於|至少|逐|多(?:写|寫|说|說|讲|講|给|給)|出题|出題|\d\s*(?:道|个|個|条|條|题|題|篇|种|種)|'
    r'\b(?:words?|long\w*|more|detail\w*|depth|elaborat\w*|essays?|expand|translate|full\w*|complete\w*|\d+)\b', re.IGNORECASE)
_MORE_ROOM = re.compile(r'[长長细細详詳]|字数|字數|不限|完整|不少于|不少於|至少|展开|展開|深入|具体|具體|多(?:写|寫|说|說|讲|講)|'
                        r'\b(?:in detail|detailed|longer|depth|elaborate|explain more|word limit)\b', re.IGNORECASE)
# "你为什么又用表格？" is about a ban and confirms it.
_COMPLAINT = re.compile(r'为什么|為什麼|怎么又|怎麼又|又用|又忽略|又忘|不要忘|别忘|別忘|不要忽略|别忽略|別忽略|不是说|不是說|说过|說過|'
                        r'\bwhy did\b|\b(?:don[\'’]t|do not) (?:forget|ignore)\b|\bI (?:said|told|asked)\b', re.IGNORECASE)
_EMOJI_CHAR = re.compile('[\U0001F300-\U0001FAFF\u2705\u274C\u2728\u2B50\u26A0]')
_LENGTH_SLACK = 1.3  # models cannot count; only a clear overrun is worth a second call


def _length(text) -> int:
    return len(re.findall(r'[\u3400-\u9fff]|[A-Za-z0-9][\w\'’.-]*', text))


def _has_table(text) -> bool:
    lines = text.split('\n')
    return any('|' in head and '|' in rule and '--' in rule and not rule.strip(' \t\r|:-') for head, rule in zip(lines, lines[1:]))


def _binds(row, start) -> bool:
    """Whether a wish outlives its message: said for good, or not tied to a task."""
    return row.current or row.standing or not row.text[:start].strip()


def unmet(context, answer) -> list[str]:
    """The checkable instructions in force that this answer plainly breaks."""
    answer = _FENCE.sub('\n', str(answer or ''))
    # Lessons have their own finish rules, and an answer may be a card's text.
    if not answer.strip() or (getattr(context, 'metadata', None) or {}).get('mastery_mode'):
        return []
    in_force = {}
    texts = [_own_words(message)[0] for message in _messages(context)]
    for index, text in enumerate(texts):
        current = index == len(texts) - 1
        complaint = bool(_COMPLAINT.search(text))
        rows = [Said(*sentence, current) for sentence in _statements(text)]
        if not complaint and any(_WITHDRAWS.search(row.text) for row in rows):
            in_force.clear()  # which one is the model's to judge; force none of them
        for kind, (_, topic) in _TOPICS.items():
            plain = [(row, hit) for row in rows if not _CONDITION.search(row.text) and (hit := _BANS[kind].search(row.text))]
            if len(topic.findall(text)) > len(plain) and not (complaint and not plain):
                in_force.pop(kind, None)
            elif plain and _binds(plain[-1][0], plain[-1][1].start()):
                in_force[kind] = plain[-1][0].text
        limits = [(row, hit) for row in rows if not _CONDITION.search(row.text) and (hit := _ANSWER_LENGTH.search(row.text))]
        if limits:
            row, hit = limits[-1]
            rest = text.replace(row.text, row.text[:hit.start()] + row.text[hit.end():], 1)
            if not (current and _ROOM.search(rest) or _MORE_ROOM.search(rest)) and _binds(row, hit.start()):
                in_force['length'] = (int(hit[1]), row.text)
            else:
                in_force.pop('length', None)
        elif not complaint and (_MORE_ROOM.search(text) or current and _ROOM.search(text)):
            in_force.pop('length', None)
    broken = []
    if 'table' in in_force and _has_table(answer):
        broken.append(in_force['table'])
    if 'emoji' in in_force and _EMOJI_CHAR.search(answer):
        broken.append(in_force['emoji'])
    if 'length' in in_force and _length(answer) > in_force['length'][0] * _LENGTH_SLACK:
        broken.append(in_force['length'][1])
    return list(dict.fromkeys(broken))


def correction_prompt(broken, language) -> str:
    quoted = '\n'.join('- ' + text for text in broken)
    if str(language or '').lower().startswith('zh'):
        return ('你上一条回答没有遵守用户明确提出的要求，已经撤回：\n' + quoted +
                '\n请重新完整回答原来的问题，并同时满足用户提过的所有要求。'
                '不要重复已经完成的操作，不要道歉，也不要提及这条指令。')
    return ('Your last answer broke instructions the learner had given, so it was withdrawn:\n' + quoted +
            '\nAnswer the original question again in full and meet every instruction the learner has given. '
            'Do not repeat finished operations, do not apologise, and do not mention this instruction.')
