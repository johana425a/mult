"""Answers may only claim a lookup that this turn really performed (ADR-0024).

The ledger is written from successful tool results, never from model prose. The
rules below read the finished answer and the learner's question and name the
evidence that is missing. The loop that ran the turn asks for one correction
and adds the server-written note: ``harness_turn`` for chat and reading,
``agent_loop`` for mastery. The classroom gets its note through the portal, and
a quiz (``agents/question/pipeline``) asks when it had nothing to go by.
Claim wording is recognised in Chinese and English. ``learner_record`` holds the
rules for the learner's own state, progress and wrong answers.
"""
from __future__ import annotations

import logging
import re

from integration import evidence_text, learner_record

logger = logging.getLogger(__name__)

MATERIAL, WEB, RAN, ANY = 'material', 'web', 'ran', 'any'
# A tool was called, something was written, a file or page was made, a document
# was put on screen. None of these looks anything up, but each makes plain
# statements about that work true.
TOOL, WROTE, MADE, SHOWN = 'tool', 'wrote', 'made', 'shown'
_NOTED = 'noted:'  # a part of the learner's record that this turn wrote
_IN_VAIN = 'in-vain:'  # a kind of source that this turn tried to open and could not

# What a successful call proves. A tool that is not listed (MCP, exec, a
# subagent) may have read anything, so it is accepted for every claim.
_MATERIAL_TOOLS = frozenset({
    'read', 'grep', 'read_image', 'read_document', 'read_document_image', 'read_file', 'read_source',
    'read_note', 'read_material', 'search_material', 'view_figure', 'rag', 'kb_files', 'obsidian_read',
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
    'read_task_progress', 'job_list', 'document_queue', 'present',
    'list_materials', 'list_scenes', 'list_folder_stages', 'list_voices', 'search_classrooms', 'wb_read',
    'render_scene_preview',
})
# Planning, writing, asking and loading tools prove nothing about a source.
_NO_EVIDENCE = frozenset({
    'todo_write', 'write', 'edit', 'write_file', 'edit_file', 'write_note', 'write_memory',
    'save_task_progress', 'learning_update', 'ask_user', 'ask_user_question',
    'exit_plan_mode', 'load_harness_tools', 'load_tools', 'load_workspace_dependencies',
    'surface_tools', 'invoke_surface_tool', 'read_surface_context', 'read_skill', 'job_kill',
    'document_engine_status', 'prepare_documents', 'workspace_document_prepare', 'workspace_present',
    'workspace_export', 'reader_goto', 'reader_annotate', 'reading_switch_tab', 'send_message',
    'brainstorm', 'reason', 'cron', 'imagegen', 'videogen',
    # classroom (OpenMAIC); a child teacher reports its own lookups separately
    'call_agent', 'teacher', 'cue_user', 'close_session', 'request_parent_input', 'spotlight', 'set_roster',
    'wait_for_materials', 'use_material_media', 'edit_deck', 'duplicate_scene', 'rename_stage',
    'move_to_folder', 'register_voice', 'clip_audio',
})
_NO_EVIDENCE_PREFIXES = ('mastery_', 'wb_', 'create_', 'generate_', 'patch_')
# What the tutor says about the result of these, it knows from making it.
_WRITING_TOOLS = frozenset({'todo_write', 'write_memory', 'save_task_progress', 'learning_update', 'reader_annotate', 'rename_stage'})
_MAKING_TOOLS = frozenset({'imagegen', 'videogen', 'write', 'edit', 'write_file', 'edit_file', 'write_note', 'workspace_export', 'edit_deck', 'duplicate_scene'})
_MAKING_PREFIXES = ('create_', 'generate_', 'patch_')
_SHOWING_TOOLS = frozenset({'imagegen', 'videogen', 'present', 'workspace_present', 'reader_goto', 'reading_switch_tab', 'reader_annotate'})


def evidence_of(tool_name, result='') -> frozenset:
    """The kinds of claim one successful call of this tool can support."""
    name = str(tool_name or '')
    if not name:
        return frozenset()
    did = {TOOL}
    if name in _WRITING_TOOLS:
        did.add(WROTE)
    if name in _MAKING_TOOLS or name.startswith(_MAKING_PREFIXES):
        did |= {WROTE, MADE}
    if name in _SHOWING_TOOLS:
        did.add(SHOWN)
    did.update(_NOTED + kind for kind in learner_record.written_by(name))
    if name == 'exec' and str(result or '').lstrip().startswith(('{"status":"failed"', '{"status":"cancelled"')):
        pass  # exec reports a failed run in its result, not as a tool error
    elif name in learner_record.TOOLS:
        did |= learner_record.TOOLS[name] | {ANY}
    elif name in _LOOKUP_ONLY:
        did.add(ANY)
    elif name in _NO_EVIDENCE or name.startswith(_NO_EVIDENCE_PREFIXES):
        pass
    elif name in _MATERIAL_TOOLS:
        did |= {ANY, MATERIAL}
    elif name in _WEB_TOOLS:
        did |= {ANY, WEB}
    elif name == 'calculate':
        did.add(RAN)  # "I worked it out with a calculator": it opened no source
    else:
        did |= {ANY, MATERIAL, WEB, RAN, WROTE, MADE, SHOWN}
    return frozenset(did)


def tried_in_vain(tool_name) -> frozenset:
    """The kind of source that this failed call was meant to open."""
    return frozenset(_IN_VAIN + kind for kind, tools in ((WEB, _WEB_TOOLS), (MATERIAL, _MATERIAL_TOOLS))
                     if tool_name in tools)


_QUESTION_MARK = '[User Question]\n'
_ATTACHED = re.compile(r'^\[(?:Attached Documents|Book Context|Notebook Context|Question Bank Context|'
                       r'Workspace Context)\]', re.MULTILINE)


# The manifest of attached sources: a preview that ends in "…" was cut.
_PREVIEW = re.compile(r"^  preview: (.*?)['\"]?$", re.MULTILINE)
# The longest attachment that chat shows in full (MANIFEST_WHOLE_CHARS in source_inventory).
_PREVIEW_CHARS = 6000
_SELECTED = re.compile(r"^\[(?:Learner's exact selection|Selected passage)\]", re.MULTILINE)
_REMEMBERED = ((learner_record.STATUS, re.compile(r'\S')),
               (learner_record.MASTERY, re.compile(r'掌握|熟练|薄弱|master|proficien|weak', re.IGNORECASE)),
               (learner_record.MISTAKES, re.compile(r'错|mistake|wrong|error', re.IGNORECASE)))


def split_question(message) -> tuple[str, bool]:
    """Return (the learner's own words, whether source text was attached to them)."""
    text = str(message or '')
    before, mark, question = text.rpartition(_QUESTION_MARK)
    if not mark:
        question = text
    return question.strip(), bool(_ATTACHED.search(before))


# All patterns are written in simplified characters; see ``evidence_text``.
_DOC = (r'(?:文件(?!名|夹|系统|格式|类型|扩展|头|流|权限|描述符|指针)|文档|档案|资料|讲义|课件|教材|课本|教科书|原文|全文|附件|笔记|论文|文献|综述|知识库|大纲|考纲|指南|'
        r'(?:上传|发来|提供|给出?|发)的(?:截图|图片|照片)|PDF|Word|PPT)')
_SITE = r'(?:网站|网页(?!文件|代码|源码|标题)|链接|官网|网址|公告)'
_PEDIA = r'(?:维基百科|百度百科|知网|Wikipedia|PubMed|Google Scholar)'
_EN_DOC = (r'(?:files?|documents?|attachments?|slides?|textbooks?|handouts?|notes|materials?|pdfs?|source code|papers?|'
           r'articles?|chapters?|readme|knowledge base|docs|documentation|syllabus|guidelines?|images?|screenshots?)')
