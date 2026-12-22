"""Answers may only claim a lookup that this turn really performed (ADR-0024).

The ledger is written from successful tool results, never from model prose. The
rules below read the finished answer and the learner's question and name the
evidence that is missing. The loop that ran the turn asks for one correction
and adds the server-written note: ``harness_turn`` for chat and reading,
``agent_loop`` for mastery. The classroom gets its note through the portal.
Claim wording is recognised in Chinese and English.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

MATERIAL, WEB, ANY = 'material', 'web', 'any'

# What a successful call proves. A tool that is not listed (MCP, exec, a
# subagent) may have read anything, so it is accepted for every claim.
_MATERIAL_TOOLS = frozenset({
    'read', 'grep', 'read_image', 'read_document', 'read_document_image', 'read_file', 'read_source',
    'read_material', 'search_material', 'view_figure', 'rag', 'kb_files', 'obsidian_read',
    'obsidian_search', 'marginnote_read', 'marginnote_search', 'ima_read', 'ima_note_search',
    'workspace_read', 'workspace_search', 'workspace_document_read', 'workspace_document_image',
    # classroom (OpenMAIC)
    'extract_material', 'read_scene', 'read_stage', 'read_stage_outline', 'grep_stage', 'read_classroom',
    'read_chat', 'search_chats',
})
_WEB_TOOLS = frozenset({'web_search', 'web_fetch', 'fetch_url', 'paper_search', 'github'})
# These look something up, but do not show what a document or page says.
_LOOKUP_ONLY = frozenset({
    'glob', 'list_dir', 'catalog_workspace', 'workspace_list', 'list_notebook', 'obsidian_list',
    'marginnote_list', 'ima_list', 'reading_list_tabs', 'material_outline', 'read_memory',
    'learning_status', 'read_task_progress', 'job_list', 'document_queue', 'present',
    'list_materials', 'list_scenes', 'list_folder_stages', 'list_voices', 'search_classrooms', 'wb_read',
    'render_scene_preview',
})
# Planning, writing, asking and loading tools prove nothing about a source.
_NO_EVIDENCE = frozenset({
    'todo_write', 'write', 'edit', 'write_file', 'edit_file', 'write_note', 'write_memory',
    'save_task_progress', 'learning_records', 'learning_update', 'ask_user', 'ask_user_question',
    'exit_plan_mode', 'load_harness_tools', 'load_tools', 'load_workspace_dependencies',
    'surface_tools', 'invoke_surface_tool', 'read_surface_context', 'read_skill', 'job_kill',
    'document_engine_status', 'prepare_documents', 'workspace_document_prepare', 'workspace_present',
    'workspace_export', 'reader_goto', 'reader_annotate', 'reading_switch_tab', 'send_message',
    'brainstorm', 'reason', 'cron',
    # classroom (OpenMAIC); a child teacher reports its own lookups separately
    'call_agent', 'teacher', 'cue_user', 'close_session', 'request_parent_input', 'spotlight', 'set_roster',
    'wait_for_materials', 'use_material_media', 'edit_deck', 'duplicate_scene', 'rename_stage',
    'move_to_folder', 'register_voice', 'clip_audio',
})
_NO_EVIDENCE_PREFIXES = ('mastery_', 'wb_', 'create_', 'generate_', 'patch_')


def evidence_of(tool_name, result='') -> frozenset:
    """The kinds of claim one successful call of this tool can support."""
    name = str(tool_name or '')
    if name == 'exec' and str(result or '').lstrip().startswith(('{"status":"failed"', '{"status":"cancelled"')):
        return frozenset()  # exec reports a failed run in its result, not as a tool error
    if name in _LOOKUP_ONLY:
        return frozenset({ANY})
    if not name or name in _NO_EVIDENCE or name.startswith(_NO_EVIDENCE_PREFIXES):
        return frozenset()
    if name in _MATERIAL_TOOLS:
        return frozenset({ANY, MATERIAL})
    if name in _WEB_TOOLS:
        return frozenset({ANY, WEB})
    return frozenset({ANY, MATERIAL, WEB})


_QUESTION_MARK = '[User Question]\n'
_SUPPLIED = re.compile(r'^\[(?:Attached Documents|Book Context|Notebook Context|Question Bank Context|'
                       r'Workspace Context)\]', re.MULTILINE)
_PASTED_CHARS = 400


def split_question(message) -> tuple[str, bool]:
    """Return (the learner's own words, whether source text came with them)."""
    text = str(message or '')
    before, mark, question = text.rpartition(_QUESTION_MARK)
    if not mark:
        question = text
    return question.strip(), bool(_SUPPLIED.search(before)) or len(question) > _PASTED_CHARS


_DOC = (r'(?:文件|文档|文檔|檔案|资料|資料|讲义|講義|课件|課件|教材|课本|課本|原文|附件|笔记|筆記|'
        r'PDF|Word|PPT)')
_EN_DOC = r'(?:files?|documents?|attachments?|slides?|textbook|handouts?|lecture notes|materials?|pdf|source code)'

_CLAIMS = tuple((kind, re.compile(pattern, re.IGNORECASE)) for kind, pattern in (
    (WEB, r'(?:联网|聯網|网上|網上)[^，,]{0,6}(?:结果|結果|资料|資料)[^，,]{0,4}(?:显示|顯示|表明|来看|來看)'),
    (WEB, r'(?:我|已|刚|剛)[^，,]{0,6}(?:联网|聯網|上网|上網|在网上|在網上)[^，,]{0,4}(?:查|搜|核)'),
    (WEB, r'(?:根据|根據|依据|依據|按照|据)[^，,]{0,6}(?:联网|聯網|官网|官網|网上|網上)'),
    (WEB, r'\b(?:I|I\'ve|I have)\s+(?:just\s+)?(?:searched|googled|browsed)\b'),
    (WEB, r'\b(?:according to|based on)\s+(?:the\s+|my\s+)?(?:web|online|internet)\b'),
    (WEB, r'\b(?:web|online) search results (?:show|indicate|confirm|say)'),
    (MATERIAL, r'(?:根据|根據|依据|依據|按照|按|据|參照|参照|对照|對照)[^，,。]{0,14}' + _DOC),
    (MATERIAL, r'(?:我|已)[^，,。]{0,5}(?:读|讀|看|查看|打开|打開|翻阅|翻閱|查阅|查閱|浏览|瀏覽)(?:了|过|過|完)[^，,。]{0,14}' + _DOC),
    (MATERIAL, r'已(?:经|經)?(?:阅读|閱讀|读取|讀取|查看|查阅|查閱|通读|通讀)'),
    (MATERIAL, _DOC + r'(?:中|里|裡|裏|内|內|上)?(?:明确|明確|也|就)?(?:写道|寫道|写着|寫著|提到|指出|显示|顯示|记载|記載|说明|說明|规定|規定)'),
    (MATERIAL, r'\b(?:according to|based on|as (?:stated|shown|described) in)\s+(?:the|your|this)\s+(?:[\w-]+\s+){0,3}?' + _EN_DOC + r'\b'),
    (MATERIAL, r'\b(?:I|I\'ve|I have)\s+(?:just\s+|now\s+|already\s+)?(?:read|reviewed|opened|looked (?:at|through))\s+(?:through\s+)?(?:the|your|this|all)\b'),
    (MATERIAL, r'\b(?:the|your|this)\s+(?:[\w-]+\s+)?' + _EN_DOC + r'\s+(?:says?|states?|shows?|mentions?|confirms?)\b'),
    # A page or line locator reads as a checked citation.
    (MATERIAL, r'(?:》|见|見|参见|參見|出自|来源|來源|教材|课本|課本|讲义|講義|原文)[^，,。\n]{0,20}第\s*\d+\s*(?:[-–—~至到]\s*\d+\s*)?(?:页|頁|行)'),
    (MATERIAL, r'\(\s*(?:[^()\n]{0,60},\s*)?pp?\.\s*\d+(?:\s*[-–]\s*\d+)?\s*\)'),
    # A search may also have been a local one, so any lookup supports these.
    (ANY, r'(?:搜索|搜尋|检索|檢索)[^，,]{0,2}(?:结果|結果)[^，,]{0,4}(?:显示|顯示|表明|来看|來看)'),
    (ANY, r'(?:根据|根據|依据|依據|按照|据)[^，,]{0,6}(?:搜索|搜尋|检索|檢索)'),
    (ANY, r'\bsearch results (?:show|indicate|confirm|say)|\b(?:according to|based on)\s+(?:the\s+|my\s+)?search\b'),
    (ANY, r'(?:已|已经|已經|经|經|经过|經過)(?:多方|仔细|仔細|逐一|逐项|逐項|全部|交叉|我)?(?:核实|核實|查证|查證|核对|核對|求证|求證|查验|查驗)'),
    (ANY, r'我[^，,。]{0,6}(?:核实|核實|查证|查證|核对|核對|查询|查詢|验证|驗證|检索|檢索|查|搜)(?:了|过|過|到|完)'),
    (ANY, r'(?:查询|查詢|查证|查證|核实|核實|检索|檢索)(?:结果|結果)?(?:显示|顯示|表明|发现|發現|确认|確認)'),
    (ANY, r'\b(?:I|I\'ve|I have)\s+(?:just\s+|now\s+|already\s+|double-?\s?)*(?:checked|verified|confirmed|looked (?:it|this|that|them) up|cross-checked|fact-checked)\b'),
    (ANY, r'(?:^|[*_✅(\s])verified(?:\s+(?:against|from|with|answer|information)\b|\s*[:：✅])'),
))

# A sentence that denies, plans, asks or advises is not a claim.
_NOT_DONE = re.compile(
    r'没|沒|未|无法|無法|不能|并非|並非|不是|尚|如果|若|假如|要是|需要|需先|应该|應該|应当|應當|'
    r'建议|建議|请|請|可以|可先|能否|是否|将|將|会先|會先|等我|待我|让我|讓我|接下来|接下來|你可|您可|'
    r'\b(?:not|never|no|cannot|can\'t|couldn\'t|haven\'t|hasn\'t|didn\'t|unable|without|if|unless|once|'
    r'should|please|would|could|will|let me|until|before|after|when)\b', re.IGNORECASE)
# "I checked your answer" speaks of what the learner just sent, not of a source.
_ABOUT_LEARNER = re.compile(
    r'(?:你|您)(?:的|刚才|剛才|上次|这|這|写|寫)[^，,。]{0,8}(?:答案|作答|回答|解答|解法|计算|計算|推导|推導|代码|代碼|进度|進度|选择|選擇)|'
    r'\byour (?:[\w-]+ )?(?:answers?|progress|solution|work|calculation|code|reasoning)\b', re.IGNORECASE)
_SENTENCE = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]*')
_FENCE = re.compile(r'```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)', re.DOTALL)
_INLINE = re.compile(r'`([^`\n]*)`')
_QUOTE = re.compile(r'^\s*>.*$', re.MULTILINE)

