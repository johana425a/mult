"""An answer about the learner's own record needs a read of that record (ADR 0024).

Learning state, progress, mastery and wrong answers change between turns, and an
empty record looks the same as one nobody opened. When the learner asks about
them, or the answer states what they hold, the matching tool must have run in
this turn. ``evidence_guard`` calls this module and stays the only entry point.
Wording is recognised in Chinese and English.
"""
from __future__ import annotations

import re

from integration import evidence_text

STATUS, MASTERY, MISTAKES = 'status', 'mastery', 'mistakes'
KINDS = frozenset({STATUS, MASTERY, MISTAKES})

# What each reading tool shows. The soft journal behind ``learning_status``
# knows neither scored progress nor wrong answers.
TOOLS = {
    'learning_status': frozenset({STATUS}), 'learning_records': frozenset({STATUS}),
    'mastery_status': frozenset({STATUS, MASTERY}), 'mastery_topics': frozenset({STATUS, MASTERY}),
    'mastery_paths': frozenset({STATUS, MASTERY}), 'question_bank': frozenset({MISTAKES}),
    'course_overview': KINDS,
}

# What these tools were given is known without reading it back.
_WRITES = {'learning_update': frozenset({STATUS}), 'save_task_progress': frozenset({STATUS, MASTERY})}


def written_by(tool) -> frozenset:
    """Which parts of the record a successful call of this tool wrote or reported."""
    return frozenset({STATUS, MASTERY}) if tool.startswith('mastery_') else _WRITES.get(tool, frozenset())


_STATUS_N = r'(?:学习|复习)的?(?:状态(?!机)|情况|记录(?!下|一下|在|到)|档案|日志|历史|轨迹|概况|报告|时长|天数)'
_MASTERY_N = (r'(?:(?:学习|复习|课程|学科|整体|总体)的?(?:进度|进展)(?!条|表)|'
              r'掌握(?:情况|程度|状态|进度|度|率)|完成度)')
_MISTAKES_N = r'(?:错题|(?:做题|答题|练习)(?:记录|情况)|正确率|错误率)'
_ASKING = (r'(?:我|当前|目前|现在|最近|每个|各个|所有|查|看|检查|读取|调用|告诉|显示|汇报|列出|统计(?!学)|总结|分析(?!化学)|回顾|'
           r'复习|整理|重做|打开|说说|评估|刷新|核对)')
_WHICH = r'(?:哪|什么|啥|多少|几)'
_HOW_IS = r'(?:是什么|是多少|多少|怎么样|咋样|怎样|如何|到哪)'


def _patterns(*rows):
    return tuple((kind, re.compile(pattern, re.IGNORECASE)) for kind, pattern in rows)


