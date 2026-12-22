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

from dataclasses import dataclass, replace
from functools import lru_cache
import re

MESSAGES_KEY = '_learner_messages'
MAX_CHARS = 4000
REMARK_CHARS = 1600
PASTE_CHARS = 1200  # texts to work on have their own room, so that they push no wish out
_PASTED_CHARS = 1500
_QUOTE_CHARS = 300
_WHOLE_CHARS = 500
_BODY_CHARS = 400
_EDGE_CHARS = 200
_LISTS = 5  # how many lists are looked for on one line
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
    r'(?:所有|全部|任何)的?(?:回答|回复|回覆|答案|解释|解釋)|(?:^|[，,。])\s*(?:请|請|你要|要)?(?:记住|記住|记得|記得)(?![了没沒])|'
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
    r'(?:短|慢|细|細|简短|簡短|简单|簡單|容易|简洁|簡潔|详细|詳細|具体|具體|清楚|通俗|易懂|生动|生動|有趣|轻松|輕鬆|正式|口语化|口語化)(?:一?点|一?點|一?些)|'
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
    r'(?:请|請|再|还是|還是)?(?:用|说|說|讲|講|加|带|帶|标|標|要|写|寫|给|給|少|多|只要?|改|换|換|切)?(?:成|回|个|個|些|点|點|上|得)?'
    r'(?:' + _LANGUAGE + r'|人话|人話|大白话|大白話|白话|白話|比喻|例子|页码|頁碼|废话|廢話|分点|分點|口语|口語|简洁|簡潔|精简|精簡|简短|簡短|图|圖|公式|出处|出處|'
    r'举例|舉例|分步|画图|畫圖|口诀|口訣|双语|雙語|中英(?:双语|雙語|对照|對照)|(?:详细|詳細|具体|具體|通俗|简单|簡單|生动|生動|慢|细|細|短|长|長|快|多|少)(?:一?[点點些])?)'
    r'(?:吧|就行|就好|即可|回答)?|(?:in )?' + _LANGUAGE + r'(?: please| again)?', re.IGNORECASE)
_BRIEF_LEAD = re.compile(r'(?:(?:好的?|嗯+|哦|对|對|行|可以|明白了?|懂了|知道了|谢谢|謝謝|继续|繼續|下一[题題个個]|不会|不會|ok(?:ay)?|next|continue|thanks|sure|yes|got it)[，,、。.!！\s]+)+', re.IGNORECASE)

# Words about the form of an answer. In a question or a casual remark they are
# the only sign that it may be a wish, so such a line is quoted, never dropped.
_FORM = re.compile(
    _LANGUAGE + r'|人话|人話|白话|白話|双语|雙語|表格|列表|emoji|表情|页码|頁碼|出处|出處|格式|排版|字数|字數|\d\s*字|篇幅|写全|寫全|标出|標出|步骤|步驟|关键词|關鍵詞|啰嗦|囉嗦|重点|重點|听不懂|聽不懂|多[来來给給讲講出]|我(?:是|只是)[^，,。？?]{1,10}[生党黨]|我[^，,。？?]{0,3}基[础礎]|一次[讲講给給]|分[几幾]次|先[做试試]|等我|[问問考]我|太[长長短难難快慢多少]|[长長短慢细細快]一?[点點些]|'
    r'简单|簡單|简短|簡短|简洁|簡潔|详细|詳細|通俗|口诀|口訣|举例|舉例|例子|比喻|术语|術語|小题|小題|出[题題]|提示|答案|版本|标题|標題|小结|小結|总结|總結|公式|图|圖|代码|代碼|'
    r'\b(?:answer|repl|short|simpl|long|slow|brief|format|table|bullet|quiz|hint|example|lines?\b|words?\b|headings?|summar|jargon|tone|step|emoji|latex)', re.IGNORECASE)
# No pattern here reads these languages, so what they say is quoted as well.
_OTHER_LANGUAGE = re.compile('[\u00e0-\u00ff\u0400-\u04ff\u0600-\u06ff\u0e00-\u0e7f\u3040-\u30ff\uac00-\ud7af]')
# Words that change or take back something said before.
_CHANGE = re.compile(
    r'还是|還是|要不|不如|不用|不必|免了|(?<![计計])算了|(?<![区區分识識特个個性级級类類差派])[别別](?![构構名的人处處])|不要|停(?![止留滞滯])|停止(?:用|加|画|給|给)|取消|(?<![交转轉置互变變兑])[换換](?![热熱能位])|改(?![变變善造组組性良])|改[变變](?:一下|主意)|加[回上]|才(?:要|需要|用|不)|放回|[还還]给我|恢复|恢復|放宽|放寬|也可以|也行|就行|可以了|能.{0,4}了|其实|其實|可否|是否|怎么样|怎麼樣|好不好|[吧呗唄][？?。!！]*$|'
    r'\b(?:back to|instead|anymore|any more|no more|again|skip|drop|stop|switch\w*|shall we|how about|what about|what if|why not|mind|actually|better|prefer|'
    r'(?:could|can|may|should) (?:this|it|the|we|I|you)|no)\b', re.IGNORECASE)
# A request for content. A limit said after it, or about "this passage", was
# meant for that one answer.
_TASK = re.compile(
    r'(?:^|[，,。；;：:]|\b(?:and|then)\s)\s*(?:请|請|帮我|幫我|麻烦|麻煩|你|再|给我|給我|能不能|可以|现在|現在|(?:could|can|would|will) you|please|now|\s)*'
    r'(?:(?:讲讲|講講|说说|說說|聊聊|谈谈|談談|介绍|介紹|(?:解释|解釋|讲|講|说|說)(?:一?下|明|这|這|那|什么|什麼)|翻译|翻譯|总结|總結|概括|归纳|歸納|分析|比较|比較|对比|對比|推导|推導|证明|證明|计算|計算|简述|簡述|'
    r'写(?:[一个篇]|\d)|寫(?:[一個篇]|\d)|画[一个张]|畫[一個張]|列举|列舉|出(?:[一几两]|\d+)道|改写|改寫|润色|潤色|批改|下列|选哪|選哪)(?!的?[时時]|要|都|请|請|用|不|的)|'
    r'(?:explain|describe|translate|summari[sz]e|compare|contrast|derive|prove|calculate|solve|draw|outline|walk me through|teach me|tell me|help me|show me|write|define|discuss|review|go over)\s+'
    r'(?!(?:like|as|in|it|things|everything|concepts?|short\w*|only|simply|briefly|answers?|when|step)\b))', re.IGNORECASE)
# The wording of an exercise. Its limits belong to that one answer.
_EXERCISE = re.compile(
    r'(?:概括|写出|寫出|求[下出证證解]|证明|證明|论述|論述|简述|簡述|试述|試述|分析|评析|評析|计算|計算|画出|畫出|推导|推導|解释|解釋)[^，,。]{0,4}(?:本文|本案|下列|下面|上述|划线|劃線|画线|材料|文中|函数|函數|主旨|经过|經過|过程|過程|原因|意义|意義|影响|影響|含义|含義|方程|反应|反應|结构|結構|机制|機制|转录|轉錄|[\u4e00-\u9fff]{2,})(?=.*[，,])|'
    r'(?:写|寫)一?[个個篇段封][^，,。]{0,8}(?:函数|函數|程序|代码|代碼|短文|作文|文章|信|邮件|郵件)|阅读下[面列]|閱讀下[面列]|作文要求|文体不限|文體不限|自拟|自擬|套作|答题卡|答題卡|不得抄袭|不得抄襲|泄露个人信息|[按根].{0,6}(?:写出|寫出|回答问题|回答問題)|'
    r'\b(?:answer sheet|in your own words|your own name|in this area|(?:for|of) each (?:answer|blank)|the passage|choose the|fill in|the test you use|the series|the following)\b', re.IGNORECASE)
# "解释的时候慢一点，不要跳步" speaks about every explanation.
_ALWAYS_SO = re.compile(r'的[时時]候|[时時][，,都要请請先]|都[用要按先给給]|跳步|每次|\bfor me\b', re.IGNORECASE)
# Takes back what was said before without naming it.
_UNDOES = re.compile(
    r'算了|想.{1,3}就|用吧|要吧|加上吧|可以用|用也[行可]|取消|撤|去掉|那[条條]|没说|沒說|不算|主意|后悔|後悔|恢复|恢復|照旧|照舊|正常|(?:以前|原来|原來|之前)(?:那样|那樣|一样|一樣|的样子|的樣子)|'
    r'\b(?:take (?:that|it) back|(?:drop|undo|scrap) (?:it|that|them)|bring (?:it|them) back|(?:go|back) to|normal\w*|(?:use|want|need) (?:it|them)|never ?mind|on second thought)\b', re.IGNORECASE)
_THIS_ONE = re.compile(r'[这這]一?(?:段|题|題|句|道|篇|页|頁|章|节|節|张|張|个词|個詞|个单词|個單詞|个字|個字|次)|'
                       r'\bthis (?:passage|question|sentence|paragraph|page|problem|word|chapter|text|time)\b', re.IGNORECASE)

