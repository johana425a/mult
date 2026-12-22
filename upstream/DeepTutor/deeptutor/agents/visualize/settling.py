"""Bringing what a model drew into the form the canvas can show (ADR 0045).

A drawing used to be thrown away for one unescaped ``&``, a trailing comma, a
missing ``viewBox`` or a code fence of another name. Each of those can be put
right without asking the model again, and asking again often fails the same way.

``settled`` changes nothing that already passes ``validate_visualization``, and
it never makes content up: what it cannot put right goes back to the caller,
which spends its one repair call on it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from html import unescape
import json
import re
from typing import Any

from deeptutor.utils.json_parser import parse_json_response

from .utils import CHART_TYPES, MERMAID_KEYWORDS, validate_visualization

_FENCE = re.compile(r"^[ \t]*```(?P<tag>[\w+#.-]*)[^\n]*\n(?P<body>.*?)(?:^[ \t]*```|```[ \t]*$|\Z)", re.M | re.S)
_FENCE_TAGS = {
    "svg": ("svg", "xml", "html"),
    "chartjs": ("json", "javascript", "js", "chartjs", "chart", "json5"),
    "mermaid": ("mermaid",),
    "mindmap": ("mermaid", "mindmap"),
    "html": ("html", "htm"),
}


def fenced_blocks(reply: str) -> Iterator[tuple[str, str]]:
    """The language and body of each code block; the last one may lack its end."""
    for match in _FENCE.finditer(reply or ""):
        if body := match["body"].strip():
            yield match["tag"].lower(), body


def code_of(reply: str, render_type: str) -> str:
    """The drawing in a model reply: its code block, or the reply itself."""
    blocks = list(fenced_blocks(reply))
    wanted = _FENCE_TAGS.get(render_type, ())
    named = [body for tag, body in blocks if tag in wanted]
    unnamed = [body for tag, body in blocks if not tag or tag in ("text", "txt", "plaintext")]
    others = [body for _, body in blocks]
    found = max(named or unnamed or others or [(reply or "").strip()], key=len)
    return _outermost(found, render_type)


def settled(code: str, render_type: str) -> str:
    """*code* as the renderer needs it, or *code* itself where that is not possible."""
    if render_type not in _SETTLERS:
        return code
    text = code_of(code, render_type)
    if render_type in ("svg", "mindmap") and validate_visualization(text, render_type)[0]:
        return text
    better = _SETTLERS[render_type](text)
    return better if validate_visualization(better, render_type)[0] else text


def _outermost(text: str, render_type: str) -> str:
    """*text* without what stands around the drawing."""
    if render_type in ("svg", "html"):
        lower = text.lower()
        opening = ("<svg",) if render_type == "svg" else ("<!doctype", "<html")
        closing = "</svg>" if render_type == "svg" else "</html>"
        start = next((at for tag in opening if (at := lower.find(tag)) >= 0), -1)
        end = lower.rfind(closing)
        if start >= 0:
            return text[start : end + len(closing)] if end > start else text[start:]
    if render_type in ("mermaid", "mindmap"):
        lines = text.splitlines()
        for at, line in enumerate(lines):
            word = line.strip()
            if word.startswith(MERMAID_KEYWORDS):
                # Settings above the diagram belong to it; sentences do not.
                kept = [row for row in lines[:at] if row.strip().startswith("%%")]
                if lines[0].strip() == "---":
                    return text
                return "\n".join(kept + lines[at:]).strip()
    return text


# ── SVG ──────────────────────────────────────────────────────────────────────

_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}
_ENTITY = re.compile(r"&(?:(#\d+|#x[0-9a-f]+)|([a-z][a-z0-9]*));|&", re.I)
_SVG_HEAD = re.compile(r"<svg\b[^>]*>", re.I)
_LENGTH = r"""\b{name}\s*=\s*["']?\s*([\d.]+)\s*(?:px)?\s*["'\s>]"""


def _settled_svg(text: str) -> str:
    def entity(match: re.Match[str]) -> str:
        number, name = match.groups()
        if number or (name and name.lower() in _XML_ENTITIES):
            return match.group()
        if name:
            character = unescape(match.group())
            if character != match.group() and character not in "<>&":
                return character
        return "&amp;" + match.group()[1:]

    text = _ENTITY.sub(entity, text)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    # "[S] < Km" in a label is text; a tag starts with a letter, "/", "!" or "?".
    text = re.sub(r"<(?![A-Za-z/!?])", "&lt;", text)
    head = _SVG_HEAD.search(text)
    if head is None:
        return text
    tag = re.sub(r"\bviewbox\s*=", "viewBox=", head.group(), flags=re.I)
    additions = ""
    if "xmlns=" not in tag:
        additions += ' xmlns="http://www.w3.org/2000/svg"'
    if "xlink:" in text and "xmlns:xlink" not in tag:
        additions += ' xmlns:xlink="http://www.w3.org/1999/xlink"'
    if "viewBox=" not in tag:
        width = re.search(_LENGTH.format(name="width"), tag)
        height = re.search(_LENGTH.format(name="height"), tag)
        if width and height:
            additions += f' viewBox="0 0 {width[1]} {height[1]}"'
    return text[: head.start()] + tag[:4] + additions + tag[4:] + text[head.end() :]


# ── Chart.js ─────────────────────────────────────────────────────────────────

_CHART_NAMES = {
    **{name.lower(): name for name in CHART_TYPES},
    "horizontalbar": "bar", "column": "bar", "histogram": "bar", "area": "line",
    "spline": "line", "donut": "doughnut", "ring": "doughnut", "polar": "polarArea",
    "spider": "radar", "point": "scatter",
}
#: Chart.js calls these. In JSON they can only be text, and calling text breaks
#: the chart or its tooltips.
_FUNCTIONS = {
    "callback", "callbacks", "filter", "formatter", "generateLabels", "onClick",
    "onComplete", "onHover", "onProgress", "onResize", "sort", "itemSort", "labelColor",
}
_NUMBER = re.compile(r"[-+]?\d[\d,]*\.?\d*(?:e[-+]?\d+)?|[-+]?\.\d+", re.I)


def _number(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    match = _NUMBER.match(value.strip())
    try:
        return float(match.group().replace(",", "")) if match else None
    except ValueError:
        return None


def _without_functions(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_functions(item)
            for key, item in value.items()
            if key not in _FUNCTIONS
        }
    return [_without_functions(item) for item in value] if isinstance(value, list) else value


def _settled_chart(text: str) -> str:
    if re.search(r"\bfunction\s*\(|=>", text):
        # A repaired function would leave half of its body in the chart.
        text = _without_function_bodies(text)
    try:
        config = json.loads(text)
    except ValueError:
        # General JSON repair takes the first valid fragment, here a list of
        # numbers, for the whole reply. A chart is known to be one object.
        start = max(text.find("{"), 0)
        written = _JS_TOKEN.sub(_as_json, text[start:])
        written = re.sub(r",(?=\s*[}\]])", "", written)
        try:
            config, _ = json.JSONDecoder(strict=False).raw_decode(written)
        except ValueError:
            bare = re.sub(r'"(?:\\.|[^"\\])*"', "", written)
            if any(bare.count(a) > bare.count(b) for a, b in ("{}", "[]")):
                return text  # Cut off: half of the values would look like all of them.
            config = parse_json_response(written, fallback=None)
    if not isinstance(config, dict):
        return text
    for wrapper in ("config", "chart", "chartConfig", "options"):
        inner = config.get(wrapper)
        if "data" not in config and isinstance(inner, dict) and "data" in inner:
            config = inner
    kind = re.sub(r"[\s_-]", "", str(config.get("type") or "")).lower()
    name = _CHART_NAMES.get(kind)
    if name:
        config["type"] = name
    options = _without_functions(config.get("options"))
    options = options if isinstance(options, dict) else {}
    # A plugin is an object with functions; as JSON it is a name or a misplaced setting.
    plugins = config.pop("plugins", None)
    if isinstance(plugins, dict) and not options.get("plugins"):
        options["plugins"] = _without_functions(plugins)
    if kind == "horizontalbar":
        options.setdefault("indexAxis", "y")
    scales = options.get("scales")
    for axis in (scales.values() if isinstance(scales, dict) else ()):
        # Time axes need a date library that the page does not carry.
        if isinstance(axis, dict) and str(axis.get("type")).startswith("time"):
            axis["type"] = "category"
            axis.pop("time", None)
    data = config.get("data")
    if isinstance(data, dict):
        _settle_chart_data(data, options, kind=kind)
    if options:
        config["options"] = options
    else:
        config.pop("options", None)
    return json.dumps(config, ensure_ascii=False, indent=2)


#: The parts of a JavaScript object that JSON writes differently.
_JS_TOKEN = re.compile(
    r"""(?P<text>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)"""
    r"""|(?P<comment>//[^\n]*|/\*.*?\*/)"""
    r"""|(?P<key>[A-Za-z_$][\w$]*|\d+)(?=\s*:)|(?P<word>[A-Za-z_$][\w$.]*)"""
    r"""|(?P<number>\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?)""",
    re.S,
)


def _as_json(match: re.Match[str]) -> str:
    token = match.group()
    if match["comment"]:
        return ""
    if match["key"]:
        return f'"{token}"'
    if match["word"]:
        return token if token in ("true", "false", "null") else "null"
    if match["number"]:
        return repr(float(token)) if "." in token else token
    if token[0] == '"':
        return token
    inner = re.sub(r"""\\(['`])""", r"\1", token[1:-1])
    return '"' + re.sub(r'(?<!\\)"', r'\"', inner) + '"'


def _without_function_bodies(text: str) -> str:
    """*text* with every function replaced by ``null``."""
    start = re.compile(r"(?:function\s*\w*\s*\([^)]*\)|\([^()]*\)\s*=>|\b\w+\s*=>)\s*")
    out, at = [], 0
    while match := start.search(text, at):
        out.append(text[at : match.start()] + "null")
        end, depth = match.end(), 0
        quote = ""
        while end < len(text):
            character = text[end]
            if quote:
                if character == "\\":
                    end += 1
                elif character == quote:
                    quote = ""
            elif character in "\"'`":
                quote = character
            elif character in "([{":
                depth += 1
            elif character in ")]}":
                if depth == 0:
                    break
                depth -= 1
                if depth == 0 and text[match.end()] == "{":
                    end += 1
                    break
            elif character == "," and depth == 0:
                break
            end += 1
        at = end
    return "".join(out) + text[at:]


def _settle_chart_data(data: dict[str, Any], options: dict[str, Any], *, kind: str) -> None:
    axes = ("x", "y", "r") if kind in ("scatter", "bubble", "point") else ("y", "r")
    rows = data.get("datasets")
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        return
    data["datasets"] = rows = [row for row in rows if isinstance(row, dict)]
    longest = 0
    for row in rows:
        values = row.get("data")
        if isinstance(values, dict):
            data.setdefault("labels", list(values))
            values = list(values.values())
        if not isinstance(values, list):
            continue
        row["data"] = [
            {**value, **{axis: _number(value[axis]) for axis in axes if axis in value}}
            if isinstance(value, dict) else _number(value)
            for value in values
        ]
        if not any(isinstance(value, (dict, list)) for value in values):
            longest = max(longest, len(values))
        if kind == "area":
            row.setdefault("fill", True)
    if longest and not isinstance(data.get("labels"), list):
        # Without labels Chart.js has no places on the axis and draws nothing.
        data["labels"] = [str(index + 1) for index in range(longest)]
    if any(not str(row.get("label") or "").strip() for row in rows):
        title = _title_of(options)
        for index, row in enumerate(rows):
            if not str(row.get("label") or "").strip():
                # The legend would read "undefined".
                row["label"] = title if title and len(rows) == 1 else str(index + 1)
        plugins = options.setdefault("plugins", {})
        if len(rows) == 1 and isinstance(plugins, dict) and not title:
            plugins.setdefault("legend", {"display": False})


def _title_of(options: dict[str, Any]) -> str:
    plugins, scales = options.get("plugins"), options.get("scales")
    title = plugins.get("title") if isinstance(plugins, dict) else None
    if not isinstance(title, dict) and isinstance(scales, dict) and isinstance(scales.get("y"), dict):
        title = scales["y"].get("title")
    text = title.get("text") if isinstance(title, dict) else ""
    return " ".join(map(str, text)) if isinstance(text, list) else str(text or "").strip()


# ── Mermaid mind map ─────────────────────────────────────────────────────────


def _settled_mindmap(text: str) -> str:
    """One root: what stands beside it at the left edge belongs below it."""
    lines = text.splitlines()
    if not lines or lines[0].strip().lower() != "mindmap":
        return text
    kept, root, shift = ["mindmap"], None, 0
    for line in lines[1:]:
        if not line.strip() or line.lstrip().startswith("%%"):
            continue
        body = line.expandtabs(2)
        indent = len(body) - len(body.lstrip())
        if root is None:
            root = indent
        elif indent <= root:
            shift = root - indent + 2
        kept.append(" " * (indent + shift) + body.strip())
    return "\n".join(kept)


# ── HTML ─────────────────────────────────────────────────────────────────────

_VIEWPORT = '<meta name="viewport" content="width=device-width, initial-scale=1.0">'


def _settled_html(text: str) -> str:
    if not re.search(r"<(?:div|body|main|section|button|canvas|style|script|svg|p|h[1-6])\b", text, re.I):
        return text
    if not re.search(r"<html\b", text, re.I):
        body = re.sub(r"<!doctype[^>]*>", "", text, flags=re.I).strip()
        if not re.search(r"<body\b", body, re.I):
            body = f"<body>\n{body}\n</body>"
        text = f'<!DOCTYPE html>\n<html>\n<head>\n<meta charset="UTF-8">\n</head>\n{body}\n</html>'
    if not re.search(r"<!doctype", text, re.I):
        text = "<!DOCTYPE html>\n" + text
    if not re.search(r"""name\s*=\s*["']?viewport""", text, re.I):
        head = re.search(r"<head\b[^>]*>", text, re.I)
        page = re.search(r"<html\b[^>]*>", text, re.I)
        if head:
            text = f"{text[: head.end()]}\n{_VIEWPORT}{text[head.end() :]}"
        elif page:
            text = f"{text[: page.end()]}\n<head>\n{_VIEWPORT}\n</head>{text[page.end() :]}"
    return text


_SETTLERS: dict[str, Callable[[str], str]] = {
    "svg": _settled_svg,
    "chartjs": _settled_chart,
    "mindmap": _settled_mindmap,
    "html": _settled_html,
    "mermaid": lambda text: text,
}


__all__ = ["code_of", "fenced_blocks", "settled"]