_ASKS = _patterns(
    *((kind, rf'{_ASKING}.{{0,12}}?{noun}|{noun}(?:本|集|库|记录)?(?:里|中)?(?:都)?(?:{_HOW_IS}|(?:有|是){_WHICH}|打开|列|发给|给我)|'
             rf'^(?:我|当前|目前|现在|最新|全部|所有|的)*{noun}(?:本|集|库|记录|列表)?呢?$')
      for kind, noun in ((STATUS, _STATUS_N), (MASTERY, _MASTERY_N), (MISTAKES, _MISTAKES_N))),
    # "How far did I get", "what did we study last time"
    (STATUS, rf'我.{{0,8}}?(?:学|复习)习?到了?(?:哪|什么|第几|几)|(?:上次|上回|上一次|上节课|昨天|之前).{{0,6}}?'
             rf'(?:(?:学|讲|复习)习?(?:到|了|过|的是|的)+(?:哪|什么)|(?:看|读|聊|说)到了?哪|停在哪)'),
    (STATUS, rf'我们?(?:现在|目前|最近|这周|本周|上周|今天|昨天|这个月|已经|总共|一共|都)*(?:学|复习)习?(?:了|过){_WHICH}|'
             r'我们?(?:现在|目前|最近|正)*在学习?(?:什么|哪)|我们?(?:现在|目前)?到哪(?:里|儿)?了'),
    (STATUS, r'\b(?:my|our|current)\s+(?:[\w-]+\s+){0,2}?(?:learning|study|studying)\s+(?:status|state|records?|history|journal|log)\b|'
             r'\bwhere (?:did (?:i|we) (?:leave off|stop)|(?:was|am) i (?:in|with|on)|i am (?:in|with)|were we)\b|'
             r'\bwhat (?:have i|did (?:i|we)|have we|(?:was|am) i) (?:[\w-]+ )?(?:stud(?:y|ied|ying)|learn(?:ed|t|ing)?|cover(?:ed|ing)?)\b'),
    (MASTERY, rf'^(?:我|当前|目前|现在|最新|的)*进度(?:$|呢|{_HOW_IS})|学(?:到|了|完)?了?百分之|^(?:我|已经?|一共|总共)*完成了?多少$'),
    (STATUS, r'我.{0,8}?(?:学|复习)习?(?:了|过)(?:多久|多长时间|几个?(?:天|小时|分钟|次)|些(?:什么|啥))|连续(?:学|复习)习?(?:了|过)?(?:几|多少)天|'
             r'(?:分析|看|查|了解|评估|汇报).{0,6}学情(?!分析)|我的学情|(?:查询?|看看?|检查|告诉).{0,6}我的状态|^(?:查询|查看|当前|我的)*状态(?:查询)?$|学习计划.{0,4}(?:到哪|到第|完成)'),
    (STATUS, r'(?:接下来|下一步|下一次).{0,6}?学(?:什么|哪|啥)'),
    (MASTERY, r'掌握到了?(?:什么|哪|多少|几)|我(?:是不是|是否|有没有|算不算|算是).{0,6}?(?:掌握|学会|学完|通过|过关)|我.{0,4}?过关了?(?:吗|没)|'
              r'^(?:请|再|帮我|给我)*(?:汇报|报告|查询?|查看|看看?|检查)(?:一下)?(?:当前|目前|最新)?的?进度$|\bam i making (?:any |good )?progress\b|\bdo i have (?:a |any )?(?:learning|study) (?:records?|history)\b'),
    (MISTAKES, r'(?:我|列出|所有|全部|把|之前|以前).{0,6}?(?:做|答|搞)?错过?的题|\bhow many (?:mistakes|errors|wrong answers) (?:do|did|have) i\b|'
               r'\bi got wrong (?:last|before|previously|earlier|so far)\b'),
    (STATUS, r'我.{0,6}?学过.{0,12}?(?:吗|没有?|内容.{0,4}哪)|我有没有学过|(?:看|查|按|根据|依据|从)我的(?:记录|档案)|'
             r'\bwhat (?:topics|subjects|chapters|concepts) have i\b|\bwhat did we (?:do|cover|discuss) (?:last|previous|in our last)\b'),
    (MASTERY, r'^我(?!们).{1,12}的?进度(?:呢|如何|怎么?样)?$|^(?:今天|现在|目前)?(?:还有)?(?:哪些|什么)(?:内容|知识点)?(?:需?要|该)复习$|(?:我.{0,6}?掌握得?最?|掌握得?最)(?:差|不好|弱|好)的|'
              r'我掌握的.{0,8}(?:哪|什么|多少)|我.{0,6}?(?:处于|是|到)了?什么水平|(?:评估|评价|判断|测评|分析)(?:一下)?我的水平|\bhow far along am i\b'),
    # A learner who names the tool wants it called.
    (STATUS, r'\blearning_(?:status|records)\b'), (MASTERY, r'\bmastery_(?:status|topics|paths)\b'), (MISTAKES, r'\bquestion_bank\b'),
    (STATUS, r'^(?:please |now |can you |could you )*(?:check|query|get|show|read|look up)(?: me)?(?: the)?(?: current)? (?:learning|learner|study) (?:status|state|records?|history)\b|'
             r'\bhow many (?:hours|days|minutes) have i\b|\bmy (?:study |learning )?stats\b'),
    (MASTERY, rf'(?:目标|知识点|章节?|课程?|单元|主题)(?:已经?|总共|一共)*(?:完成|学|掌握)了(?:百分之|多少)|我?(?:都|已经?)学会了(?:哪|什么|多少)|'
              r'我的?.{0,6}?(?:漏洞|盲区|盲点)|我的?进展|我.{0,4}?(?:哪里|哪一?[块章门科]|哪些?方面|哪个部分).{0,6}?(?:学得?不好|没学好|最差|不行)|我完成了几'),
    (MASTERY, r'\bhow many (?:[\w-]+ )?(?:topics|objectives|goals|chapters|units) have i\b'),
    (MISTAKES, r'(?:我的?|上一?次|上回|昨天|最近一次).{0,8}?(?:测验|测试|小测|练习|答题|考|题).{0,8}?(?:多少分|几分|得分|成绩|分数)|我的(?:成绩|分数|得分)|'
               r'我.{0,8}?(?:没做完|没订正|未订正|收藏).{0,6}?题|(?:^|我.{0,3}?)错得?最多'),
    (MISTAKES, r'\bmy (?:[\w-]+ )?(?:score|grade)s?\b.{0,20}\b(?:quiz|test)|\b(?:did|have) i (?:score|scored|get on)\b|\bmy (?:last |latest |recent )?(?:quiz|test) (?:score|grade|result)s?\b'),
    (STATUS, r'^(?:请|再|帮我|给我?|来|生成|出|写|看看?|我的?|一下)*(?:[一这]?[份个次])?(?:我的)?学习(?:报告|数据|统计)$|看看?我的(?:学习)?数据$'),
    (MASTERY, r'我?离(?:学完|完成|达标|掌握).{0,6}?(?:多远|多久|多少)'),
    (MASTERY, rf'我.{{0,10}}?(?:掌握得?(?:怎|如何|了?(?:{_WHICH}|吗|没))|学[得的](?:怎么样|咋样|如何|怎样))|掌握得(?:怎|如何)'),
    (MASTERY, r'(?:哪些|哪个|哪几个?|什么)(?:内容|知识点?|章节?|目标|概念|部分|地方|单元|课程?|主题)?我?(?:还|都|现在|目前)*'
              r'(?:没有?|未|已经?|不)(?:学会|掌握|学完|完成|学过|学|会)|'
              r'哪些?是?我.{0,3}?(?:没有?|未|已经?|不)(?:学会|掌握|学完|完成|学过|学|会)|还(?:剩|有)(?:多少|几).{0,6}?没(?:学|掌握|完成|复习)'),
    (MASTERY, rf'我.{{0,8}}?(?:学完|完成|通过|达标)了?(?:{_WHICH}|.{{0,8}}(?:吗|没有?)$)'),
    (MASTERY, rf'^(?=.*(?:{_WHICH}|吗|没有)).*(?:(?:我|今天|现在|有).{{0,8}}?|^)(?:要|该|需要|到期)的?复习(?!课|方法|计划)'),
    (MASTERY, r'我.{0,8}?(?:薄弱|弱项|短板|弱点(?!是(?!什么|哪))|(?:比较|最|较)弱)'),
    (MASTERY, r'\b(?:my|current)\s+(?:[\w-]+\s+){0,2}?(?:progress|mastery|weak(?:est|ness|nesses)?)\b|'
              r'\bhave i (?:[\w-]+ )?(?:mastered|finished|completed)\b|\bhow (?:far|much) (?:have|am|did) i\b|'
              r'\bhow am i doing\b|\bdue for (?:a )?review\b|\breviews? (?:are |is )?due\b|\bam i (?:done|finished) with\b|'
              r'\bam i (?:weak|behind|bad) (?:in|at|on)\b|\bwhat should i (?:review|revise) (?:today|now|next)\b|\bshow (?:the )?progress\b'),
    (MISTAKES, rf'我.{{0,8}}?{_WHICH}些?(?:道|个)?题.{{0,6}}?错|我.{{0,8}}?错(?:了|过)(?:哪些|哪几|多少|几|什么题)|'
               r'我.{0,4}?(?:上次|之前|以前|昨天|最近).{0,6}?错(?:在哪|了什么|了哪)|(?:我的?|查|看)(?:历史)?错误记录|我.{0,4}?(?:以前|之前|经常|常|老是|总是|容易)(?:做|答)?错(?!觉)|'
               rf'我的?题库|我(?:一共|总共|都)?做(?:了|过){_WHICH}些?(?:道|个)?题'),
    (MISTAKES, r'\b(?:show|list|see|view|review|check|open|pull up|look up|get|read|summari[sz]e|what are|how many|which|about)\b'
               r'.{0,20}\bmy\s+(?:[\w-]+\s+){0,2}?(?:mistakes|errors|wrong (?:answers|questions)|question bank)\b|'
               r'\bmy\s+(?:[\w-]+\s+)?(?:question bank|quiz (?:history|results|scores)|accuracy)\b|'
               r'\b(?:did|do|have) i\b.{0,20}\b(?:wrong|incorrectly|missed)\b'),
)
# Work that has to start from the record, whatever is then made of it.
_BASED_ON = _patterns(*((kind, rf'(?:根据|结合|针对|基于|按照?|参考|围绕|从)我的?.{{0,6}}?(?:{noun})') for kind, noun in (
    (STATUS, _STATUS_N), (MASTERY, _MASTERY_N + '|薄弱|弱项|弱点|短板'), (MISTAKES, _MISTAKES_N))),
    (MASTERY, r'\b(?:based on|according to|given) my (?:[\w-]+ )?(?:progress|mastery|weak)'),
    (MISTAKES, r'\b(?:based on|according to|from) my (?:[\w-]+ )?(?:mistakes|wrong answers)'))