_FILE_NAME = r'[\w.\-]*\w\.(?:pdf|docx?|pptx?|xlsx?|md|txt|csv|py|js|ts|json|ipynb|html?)\b'
_I = r'\b(?:i|i\'ve|i have)\s+(?:just\s+|now\s+|also\s+|already\s+|have\s+|double-?\s?)*'
_ON = r'[^，,。]'
# "Following our discussion, I put it into a document": the document is the result.
_BASIS = r'(?:(?!(?:整理|写|做|改|汇总|总结|转换?)成|写入|写进|存[到入进]|[放收记加][进入]|保存|更新了|修改了|生成了|创建了)[^，,。])'
_SHOWS = r'(?:显示|表明|证实|来看|得知|可知|可见)'
_FOR_YOU = r'(?:我|已|刚|[为帮替][你您])'
_LOOKED = r'(?:查|搜|搜索|搜寻|检索|查询|查找|核实|核查)'

_CLAIMS = tuple((kind, re.compile(pattern, re.IGNORECASE)) for kind, pattern in (
    (WEB, rf'(?:联网|网上|网络(?:搜索|检索|查询)){_ON}{{0,6}}(?:结果|资料|信息|消息|内容){_ON}{{0,4}}{_SHOWS}'),
    (WEB, rf'(?:我|已|刚){_ON}{{0,6}}(?:联网|上网|[在从]网上){_ON}{{0,4}}(?:查|搜|核|检索|找)'),
    (WEB, rf'(?:通过|经过?|经由)(?:联网|上网|网上|网络|在线){_LOOKED}'),
    (WEB, rf'(?:根据|依据|按照|据|从){_ON}{{0,10}}(?:联网|官网|官方网站|网上)(?!{_ON}{{0,8}}为准)'),
    (WEB, r'(?<!以)(?:官网|官方网站)(?:上|中|的|目前|最新|公告|通知|明确|已经?)*(?:显示|公布了?(?!的)|写着?|说|给出|标明|列出|指出|介绍)'
          rf'(?!{_ON}{{0,8}}为准)'),
    (WEB, rf'(?:我|已){_ON}{{0,4}}(?:访问|打开|点开|浏览|查看|看)(?:了|过|完){_ON}{{0,6}}{_SITE}|'
          rf'^\s*(?:看|查|翻|访问|浏览)(?:了|过|完)(?:一下)?{_ON}{{0,6}}{_SITE}(?!{_ON}*后)|(?:来自|源自|取自|摘自){_ON}{{0,6}}{_SITE}'),
    (WEB, rf'(?:根据|依据|按照|据|查了?|看了?){_ON}{{0,4}}{_PEDIA}|{_PEDIA}{_ON}{{0,8}}(?:显示|写|说|指出|记载|提到|给出)|'
          rf'\baccording to {_PEDIA}|{_PEDIA}\s+(?:says?|states?|shows?|lists?|confirms?)\b|' + _I + rf'(?:checked|searched|read|consulted)\s+{_PEDIA}'),
    (WEB, r'[在从](?:官网|网上|网站)上?(?:看到|查到|找到|搜到|发现)'),
    (WEB, _I + r'(?:searched|googled|browsed)\b|' + _I + r'(?:did|ran|made|done)\s+(?:a\s+)?(?:[\w-]+\s+)?(?:web|online|internet)\s+search\b|'
          + _I + r'(?:searched|looked|checked|found|read)\b[^.?!\n]{0,20}\bonline\b'),
    (WEB, _I + r'(?:checked|opened|read|visited|followed)\s+(?:the|your|that|this)\s+(?:[\w-]+\s+)?(?:website|web ?page|page|site|link|url)\b'),
    (WEB, r'\b(?P<done>after|by|from|upon)\s+(?:searching|browsing|checking)\s+(?:the\s+)?(?:web|internet|online)\b|'
          r'\b(?:based on|according to|per)\s+(?:the\s+|my\s+|a\s+)?(?:[\w-]+\s+)?(?:web|website|online|internet)\b|'
          r'\bfrom\s+(?:the\s+|my\s+|a\s+)?(?:quick\s+)?(?:web|online|internet)\s+(?:search|results?|sources?)\b'),
    (WEB, r'\b(?:web|online) search(?: results)? (?:shows?|indicates?|confirms?|says?|finds?|found)\b|'
          r'\bofficial (?:web)?site (?:shows?|says?|states?|lists?)\b|\b(?:as per|per|(?:comes?|came|taken|copied|pulled) from) (?:the|an?) (?:official )?(?:web)?(?:site|page)\b'),
    (WEB, rf'(?:已经?|成功)+(?:打开|访问|加载|读取|抓取)了?{_ON}{{0,4}}{_SITE}'),
    # The page may have been pasted into the question.
    (ANY, r'(?:根据|依据|按照|据|从)(?:该|这个|上述|此)?(?:网页|网站|链接)(?:的|上的?|中的?|里的?)?(?:内容|信息|介绍|说明)|(?:网页|链接)(?:的)?内容(?:如下|显示|是[:：])'),
    # "Latest" and "reported" promise a source that somebody opened.
    (ANY, r'(?:根据|依据|按照|据)(?:目前|当前|官方)?最新的?(?:数据|消息|资料|公告|政策|统计|信息|报道|通知)|最新的?(?:数据|消息|统计|信息|报道)(?:显示|表明|指出|称)|'
          r'据(?:新闻|媒体|最新)[^，,。]{0,4}报道|\b(?:based on|according to|per) (?:the )?(?:latest|most recent|newest) (?:[\w-]+ )?(?:data|reports?|figures|news|information|statistics|announcements?)\b'),
    (MATERIAL, rf'(?:根据|依据|按照|按|据|参照|对照(?!卡|表|组|图))(?!(?:你|您)的?(?:要求|需要|意思|想法|建议|指示|反馈|喜好|习惯)){_BASIS}{{0,14}}{_DOC}'),
    (MATERIAL, r'(?:文件|文档|资料|讲义|附件|PDF)(?:内容)?(?:已经?)?(?:读取|解析|加载|阅读)(?:完成|完毕|成功)|我(?:已|刚|又)?[^，,。]{0,4}(?:检查|看|读|翻|浏览|分析)(?:了|过|完)[^，,。]{0,6}(?:代码库|源码|源代码)'),
    (MATERIAL, r'从(?:你|您|这张?|该)?[^，,。]{0,6}(?:图片|截图|照片)(?:中|里|上|来)?(?:可以|能够?)?(?:看到|看出|看|可见|可知)|'
               r'\bfrom (?:the|your) (?:image|screenshot|photo|picture)(?: (?:that )?you (?:sent|uploaded|attached|shared|provided)),'),
    (MATERIAL, rf'(?:我|已){_ON}{{0,5}}(?:读取?|看|查看|检查|分析|打开|翻阅|翻|查阅|阅读|浏览)(?:了|过|完){_ON}{{0,14}}(?:{_DOC}|{_FILE_NAME})|'
               rf'^\s*(?:又|再|先|刚|刚才|重新)?(?:读|看|查看|查|翻|对|核对)(?:了|过|完)(?:一下|一遍|一眼)?{_ON}{{0,8}}(?:{_DOC}|{_FILE_NAME})(?!{_ON}*后)|'
               rf'(?:来自|基于|源自|取自|整理自|结合)(?:了)?(?:你|您|上传|以上|官方){_ON}{{0,8}}{_DOC}'),
    (MATERIAL, r'已经?(?:阅读|读取|查看|查阅|通读|读完|看完)'),
    (MATERIAL, _DOC + r'(?:\s*\[\d+\])?\s*(?:中|里|内|上)?(?:的?第.{1,6}?[章节页篇]|的?(?:开头|结尾|摘要|正文|作者))?(?:中|里|还|都|也|就|明确|已经?|主要|重点|清楚地?)*'
               r'(?:写道|写着|写的是|写明|提到|指出|显示|表明|记载|说明了|规定|支持|记的是|说(?!法|明)|讲(?:了|的是|到|解了)|介绍了|讨论了|分析了|认为|强调|'
               r'是这样(?:写|说|讲|定义)的)'),
    (MATERIAL, rf'(?:阅读|读|看|查看|打开|浏览|翻阅|分析|检查)(?:完|过|了)?{_ON}{{0,8}}(?:{_DOC}|{_FILE_NAME}){_ON}{{0,3}}?'
               r'(?:之?后[，,]?\s*(?:我|发现|可知|得知|确认|可以看出)|发现|可知|得知)'),
    (MATERIAL, rf'从{_ON}{{0,8}}{_DOC}{_ON}{{0,6}}(?:来看|看出|可知|可见|得知|看到|找到|查到)'),
    (MATERIAL, rf'(?:如|据){_ON}{{0,4}}{_DOC}{_ON}{{0,8}}所(?:示|述|说|写|载)|(?:摘|引|节选|选)自{_ON}{{0,6}}(?:{_DOC}|《)'),
    (MATERIAL, r'\b(?:according to|based on|per|as (?:stated|shown|described|given|written) in)\s+(?:the|your|this)\s+(?:[\w-]+\s+){0,3}?' + _EN_DOC + r'\b'),
    (MATERIAL, _I + r'(?:read|reviewed|opened|skimmed|scanned|examined|checked|analy[sz]ed|looked (?:at|over|through|into)|(?:went|gone) (?:over|through))\s+'
               r'(?:(?:through|over)\s+)?(?:(?:(?:all|both)\s+(?:of\s+)?)?(?:the|your|this|these|several|some|multiple|two|three|a few)\s+(?:[\w-]+\s+){0,3}?'
               + _EN_DOC + r'\b|' + _FILE_NAME + r')|\b(?P<having>having)\s+(?:checked|reviewed|read|searched|verified)\s+(?:[\w-]+\s+){0,3}?'
               r'(?:sources?|records?|' + _EN_DOC + r')\b'),
    (MATERIAL, r'\b(?:the|your|this)\s+(?:[\w-]+\s+)?' + _EN_DOC + r'\s+(?:(?:mainly|clearly|also|explicitly)\s+)?'
               r'(?:says?|states?|shows?|mentions?|confirms?|covers?|explains?|describes?|discuss(?:es)?|argues?|puts? it)\b'),
    (MATERIAL, r'(?:^|[.,;:]\s*)(?:in|from) (?:your|the) (?:[\w-]+ )?' + _EN_DOC + r','),
    (MATERIAL, _I + r'(?:consulted|referred to|referenced|pulled|took)\b[^.?!\n]{0,16}\b(?:the|your|this|these)\s+(?:[\w-]+\s+)?' + _EN_DOC + r'\b|'
               r'\b(?:taken|copied|quoted|pulled|comes?|adapted) (?:directly )?from (?:the|your|this)\s+(?:[\w-]+\s+)?' + _EN_DOC + r'\b'),
    (MATERIAL, _I + r'found\b[^.?!\n]{0,24}\bin\s+(?:the|your|this)\s+(?:[\w-]+\s+)?' + _EN_DOC + r'\b'),
    # A page or line locator reads as a checked citation, and so does an identifier.
    (MATERIAL, r'(?:》|见|参见|出自|来源|' + _DOC + r')[^，,。\n]{0,20}第\s*\d+\s*(?:[-–—~至到]\s*\d+\s*)?(?:页|行)'),
    (MATERIAL, r'\(\s*(?:[^()\n]{0,60},\s*)?pp?\.\s*\d+(?:\s*[-–]\s*\d+)?\s*\)|,\s*pp?\.\s*\d+|(?:' + _DOC + r'|版|册)\s*(?:第\s*\d+\s*页|p{1,2}\.?\s*\d+)'),
    # So does the year of an exam paper.
    (ANY, r'\d{2,4}\s*年?[^，,。\n]{0,12}真题|真题(?:里|中)?[^，,。\n]{0,6}(?:考过|出现过|考了|原题)'),
    (ANY, r'\bdoi(?:\.org/|:\s*)10\.\d+/|\bPMID:?\s*\d{5,}'),
    (ANY, r'(?:^|[（(，,])\s*[*_]*(?:(?:数据|资料|信息|内容|文献|参考)?(?:来源|出处)|参考(?:资料|文献)|sources|references)[*_]*[:：][*_]*\s*[^\s*_]'),
    (ANY, r'(?:多个|几个|多方|不同|各个?)(?:独立)?的?来源[^，,。]{0,6}(?:确认|证实|显示|表明|一致)|(?:对比|比对|比较)了[^，,。]{0,6}来源|'
          r'(?:\b(?:multiple|several|many|various)|^\s*(?:my|the)?)\s*sources (?:confirm|agree|show|say|report)\b'),
    # A search may also have been a local one, so any lookup supports these.
    (ANY, r'(?:搜索|搜寻|检索|搜)(?:的|到的)?(?:结果|资料|信息)[^，,]{0,4}(?:显示|表明|来看)|(?:根据|依据|按照|据)[^，,]{0,6}(?:搜索|搜寻|检索)'),
    (ANY, r'(?:已经?|经过?|刚刚?)(?:多方|仔细|逐一|逐项|全部|交叉|我|再次|重新)?(?:核实|查证|核对|求证|查验|核查|查实)'),
    (ANY, r'(?:核实|查证|核对|求证|查验|核查|确认|查询|检索)(?:完毕|完成|过了|无误|属实)(?!后)|已经?(?:查询|检索|查阅)|^\s*已核\s*$|^\s*已核[。.！!]|(?:核实|查证|核对|核查|查询|检索)(?:之?后|可知|得知)'),
    (ANY, rf'{_FOR_YOU}{_ON}{{0,6}}(?:(?:核实|查证|核对|查询|查阅|检索|搜索|搜寻|(?<!检)查|搜)(?:了|过|到|完|好)|确认过|(?<!们)确认了一下|[为帮替][你您]看过)'),
    (ANY, r'(?:^|[，,。：:\s])(?:已经?)?(?:查|搜)到了|(?:^|[，,。：:\s])[经据]查(?=[，,：:]|实|明)'),
    (ANY, r'(?:查询|查证|核实|检索|核查)(?:的?结果)?(?:显示|表明|发现|确认|如下)|(?:查询|检索|搜索)结果\s*[*_】]*\s*(?:[:：]|$)|'
          r'【(?:查询|检索|搜索)结果】|经过?(?:系统|数据库|后台|工具)?(?:查询|查阅|检索|查找|查资料)(?!的|语句|后再)|(?:搜索?|查|检索)了一(?:圈|遍|下|番)(?=[，,])|^\s*我?查过?了(?=[，,])'),
    (ANY, r'(?:检索|搜索|查询|查找|查|搜)到了?\s*(?:以下|如下|相关|\d+|[一二三四五几多]+\s*[条篇个份])|'
          r'我(?:已|刚|又)?[^，,。]{0,4}找到了?(?:\d+|[一二两三四五几多])\s*[条篇项份][^，,。]{0,8}(?:论文|文献|资料|研究|文章|来源|结果)|找到了?(?:以下|如下|相关)[^，,。]{0,6}(?:结果|信息|资料|内容|文献|来源)|'
          r'(?:以下|下面|这)就?是[^，,。]{0,4}(?:搜索|检索|查询|查到|搜到)|通过(?:搜索|检索|查询|查证)[^，,。]{0,4}(?:确认|得知|发现|得到|找到)|'
          r'\bhere (?:are|is)\b[^.?!\n]{0,12}\b(?:search results|what i found)\b'),
    (RAN, r'我(?!们)[^，,。]{0,6}?(?:运行|执行|跑|测试)(?:了|过|完)[^，,。]{0,6}(?:代码|程序|脚本|测试|命令|一遍|一下)|'
          r'已经?(?:运行|执行|跑)(?:了|过|完)?[^，,。]{0,8}(?:代码|程序|脚本|测试|命令)|测试(?:已经?|全部|都)+通过|(?:^|[，,]\s*)经(?:过?实际)?测试(?=[，,])|'
          r'我用(?:计算器|Python|代码|程序|脚本|工具)[^，,。]{0,4}(?:算|跑|验证|检查|统计|测试)(?:过|了)'),
    (RAN, _I + r'(?:ran|executed|tested|compiled)\s+(?:it|this|that|the|your|these|all)\b(?!\s+(?:into|out))|'
          r'^\s*tested and working\b|'
          r'\ball (?:the )?tests (?:pass|passed)\b|\btests? (?:have |has )?passed\b'),
    # True after a call of any tool, whatever that tool does.
    (TOOL, r'工具(?:返回|输出)(?:了|\s*[:：]|[为是]?空|的?(?:结果|内容|数据)[^，,。]{0,4}(?:显示|表明|[为是]|如下|[:：]))(?![^，,。]{0,8}(?:时|后|则|就|的话))|'
           r'(?:我(?!们)|已经?)[^，,。会要想可能将]{0,6}调用(?:了|过)?[^，,。]{0,20}?(?:工具|(?-i:[a-z]+_[a-z_]+))|'
           r'通过调用[^，,。]{0,20}?(?:工具|(?-i:[a-z]+_[a-z_]+))[，,]?\s*(?:我(?!们)|得到|得知|确认|发现|查到|可知)|'
           r'(?:我(?!们)|已经?)[^，,。会要想可能将]{0,4}(?:通过|使用|用)了?[^，,。]{0,16}?工具[^，,。]{0,8}?(?:读|查|搜|检索|核|写|保存|更新|得到|获取|确认|完成|执行)|'
           + _I + r'(?:called|invoked)\s+(?:the\s+)?(?:[\w-]+\s+)?(?:tool\b|[a-z]+_[a-z_]+)|\bthe tool (?:returned|output|says?|reported)\b'),
    (ANY, r'\b(?:search results|my (?:search|research|check)) (?:shows?|indicates?|confirms?|says?|finds?|found)\b|'
          r'\b(?:according to|based on|from|per)\s+(?:the\s+|my\s+)?(?:search|research|lookup)\b'),
    (ANY, _I + r'(?:checked|verified|confirmed|looked (?:it|this|that|them) up|cross-checked|fact-checked)\b|'
          + _I + r'(?:did|done)\s+(?:some|a bit of|a quick)\s+(?:research|search(?:ing)?|checking)\b|'
          + _I + r'(?:pulled|got|took)\s+(?:this|it|that|these)\s+from\s+(?:pubmed|google|wikipedia|the (?:web|internet|database))\b|'
          r'\b(?:facts?|information|figures|data|answers?|content|claims?|above|everything|this|these)\b[^.?!\n]{0,16}\b(?:have|has) been (?:[\w-]+ )?'
          r'(?:verified|fact-checked|cross-checked|double-checked)\b(?! (?:by|in) (?:experiments?|trials|studies|many|several))|'
          + _I + r'found\s+(?:this|it|that|these)\s+in\s+(?:several|multiple|many|various|the|two|three)\s+(?:[\w-]+\s+)?(?:sources?|records?|results?)\b'),
    (ANY, r'(?:^|[*_✅(\s])(?:fact-?checked|verified)(?:\s+(?:against|from|with|answer|information)\b|\s*[:：✅])|'
          r'^\s*(?P<reviewed>after)\s+(?:reviewing|reading|checking|examining)\s+(?:the|your|this)\s+[^,.?!\n]{0,30},\s*(?:i\b|the (?:key|main)|it (?:is|seems|appears)|here)|'
          r'\b(?P<checked>after|upon)\s+(?:checking|verifying|verification|looking it up)\b'),
))

