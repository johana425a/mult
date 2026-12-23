"""Formulas written as plain characters, for lines that cannot draw them.

The name of a knowledge point, a conversation title and a suggested question
stand in outlines, menus, buttons and the message box, and a draft becomes a
Word file. Models write ``$K_m$`` there, and the learner read the source.
``plain_math`` writes what stands between the maths delimiters the way a person
types it: Km, Vmax, Ca²⁺, ΔG°′. ``web/lib/formula-text.ts`` does the same for
the labels of a drawing.
"""

from __future__ import annotations

from collections.abc import Callable
import re
from typing import Annotated
from unicodedata import normalize

from pydantic import AfterValidator

#: A dollar pair is maths under pandoc's rules, so "$5 and $10" stays money.
_MATHS = re.compile(
    r"\$\$(?P<display>.+?)\$\$"
    r"|\\\((?P<round>.+?)\\\)"
    r"|\\\[(?P<square>.+?)\\\]"
    r"|(?<![\\$A-Za-z0-9])\$(?![\s$])(?P<inline>[^$\n]+?)(?<![\s\\])\$(?![\d$])",
    re.DOTALL,
)

_NAMES = (
    "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi "
    "omicron pi rho varsigma sigma tau upsilon phi chi psi omega"
).split()
_GREEK = {
    **{name.capitalize(): chr(0x391 + place) for place, name in enumerate(_NAMES)},
    **{name: chr(0x3B1 + place) for place, name in enumerate(_NAMES)},
    **{"varepsilon": "ε", "varphi": "φ", "vartheta": "θ", "varrho": "ρ"},
}
_TABLE = """
times × cdot · div ÷ pm ± mp ∓ ast * star * bullet • infty ∞ propto ∝ partial ∂ nabla ∇
le ≤ leq ≤ leqslant ≤ ge ≥ geq ≥ geqslant ≥ lt < gt > ne ≠ neq ≠ ll ≪ gg ≫
approx ≈ sim ~ simeq ≃ cong ≅ equiv ≡ to → rightarrow → longrightarrow →
leftarrow ← longleftarrow ← Rightarrow ⇒ implies ⇒ Leftarrow ⇐ leftrightarrow ↔
Leftrightarrow ⇔ iff ⇔ rightleftharpoons ⇌ leftrightharpoons ⇌ uparrow ↑ downarrow ↓
therefore ∴ because ∵ circ ° degree ° prime ′ dagger † ddagger ‡ ell ℓ hbar ħ
mid | vert | langle ⟨ rangle ⟩ sum ∑ prod ∏ int ∫ in ∈ notin ∉ subset ⊂ subseteq ⊆
cup ∪ cap ∩ emptyset ∅ forall ∀ exists ∃ neg ¬ land ∧ wedge ∧ lor ∨ vee ∨
angle ∠ triangle △ perp ⊥ parallel ∥ ldots … cdots … dots … checkmark ✓
""".split()
_SYMBOLS = dict(zip(_TABLE[::2], _TABLE[1::2]))
_SYMBOLS |= {"quad": " ", "qquad": " ", " ": " ", ";": " ", ":": " ", ">": " ", "!": "", "\\": " "}
#: Commands that only say how the next thing looks.
_LOOK = re.compile(
    r"(?:left|right|middle|[bB]igg?[lrm]?|(?:display|text|script)style|limits|nolimits|rm|bf|it)"
)
#: Commands around the thing that is to be read.
_WRAPPED = re.compile(
    r"math[a-z]+|text(?:rm|bf|it|sf|tt|normal)?|boldsymbol|bm|pmb|operatorname|[mh]box|boxed|vec|ddot"
    r"|underline|overrightarrow|substack"
)
#: Commands whose words are not a part of the formula.
_UNREAD = re.compile(r"color|[hv]?phantom|[hv]space|label")
_FUNCTION = re.compile(
    r"ln|lg|log|exp|(?:arc)?(?:sin|cos|tan)|cot|sec|csc|(?:sin|cos|tan)h|min|max|lim|sup|inf|arg|det"
)
_FRACTION = re.compile(r"[cdt]?frac")
#: A mean, an estimate: the mark belongs to the letter.
_MARKS = {"bar": "\u0304", "overline": "\u0304", "hat": "\u0302", "widehat": "\u0302"}
_MARKS |= {"tilde": "\u0303", "widetilde": "\u0303", "dot": "\u0307"}
#: Arrows with words above and below them.
_ARROWS = {"xrightarrow": "→", "xleftarrow": "←", "xrightleftharpoons": "⇌", "xlongequal": "="}
_REACTION_ARROW = re.compile(r"\s*(<=+>+|<->|->|<-)\s*((?:\[[^\[\]]*\]){0,2})\s*")
#: "\Delta G" is one name: the blank only ends the command.
_NAME_GOES_ON = re.compile(r"\s+(?=[A-Za-z(\[]|\\(?:math|text))")
#: Arrows that carry words already, from "\overset" inside "\underset".
_HELD = re.compile(r"—(.+)→|←(.+)—|[⇌↔=]\((.+)\)")
#: "d/dt" says what is done with the next thing; it is no factor.
_DERIVATIVE = re.compile(r"\(?[d∂]\S*/\(?[d∂]\S+")
_COMMAND = re.compile(r"[A-Za-z]+\*?|.?", re.DOTALL)
#: What a function takes: a fraction, or something that begins with a command.
_OF_FRACTION = re.compile(r"\\[cdt]?frac(?![A-Za-z])")
_OF_COMMAND = re.compile(r"\\(?!left|[bB]ig|[!,])")
#: The thin blank in "kJ\,mol" parts two units; in "10\,000" it says nothing.
_LETTER = re.compile(r"\\?[A-Za-z]")
#: A layout: where it stands, and for some of them its columns.
_LAYOUT = re.compile(
    r"\s*\{(?:(?:array|alignat\*?|alignedat|subarray)\}\s*(?:\[[tbc]\])?\s*\{[^{}]*\}"
    r"|[^{}]*\}(?:\[[tbc]\])?)"
)
#: Nobody writes a formula with so many groups inside each other.
_DEEPEST = 40

