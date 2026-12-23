"""What whoever asked for a book has said about it, for every step that writes it (ADR 0109).

The words of the learner used to end at the outline. "600 to 800 characters in every
chapter", "no exercises" and the manuscript itself never reached the model that wrote the
chapters, and none of its parts knew what the part before it had already told.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from deeptutor.utils.passages import best_passage, both_ends, tokens_in

from .lengths import Length, unit
from .models import Block, BlockStatus, BlockType, Chapter, Page

#: What the learner's words may take of a prompt. A longer text is a material too.
REQUEST_TOKENS = 6_000
#: The same for a drawing or a question, which needs the wishes and not the manuscript.
_BRIEF_TOKENS = 1_500
#: The end of the chapter before, and the beginning of what follows a rewritten block.
_BESIDE_CHARS = 700
#: What another block of the page is about, in its line of the plan.
_FOCUS_CHARS = 160
#: The text of the chapter so far, from its end.
_SO_FAR_TOKENS = 5_000
_ANY_LEVEL = {"", "mixed"}


def told_in(blocks: Iterable[Block]) -> str:
    """The running text of *blocks* as a reader reads it: no notes, cards or questions."""
    texts: list[str] = []
    for block in blocks:
        if block.status != BlockStatus.READY:
            continue
        if block.type == BlockType.TEXT:
            texts.append(str(block.payload.get("body") or ""))
        elif block.type == BlockType.SECTION:
            texts.append(str(block.payload.get("intro") or ""))
            texts += [
                str(part.get("body") or "")
                for part in block.payload.get("subsections") or []
                if isinstance(part, dict)
            ]
    return "\n\n".join(filter(None, map(str.strip, texts)))


def is_long(request: str) -> bool:
    """Whether *request* holds more than wishes: a pasted text, which is read like a file."""
    return tokens_in(request) > REQUEST_TOKENS


def words_about(request: str, about: str, *, room: int = REQUEST_TOKENS, language: str) -> str:
    """The learner's own words, whole where there is room for them.

    The wishes stand before or behind a long pasted text. Of the text itself it is
    the passage about *about*.
    """
    request = request.strip()
    size = tokens_in(request)
    if size <= room:
        return request
    chars = len(request) * room // size
    ends = both_ends(request, chars // 3)
    passage = best_passage(request, about, chars - len(ends))
    return f"{ends}\n\n{_words('part_of_it', language, passage=passage)}"


@dataclass(frozen=True)
class BookBrief:
    """The wishes for a book, as one of its chapters needs them."""

    language: str = "en"
    #: The learner's own words, those of them that concern this chapter.
    request: str = ""
    level: str = ""
    #: For every chapter, as it stands on the proposal.
    length: Length | None = None
    #: The titles of all chapters in their order, and where this one is among them.
    chapters: Sequence[str] = field(default_factory=tuple)
    at: int = -1
    #: How the chapter before this one ends.
    before: str = ""

    @classmethod
    def of(
        cls,
        chapter: Chapter,
        *,
        language: str,
        request: str = "",
        level: str = "",
        length: object = None,
        chapters: Sequence[Chapter] = (),
        page_before: Page | None = None,
    ) -> BookBrief:
        about = " ".join([chapter.title, chapter.summary, *chapter.learning_objectives])
        return cls(
            language=language,
            request=words_about(request, about, language=language),
            level="" if level.strip().lower() in _ANY_LEVEL else level.strip(),
            length=Length.read(length),
            chapters=tuple(row.title for row in chapters),
            at=next((at for at, row in enumerate(chapters) if row.id == chapter.id), -1),
            before=_end_of(told_in(page_before.blocks)) if page_before else "",
        )

    def _say(self, key: str, **values: object) -> str:
        return _words(key, self.language, **values)

    def _said(self, request: str) -> list[str]:
        rows = []
        if self.level:
            rows.append(self._say("readers", level=self.level))
        if request:
            rows.append(self._say("asked", request=request))
        return rows

    def for_plan(self) -> str:
        """The front of the request that designs the chapter."""
        rows = self._said(self.request)
        if len(self.chapters) > 1:
            listed = [_marked(at == self.at, title) for at, title in enumerate(self.chapters)]
            rows.append(self._say("chapters", rows="\n".join(listed)))
        if self.length:
            rows.append(self._say("length", length=self.length.told(self.language)))
        if self.request:
            rows.append(self._say("plan_rules", unit=unit(self.language)))
        return _blocks(rows)

    def for_block(self, *, brief: bool = False) -> str:
        """The front of a request that writes one block."""
        request = self.request
        if brief and (size := tokens_in(request)) > _BRIEF_TOKENS:
            request = both_ends(request, len(request) * _BRIEF_TOKENS // size)
        rows = self._said(request)
        if request:
            rows.append(self._say("write_rules"))
        return _blocks(rows)

    def plan_of(self, page: Page, block: Block) -> str:
        """All blocks of *page*, with *block* marked. Empty where it is the only one."""
        if len(page.blocks) < 2:
            return ""
        rows = [_marked(row.id == block.id, _line_of(row, own=block)) for row in page.blocks]
        return _blocks([self._say("page_plan", rows="\n".join(rows))])

    def story_around(self, page: Page, block: Block, written: Sequence[str] = ()) -> str:
        """What a text that runs on goes on from, and where it has to arrive.

        *written* are the parts of *block* itself that are done.
        """
        at = next((at for at, row in enumerate(page.blocks) if row.id == block.id), 0)
        so_far = "\n\n".join(filter(None, [told_in(page.blocks[:at]), *written]))
        rows = []
        if self.before:
            rows.append(self._say("before", text=self.before))
        if so_far:
            size = tokens_in(so_far)
            if size > _SO_FAR_TOKENS:
                so_far = _end_of(so_far, len(so_far) * _SO_FAR_TOKENS // size)
            rows.append(self._say("so_far", text=so_far))
        if behind := told_in(page.blocks[at + 1 :]):
            # Written again on its own, in the middle of a finished chapter.
            rows.append(self._say("goes_on", text=behind[:_BESIDE_CHARS].rstrip()))
        return _blocks(rows)

    def again(self, text: str, count: int, wanted: Length) -> str:
        """The end of a request for the same text in another length."""
        too_long = bool(wanted.most) and count > wanted.most
        return "\n\n" + self._say(
            "again",
            text=text,
            count=count,
            unit=unit(self.language),
            length=wanted.told(self.language),
            way=self._say("shorter" if too_long else "longer"),
        )


def _words(key: str, language: str, **values: object) -> str:
    # Late, because everything that writes a block imports this module.
    from .blocks._prompts import get_book_prompt, load_book_prompts

    return get_book_prompt(load_book_prompts("brief", language), key).format(**values).strip()


def _end_of(text: str, chars: int = _BESIDE_CHARS) -> str:
    return text if len(text) <= chars else "…" + text[-chars:].lstrip()


def _marked(own: bool, text: str) -> str:
    return f"{'→' if own else '-'} {text}".rstrip()


def _line_of(block: Block, *, own: Block) -> str:
    focus = " ".join(str(block.params.get("focus") or "").split())
    if len(focus) > _FOCUS_CHARS and block.id != own.id:
        focus = focus[:_FOCUS_CHARS].rstrip() + "…"
    return f"[{block.type.value}] " + ": ".join(filter(None, (block.title, focus)))


def _blocks(rows: list[str]) -> str:
    return "\n\n".join(rows) + "\n\n" if rows else ""


__all__ = ["REQUEST_TOKENS", "BookBrief", "is_long", "told_in", "words_about"]