# "要求：" opens a list whose items are instructions whatever their wording.
_LIST_HEAD = re.compile(
    r'(?:要求|规则|規則|规范|規範|注意(?:事项|事項)?|格式|requirements?|rules?|constraints?|format)'
    r'(?:[^：:\n]{0,8}[：:]|(?:如下|有|包括))\s*$|^\s*[【\[(（][^】\])）\n]{0,8}(?:要求|规则|規則|规范|規範|注意|格式|requirements?|rules?|format)[^】\])）\n]{0,4}[】\])）]\s*[：:]?\s*$', re.IGNORECASE)
_BARE_HEAD = re.compile(r'[\W_]*(?:我的|回答|以下|具体|具體|输出|輸出|my|the)?\s*(?:要求|规则|規則|规范|規範|注意(?:事项|事項)?|格式|requirements?|rules?|constraints?|format)(?:如下|有|包括|是)?[\W_]*', re.IGNORECASE)
# "以后每次讲解都这样：" opens such a list too, "把以下短文翻译成英文：" does not.
_WISH_HEAD = re.compile(r'这样|這樣|这几|這幾|顺序|順序|步骤|步驟|方式|注意|请你|請你|(?:以后|以後|之后|之後|[时時候])[：:]\s*$|\bplease\b|\b(?:when(?:ever)?|after|before) (?:you|I)\b|\bfor every\b', re.IGNORECASE)
_TEXT_FOLLOWS = re.compile(r'(?:下面|以下|下列|[这這]一?)的?(?:[一几幾]?[段篇句]|个?(?:句子|段落)|内容|內容|文|材料|邮件|郵件|题|題)|\b(?:this|following) (?:passage|text|paragraph|sentence|email|essay|question)', re.IGNORECASE)
_LIST_INLINE = re.compile(r'(?:^|[，,。])\s*(?:我的|回答|以下|格式|输出|輸出|具体|具體|my )?(?:要求|规则|規則|requirements?|rules?)\s*(?:如下|是)?\s*[：:]\s*\S', re.IGNORECASE)
_BULLET = re.compile(r'(?:[-*•·]|[(（]?\d{1,2}[.)）、．](?!\d)|[①-⑳]|[(（][一二三四五六七八九十][)）]|[一二三四五六七八九十][、.．])\s*')
# The same markers inside a line. Only a run that counts up from one is a list.
_MARK = re.compile(
    r'[(（](?P<round>\d{1,2})[)）]|(?:(?<![\w.(（])|(?<=[\u3400-\u9fff])(?<![第图圖表题題式例约約到至和及或]))(?P<digit>\d{1,2})[.)）、．](?!\d)|(?P<ring>[①-⑳])|'
    r'[(（](?P<hans>[一二三四五六七八九十])[)）]|(?<![\w(（])(?P<han>[一二三四五六七八九十])[、.．]|第(?P<nth>[一二三四五六七八九十])[条條点點步]?[，,、：:]|'
    r'\b(?P<word>first|second|third|fourth|fifth|sixth)(?:ly)?[,:]', re.IGNORECASE)
_COUNT = {name: at for names in ('一二三四五六七八九十', '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳', ('first', 'second', 'third', 'fourth', 'fifth', 'sixth'))
          for at, name in enumerate(names, 1)}
# "请回答下列问题：1. …" and "今天的总结请你：1. …" open a list for one time.
_ONCE = re.compile(
    r'^(?!.*(?:要求|规则|規則|格式|顺序|順序|注意)).*(?:回答|解答|作答|完成|翻译|翻譯|改正|改错|改錯|检查|檢查|比较|比較|填空|判断|判斷)[^，,。：:要时時]{0,8}[：:]?\s*$|给我讲[：:]?\s*$|給我講[：:]?\s*$|问题|問題|今天|今晚|明天|[这這本]次|'
    r'(?:老师|老師|学校|學校|他们?|他們|她们?|她們)[^，,。]{0,4}(?:要求|规定|規定|[说說])|'
    r'\b(?:answer|complete|check|translate|correct|solve|do)(?: (?:these|the|all|following|questions?|exercises?|sentences?))*\s*:?\s*$|\b(?:turn|make|put|change) (?:this|it)\b|\b(?:today|tonight|tomorrow|questions?)\b', re.IGNORECASE)
# "帮我写作文。要求：1. …" asks for one piece of work, "帮我做题时：1. …" does not.
_ORDERS = re.compile(
    r'(?:[帮幫给給]我|[让讓]我们?|[让讓]我們)(?:再|先|们|們)?(?:写|寫|做|出|来|來|列|整理|准备|準備|画|畫|[一两兩三\d])(?![^，,。：:]*[时時])', re.IGNORECASE)
_EVERY_TIME = re.compile(r'每次|每回|始终|始終|一直|永远|永遠|\b(?:always|never|every time|each time|whenever|for every|for each)\b', re.IGNORECASE)
_ASKS = re.compile(r'[？?]\s*[；;]?\s*$|^\s*(?:什么是|什麼是|为什么|為什麼|如何|怎么|怎麼|哪|what|why|how|which|who|when|where|name|define)\b', re.IGNORECASE)
_LONG_SENTENCE = re.compile(r'(?:[^。！？!?.]|\.(?!\s|$))+[。！？!?.]*')
# One line of a plan: a short label and a short rule.
_LABEL = re.compile(r'\s*' + _BULLET.pattern[:-3] + r'?\s*[^：:\s][^：:。！？!?]{0,23}[：:]\s*\S[^\n]{0,160}$')
_ANSWERED = re.compile(r'\s*(?:选项|選項|答案|解析|[A-Da-d][.、．)）])')
# These name a text too, but in a list of rules they are only the topic of one.
_PLAN_LABEL = re.compile(r'\s*' + _BULLET.pattern[:-3] + r'?\s*(?:第[一二三四五六七八九十][条條点點步]?[，,、]\s*|\w+,\s*)?(?:每[日天课課次])?(?:题目|題目|例句|句子|材料|课文|課文|段落|短文|原文|文章|作文|passages?|paragraphs?|texts?|sentences?|questions?)\s*[：:]', re.IGNORECASE)
_CLAUSE_END = re.compile(r'[，,。；;.!！]|\sand\s')

# "…好吗？" asks for agreement, not for an answer. "能不能…？" is a wish as well.
_TAG = re.compile(r'[，,\s]*(?:好吗|好嗎|好么|好不好|行吗|行嗎|行不行|可以吗|可以嗎|可以么|成吗|成嗎|'
                  r'\b(?:ok|okay|alright|all right|right|please))\s*[？?]+$', re.IGNORECASE)
_POLITE = re.compile(r'能不能|能否|是不是(?:应该|應該|可以|能)|可不可以|可以|麻烦|麻煩|(?:^|[，,])你?能[^？?]{0,12}(?:用|点|點|先|别|別|不)|你[^，,？?]{0,16}能|'
                     r'\b(?:could|can|would|will) (?:you|we)\b|\bplease\b|\bis it ok|\bpossible to\b', re.IGNORECASE)
# A question about the subject is answered in its own turn. One that speaks to
# the tutor, or about earlier and later answers, may be a wish.
_TO_TUTOR = re.compile(r'[你您我咱]|以后|以後|之后|之後|下次|后面|後面|前面|那[条條个個]|每|能[^？?]{0,12}[吗嗎不]|可以|怎么样|怎麼樣|如何[？?]|可好|好[吗嗎]|行[吗嗎不]|直接|规则|規則|规矩|規矩|说的|說的|这么|這麼|[呢吧呗][？?]*$|'
                       r'\b(?:you|we|I|me|my|mind|how about|what about|rules?|each|every|let[\'’]?s?|it)\b', re.IGNORECASE)
_SMALL_TALK = re.compile(r'(?:谢谢|謝謝|感谢|感謝|多谢|多謝|继续|繼續|好的?|嗯|哦|我?明白|我?懂|我?知道|了解|收到|我?记住|我?記住|下一[题題个個步章节節]?|接着|接著|开始|開始|是的|对的?|對的?|没有|沒有|没问题|不知道|不会|不會|可以|行|'
                         r'thanks|thankyou|okay|ok|goon|continue|next|yes|no|sure|gotit|please|老师|老師|了|吧|啊|呀|啦|呢|那|very|so|much|(?<=[续續])[讲講说說]|(?<=[谢謝])[你您])+', re.IGNORECASE)