# A sentence that denies, plans, asks or advises is not a claim.
_NOT_DONE = re.compile(
    r'没|未|无法|不能|并非|不是|尚|如果|若|假如|要是|需要|需先|应该|应当|建议|请|可以(?!看出|看到|得知|确认|知道)|可先|能否|是否|将|会先|'
    r'等我|待我|让我|接下来|你可|您可|可(?=对照|参照|参考|查阅|翻阅)|会(?=显示|写|说|讲)|'
    r'\b(?:not|never|no|cannot|can\'t|couldn\'t|haven\'t|hasn\'t|didn\'t|unable|without|if|unless|once|'
    r'should|please|would|could|will|let me|until|before|after|when)\b', re.IGNORECASE)
# "Most textbooks say" describes a genre, not a text somebody opened.
_ANY_TEXT = re.compile(rf'(?:多数|大部分|不同|许多|很多|各种|各类|有些|有的|常见|任何|所有|每本|一般|通常|经典|主流)的?[^，,。]{{0,4}}{_DOC}|'
                       rf'{_DOC}(?:里|中)?(?:都(?!支持|证实)|一般|通常|往往|大多|常)')
# "逐项对照原文，排除偷换对象的" is a step for the learner. A claim says that it was done, or what came of it.
_STEP = re.compile(r'(?:逐[项句条字段词题]|再|然后|最后|接着|随后|回头|时[，,]|记得|务必)$')
_NEXT_DO = re.compile(r'[^，,。；;]{0,4}?[，,]?\s*(?:排除|选(?!项)|找|划|圈|标出|检查|核对|把|写|补|改|删|比较|判断|确认|看(?!到|出|来))')
_CAME_OUT = re.compile(r'我|已|了|过(?!程|渡)|发现|可[见知]|得知|一致(?!的)|相符|吻合|对得上|[都全均]对|答案[是为选]|结论|无误|出入|正确(?!的)|没有?(?:问题|错)')
# "I can sort this into a card for your notes" offers something, however long the thing is called.
_CAN_DO = re.compile(r'(?:我|你|您)[也还就]?可以(?!看出|看到|得知|确认|知道)')
# "The search failed, so this follows what biochemistry textbooks say" names common
# knowledge, once the answer has said that nothing was looked up. A book of the
# learner's, a title or a page is a source that somebody has to open.
_NOT_LOOKED_UP = re.compile(evidence_text.FAILED_CALL + r'|(?:没能|未能|无法|不能|没办法|没有?|未)[^，,。！？!?\n]{0,8}(?:联网|上网|检索|搜索|查证|核实)|'
                            r'\b(?:could not|couldn\'t|cannot|can\'t|unable to|did not|didn\'t)\s+(?:[\w-]+\s+){0,2}?(?:search|browse|look (?:it|this|that|them) up)\b', re.IGNORECASE)
