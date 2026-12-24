"""The formulas of a web page as TeX.

A page carries the same formula up to four times: drawn letter by letter, once more for screen
readers, as TeX inside an annotation and as a picture. One of them is written down, and the
drawn letters are the last choice: "E=RT/zF" drawn is "E=zFRT" when its letters are read off.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlsplit

from lxml import etree
from lxml import html as lxml_html  # nosec B410 - HTML parser, not XML

#: What MathJax draws. Its source stands beside it, or in ``data-mathml``.
_DRAWN = frozenset(
    {
        "mathjax",
        "mathjax_chtml",
        "mathjax_display",
        "mathjax_preview",
        "mathjax_svg",
        "mathjax_svg_display",
    }
)
_FORMULA_PICTURE = re.compile(
    r"/equation\?|latex\.codecogs\.com|[?&]cht=tx|/math/render/|/(?:mimetex|mathtex|latex)\.", re.I
)
_FORMULA_CLASSES = frozenset({"equation", "formula", "latex", "math", "tex"})
_LOOKS_LIKE_TEX = re.compile(r"[\\^_{}=]")

_FUNCTIONS = frozenset(
    "arccos arcsin arctan cos cosh cot csc det exp lim ln log max min sec sin sinh sup tan".split()
)
_SIGNS = {
    "%": r"\%",
    "#": r"\#",
    "&": r"\&",
    "$": r"\$",
    "{": r"\{",
    "}": r"\}",
    "_": r"\_",
    "−": "-",
    "\u00a0": " ",
    # A function applied, an invisible "times", an invisible comma.
    "\u2061": "",
    "\u2062": "",
    "\u2063": "",
}
_ACCENTS = {
    "¯": "overline",
    "‾": "overline",
    "_": "overline",
    "^": "hat",
    "ˆ": "hat",
    "~": "tilde",
    "˜": "tilde",
    "→": "vec",
    "˙": "dot",
    "¨": "ddot",
}
#: Nobody writes a formula with so many groups inside each other.
_DEEPEST = 40


def formula_of(el) -> tuple[str, bool] | None:
    """The TeX of *el* and whether it stands on a line of its own; ``None`` for no formula.

    The TeX is empty for a drawing whose source is written elsewhere on the page.
    """
    tag = el.tag.lower()
    classes = set((el.get("class") or "").lower().split())
    if tag == "math":
        return _tex_of(el), (el.get("display") or "").lower() == "block"
    if tag == "script":
        kind = (el.get("type") or "").lower()
        return (_tidy(el.text or ""), "display" in kind) if kind.startswith("math/tex") else None
    if tag == "img":
        return _pictured(el, classes)
    if "mwe-math-element" in classes or "katex" in classes:
        math = el.find(".//math")
        if math is None:
            return None
        around = " ".join(map(_class_of, (el, el.getparent(), math.getparent())))
        alone = re.search(r"katex-display|-block\b|-display\b", around)
        return _tex_of(math), bool(alone) or (math.get("display") or "").lower() == "block"
    if classes & _DRAWN:
        if _script_beside(el):
            return "", False
        # MathJax 3 leaves MathML for screen readers inside, MathJax 2 in an attribute.
        math = el.find(".//math")
        if math is None and el.get("data-mathml"):
            math = lxml_html.fragment_fromstring(el.get("data-mathml"), create_parent=True)[0]
        return ("", False) if math is None else (_tex_of(math), math.get("display") == "block")
    return None


def _class_of(el) -> str:
    return "" if el is None else el.get("class") or ""


def _script_beside(el) -> bool:
    """Whether the TeX of a drawing follows it, as MathJax 2 leaves it."""
    while el is not None:
        follower = el.getnext()
        if follower is not None and follower.tag == "script":
            return (follower.get("type") or "").lower().startswith("math/")
        if not set(_class_of(el).lower().split()) & _DRAWN:
            return False
        el = el.getparent()
    return False


def _pictured(img, classes: set[str]) -> tuple[str, bool] | None:
    address = img.get("src") or img.get("data-src") or ""
    alt = (img.get("alt") or "").strip()
    drawn = img.get("eeimg") is not None or bool(_FORMULA_PICTURE.search(address))
    if not drawn and not (classes & _FORMULA_CLASSES and _LOOKS_LIKE_TEX.search(alt)):
        return None
    tex = alt
    if not tex:
        query = urlsplit(address).query
        asked = parse_qs(query)
        tex = next(iter(asked.get("tex") or asked.get("chl") or []), "")
        if not tex and "codecogs" in address:
            tex = unquote(query)
    return (_tidy(tex), False) if tex else None


def _tidy(tex: str) -> str:
    tex = " ".join(tex.split())
    for begin, end in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        if tex.startswith(begin) and tex.endswith(end) and len(tex) > len(begin + end):
            tex = tex[len(begin) : -len(end)].strip()
            break
    whole = re.fullmatch(r"\{\s*\\(?:display|text)style\b(.*)\}", tex)
    if whole and whole[1].count("{") == whole[1].count("}"):
        tex = whole[1].strip()
    return re.sub(r"(?:\\\\\s*)+$|^\\(?:display|text)style\s+", "", tex).strip()


def _tex_of(math) -> str:
    for note in math.iter("annotation"):
        if "tex" in (note.get("encoding") or "").lower() and (note.text or "").strip():
            return _tidy(note.text)
    written = math.get("alttext") or ""
    return _tidy(written if _LOOKS_LIKE_TEX.search(written) else _mathml(math))


def _in_a_row(parts: list[str]) -> str:
    row = ""
    for part in parts:
        row += " " + part if part[:1].isalnum() and re.search(r"\\[A-Za-z]+$", row) else part
    return row


def _group(tex: str) -> str:
    return tex if len(tex) == 1 else f"{{{tex}}}"


def _mathml(el, depth: int = 0) -> str:
    """MathML without its TeX, as MathJax 3 leaves it in a page that was saved."""
    if depth > _DEEPEST:
        return "".join(el.itertext())
    tag = el.tag.lower()
    if tag in {"annotation", "annotation-xml", "mphantom"}:
        return ""
    own = "".join(_SIGNS.get(sign, sign) for sign in " ".join((el.text or "").split()))
    if tag == "mi":
        if len(own) < 2 or own.startswith("\\"):
            return own
        return f"\\{own}" if own in _FUNCTIONS else f"\\mathrm{{{own}}}"
    if tag in {"mn", "mo"}:
        return own
    if tag in {"mtext", "ms"}:
        return f"\\text{{{own}}}" if own else ""
    if tag == "mspace":
        return " "
    kids = [_mathml(child, depth + 1) for child in el.iterchildren(etree.Element)]
    if tag == "mtable":
        return r"\begin{matrix}" + r" \\ ".join(kids) + r"\end{matrix}"
    if tag in {"mtr", "mlabeledtr"}:
        return " & ".join(kids)
    if tag == "msqrt":
        return f"\\sqrt{{{_in_a_row(kids)}}}"
    if tag == "mfenced":
        inner = ",".join(kids)
        return f"\\left{el.get('open') or '('}{inner}\\right{el.get('close') or ')'}"
    if len(kids) == 2:
        first, second = kids
        if tag == "mfrac":
            return f"\\frac{{{first}}}{{{second}}}"
        if tag == "mroot":
            return f"\\sqrt[{second}]{{{first}}}"
        if tag == "msup":
            return f"{_group(first)}^{_group(second)}"
        if tag == "msub":
            return f"{_group(first)}_{_group(second)}"
        if tag == "munder" and re.fullmatch(r"[∑∏∫]|\\(?:lim|max|min)", first):
            return f"{first}_{_group(second)}"
        if tag == "mover":
            accent = _ACCENTS.get(second)
            return f"\\{accent}{{{first}}}" if accent else f"\\overset{{{second}}}{{{first}}}"
        if tag == "munder":
            return f"\\underset{{{second}}}{{{first}}}"
    if len(kids) == 3 and tag in {"msubsup", "munderover"}:
        base = _group(kids[0]) if tag == "msubsup" else kids[0]
        return f"{base}_{_group(kids[1])}^{_group(kids[2])}"
    return _in_a_row([own, *kids] if own else kids)