_FENCE = re.compile(r'^[ \t]*(```|~~~).*?(?:^[ \t]*\1[^\n]*$|\Z)', re.DOTALL | re.MULTILINE)
_QUOTED = re.compile(r'“([^”\n]*)”|「([^」\n]*)」|『([^』\n]*)』|"([^"\n]*)"')
_CUT = '\ufffc'  # stands where a long passage was left out
_FROM_HERE = '\ufffb'  # what follows was probably written by somebody else
_LISTED = '\ufffa'  # ends the opening of a list that was typed on one line
_MASK = 0xE000  # private-use characters stand in for quoted text while matching
_SENTENCE = re.compile(r'(?:[^。！？!?；;\n.]|[.;](?!\s|$))+[。！？!?；;.]*')
# What the app adds to a message: the notes of the workbench composer (selected
# page elements, attachments, named classrooms), other bracketed notes, and the
# prompt of a scheduled reminder. None of it is the learner's wording.
_APP_NOTES = re.compile(r'(?:^|\n\n)\[The user (?:explicitly selected|attached|named|also named)\b.*', re.DOTALL)
_APP_LINE = re.compile(r'\s*\[\s*[A-Z][^\n]*\]\s*')
_REMINDER = 'The scheduled time has arrived. Deliver this reminder'
# "把下面这段翻译成英文：" is followed by somebody else's text, on the next lines
# or, after fewer words, on the same line. The first pattern names a text, the
# second only a kind of work, which a study plan names as well ("翻译：逐句对照").
_TEXT_HEAD = re.compile(
    r'原文|原句|例句|题干|題幹|题目|題目|材料|课文|課文|短文|[英中汉漢日]译|[英中汉漢日]譯|^\s*[译譯][：:]|[这這][一]?[段篇句]|(?:下面|以下)的?[^：:]{0,6}[段篇句文题題话話]|句子|段落|'
    r'(?:老师|老師|同学|同學|室友|朋友|教授|助教|家长|家長|妈妈|媽媽|爸爸|gpt|豆包|别人|別人|网上|網上|书上|書上|他们?|他們|她们?|她們)[^，,。：:我]{0,6}(?:说|說|讲|講|写|寫|问|問)过?[：:]|'
    r'\b(?:passage|paragraph|text|sentence|directions?|question|(?:teacher|professor|friend|classmate|boss|mom|dad|gpt|he|she|they|book|textbook)\b[^:]{0,20}\b(?:said|says|wrote|writes|told|asked))\b', re.IGNORECASE)
_WORK_HEAD = re.compile(
    r'翻译|翻譯|润色|潤色|批改|改写|改寫|[改找]错|[改找]錯|\b(?:translate|proofread|polish|rewrite|correct|explain) *(?:this|the|these|it|into[^:]*)?[^:]{0,20}:', re.IGNORECASE)
_WORK_ABOVE = re.compile(
    r'修改|改一?下|分析|总结|總結|概括|讲解|講解|解释|解釋|阅读|閱讀|看看?|文章|作文|邮件|郵件|什么意思|什麼意思|[对對][吗嗎]|怎么[说說翻]|怎麼[说說翻]|summari[sz]e|read|essay|email|letter', re.IGNORECASE)
_PASTE_ALONE = re.compile(
    r'\s*(?:请|請|帮我|幫我|麻烦|麻煩|please )*(?:翻译|翻譯|润色|潤色|批改|改写|改寫|translate|proofread|polish)(?:一下|下面?|以下|[这這]|我|的|[一几幾两兩]?[段篇句封]话?|话|句子|段落|文章|作文|短文|邮件|郵件|成'
    + _LANGUAGE + r'| this| it| the following| \w+| into ' + _LANGUAGE + r'){0,5}[。.!！]?\s*', re.IGNORECASE)

# "批改我的作文，先给分再改错" stands above the text as well.
_PASTE_AND = re.compile(
    r'\s*(?:请|請|帮我|幫我|麻烦|麻煩|你|please )*(?:翻译|翻譯|润色|潤色|批改|修改|改写|改寫|translate|proofread|polish|correct) ?(?:一下|下面|以下|[这這]|我的|[一几幾两兩]?[段篇句封]|作文|文章|this|my|the following)', re.IGNORECASE)


@dataclass(frozen=True)
class Said:
    """One line of the learner's words, as they are quoted."""
    text: str
    instruction: bool  # says how to answer, and not only for one question
    weight: int  # what stays longest: 4 said for good or takes something back, 3 another instruction, 2 may be one, 1 the rest, 0 a text to work on


@dataclass(frozen=True)
class _Piece:
    """One sentence; ``text`` has its quotations masked, for matching."""
    text: str
    kind: str  # 'wish', 'ask', 'remark', or 'cut' where a pasted text begins
    standing: bool = False  # said for the whole conversation


@dataclass(frozen=True)
class _Own:
    """The learner's typed text without quotations and pasted material."""
    text: str = ''
    quotes: tuple = ()
    partial: bool = False

    def full(self, text) -> str:
        """The exact words again: a wish is never shown with a hole in it."""
        return re.sub('[\ue000-\uf8ff]', lambda m: self.quotes[ord(m.group()) - _MASK], text.replace(_CUT, '[…]').replace(_FROM_HERE, '').replace(_LISTED, ''))


def _own_words(message) -> _Own:
    text = str(message or '').rpartition('[User Question]\n')[2]
    if text.startswith(_REMINDER):
        return _Own()
    text = _APP_NOTES.sub('', _FENCE.sub('\n', re.sub('[\ue000-\uf8ff\ufffa-\ufffc]', '', text)))
    lines = [line for line in text.splitlines() if not line.lstrip().startswith('>')]
    # A message that is nothing but one bracketed line was typed by the learner.
    text = '\n'.join([line for line in lines if not _APP_LINE.fullmatch(line)] or lines).strip()
    partial, lines = False, [part for line in text.split('\n') for part in _unfold(line)]
    text = '\n'.join(lines)
    at, start = _paste_begins(lines)
    before = '\n'.join([*lines[:at], lines[at][:start]]) if at is not None else ''
    # Far inside a long text such a heading is a part of that text.
    if before and (len(before) <= _BODY_CHARS or len(text) <= _PASTED_CHARS):
        # What somebody else wrote must not give orders, but it cannot be told
        # from "批改我的作文" and the learner's own rules below it. So it stays
        # with the request, as one line that carries no number.
        body = '\n'.join([lines[at][start:], *lines[at + 1:]]).strip()
        if len(body) > _BODY_CHARS:
            # The learner's own words stand next to the request or at the end.
            below = [line for line in body.split('\n') if line.strip()]
            first = _edge(below)
            edge = [*first, _CUT, *_edge(below[len(first):][::-1])[::-1]]
            body, partial = '\n'.join(edge), True
        text = f'{before}\n{_FROM_HERE}\n{body}'
    elif len(text) > _PASTED_CHARS:
        parts = [part for part in re.split(r'\n\s*\n', text) if part.strip()]
        if len(parts) < 2:
            parts = [part for part in lines if part.strip()]
        ends = parts[:1] + parts[-1:] if len(parts) > 1 else []
        text, partial = '\n\n'.join(part for part in ends if len(part) <= _PASTED_CHARS), True
    quotes = []

    def mask(hit):
        nonlocal partial
        inner = next(group for group in hit.groups() if group is not None)
        if len(inner) < 6 or len(quotes) >= 6000:
            return hit.group()
        partial = partial or len(inner) > _QUOTE_CHARS
        quotes.append(inner if len(inner) <= _QUOTE_CHARS else f'{inner[:40]} [{len(inner) - 40} characters left out]')
        return hit.group()[0] + chr(_MASK + len(quotes) - 1) + hit.group()[-1]

    text = _QUOTED.sub(mask, text)
    return _Own(text, tuple(quotes), partial)


def _unfold(line) -> list[str]:
    """The lines that a list of wishes typed on one line would have had.

    "以后都按这几条来：1. …；2. …。先讲酶。" gives the opening, its items and
    the rest. A line without such a list stays as it is.
    """
    if len(line) > _PASTED_CHARS:
        return [line]
    shape = _shape(line)
    runs, open_runs = [], {}
    for mark in _MARK.finditer(shape):
        style = mark.lastgroup
        number = _COUNT.get(mark[style].lower()) or int(mark[style])
        if number == 1:
            runs.append([mark])
            open_runs[style] = runs[-1]
        elif style in open_runs and number == len(open_runs[style]) + 1:
            open_runs[style].append(mark)
    found, at, since = [], 0, 0
    for run in [run for run in runs if len(run) > 1][:_LISTS]:
        if run[0].start() < at:
            continue
        # The last item ends with its sentence; what follows is no part of the list.
        last = _SENTENCE.match(shape, run[-1].end())
        end = last.end() if last else len(line)
        marks = [*(mark.start() for mark in run), end]
        parts = list(zip(marks, marks[1:]))
        start = _last_sentence(shape, since, marks[0])
        head = line[start:marks[0]].strip()
        if _opens_items(shape[at:start], shape[start:marks[0]].strip(), [_BULLET.sub('', shape[one:two], count=1) for one, two in parts], counted=True):
            found += [*_by_semicolon(line[at:start]), head + _LISTED, *(line[one:two].strip() for one, two in parts), '']
            at = end
        since = max(end if at == end else marks[0], since)
    return [*found, *_by_semicolon(line[at:])] if at else _by_semicolon(line)


def _by_semicolon(text) -> list[str]:
    """:func:`_unfold` for "以后都这样：…；…；…。", where nothing is counted."""
    if not re.search('[：:].*[；;]', text) or _LIST_INLINE.search(text):
        return [text]
    shape = _shape(text)
    found, at = [], 0
    for sentence in _LONG_SENTENCE.finditer(shape):
        colon = re.search('[：:]', sentence.group())
        if not colon:
            continue
        colon = sentence.start() + colon.end()
        parts = [part.span() for part in re.compile('[^；;]+[；;]*').finditer(shape, colon, sentence.end()) if part.group().strip()]
        start = _last_sentence(shape, sentence.start(), colon)
        if len(parts) > 1 and _opens_items(shape[at:start], shape[start:colon].strip(), [shape[one:two] for one, two in parts], counted=False):
            found += [text[at:start], text[start:colon].strip() + _LISTED, *(text[one:two].strip() for one, two in parts), '']
            at = sentence.end()
    return [*found, text[at:]] if at else [text]