# A plain order to look counts whatever else the clause asks for ("check my
# progress, then plan today"), unless it is refused or asks how to look.
_ORDERS = _patterns(*((kind, rf'(?:查询?|查看|检查|读取|调用|核对)(?:一下|下|看)?(?:我的?|当前的?|目前的?|最新的?)*(?:{noun})')
                      for kind, noun in ((STATUS, _STATUS_N), (MASTERY, _MASTERY_N), (MISTAKES, _MISTAKES_N))))
_NOT_AN_ORDER = re.compile(r'不用|不要|不必|别|无需|不需要|不想|怎么|如何|怎样|哪里可以|在哪')

# Whole questions that only borrow the words: text to rework, software to write.
_NOT_THE_TOPIC = re.compile(
    r'翻译|润色|改写|扩写|仿写|错别字|语病|造句|(?:写|实现|开发|设计|做)(?!过|了).{0,16}(?:代码|程序(?!设计)|脚本|函数|系统|页面|组件|接口|网站)|'
    r'\b(?:translate|rewrite|proofread|polish|grammar|typos?)\b|'
    r'\b(?:write|create|implement|build)\b.{0,40}\b(?:code|script|function|program|component|app|page)\b', re.IGNORECASE)
# The question at hand, not the record.
_THIS_ONE = re.compile(r'(?:这|那|下面|以下|上面)[一几两些]?(?:道|套|份|张|步|组|个)?(?:错题|题|步)|'
                       r'\bin (?:this|that|the|my) (?:following )?(?:essay|paragraph|sentence|code|step|proof|text|answer|solution)\b',
                       re.IGNORECASE)