# A bare verb such as 搜索 is often the topic ("explain binary search"), so it
# counts only as an instruction: after a request word, or with 一下.
_DO = r'(?:帮我|幫我|帮忙|幫忙|麻烦|麻煩|请你?|請你?|去|再|先|^)\s*(?:先|再|去|仔细|仔細|重新)?'
_NOT_TOPIC = r'(?!索|尋|引擎|算法|演算法|练习|練習|策略|增强|增強|系统|系統|语句|語句|优化|優化|空间|空間|树|樹)'
_ASKS_WEB = re.compile(
    r'(?:联网|聯網|上网|上網|网上|網上)[^，,。]{0,6}(?:查|搜|找|核)|'
    r'\b(?:search|check|look)\b[^.?!\n]{0,20}\b(?:web|online|internet)\b|\bgoogle (?:it|this|that|for)\b',
    re.IGNORECASE | re.MULTILINE)
_FILE_NAME = r'\.(?:pdf|docx?|pptx?|xlsx?|md|txt|csv|py|js|ts|json)\b'
_ASKS_MATERIAL = re.compile(
    r'(?:阅读|閱讀|读|讀|打开|打開|查看|看看|看下|看一下|根据|根據|依据|依據|按照|结合|結合|参考|參考|总结|總結)'
    r'[^，,。？?]{0,16}(?:' + _DOC + r'|' + _FILE_NAME + r')|'
    r'\b(?:read|open|check|summari[sz]e|according to|based on)\b[^.?!\n]{0,40}'
    r'(?:\b' + _EN_DOC + r'\b|' + _FILE_NAME + r')',
    re.IGNORECASE)
