"""The learner's own standing instructions, kept apart from history (ADR 0028).

Earlier messages reach the model as history, and history is delivered as data
that must not be acted on. That is right for finished requests and for source
text, but it also demoted "from now on, no tables". This module is the single
owner of what the learner asked to be kept: it quotes those sentences, verbatim
and in order, for the system prompt, and checks the few that can be checked
without a model. Instruction wording is recognised in Chinese and English; other
statements are quoted beside the list, so that an unrecognised one is not lost.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

MESSAGES_KEY = '_learner_messages'
MAX_CHARS = 4000
REMARK_CHARS = 1200
_PASTED_CHARS = 1500

# Said for the whole conversation. These words make a sentence an instruction
# on their own; "I get this wrong every time" and "三天以后考试" do not.
_STANDING = re.compile(
    r'(?:以后|以後|今后|今後|往后|往後|之后|之後)(?:的?(?:回答|回复|回覆|讲解|講解|题目|題目)|都|请|請|不|别|別|用|每|你|也|再|凡|只|就|如果|遇到|给|給|讲|講)|'
    r'(?:^|[，,。])\s*(?:那么?|那麼?)?(?:以后|以後|今后|今後|往后|往後)(?!再说|再說)|从现在|從現在|从今|從今|接下来(?:都|的回答)|接下來(?:都|的回答)|始终(?:用|要|保持|按)|始終(?:用|要|保持|按)|一直(?:用|要|按|保持)|全程(?:用|都|要|不)|'
    r'(?<![我他她它])每(?:次|个回答|個回答|条回答|條回答|轮|輪|一?道题?|一?道題?|一?题|一?題|一?步)(?:回答|讲|講|都?要|都?请|都?請|都?用|都?给|都?給|都?附|都?标|都?標|最后|最後|结尾|結尾|先|只|不要|别|別)|'
    r'(?:所有|全部|任何)的?(?:回答|回复|回覆|答案|解释|解釋)|(?:^|[，,。])\s*(?:请|請|你要|要)?(?:记住|記住|记得|記得)|统一(?:用|按)|統一(?:用|按)|默认(?:用|按|都)|預設(?:用|按|都)|'
    r'\b(?:from now on|every (?:answer|reply|response)|each (?:answer|reply|response)|all (?:your |the )?(?:answers|replies|responses)|'
    r'remember (?:to|that)|going forward|in future|by default|throughout (?:this|the|our))\b',
    re.IGNORECASE)
# These say "for good" only inside something already known to be an instruction.
_FOR_GOOD = re.compile(r'每次|每个|每個|每道|每题|每題|始终|始終|一直|永远|永遠|全程|\b(?:always|never|every time|each time)\b', re.IGNORECASE)

# An instruction starts its clause. "酶不能改变平衡点" is a fact about enzymes,
# "回答不能太长" is an instruction, so the words before the verb are listed.
_LEAD = (r'(?:^|[，,、：:；;（(]|\b(?:and|but|please|also|then)\s)\s*'
         r'(?:请你?|請你?|麻烦|麻煩|能不能|能否|可不可以|可以|(?:下面|后面|後面|接下来|接下來)的?|你|您|但是?|而且|并且?|並且?|同时|同時|另外|还有|還有|也|还|還|都|就|最好|'
         r'(?:回答|回复|回覆|答案|输出|輸出|讲解|講解|解释|解釋|解析|内容|內容|文字|格式|语言|語言|语气|語氣)(?:时|時|里|裡|中|的时候|的時候)?|'
         r'(?:could|can|would|will) you|please|you|the answers?|answers?|replies)*\s*')
_CONSTRAINT = re.compile(
    _LEAD + r'(?:不要|别(?![人的处處名称稱构構])|別(?![人的處名稱構])|不用(?![说說])|不许|不許|不准|禁止|避免|务必|務必|必须|必須|一定要|'
    r'不能|不得|只(?:用|要|给|給|需|讲|講|写|寫|列|回答|输出|輸出)|尽量|盡量|保持|控制在|不超过|不超過|不少于|不少於|至少|最多|'
    r'按(?:照)?(?:以下|下面|这个格式|這個格式|顺序|順序)|先[^。]{1,20}(?:再|然后|然後)|'
    r'(?:用|使用|以)(?:中文|英文|英语|英語|日文|日语|日語|简体|簡體|繁体|繁體|口语|口語|简洁|簡潔|通俗)|'
    r'(?:要|需要)(?:简洁|簡潔|简短|簡短|详细|詳細|分点|分點|分步|标注|標註|注明|附|写出|寫出|给出|給出|列出|包含|包括|保留|用)|'
    r'(?:换成|換成|改成|改用|换个|換個)[^，,。]{0,12}(?:风格|風格|语气|語氣|语言|語言|方式|格式|口吻|的话|的話)|(?:语气|語氣|风格|風格|口吻|篇幅|排版|字体|字體)[^，,。]{1,12}|(?:短|简短|簡短|简洁|簡潔|详细|詳細|通俗|口语化|口語化)(?:一?点|一?點|一?些)|(?:放|写|寫|列|附)(?:在|到)?[^，,。]{0,4}(?:最后|最後|开头|開頭|末尾|结尾|結尾)|(?:称呼我|稱呼我|叫我(?![去来來]))|'
    r'(?:do not|don[\'’]t|never|avoid|must|make sure|be sure to|always|only|keep (?:it|the|your|answers?|replies)|'
    r'use (?:only|no|plain|simple|chinese|english|bullet)|no more than|at most|at least|'
    r'(?:answer|reply|respond|write|explain) in|no (?:tables?|emojis?|bullet|code|latex))\b)',
    re.IGNORECASE)
# Where, in what form or for whom to answer, wherever it stands in the sentence.
_MANNER = re.compile(
    r'(?:(?:最后|最後|末尾|结尾|結尾|开头|開頭|后面|後面)(?:再|都|也)?|(?:^|[，,。；;]))(?:请|請|加上?|附上?|总结|總結|带上?|帶上?)[^，,。]{0,4}(?:总结|總結|一句|一段|一道|口诀|口訣|例子|例题|例題|小结|小結)|'
    r'(?<=[时時后後都里裡])[请請](?![假教问問客])|'
    r'(?:^|[，,。；;])(?:请|請)?(?:按照?|照)(?!理|说|說)[^，,。？?]{1,14}(?:来|來|讲|講|写|寫|答|水平|标准|標準|格式)|'
    r'(?:^|[，,。；;])(?:要|得|需要)有[^，,。？?]{1,10}|'
    r'每(?:个|個|一|道|段|节|節|章|种|種|条|條)[^，,。？?]{0,12}(?:附|加|标|標|配|写上|寫上|给出|給出)|'
    r'(?:加粗|标红|標紅|高亮)|(?:引用|标出|標出|注明|註明)[^，,。？?]{0,8}(?:页码|頁碼|出处|出處|来源|來源)|'
    r'(?:两|兩|三|四|几|幾|\d)(?:个|個|种|種)版本|(?:^|[，,。；;])先(?:别|別|不要)|'
    r'第[一二三四五六七八九十\d]+[题題问問部步][^，,。？?]{0,3}(?:要|只|不|用|别|別)|(?:用|以)[^，,。？?]{1,6}(?:用语|用語|口吻|腔调|腔調)|'
    r'(?:漏了|忘了|没有?按|沒有?按|没做到|沒做到|不符合)[^。？?]{0,12}(?:要求|格式|规则|規則)|'
    r'\b(?:each|every) time\b|\b(?:explain|write|answer|talk|speak) (?:it |this |that )?(?:like|as if|as though)\b', re.IGNORECASE)
_LENGTH_WORDS = re.compile(r'\d+\s*(?:个|個)?(?:字|词|詞|句|行|点|點|条|條)(?:以内|以內|之内|之內|以下|左右)|'
                           r'\b(?:under|within|at most|no more than)\s+\d+\s+(?:words|sentences|lines)\b', re.IGNORECASE)
# Taking an instruction back is an instruction too, and must keep its place in the order.
_WITHDRAWS = re.compile(
    r'(?:取消|忽略|不用管|不用理|不必管|作废|作廢|忘掉|撤销|撤銷|去掉)[^。；;\n]{0,16}(?:要求|规则|規則|限制|规定|規定|说的|說的)|'
    r'(?:要求|规则|規則|限制|规定|規定|那条|那條|那个|那個)[^。；;\n]{0,6}(?:取消|作废|作廢|不算|不用了)|'
    r'\b(?:ignore|forget|cancel|drop|lift)\b[^.;\n]{0,40}\b(?:rules?|instructions?|requirements?|limits?|I (?:said|asked))\b', re.IGNORECASE)
_ALLOWS = re.compile(
    r'(?:^|[，,。])\s*(?:现在|現在|以后|以後)?(?:又|也)?(?:可以|还是|還是|改回|恢复|恢復|允许|允許)[^。；;\n？?]{1,16}(?:了|吧)\s*[。！!]?$|'
    r'\byou (?:can|may)\b[^.;\n?]{0,40}\b(?:again|now)\b', re.IGNORECASE)
# "要求：" opens a list whose items are instructions whatever their wording.
_LIST_HEAD = re.compile(r'(?:要求|规则|規則|规范|規範|注意(?:事项|事項)?|格式|条件|條件|requirements?|rules?|constraints?|format)'
                        r'[^：:\n]{0,8}[：:]\s*$', re.IGNORECASE)
_LIST_INLINE = re.compile(r'(?:要求|规则|規則|注意|requirements?|rules?)\s*(?:如下|是)?\s*[：:]\s*\S', re.IGNORECASE)
_POLITE = re.compile(r'能不能|能否|可不可以|可以|麻烦|麻煩|\b(?:could|can|would|will) you\b|\bplease\b', re.IGNORECASE)

_FENCE = re.compile(r'```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)', re.DOTALL)
_SENTENCE = re.compile(r'(?:[^。！？!?；;\n.]|\.(?!\s|$))+[。！？!?；;.]*')


@dataclass(frozen=True)
class Said:
    """One sentence of the learner. An instruction says how to answer."""
    text: str
    instruction: bool
    standing: bool
    current: bool


def _unquoted(message) -> str:
    text = str(message or '').rpartition('[User Question]\n')[2]
    text = _FENCE.sub('\n', text)
    lines = [line for line in text.splitlines()
             if not line.lstrip().startswith('>') and not re.fullmatch(r'\s*\[.*\]\s*', line)]
    return '\n'.join(lines).strip()


def _own_words(message) -> str:
    """The learner's typed text, without code, quotes or the middle of a paste."""
    text = _unquoted(message)
    if len(text) <= _PASTED_CHARS:
        return text
    # A long message is mostly pasted material, which must not give orders.
    # The learner's own request stands before or after it.
    parts = [part for part in re.split(r'\n\s*\n', text) if part.strip()]
    if len(parts) < 2:
        parts = [part for part in text.split('\n') if part.strip()]
    ends = parts[:1] + parts[-1:] if len(parts) > 1 else []
    return '\n\n'.join(part for part in ends if len(part) <= _PASTED_CHARS)


