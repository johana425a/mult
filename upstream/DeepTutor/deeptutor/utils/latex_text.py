"""Put back the LaTeX that JSON decoding turned into control characters.

A model that writes maths into a JSON string often forgets to escape the
backslashes. ``"\\sqrt{x}"`` is then invalid JSON and reaches the repair pass,
but ``"\\frac{1}{2}"``, ``"\\beta"``, ``"\\theta"`` and ``"\\right"`` are all
*valid* JSON: the decoder reads ``\\f``, ``\\b``, ``\\t`` and ``\\r`` as control
characters, and the learner sees ``rac{1}{2}`` or ``heta``.

The control character that is left tells the two apart. A form feed or a
backspace before a letter is never real text. A tab, a carriage return or a
newline is LaTeX only when the letters after it complete a command.
"""

from __future__ import annotations

import json
import re
from typing import Any

_ESCAPES = {"\x08": "\\b", "\x0c": "\\f", "\t": "\\t", "\n": "\\n", "\r": "\\r"}

#: What follows the lost letter of a command that no ordinary word looks like.
_LOST_COMMAND = re.compile(
    r"[\x08\x0c](?=[A-Za-z])"
    r"|\t(?=(?:anh|au|binom|ext(?:bf|it|rm|sf|tt|color|normal|style)?|frac|herefore|heta"
    r"|hickapprox|hicksim|ilde|imes|riangle(?:down|left|lefteq|q|right|righteq)?"
    r"|woheadleftarrow|woheadrightarrow)(?![A-Za-z]))"
    r"|\n(?=(?:abla|earrow|exists|geq|leq|otin|parallel|subseteq|supseteq|warrow)(?![A-Za-z]))"
    r"|\r(?=(?:angle|brace|brack|ceil|floor|ho|ight(?:arrow|harpoonup|leftharpoons)?|m|vert|Vert)(?![A-Za-z]))"
)
#: These could also start a line or a cell, so only inline maths decides them.
_LOST_IN_MATHS = re.compile(r"\t(?=(?:an|o|op)(?![A-Za-z]))|\n(?=(?:e|eq|eg|i|ot|u)(?![A-Za-z]))")
_INLINE_MATHS = re.compile(r"(?<![\\$])\$(?!\$)[^$]{1,400}(?<!\\)\$(?![$\d])")


def _escaped(match: re.Match[str]) -> str:
    return _ESCAPES[match.group(0)]


def restore_latex(value: Any) -> Any:
    """Return ``value`` with lost LaTeX commands restored in every string."""
    if isinstance(value, str):
        if not any(mark in value for mark in _ESCAPES):
            return value
        value = _LOST_COMMAND.sub(_escaped, value)
        return _INLINE_MATHS.sub(lambda maths: _LOST_IN_MATHS.sub(_escaped, maths.group(0)), value)
    if isinstance(value, dict):
        return {restore_latex(key): restore_latex(item) for key, item in value.items()}
    if isinstance(value, list):
        return [restore_latex(item) for item in value]
    return value


def loads_with_latex(text: str) -> Any:
    """``json.loads`` for text that a model wrote, with its LaTeX intact.

    Anything that is not JSON still raises, so callers keep their own fallback.
    """
    from deeptutor.services.llm.provider_core.tool_arguments import preserve_latex_escapes

    try:
        return restore_latex(json.loads(text))
    except json.JSONDecodeError:
        latex = preserve_latex_escapes(text)
        if latex == text:
            raise
        return restore_latex(json.loads(latex))


__all__ = ["loads_with_latex", "restore_latex"]
