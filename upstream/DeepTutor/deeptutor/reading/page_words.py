"""The words of a page, without the marks that only its layout needs (ADR 0042)."""

from __future__ import annotations

import re

_PICTURE = re.compile(r"\[(?:图片|Image) \d+: [^\]\s]+\]")
_LINK = re.compile(r"!?\[([^\]\n]*)\]\([^)\s]+\)")
_LINE_START = re.compile(r"^[ \t]{0,3}(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+)", re.MULTILINE)
_RULE = re.compile(r"^[ \t]*(?:[-*_=|:][ \t]*){3,}$", re.MULTILINE)
_EMPHASIS = re.compile(r"(\*\*|__|`)(?=\S)(.+?)(?<=\S)\1")


def without_pictures(text: str) -> str:
    """*text* without the lines that only say where a picture stands."""
    return _PICTURE.sub("", text).strip()


def spoken_text(text: str) -> str:
    """What a voice reads: no picture names, link addresses or Markdown signs."""
    said = _LINK.sub(r"\1", without_pictures(text))
    said = _LINE_START.sub("", _RULE.sub("", said))
    said = _EMPHASIS.sub(r"\2", said)
    said = re.sub(r"[ \t]*[\t|][ \t]*", ", ", said)
    lines = (line.strip(" ,") for line in said.splitlines())
    return "\n".join(line for line in lines if line)


def spoken_language(text: str, fallback: str) -> str:
    """The voice a text needs, which is not always the language of the menus."""
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    hangul = len(re.findall(r"[\uac00-\ud7af]", text))
    chinese = len(re.findall(r"[\u3400-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if kana and kana * 10 > chinese:
        return "ja-JP"
    if hangul > chinese and hangul * 4 > latin:
        return "ko-KR"
    # A Chinese character says about as much as three Latin letters.
    if chinese and chinese * 3 > latin:
        return "zh-CN"
    if latin and fallback.lower().startswith(("zh", "ja", "ko")):
        return "en-US"
    return fallback


__all__ = ["spoken_language", "spoken_text", "without_pictures"]