def _shape(text) -> str:
    """``text`` with its quotations blanked: a list inside one is not the learner's."""
    return _QUOTED.sub(lambda hit: hit[0][0] + '\ue000' * (len(hit[0]) - 2) + hit[0][-1], text)


def _last_sentence(text, start, end) -> int:
    """Where the last sentence of ``text[start:end]`` begins."""
    while end > start and text[end - 1] in ' \t。！？!?；;.':
        end -= 1
    return max(start, *(text.rfind(mark, start, end) + 1 for mark in '。！？!?；;'))


def _opens_items(before, head, items, counted) -> bool:
    """Whether these are the learner's wishes, and not facts, an exercise or one task."""
    if not head or len(head) > 120:
        return False
    standing = _STANDING.search(head)
    if standing and (counted or _WISH_HEAD.search(head)):
        return True
    if not standing and (any(rule.search(head) for rule in (_TASK, _EXERCISE, _THIS_ONE, _TEXT_FOLLOWS, _TEXT_HEAD))
                         or not _EVERY_TIME.search(head) and (_ONCE.search(head) or _ORDERS.search(before + head) or any(map(_ASKS.search, items)))):
        return False
    lasting = standing or _FOR_GOOD.search(head) or _WISH_HEAD.search(head) or _LIST_HEAD.search(head.rstrip(' ，,：:') + '：')
    if counted and _BARE_HEAD.fullmatch(head) or lasting and _ADDRESSED.search(head):
        return True
    return bool((lasting or _ADDRESSED.search(head)) and any(_is_instruction(item[:120]) for item in items))


def _edge(lines, longest=_EDGE_CHARS) -> list[str]:
    """The lines from the start, up to a longer one, that fit into ``_EDGE_CHARS``."""
    kept, size = [], 0
    for line in lines:
        size += len(line)
        if len(line) > longest or size > _EDGE_CHARS:
            break
        kept.append(line)
    return kept


def _paste_begins(lines):
    """``(line, column)`` where a text to work on begins, or ``(None, 0)``."""
    written = [at for at, line in enumerate(lines) if line.strip()]
    listed = bulleted = False
    # Three such lines make a plan, unless they are the parts of one question.
    labels = 0 if any(_ANSWERED.match(line) for line in lines) else sum(bool(_LABEL.match(line)) for line in lines)
    for index, at in enumerate(written):
        line, follows = lines[at], index + 1 < len(written)
        bullet = _BULLET.match(line.strip())
        if line.endswith(_LISTED):
            listed, bulleted = True, follows and bool(_BULLET.match(lines[written[index + 1]]))
            continue
        # A kind of work in a list of rules, or among several such lines, is the
        # learner's plan: "1. 题目：每次一道 / 2. 翻译：逐句对照".
        inside = listed and (bool(bullet) or not bulleted)
        plan = inside or labels > 2
        heads = 0
        for head in re.finditer(r'[^：:。！？!?；;]{1,60}[：:]', line):
            if (heads := heads + 1) > 5:
                break
            # "要求：用被动语态。原句：…" has the learner's own rules first.
            if _opens_list(head.group()):
                continue
            rest = line[head.end():].strip()
            inline, names = bool(rest), _TEXT_HEAD.search(head.group())
            if plan and inline and not (_CJK.search(head.group()) and len(re.findall('[A-Za-z]{2,}', rest)) > 2 and not _CJK.search(rest)):
                # "翻译：Never put off…" is a text in a plan as well.
                if not names or _PLAN_LABEL.fullmatch(head.group()):
                    continue
            if names or _WORK_HEAD.search(head.group()) or not inline and _WORK_ABOVE.search(head.group()):
                if inline or follows:
                    return at, head.end()
        if not heads and follows and (len(line) <= 60 and _PASTE_ALONE.fullmatch(line) or len(line) <= 120 and _PASTE_AND.match(line) and not re.search('的[时時]候|要求|规则|規則', line)):
            return at, len(line)
        if _opens_list(line):
            listed = True
            bulleted = follows and bool(_BULLET.match(lines[written[index + 1]].strip()))
    return None, 0


def _opens_list(line) -> bool:
    """Whether the lines after this one are the learner's own list of wishes."""
    return bool(line.endswith(_LISTED) or _LIST_HEAD.search(line)) or bool(
        line.rstrip().endswith((':', '：')) and not _TEXT_FOLLOWS.search(line)
        and (_WISH_HEAD.search(line) or _STANDING.search(line) or _FOR_GOOD.search(line)))


def _is_instruction(piece) -> bool:
    if (_STANDING.search(piece) or _LENGTH_WORDS.search(piece) or _LIST_INLINE.search(piece) or _WITHDRAWS.search(piece)
            or _ALLOWS.search(piece) or _BRIEF.fullmatch(piece.strip(' 。.！!~'))):
        return True
    return _about_form(piece)


def _about_form(piece) -> bool:
    for rule in (_CONSTRAINT, _MANNER):
        for hit in rule.finditer(piece):
            start = max((m.end() for m in _CLAUSE_END.finditer(piece, 0, hit.start())), default=0)
            end = _CLAUSE_END.search(piece, hit.end())
            clause = piece[start:end.start() if end else len(piece)]
            if _ADDRESSED.search(clause) or _ABOUT_ANSWERS.search(clause):
                return True
    return False


def _piece(text) -> _Piece | None:
    wish = _BRIEF_LEAD.sub('', _TAG.sub('', text))
    if not _key(wish) or _SMALL_TALK.fullmatch(_key(wish)):
        return None
    standing = bool(_STANDING.search(wish))
    if wish.endswith(('?', '？')):
        bare = wish.rstrip('?？')
        # "以后考试会考这个吗？" asks; "以后能不能都用中文？" wishes.
        if re.search(r'(?:要|用|该|該)不(?:要|用|该|該)', bare) or not (_BRIEF.fullmatch(bare) or (_POLITE.search(bare) or standing and _FORM.search(bare)) and _is_instruction(bare)
                or standing and _about_form(bare)):
            return _Piece(text, 'ask')
    if _is_instruction(wish.rstrip('?？')):
        return _Piece(text, 'wish', standing or bool(_FOR_GOOD.search(wish)))
    return _Piece(text, 'ask' if _TASK.search(wish) else 'remark')


def _pieces(text) -> list[_Piece]:
    """The learner's sentences in order; the items of a list of wishes as one each."""
    found = []
    in_list = standing = bulleted = blank = False
    for line in text.split('\n'):
        line = line.strip()
        if not line:
            blank = True
            continue
        if line in (_CUT, _FROM_HERE):
            found.append(_Piece(line, 'cut'))
            in_list = False
            continue
        bullet = _BULLET.match(line)
        item = line[bullet.end():] if bullet else line
        if _opens_list(line):
            # After "write an essay." the list belongs to that essay.
            in_list, bulleted = True, False
            standing = bool(_STANDING.search(line) or _FOR_GOOD.search(line)) or not any(piece.kind == 'ask' for piece in found)
            if not _BARE_HEAD.fullmatch(line):
                found.append(_Piece(line, 'wish', standing))
        elif in_list and item and (bullet or not bulleted and not blank and not item.endswith(('?', '？'))):
            bulleted = bulleted or bool(bullet)
            found.append(_Piece(item, 'wish', standing or bool(_STANDING.search(item) or _FOR_GOOD.search(item))))
        elif item:
            in_list = False
            # One line with its own "要求：" is kept whole: its parts belong together.
            sentences = [item] if _LIST_INLINE.search(item) else [m.group().strip() for m in _SENTENCE.finditer(item)]
            found.extend(filter(None, map(_piece, sentences)))
        blank = False
    return found


@lru_cache(maxsize=1024)
def _read_short(message) -> tuple[_Own, tuple[_Piece, ...]]:
    own = _own_words(message)
    return own, tuple(_pieces(own.text))


def _read(message) -> tuple[_Own, tuple[_Piece, ...]]:
    """A message and its sentences. Every turn reads the whole conversation again."""
    message = str(message or '')
    return (_read_short if len(message) <= 8000 else _read_short.__wrapped__)(message)


def _key(text) -> str:
    # "+" and "#" stay: C++ and C# are not the same wish.
    return re.sub(r'[^\w+#]+|_', '', text).lower()


def _changes(piece) -> bool:
    if len(piece.text) > 120 or _THIS_ONE.search(piece.text):
        return False
    return bool(_UNDOES.search(piece.text) or _CHANGE.search(piece.text) and (_FORM.search(piece.text) or _ABOUT_ANSWERS.search(piece.text)))


def _lasts(pieces, at) -> bool:
    """Whether a wish was meant for more than the question it came with."""
    piece = pieces[at]
    return (piece.standing or bool(_WITHDRAWS.search(piece.text) or _ALLOWS.search(piece.text)) or not (
        _THIS_ONE.search(piece.text) or _TASK.search(piece.text) or _EXERCISE.search(piece.text) and not _ALWAYS_SO.search(piece.text) or any(before.kind == 'ask' for before in pieces[:at])))


