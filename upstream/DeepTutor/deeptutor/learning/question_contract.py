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

SUPPORTED_TYPES = {
    "choice",
    "calculation",
    "definition",
    "comparison",
    "experiment",
    "essay",
}

_PLACEHOLDER_RE = re.compile(
    r"某(分子|蛋白|多肽|物质|化合物|结构|细胞|细菌|生物|基因|反应|过程)"
)
_VAGUE_OPTION_RE = re.compile(r"(以上|上述).*(都|均|全).*(对|正确|错|不正确)|以上都不对|以上都对")
_NAMED_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+\-]{1,}")
_NAMED_CHEM_RE = re.compile(r"(氨基|羧基|羟基|羰基|甲基|磷酸基|巯基|残基|侧链|基团)")
_NAMED_CJK_RE = re.compile(
    r"(分子|细胞|微生物|蛋白|酶|细菌|病毒|基因|DNA|RNA|培养基|细胞膜|结构|反应|途径|实验|溶液|离子|化合物|葡萄糖|氨基酸|底物|产物|核糖体|ATP|NADH|菌丝|霉菌|真菌|酵母|噬菌体|噬菌斑|效价|溶原|前噬菌体|放线菌|蓝细菌|支原体|立克次氏体|衣原体|芽孢|荚膜|鞭毛)"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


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
    if re.search(r"(实验|设计|方案|对照|变量)", text):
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
    """Validate one question before it becomes a card."""
    text = str(prompt or "").strip()
    qtype = str(question_type or "").strip().lower()
    option_list = list(options or [])
    issues: list[ContractIssue] = []
    warnings: list[ContractIssue] = []

    if not text:
        issues.append(_issue("empty-prompt", "题干为空。"))
    elif len(text) < 10:
        issues.append(_issue("short-prompt", "题干过短，无法构成一道可作答的题。"))
    elif len(text) > 4000:
        issues.append(_issue("long-prompt", "题干超过 4000 字，需拆分或删减。"))

    placeholder = _PLACEHOLDER_RE.search(text)
    if placeholder:
        issues.append(
            _issue(
                "unnamed-object",
                "题干用了未命名的对象（如“某分子”）。请点名具体分子、基团、结构或过程。",
            )
        )

    has_latin = bool(_NAMED_LATIN_RE.search(text))
    has_chem = bool(_NAMED_CHEM_RE.search(text))
    has_named_cjk = bool(_NAMED_CJK_RE.search(text))
    if not (has_latin or has_chem or has_named_cjk):
        issues.append(_issue("no-entity", "题干没有点名任何对象。"))
    if placeholder and not (has_latin or has_chem):
        warnings.append(_issue("vague-context", "题干上下文可能不足，建议补充具体实体。"))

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
        normalized = [re.sub(r"\s+", "", body).casefold() for body in bodies if body]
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
    elif qtype == "definition":
        if not re.search(r"(定义|是指|是什么|含义|概念)", text):
            issues.append(_issue("definition-ask", "定义题没有明确要求解释的术语。"))
    elif qtype == "comparison":
        if not re.search(r"(比较|区别|异同|差异|对比)", text):
            issues.append(_issue("comparison-ask", "比较题没有明确比较动作。"))
        if not re.search(r"(与|和|及|vs|VS|相比)", text):
            issues.append(_issue("comparison-sides", "比较题没有点名比较双方。"))
    elif qtype == "experiment":
        if not re.search(r"(实验|设计|方案|步骤|对照|变量)", text):
            issues.append(_issue("experiment-ask", "实验题没有明确实验任务。"))
        if not re.search(r"(对照|变量|重复|分组)", text):
            warnings.append(_issue("experiment-controls", "实验题未提及对照或变量。"))
    elif qtype == "essay":
        if len(text) < 30:
            issues.append(_issue("essay-short", "问答题题干过短，评分要点难以对应。"))
        if not re.search(r"(说明|论述|分析|解释|为什么|如何|请分条|作答)", text):
            issues.append(_issue("essay-ask", "问答题没有明确作答要求。"))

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