# Advice, statements, changes to the record, and "no need to look".
_NOT_A_LOOKUP = re.compile(
    r'保持|提高|提升|调整|改善|影响|怎么办|制定|安排|什么是|什么意思|掌握学习|有什么用|的?作用|'
    r'(?:怎么|如何|怎样).{0,6}(?:记录|整理|跟踪|追踪|管理|掌握|建立|使用|利用|用|写|计算|加|存|避免|减少)|'
    r'(?:状态|情况|进度|进展|成绩|分数|时长)(?:很|挺|太|有点|比较|落后|慢|快|不好|不佳|差|良好|不错|一般)(?!.*吗)|'
    r'更新|保存|重置|删除|清空|清除|导出|备份|修改|设置|同步|标记|(?:记|加|放|存|收|归|写|(?<!记)录)(?:入|到|进)|收录|'
    r'(?:不用|不要|不必|别|无需|不需要|不想).{0,4}(?:查|看|读|管|提|翻|讲|调用|打开)|'
    r'\bhow (?:do|can|should|could|to|would)\b.{0,30}\b(?:track|measure|record|make|keep|learn|see)\b|'
    r'\b(?:improve|correct|fix|avoid|update|reset|delete|export|save|add|plan|schedule)\b|'
    r'\b(?:don\'t|do not|no need to|without)\b.{0,20}\b(?:check|look|read|show|review)', re.IGNORECASE)


