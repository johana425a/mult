#!/usr/bin/env python
"""
CitationManager - Citation management system
Responsible for extracting citation information from tool calls and managing citation JSON files
"""

import asyncio
from datetime import datetime
import html
import json
import logging
from pathlib import Path, PurePosixPath
from typing import Any

from deeptutor.agents._shared.turn_knowledge import library_name
from deeptutor.agents.research.utils.readings import Reading
from deeptutor.learning.lesson_brief import place_label, places_label
from deeptutor.services.path_service import get_path_service
from deeptutor.utils.json_parser import parse_json_response

logger = logging.getLogger(__name__)

_RAG_SOURCE_FIELDS = ("chunks", "documents", "sources", "context", "retrieved_docs")

#: The type of a citation of one place in one of the learner's own documents.
DOCUMENT = "document"
#: These places belong to the whole report and not to the sub-topic that read them.
DOCUMENTS_BLOCK = "block_0"

#: What the reference list says, by language.
_WORDS = {
    "en": {
        "library": "Knowledge base “{name}”",
        "a_library": "Knowledge base",
        "file": "“{name}”",
        "asked": "searched for “{query}”",
        "comma": ", ",
        "between": "; ",
        "colon": ": ",
        "web_search": "Web search",
        "paper_search": "Paper search",
        "preprint": "Text of a paper",
        "research_audit": "Paper and its code",
        "research_lit": "Literature search",
        "exec": "Result of a calculation by program",
        "obsidian_read": "Note",
        "obsidian_search": "Search in the notes",
        "obsidian_list": "Folder of the notes",
    },
    "zh": {
        "library": "知识库「{name}」",
        "a_library": "知识库",
        "file": "《{name}》",
        "asked": "检索“{query}”",
        "comma": "",
        "between": "、",
        "colon": "：",
        "web_search": "网络搜索",
        "paper_search": "论文检索",
        "preprint": "论文原文",
        "research_audit": "论文与代码",
        "research_lit": "文献检索",
        "exec": "运行程序得到的结果",
        "obsidian_read": "笔记",
        "obsidian_search": "在笔记库中搜索",
        "obsidian_list": "笔记库目录",
    },
}


def _as_text(value: Any) -> str:
    """Normalize optional source metadata without leaking ``None`` values."""
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _rag_source_payload(answer_data: Any) -> tuple[list[Any], str]:
    """Normalize the object- and list-shaped payloads returned by RAG tools."""
    if isinstance(answer_data, list):
        return answer_data, ""
    if not isinstance(answer_data, dict):
        return [], ""

    kb_name = _as_text(answer_data.get("kb_name"))
    for field_name in _RAG_SOURCE_FIELDS:
        value = answer_data.get(field_name)
        if isinstance(value, list):
            return value, kb_name
    return [], kb_name


def _rag_source_info(document: Any, index: int) -> dict[str, Any]:
    """Convert one heterogeneous RAG result into stable citation metadata."""
    if isinstance(document, str):
        return {"content_preview": document[:200]}
    if not isinstance(document, dict):
        return {}

    content = document.get("content", document.get("text", ""))
    return {
        "title": _as_text(document.get("title", document.get("doc_title", ""))),
        "content_preview": _as_text(content)[:200],
        "source_file": _as_text(
            document.get("source", document.get("file_path", document.get("filename", "")))
        ),
        "page": document.get("page", document.get("page_number", "")),
        "chunk_id": document.get("chunk_id", document.get("id", index)),
        "score": document.get("score", document.get("similarity", "")),
    }


def _file_with_places(name: str, places: list[Any], words: dict[str, str]) -> str:
    """``《讲义.pdf》第 12 页`` or ``“notes.pdf”, pages 3–5``, as HTML."""
    where = places_label(places, chinese=words is _WORDS["zh"])
    title = words["file"].format(name=html.escape(name))
    return title + (words["comma"] + html.escape(where) if where else "")