def _rows(own, pieces, current):
    """The lines that one message adds to the list, and whether some of it was
    left out because it looks like a pasted text."""
    end = next((at for at, piece in enumerate(pieces) if piece.kind == 'cut'), len(pieces))
    if current:
        # The model is answering this message anyway; only its wishes are repeated.
        return [Said(own.full(piece.text), True, 4) for piece in pieces[:end] if piece.kind == 'wish'], False
    rows, tied = [], []
    for at, piece in enumerate(pieces[:end]):
        change = _changes(piece)
        if piece.kind == 'wish' and _lasts(pieces, at):
            rows.append(Said(own.full(piece.text), True, 4 if change or piece.standing else 3))
        elif piece.kind == 'wish':
            tied.append(piece)
        elif len(_key(piece.text)) >= 2:
            question = piece.text.endswith(('?', '？'))
            tutor = _TO_TUTOR.search(piece.text) or _POLITE.search(piece.text)
            form = _FORM.search(piece.text) or _OTHER_LANGUAGE.search(piece.text) or _ABOUT_ANSWERS.search(piece.text) and _ADDRESSED.search(piece.text)
            # "更难一点？" and "怎么没有了？" ask for something without naming it.
            about_us = len(piece.text) <= 60 and not _has_subject(piece.text)
            short = len(piece.text) <= 24 and not _CONTENT.search(piece.text.rstrip('吗嗎?？'))
            if change or form or tutor or about_us or short or not question:
                rows.append(Said(own.full(piece.text), False, 4 if change else 2 if about_us and not _STUDY_TALK.search(piece.text) or form and (tutor or piece.kind == 'remark') else 1))
    below = pieces[end:]
    if below:
        head, _, body = own.text.partition(_FROM_HERE)
        lines = [line for line in body.split('\n') if line.strip()]
        # Chinese beside an English essay is the learner's own.
        english = 0 < len([line for line in lines if line != _CUT and not _CJK.search(line)]) >= len([line for line in lines if _CJK.search(line)])
        # So are, most likely, short lines at its edge that say how to work.
        first = _edge(lines, 60)
        last = _edge(lines[len(first):][::-1], 60)[::-1]
        rules = [line for line in first + last if line != _CUT and (_RULE.search(line) or any(piece.kind == 'wish' for piece in _pieces(line)))
                 and bool(_CJK.search(line)) == bool(_CJK.search(head))] or english and [line for line in lines if _CJK.search(line)] or _RULE.findall(head)
        hidden = _CUT in body
        if rules and len(body) > _EDGE_CHARS:
            shown = [line for line in lines if line in first or line in last or english and _CJK.search(line)]
            hidden, lines = hidden or len(shown) < len(lines), [line for line in shown if line != _CUT] + [_CUT]
        if rules or hidden or any(piece.kind == 'wish' or piece is below[-1] and len(piece.text) <= 60 for piece in below[1:]):
            whole = own.full(' '.join(f'{head} {" ".join(lines)}'.split()))
            hidden = hidden or len(whole) > 2 * _WHOLE_CHARS
            # A rule stays longer than the texts that are pasted after it.
            rows = [row for row in rows if row.instruction or row.text not in whole]
            return [*rows, Said(_WITH_TEXT + ('[…] ' + whole[-2 * _WHOLE_CHARS:] if len(whole) > 2 * _WHOLE_CHARS else whole), False, 2 if rules else 0)], hidden
    if tied:
        # A limit without its question would read as a rule for every answer.
        whole = ' '.join(own.text.replace(_FROM_HERE, '').split())
        if len(whole) > _WHOLE_CHARS or own.partial:
            first = next((piece for piece in pieces if piece.kind == 'ask'), None)
            whole = f' {_CUT} '.join(piece.text for piece in ([first] if first and first not in tied else []) + tied)
        rows = [row for row in rows if row.instruction or row.text not in own.full(whole)] + [Said(own.full(whole), False, 2)]
    return rows, end < len(pieces)


_CJK = re.compile('[\u3400-\u9fff]')
_WITH_TEXT = '[a request and the text below it; part of it may be pasted material] '
_RULE = re.compile(r'先[^，,。]{1,12}[，,]?(?:再|然后|然後|后|後)|都[要先给給用只得按]|只[要给給改看讲講]|[每所][次篇句段有]|以后|以後|不要|别(?![人的])|\b(?:always|never|every time|from now on|first|only|don[\'’]t|do not)\b', re.IGNORECASE)


def _said(messages, remarks=True) -> tuple[list[Said], int, int]:
    """What the learner stated, oldest first; how many messages were read in part;
    and how many lines were passed over.

    Patterns miss wordings and whole languages. A miss must not hide a request,
    so statements that no pattern recognised are kept as well. Without
    ``remarks`` only those that may say how to answer are.
    """
    found, partial, passed = {}, 0, 0
    for index, message in enumerate(messages):
        current = index == len(messages) - 1
        own, pieces = _read(message)
        rows, hidden = _rows(own, pieces, current)
        partial += (own.partial or hidden) and not current
        for row in rows:
            if row.weight == 1:
                if not remarks:
                    passed += 1
                    continue
                row = replace(row, weight=2 if index < _OPENING else 1)
            key = _key(row.text)
            if key:
                found.pop(key, None)  # a repeated sentence takes its newest place
                found[key] = row
    return list(found.values()), partial, passed


def collect(messages) -> list[Said]:
    """Every instruction in the learner's messages, oldest first."""
    return [row for row in _said(messages)[0] if row.instruction]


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


def _within(rows) -> set[int]:
    """The rows that fit. Among those that decide how to answer, a newer one is
    never left out before an older one: a wish must not outlive the line that
    took it back."""
    kept = set()
    for weights, budget in (((4, 3), MAX_CHARS), ((2, 1), REMARK_CHARS), ((0,), PASTE_CHARS)):
        for weight in weights:
            for row in reversed([row for row in rows if row.weight == weight]):
                budget -= len(row.text)
                if budget < 0:
                    break
                kept.add(id(row))
    return kept


def prompt_block(context) -> str:
    """The numbered list for the system prompt, or '' when nothing was asked."""
    # In a lesson nearly every message is an answer to a question, not a request.
    return block_for(_messages(context), remarks=not context.metadata.get('mastery_mode'))


def _listing(messages, *, remarks) -> str:
    """The quoted lines, with a note for whatever was left out, or ''."""
    said, partial, passed = _said(messages, remarks)
    kept = _within(said)
    lines, number = [], 0
    for row in said:
        if id(row) not in kept:
            continue
        number += row.instruction
        lines.append(f'{number}. {row.text}' if row.instruction else '- ' + row.text)
    # Never drop anything silently.
    if left := len(said) - len(kept):
        lines.append(f'({left} more did not fit here. They are in the earlier conversation messages, and one of them may change a line above.)')
    if partial:
        lines.append(f'({partial} earlier message(s) were long or contained pasted text. Only the learner\'s words around it '
                     'were read for this list; look in the conversation for instructions in the middle.)')
    if passed:
        # Without their number: a text that changes is sent again in every turn.
        lines.append("(Other lines are not listed, because most of what a learner writes in a lesson is an answer. If one of them in the "
                     'conversation says how to teach, it still applies.)')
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


_DASH_LINES = ('Lines with a dash are other things the learner said. Most are finished or only information, and a limit that '
               'stands beside one question was meant for that question. But one that says how to answer from then on, what to '
               'include or leave out, or that changes or takes back an earlier line, counts as an instruction as well, even '
               'when it is put as a question.\n')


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
# Only a plain ban counts, clause by clause: whatever else the message says must
# leave the topic alone. As soon as a later message touches it in any other way
# the check is off, because a wrong rewrite takes away what the learner just
# asked for, and a missed one only leaves the list.

# What may stand in a clause beside a plain ban: nobody's scope, no task.
_PLAIN_WORD = re.compile(
    r'从现在开始|從現在開始|从现在起|從現在起|从今以后|從今以後|接下来|接下來|的时候|的時候|能不能|可不可以|千万|千萬|(?:别|別|不要)忘了|'
    r'(?:以后|以後|今后|今後|往后|往後|后面|後面)的?|[请請]你?|麻烦你?|麻煩你?|(?:每|所有|全部|任何|全程|一直|始终|始終|一定|务必|務必|记住|記住|记得|記得)[次个個条條]?的?|'
    r'(?:回答|回复|回覆|答案|输出|輸出|讲解|講解|解释|解釋|内容|內容|格式)(?:时|時|里|裡|中)?|字数|字數|长度|長度|你|您|我|也|都|就|要|而且|并且?|並且?|同时|同時|另外|那么?|那麼?|'
    r'\b(?:from now on|in future|going forward|I (?:already )?(?:said|told you|asked for)|(?:could|can|would|will) you|please|all|your|the|answers?|replies|reply|responses?|every|each|'
    r'keep|make sure|be sure|remember|i|in|to|and|but|also|so|then|you|must|should|be|short)\b|\s', re.IGNORECASE)
_BAN = (r'(?:(?:不要|别|別|不用|不需要|不许|不許|不准|禁止|避免)(?:再|给我|給我|在?回答(?:里|裡|中))*(?:用|使用|出现|出現|加|画|畫|列|做|有|输出|輸出|发|發|带|帶|放|附)?(?:任何)?\s*|'
        r'\b(?:no(?: more)?|without|avoid|do(?: not|n[\'’]t) (?:use|want|give me|include)|not to use|never use|stop using)\s+(?:any\s+|using\s+)*)')