_ASKS_ANY = re.compile(
    r'(?:查|查询|查詢|查证|查證|核实|核實|检索|檢索|求证|求證)一下|查一查|查查|搜(?:索|尋)?一[下搜]|搜搜|'
    + _DO + r'搜(?:索|尋)?' + _NOT_TOPIC + r'|'
    + _DO + r'(?:查询|查詢|查证|查證|核实|核實|检索|檢索|求证|求證)' + _NOT_TOPIC + r'|'
    r'\b(?:look (?:it|this|that) up|fact-?check)\b|(?:^|\b(?:please|and|then|to)\s+)verify\b',
    re.IGNORECASE | re.MULTILINE)
# "Do not search, just answer" asks for the opposite.
_ASKS_NO_LOOKUP = re.compile(
    r'(?:不要|不用|不必|无需|無需|不需要|别|別)[^，,。]{0,6}(?:查|搜|检索|檢索|联网|聯網|上网|上網|读|讀|打开|打開|看)|'
    r'\b(?:do not|don\'t|without|no need to)\b[^.?!\n]{0,20}\b(?:search|look|brows|read|open|check|verify)', re.IGNORECASE)
# Proofreading works on text the learner already gave.
_PROOFREADS = re.compile(r'错别字|錯別字|语法|語法|拼写|拼寫|病句|\b(?:grammar|spelling|typos?)\b', re.IGNORECASE)
# "Write a script that reads a CSV file" and "how do I open a file" need no file.
_ABOUT_CODE = re.compile(
    r'(?:写|寫|编写|編寫|实现|實現|生成)[^，,。？?]{0,16}(?:代码|代碼|程序|程式|脚本|腳本|函数|函數)|'
    r'(?:代码|代碼|程序|程式|脚本|腳本|函数|函數)[^，,。？?]{0,6}(?:怎么写|怎麼寫|如何写|如何寫)|'
    r'(?:如何|怎么|怎麼|怎样|怎樣)[^，,。？?]{0,16}(?:读|讀|打开|打開|查看)|'
    r'\b(?:write|create|implement|show)\b[^.?!\n]{0,40}\b(?:code|script|function|program|snippet)\b|'
    r'\bhow (?:do|can|to|would)\b[^.?!\n]{0,20}\b(?:read|open|check)\b', re.IGNORECASE)