class CitationManager:
    """Citation manager with global ID management"""

    def __init__(self, research_id: str, cache_dir: Path | None = None):
        """
        Initialize citation manager

        Args:
            research_id: Research task ID
            cache_dir: Cache directory path, if None uses default path
        """
        self.research_id = research_id
        if cache_dir is None:
            cache_dir = get_path_service().get_task_workspace("deep_research", research_id)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.citations_file = self.cache_dir / "citations.json"
        self._citations: dict[str, dict[str, Any]] = {}

        # Global citation ID counters
        self._plan_counter = 0  # For PLAN-XX format (planning stage)
        self._block_counters: dict[str, int] = {}  # For CIT-X-XX format (research stage)

        # Reference number mapping (citation_id -> ref_number for in-text citations)
        self._ref_number_map: dict[str, int] = {}

        # Lock for thread-safe operations in parallel mode
        self._lock = asyncio.Lock()

        self._load_citations()

    def generate_plan_citation_id(self) -> str:
        """
        Generate a new citation ID for planning stage (PLAN-XX format)

        Returns:
            Citation ID in PLAN-XX format
        """
        self._plan_counter += 1
        return f"PLAN-{self._plan_counter:02d}"

    def generate_research_citation_id(self, block_id: str) -> str:
        """
        Generate a new citation ID for research stage (CIT-X-XX format)

        Args:
            block_id: Block ID (e.g., "block_3")

        Returns:
            Citation ID in CIT-X-XX format
        """
        # Extract block number from block_id
        block_num = 0
        try:
            if block_id and "_" in block_id:
                block_num = int(block_id.split("_")[1])
        except (ValueError, IndexError):
            block_num = 0

        # Increment counter for this block
        block_key = str(block_num)
        if block_key not in self._block_counters:
            self._block_counters[block_key] = 0
        self._block_counters[block_key] += 1

        return f"CIT-{block_num}-{self._block_counters[block_key]:02d}"

    def get_next_citation_id(self, stage: str = "research", block_id: str = "") -> str:
        """
        Get the next available citation ID

        Args:
            stage: "planning" or "research"
            block_id: Block ID (required for research stage)

        Returns:
            Next available citation ID
        """
        if stage == "planning":
            return self.generate_plan_citation_id()
        return self.generate_research_citation_id(block_id)

    def citation_exists(self, citation_id: str) -> bool:
        """
        Check if a citation ID already exists

        Args:
            citation_id: Citation ID to check

        Returns:
            True if citation exists, False otherwise
        """
        return citation_id in self._citations

    def _load_citations(self):
        """Load citation information from JSON file and restore counters"""
        if self.citations_file.exists():
            try:
                with open(self.citations_file, encoding="utf-8") as f:
                    data = json.load(f)
                    self._citations = data.get("citations", {})

                    # Try to restore counters from saved state first
                    counters = data.get("counters", {})
                    if counters:
                        self._plan_counter = counters.get("plan_counter", 0)
                        self._block_counters = counters.get("block_counters", {})
                    else:
                        # Fallback: restore counters from existing citations
                        self._restore_counters_from_citations()
            except Exception as e:
                logger.warning("The citations of an earlier run could not be read: %s", e)
                self._citations = {}
        else:
            self._citations = {}

    def _restore_counters_from_citations(self):
        """Restore citation counters from existing citations to avoid ID conflicts"""
        for citation_id in self._citations.keys():
            if citation_id.startswith("PLAN-"):
                try:
                    num = int(citation_id.replace("PLAN-", ""))
                    self._plan_counter = max(self._plan_counter, num)
                except ValueError:
                    pass
            elif citation_id.startswith("CIT-"):
                try:
                    parts = citation_id.replace("CIT-", "").split("-")
                    if len(parts) == 2:
                        block_num = parts[0]
                        seq_num = int(parts[1])
                        if block_num not in self._block_counters:
                            self._block_counters[block_num] = 0
                        self._block_counters[block_num] = max(
                            self._block_counters[block_num], seq_num
                        )
                except (ValueError, IndexError):
                    pass

    def _save_citations(self):
        """Save citation information to JSON file"""
        try:
            data = {
                "research_id": self.research_id,
                "updated_at": datetime.now().isoformat(),
                "citations": self._citations,
                "counters": {
                    "plan_counter": self._plan_counter,
                    "block_counters": self._block_counters,
                },
            }
            with open(self.citations_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning("The citations could not be kept: %s", e)

    def validate_citation_references(self, text: str) -> dict[str, Any]:
        """
        Validate citation references in text and identify invalid ones

        Args:
            text: Text containing citation references like [[CIT-X-XX]]

        Returns:
            Dictionary with validation results:
            {
                "valid_citations": [...],
                "invalid_citations": [...],
                "is_valid": bool
            }
        """
        import re

        # Find all citation references in the text
        pattern = r"\[\[([A-Z]+-\d+-?\d*)\]\]"
        found_refs = re.findall(pattern, text)

        valid = []
        invalid = []

        for ref in found_refs:
            if self.citation_exists(ref):
                valid.append(ref)
            else:
                invalid.append(ref)

        return {
            "valid_citations": valid,
            "invalid_citations": invalid,
            "is_valid": len(invalid) == 0,
            "total_found": len(found_refs),
        }

    def fix_invalid_citations(self, text: str) -> str:
        """
        Remove or mark invalid citation references in text

        Args:
            text: Text containing citation references

        Returns:
            Text with invalid citations removed or marked
        """
        import re

        pattern = r"\[\[([A-Z]+-\d+-?\d*)\]\]\(#ref-[a-z]+-\d+-?\d*\)"

        def replace_invalid(match):
            citation_id = match.group(1)
            if self.citation_exists(citation_id):
                return match.group(0)  # Keep valid citations
            return ""  # Remove invalid citations

        return re.sub(pattern, replace_invalid, text)

    def add_citation(
        self,
        citation_id: str,
        tool_type: str,
        tool_trace: Any,
        raw_answer: str,  # Raw answer JSON string
        tool_metadata: dict[str, Any] | None = None,
    ) -> bool:
        """
        Add citation information

        Args:
            citation_id: Citation ID
            tool_type: Tool type
            tool_trace: ToolTrace object
            raw_answer: Raw answer (JSON string)
            tool_metadata: Structured ToolResult.metadata for this call, when
                available. Extractors prefer this over reparsing ``raw_answer``
                because tool messages now carry the textual answer rather than
                a JSON payload.

        Returns:
            Whether addition was successful
        """
        try:
            tool_type_lower = tool_type.lower()

            if tool_type_lower in ("rag", "rag_naive", "rag_hybrid") or tool_type_lower.startswith(
                ("pageindex_cloud_", "pageindex_oss_")
            ):
                citation_info = self._extract_rag_citation(
                    citation_id, tool_type, raw_answer, tool_trace, tool_metadata
                )
            elif tool_type_lower == "web_search":
                citation_info = self._extract_web_citation(
                    citation_id, tool_type, raw_answer, tool_trace, tool_metadata
                )
            elif tool_type_lower == "paper_search":
                citation_info = self._extract_paper_citation(
                    citation_id, tool_type, raw_answer, tool_trace, tool_metadata
                )
            elif tool_type_lower == "exec":
                citation_info = self._extract_code_citation(citation_id, tool_type, tool_trace)
            else:
                # Unknown tool type, use generic format
                citation_info = self._extract_generic_citation(citation_id, tool_type, tool_trace)
                sources = (tool_metadata or {}).get("sources")
                if isinstance(sources, list) and sources:
                    citation_info["web_sources"] = [
                        {"title": source.get("title") or "", "url": source.get("url") or ""}
                        for source in sources
                        if isinstance(source, dict)
                    ]

            if citation_info:
                self._citations[citation_id] = citation_info
                self._save_citations()
                return True
            return False
        except Exception as e:
            logger.warning("Citation %s was not added: %s", citation_id, e)
            return False

    def _extract_rag_citation(
        self,
        citation_id: str,
        tool_type: str,
        raw_answer: str,
        tool_trace: Any,
        tool_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract citation information for RAG retrieval with source documents.

        Prefers the structured ``ToolResult.metadata`` for the same reason
        :meth:`_extract_web_citation` does: ``raw_answer`` is the textual
        answer surfaced to the LLM, not a JSON payload, so parsing it usually
        yields no sources at all. Every RAG pipeline normalises what it
        retrieved into ``metadata["sources"]`` (see ``tools/builtin``), which
        is already the shape ``_rag_source_payload`` reads.
        """
        citation_info = {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
            "sources": [],  # List of source documents
        }

        try:
            source_documents, kb_name = _rag_source_payload(tool_metadata)
            if not source_documents:
                # No metadata (older traces, or a tool that only returns text):
                # fall back to parsing the answer, which is what this did before
                # the structured payload reached here.
                documents, answer_kb_name = _rag_source_payload(parse_json_response(raw_answer))
                source_documents = documents
                kb_name = kb_name or answer_kb_name
            sources = [
                source_info
                for index, document in enumerate(source_documents[:5])
                if (source_info := _rag_source_info(document, index))
            ]

            citation_info["kb_name"] = kb_name
            citation_info["sources"] = sources
            citation_info["total_sources"] = len(sources)

        except Exception as e:
            # If parsing fails, still return basic citation info
            logger.warning("The sources of a library search could not be read: %s", e)

        return citation_info

    def _extract_web_citation(
        self,
        citation_id: str,
        tool_type: str,
        raw_answer: str,
        tool_trace: Any,
        tool_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract citation information for web search with URLs.

        Prefers the structured ``ToolResult.metadata`` (which carries the
        provider's ``citations``/``results`` list) because ``raw_answer`` is
        the textual answer surfaced to the LLM, not a JSON payload.
        """
        citation_info = {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
            "web_sources": [],
        }

        web_sources: list[dict[str, Any]] = []

        candidate_lists: list[Any] = []
        if isinstance(tool_metadata, dict):
            for field_name in ("citations", "results", "web_results", "search_results", "urls"):
                value = tool_metadata.get(field_name)
                if isinstance(value, list) and value:
                    candidate_lists.append(value)
                    break

        if not candidate_lists:
            try:
                answer_data = parse_json_response(raw_answer)
                if isinstance(answer_data, dict):
                    for field_name in (
                        "citations",
                        "results",
                        "web_results",
                        "search_results",
                        "urls",
                    ):
                        value = answer_data.get(field_name)
                        if isinstance(value, list) and value:
                            candidate_lists.append(value)
                            break
            except (json.JSONDecodeError, Exception):
                pass

        for result_list in candidate_lists:
            for result in result_list:
                if not isinstance(result, dict):
                    continue
                url = result.get("url") or result.get("link") or ""
                if not url:
                    continue
                snippet = result.get("snippet") or result.get("description") or ""
                web_sources.append(
                    {
                        "title": result.get("title", ""),
                        "url": url,
                        "snippet": snippet[:200],
                        "domain": result.get("domain", ""),
                    }
                )

        citation_info["web_sources"] = web_sources
        citation_info["total_sources"] = len(web_sources)
        return citation_info

    def _extract_paper_citation(
        self,
        citation_id: str,
        tool_type: str,
        raw_answer: str,
        tool_trace: Any,
        tool_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract citation information for paper search - supports multiple papers.

        Prefers ``tool_metadata['papers']`` (set by ``PaperSearchToolWrapper``)
        because the tool message ``content`` is a markdown listing rather than
        a JSON payload.
        """
        citation_info = {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
            "papers": [],
        }

        try:
            papers: list[Any] = []
            if isinstance(tool_metadata, dict):
                meta_papers = tool_metadata.get("papers")
                if isinstance(meta_papers, list):
                    papers = meta_papers
            if not papers:
                answer_data = parse_json_response(raw_answer)
                if isinstance(answer_data, dict):
                    papers = answer_data.get("papers", []) or []

            if not papers:
                return citation_info

            # Process ALL papers (up to 5 for practicality)
            processed_papers = []
            for paper in papers[:5]:
                # Format authors
                authors = paper.get("authors", [])
                author_str = ", ".join(authors[:3])  # Display at most 3 authors
                if len(authors) > 3:
                    author_str += " et al."

                paper_info = {
                    "title": paper.get("title", ""),
                    "authors": author_str,
                    "authors_list": authors,
                    "year": paper.get("year", ""),
                    "url": paper.get("url", ""),
                    "arxiv_id": paper.get("arxiv_id", ""),
                    "abstract": paper.get("abstract", "")[:300],  # Truncate abstract
                    "doi": paper.get("doi", ""),
                    "venue": paper.get("venue", paper.get("journal", "")),
                }
                processed_papers.append(paper_info)

            citation_info["papers"] = processed_papers
            citation_info["total_papers"] = len(processed_papers)

            if processed_papers:
                primary = processed_papers[0]
                citation_info["title"] = primary["title"]
                citation_info["authors"] = primary["authors"]
                citation_info["authors_list"] = primary["authors_list"]
                citation_info["year"] = primary["year"]
                citation_info["url"] = primary["url"]
                citation_info["arxiv_id"] = primary["arxiv_id"]

            return citation_info
        except Exception as e:
            logger.warning("The papers of a search could not be read: %s", e)
            # Still return the basic citation info
            return citation_info

    def _extract_code_citation(
        self, citation_id: str, tool_type: str, tool_trace: Any
    ) -> dict[str, Any]:
        """Extract citation information for code execution"""
        return {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,  # Code content
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
        }

    def _extract_generic_citation(
        self, citation_id: str, tool_type: str, tool_trace: Any
    ) -> dict[str, Any]:
        """Extract generic citation information (unknown tool type)"""
        return {
            "citation_id": citation_id,
            "tool_type": tool_type,
            "query": tool_trace.query,
            "summary": tool_trace.summary,
            "timestamp": tool_trace.timestamp,
        }

    def get_citation(self, citation_id: str) -> dict[str, Any] | None:
        """Get citation information for specified citation ID"""
        return self._citations.get(citation_id)

    def get_all_citations(self) -> dict[str, dict[str, Any]]:
        """Get all citation information"""
        return self._citations.copy()

    def get_citations_file_path(self) -> Path:
        """Get citation JSON file path"""
        return self.citations_file

    def place_of(self, citation_id: str, language: str = "en") -> str:
        """``第 12 页`` for a number that stands for one place of a document."""
        document = (self.get_citation(citation_id) or {}).get("document") or {}
        return place_label(document.get("place") or (), chinese=language.startswith("zh"))

    def format_citation_for_report(self, citation_id: str, language: str = "en") -> str | None:
        """Render a reference-list entry for ``citation_id`` as HTML.

        It says where the learner can look something up: the file and the page,
        the library, or the web page. Output may include ``<em>``, ``<a>``, and
        ``<br>`` tags. All user-controlled fields are HTML-escaped inside this
        method so the caller can drop the result directly into the page.
        """
        citation = self.get_citation(citation_id)
        if not citation:
            return None
        words = _WORDS["zh" if language.lower().startswith("zh") else "en"]
        tool_type = str(citation.get("tool_type") or "").lower()
        if tool_type == DOCUMENT:
            document = citation["document"]
            return _file_with_places(document["name"], [document["place"]], words)
        if tool_type == "paper_search" and (papers := self._format_paper_search_apa(citation)):
            return papers
        if tool_type in {"rag", "rag_naive", "rag_hybrid"} or tool_type.startswith("pageindex_"):
            return self._format_library(citation, words)

        query = str(citation.get("query") or "").strip()
        head = words.get(tool_type) or html.escape(tool_type.replace("_", " "))
        if query and tool_type != "exec":
            head += words["colon"] + html.escape(query)
        links = []
        for source in citation.get("web_sources") or []:
            if url := str(source.get("url") or "").strip():
                title = str(source.get("title") or "").strip() or url
                links.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(title)}</a>')
        return "<br>".join([head, *links])

    @staticmethod
    def _format_library(citation: dict[str, Any], words: dict[str, str]) -> str:
        """The library, its files and their pages; the search only when no file is known."""
        name = library_name(str(citation.get("kb_name") or ""))
        head = words["library"].format(name=html.escape(name)) if name else words["a_library"]
        files: dict[str, list[tuple[str, str]]] = {}
        for source in citation.get("sources") or []:
            title = str(source.get("title") or source.get("source_file") or "").replace("\\", "/")
            if title := PurePosixPath(title).name:
                page = str(source.get("page") or "").strip()
                files.setdefault(title, []).extend([("page", page)] if page else [])
        said = [_file_with_places(title, places, words) for title, places in files.items()]
        if not said and (query := str(citation.get("query") or "").strip()):
            said = [words["asked"].format(query=html.escape(query))]
        return head + (words["colon"] + words["between"].join(said) if said else "")

    def _format_paper_search_apa(self, citation: dict[str, Any]) -> str | None:
        """Render each paper in a paper_search citation as a separate APA-style
        entry, joined by ``<br>``.

        APA pattern used: ``Authors (Year). *Title*. arXiv. <url>``. Fields
        that are missing are skipped without leaving stray punctuation.
        """
        papers: list[dict[str, Any]] = list(citation.get("papers") or [])
        if not papers:
            # Fallback for citations that only carry top-level fields.
            fallback = {
                "title": citation.get("title", ""),
                "authors": citation.get("authors", ""),
                "year": citation.get("year", ""),
                "url": citation.get("url", ""),
                "arxiv_id": citation.get("arxiv_id", ""),
            }
            if any(fallback.values()):
                papers = [fallback]
        entries: list[str] = []
        for paper in papers:
            entry = self._format_one_apa(paper)
            if entry:
                entries.append(entry)
        if not entries:
            return None
        return "<br>".join(entries)

    @staticmethod
    def _format_one_apa(paper: dict[str, Any]) -> str | None:
        authors_raw = paper.get("authors") or paper.get("authors_list") or ""
        if isinstance(authors_raw, list):
            authors = ", ".join(str(a) for a in authors_raw[:3] if a)
            if len(authors_raw) > 3:
                authors += " et al."
        else:
            authors = str(authors_raw).strip()
        year = str(paper.get("year") or "").strip()
        title = str(paper.get("title") or "").strip()
        url = str(paper.get("url") or "").strip()
        arxiv_id = str(paper.get("arxiv_id") or "").strip()
        if not (title or authors):
            return None
        if not url and arxiv_id:
            url = f"https://arxiv.org/abs/{arxiv_id}"

        pieces: list[str] = []
        if authors:
            pieces.append(html.escape(authors))
        if year:
            pieces.append(f"({html.escape(year)}).")
        elif pieces:
            pieces[-1] = pieces[-1] + "."
        if title:
            pieces.append(f"<em>{html.escape(title)}</em>.")
        pieces.append("arXiv.")
        if url:
            safe_url = html.escape(url, quote=True)
            pieces.append(f'<a href="{safe_url}">{html.escape(url)}</a>')
        return " ".join(pieces)

    # ========== Reference Number Mapping Methods ==========

    def _get_citation_dedup_key(self, citation: dict, paper: dict = None) -> str:
        """
        Generate unique key for citation deduplication

        Deduplication is ONLY applied to paper_search citations where the same paper
        (title + first author) is cited multiple times. All other citation types
        get unique ref_numbers based on their citation_id.

        Args:
            citation: The citation dict
            paper: Optional paper dict for paper_search citations

        Returns:
            Unique string key for deduplication
        """
        tool_type = citation.get("tool_type", "").lower()
        citation_id = citation.get("citation_id", "")

        if tool_type == "paper_search" and paper:
            # For papers: use title + first author (normalized) - allow dedup for same paper
            title = paper.get("title", "").lower().strip()
            authors = paper.get("authors", "").lower().strip()
            # Extract first author if multiple
            first_author = authors.split(",")[0].strip() if authors else ""
            if title:  # Only dedup if we have a title
                return f"paper:{title}|{first_author}"
            # No title? Use citation_id to ensure unique
            return f"unique:{citation_id}"
        elif tool_type == "paper_search":
            # Fallback for paper_search without paper dict
            title = citation.get("title", "").lower().strip()
            authors = citation.get("authors", "").lower().strip()
            first_author = authors.split(",")[0].strip() if authors else ""
            if title:  # Only dedup if we have a title
                return f"paper:{title}|{first_author}"
            return f"unique:{citation_id}"
        else:
            # For RAG/web_search/etc: each citation gets unique ref_number
            # Use citation_id to ensure each citation is unique
            return f"unique:{citation_id}"

    def _extract_citation_sort_key(self, citation_id: str) -> tuple:
        """
        Extract numeric sort key from citation ID for ordering

        Args:
            citation_id: Citation ID (e.g., "PLAN-01", "CIT-1-02")

        Returns:
            Tuple for sorting (stage, block_num, seq_num)
        """
        try:
            if citation_id.startswith("PLAN-"):
                # PLAN-XX format: put at the beginning
                num = int(citation_id.replace("PLAN-", ""))
                return (0, 0, num)
            # CIT-X-XX format
            parts = citation_id.replace("CIT-", "").split("-")
            if len(parts) == 2:
                return (1, int(parts[0]), int(parts[1]))
        except (ValueError, IndexError):
            pass
        return (999, 999, 999)

    def build_ref_number_map(self) -> dict[str, int]:
        """
        Build citation_id to reference number mapping with deduplication.
        This is the single source of truth for ref_number assignment.

        Returns:
            Dictionary mapping citation_id to reference number (1-based)
        """
        if not self._citations:
            self._ref_number_map = {}
            return self._ref_number_map

        # Sort all citation IDs by their numeric parts
        sorted_citation_ids = sorted(self._citations.keys(), key=self._extract_citation_sort_key)

        # Track seen dedup keys and their assigned ref_numbers
        seen_keys: dict[str, int] = {}
        ref_idx = 0
        ref_map: dict[str, int] = {}

        for citation_id in sorted_citation_ids:
            citation = self._citations.get(citation_id)
            if not citation:
                continue

            tool_type = citation.get("tool_type", "").lower()

            if tool_type == "paper_search":
                # paper_search may have multiple papers - each paper gets a separate ref_number
                papers = citation.get("papers", [])
                if papers:
                    for paper_idx, paper in enumerate(papers):
                        # Check for duplicate using dedup key
                        dedup_key = self._get_citation_dedup_key(citation, paper)

                        if dedup_key in seen_keys:
                            # Map to existing ref_number
                            existing_ref = seen_keys[dedup_key]
                            if paper_idx == 0:
                                ref_map[citation_id] = existing_ref
                            ref_map[f"{citation_id}-{paper_idx + 1}"] = existing_ref
                        else:
                            # New unique citation
                            ref_idx += 1
                            seen_keys[dedup_key] = ref_idx
                            if paper_idx == 0:
                                ref_map[citation_id] = ref_idx
                            ref_map[f"{citation_id}-{paper_idx + 1}"] = ref_idx
                else:
                    # Paper search without papers array
                    dedup_key = self._get_citation_dedup_key(citation)
                    if dedup_key in seen_keys:
                        ref_map[citation_id] = seen_keys[dedup_key]
                    else:
                        ref_idx += 1
                        seen_keys[dedup_key] = ref_idx
                        ref_map[citation_id] = ref_idx
            else:
                # Non-paper citations
                dedup_key = self._get_citation_dedup_key(citation)
                if dedup_key in seen_keys:
                    ref_map[citation_id] = seen_keys[dedup_key]
                else:
                    ref_idx += 1
                    seen_keys[dedup_key] = ref_idx
                    ref_map[citation_id] = ref_idx

        self._ref_number_map = ref_map
        return ref_map

    def get_ref_number(self, citation_id: str) -> int:
        """
        Get the reference number for a citation ID.
        If the map hasn't been built yet, build it first.

        Args:
            citation_id: Citation ID

        Returns:
            Reference number (1-based), or 0 if not found
        """
        if not self._ref_number_map:
            self.build_ref_number_map()
        return self._ref_number_map.get(citation_id, 0)

    def get_ref_number_map(self) -> dict[str, int]:
        """
        Get the full reference number map.
        If the map hasn't been built yet, build it first.

        Returns:
            Dictionary mapping citation_id to reference number
        """
        if not self._ref_number_map:
            self.build_ref_number_map()
        return self._ref_number_map.copy()

    # ========== Async thread-safe methods for parallel mode ==========

    async def cite_place_async(self, reading: Reading) -> str:
        """The ID of one place in a document, the same for every sub-topic that reads it."""
        document = {
            "id": reading.document,
            "name": reading.name,
            "place": list(reading.place),
        }
        async with self._lock:
            for citation_id, citation in self._citations.items():
                if citation.get("document") == document:
                    return citation_id
            citation_id = self.generate_research_citation_id(DOCUMENTS_BLOCK)
            self._citations[citation_id] = {
                "citation_id": citation_id,
                "tool_type": DOCUMENT,
                "document": document,
                "timestamp": datetime.now().isoformat(),
            }
            self._save_citations()
            return citation_id

    async def generate_plan_citation_id_async(self) -> str:
        """
        Thread-safe async version of generate_plan_citation_id for parallel mode

        Returns:
            Citation ID in PLAN-XX format
        """
        async with self._lock:
            return self.generate_plan_citation_id()

    async def generate_research_citation_id_async(self, block_id: str) -> str:
        """
        Thread-safe async version of generate_research_citation_id for parallel mode

        Args:
            block_id: Block ID (e.g., "block_3")

        Returns:
            Citation ID in CIT-X-XX format
        """
        async with self._lock:
            return self.generate_research_citation_id(block_id)

    async def get_next_citation_id_async(self, stage: str = "research", block_id: str = "") -> str:
        """
        Thread-safe async version of get_next_citation_id for parallel mode

        Args:
            stage: "planning" or "research"
            block_id: Block ID (required for research stage)

        Returns:
            Next available citation ID
        """
        async with self._lock:
            return self.get_next_citation_id(stage, block_id)

    async def add_citation_async(
        self,
        citation_id: str,
        tool_type: str,
        tool_trace: Any,
        raw_answer: str,
        tool_metadata: dict[str, Any] | None = None,
    ) -> bool:
        """Thread-safe async version of :meth:`add_citation`."""
        async with self._lock:
            return self.add_citation(citation_id, tool_type, tool_trace, raw_answer, tool_metadata)


__all__ = ["DOCUMENT", "DOCUMENTS_BLOCK", "CitationManager"]