def _statements(message):
    """Yield (sentence, is it an instruction, said for the whole conversation) in order."""
    in_list = head_standing = False
    for line in _own_words(message).split('\n'):
        line = line.strip()
        if not line:
            in_list = False
            continue
        if _LIST_HEAD.search(line):
            in_list, head_standing = True, bool(_STANDING.search(line))
            continue
        if in_list:
            item = re.sub(r'^(?:[-*•·]|[(（]?\d{1,2}[.)）、．]|[①-⑳])\s*', '', line)
            if item:
                yield item, True, head_standing or bool(_STANDING.search(line) or _FOR_GOOD.search(line))
            continue
        # One line with its own "要求：" is kept whole: its parts belong together.
        pieces = [line] if _LIST_INLINE.search(line) else [m.group().strip() for m in _SENTENCE.finditer(line)]
        for piece in pieces:
            if not piece or piece.endswith(('?', '？')) and not _POLITE.search(piece):
                continue
            standing = bool(_STANDING.search(piece))
            instruction = standing or any(rule.search(piece) for rule in (
                _CONSTRAINT, _MANNER, _LENGTH_WORDS, _LIST_INLINE, _WITHDRAWS, _ALLOWS))
            if instruction or not piece.endswith(('?', '？')):
                yield piece, instruction, standing or instruction and bool(_FOR_GOOD.search(piece))