def asks(question) -> frozenset:
    """Which parts of the learner's own record this question is about."""
    question = evidence_text.plain(question)
    if _NOT_THE_TOPIC.search(question):
        return frozenset()
    kinds = set()
    for clause in map(str.strip, evidence_text.CLAUSE.split(question)):
        if not clause or evidence_text.KANA.search(clause) or _THIS_ONE.search(clause):
            continue
        kinds.update(kind for kind, pattern in _BASED_ON if pattern.search(clause))
        if not _NOT_AN_ORDER.search(clause):
            kinds.update(kind for kind, pattern in _ORDERS if pattern.search(clause))
        if not _NOT_A_LOOKUP.search(clause):
            kinds.update(kind for kind, pattern in _ASKS if pattern.search(clause))
    return frozenset(kinds)


# What an answer may say about the record only after a read.
_HELD = ((STATUS, _STATUS_N, r'(?:learning|study) (?:status|state|records?|history|journal)'),
         (MASTERY, r'(?:(?:学习|课程|复习)的?进度|掌握(?:情况|程度|度))', r'(?:(?:learning|study|course) )?progress|mastery(?: status| level)?'),
         (MISTAKES, r'(?:错题(?:本|集|库|记录)|题库|(?:做题|答题)记录)', r'(?:list of )?mistakes|wrong answers|question bank'))