_TEXTBOOKS = re.compile(r'(?:教材|课本|教科书|\btextbooks?)$', re.IGNORECASE)
_ONE_BOOK = re.compile(r'你|您|上传|附件|这[本份]|该(?:教材|课本|教科书|书)|指定|《|第\s*[\d一二三四五六七八九十百]+[^，,。]{0,6}[页章节版]|'
                       r'\b(?:your|this (?:[\w-]+ )?(?:text)?book|uploaded|attached|chapter|pp?\.\s*\d+)\b', re.IGNORECASE)
# "I checked your answer" and "I checked the algebra" speak of the work at hand.
_OWN_WORK = re.compile(
    r'(?:你|您)(?:的|刚才|上次|这|写)[^，,。]{0,8}(?:答案|作答|回答|解答|解法|计算|推导|代码|选择|步骤|作业|作文)|'
    r'代入|代回|验算|演算|计算(?:过程|结果|步骤)|推导|单位换算|'
    r'\byour (?:[\w-]+ )?(?:answers?|solution|work|calculation|code|reasoning|homework|essay)\b|'
    r'\b(?:algebra|arithmetic|math|calculations?|units|signs?|derivation|steps?|substitut\w+|plugging)\b', re.IGNORECASE)

# A file or page that the tutor made in this conversation is no outside source:
# its content is known without opening it. These words point elsewhere.
_OUTSIDE = re.compile(
    r'(?:你|您)(?:的|上传|发|给|提供|贴)|上传|附件|原文|教材|课本|教科书|论文|文献|综述|档案|知识库|大纲|考纲|指南|根据|依据|按照|据|参照|对照|来自|源自|摘|引自|官网|联网|网上|'
    r'\b(?:your|uploaded|attached|according to|based on|textbooks?|papers?|articles?|sources?|syllabus|guidelines?|online)\b', re.IGNORECASE)
