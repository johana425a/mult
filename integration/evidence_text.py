"""Text helpers shared by the evidence rules (ADR 0024)."""
from __future__ import annotations

import re

# The rules are written once, in simplified characters. This covers the
# traditional characters that occur in their wording, not the whole script.
_SIMPLIFY = str.maketrans(
    '學習複狀態況記錄檔歷進課總體標題錯庫練確誤寫幾麼樣裡裏兒後從沒還無尋據顯彙報統計檢讀調訪問獲開啟'
    '實際準這過們給説說講聽個點識會號關於幫請應該當為現項節單內週兩數條圍繞針對結較達備參與劃響變別誌'
    '軌跡資義筆閱覽聯網證覈經詢驗頁來見著規剛將並須議煩優間樹語強產華獻論覺絕憑訴歸納編腳碼鏈書張圖選'
    '擇緒約釋賴預傳動譯潤擴讓簡層級測試專業領範類舉發佈緊擊寶隨時處鍵詞詳盡輸轉載畫執運',
    '学习复状态况记录档历进课总体标题错库练确误写几么样里里儿后从没还无寻据显汇报统计检读调访问获开启'
    '实际准这过们给说说讲听个点识会号关于帮请应该当为现项节单内周两数条围绕针对结较达备参与划响变别志'
    '轨迹资义笔阅览联网证核经询验页来见着规刚将并须议烦优间树语强产华献论觉绝凭诉归纳编脚码链书张图选'
    '择绪约释赖预传动译润扩让简层级测试专业领范类举发布紧击宝随时处键词详尽输转载画执运')

CLAUSE = re.compile(r'[。！!？?；;，,\n]')
KANA = re.compile(r'[\u3040-\u30ff]')
SENTENCE = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]*')
_FENCE = re.compile(r'```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)', re.DOTALL)
_INLINE = re.compile(r'`([^`\n]*)`')
_QUOTE = re.compile(r'^\s*>.*$', re.MULTILINE)

_LAST_CLAUSE = re.compile(r'(?:^|[，,])[^，,]*$')
_ASKS = re.compile(r'哪|什么|吗|还是|是否|是不是|要不要|\b(?:which|what|whether|do you|would you|are you)\b', re.IGNORECASE)
_GREETS = re.compile(r'\W*(?:好的?|好呀|可以的?|没问题|当然|嗯|请问|[你您]好|谢谢|明白了?|了解|收到|sure|ok(?:ay)?|of course|hi|hello)\W*$',
                     re.IGNORECASE)


# A lookup that was tried and failed, as an honest answer reports it. "It failed
# once, then I found it" reports a success.
_THEN_WORKED = r'(?![^。！？!?\n]{0,20}(?:重新|再次|重试|最终|终于|后来)[^。！？!?\n]{0,12}(?:成功|到了|完成))'
FAILED_CALL = (r'(?:工具|搜索|检索|读取|查询|联网|请求|调用|执行|运行|连接|网络|访问)[^，,。！？!?；;：:\n]{0,5}?(?:失败|报错|超时|出错|返回了?错误|没有?成功|[未没]能?成功|不可用|被拒绝?)(?!的|率)' + _THEN_WORKED + r'|'
               r'\b(?:tool|search|request|lookup|call|script|command|connection|it)\s+(?:failed|errored|crashed|timed out|returned an? error|'
               r'(?:is|was) unavailable|did(?: not|n\'t) work)\b')
# The same, somewhere after the claim: "I searched, but it timed out".
FAILED = re.compile(r'[^。！？!?；;\n]*?(?:' + FAILED_CALL + r'|(?:但是?|可是|不过|却|然而|可惜)[^，,。\n]{0,8}?(?:失败|报错|超时|出错|没有?成功|未成功)(?!的|率)' + _THEN_WORKED + r')',
                    re.IGNORECASE)


def plain(text) -> str:
    """The text with the traditional characters the rules know made simplified."""
    return str(text or '').translate(_SIMPLIFY)


def prose(answer) -> str:
    """What the answer itself says: no code blocks and no quotations."""
    text = _FENCE.sub('\n', plain(answer))
    return _QUOTE.sub('', _INLINE.sub(r'\1', text))


def statements(text):
    """The parts of a text that state something.

    A sentence that ends in a question still states what comes before its last
    comma: "Your list is empty, shall we start?"
    """
    for sentence in SENTENCE.findall(text):
        if KANA.search(sentence):
            continue  # Japanese shares many characters with the Chinese wording
        if sentence.rstrip().endswith(('?', '？')):
            sentence = _LAST_CLAUSE.sub('', sentence)
            if _ASKS.search(sentence):
                continue
        if sentence.strip() and not _GREETS.match(sentence):
            yield sentence