_PLAIN = "0123456789+-=()"
_RAISED = str.maketrans(_PLAIN + "ni°′'*†‡", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ°′′*†‡")
_LOWERED = str.maketrans(_PLAIN + "aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")


def _grouped(text: str) -> str:
    """*text* as one operand: in brackets when it holds an operator."""
    text = text.strip()
    alone = not re.search(r"[-+=<>±∓·×÷/ ]", text[1:]) or re.fullmatch(r"\([^()]*\)", text)
    return text if alone else f"({text})"


class _Ratio(str):
    """A fraction: what stands right beside it is multiplied with it."""


class _Words(str):
    """Words, a unit or the name of a function: never a factor."""


def _script(inner: str, *, raised: bool) -> str:
    inner = inner.strip()
    if not inner:
        return ""
    if not raised and re.search(r"[→<>≤≥∈]", inner):
        return f"({''.join(inner.split())})"  # lim(x→0)
    if not raised and not re.search(r"[-+=⁺⁻]", inner) and not inner.isdecimal():
        return inner  # Km, Vmax and Km,app are how these are typed
    letters = _RAISED if raised else _LOWERED
    if all(ord(char) in letters for char in inner):
        return inner.translate(letters)
    sign = "^" if raised else "_"
    if len(inner) == 1:
        return sign + inner
    return f"({inner})" if inner.isalpha() else f"{sign}({inner})"


def _fraction(over: str, under: str) -> _Ratio:
    under = _grouped(under)
    if re.search(r"\d[A-Za-z]|[^(]\[|[^(]\(", under) and not under.startswith("("):
        under = f"({under})"  # Km/(Vmax[S]): both factors stand under the line
    return _Ratio(f"{_grouped(over)}/{under}")


def _between(before: str, kind: type[str] | None, piece: str) -> str:
    """What keeps two factors apart: 0.15 and 1/[S] must not read 0.151/[S].

    *before* is the text so far and *kind* what it ends with: a factor, a
    fraction, words, or None behind a sign.
    """
    if kind is None or not (kind is _Ratio or isinstance(piece, _Ratio)):
        return ""
    if _Words in (kind, type(piece)):
        return " "
    if isinstance(piece, _Ratio):
        if (
            kind is str
            and re.search(r"(?<![\w.,])\d+$", before)
            and re.fullmatch(r"\d+/\d+", piece)
        ):
            return " "  # 2 1/2
    elif not (piece[:1].isalnum() or piece[:1] in set("([{√")):
        return ""
    return " " if _DERIVATIVE.fullmatch(before.rsplit(" ", 1)[-1]) else "·"


def _marked(mark: str, text: str) -> str:
    text = text.strip()
    return normalize("NFC", text + mark) if len(text) == 1 else text


def _on_arrow(arrow: str, *words: str) -> str:
    """The enzyme on the arrow of a reaction is a part of what the reaction says."""
    if held := _HELD.fullmatch(arrow):
        words = (next(filter(None, held.groups())), *words)
        arrow = arrow[-1] if arrow.startswith("—") else arrow[0]
    said = ", ".join(word.strip() for word in words if word.strip())
    if not said:
        return f" {arrow} "
    return {"→": f" —{said}→ ", "←": f" ←{said}— "}.get(arrow, f" {arrow}({said}) ")


def _reaction(text: str) -> str:
    """mhchem: the figures of a formula are counts, a sign after ``^`` a charge."""

    def arrow(match: re.Match[str]) -> str:
        sign = {"<->": "↔", "->": "→", "<-": "←"}.get(match.group(1), "⇌")
        return _on_arrow(sign, *re.findall(r"\[([^\[\]]*)\]", match.group(2)))

    text = _REACTION_ARROW.sub(arrow, text)
    text = re.sub(r"(?<=[A-Za-z)\]])\d+", lambda count: count.group(0).translate(_LOWERED), text)
    text = re.sub(r"\^(\d*[+-])", r"^{\1}", text)
    return re.sub(r"(?<=[A-Za-z₀-₉)\]])([+-])(?=\s|/|$)", r"^{\1}", text)


class _Reader:
    """Reads a formula once, from left to right: a group before what stands around it."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.at = 0
        self.depth = 0

    def text(self, end: str = "") -> str:
        """Up to *end*, which is passed, or up to the last character."""
        if self.depth == _DEEPEST:
            return ""  # What is in the group is read on with what is around it.
        self.depth += 1
        out, kind, room = "", None, False
        while self.at < len(self.source):
            sign = self.source[self.at]
            if sign == "\\":
                piece = self.command()
            else:
                self.at += 1
                if sign == end:
                    break
                if sign in "^_":  # It belongs to what it stands at.
                    out += _script(self.argument(), raised=sign == "^")
                    continue
                piece = self.text("}") if sign == "{" else " " if sign in "&~" else sign
            if not piece.strip() or sign == "}":
                room = room or piece.isspace()
                continue
            apart = _between(out, kind, piece)
            if room and not (apart == "·" and isinstance(piece, _Ratio)):
                apart = " "
            out += apart + piece
            room = False
            if isinstance(piece, (_Ratio, _Words)):
                kind = type(piece)
            else:
                last = piece.rstrip()[-1]
                kind = str if last.isalnum() or last in set(")]}°′'%") else None
        self.depth -= 1
        return out + " " * room

    def blanks(self) -> None:
        while self.source[self.at : self.at + 1].isspace():
            self.at += 1

    def argument(self) -> str:
        """The group, the command or the character that comes next, as plain characters."""
        self.blanks()
        sign = self.source[self.at : self.at + 1]
        if sign == "\\":
            return self.command()
        if sign == "}":
            return ""  # The end of the group around it.
        self.at += 1
        return self.text("}") if sign == "{" else sign

    def option(self) -> str:
        """What stands in square brackets behind a command."""
        self.blanks()
        if not self.source.startswith("[", self.at):
            return ""
        self.at += 1
        return self.text("]")

    def raw(self) -> str:
        """The next group as it is written."""
        self.blanks()
        start, depth = self.at + 1, 0
        if not self.source.startswith("{", self.at):
            return ""
        while self.at < len(self.source):
            sign = self.source[self.at]
            depth += (sign == "{") - (sign == "}")
            self.at += 1
            if not depth:
                return self.source[start : self.at - 1]
        return self.source[start:]

    def command(self) -> str:
        before = self.source[: self.at][-1:]
        self.at += 1
        found = _COMMAND.match(self.source, self.at)
        name = found.group(0) if found else ""
        self.at += len(name)
        name = name[:-1] if len(name) > 1 and name.endswith("*") else name
        if name in _GREEK:
            goes_on = _NAME_GOES_ON.match(self.source, self.at)
            self.at = goes_on.end() if goes_on else self.at
            return _GREEK[name]
        if name == ",":
            ended = before.isalnum() or before in set(")]}%")
            return " " if ended and _LETTER.match(self.source, self.at) else ""
        if name in _SYMBOLS:
            if name.isalpha() and before.strip():
                self.blanks()  # "mol\cdot L" is one unit; "a \cdot b" is written with room.
            return _SYMBOLS[name]
        if not name.isalpha():
            return name  # "\%", "\{"
        return self.word(name, before)

    def word(self, name: str, before: str) -> str:
        """A command that takes what comes next, or a name such as "ln"."""
        if _LOOK.fullmatch(name):
            self.blanks()
            if name in {"left", "right"} and self.source.startswith(".", self.at):
                self.at += 1
            return ""
        if _FRACTION.fullmatch(name):
            return _fraction(self.argument(), self.argument())
        if name in _MARKS:
            return _marked(_MARKS[name], self.argument())
        if name == "sqrt":
            index = _script(self.option(), raised=True)
            return f"{index}√{_grouped(self.argument())}"
        if name in _ARROWS:
            below = self.option()
            return _on_arrow(_ARROWS[name], self.argument(), below)
        if name in {"overset", "underset", "stackrel"}:
            words, base = self.argument().strip(), self.argument().strip()
            if base in set("→←⇌↔=") or _HELD.fullmatch(base):
                return _on_arrow(base, words)
            return f"{base}({words})" if words else base
        if name in {"underbrace", "overbrace"}:
            braced = self.argument()
            self.blanks()
            if self.source[self.at : self.at + 1] not in {"_", "^"}:
                return braced
            self.at += 1
            return f"{braced} ({self.argument().strip()})"
        if name == "binom":
            return f"C({self.argument().strip()},{self.argument().strip()})"
        if name == "ce":
            return _Reader(_reaction(self.raw())).text()
        if name == "textcolor":
            self.raw()
            return self.argument()
        if name == "tag":
            return f" ({self.raw()})"
        if name in {"begin", "end"}:
            layout = _LAYOUT.match(self.source, self.at) if name == "begin" else None
            if layout:
                self.at = layout.end()
            else:
                self.raw()
            return " "
        if _UNREAD.fullmatch(name):
            self.raw()
            return " "
        if _FUNCTION.fullmatch(name):
            return self.function(name, before)
        if name.startswith("text") or name == "mathrm":
            return _Words(self.argument())
        if _WRAPPED.fullmatch(name) or self.source.startswith("{", self.at):
            return self.argument()
        return _Words(name)

    def function(self, name: str, before: str) -> _Words:
        """The name with room beside it; the logarithm of a fraction holds all of it."""
        said = f" {name}" if before.isalnum() or before in set(")]}") else name
        while (sign := self.source[self.at : self.at + 1]) in {"_", "^"}:
            self.at += 1
            said += _script(self.argument(), raised=sign == "^")
        ends = self.at
        self.blanks()
        if _OF_FRACTION.match(self.source, self.at):
            of = self.argument()
            return _Words(f"{said} {of}" if name == "lim" else f"{said}({of})")
        if self.source.startswith("{", self.at):
            return _Words(f"{said} {self.argument()}")
        if _OF_COMMAND.match(self.source, self.at):
            return _Words(f"{said} ")
        self.at = ends
        return _Words(said)


def written_formula(tex: str) -> str:
    """The formula *tex*, without its delimiters, as plain characters."""
    return " ".join(_Reader(tex).text().split())


def plain_math(text: str, write: Callable[[str], str] = written_formula) -> str:
    """*text* with every formula in delimiters written as plain characters, by *write*."""
    if "$" not in text and "\\" not in text:
        return text
    return _MATHS.sub(lambda maths: write(next(filter(None, maths.groups()))), text)


#: The field of a model that is shown as one plain line: a name, a title.
PlainLine = Annotated[str, AfterValidator(lambda text: plain_math(text))]
