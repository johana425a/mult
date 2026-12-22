"""Question quality contracts shared by every mastery card.

Local, deterministic checks only. An LLM semantic review is a separate,
optional layer; this module never calls a model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime as dt
import json
from pathlib import Path
import re
from typing import Iterable

from deeptutor.learning.pending import option_key

SUPPORTED_TYPES = {
    "choice",
    "calculation",
    "definition",
    "comparison",
    "experiment",
    "essay",
}

# "某分子" stands where the learner needs a name. "某生物的基因型为 AaBb" is an
# ordinary exercise: the conditions say all there is to know about it.
_PLACEHOLDER_RE = re.compile(r"某(?:分子|蛋白|多肽|物质|化合物|结构)")
_PLACEHOLDER_WITHOUT_DATA_RE = re.compile(r"某(?:细胞|细菌|生物|基因|反应|过程)")
_DATA_RE = re.compile(r"[0-9A-Za-z]")
_VAGUE_OPTION_RE = re.compile(r"(以上|上述).*(都|均|全).*(对|正确|错|不正确)|以上都不对|以上都对")

# What a stem says around its subject: how to answer, what to pick, words that
# point somewhere else. A stem made of nothing but these names nothing. The
# list is about how questions are put, so it holds for every subject; a list of
# subject words refused everything outside the one it was written for.
_POINTING = r"(?:这|那|该|此|上述|以上|以下|下列|下述|下面|上面|前面|刚才|刚刚|前述)"
_POINTING_LINK = r"(?:一|两|几|些|个|种|类|条|项|道|段|位|者|讲|说|学|到|过|的)*"
_FRAME_WORDS = (
    # pointing words, with the noun they carry
    r"这样|那样|如下",
    _POINTING + _POINTING_LINK + r"(?:概念|知识点|内容|问题|题目|题|说法|叙述|表述|描述|观点"
    r"|原理|过程|现象|结论|理论|方法|对象|事物|东西|例子|情况|目标|主题|部分|选项|判断|句子"
    r"|话|框架|要点)",
    _POINTING + _POINTING_LINK,
    r"它们|他们|她们|它|其中|其|两者|二者|三者|前者|后者|各项|各个",
    # what to pick
    r"哪一?(?:个|项|种|些|类|条|组|位|者)|哪|说法|叙述|表述|描述|选项|判断|答案",
    r"不正确|正确|错误|恰当|合适|合理|准确|符合题意|对的|错的|不对|是否|选出|选择|单选|多选|最",
    # what to do, and how
    r"请|试|简要|简单|详细|分别|具体|用?你?自己的(?:话|语言)|一下|一句话",
    r"说明|解释|论述|阐述|分析|描述|概括|总结|归纳|复述|介绍|讨论|评价|比较|对比|回答|作答"
    r"|谈谈|说说|讲讲|讲解|写出|列出|指出|举例",
    r"为什么|为何|是什么|什么|如何|怎样|怎么样?|多少|吗|呢|么|会|能|可以|应该|应当",
    r"关于|对于|有关|根据|结合|针对|定义|含义|意思",
    r"的|地|得|了|是|在|有|和|与|及|或|并|把|被|对|属于|中|里",
)
_GENERIC_NOUN_RE = re.compile(
    r"概念|原理|内容|过程|知识点|知识|题目|题干|问题|要点|特点|作用|意义|原因|理由|结果|结论"
    r"|区别|差异|异同|联系|关系|影响|变化|理解|看法|观点|道理|机制|步骤|方法|现象|情况|主题"
)
_ENGLISH_FRAME_RE = re.compile(
    r"(?<![A-Za-z])(?:a|an|the|of|in|on|to|for|from|by|with|about|and|or|not|as|at|is|are|was"
    r"|were|be|do|does|did|can|could|should|would|will|which|what|who|when|where|why|how"
    r"|following|statements?|options?|choices?|answers?|items?|correct|incorrect|true|false"
    r"|right|wrong|best|most|this|that|these|those|it|its|they|them|their|above|below|one|ones"
    r"|all|any|each|please|explain|describe|define|discuss|state|summari[sz]e|restate|compare"
    r"|contrast|choose|select|pick|name|list|give|tell|me|you|your|own|words?|concepts?|ideas?"
    r"|topics?|questions?|terms?|reasons?|detail|briefly)(?![A-Za-z])",
    re.IGNORECASE,
)
_FRAME_RE = re.compile("|".join(_FRAME_WORDS))
_WHAT_IS_RE = re.compile(r"什么是|何谓|何为")
_CONTENT_RE = re.compile(r"[^\W_]")


def names_something(prompt: str) -> bool:
    """Whether a stem says what it is about, in any subject.

    "下面哪个说法是正确的？" and "请解释这个概念" are all frame and no subject.
    Wording decides nothing else here: a doubtful stem passes, because a
    refused question costs the learner the card.
    """
    text = _ENGLISH_FRAME_RE.sub(" ", str(prompt or ""))
    rest = _FRAME_RE.sub(" ", text)
    if not _WHAT_IS_RE.search(text):
        rest = _GENERIC_NOUN_RE.sub(" ", rest)
    return bool(_CONTENT_RE.search(rest))


def is_vague_option(body: str) -> bool:
    """Whether an option body is an "all/none of the above" non-answer."""
    return bool(_VAGUE_OPTION_RE.search(str(body or "")))


@dataclass
class ContractIssue:
    code: str
    message: str


@dataclass
class ContractResult:
    ok: bool
    covered: bool = True
    issues: list[ContractIssue] = field(default_factory=list)
    warnings: list[ContractIssue] = field(default_factory=list)

    def reason(self) -> str:
        return self.issues[0].message if self.issues else ""


def _issue(code: str, message: str) -> ContractIssue:
    return ContractIssue(code=code, message=message)


def _option_labels(options: Iterable[object]) -> list[str]:
    labels: list[str] = []
    for option in options:
        if isinstance(option, dict):
            labels.append(str(option.get("label") or option.get("id") or "").strip().upper())
        else:
            labels.append(str(option).strip().upper()[:1])
    return labels


def _option_bodies(options: Iterable[object]) -> list[str]:
    bodies: list[str] = []
    for option in options:
        if isinstance(option, dict):
            bodies.append(str(option.get("body") or "").strip())
        else:
            bodies.append(re.sub(r"^[A-D][.)、:：]\s*", "", str(option)).strip())
    return bodies


def infer_question_type(prompt: str) -> str:
    """Best-effort type for a long-answer card."""
    text = str(prompt or "")
    if re.search(r"(定义|是指|是什么|含义|概念)", text):
        return "definition"
    if re.search(r"(比较|区别|异同|差异|对比)", text):
        return "comparison"
    if re.search(r"(实验|对照)", text):
        return "experiment"
    if re.search(r"(计算|求|多少|应为)", text) and re.search(r"\d", text):
        return "calculation"
    return "essay"


def validate_question(
    *,
    prompt: str,
    question_type: str,
    options: Iterable[object] | None = None,
    expected: str = "",
) -> ContractResult:
    """Validate one question before it becomes a card.

    An issue refuses the card, so it is kept for what would leave the learner
    unable to answer: nothing named, a key that fits no option, two options
    that read the same, a calculation without values. Length and phrasing are
    not checked. "解释牛顿第一定律。" is short and complete.
    """
    text = str(prompt or "").strip()
    qtype = str(question_type or "").strip().lower()
    option_list = list(options or [])
    issues: list[ContractIssue] = []
    warnings: list[ContractIssue] = []

    if not text:
        issues.append(_issue("empty-prompt", "题干为空。"))
    elif len(text) > 4000:
        issues.append(_issue("long-prompt", "题干超过 4000 字，需拆分或删减。"))

    if _PLACEHOLDER_RE.search(text) or (
        _PLACEHOLDER_WITHOUT_DATA_RE.search(text) and not _DATA_RE.search(text)
    ):
        issues.append(
            _issue(
                "unnamed-object",
                "题干用了未命名的对象（如“某分子”）。请点名具体分子、基团、结构或过程。",
            )
        )
    elif text and not names_something(text):
        issues.append(
            _issue("no-entity", "题干没有说明问的是什么。请在题干里写出具体的对象或主题。")
        )

    if qtype not in SUPPORTED_TYPES:
        issues.append(
            _issue(
                "unsupported-type",
                f"未覆盖的题型 {qtype or '(empty)'}；不得静默放行。",
            )
        )
        return ContractResult(ok=False, covered=False, issues=issues, warnings=warnings)

    if qtype == "choice":
        if not 2 <= len(option_list) <= 6:
            issues.append(_issue("choice-count", "选择题必须有 2–6 个选项。"))
        labels = _option_labels(option_list)
        bodies = _option_bodies(option_list)
        if len(labels) != len(set(labels)):
            issues.append(_issue("choice-labels", "选择题选项 label 重复。"))
        if any(not body for body in bodies):
            issues.append(_issue("choice-empty", "选择题存在空选项。"))
        normalized = [option_key(body) for body in bodies if body]
        if len(normalized) != len(set(normalized)):
            issues.append(_issue("choice-duplicate", "选择题选项正文重复。"))
        if any(_VAGUE_OPTION_RE.search(body) for body in bodies):
            issues.append(_issue("choice-vague", "禁止“以上都对/都不对”式选项。"))
        expected_label = str(expected or "").strip().upper()
        if not expected_label:
            issues.append(_issue("choice-expected", "选择题缺少 expected_answer。"))
        elif labels and expected_label not in labels:
            issues.append(
                _issue("choice-expected-missing", "expected_answer 未指向任何选项。")
            )
    elif qtype == "calculation":
        if not re.search(r"\d", text):
            issues.append(_issue("calculation-values", "计算题缺少数值条件。"))
        if not re.search(r"(求|计算|多少|应为|浓度|体积|质量|速率|能量)", text):
            issues.append(_issue("calculation-ask", "计算题没有明确要求计算的量。"))
    elif qtype == "experiment":
        if not re.search(r"(对照|变量|重复|分组)", text):
            warnings.append(_issue("experiment-controls", "实验题未提及对照或变量。"))

    return ContractResult(
        ok=not issues,
        covered=True,
        issues=issues,
        warnings=warnings,
    )


def record_validation(
    workspace_root: str,
    *,
    question_type: str,
    ok: bool,
    code: str = "",
) -> None:
    """Track checked/rejected counts and whether a rejection was followed by a pass."""
    if not workspace_root:
        return
    try:
        root = Path(workspace_root) / ".deeptutor" / "data" / "reports"
        root.mkdir(parents=True, exist_ok=True)
        path = root / "question_contract_metrics.json"
        try:
            data = json.loads(path.read_text("utf-8"))
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
        data.setdefault("total_checked", 0)
        data.setdefault("rejected", 0)
        data.setdefault("retry_success", 0)
        data.setdefault("reasons", {})
        data.setdefault("last_rejected", False)
        data["total_checked"] += 1
        if ok:
            if data.get("last_rejected"):
                data["retry_success"] += 1
            data["last_rejected"] = False
        else:
            data["rejected"] += 1
            data["last_rejected"] = True
            if code:
                data["reasons"][code] = int(data["reasons"].get(code, 0)) + 1
        total = max(1, int(data["total_checked"]))
        data["rejection_rate"] = round(int(data["rejected"]) / total, 4)
        data["needs_prompt_review"] = bool(
            data["total_checked"] >= 10 and data["rejection_rate"] > 0.1
        )
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        return


def record_rejection(
    workspace_root: str,
    *,
    question_type: str,
    code: str,
    message: str,
    retried: bool = False,
) -> None:
    if not workspace_root:
        return
    try:
        root = Path(workspace_root) / ".deeptutor" / "data" / "reports"
        root.mkdir(parents=True, exist_ok=True)
        path = root / "question_contract_rejections.json"
        try:
            entries = json.loads(path.read_text("utf-8"))
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []
        entries.append(
            {
                "at": dt.datetime.now().isoformat(timespec="seconds"),
                "question_type": str(question_type or ""),
                "code": str(code or ""),
                "message": str(message or "")[:300],
                "retried": bool(retried),
            }
        )
        path.write_text(
            json.dumps(entries[-20:], ensure_ascii=False, indent=2),
            "utf-8",
        )
    except Exception:
        return


def record_card_recovery(
    workspace_root: str,
    *,
    outcome: str,
    requirement: str = "",
    source: str = "",
    detail: str = "",
    knowledge_point_id: str = "",
) -> None:
    """Append one card-recovery event for the audit scripts; never raises.

    ``outcome`` is one of ``fallback_posted`` (the server put a valid card in
    front of the learner after the model failed the contract),
    ``card_missing`` (no card could be built from data the server holds) or
    ``requirement_waived`` (a finish guard requirement the model did not meet
    was accepted instead of failing the turn). The learner never sees any of
    these; they exist so card drift and failure taxonomy audits can count
    them (``.deeptutor/data/reports/mastery_card_recovery.json``).
    """
    if not workspace_root:
        return
    try:
        root = Path(workspace_root) / ".deeptutor" / "data" / "reports"
        root.mkdir(parents=True, exist_ok=True)
        path = root / "mastery_card_recovery.json"
        try:
            entries = json.loads(path.read_text("utf-8"))
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []
        entries.append(
            {
                "at": dt.datetime.now().isoformat(timespec="seconds"),
                "outcome": str(outcome or ""),
                "requirement": str(requirement or ""),
                "source": str(source or ""),
                "knowledge_point_id": str(knowledge_point_id or ""),
                "detail": str(detail or "")[:300],
            }
        )
        path.write_text(
            json.dumps(entries[-50:], ensure_ascii=False, indent=2),
            "utf-8",
        )
    except Exception:
        return