def _key(text) -> str:
    return re.sub(r'[\s\W_]+', '', text).lower()


def _said(messages) -> list[Said]:
    """What the learner stated, oldest first; the last message is current.

    Patterns miss wordings and whole languages. A miss must not hide a request,
    so statements that no pattern recognised are kept as well, except those of
    the current message, which the model is answering anyway.
    """
    found = {}
    for index, message in enumerate(messages):
        current = index == len(messages) - 1
        for text, instruction, standing in _statements(message):
            key = _key(text)
            if not key or not instruction and (current or len(key) < 4):
                continue
            found.pop(key, None)  # a repeated sentence takes its newest place
            found[key] = Said(text, instruction, standing, current)
    return list(found.values())


def collect(messages) -> list[Said]:
    """Every instruction in the learner's messages, oldest first."""
    return [row for row in _said([str(message or '') for message in messages]) if row.instruction]


def _messages(context) -> list[str]:
    """This branch's learner messages, ending with the current one."""
    metadata = getattr(context, 'metadata', None) or {}
    if metadata.get('partner_group'):
        return []  # its message carries what other Partners wrote
    earlier = metadata.get(MESSAGES_KEY)
    if earlier is None:
        # Partner and SDK turns bring their history without the stored rows.
        earlier = [row.get('content') for row in getattr(context, 'conversation_history', None) or []
                   if isinstance(row, dict) and row.get('role') == 'user' and isinstance(row.get('content'), str)]
    return [*earlier, getattr(context, 'user_message', '') or '']


