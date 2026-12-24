"""The order in which people number their files.

Chapter 2 comes before chapter 10. Chinese books also number their chapters in
words, and by code points 第三章 stands before 第二章. The page sorts by the
same rules in ``web/lib/natural-order.ts``.
"""

from __future__ import annotations

import re
from typing import Any

_WORDS = "零〇一二两三四五六七八九十百千"
# A number in words counts only where one is meant, as in 第三章, 三、绪论, （三） or
# 三年级. The 三 of 三羧酸循环 is a part of a word.
_NUMBER = re.compile(
    r"\d+"
    rf"|(?<=第)[{_WORDS}]+"
    rf"|(?<![^\s/（(【\[_-])[{_WORDS}]+(?=[、.．,，:：)）】\]\s_-]|$)"
    rf"|[{_WORDS}]+(?=[章节讲课篇编卷册回题]|部分|单元|年级|学期)"
    r"|[上中下](?=[册卷编篇部)）】\]])"
)
_DIGITS = {word: value for value, word in enumerate("零一二三四五六七八九")} | {"〇": 0, "两": 2}
_TENS = {"十": 10, "百": 100, "千": 1000}
_PARTS = {"上": 1, "中": 2, "下": 3}


def by_number(name: str) -> tuple[Any, ...]:
    """A key to sort names by: text and numbers in turn, so like only meets like."""
    key: list[Any] = []
    end = 0
    for number in _NUMBER.finditer(name):
        key += [name[end : number.start()].casefold(), _value(number[0])]
        end = number.end()
    return (*key, name[end:].casefold())


def _value(number: str) -> int:
    if number.isdecimal():
        return int(number)
    if number in _PARTS:
        return _PARTS[number]
    if not _TENS.keys() & set(number):  # 二〇二六
        return int("".join(str(_DIGITS[word]) for word in number))
    total = digit = 0
    for word in number:
        if word in _TENS:
            total += (digit or 1) * _TENS[word]
            digit = 0
        else:
            digit = _DIGITS[word]
    return total + digit