_USED = r'(?:(?:我|已经?|通过)[^，,。\n]{0,4}(?:调用|使用|查询|用)(?:了|过)?[^，,。\n]{0,6}?|\bi(?:\'ve| have)?\s+(?:called|used|ran|checked)\s+(?:the\s+)?)\b'
_GAP = r'[^，,。！!？?；;\n]'
_STATES = _patterns(*((kind, '|'.join((
    rf'(?:你|您|当前|目前){_GAP}{{0,8}}?{noun}{_GAP}{{0,8}}?(?:空(?!间)|没有|还没|无记录|无数据|暂无|尚无|显示|表明|如下|[为是:：]\s*(?:第\s*)?\d)',
    rf'{noun}{_GAP}{{0,4}}?(?:为空(?!间)|是空(?!间)|暂无|尚无|没有(?:任何|记录|数据|内容))',
    rf'(?:没有|没|暂无|尚无|未)(?:找到|查到|看到|发现|任何|你|您|相关)(?:(?!工具|读|查|访问|权限){_GAP}){{0,8}}?{noun}|(?:暂无|尚无|(?:你|您|当前|目前|现在|暂时|还|也|都)没有){noun}',
    rf'(?:根据|依据|按照|从)(?:你|您)的?{_GAP}{{0,6}}?{noun}(?!{_GAP}{{0,6}}(?:调整|安排|选择|灵活|决定|制定))',
    rf'\byour (?:current )?(?:{english})\b[^.?!\n]{{0,12}}\b(?:is empty|is blank|shows?|says?|has no|have no)\b',
    rf'\b(?:according to|based on) your (?:current )?(?:{english})\b',
    rf'\b(?:you (?:currently )?(?:have|\'ve)|there (?:is|are)) no (?:[\w-]+ )?(?:{english})\b(?! in\b)',
    rf'\b(?:no|did not find any|didn\'t find any|couldn\'t find any) (?:[\w-]+ )?(?:{english}) (?:found|yet|recorded|on record)\b',
))) for kind, noun, english in _HELD),
    (MISTAKES, r'(?:数据库|系统|后台|记录)(?:里|中|上)?.{0,4}?(?:没有|暂无)(?:你|您)的错题|\bshows? no (?:mistakes|wrong answers)\b[^.?!\n]{0,12}\bfor you\b'),
    # Naming the tool that reads the record claims a read of it.
    (STATUS, _USED + r'learning_(?:status|records)\b'), (MASTERY, _USED + r'mastery_(?:status|topics|paths)\b'),
    (MISTAKES, _USED + r'question_bank\b'),
    # How many wrong answers "you made" may be the paper just marked; how many "you have" is the record.
    (MISTAKES, r'(?:你|您)(?:目前|当前|现在|一共|总共|已经?|还)*有\s*(?:\d+|[一二两三四五六七八九十几]+)\s*[道个条]错题|(?:你|您)的错题(?:主要|大多|多数|基本|都|多)*(?:集中|分布|来自|出在)|'
               r'(?:你|您)(?:上次|上回|最近一次|之前)[^，,。\n]{0,8}?(?:成绩|得分|分数)[是为]?\s*\d|\byou (?:currently |still )?have \d+ (?:mistakes|errors|wrong answers)\b'),
    (MASTERY, r'(?:你|您)(?:目前|当前|现在|一共|总共|已经?)*(?:完成|学完|掌握|通过)了?\s*(?:\d+|[一二两三四五六七八九十几]+)\s*(?:个|章|节)(?:章|节|知识点|目标|概念|单元|主题|课)|'
              r'(?:(?:你|您)[^，,。\n]{0,10}?|学习)(?:进度|掌握度|掌握程度|完成度)(?:目前|当前|已经?|大约|约|是|为|达到?|到|[:：])*\s*\d|'
              r'\byou have (?:mastered|completed|finished) \d+ (?:[\w-]+ )?(?:topics|objectives|goals|chapters|units|concepts)\b|\byour (?:[\w-]+ )?(?:progress|mastery) (?:is|stands)(?: at| now| currently)*\s*\d'),
    (STATUS, r'(?:读取|查看|查询|调出|打开)了?(?:你|您)的学习(?:档案|记录|状态|日志)[^？?\n]*[，,]'),
    (STATUS, r'\bshows? no (?:learning|study) (?:records?|history|data)\b'),
    (MASTERY, rf'(?:你|您){_GAP}{{0,8}}?掌握了?\s*(?:大?约)?\s*\d+\s*(?:个(?:知识点|目标|概念)|[%％])|掌握(?:程度|度){_GAP}{{0,4}}?\d+\s*[%％]'))
# "If your list is empty", "you can go by your progress"
_SUPPOSES = re.compile(r'如果|若|假如|要是|当(?!前)|等|是否|(?:可以|能)(?!看到|看出)|建议|请|应该|需要|'
                       r'\b(?:if|when|once|whether|can|could|should|may|might|would)\b', re.IGNORECASE)
_EMPTY = re.compile(r'为空(?!间)|是空(?!间)|空的|空白|暂无|什么都没有|\b(?:empty|blank)\b', re.IGNORECASE)
# "Which course do you mean?" waits for the learner. "Where shall we start?" does not.
_CLARIFIES = re.compile(r'(?:(?:查|看|了解|问|指).{0,8}(?:哪|什么)|哪.{0,8}(?:进度|记录|情况|错题|掌握))[^。！？!?\n]*[？?]\s*$|'
                        r'\bwhich (?:[\w-]+ )?(?:course|topic|subject|record)\b[^.!?\n]*\?\s*$', re.IGNORECASE)
# "I found no record" is a result. Only a read that did not happen is admitted.
_ADMITS = re.compile(
    evidence_text.FAILED_CALL + r'|'
    r'(?:没能|未能|无法|不能|没办法).{0,14}?(?:查|读|调用|访问|获取|打开|看到|确认|核实)|(?:读|查|看)不到|'
    r'(?:没有|没|未|尚未)(?:实际|真正|成功|再|去)?(?:查询|查看|读取|调用|访问|获取|核实|查过)(?!到)|没有.{0,14}?(?:工具|权限)|'
    r'\b(?:have not|haven\'t|did not|didn\'t|could not|couldn\'t|cannot|can\'t|unable to|not able to)\b'
    r'[^.!?\n]{0,20}\b(?:look|read|open|access|verify|check|see|retrieve)|\bno (?:[\w-]+ )?tool\b', re.IGNORECASE)


