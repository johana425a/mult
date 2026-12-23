"""The map on the first page of a book: its chapters, and which one leads to which."""

from __future__ import annotations

from collections.abc import Sequence

from .models import Chapter, ConceptEdge, ConceptGraph, ConceptNode


def with_root(chapter_map: ConceptGraph, book_title: str) -> ConceptGraph:
    """Join a map that falls into several parts under the title of the book."""
    led_to = {edge.dst for edge in chapter_map.edges}
    beginnings = [node for node in chapter_map.nodes if node.id not in led_to]
    if len(beginnings) < 2 or not book_title:
        return chapter_map
    root = "book"
    while chapter_map.node_by_id(root):
        root += "_"
    return ConceptGraph(
        nodes=[ConceptNode(id=root, label=book_title), *chapter_map.nodes],
        edges=[
            *chapter_map.edges,
            *(ConceptEdge(src=root, dst=node.id, relation="related") for node in beginnings),
        ],
    )


def after_edits(
    chapter_map: ConceptGraph, chapters: Sequence[Chapter], book_title: str
) -> ConceptGraph:
    """The map of the outline that the reader has confirmed.

    It is made together with the outline. What the reader changes in the editor,
    a title, the order, a chapter more or less, was missing on it, and its
    numbers were not the ones of the table of contents below.
    """
    ids = {node.chapter_id: node.id for node in chapter_map.nodes if node.chapter_id}
    if not ids:  # A map of concepts, from an earlier version, or none at all.
        return chapter_map
    nodes = [
        ConceptNode(
            id=ids.get(chapter.id, chapter.id),
            label=chapter.title,
            chapter_id=chapter.id,
            description=chapter.summary,
        )
        for chapter in chapters
    ]
    there = {node.id for node in nodes}
    edges = [edge for edge in chapter_map.edges if edge.src in there and edge.dst in there]
    return with_root(ConceptGraph(nodes=nodes, edges=edges), book_title)


__all__ = ["after_edits", "with_root"]