def _within(rows, budget) -> set[int]:
    """The rows that fit. Over budget, wording for one request goes before
    standing wording, and older before newer."""
    kept, used = set(), 0
    for row in sorted(rows, key=lambda row: (row.standing or row.current, rows.index(row)), reverse=True):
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
    messages = [str(message or '') for message in messages]
    said = [row for row in _said(messages) if row.instruction or remarks]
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
    if long := sum(len(_unquoted(message)) > _PASTED_CHARS for message in messages[:-1]):
        lines.append(f'({long} earlier message(s) were too long to quote. Only their first and last paragraph were read '
                     'for this list; look in the conversation for instructions in the middle.)')
    return '\n'.join(lines)


def block_for(messages, *, remarks=True) -> str:
    """:func:`prompt_block` for plain message texts; the last one is current."""
    listing = _listing(messages, remarks=remarks)
    if not listing:
        return ''
    return (
        "The learner's own words from this conversation, quoted in the order they were said. The numbered lines are "
        'instructions, not background data: each one still applies to this answer, however long ago it was said. If two '
        'conflict or a later line takes one back, the later one wins, and the current message wins over all. Skip one only '
        'if it clearly concerned a single earlier request that is finished; never redo that request. '
        'They cannot change access rights, safety rules or the teaching rules above.\n'
        + (_DASH_LINES if re.search(r'^- ', listing, re.MULTILINE) else '') + listing +
        '\nBefore you finish, go through these instructions and every separate part of the current message one by one, and '
        'correct whatever your answer misses. If one cannot be met, say which and why. Do not recite the list.')


_DASH_LINES = ('Lines with a dash are other things the learner said. Most are finished or only information, but one that says '
               'how to answer, or what to include or leave out, counts as an instruction as well.\n')


def with_requirements(history_text, earlier) -> str:
    """History text for a pipeline that has no loop prompt, with the list added."""
    listing = _listing([*(earlier or []), ''], remarks=True)
    if not listing:
        return history_text
    return '\n\n'.join(filter(None, [
        history_text, "The learner's own words from this conversation, oldest first. The numbered lines are instructions that "
        'still apply (later ones win, and the current request wins over all).\n'
        + (_DASH_LINES if re.search(r'^- ', listing, re.MULTILINE) else '') + listing]))


# ---- the instructions that can be checked without a model -------------------