_BAN_END = (r'(?:形式|格式|符号|符號|输出|輸出|呈现|呈現|来?回答|來回答|了|啦|哦|哈|谢谢|謝謝|please|anymore|any more|again|at all|from now on|going forward|in (?:your|the|any)|answers?|replies|responses?|\s)*$')
# "表格就不要用了" names the thing first.
_BAN_AFTER = r'(?:就|都|也|以后|以後|\s)*(?:不要|别|別|不许|不許|不准|禁止)(?:再)?(?:用|使用|出现|出現|有|画|畫|列|加)了?$'
# "你都不用表格" and "You don't use tables" only describe.
_DESCRIBES = re.compile(r'[你您][^请請]*$|\byou\b[^.]*$', re.IGNORECASE)
# "你怎么又用表格了？" and "不是说过不要用表格吗？" are about a ban and confirm it.
_AGAIN = (r'^(?:你|怎么|怎麼|为什么|為什麼|为啥|為啥|\s)*(?:又|还在|還在)(?:给我|給我)?(?:用|出现|出現|有|画|畫|列|发|發|加)了?(?:一?[个個张張])?',
          r'^(?:why (?:did|are|do) )?you(?:[\'’]re)? (?:still |again )?(?:us(?:e|ed|ing)|put|add(?:ed)?) (?:an? )?')
_SAID_SO = re.compile(r'^(?:我)?(?:之前|前面|刚才|剛才)?不是(?:都|已经|已經)?(?:说|說|讲|講|告诉|告訴)(?:过|過|了|好|你)*(.+?)了?[吗嗎]$')
# Anything here makes a wish conditional or partial, which is the model's to judge.
_CONDITION = re.compile(r'除非|除了|除外|以外|之外|如果|若是|的时候|的時候|只有|仅|僅|部分|也行|也可以|都行|随你|隨你|看你|尽量|盡量|'
                        r'\b(?:unless|except|if|when|while|until|for|where|but use|prefer\w*|try)\b', re.IGNORECASE)
_FREES = re.compile(
    r'(?<!不)随[意便你]|(?<!不)隨[意便你]|例外|破例|\bexception|你看着办|你看著辦|自[己由]?[定选選]|改主意|都行|都可以|怎么[^，,。]{0,6}怎么|怎麼[^，,。]{0,6}怎麼|不限|没有?(?:任何|什么|什麼)?[^，,。]{0,4}(?:要求|限制)|沒有?(?:任何|什麼)?[^，,。]{0,4}(?:要求|限制)|'
    r'(?:之前|前面|上面|刚才|剛才|原来|原來)的?[^，,。]{0,6}(?:规矩|規矩|规则|規則|规定|規定|限制|要求|说的|說的)|'
    r'\b(?:any (?:format|style|form|layout)|however you|never ?mind|scrap|forget|ignore|cancel|drop|lift|changed? my mind|up to you|whatever|your choice|earlier rules?)\b', re.IGNORECASE)
# The newest message must be a plain question or request about the subject. Any
# other wording ("左边写酶，右边写底物") may ask for the banned form by another name.
_CONTENT = re.compile(
    r'什么|什麼|怎么|怎麼|怎样|怎樣|如何|哪|谁|誰|多少|是否|[吗嗎]|[几幾][种種个個步类類]|区别|區別|不同|异同|異同|差别|差別|定义|定義|机制|機制|机理|機理|原理|作用|过程|過程|特点|特點|功能|意义|意義|结构|結構|(?<![没沒])(?:关系|關係)|影响|影響|例子|'
    r'\b(?:what|why|how|which|who|when|where|is|are|does|do|did|differences?|mechanisms?|roles?|functions?|definitions?|structures?|examples?)\b', re.IGNORECASE)
_CONFUSED = re.compile(r'^(?:我)?(?:还是|還是)?(?:不懂|没懂|沒懂|不明白|没听懂|沒聽懂)|\bI (?:still )?don[\'’]t (?:get|understand)\b', re.IGNORECASE)
# Everyday words, and words about lessons and answers. What is left of a sentence
# without them names its subject: "反馈抑制怎么解除？" does, "怎么不用了？" and
# "加回来吧" do not. Ways to take something back are endless; everyday words are not.
_EVERYDAY = re.compile(
    r'[讲講说說写寫做想看用办辦]法|[小放开開担擔耐用]心|[努压壓能费費吃]力|光(?=[看是有靠听聽文字用])|从(?!句)|格式|形式|排版|版式|版面|布局|样式|樣式|样子|樣子|风格|風格|内容|內容|文字|文本|大段|段落|手机|手機|电脑|電腦|屏幕|螢幕|平板|键盘|眼睛|眼花|看花|机器人|機器人|放松|放鬆|轻松|輕鬆|打印|列印|考研|背|过期|過期|作业|作業|流水账|流水賬|光秃秃|光禿禿|一刀切|单调|單調|枯燥|呆板|生硬|啰嗦|囉嗦|舒展|适应|適應|指出|指[的着著]|错误|錯誤|脑子|腦子|直观|直觀|清楚|清爽|清晰|好看|难看|難看|舒服|费劲|費勁|吃力|累|头疼|頭疼|头大|頭大|憋屈|憋着|死板|死守|严格|嚴格|灵活|靈活|自由(?!能)|随意|隨意|随便|隨便|随时|隨時|'
    r'方便|合适|合適|适当|適當|适合|適合|必要|需要|特殊|情况|情況|一般|普通|平时|平時|通常|正常|例外|处理|處理|强求|強求|绝对|絕對|规矩|規矩|规则|規則|规定|規定|要求|限制|约束|約束|条件|條件|习惯|習慣|反悔|后悔|後悔|收回|撤回|取消|恢复|恢復|解除|放开|放開|解禁|放宽|放寬|发挥|發揮|考虑|考慮|决定|決定|选择|選擇|判断|判斷|觉得|覺得|感觉|感覺|'
    r'喜欢|喜歡|希望|愿意|願意|满意|滿意|意思|突然|忽然|其实|其實|确实|確實|当真|當真|在意|介意|玩笑|手滑|对不上|對不上|对号|對號|抓不住|分不清|一眼|一目了然|呈现|呈現|展示|表达|表達|解释|解釋|讲解|講解|说明|說明|回答|答案|回复|回覆|比较|比較|对比|對比|总结|總結|归纳|歸納|复习|復習|学习|學習|针对|針對|'
    r'改变|改變|变样|變樣|主意|误会|誤會|误解|誤解|理解|明白|知道|认真|認真|着急|著急|抱歉|不好意思|对不起|對不起|麻烦|麻煩|谢谢|謝謝|[上下]课|[上下]課|课本|課本|教材|笔记|筆記|老师|老師|同学|同學|朋友|[昨今明后後前]天|刚才|剛才|刚刚|剛剛|最近|最初|[原本][来來]|原本|开始|開始|结束|結束|时候|時候|时间|時間|地方|东西|東西|事情|问题|問題|方法|方式|办法|辦法|'
    r'[\s\W\d_]|[的了吗嗎呢吧啊呀啦嘛哦嗯哈哎唉噢诶哇哟咯我你您他她它们們咱俺谁誰这這那哪此其某个個些种種样樣么麼什甚怎为為何多少几幾每各全都也还還又再才就只却仍已曾刚剛将將很太真挺好更最极極非够夠越总總老常可以能会會要想应應该該得必须須需是有没沒不无無别別莫勿被把给給让讓叫使跟和与與或对對從到在向往于於按照依像似如若因所虽雖然而且但即便管除一二三四五六七八九十百半两兩零第次遍回下上中里裡外内內前后後先早晚久旧舊新旁边邊头頭尾末间間'
    r'看听聽说說讲講写寫读讀问問答话話谈談聊弄搞来來去走进進出起开開关關停放拿带帶加减減少删刪改换換变變选選挑定算试試帮幫教学學懂忘记記找见見遇送交发發贴貼标標注画畫列排分配做用行成罢罷罪错錯难難易快慢长長短大小高低简簡单單复複杂雜细細粗深浅淺乱亂整齐齊全完点點条條句字词詞题題章节節课課页頁块塊段篇本版张張步道天日月年週周今昨明现現当當时時候号號'
    r'干乾严嚴狠松鬆素纯純提转轉爱愛怕恨烦煩急忙闲閒困饿餓疼痛死活命吃喝玩睡觉覺醒笑哭气氣棒牛赞讚酷美丑醜漂亮之重着著清事密麻免啥类類自己比打偶尔爾系係手拿走跑坐站吵懒懶惨慘晕暈绕繞断斷差靠替代顾顧盯翻滚滾挤擠塞堆铺鋪盖蓋住俩倆仨咋嘛嗯嗷呃咦哟呵嘻呜嗚呐噜些者亦及并並拜托請请劳勞驾駕嘿喂哼诺諾憋守满滿空直接接受允许許准準禁止同意也罢算效果情]'
    r'|\b(?:[a-z]|the|an|and|or|but|so|if|then|than|as|at|by|for|from|in|into|of|off|on|out|over|to|up|with|without|about|after|before|again|all|any|both|each|every|few|less|more|most|much|many|no|not|nor|none|one|ones|two|first|last|next|once|only|other|same|some|such|too|very|just|even|also|still|yet|ever|never|always|now|here|there|'
    r'then|when|where|why|how|what|which|who|whose|while|because|though|until|this|that|these|those|he|she|it|its|we|us|our|you|your|yours|they|them|their|my|me|mine|be|am|is|are|was|were|been|being|do|does|did|done|doing|don|doesn|didn|isn|aren|wasn|won|wouldn|couldn|shouldn|can|cannot|could|may|might|must|shall|should|will|would|have|has|had|having|ll|ve|re|'
    r'get|gets|got|go|goes|going|gone|went|come|comes|came|back|put|take|took|taken|make|makes|let|lets|give|gave|given|keep|kept|leave|left|bring|brought|turn|turned|drop|scratch|disregard|ignore|forget|forgot|cancel|undo|scrap|lift|use|used|using|uses|want|wanted|wants|need|needed|needs|like|liked|love|prefer|preferred|miss|missed|try|tried|see|saw|seen|look|looks|looked|looking|show|shown|read|reading|say|said|saying|'
    r'tell|told|ask|asked|asking|talk|mean|meant|think|thought|know|knew|feel|felt|guess|suppose|supposed|seem|seems|decide|choose|judge|judg?ment|call|mind|change|changed|changes|happen|happened|work|works|help|helps|start|started|stop|stopped|apply|applied|applies|suit|suits|fit|fits|depend|depends|matter|matters|'
    r'good|better|best|bad|worse|worst|nice|nicer|great|fine|ok|okay|yes|yeah|no|nope|sure|please|thanks|thank|sorry|oops|hey|hi|hello|hmm|well|right|wrong|true|really|actually|maybe|perhaps|probably|anyway|instead|though|else|away|together|kind|sort|way|ways|thing|things|stuff|lot|bit|little|big|small|long|longer|short|shorter|hard|harder|easy|easier|clear|clearer|simple|simpler|plain|strict|free|freely|flexible|'
    r'old|older|new|style|styles|layout|format|look|text|texts|wall|content|glance|answer|answers|answered|reply|replies|version|versions|earlier|previous|previously|original|originally|usual|normal|normally|beginning|message|messages|chat|typo|mistake|mistakes|opposite|reason|time|times|day|days|today|yesterday|tomorrow|week|while|moment|occasionally|sometimes|occasional|often|whenever|whatever|however|whichever|'
    r'lesson|lessons|class|chapter|chapters|question|questions|part|parts|page|laptop|computer|phone|screen|desktop|eyes|head|tired|boring|bored|confusing|confused|messy|dense|soon|later|already|idea|rule|rules|limit|limits|request|requests|everything|anything|something|nothing|everyone|someone|joking|kidding|misspoke|spoke|speak|speaking|expired?|memori[sz]\w*|revis\w+|print\w*|library|loosen|loose|relax|mix|bare|wild|homework|overdid|overdo|crowded|cramped|skip|skipped|skipping|intros?|introductions?|terms?|bold|blunt|harsh|gentle|gentler|wordy|jargon|spoilers?|beginner|basics?|friend|teacher|tutor|blank|empty|ugly|pretty|boxes|box|possible|restrictions?|allow|allowed|allowing|want|write|writing|written|wrote|explain|explaining|explained|explanation|explanations|learn|learning|study|studying|teach|teaching|understand|understood|follow|following|find|found|hate|hated|enjoy|wish|hope|care|bother|stick|switch|switched|return|returned|restore|allow|permit|insist|serious|seriously|literally|exactly|honestly|apparently|visual|visually|picture|pictures|words|word|sentence|sentences|paragraph|paragraphs|block|blocks|huge|giant|side|top|bottom|point|points|case|cases|except|exception|sense|useful|helpful|useless|important|enough|quite|rather|pretty|totally|completely|fully|half|almost|especially|certain|sure|fair|fairly)\b', re.IGNORECASE)
