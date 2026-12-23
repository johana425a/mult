"""Deterministic objective -> teaching excerpts selection.

Given a corpus manifest, pick a small set of chunks that cover the current
objective. The tutor receives this brief before its first word, so a lesson
starts from the learner's own textbook whether or not the model thinks of
looking for one.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import asdict, dataclass
import hashlib
import math
import re

from deeptutor.learning.corpus_index import Chunk, CorpusManifest
from deeptutor.utils.plain_math import plain_math

#: Words that say how to learn something, not what.
_STOP_WORDS = frozenset(
    "a an the of in on at to for from by with and or not is are was were be as its it this that "
    "these those how why what which when where who than then into between about explain describe "
    "define understand identify compare calculate state list discuss outline summarize know "
    "basic concept concepts definition principle principles overview introduction".split()
)
#: The same for Chinese and Japanese, where a phrase has no spaces to split at.
_INSTRUCTION_RE = re.compile(
    r"能够|理解|掌握|了解|熟悉|说明|解释|描述|简述|阐述|概述|比较|区分|列举|计算|分析|认识|学习|"
    r"为什么|怎么样|怎样|怎么|如何|什么是|是什么|有哪些|哪些|以及|及其|"
    r"(?<!目)的|(?<![参赋给])与|(?<![涉普以])及|(?<![饱中调温缓亲共总谐])和(?![性力弦])|"
    r"(?<![相绝针成配反应面核])对(?![照称数象应立比流偶映位])|或者"
)
#: Nouns nearly every section title carries. They rank a passage and prove nothing.
_GENERIC = frozenset(
    "概念 定义 原理 机制 特点 特征 作用 意义 方法 过程 类型 种类 分类 应用 区别 关系 性质 功能 "
    "基本概念 基本原理 作用机制 主要特点 影响因素 基础 概述 简介 一个 一种 其 是 在 对 中 以 为".split()
)
_SEPARATOR_RE = re.compile(r"[^\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af+\-]+|_+")
#: What the objective is worked out from comes after these, not what it is.
_LEAD_RE = re.compile(r"^(?:由|从|通过|根据|依据|按照|利用|借助)(?=..)")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")
_WORD_RE = re.compile(r"[^\W_][\w+\-]*")

MAX_EXCERPTS = 6
MAX_BRIEF_CHARS = 5_000
#: The pages that an outline names for an objective may take up more: they are
#: known to be about it.
MAX_NAMED_CHARS = 8_000
_EXPANSION_CHARS = 1_500


@dataclass(frozen=True)
class LessonExcerpt:
    chunk_id: str
    source_id: str
    path: str
    chapter: str
    heading_path: tuple[str, ...]
    start_line: int
    end_line: int
    text: str
    score: float
    place: tuple[str, ...] = ()
    #: Its number in the chapter, to tell whether it goes on from the one before it.
    order: int = 0

    def follows(self, before: LessonExcerpt) -> bool:
        """It is the next passage of the same page."""
        return bool(self.place) and (before.source_id, before.heading_path, before.place) == (
            self.source_id,
            self.heading_path,
            self.place,
        ) and self.order == before.order + 1


@dataclass(frozen=True)
class LessonBrief:
    objective_id: str
    objective_name: str
    coverage: str
    excerpts: tuple[LessonExcerpt, ...]
    missing: tuple[str, ...]
    brief_hash: str

    def to_dict(self) -> dict:
        return {
            "objective_id": self.objective_id,
            "objective_name": self.objective_name,
            "coverage": self.coverage,
            "excerpts": [asdict(item) for item in self.excerpts],
            "missing": list(self.missing),
            "brief_hash": self.brief_hash,
        }


def _folded(text: str) -> str:
    """A text as it is compared: ``$K_m$`` in a chat is the Km of an objective."""
    return plain_math(text).casefold()


def _pairs(run: str) -> list[str]:
    return [run[at : at + 2] for at in range(len(run) - 1)] or [run]


def tokens_of(text: str) -> list[str]:
    """What can be looked up in a text: words, and pairs of Chinese characters."""
    found: list[str] = []
    for word in _WORD_RE.findall(_folded(str(text or ""))):
        at = 0
        for run in _CJK_RE.finditer(word):
            found.append(word[at : run.start()])
            found.extend(_pairs(run.group()))
            at = run.end()
        found.append(word[at:])
    return list(dict.fromkeys(token for token in found if token and token not in _STOP_WORDS))


def subjects_of(name: str) -> list[str]:
    """The things an objective is about, as phrases a reader would recognise."""
    parts: list[str] = []
    for phrase in _SEPARATOR_RE.split(_INSTRUCTION_RE.sub(" ", plain_math(str(name or "")))):
        words = _LEAD_RE.sub("", phrase.strip("-+ "))
        if not words or words.casefold() in _STOP_WORDS or words in _GENERIC:
            continue
        if len(words) == 1 and not _CJK_RE.match(words):
            continue
        parts.append(words)
    return list(dict.fromkeys(parts))


def _mentions(subject: str, folded: str) -> bool:
    """Whether a passage is about *subject*, also when it words it a little differently."""
    wanted = subject.casefold()
    if wanted in folded:
        return True
    if not _CJK_RE.search(wanted):
        # "membranes" and "membrane" are one word to a learner.
        stem = re.sub(r"(?:es|s)$", "", wanted)
        return len(stem) >= 4 and stem in folded
    # Books write "ATP 合酶" and "ATP合酶" for the same thing.
    if wanted in re.sub(r"\s+", "", folded):
        return True
    # The first characters of a compound tell its kind: a passage on oxidative
    # phosphorylation shares most of the word with photophosphorylation.
    pairs = tokens_of(wanted)
    return (
        len(pairs) >= 3
        and pairs[0] in folded
        and sum(pair in folded for pair in pairs) >= 0.5 * len(pairs)
    )


class _Ranking:
    """How well each chunk answers an objective: rare words count, long chunks do not."""

    def __init__(
        self, chunks: Sequence[Chunk], subjects: Sequence[str], name: str, context: str
    ) -> None:
        wanted = dict.fromkeys(tokens_of(context), 0.25)
        wanted.update(dict.fromkeys(tokens_of(name), 1.0))
        wanted.update(dict.fromkeys((t for s in subjects for t in tokens_of(s)), 1.0))
        self._phrases = [subject.casefold() for subject in subjects if len(subject) > 2]
        folded = [_folded(chunk.text) for chunk in chunks]
        average = sum(map(len, folded)) / max(1, len(folded)) or 1.0
        weights = {}
        for token, share in wanted.items():
            holders = sum(token in text for text in folded)
            weights[token] = share * math.log(1 + (len(folded) - holders + 0.5) / (holders + 0.5))
        self.scores: dict[str, float] = {}
        for chunk, text in zip(chunks, folded, strict=True):
            heading = _folded(" ".join(chunk.heading_path))
            damping = 1.2 * (0.25 + 0.75 * len(text) / average)
            score = 0.0
            for token, weight in weights.items():
                count = text.count(token)
                score += weight * (2.2 * count / (count + damping) if count else 0.0)
                score += weight * 1.5 * (token in heading)
            score += 2.0 * sum(phrase in text for phrase in self._phrases)
            score += 3.0 * sum(phrase in heading for phrase in self._phrases)
            self.scores[chunk.chunk_id] = score


def _digest(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def _excerpt(manifest_paths: dict[str, str], chunk: Chunk, score: float) -> LessonExcerpt:
    return LessonExcerpt(
        chunk_id=chunk.chunk_id,
        source_id=chunk.source_id,
        path=manifest_paths.get(chunk.source_id, ""),
        chapter=chunk.heading_path[-1] if chunk.heading_path else "",
        heading_path=chunk.heading_path,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        text=chunk.text,
        score=round(score, 3),
        place=chunk.place,
        order=chunk.order,
    )


def build_lesson_brief(
    manifest: CorpusManifest,
    *,
    objective_id: str,
    objective_name: str,
    keywords: list[str] | None = None,
    context: str = "",
    named: Collection[str] = (),
    max_excerpts: int = MAX_EXCERPTS,
    max_chars: int = MAX_BRIEF_CHARS,
) -> LessonBrief:
    """Select up to ``max_excerpts`` chunks for one objective.

    ``context`` is the module the objective belongs to. It helps to choose
    between two passages and is never counted as covered or missing.

    ``named`` are the ids of the chunks on the pages that the outline gives for
    the objective. They come first, all of them where they fit, and also when
    they never use its words: a book can be in another language than the course.
    """
    subjects = list(dict.fromkeys(keywords)) if keywords else subjects_of(objective_name)
    # "Definition and principle" alone names nothing more specific.
    subjects = subjects or [objective_name.strip()]
    nothing = LessonBrief(
        objective_id=objective_id,
        objective_name=objective_name,
        coverage="none",
        excerpts=(),
        missing=tuple(subjects),
        brief_hash=_digest(objective_id),
    )
    chunks = manifest.chunks
    if not chunks:
        return nothing
    scores = _Ranking(chunks, subjects, objective_name, context).scores
    position = {chunk.chunk_id: index for index, chunk in enumerate(chunks)}
    ranked = sorted(chunks, key=lambda c: (-scores[c.chunk_id], position[c.chunk_id]))
    on_page = [chunk for chunk in ranked if chunk.chunk_id in named]
    about = [
        chunk
        for chunk in ranked[: max_excerpts * 8]
        if chunk.chunk_id not in named and mentions(subjects, chunk)
    ]
    if not on_page and not about:
        return nothing

    selected: list[Chunk] = []

    def select(wanted: Sequence[Chunk], among: Collection[str], most: int, room: int) -> None:
        def add(chunk: Chunk) -> bool:
            used = sum(len(other.text) for other in selected)
            if chunk in selected or len(selected) >= most:
                return False
            if selected and used + len(chunk.text) > room:
                return False
            selected.append(chunk)
            return True

        for rank, chunk in enumerate(wanted):
            # A definition goes on below its first lines, and often begins above them.
            beside = position[chunk.chunk_id]
            if add(chunk) and rank < 2:
                for index in (beside + 1, beside - 1):
                    if not 0 <= index < len(chunks) or chunks[index].chunk_id not in among:
                        continue
                    if chunks[index].chapter_id == chunk.chapter_id:
                        add(chunks[index])

    select(on_page, named, len(chunks), MAX_NAMED_CHARS)
    select(about, position, len(selected) + max_excerpts, max_chars)

    text = "\n".join(_searchable(chunk) for chunk in selected)
    missing = tuple(
        subject
        for subject in subjects
        if not _mentions(subject, text) and (not on_page or comparable(subject, text))
    )
    covered = 1.0 - len(missing) / len(subjects)
    # In reading order, so that neighbouring passages read as one.
    selected.sort(key=lambda chunk: position[chunk.chunk_id])
    paths = {doc.source_id: doc.path for doc in manifest.documents}
    return LessonBrief(
        objective_id=objective_id,
        objective_name=objective_name,
        coverage="full" if covered >= 0.8 else "partial",
        excerpts=tuple(_excerpt(paths, chunk, scores[chunk.chunk_id]) for chunk in selected),
        missing=missing,
        brief_hash=_digest("|".join([objective_id, *[c.chunk_id for c in selected]])),
    )


def _searchable(chunk: Chunk) -> str:
    return _folded(" ".join([*chunk.heading_path, chunk.text]))


def mentions(subjects: Iterable[str], chunk: Chunk) -> bool:
    """Whether a passage or its heading is about one of *subjects*."""
    text = _searchable(chunk)
    return any(_mentions(subject, text) for subject in subjects)


def brief_of_everything(
    manifest: CorpusManifest,
    *,
    objective_id: str,
    objective_name: str,
    max_chars: int = MAX_BRIEF_CHARS,
) -> LessonBrief | None:
    """All of the materials, when they are short enough to be given whole.

    Then there is nothing to select. "No textbook evidence" would only mean that
    a chat or a note words the objective differently, and the tutor would tell
    the learner that their own material says nothing about it.
    """
    chunks = manifest.chunks
    if not chunks or sum(len(chunk.text) for chunk in chunks) > max_chars:
        return None
    paths = {doc.source_id: doc.path for doc in manifest.documents}
    return LessonBrief(
        objective_id=objective_id,
        objective_name=objective_name,
        coverage="partial",
        excerpts=tuple(_excerpt(paths, chunk, 0.0) for chunk in chunks),
        missing=(),
        brief_hash=_digest("|".join([objective_id, *[chunk.chunk_id for chunk in chunks]])),
    )


def scores_for(chunks: Sequence[Chunk], request: str, *, context: str = "") -> dict[str, float]:
    """How well each chunk answers *request*, by its id. *context* only helps to choose."""
    return _Ranking(chunks, [], request, context).scores


def passages_for(
    manifest: CorpusManifest, request: str, *, objective: str = "", limit: int
) -> list[LessonExcerpt]:
    """What a quiz, a report or a drawing asked for in a course should start from.

    The words of the request count most; the objective decides when a request
    such as "give me five questions" names no subject.
    """
    scores = scores_for(manifest.chunks, request, context=objective)
    paths = {doc.source_id: doc.path for doc in manifest.documents}
    chosen: list[LessonExcerpt] = []
    for chunk in sorted(manifest.chunks, key=lambda c: -scores[c.chunk_id]):
        limit -= len(chunk.text)
        if limit < 0 or scores[chunk.chunk_id] <= 0:
            break
        chosen.append(_excerpt(paths, chunk, scores[chunk.chunk_id]))
    return chosen


def expand_lesson_brief(
    manifest: CorpusManifest,
    brief: LessonBrief,
    *,
    max_extra: int = 3,
    max_chars: int = MAX_BRIEF_CHARS + _EXPANSION_CHARS,
    coverage_target: str = "full",
) -> LessonBrief:
    """One controlled expansion when the first brief is partial.

    Preference order: same chapter -> adjacent chapter in the same file ->
    exam-syllabus chunks -> any chunk containing a missing term. Model choice
    is not involved. There is always room for a passage or two on what the pages
    of the outline leave out.
    """
    if brief.coverage == "none" or brief.coverage == coverage_target:
        return brief
    chosen = {item.chunk_id for item in brief.excerpts}
    chapters = {chunk.chapter_id for chunk in manifest.chunks if chunk.chunk_id in chosen}
    sources = {item.source_id for item in brief.excerpts}
    used = sum(len(item.text) for item in brief.excerpts)
    max_chars = max(max_chars, used + _EXPANSION_CHARS)

    def hits(chunk: Chunk) -> int:
        text = _searchable(chunk)
        return sum(_mentions(subject, text) for subject in brief.missing)

    def rank(row: tuple[int, Chunk]) -> tuple[int, int, int]:
        found, chunk = row
        syllabus = bool(chunk.heading_path) and "考纲" in chunk.heading_path[0]
        near = (chunk.chapter_id in chapters) * 4 + syllabus * 3 + (chunk.source_id in sources)
        return (found, near, -chunk.order)

    candidates = [
        (found, chunk)
        for chunk in manifest.chunks
        if chunk.chunk_id not in chosen and (found := hits(chunk))
    ]
    paths = {doc.source_id: doc.path for doc in manifest.documents}
    additions: list[LessonExcerpt] = []
    for found, chunk in sorted(candidates, key=rank, reverse=True):
        if len(additions) >= max_extra or used + len(chunk.text) > max_chars:
            break
        additions.append(_excerpt(paths, chunk, float(found)))
        used += len(chunk.text)
    if not additions:
        return brief
    excerpts = (*brief.excerpts, *additions)
    text = _folded("\n".join(" ".join([*item.heading_path, item.text]) for item in excerpts))
    missing = tuple(subject for subject in brief.missing if not _mentions(subject, text))
    return LessonBrief(
        objective_id=brief.objective_id,
        objective_name=brief.objective_name,
        coverage="partial" if missing else "full",
        excerpts=excerpts,
        missing=missing,
        brief_hash=_digest("|".join([brief.objective_id, *[e.chunk_id for e in excerpts]])),
    )


_HAN_RE = re.compile(r"[\u3400-\u9fff]")
_LONG_LATIN_RE = re.compile(r"[^\W\d_]{5,}", re.ASCII)


#: A text is written in a script when it has one word of it for ten of the other.
_SCRIPT_SHARE = 10
_SAMPLES = 20
_SAMPLE_CHARS = 1_000


def comparable(words: str, text: str) -> bool:
    """Whether *words* could stand in *text*: a Chinese term never does in an English book."""
    step = max(_SAMPLE_CHARS, len(text) // _SAMPLES)
    sample = "".join(text[at : at + _SAMPLE_CHARS] for at in range(0, len(text), step))
    han, latin = _scripts(sample)
    in_han, in_latin = _scripts(words)
    if in_han > 1 and in_latin <= in_han * _SCRIPT_SHARE:
        return latin <= han * _SCRIPT_SHARE
    return not in_latin or han <= latin * _SCRIPT_SHARE


def _scripts(text: str) -> tuple[int, int]:
    """How many Chinese characters it has, and how many words of five letters and more."""
    return len(_HAN_RE.findall(text)), len(_LONG_LATIN_RE.findall(text))


def answer_is_worded(answer: str, excerpts: str) -> bool:
    """Whether comparing the answer's words with the excerpts can say anything.

    A number with its unit is worked out rather than quoted, and an answer in
    a language the excerpts are not written in never shares a word with them.
    """
    text = str(answer or "")
    if len(_HAN_RE.findall(text)) >= 2:
        return bool(_HAN_RE.search(excerpts))
    return bool(_LONG_LATIN_RE.search(text) and _LONG_LATIN_RE.search(excerpts))


def answer_supported_by_brief(answer: str, brief_text: str) -> bool:
    """A choice answer is grounded when a third of its terms are in the brief."""
    terms = [term for term in tokens_of(answer) if len(term) >= 2]
    if not terms:
        return False
    folded = _folded(brief_text)
    return sum(term in folded for term in terms) >= max(1, len(terms) // 3)


_PLACES = {
    "page": ("page {}", "第 {} 页"),
    "slide": ("slide {}", "第 {} 张幻灯片"),
    "sheet": ("sheet {}", "工作表 {}"),
    "image": ("image {}", "第 {} 幅图"),
    "lines": ("lines {}", "第 {} 行"),
    "paragraphs": ("paragraphs {}", "第 {} 段"),
    "section": ("{}", "{}"),
    "unit": ("section {}", "第 {} 节"),
}


def place_label(place: Sequence[str], *, chinese: bool = False) -> str:
    """A place in a document, in the learner's language."""
    if len(place) < 2 or place[0] not in _PLACES:
        return ""
    value = place[1] if place[0] in {"sheet", "section"} else place[1].replace("-", "–")
    label = _PLACES[place[0]][chinese].format(value)
    if len(place) > 2 and place[0] == "sheet":
        label += (f" 第 {place[2]} 行" if chinese else f" rows {place[2]}").replace("-", "–")
    return label


