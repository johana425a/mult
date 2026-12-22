"""Formulas written as plain characters, for lines that cannot draw them.

The name of a knowledge point, a conversation title and a suggested question
stand in outlines, menus, buttons and the message box. Models write ``$K_m$``
there, and the learner read the source. ``plain_math`` writes what stands
between the maths delimiters the way a person types it: Km, Vmax, Ca²⁺, ΔG°′.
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
times × cdot · div ÷ pm ± mp ∓ ast * bullet • infty ∞ propto ∝ partial ∂ nabla ∇
le ≤ leq ≤ ge ≥ geq ≥ ne ≠ neq ≠ ll ≪ gg ≫ approx ≈ sim ~ simeq ≃ equiv ≡
to → rightarrow → longrightarrow → leftarrow ← Rightarrow ⇒ leftrightarrow ↔
Leftrightarrow ⇔ rightleftharpoons ⇌ uparrow ↑ downarrow ↓ therefore ∴ because ∵
circ ° degree ° prime ′ dagger † ddagger ‡ ell ℓ hbar ħ mid | vert | langle ⟨ rangle ⟩
sum ∑ prod ∏ int ∫ in ∈ notin ∉ subset ⊂ cup ∪ cap ∩ emptyset ∅ forall ∀ exists ∃
angle ∠ perp ⊥ parallel ∥ ldots … cdots … dots … % % & & # # $ $
""".split()
_SYMBOLS = dict(zip(_TABLE[::2], _TABLE[1::2]))
_SYMBOLS |= {"quad": " ", "qquad": " ", " ": " ", ";": " ", ":": " ", ",": "", "!": ""}
# Kept out of the way until the braces and scripts of the formula are read.
_SYMBOLS |= {"{": "\0", "}": "\1", "^": "\2", "_": "\3"}
#: Commands that only say how the next thing looks.
_LOOK = re.compile(
    r"\\(?:left|right|[bB]igg?[lr]?|displaystyle|textstyle|limits|nolimits|rm|bf|it)(?![A-Za-z])"
)
_WRAPPED = re.compile(
    r"\\(?:mathrm|mathbf|mathit|mathsf|mathtt|mathcal|mathbb|text(?:rm|bf|it|sf|tt)?|boldsymbol|bm"
    r"|operatorname\*?|mbox|vec|ddot|underline)\s*\{([^{}]*)\}"
)
#: A mean, an estimate: the mark belongs to the letter.
_MARKS = {"bar": "\u0304", "overline": "\u0304", "hat": "\u0302", "widehat": "\u0302"}
_MARKS |= {"tilde": "\u0303", "dot": "\u0307"}
_MARKED = re.compile(rf"\\({'|'.join(_MARKS)})(?![A-Za-z])\s*(?:\{{([^{{}}]*)\}}|([A-Za-z]))")
_CHEMISTRY = re.compile(r"\\ce\s*\{((?:[^{}]|\{[^{}]*\})*)\}")
_FRACTION = re.compile(r"\\[dt]?frac\s*(?:\{([^{}]*)\}|(\d))\s*(?:\{([^{}]*)\}|(\d))")
_ROOT = re.compile(r"\\sqrt\s*\{([^{}]*)\}")
_ARROW = re.compile(r"\\x(right|left)arrow\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}")
_LETTER = re.compile(rf"\\({'|'.join(_GREEK)})(?![A-Za-z])(?:\s+(?=[A-Za-z(\[]|\\(?:math|text)))?")
_COMMAND = re.compile(r"\\([A-Za-z]+|.)")
_SCRIPT = re.compile(r"([\^_])\s*(?:\{([^{}]*)\}|(\S))")

_PLAIN = "0123456789+-=()"
_RAISED = str.maketrans(_PLAIN + "ni°′'", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ°′′")
_LOWERED = str.maketrans(_PLAIN + "aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")


def _grouped(text: str) -> str:
    """*text* as one operand: in brackets when it holds an operator."""
    text = text.strip()
    return f"({text})" if re.search(r"[-+=·×/ ]", text[1:]) else text


def _script(match: re.Match[str]) -> str:
    raised = match.group(1) == "^"
    inner = (match.group(2) if match.group(2) is not None else match.group(3)).strip()
    if not inner:
        return ""
    letters = _RAISED if raised else _LOWERED
    drawable = all(ord(char) in letters for char in inner)
    if not raised and not re.search(r"[-+=]", inner) and not inner.isdecimal():
        return inner  # Km, Vmax and Km,app are how these are typed
    if drawable:
        return inner.translate(letters)
    if len(inner) == 1:
        return ("\2" if raised else "\3") + inner
    return f"({inner})" if inner.isalpha() else ("\2" if raised else "\3") + f"({inner})"


def _fraction(match: re.Match[str]) -> str:
    over, under = (match.group(1) or match.group(2), match.group(3) or match.group(4))
    under = _grouped(under or "")
    if re.search(r"\d[A-Za-z]|[^(]\[|[^(]\(", under) and not under.startswith("("):
        under = f"({under})"  # Km/(Vmax[S]): both factors stand under the line
    return f"{_grouped(over or '')}/{under}"


def _marked(match: re.Match[str]) -> str:
    inner = (match.group(2) if match.group(2) is not None else match.group(3)).strip()
    return normalize("NFC", inner + _MARKS[match.group(1)]) if len(inner) == 1 else inner


def _reaction(match: re.Match[str]) -> str:
    """mhchem: the figures of a formula are counts, a sign after ``^`` a charge."""
    text = match.group(1).replace("<=>", "⇌").replace("<->", "↔").replace("->", "→")
    text = re.sub(r"(?<=[A-Za-z)\]])\d+", lambda count: count.group(0).translate(_LOWERED), text)
    text = re.sub(r"\^(\d*[+-])", r"^{\1}", text)
    return re.sub(r"(?<=[A-Za-z₀-₉)\]])([+-])(?=\s|/|$)", r"^{\1}", text)


def written_formula(tex: str) -> str:
    """The formula *tex*, without its delimiters, as plain characters."""
    text = _CHEMISTRY.sub(_reaction, tex)
    text = _LOOK.sub("", text)
    text = _LETTER.sub(lambda letter: _GREEK[letter.group(1)], text)
    text = _COMMAND.sub(
        lambda command: _SYMBOLS.get(command.group(1), command.group(0)), text.replace("~", " ")
    )
    for _ in range(12):
        before = text
        text = _MARKED.sub(_marked, _WRAPPED.sub(r"\1", text))
        text = _SCRIPT.sub(_script, text)
        text = _FRACTION.sub(_fraction, text)
        text = _ARROW.sub(lambda arrow: "→" if arrow.group(1) == "right" else "←", text)
        text = _ROOT.sub(lambda root: f"√{_grouped(root.group(1))}", text)
        if text == before:
            break
    text = re.sub(r"[{}\\]", "", text)
    return " ".join(text.translate({0: "{", 1: "}", 2: "^", 3: "_"}).split())


def plain_math(text: str, write: Callable[[str], str] = written_formula) -> str:
    """*text* with every formula in delimiters written as plain characters, by *write*."""
    if "$" not in text and "\\" not in text:
        return text
    return _MATHS.sub(lambda maths: write(next(filter(None, maths.groups()))), text)


#: The field of a model that is shown as one plain line: a name, a title.
PlainLine = Annotated[str, AfterValidator(lambda text: plain_math(text))]