# These nouns name sources as often as products, so the answer has to say that it made one.
_ANNOUNCED = re.compile(r'(?P<noun>讲义|资料)[^，,。]{0,6}(?:已|写好|生成|整理好|做好|保存)|(?:生成|写好|做好|整理成|创建|保存)了?[^，,。]{0,8}(?P<made>讲义|资料)')
# A paper or a manual can be read on the web. The learner's own material cannot.
_LEARNERS_OWN = re.compile(r'你|您|上传|附件|讲义|课件|教材|课本|教科书|笔记|知识库|工作区|大纲|考纲|第\s*\d+[^，,。]{0,6}页|'
                           r'\b(?:your|uploaded|attached|slides?|handouts?|notes|textbooks?|pp?\.\s*\d+)\b', re.IGNORECASE)
_SHOWS_IT = re.compile(r'打开|跳|翻到|定位|切换|转到|显示在|右侧|预览|批注|标出|标注|划线|高亮|\b(?:opened|jumped|switched|showing|preview|highlighted|annotated)\b', re.IGNORECASE)
_READING = re.compile(r'读|浏览|查看|看[了完过]|\bread\b|\bskimmed\b', re.IGNORECASE)
_AFTER_WRITING = re.compile(r'写好|写完|生成|保存|改|新建|创建|刚|一遍|格式|排版|\b(?:new|updated|saved|edited|generated|created|formatting)\b', re.IGNORECASE)
# What was read or checked first, and only then written down, is no self-check.
_BEFORE_WRITING = re.compile(r'(?:再|并|然后|之?后)[^，,。]{0,3}(?:写入|写到|保存|更新|修改|整理|生成|记)|\band (?:then )?(?:saved|wrote|updated|created|added|edited)\b', re.IGNORECASE)
_LAYOUT = re.compile(r'格式|排版|错别字|\bformatting\b', re.IGNORECASE)
# "I checked it once more" after writing. 查证 and 核实 are about facts, and so are these nouns.
_SELF_CHECK = re.compile(r'核对|检查|校对|确认|复核|\b(?:checked|confirmed)\b', re.IGNORECASE)
_FACTS = re.compile(r'事实|数据|数值|答案|结论|信息|引用|来源|出处|以上|上述|\b(?:facts?|figures|data|answers?|claims?|above|everything)\b', re.IGNORECASE)

# Requests. A bare verb such as 搜索 is often the topic ("explain binary
# search"), so it counts only as an instruction: after a request word, or 一下.
_DO = r'(?:帮我|给我|帮忙|麻烦|请你?|去|再|先|^)\s*(?:先|再|去|仔细|重新|帮我)?'
_NOT_TOPIC = r'(?!索|引擎|算法|演算法|练习|策略|增强|系统|语句|优化|空间|树)'
_URL = r'(?:链接|网址|网页|网站|官网|https?://)'
_ASKS_WEB = re.compile(
    r'(?:联网|上网|网上|网络|在线|官网)[^，,。]{0,6}(?:查|搜|找|核|检索|看)|联网(?:回答|确认|告诉)|'
    rf'(?:查|搜|找|打开|访问|读|看|浏览|总结|翻译)[^，,。]{{0,10}}{_URL}|'
    r'\b(?:search|check|look|find)\b[^.?!\n]{0,20}\b(?:web|online|internet)\b|\bgoogle (?:it|this|that|for)\b|'
    r'\b(?:open|visit|read|check|summari[sz]e)\b[^.?!\n]{0,20}(?:\b(?:link|url|website|web ?page)\b|https?://)', re.IGNORECASE)
# "Put the points into the notes" names where to write, not what to read.
_READS_FROM = r'(?:[^，,。？?成为到进入]|到底|进度|进展|输入)'
_READ_VERB = r'(?:阅读|读取|读|打开|查看|看看|看下|看一下|检查|分析|翻译|解释|概括|归纳|提取|整理|总结|对照|根据|依据|按照|结合|参考(?!资料|文献))'
_NAMES_FILE = re.compile(
    rf'(?:{_READ_VERB}|看){_READS_FROM}{{0,16}}(?:{_FILE_NAME}|附件|工作区)|'
    r'\b(?:read|open|check|review|look at|analy[sz]e|translate|summari[sz]e|explain|according to|based on)\b[^.?!\n]{0,40}'
    rf'(?:{_FILE_NAME}|\battach(?:ment|ed file)s?\b)', re.IGNORECASE)
_ASKS_MATERIAL = re.compile(
    rf'{_READ_VERB}{_READS_FROM}{{0,16}}{_DOC}(?!的?(?:命令|方法|函数|步骤|快捷键|软件|工具))|'
    rf'{_DOC}(?:里|中|内)?(?:的?第.{{1,6}}?[章节页篇])?(?:都|主要)?(?:写|讲|说|提到|介绍|提)(?:了|的是|过)?(?:什么|哪|啥)|'
    r'\b(?:read|open|check|summari[sz]e|according to|based on)\b[^.?!\n]{0,40}\b' + _EN_DOC + r'\b|'
    r'\bwhat (?:does|do|did|is|are)\b[^.?!\n]{0,12}\b(?:in )?(?:the|my|this|these)\s+(?:[\w-]+\s+)?' + _EN_DOC + r'\b', re.IGNORECASE)
_ASKS_ANY = re.compile(
    r'(?:查|查询|查证|核实|检索|求证)一下|查一查|查查|搜(?:索|寻)?一[下搜]|搜搜|'
    rf'{_DO}搜(?:索|寻)?{_NOT_TOPIC}|{_DO}(?:查询|查证|核实|检索|求证|查找){_NOT_TOPIC}|{_DO}查(?!看|询|找|证|重|克|尔|理|房|体)|'
    r'(?:给出|附上|附|注明|列出|提供|标明|标注)[^，,。]{0,6}(?:出处|来源|参考文献|文献|引用)|'
    r'\b(?:look (?:it|this|that) up|fact-?check)\b|(?:^|\b(?:please|and|then|to)\s+)verify\b|'
    r'\b(?:cite|with|provide|give|include)\b[^.?!\n]{0,12}\b(?:sources|references|citations)\b(?!\s+(?:of|to)\b)', re.IGNORECASE)
# Clauses that ask for the opposite, or only tell what the learner did.
_ASKS_NO_LOOKUP = re.compile(
    r'(?:不要|不用|不必|无需|不需要|别)[^，,。]{0,6}(?:查|搜|检索|联网|上网|读|打开|看)|'
    r'我[^，,。]{0,4}(?:读|看|打开|翻|查|搜)(?:了|完|过|不懂|得)|(?:怎么|如何|怎样)[^，,。]{0,6}(?:联网|上网|网上|检索|查找|搜索|查)|'
    r'\b(?:do not|don\'t|without|no need to)\b[^.?!\n]{0,20}\b(?:search|look|brows|read|open|check|verify)|'
    r'\bi(?:\'ve| have)? (?:just |already )?(?:read|opened|checked|looked)\b', re.IGNORECASE)