#: Kinds of places that carry a number, for several of them in English.
_MANY = {"page": "pages {}", "slide": "slides {}", "image": "images {}", "unit": "sections {}"}


def places_label(places: Iterable[Sequence[str]], *, chinese: bool = False) -> str:
    """Several places of one document, neighbours as one run: ``pages 3–5, 9``."""
    comma = "、" if chinese else ", "
    numbers: dict[str, set[int]] = {}
    labels: dict[str, None] = {}
    for place in places:
        if len(place) == 2 and place[0] in _MANY and str(place[1]).isdigit():
            numbers.setdefault(place[0], set()).add(int(place[1]))
        elif label := place_label(place, chinese=chinese):
            labels[label] = None
    said = []
    for kind, found in numbers.items():
        runs: list[list[int]] = []
        for number in sorted(found):
            if runs and runs[-1][-1] == number - 1:
                runs[-1][1:] = [number]
            else:
                runs.append([number])
        span = comma.join("–".join(map(str, run)) for run in runs)
        form = _PLACES[kind][1] if chinese else _MANY[kind] if len(found) > 1 else _PLACES[kind][0]
        said.append(form.format(span))
    return comma.join([*said, *labels])


def run_label(places: Sequence[Sequence[str]], *, chinese: bool = False) -> str:
    """Neighbouring places as one, also when only the first and the last are known."""
    first, last = places[0], places[-1]
    runs = first[0] in {"lines", "paragraphs"} or (first[0] == "sheet" and len(first) == 3)
    if runs and tuple(first[:-1]) == tuple(last[:-1]):
        ends = f"{first[-1].split('-')[0]}-{last[-1].split('-')[-1]}"
        return place_label((*first[:-1], ends) if first != last else first, chinese=chinese)
    if first[0] == last[0] in _MANY and first[1].isdigit() and last[1].isdigit():
        run = range(int(first[1]), int(last[1]) + 1)
        return places_label(((first[0], str(number)) for number in run), chinese=chinese)
    ends = dict.fromkeys(place_label(place, chinese=chinese) for place in (first, last))
    return " – ".join(filter(None, ends))


