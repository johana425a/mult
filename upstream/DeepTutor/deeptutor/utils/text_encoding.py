"""The text of a file whose encoding nobody noted down.

UTF-8 can be told for certain, and so can a file that starts with a byte order
mark. The older code pages of Windows cannot: almost any two bytes are a
character in each of them, so a Japanese lecture note read as Chinese gives a
page of rare characters and no error. Everyday characters tell them apart. They
lie together in every code page, and only the right one finds nearly all of the
text among them.

``scripts/workspace_document_reader.py`` runs alone and holds the same lines;
``tests/test_text_encodings.py`` compares them.
"""

import codecs
from collections.abc import Iterator
import re

# [text encodings: the same lines in both files]
BYTE_ORDER_MARKS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
# A byte beyond ASCII with all that can belong to it: second bytes start at @.
BEYOND_ASCII = re.compile(rb"[\x80-\xff][\x40-\xff]*")
ENOUGH_TO_TELL = 20_000
# What the languages of Western Europe have between plain letters: an accent or
# a mark, a sign such as ± with no letter after it, or two accents or marks.
# Their space that does not break a line may stand beside any of them.
WESTERN = re.compile(
    rb"\xa0|(?<![\x80-\x9f\xa1-\xff])(?:"
    rb"[\x80\x82-\x87\x89-\x8c\x8e\x91-\x97\x99-\x9c\x9e\x9f\xaa\xab\xb0\xb5\xb7\xba\xbb\xbf-\xff]"
    rb"|[\xa2-\xbe](?![@-~])"
    rb"|[\x84\x85\x8b\x91-\x97\x9b\xab\xbb\xc0-\xff]{2}"
    rb")(?![\x80-\x9f\xa1-\xff])"
)


def decode_text(data: bytes) -> str | None:
    """The text of a file, or nothing if no encoding makes sense of it."""
    for mark, encoding in BYTE_ORDER_MARKS:
        if data.startswith(mark):
            return data.decode(encoding, "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    encoding = likely_encoding(data)
    if encoding:
        # A few damaged bytes, or an end that was cut off, spoil only themselves.
        return data.decode(encoding, "replace")
    try:
        return data.decode("gb18030")
    except UnicodeDecodeError:
        return None


def likely_encoding(data: bytes) -> str | None:
    """The code page in which most of a text consists of everyday characters."""
    pieces, size = [], 0
    for match in BEYOND_ASCII.finditer(data):
        pieces.append(match[0])
        size += len(match[0])
        if size > ENOUGH_TO_TELL:
            break
    if in_hangul(pieces):
        return "cp949"
    text = b" ".join(pieces)
    beyond = [char for char in text.decode("utf-8", "replace") if char > "\x7f"]
    # The first of equal ones: most files here come from a Chinese Windows.
    shares = {
        "utf-8": 1 - beyond.count("\ufffd") / len(beyond),
        "gb18030": share("gb18030", pieces),
        "cp1252": len(b"".join(WESTERN.findall(text))) / len(re.findall(rb"[\x80-\xff]", text)),
        "cp932": share("cp932", pieces),
        "cp950": share("cp950", pieces),
    }
    best = max(shares, key=shares.__getitem__)
    return best if shares[best] > 0.6 else None


def in_hangul(pieces: list[bytes]) -> bool:
    """Korean syllables are common Chinese characters as well, but only half of
    a Chinese text lies in their rows."""
    pairs = [
        pair
        for piece in pieces
        for pair, _ in characters("cp949", piece)
        if pair[0] not in range(0xA1, 0xB0)  # signs, and the letters of other scripts
    ]
    syllables = [pair for pair in pairs if pair[0] in range(0xB0, 0xC9) and pair[-1] > 0xA0]
    kinds = len(set(syllables))
    share_of_all = len(syllables) / max(1, len(pairs))
    return kinds > 15 and share_of_all == 1 or kinds > 39 and share_of_all > 0.9


def share(encoding: str, pieces: list[bytes]) -> float:
    """How much of a text suits a code page of two bytes for a character."""
    found = [
        fit(encoding, *pair) if len(pair) == 2 and not alone else 0.0
        for piece in pieces
        for pair, alone in characters(encoding, piece)
    ]
    return sum(found) / len(found)


def fit(encoding: str, first: int, second: int) -> float:
    """From 1 for an everyday character to 0 for none."""
    if encoding == "cp932":
        return float(first < 0x99)
    if encoding == "cp950":
        return float(0xA0 < first < 0xC7 and not 0x7E < second < 0xA1)
    if first < 0xA1 or second < 0xA1:
        return 0.5  # a rare character, or a traditional one
    if first in (0xA4, 0xA5, 0xA7) or 0xD7 < first < 0xF8:
        return 0.9  # kana, Cyrillic letters, and the less common half
    return 0.0 if 0xA9 < first < 0xB0 or first > 0xF7 else 1.0


def characters(encoding: str, piece: bytes) -> Iterator[tuple[bytes, bool]]:
    """Every character of a piece that is not ASCII, and whether it can hardly be one.

    The mark in It’s and the s after it would be one character, and so would
    the ö of Körper and the r. Such a character stands alone. Of the real ones
    with a plain second byte only commas, brackets and the like do.
    """
    marks = 0xA1 if encoding == "cp950" else 0x81
    start, joined = 0, False
    while start < len(piece):
        first = piece[start]
        single = first < 0x80 or encoding == "cp932" and 0x9F < first < 0xE0
        size = 1 if single else 2
        if first > 0x7F:
            pair = piece[start : start + size]
            after = piece[start + size : start + size + 1]
            alone = pair[-1] < 0x80 and first != marks and not joined and after <= b"\x7f"
            yield pair, alone
        joined = first > 0x7F
        start += size
# [end of the text encodings]


# The encoding that a web page names in its own first lines.
DECLARED = re.compile(
    rb"<(?:meta|\?xml)[^>]{0,200}?(?:charset|encoding)\s*=\s*[\"']?\s*([\w.:-]{2,40})", re.IGNORECASE
)
# Pages say GB2312 and use the characters that its successors have added.
WIDER = {"gb2312": "gb18030", "gbk": "gb18030", "big5": "cp950", "shift_jis": "cp932", "euc-kr": "cp949"}


def decode_page(data: bytes, charset: str | None = None) -> str:
    """The text of a web page. ``charset`` is what its server says about it.

    Few pages in an older encoding say so in the answer's header, most of them
    in their first lines, some say nothing and some say UTF-8 by mistake.
    """
    # Two old encodings hold no byte that UTF-8 refuses: they show by these two.
    if b"\0" not in data and b"\x1b" not in data:
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
    declared = DECLARED.search(data[:4096])
    for name in (charset, declared and declared[1].decode("ascii")):
        name = (name or "").strip().lower()
        if name and name not in ("utf-8", "utf8"):
            try:
                return data.decode(WIDER.get(name, name), "replace")
            except LookupError:
                continue
    return decode_text(data) or data.decode("utf-8", "replace")