# A question about a word or a term made of everyday words.
_DEFINES = re.compile(
    r'^(?:那|所以)?什[么麼]是(?![这這那它])|[^这這那它此]{2,}是什[么麼]意思|(?:[词詞句]|单词|單詞|语法|語法|发音|發音)[^，,。]{0,4}(?:怎[么麼]|是什[么麼])|[这這那][个個]字怎[么麼]|怎[么麼]回事|[时時][间間空]为|'
    r'\bwhat (?:is|are) (?:an? |the (?!(?:point|use|deal)))\w|\bwhat does (?!it|this|that)\w.*\bmean\b|\bwhat does (?:it|this|that) return\b|\b(?:when|how) (?:do|to|can|should) (?:we|I|you)?\s*use (?!it|them|that|those|this)\w|\bstart a sentence\b', re.IGNORECASE)
# Ordinary turns of a study chat that name no subject and take nothing back.
_STUDY_TALK = re.compile(
    r'^\W*(?:我?[选選]|是|第?\s*\d+\s*[题題]?[选選]?)?\s*[a-e]{1,4}\W*$|不是\s*[a-e]\b|[对對是][吗嗎]|(?:为什么|為什麼|然后|然後|还有|還有|真的|是[吗嗎])[呢吗嗎]?\W*$|例子|[举舉]例|[会會要]考|考[吗嗎试試点點我]|[题題]|再[讲講说說]|(?<![看好得])懂|不懂|明白|知道了|[难難]|[记記]|哈哈|有意思|有趣|厉害|厲害|原来如此|原來如此|^\W*[哦噢啊是]*[这這][样樣][啊子]*\W*$|'
    r'再[来來]一?[道题題个個组組]|[来來]一?[道组組]|^\W*(?:好|有点|有點)?[累困]|休息|今天|明天|等[下等]|稍等|看反|粗心|忘[了记記]|到[这這]|什么意思|什麼意思|是什么|是什麼|^\W*好的|[早晚]上好|晚安|在[吗嗎]|[上下][课課]|^\W*我?回[来來]了|good (?:morning|evening|night)|\b[b-e]\W*$|谢|謝|'
    r'\b(?:right|correct|wrong|examples?|next|got it|makes sense|cool|nice|wow|interesting|hmm+|hard|difficult|remember|exam|tests?|questions?|quiz|later|tomorrow|break|tired|wait|sec|minute|thanks?|which one|what about|why not|why)\b\W*$', re.IGNORECASE)
_NAMED = re.compile(_LANGUAGE + r'|人话|人話|双语|雙語|表格|列表|emoji|表情|页码|頁碼|出处|出處|单位|單位|口诀|口訣|例子|例题|例題|比喻|术语|術語|小题|小題|出题|出題|重点|重點|考试|考試|[慢快]一?[点點些]|[讲講说說][慢快]|提示|标题|標題|小结|小結|总结|總結|公式|代码|代碼|缩写|縮寫|定义|定義|结论|結論|考点|考點|叫我|称呼|稱呼|'
                    r'\b(?:tables?|bullets?|quiz\w*|hints?|examples?|headings?|summar\w+|jargon|emojis?|latex|units?|formulas?|call me)\b', re.IGNORECASE)
_KEEPS = re.compile(r'(?:不要|别|別|又|总|總|老)(?:再|是)?(?:忘|忽略)|[没沒]有?(?:按|遵守|做到)|\byou (?:forgot|ignored)\b|\b(?:don[\'’]t|do not|stop|never) (?:forget|ignor)', re.IGNORECASE)


@dataclass(frozen=True)
class _Check:
    words: str  # what a ban names
    topic: re.Pattern  # any other mention switches the check off for good
    shape: re.Pattern  # in the newest message, asks for the same thing by another name


_CHECKS = {
    'table': _Check(
        r'(?:(?:markdown\s*)?表格|(?:markdown\s+)?tables?\b)',
        re.compile(r'列表格|(?<![代列周期外图圖])表(?![示达達现現面明述情皮型征徵观觀彰演])|\btab(?:le|ul)\w*', re.IGNORECASE),
        re.compile(r'表(?![示达達现現面明述情皮型征徵观觀彰演])|列[出一个個]|行列|[几幾两兩二三四五多\d][列栏欄]|分[栏欄]|[格栏欄]|矩阵|矩陣|棋盘|棋盤|[画畫绘繪]|排成|排一|并排|並排|并列|並列|整理成|对照|對照|竖线|豎線|对齐|對齊|归类|歸類|排好|二维|二維|方式|形式|那种|那種|一目了然|单元格|單元格|日程|计划|計劃|[左右]边|[左右]邊|横|橫|竖|豎|样子|樣子|展示|呈现|呈現|'
                   r'excel|csv|markdown|dataframe|[|]|\w*(?:table|sheet)\b|\b(?:schedule|planner|cells?|aligned?|views?|lay (?:it|them) out)\b|\b(?:grid|columns?|rows?|square|matrix|charts?|draw|plot|layout|side by side|format)\b', re.IGNORECASE)),
    'emoji': _Check(
        r'(?:emojis?|表情(?:符号|符號)?)',
        re.compile(r'emoji|表情', re.IGNORECASE),
        re.compile('[\u2600-\u27bf\u2b00-\u2bff\U0001F000-\U0001FAFF]|符号|符號|图标|圖標|[勾叉星]|' r'\b(?:icons?|symbols?|ticks?|check ?marks?|cross(?:es)?|stars?|smil\w+)\b', re.IGNORECASE)),
}
_BANS = {kind: re.compile(f'(?:{_BAN}{check.words}{_BAN_END}|{check.words}{_BAN_AFTER})', re.IGNORECASE) for kind, check in _CHECKS.items()}
_REPEATS = {kind: re.compile('(?:' + '|'.join(start + check.words for start in _AGAIN) + r')(?:了|啊|呀|呢|吗|嗎|again|\s)*$', re.IGNORECASE)
            for kind, check in _CHECKS.items()}