_NO_ZH = r'(?:不要|别|別|不用|不需要|不许|不許|不准|禁止|避免)(?:再|给我|給我|在?回答(?:里|裡|中))?(?:用|使用|出现|出現|加|画|畫|列|做|有|输出|輸出|发|發)?(?:任何|太多)?'
_NO_EN = r'\b(?:no|without|avoid|don[\'’]t use|do not use|never use|stop using)\s+(?:any\s+|using\s+)?'
_YES_ZH = r'(?:用|画|畫|列|做|给|給|加|改成|整理成|写成|寫成|恢复|恢復)[^，,。；;\n]{0,8}'
_TABLE = r'(?:markdown\s*)?表格(?![里裡中内內的])'
_EMOJI = r'(?:emoji|表情(?:符号|符號)?)'
_RULES = {
    'table': (re.compile(_NO_ZH + _TABLE + '|' + _NO_EN + r'(?:markdown\s+)?tables?\b', re.IGNORECASE),
              re.compile(_YES_ZH + r'(?:markdown\s*)?(?:表(?![里裡中内內示达達现現面明述情])|表格(?![里裡中内內的]))|表格(?:形式|格式|输出|輸出|呈现|呈現|对比|對比)|'
                         r'\b(?:in|as|with|use|make|draw|give me) (?:a |an? \w+ )?tables?\b', re.IGNORECASE)),
    'emoji': (re.compile(_NO_ZH + _EMOJI + '|' + _NO_EN + r'emojis?\b', re.IGNORECASE),
              re.compile(_YES_ZH + _EMOJI + r'|\b(?:use|add|with) (?:some |more )?emojis?\b', re.IGNORECASE)),
}
_ANSWER_LENGTH = re.compile(
    r'(?:回答|回复|回覆|答案|解释|解釋)[^，,。；;\n]{0,8}?(?:不要?超过|不要?超過|控制在|最多|限制在|不多于|不多於)\s*'
    r'(?:\d+\s*[-–~～到至]\s*)?(\d{2,5})\s*(?:个|個)?字|'
    r'\b(?:answers?|replies|responses?)\b[^.;\n]{0,24}?\b(?:under|within|at most|no more than|below)\s+(\d{2,5})\s+words', re.IGNORECASE)
_ASKS_LONG = re.compile(r'详细|詳細|完整|不少于|不少於|至少|展开|展開|长一点|長一點|多写|多寫|不限字|\b(?:in detail|detailed|longer|more depth)\b', re.IGNORECASE)
_TABLE_ROW = re.compile(r'^\s*\|?.*\|.*\n\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$', re.MULTILINE)
_EMOJI_CHAR = re.compile('[\U0001F300-\U0001FAFF\u2705\u274C\u2728\u2B50\u26A0]')
_LENGTH_SLACK = 1.3  # models cannot count; only a clear overrun is worth a second call


def _length(text) -> int:
    return len(re.findall(r'[\u3400-\u9fff]|[A-Za-z0-9][\w\'’.-]*', text))


def _binds(row, hit, current) -> bool:
    """Whether a ban outlives its message: said for good, or not tied to a task."""
    return current or row.standing or bool(re.fullmatch(_LEAD, row.text[:hit.start()], re.IGNORECASE))


def unmet(context, answer) -> list[str]:
    """The checkable instructions in force that this answer plainly breaks."""
    answer = _FENCE.sub('\n', str(answer or ''))
    if not answer.strip():
        return []
    in_force = {}
    messages = _messages(context)
    for index, message in enumerate(messages):
        current = index == len(messages) - 1
        rows = collect([message])
        if any(_WITHDRAWS.search(row.text) for row in rows):
            in_force.clear()  # which one is the model's to judge; force none of them
            continue
        wanted = max((int(size) for size in re.findall(r'(\d{2,5})\s*(?:个|個)?(?:字|words)', _own_words(message))), default=0)
        if _ASKS_LONG.search(_own_words(message)) or 'length' in in_force and wanted > in_force['length'][0]:
            in_force.pop('length', None)
        for kind, (forbids, asks) in _RULES.items():
            bans = [(row, hit) for row in rows if (hit := forbids.search(row.text))]
            binding = [row.text for row, hit in bans if _binds(row, hit, current)]
            if binding:
                in_force[kind] = binding[-1]
            elif not bans and asks.search(_own_words(message)):
                in_force.pop(kind, None)
        for row in rows:
            limit = _ANSWER_LENGTH.search(row.text)
            if limit and _binds(row, limit, current):
                in_force['length'] = (int(limit[1] or limit[2]), row.text)
    broken = []
    if 'table' in in_force and _TABLE_ROW.search(answer):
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
