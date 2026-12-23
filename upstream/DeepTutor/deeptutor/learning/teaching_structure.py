"""Deterministic checks for a teaching explanation.

The model writes the lesson; the program checks that the lesson has the parts a
learner needs. Missing parts are reported, never silently ignored.
"""

from __future__ import annotations

import re

SECTIONS: dict[str, re.Pattern[str]] = {
    "definition": re.compile(
        r"(定义|是指|指的是|称为|概念|叫做|叫作|所谓|意思是|就是)"
    ),
    "mechanism": re.compile(
        r"(机制|原理|因为|因此|由于|所以|原因|导致|过程|步骤|途径|作用方式)"
    ),
    "example": re.compile(
        r"(例如|比如|举例|举个|例子|实例|例\s*[：:]|以.{1,12}为例|打个比方)"
    ),
    "confusion": re.compile(
        r"(易混|混淆|区别|不同|注意|容易错|辨析)"
    ),
    "exam": re.compile(
        r"(考|答题|作答|得分|要点|论述|简答|卷面)"
    ),
}


def teaching_structure_missing(text: str) -> list[str]:
    """Return the sections a lesson does not contain, in fixed order."""
    value = str(text or "")
    return [name for name, pattern in SECTIONS.items() if not pattern.search(value)]


def teaching_structure_note(missing: list[str]) -> str:
    if not missing:
        return ""
    labels = {
        "definition": "定义",
        "mechanism": "机制",
        "example": "例子",
        "confusion": "易混点",
        "exam": "考卷表达",
    }
    return "内容不完整：缺少 " + "、".join(labels.get(item, item) for item in missing)