_LIMIT = re.compile(
    r'(?:(?:不要?|别|別|不能|不得)?(?:超过|超過)|控制在|最多|限制在|不多于|不多於|\b(?:under|within|at most|no more than|below)\b)\s*'
    r'(?:\d+\s*[-–~～到至]\s*)?(\d{2,5})\s*(?:个|個)?(?:字|words)(?:以内|以內|之内|之內|左右|\s)*$', re.IGNORECASE)
_THE_ANSWER = re.compile(r'回答|回复|回覆|答案|\b(?:answers?|repl(?:y|ies)|responses?)\b', re.IGNORECASE)
# The learner wants more than the limit allows: from now on, or this time.
_MORE_ROOM = re.compile(
    r'短(?!句|语|語|文)|简略|簡略|精简|精簡|惜字|字数|字數|不限|不够|不夠|(?:讲|講|说|說|写|寫|答|再|更)得?(?:更|再)?(?:长|長|多|细|細|详|詳|全|深|透)|多(?:写|寫|说|說|讲|講|给|給)|'
    r'详细|詳細|[长長细細]一?[点點些]|完整版|(?:说|說|讲|講|写|寫|答)(?:得|的)?(?:完整|充分|丰满|豐滿)|丰满|豐滿|展开|展開|深入|不少于|不少於|\d\s*字|'
    r'\b(?:too (?:short|brief)|short\w*|brief\w*|longer|in detail|detailed|deeper|thorough|space|hold back|depth|elaborate|explain more|more words|word limit|length)\b', re.IGNORECASE)
_ROOM = re.compile(
    r'[长長细細详詳深全透多]|字(?![母符典])|作文|文章|翻译|翻譯|具体|具體|完整|至少|逐|推导|推導|证明|證明|[过過]一遍|整理|扩写|擴寫|笔记|筆記|补|補|不懂|看不|从头|從頭|每一?[步处處个個]|一步|论述|論述|试述|試述|详述|詳述|系统|系統|名词解释|名詞解釋|标准|標準|采分|採分|代码|代碼|出题|出題|\d\s*(?:道|个|個|条|條|题|題|篇|种|種)|'
    r'\b(?:words?|long\w*|more|detail\w*|essays?|expand|translate|full\w*|complete\w*|everything|every|each|all|step\w*|walk|through|thorough|time|deriv\w+|prove|code|notes|\d+)\b', re.IGNORECASE)
_EMOJI_CHAR = re.compile('[\U0001F300-\U0001FAFF\u2705\u274C\u2728\u2B50\u26A0]')
_LENGTH_SLACK = 1.3  # models cannot count; only a clear overrun is worth a second call


def _length(text) -> int:
    return len(re.findall(r'[\u3400-\u9fff]|[A-Za-z0-9][\w\'’.-]*', text))


def _has_table(text) -> bool:
    lines = text.split('\n')
    return any('|' in head and '|' in rule and '--' in rule and not rule.strip(' \t\r|:-') for head, rule in zip(lines, lines[1:]))


def _plain(words) -> bool:
    return not _PLAIN_WORD.sub('', words).strip()


def _plain_rule(clause):
    """``(kind, limit)`` when a clause is a ban or a limit and nothing else."""
    if said := _SAID_SO.match(clause):
        clause = said[1]
    for kind, ban in _BANS.items():
        if (hit := ban.search(clause)) and _plain(clause[:hit.start()]) and not (
                _DESCRIBES.search(clause[:hit.start()]) and re.match(r'不用|不需要|do(?: not|n.t) ', hit.group(), re.IGNORECASE)):
            return kind, None
    hit = _LIMIT.search(clause)
    if hit and _plain(clause[:hit.start()]) and _THE_ANSWER.search(clause[:hit.start()]):
        return 'length', int(hit[1])
    return None


def _has_subject(text) -> bool:
    return bool(_EVERYDAY.sub('', text) or _DEFINES.search(text))


def _bearing(piece) -> str:
    """What a sentence after a ban does to it: ``lifts`` it when it may take it
    back in any words, ``subject`` when it plainly asks about the subject, and
    ``other`` when it leaves the ban alone but may want a form of its own."""
    text = piece.text
    if piece.kind == 'cut' or _KEEPS.search(text) or _CONFUSED.search(text):
        return 'other'
    if any(rule.search(text) for rule in (_ALLOWS, _WITHDRAWS, _FREES)):
        return 'lifts'
    asks = piece.kind == 'ask' or bool(_TASK.search(text) or _CONTENT.search(text))
    changes = _UNDOES.search(text) or _CHANGE.search(text) and not _NAMED.search(text)
    if _has_subject(text):
        return 'subject' if asks else 'lifts' if changes else 'other'
    if changes:
        return 'lifts'
    if piece.kind == 'wish':
        return 'other' if _NAMED.search(text) else 'lifts'
    if _TASK.search(text) or asks and _STUDY_TALK.search(text):
        return 'subject'
    return 'other' if _STUDY_TALK.search(text) or _NAMED.search(text) else 'lifts'


def _in_force(messages) -> dict:
    """``kind -> (its sentence, limit)`` for the plain rules that nothing later touched."""
    found, read = {}, [_read(message) for message in messages]
    # "继续" goes on with the request before it.
    newest = max((index for index, (_, pieces) in enumerate(read) if pieces), default=0)
    for index, (own, pieces) in enumerate(read):
        current = index >= newest
        if not pieces:
            continue
        rules, rest, bearings = {}, [], set()
        for piece in pieces:
            others = len(rest)
            question = (piece.text.endswith(('?', '？')) and _TAG.sub('', piece.text) == piece.text
                        and not _SAID_SO.match(piece.text.rstrip('?？')))
            conditional = question or _CONDITION.search(piece.text) or any(mark in rest for mark in (_CUT, _FROM_HERE))
            for clause in filter(None, (part.strip(' \t，,。.;；！!？?、：:') for part in _CLAUSE_END.split(_TAG.sub('', piece.text)))):
                rule = None if conditional else _plain_rule(clause)
                if rule:
                    # What the same message said before a lasting ban led up to it.
                    rules[rule[0]] = (piece, rule[1], len(rest) if piece.standing else 0)
                elif not any(repeats.search(clause) for repeats in _REPEATS.values()):
                    rest.append(clause)
            if len(rest) > others:
                bearings.add(_bearing(piece))
        said = '\n'.join(rest)
        if 'lifts' in bearings or current and 'other' in bearings:
            found.clear()  # what was meant is the model's to judge; force nothing
        for kind, check in _CHECKS.items():
            after = '\n'.join(rest[rules[kind][2] if kind in rules else 0:])
            if check.topic.search(after) or _CONDITION.search(after) and kind in rules:
                found.pop(kind, None)
                rules.pop(kind, None)
            elif current and kind not in rules and check.shape.search(said):
                found.pop(kind, None)
        if _MORE_ROOM.search(said) or current and _ROOM.search(said):
            found.pop('length', None)
            rules.pop('length', None)
        for kind, (piece, limit, _) in rules.items():
            # Said together with a task, it may have been meant for that task only.
            if current or piece.standing or not rest:
                found[kind] = (own.full(piece.text), limit)
    return found


def unmet(context, answer) -> list[str]:
    """The checkable instructions in force that this answer plainly breaks."""
    answer = _FENCE.sub('\n', str(answer or ''))
    # Lessons have their own finish rules, and an answer may be a card's text.
    if not answer.strip() or (getattr(context, 'metadata', None) or {}).get('mastery_mode'):
        return []
    in_force = _in_force(_messages(context))
    broken = []
    if 'table' in in_force and _has_table(answer):
        broken.append(in_force['table'][0])
    if 'emoji' in in_force and _EMOJI_CHAR.search(answer):
        broken.append(in_force['emoji'][0])
    if 'length' in in_force and _length(answer) > in_force['length'][1] * _LENGTH_SLACK:
        broken.append(in_force['length'][0])
    return list(dict.fromkeys(broken))


def correction_prompt(broken, language) -> str:
    quoted = '\n'.join('- ' + text for text in broken)
    if str(language or '').lower().startswith('zh'):
        return ('你上一条回答没有遵守用户明确提出的要求，已经撤回：\n' + quoted +
                '\n请重新完整回答原来的问题，并同时满足用户提过的所有要求。'
                '但先核对一遍：如果用户后来用任何说法收回或放宽了这条要求，或者最新的消息本身就需要这种形式或篇幅，就以后来的话为准，把原来的回答原样再写一遍。'
                '不要重复已经完成的操作，不要道歉，也不要提及这条指令。')
    return ('Your last answer broke instructions the learner had given, so it was withdrawn:\n' + quoted +
            '\nAnswer the original question again in full and meet every instruction the learner has given. '
            'But check first: if the learner took this back or relaxed it later in any words, or if the newest message itself needs '
            'that form or length, the later words win, and you give the same answer again unchanged. '
            'Do not repeat finished operations, do not apologise, and do not mention this instruction.')


def allows_less(broken) -> bool:
    """Whether a rewrite is expected to be much shorter than the first answer."""
    return any(_LIMIT.search(text.rstrip(' 。.!！')) for text in broken)