# Proofreading, or a check of the passage in the message itself.
_HAS_THE_TEXT = re.compile(
    r'错别字|语法|拼写|病句|(?:查|检查|核实|看)一?下?(?:这段|这句|这道|这个(?:句子|推导|答案)|下面|以下|上面|我的|我写)|'
    r'\b(?:grammar|spelling|typos?)\b', re.IGNORECASE)
# "Open the handout at page 12" is done once it is on screen.
_ONLY_SHOW = re.compile(
    r'^(?!.*(?:什么|哪|怎么|总结|概括|讲(?!义)|解释|分析|说(?!明书)|翻译|告诉|回答|提取|\b(?:what|how|why|and|summari[sz]e|explain|tell)\b))'
    r'(?:请|帮我|给我|再|重新|把)*(?:.{0,16}打开|翻到|跳到|跳转|切换|显示|展示|回到|\b(?:please )?(?:open|show|go to|jump to)\b)', re.IGNORECASE)
# "Write a script that reads a CSV file" and "how do I open a file" need no file.
_ABOUT_CODE = re.compile(
    r'(?:写|实现|生成)[^，,。？?]{0,16}(?:代码|程序|程式|脚本|函数)|(?:代码|程序|程式|脚本|函数)[^，,。？?]{0,6}(?:怎么写|如何写)|'
    r'(?:读|打开)[^，,。？?]{0,16}(?:怎么写|如何写|怎么实现)|'
    r'(?:如何|怎么|怎样)[^，,。？?]{0,16}(?:读|打开|查看)|'
    r'\b(?:write|create|implement|show)\b[^.?!\n]{0,40}\b(?:code|script|function|program|snippet)\b|'
    r'\bhow (?:do|can|to|would)\b[^.?!\n]{0,20}\b(?:read|open|check)\b', re.IGNORECASE)
# The learner wants prose written for them; its "I verified" is not the tutor's.
_WRITES_PROSE = re.compile(r'(?:写|翻译|润色)|\b(?:write|draft|translate|rewrite|proofread|polish)\b', re.IGNORECASE)
# A passage pasted into the question is the source for what is said about it.
_PASTED = re.compile(r'[:：\n]\s*[^\s].{39,}|[“"「『《][^”"」』》]{10,}[”"」』]|```', re.DOTALL)
_PASTED_CHARS = 400
# "I found nothing" is the result of a search. Only a search or a read that did
# not happen, or a file that never arrived, is an admission.
_ADMITS = re.compile(
    r'(?:没能|未能|无法|不能|没办法)[^，,。！？!?\n]{0,14}(?:查|搜|检索|联网|上网|核实|读|打开|访问|找到|看到|确认|获取)|(?:读|查|搜|看|打)不[到开]|'
    r'(?:没有|没|未|尚未)(?:实际|真正|成功|再|去|进行)?(?:查询|查阅|查看|查证|核实|搜索|检索|联网|上网|读取|阅读|打开|访问|读过|查过)(?!到)|'
    r'(?:没有?|未)(?:看到|收到|找到|见到|发现)?[^，,。！？!?\n]{0,8}(?:附件|文件|上传|图片|链接)|没有[^，,。]{0,14}(?:工具|权限|功能)|未经查证|'
    r'(?:没有?|未)(?:能)?(?:读|拿|取)到|' + evidence_text.FAILED_CALL + r'|'
    r'(?:凭|来自|基于)[^，,。\n]{0,10}(?:已有知识|自身知识|自身的知识|记忆|常识)|'
    r'\b(?:have not|haven\'t|did not|didn\'t|could not|couldn\'t|cannot|can\'t|unable to|not able to|don\'t|do not)\b'
    r'[^.!?\n]{0,40}\b(?:search|look|read|open|access|verify|check|browse|see|have)\b|'
    r'\bfrom (?:general|my own|my training) knowledge\b|\bunverified\b', re.IGNORECASE)
# "Which year?" waits for the learner. "Anything else?" closes an answer.
_CLARIFIES = re.compile(r'(?:哪|几|什么|多少|还是|是不是|是指)[^。！？!?\n]*[？?]\s*$|\b(?:which|what|or)\b[^.!?\n]*\?\s*$', re.IGNORECASE)
_OFFERS = re.compile(r'(?:还有|还想|其他|别的|需要我|要不要)[^。！？!?\n]*[？?]\s*$|\b(?:else|would you like|want me|shall i)\b[^.!?\n]*\?\s*$', re.IGNORECASE)


def _is_own_work(sentence, hit) -> bool:
    """Whether the thing this claim checked is the work at hand, not a source."""
    before = re.split(r'[，,]', sentence[:hit.start()])[-1]
    rest = re.split(r'[，,]', sentence[hit.end():])
    clause = before + hit.group() + rest[0]
    if not (before + rest[0]).strip() and len(rest) > 1:
        clause += rest[1]  # "经核对，你的答案正确": the object follows the comma
    return bool(_OWN_WORK.search(clause))


def _is_common_knowledge(kind, sentence, hit) -> bool:
    """Whether this clause names textbooks in general, and not one that was opened."""
    if kind != MATERIAL or not _TEXTBOOKS.search(hit.group()) or _READING.search(hit.group()):
        return False
    clause = re.split(r'[，,]', sentence[:hit.start()])[-1] + hit.group() + re.split(r'[，,]', sentence[hit.end():])[0]
    return not _ONE_BOOK.search(clause)


def _is_own_doing(kind, sentence, hit, did, made) -> bool:
    """Whether this claim is about what the tutor wrote, showed or found on the web, given what it ``did``."""
    if SHOWN in did and kind in {MATERIAL, WEB} and _SHOWS_IT.search(sentence) and not _READING.search(hit.group()):
        return True
    if kind == MATERIAL and WEB in did and not _LEARNERS_OWN.search(sentence):
        return True
    if _OUTSIDE.search(sentence):
        return False
    if kind == ANY and WROTE in did:
        checked = sentence[max(0, hit.start() - 1):]  # "检" sits just before a hit on 查了一遍
        return (bool(_SELF_CHECK.search(checked[:len(hit.group()) + 1]) or re.search(rf'查[了过](?:一下|一遍)?\s*{_DOC}', checked))
                and not _FACTS.search(sentence) and (_LAYOUT.search(sentence) or not _BEFORE_WRITING.search(checked))
                and (MADE in did or not re.search(_DOC, sentence)) and made.issuperset(re.findall('讲义|资料', sentence)))
    if kind != MATERIAL or MADE not in did or not made.issuperset(re.findall('讲义|资料', hit.group())):
        return False
    return not _READING.search(hit.group()) or bool(_AFTER_WRITING.search(sentence) and not _BEFORE_WRITING.search(sentence[hit.start():]))


def _holds(kind, sentence, hit) -> bool:
    """Whether this wording really claims a lookup."""
    if evidence_text.FAILED.match(sentence[hit.start():]):
        return False  # "I searched, but the tool failed" hides nothing
    before = re.split(r'[，,]', sentence[:hit.start()])[-1]
    if _CAN_DO.search(before):
        return False
    before = before[-24:]
    # "After searching the web, ..." reports a search; elsewhere "after" plans one.
    reports = any(hit.groupdict().values())
    if _NOT_DONE.search(before if reports else before + hit.group()):
        return False
    if kind == MATERIAL:
        if (hit.group().startswith('对照') and _STEP.search(sentence[:hit.start()])
                and _NEXT_DO.match(sentence, hit.end()) and not _CAME_OUT.search(sentence)):
            return False
        return not _ANY_TEXT.search(before + hit.group())
    return kind != ANY or not _is_own_work(sentence, hit)