# The learner wants prose written for them; its "I verified" is not the tutor's.
_WRITES_PROSE = re.compile(r'(?:写|寫|翻译|翻譯|改写|改寫|润色|潤色|扩写|擴寫|仿写|仿寫)|'
                           r'\b(?:write|draft|translate|rewrite|proofread|polish)\b', re.IGNORECASE)
_ADMITS = re.compile(
    r'(?:没有|沒有|没|沒|未能?|无法|無法|不能|尚未)[^，,。！？!?\n]{0,14}(?:查|搜|检索|檢索|联网|聯網|核实|核實|读|讀|打开|打開|访问|訪問|找到|看到|收到)|'
    r'(?:凭|憑|来自|來自|基于|基於)[^，,。\n]{0,10}(?:已有知识|已有知識|自身知识|自身知識|自身的知识|记忆|記憶)|'
    r'\b(?:have not|haven\'t|did not|didn\'t|could not|couldn\'t|cannot|can\'t|unable to|was not able to)\b'
    r'[^.!?\n]{0,40}\b(?:search|look|read|open|access|verify|check|find|browse|see)|'
    r'\bfrom (?:general|my own|my training) knowledge\b|\bunverified\b', re.IGNORECASE)


def _prose(answer) -> str:
    text = _FENCE.sub('\n', str(answer or ''))
    return _QUOTE.sub('', _INLINE.sub(r'\1', text))


