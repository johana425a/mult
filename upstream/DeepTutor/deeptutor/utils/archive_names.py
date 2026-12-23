"""The file names of a ZIP archive, read the way they were written.

An archive says that a name is UTF-8, or it says nothing. Then the name is in
the code page of the computer that packed it, and Python reads it as the one of
the first IBM PC: 第一章.pdf from a Chinese Windows arrives as ╡┌╥╗╒┬.pdf.

One archive comes from one computer. So all names without the mark are read
together, in the code page that makes them out of everyday characters. If none
does, Python's reading stays: it is right for names such as Größe.pdf.
"""

from __future__ import annotations

from collections.abc import Sequence
import re
import unicodedata
from zipfile import ZipInfo

_UTF8_MARK = 0x800
# macOS and many other tools write UTF-8 and leave the mark out.
_UTF_8 = "utf-8"
# The code pages of Windows in Chinese, Japanese and traditional Chinese, each
# with the older set that holds its everyday characters, and where in that set
# they end: after them come the rare ones.
_EVERYDAY_SETS = {
    "gb18030": ("gb2312", 0xF7),
    "cp932": ("shift_jis", 0x98),
    "cp950": ("big5", 0xC6),
}
_ENOUGH = 0.8

_RUN = re.compile(r"[^\x00-\x7f]+")
_KANA = re.compile(r"[\u3041-\u30fe]")
_GREEK = re.compile(r"[\u0391-\u03c9]")
_ACCENTED = re.compile(r"[\u00c0-\u017f\u0386-\u03ce\u0400-\u045f]")


def member_names(members: Sequence[ZipInfo]) -> list[str]:
    """The name of each member, folders included, in the order given."""
    raw = [_unmarked(info) for info in members]
    encoding = _encoding(b"\n".join(name for name in raw if name is not None))
    return [
        info.filename if name is None or encoding is None else name.decode(encoding)
        for info, name in zip(members, raw, strict=True)
    ]


def _unmarked(info: ZipInfo) -> bytes | None:
    """The bytes of a name whose encoding the archive does not tell."""
    if info.flag_bits & _UTF8_MARK or info.orig_filename.isascii():
        return None
    # Some tools add the name a second time in Unicode. Python has taken that one.
    if info.filename != ZipInfo(info.orig_filename).filename:
        return None
    return info.orig_filename.encode("cp437")


def _encoding(names: bytes) -> str | None:
    shares = {}
    for encoding in (_UTF_8, *_EVERYDAY_SETS):
        try:
            text = unicodedata.normalize("NFC", names.decode(encoding))
        except UnicodeDecodeError:
            continue
        weights = [weight for run in _RUN.finditer(text) for weight in _weights(run, encoding)]
        shares[encoding] = sum(weights) / len(weights) if weights else 0.0
    # The first of equal ones: hardly any other text is valid UTF-8, and most
    # archives that learners here unpack come from a Chinese Windows.
    best = max(shares, key=shares.__getitem__, default=None)
    if best is not None and shares[best] >= _ENOUGH:
        return best
    return _UTF_8 if _UTF_8 in shares else None


def _weights(run: re.Match[str], encoding: str) -> list[float]:
    """How well each character of a run that is not ASCII fits into a file name."""
    before, after = run.string[run.start() - 1 : run.start()], run.string[run.end() : run.end() + 1]
    if encoding == _UTF_8:
        in_a_word = len(run[0]) > 1 or before.islower() or after.islower()
        return [float(_fits_utf8(char, in_a_word)) for char in run[0]]
    codes = [char.encode(encoding) for char in run[0]]
    # The ö of Körper and the r after it are one character of a Chinese code
    # page: K攔per. Such a character stands alone, or its second half is ASCII.
    alone = len(codes) == 1
    if all(code[-1] < 0x80 for code in codes) and (alone or not _KANA.search(run[0])):
        return [0.0] * len(codes)
    if alone and before.isalpha() and after.isalpha():
        return [0.0]
    return [
        _weight(char, encoding) if len(code) == 2 else 0.0
        for char, code in zip(run[0], codes, strict=True)
    ]


def _fits_utf8(char: str, in_a_word: bool) -> bool:
    if ord(char) > 0x7FF:
        return unicodedata.category(char)[0] in "LNPSZ"
    # One or two characters of another code page can be valid UTF-8 by chance:
    # 酶.pdf from a Chinese Windows would be ø.pdf.
    return bool(_GREEK.match(char) or (in_a_word and _ACCENTED.match(char)))


def _weight(char: str, encoding: str) -> float:
    if _everyday(char, encoding):
        return 1.0
    # 學 from a Chinese Windows, or 学 from one in traditional Chinese.
    return 0.9 if any(_everyday(char, other) for other in _EVERYDAY_SETS) else 0.0


def _everyday(char: str, encoding: str) -> bool:
    charset, last = _EVERYDAY_SETS[encoding]
    try:
        code = char.encode(charset)
    except UnicodeEncodeError:
        return False
    if len(code) != 2 or code[0] > last:
        return False
    # GB 2312 also lists kana, Cyrillic letters and lines, which names in other
    # code pages turn into by mistake. Greek letters belong to α-螺旋.
    return charset != "gb2312" or code[0] <= 0xA3 or code[0] == 0xA6 or code[0] >= 0xB0