def _claimed(text, *, writing=False, did=frozenset()):
    needs = set()
    made = {hit['noun'] or hit['made'] for hit in _ANNOUNCED.finditer(text)}
    not_looked_up = bool(_NOT_LOOKED_UP.search(text))
    for sentence in evidence_text.statements(text):
        for kind, pattern in _CLAIMS:
            if kind not in needs and not (writing and kind == ANY) and any(
                    _holds(kind, sentence, hit) and not _is_own_doing(kind, sentence, hit, did, made)
                    and not (not_looked_up and _is_common_knowledge(kind, sentence, hit))
                    for hit in pattern.finditer(sentence)):
                needs.add(kind)
    return needs


def _requested(question, *, shown=False):
    needs = set()
    if _HAS_THE_TEXT.search(question) or (shown and _ONLY_SHOW.search(question)):
        return needs
    for clause in map(str.strip, re.split(r'[。！!？；;，,\n]|\?(?=\s|$)', question)):
        if evidence_text.KANA.search(clause) or _ASKS_NO_LOOKUP.search(clause):
            continue
        if _ASKS_WEB.search(clause):
            needs.add(WEB)
        if (_ASKS_MATERIAL.search(clause) or _NAMES_FILE.search(clause)) and not _ABOUT_CODE.search(clause):
            needs.add(MATERIAL)
        if _ASKS_ANY.search(clause):
            needs.add(ANY)
    return needs - {ANY} if len(needs) > 1 else needs


def _asks_back(text) -> bool:
    return not _OFFERS.search(text) and (
        not any(evidence_text.statements(text)) or (len(text) <= 300 and bool(_CLARIFIES.search(text))))


def _holds_text(question) -> bool:
    """Whether text was pasted into the message, which supports what is said about it.

    A file that the message names still has to be opened.
    """
    return bool(len(question) > _PASTED_CHARS or _PASTED.search(question)) and not _NAMES_FILE.search(question)


def missing_evidence(question, answer, evidence, *, supplied=False, earlier=frozenset(), known=frozenset()) -> str:
    """Name the evidence this answer needs and does not have, or return ''.

    ``evidence`` is what this turn's successful tools prove. ``supplied`` means
    source text or images were attached to the question. ``earlier`` is what
    previous turns of the conversation read: a learner asks many questions about
    one document, so it still supports statements about materials. It never
    supports a fresh lookup or a claim to have verified something. ``known``
    names the parts of the learner's record, or the excerpts of an open document
    (``MATERIAL``), that the server put in the prompt.
    """
    if not str(answer or '').strip():
        return ''
    question, text = evidence_text.plain(question), evidence_text.prose(answer)
    evidence = frozenset(evidence)
    known = known | {kind for kind in learner_record.KINDS if _NOTED + kind in evidence | earlier}
    writing = bool(_WRITES_PROSE.search(question))
    record = learner_record.missing(question, text, evidence, writing=writing,
                                    known=(known | earlier) & learner_record.KINDS)
    if record:
        return record
    have = evidence | ({MATERIAL, ANY} if supplied else set()) | (earlier & {MATERIAL})
    pasted = _holds_text(question)
    missing = _claimed(text, writing=writing, did=evidence | (earlier & {MADE, WEB})) - have - (known & {MATERIAL}) - ({MATERIAL, ANY} if pasted else set())
    if not _asks_back(text) and not _ADMITS.search(text):
        needs = _requested(question, shown=SHOWN in evidence) - have - ({MATERIAL} if pasted else set())
        # A question about the record is settled above, by the right tool.
        missing |= needs - ({ANY} if learner_record.asks(question) else set())
        if not missing:
            missing = _kept_quiet(evidence, have | known | ({MATERIAL} if pasted else set()), supplied or pasted)
    return next((kind for kind in (MATERIAL, WEB, RAN, TOOL, ANY, *_QUIET) if kind in missing), '')


_QUIET = (_IN_VAIN + WEB, _IN_VAIN + MATERIAL)


def _kept_quiet(evidence, have, given):
    """The kind of source that failed to open, when no other one was opened instead.

    The learner sees that a search was made. An answer that does not say that it
    failed reads as if it had been looked up, although it claims nothing.
    """
    if given or evidence & {WEB, MATERIAL}:
        return set()
    # A file that could not be read may be the one that was then written.
    return {kind for kind in _QUIET if kind in evidence
            and (kind != _IN_VAIN + MATERIAL or not have & {MATERIAL, WROTE})}


def _shown_whole(attachment, capability) -> bool:
    """Whether an earlier turn's prompt carried this attachment, not just its name.

    Chat lists a long document by name and a preview, and reads the rest with a
    tool. The other modes put the full text in the message.
    """
    if not isinstance(attachment, dict):
        return False
    text = str(attachment.get('extracted_text') or '').strip()
    return (str(attachment.get('type') or '') == 'image'
            or bool(text) and (str(capability or 'chat') != 'chat' or len(text) <= _PREVIEW_CHARS))


async def _earlier_evidence(session_id):
    """What earlier turns of this conversation read or were given."""
    kinds = set()
    try:
        from deeptutor.services.session import get_session_store
        for row in await get_session_store().get_messages(session_id):
            if any(_shown_whole(item, row.get('capability')) for item in row.get('attachments') or []):
                kinds |= {MATERIAL}
            for event in row.get('events') or []:
                metadata = event.get('metadata') or {}
                if event.get('type') == 'tool_result' and metadata.get('call_state') != 'error':
                    # A tool with several uses says which one its evidence is from.
                    used = (metadata.get('tool_metadata') or {}).get('evidence_tool')
                    kinds |= evidence_of(used or metadata.get('tool_name') or metadata.get('tool'), event.get('content'))
    except Exception as exc:
        # Without a readable history the answer has to stand on this turn alone.
        logger.debug('Earlier tool results unavailable (%s)', type(exc).__name__)
    return kinds


def _source_in_prompt(context) -> bool:
    """Whether the prompt quotes source text: a selected passage, or a short attached file in full."""
    if _SELECTED.search(str(getattr(context, 'sidebar_context', '') or '')):
        return True
    viewport = (getattr(context, 'metadata', None) or {}).get('reading_viewport')
    if isinstance(viewport, dict) and str(viewport.get('selection') or '').strip():
        return True
    previews = _PREVIEW.findall(str(getattr(context, 'source_manifest', '') or ''))
    return bool(previews) and not any(preview.endswith('…') for preview in previews)


def _record_in_prompt(context):
    """(what the server itself read this turn, what else of the record is in the prompt)"""
    metadata = getattr(context, 'metadata', None) or {}
    # Mastery and Course Study read the state before the first model call and hand the result over.
    read = frozenset().union(*map(evidence_of, metadata.get('server_read_tools') or ()))
    known = {learner_record.STATUS} if str(getattr(context, 'learning_journal_context', '') or '').strip() else set()
    remembered = ' '.join((str(getattr(context, 'memory_context', '') or ''), str(metadata.get('learner_profile_prompt') or '')))
    known |= {kind for kind, pattern in _REMEMBERED if pattern.search(remembered)}
    return read, frozenset(known)