def _asserts(pattern, text) -> bool:
    """Whether the pattern occurs as a plain statement, not in a question or a condition."""
    return any(not _SUPPOSES.search(evidence_text.CLAUSE.split(sentence[:hit.start()])[-1])
               and not evidence_text.FAILED.match(sentence[hit.start():])
               for sentence in evidence_text.statements(text)
               for hit in pattern.finditer(sentence))


def _states(text):
    return {kind for kind, pattern in _STATES if _asserts(pattern, text)}


def missing(question, text, evidence, *, known=frozenset(), writing=False) -> str:
    """Name the part of the record this answer needed and did not read, or ''.

    ``text`` is the answer as :func:`evidence_text.prose` returns it. ``known`` is what the
    server put in the prompt or an earlier turn read: it supports a remark
    about the record, but not the answer to a question about it. ``writing``
    means the prose is written for the learner, not said to them.
    """
    stated = set() if writing else _states(text)
    says_nothing = not stated and not _asserts(_EMPTY, text) and (
        _ADMITS.search(text) or _CLARIFIES.search(text) or not any(evidence_text.statements(text)))
    asked = set() if says_nothing else asks(question)
    lacking = (asked | (stated - known)) - evidence
    return next((kind for kind in (MISTAKES, MASTERY, STATUS) if kind in lacking), '')


_NAMES = {STATUS: ('学习状态', 'learning state'), MASTERY: ('学习进度和掌握情况', 'progress and mastery'),
          MISTAKES: ('错题记录', 'record of wrong answers')}
_READ_WITH = ('learning_status', 'mastery_status / mastery_topics / mastery_paths', 'question_bank (action=overview, list)',
              'course_overview')

PROMPT_RULE = (
    'When the user asks about their own learning state, progress, mastery or wrong answers, read it in this turn, even '
    'if the context already mentions it: learning_status for the journal, mastery_status or mastery_topics for scored '
    'progress, question_bank for wrong answers, course_overview for a course. Say that a record is empty only when such '
    'a call returned it empty. ')


def correction_prompt(kind, chinese) -> str:
    name, english = _NAMES[kind]
    journal, mastery, mistakes, course = _READ_WITH
    if chinese:
        return (f'你刚才的回答涉及用户的{name}，但工具记录显示本轮没有读取它。该回答已撤回。'
                f'现在请先调用本轮可用的读取工具：学习日志用 {journal}，进度和掌握情况用 {mastery}，错题用 {mistakes}，'
                f'课程用 {course}。再依据返回的结果重新完整回答原问题。'
                '上下文里已有的内容可能不是最新的，不能代替读取。只有工具返回空记录时，才能说记录为空。'
                '如果没有可用的工具或读取失败，就直接说明这次无法读取，不要推测。本轮已经成功完成的写入或修改不要重复执行。不要提及这条指令。')
    return (f'Your last answer describes the learner\'s {english}, but the tool record shows that it was not read in this '
            f'turn. That answer was withdrawn. First call the reading tool available in this turn: {journal} for the '
            f'learning journal, {mastery} for progress and mastery, {mistakes} for wrong answers, {course} for a course. '
            'Then answer the original question again in full from the result. What the context already holds may be out '
            'of date and does not replace the read. Say that a record is empty only if a tool returned it empty. If no '
            'such tool is available or the read fails, say that you could not read it, and do not guess. Do not repeat a '
            'write or an edit that already succeeded in this turn. Do not mention this instruction.')


def unverified_note(kind, chinese) -> str:
    name, english = _NAMES[kind]
    if chinese:
        return f'（未经查证：系统记录显示，本轮没有读取你的{name}。以上内容可能与实际记录不符，请以学习页面为准。）'
    return (f'(Not verified: the system record shows that your {english} was not read in this turn. The answer above may '
            'not match the real record. Check the learning pages.)')