def _checks_learner(sentence, hit) -> bool:
    """Whether the thing this claim checked is the learner's own work."""
    before = re.split(r'[，,]', sentence[:hit.start()])[-1]
    rest = re.split(r'[，,]', sentence[hit.end():])
    clause = before + hit.group() + rest[0]
    if not (before + rest[0]).strip() and len(rest) > 1:
        clause += rest[1]  # "经核对，你的答案正确": the object follows the comma
    return bool(_ABOUT_LEARNER.search(clause))


def _claimed(answer, *, writing=False):
    needs = set()
    for match in _SENTENCE.finditer(_prose(answer)):
        sentence = match.group()
        if sentence.rstrip().endswith(('?', '？')):
            continue
        for kind, pattern in _CLAIMS:
            if kind in needs or (writing and kind == ANY):
                continue
            for hit in pattern.finditer(sentence):
                # Only wording in or just before the claim can turn it around.
                clause = re.split(r'[，,]', sentence[:hit.start()])[-1][-24:] + hit.group()
                if not _NOT_DONE.search(clause) and not (kind == ANY and _checks_learner(sentence, hit)):
                    needs.add(kind)
                    break
    return needs


def _requested(question):
    if _ASKS_NO_LOOKUP.search(question) or _PROOFREADS.search(question):
        return set()
    needs = set()
    if _ASKS_WEB.search(question):
        needs.add(WEB)
    if _ASKS_MATERIAL.search(question) and not _ABOUT_CODE.search(question):
        needs.add(MATERIAL)
    if not needs and _ASKS_ANY.search(question):
        needs.add(ANY)
    return needs


def missing_evidence(question, answer, evidence, *, supplied=False, earlier=frozenset()) -> str:
    """Name the evidence this answer needs and does not have, or return ''.

    ``evidence`` is what this turn's successful tools prove. ``supplied`` means
    source text or images came with the question. ``earlier`` is what previous
    turns of the conversation read: a learner asks many questions about one
    document, so it still supports statements about materials. It never
    supports a fresh lookup or a claim to have verified something.
    """
    answer = str(answer or '')
    if not answer.strip():
        return ''
    question = str(question or '')
    have = set(evidence)
    if supplied:
        have.update((MATERIAL, ANY))
    if MATERIAL in earlier:
        have.add(MATERIAL)
    needs = _claimed(answer, writing=bool(_WRITES_PROSE.search(question)))
    asks_back = len(answer) <= 300 and answer.rstrip().endswith(('?', '？'))
    if not asks_back and not _ADMITS.search(_prose(answer)):
        needs |= _requested(question)
    missing = needs - have
    return next((kind for kind in (MATERIAL, WEB, ANY) if kind in missing), '')


async def _earlier_evidence(session_id):
    """What earlier turns of this conversation read, from their stored tool results."""
    kinds = set()
    try:
        from deeptutor.services.session import get_session_store
        for row in await get_session_store().get_messages(session_id):
            for event in row.get('events') or []:
                metadata = event.get('metadata') or {}
                if event.get('type') == 'tool_result' and metadata.get('call_state') != 'error':
                    kinds |= evidence_of(metadata.get('tool_name') or metadata.get('tool'), event.get('content'))
    except Exception as exc:
        # Without a readable history the answer has to stand on this turn alone.
        logger.debug('Earlier tool results unavailable (%s)', type(exc).__name__)
    return kinds