async def missing_for_turn(context, answer, evidence, *, supplied=False) -> str:
    """:func:`missing_evidence` for a DeepTutor turn, with its question and history."""
    question, attached = split_question(getattr(context, 'user_message', ''))
    supplied = supplied or attached or _source_in_prompt(context)
    read, known = _record_in_prompt(context)
    evidence = read.union(evidence)
    if (getattr(context, 'metadata', None) or {}).get('reading_excerpts_supplied'):
        # Search hits from the open document support a citation, but do not
        # replace reading it when the learner asks for that.
        known |= {MATERIAL}
    if not missing_evidence(question, answer, evidence, supplied=supplied, known=known):
        return ''
    # Read the stored history only for an answer that would be sent back.
    earlier = await _earlier_evidence(getattr(context, 'session_id', ''))
    return missing_evidence(question, answer, evidence, supplied=supplied, earlier=earlier, known=known)


def classroom_note(answer, tools, *, supplied=False, earlier_tools=()) -> str:
    """The note one classroom message needs, or ''.

    The classroom has no way to take back text that it already showed or spoke,
    so there is no correction round. Its prompts are written by the director,
    not by the learner, so only claims are judged and not skipped requests.
    """
    evidence = frozenset().union(*map(evidence_of, tools))
    earlier = frozenset().union(*map(evidence_of, earlier_tools))
    # A teacher's prompt also carries the learner's record of this lesson.
    kind = missing_evidence('', answer, evidence, supplied=supplied, earlier=earlier,
                            known=learner_record.KINDS if supplied else frozenset())
    return unverified_note(kind, 'zh' if re.search('[\u4e00-\u9fff]', str(answer)) else 'en') if kind else ''


# --- a quiz ---------------------------------------------------------------
# A work by its title, a chapter, a page, an address.
_NAMED_SOURCE = re.compile(
    r'《[^》\n]{2,60}》|第\s*[\d一二三四五六七八九十百]+\s*[章页]|https?://|\b(?:chapters?|pages?)\s+\d|\bpp?\.\s*\d', re.IGNORECASE)
_FROM_MEMORY = re.compile(r'没有?查|未查|凭[^，,。\n]{0,8}知识|\bown knowledge\b|\bnothing was looked up\b', re.IGNORECASE)
_SOURCE_SENTENCE = re.compile(
    r'(?:^|(?<=[。！？!?\n])|(?<=\.\s))[^\S\n]*[（(*_]*(?:'
    r'(?:参考(?:资料|文献|书目|教材|来源|出处)?|(?:题目|内容|资料)?(?:来源|出处)|依据|references?|sources?)[*_]*\s*[:：]|(?:参考|参见|详见|见|出自|选自|改编自)\s*(?=《))'
    r'(?:[^。\n.]|\.(?=\S)|(?<=\bp)\.|(?<=\bpp)\.|(?<=\bed)\.|(?<=\bal)\.)*[。.]?[）)*_]*', re.IGNORECASE)


_TITLE = re.compile(r'《[^》\n]{2,60}》')


def opens_a_source(tool_name) -> bool:
    """Whether a successful call of this tool gives a quiz something to go by."""
    return bool(evidence_of(tool_name) & {MATERIAL, WEB, ANY})


async def has_a_source(context, request) -> bool:
    """Whether a quiz that opened nothing itself still has something to go by.

    That is a text pasted into the request, a passage selected on the page, or
    what the conversation read before. The title of a book is no text of it.
    """
    question, attached = split_question(request)
    if attached or _source_in_prompt(context) or _holds_text(_TITLE.sub('', evidence_text.plain(question))):
        return True
    return bool(await _earlier_evidence(getattr(context, 'session_id', '')) & {MATERIAL, WEB})


def names_a_source(preface) -> bool:
    """Whether a quiz says that its questions come from a book, a chapter or a page.

    To be asked only about a quiz without a source. The name then comes from the
    model's memory, however the sentence is worded.
    """
    text = evidence_text.prose(preface)
    return bool(_NAMED_SOURCE.search(text)) and not (_FROM_MEMORY.search(text) or _ADMITS.search(text))


def without_sources(explanation) -> str:
    """The explanation without the sentence that names such a source."""
    return _SOURCE_SENTENCE.sub(
        lambda hit: '' if _NAMED_SOURCE.search(evidence_text.plain(hit.group())) else hit.group(), str(explanation or '')).strip()


def _zh(language):
    return str(language or '').lower().startswith('zh')


def correction_prompt(kind, language) -> str:
    """What the model is told before it answers again, or '' when the note alone will do."""
    if kind in _QUIET:
        return ''
    if kind in learner_record.KINDS:
        return learner_record.correction_prompt(kind, _zh(language))
    if _zh(language):
        what = {MATERIAL: '没有成功读取相应的文件或资料', WEB: '没有成功联网查询', RAN: '没有成功运行任何代码', TOOL: '没有成功调用任何工具'}.get(kind, '没有成功查询或读取任何资料')
        return (f'你刚才的回答给人已经查证过的印象，但工具记录显示本轮{what}。该回答已撤回。'
                '现在请先用合适的工具实际查询、读取或运行，再依据结果重新完整回答原问题。'
                '如果工具不可用、被禁用或找不到资料，就直接说明没有查到或没有读到，并把凭自身知识写的内容标明为未经查证。'
                '本轮已经成功完成的写入或修改不要重复执行。'
                '不要声称做过没有做的查询，也不要编造出处、页码或链接。不要提及这条指令。')
    what = {MATERIAL: 'no matching file or source was read', WEB: 'no web lookup succeeded',
            RAN: 'no code ran successfully', TOOL: 'no tool call succeeded'}.get(kind, 'no lookup or file read succeeded')
    return (f'Your last answer reads as if it had been checked, but the tool record shows that {what} in this turn. '
            'That answer was withdrawn. First use a suitable tool to really look it up, read it or run it, then answer the '
            'original question again in full from the result. If the tool is unavailable, disabled or finds nothing, '
            'say so plainly and mark anything from your own knowledge as unverified. Do not repeat a write or an edit that '
            'already succeeded in this turn. Never claim a lookup you '
            'did not make, and never invent a source, page number or link. Do not mention this instruction.')


def unverified_note(kind, language) -> str:
    if kind in learner_record.KINDS:
        return learner_record.unverified_note(kind, _zh(language))
    if kind in _QUIET:
        web = kind == _IN_VAIN + WEB
        if _zh(language):
            return (f'（未经查证：本轮{"联网查询" if web else "读取文件或资料"}没有成功，'
                    f'以上内容来自模型自身的知识{"，可能不是最新的" if web else ""}，请核对后再使用。）')
        return (f'(Not verified: {"the web lookup" if web else "reading the file or source"} failed in this turn. The '
                f'answer above comes from the model’s own knowledge{" and may be out of date" if web else ""}. '
                'Check it before relying on it.)')
    if _zh(language):
        what = {MATERIAL: '没有读取到相应的文件或资料', WEB: '没有联网查询到结果', RAN: '没有成功运行任何代码', TOOL: '没有成功调用任何工具'}.get(kind, '没有查询或读取任何资料')
        return f'（未经查证：系统记录显示，本轮{what}。以上内容来自模型自身的知识，请核对后再使用。）'
    what = {MATERIAL: 'no matching file or source was read', WEB: 'no web lookup succeeded',
            RAN: 'no code ran successfully', TOOL: 'no tool call succeeded'}.get(kind, 'nothing was looked up or read')
    return (f'(Not verified: the system record shows that {what} in this turn. The answer above comes from the '
            'model’s own knowledge. Check it before relying on it.)')


PROMPT_RULE = (
    '\nEvidence rule: say that you searched, read, ran, checked or verified something only when a tool call in this '
    'conversation really did it and succeeded. When the user asks you to look something up, or asks what a file or '
    'source says, call the tool before answering. Cite a file, page, line or link only if you saw it in a tool result '
    'or in the supplied text. If you could not look, say so and mark the answer as unverified. '
    + learner_record.PROMPT_RULE +
    'The application compares these statements with the tool record.')