def render_lesson_brief(
    brief: LessonBrief,
    *,
    taught_from: Iterable[str] = (),
    chosen_gaps: Iterable[str] = (),
    unread_documents: Iterable[str] = (),
    more_unread: int = 0,
    searchable: bool = False,
    complete: bool = True,
) -> str:
    """Render the brief for the tutor prompt.

    ``taught_from`` are the pages that the outline names for the objective,
    ``chosen_gaps`` name what could not be searched in the materials of the
    course, ``unread_documents`` are files the program did not open, and
    ``searchable`` says that the course has a knowledge base. They matter only
    while the excerpts leave something out.
    """
    gaps = [] if brief.coverage == "full" else list(chosen_gaps)
    unread = [] if brief.coverage == "full" else list(unread_documents)
    elsewhere = bool(gaps or unread) or (searchable and brief.coverage != "full")
    lines = [
        "[Lesson brief — the program selected this material for the current objective]",
        f"objective: {brief.objective_name or brief.objective_id}",
        f"coverage: {brief.coverage}",
    ]
    if pages := list(taught_from):
        lines.append(
            "The outline takes this objective from these pages. Teach from them first:\n"
            + "\n".join(f"- {page}" for page in pages)
        )
    if brief.missing:
        lines.append("not found in these excerpts: " + "、".join(brief.missing))
    if brief.coverage == "none" and elsewhere:
        lines.append("The text the program can search says nothing about this objective.")
    elif brief.coverage == "none":
        lines.append(
            "NO TEXTBOOK EVIDENCE was found for this objective. "
            "Every substantive point must be labelled model-supplemented; "
            "do not claim textbook support and do not invent citations."
        )
    elif brief.coverage == "partial":
        lines.append(
            "This is partial textbook evidence. Anything outside these excerpts "
            "must be labelled model-supplemented."
        )
    if searchable and brief.coverage != "full":
        lines.append("This course has a knowledge base: search it with rag before you teach.")
    if gaps:
        lines.append(
            "The program could not search all of these materials of the course. Look in them "
            "with read_source or workspace_document_read before you say that they do not cover "
            "something.\n"
            + "\n".join(f"- {gap}" for gap in gaps)
        )
    if unread:
        lines.append(
            "These workspace files were not opened. If one of them is the textbook or handout "
            "for this objective, read the relevant pages with workspace_document_read before "
            "you teach. A file name alone is not evidence.\n"
            + "\n".join(f"- {path}" for path in unread)
            + (f"\n- and {more_unread} more; see workspace_list" if more_unread > 0 else "")
        )
    if not complete and brief.coverage != "full":
        lines.append(
            "The workspace is too large to be searched to its end; "
            "workspace_search finds files that are not named here."
        )
    before, index = None, 0
    for excerpt in brief.excerpts:
        if before and excerpt.follows(before):
            lines.append(f"\n{excerpt.text}")
        else:
            index += 1
            where = ", ".join(filter(None, [excerpt.path, place_label(excerpt.place)]))
            if excerpt.chapter:
                where += f" · {excerpt.chapter}"
            lines.append(f"\n[excerpt {index}] {where}\n{excerpt.text}")
        before = excerpt
    lines.append(
        "\nTextbook evidence is what these excerpts say and what you read yourself this turn. "
        "If a point is covered by neither, say it is model-supplemented; "
        "never invent citations, line numbers, or page numbers."
    )
    return "\n".join(lines)