async def missing_for_turn(context, answer, evidence, *, supplied=False) -> str:
    """:func:`missing_evidence` for a DeepTutor turn, with its question and history."""
    question, in_message = split_question(getattr(context, 'user_message', ''))
    supplied = supplied or in_message
    if not missing_evidence(question, answer, evidence, supplied=supplied):
        return ''
    # Read the stored history only for an answer that would be sent back.
    earlier = await _earlier_evidence(getattr(context, 'session_id', ''))
    return missing_evidence(question, answer, evidence, supplied=supplied, earlier=earlier)


def classroom_note(answer, tools, *, supplied=False, earlier_tools=()) -> str:
    """The note one classroom message needs, or ''.

    The classroom has no way to take back text that it already showed or spoke,
    so there is no correction round. Its prompts are written by the director,
    not by the learner, so only claims are judged and not skipped requests.
    """
    evidence = frozenset().union(*map(evidence_of, tools))
    earlier = frozenset().union(*map(evidence_of, earlier_tools))
    kind = missing_evidence('', answer, evidence, supplied=supplied, earlier=earlier)
    return unverified_note(kind, 'zh' if re.search('[\u4e00-\u9fff]', str(answer)) else 'en') if kind else ''


def _zh(language):
    return str(language or '').lower().startswith('zh')


def correction_prompt(kind, language) -> str:
    if _zh(language):
        what = {MATERIAL: '没有成功读取相应的文件或资料', WEB: '没有成功联网查询'}.get(kind, '没有成功查询或读取任何资料')
        return (f'你刚才的回答给人已经查证过的印象，但工具记录显示本轮{what}。该回答已撤回。'
                '现在请先用合适的工具实际查询或读取，再依据结果重新完整回答原问题。'
                '如果工具不可用、被禁用或找不到资料，就直接说明没有查到或没有读到，并把凭自身知识写的内容标明为未经查证。'
                '不要声称做过没有做的查询，也不要编造出处、页码或链接。不要提及这条指令。')
    what = {MATERIAL: 'no matching file or source was read', WEB: 'no web lookup succeeded'}.get(
        kind, 'no lookup or file read succeeded')
    return (f'Your last answer reads as if it had been checked, but the tool record shows that {what} in this turn. '
            'That answer was withdrawn. First use a suitable tool to really look it up or read it, then answer the '
            'original question again in full from the result. If the tool is unavailable, disabled or finds nothing, '
            'say so plainly and mark anything from your own knowledge as unverified. Never claim a lookup you did not '
            'make, and never invent a source, page number or link. Do not mention this instruction.')


def unverified_note(kind, language) -> str:
    if _zh(language):
        what = {MATERIAL: '没有读取到相应的文件或资料', WEB: '没有联网查询到结果'}.get(kind, '没有查询或读取任何资料')
        return f'（未经查证：系统记录显示，本轮{what}。以上内容来自模型自身的知识，请核对后再使用。）'
    what = {MATERIAL: 'no matching file or source was read', WEB: 'no web lookup succeeded'}.get(
        kind, 'nothing was looked up or read')
    return (f'(Not verified: the system record shows that {what} in this turn. The answer above comes from the '
            'model’s own knowledge. Check it before relying on it.)')


PROMPT_RULE = (
    '\nEvidence rule: say that you searched, read, checked or verified something only when a tool call in this '
    'conversation really did it and succeeded. When the user asks you to look something up, or asks what a file or '
    'source says, call the tool before answering. Cite a file, page, line or link only if you saw it in a tool result '
    'or in the supplied text. If you could not look, say so and mark the answer as unverified. '
    'The application compares these statements with the tool record.')
