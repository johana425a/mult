"""
File Type Router
================

Centralized file type classification and routing for the RAG pipeline.
Determines the appropriate processing method for each document type.
"""

import asyncio
from dataclasses import dataclass
from enum import Enum
import logging
from pathlib import Path
from typing import List

from deeptutor.utils.document_validator import DocumentValidator
from deeptutor.utils.text_encoding import decode_text

logger = logging.getLogger(__name__)


class DocumentType(Enum):
    """Document type classification."""

    PDF = "pdf"
    TEXT = "text"
    MARKDOWN = "markdown"
    DOCX = "docx"
    SPREADSHEET = "spreadsheet"
    PRESENTATION = "presentation"
    EPUB = "epub"
    IMAGE = "image"
    DOCUMENT = "document"
    UNKNOWN = "unknown"


@dataclass
class FileClassification:
    """Result of file classification."""

    parser_files: List[str]
    text_files: List[str]
    image_files: List[str]
    unsupported: List[str]


class FileTypeRouter:
    """File type router for the RAG pipeline.

    Classifies files before processing to route them to appropriate handlers:
    - PDF / Office / EPUB files -> parser-based text extraction
    - Text files -> Direct read (fast, simple)
    - Unsupported -> Skip with warning
    """

    PDF_EXTENSIONS = {".pdf"}
    OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx"}
    EPUB_EXTENSIONS = {".epub"}
    PARSER_EXTENSIONS = PDF_EXTENSIONS | OFFICE_EXTENSIONS | EPUB_EXTENSIONS

    TEXT_EXTENSIONS = {
        # Plain text & docs
        ".txt",
        ".text",
        ".log",
        ".md",
        ".markdown",
        ".rst",
        ".asciidoc",
        # Data / config
        ".json",
        ".jsonc",
        ".json5",
        ".yaml",
        ".yml",
        ".toml",
        ".csv",
        ".tsv",
        ".ini",
        ".cfg",
        ".conf",
        ".env",
        ".properties",
        # Typesetting
        ".tex",
        ".latex",
        ".bib",
        # JavaScript / TypeScript family
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".mts",
        ".cts",
        ".jsx",
        ".tsx",
        # Web frameworks
        ".vue",
        ".svelte",
        # Python
        ".py",
        # JVM languages
        ".java",
        ".kt",
        ".kts",
        ".scala",
        ".groovy",
        ".gradle",
        # Systems languages
        ".c",
        ".h",
        ".cpp",
        ".cc",
        ".cxx",
        ".hpp",
        ".hh",
        ".hxx",
        ".cs",
        ".go",
        ".rs",
        ".zig",
        ".nim",
        # Apple platforms
        ".swift",
        ".m",
        ".mm",
        # Scripting
        ".rb",
        ".php",
        ".pl",
        ".pm",
        ".lua",
        ".r",
        ".jl",
        ".dart",
        # Functional
        ".hs",
        ".clj",
        ".cljs",
        ".cljc",
        ".ex",
        ".exs",
        ".erl",
        ".ml",
        ".mli",
        ".fs",
        ".fsx",
        ".lisp",
        ".lsp",
        ".scm",
        ".rkt",
        # Web markup / styles
        ".html",
        ".htm",
        ".xml",
        ".svg",
        ".css",
        ".scss",
        ".sass",
        ".less",
        # Smart contracts
        ".sol",
        # Shells / editors
        ".sh",
        ".bash",
        ".zsh",
        ".fish",
        ".ps1",
        ".vim",
        # Query / IDL
        ".sql",
        ".graphql",
        ".gql",
        ".proto",
        # Build / infra
        ".cmake",
        ".mk",
        ".tf",
        ".hcl",
        ".nginxconf",
        ".dockerfile",
    }

    IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif"}

    # Documents that a person expects to be read. Without an engine for them they
    # still come along from a linked folder, to be named with the reason.
    EXPECTED_EXTENSIONS = frozenset(
        ".doc .docm .dot .dotx .rtf .odt .wpd .pages .ppt .pptm .pps .ppsx .pot .potx .odp .key "
        ".xls .xlsm .xlsb .ods .numbers .mobi .chm .xps .oxps .hwp .hwpx .ipynb".split()
    )

    @classmethod
    def get_document_type(cls, file_path: str) -> DocumentType:
        """Classify a single file by its type."""
        ext = cls.get_extension(file_path)

        if ext in cls.PDF_EXTENSIONS:
            return DocumentType.PDF
        elif ext in cls.TEXT_EXTENSIONS:
            return DocumentType.TEXT
        elif ext == ".docx":
            return DocumentType.DOCX
        elif ext == ".xlsx":
            return DocumentType.SPREADSHEET
        elif ext == ".pptx":
            return DocumentType.PRESENTATION
        elif ext in cls.EPUB_EXTENSIONS:
            return DocumentType.EPUB
        elif ext in cls.IMAGE_EXTENSIONS:
            return DocumentType.IMAGE
        elif ext in cls.get_parser_extensions():
            # Formats added by optional rich parsers, such as OpenDocument,
            # legacy Office, mail, archives, audio/video and scientific data.
            return DocumentType.DOCUMENT
        else:
            if cls._is_text_file(file_path):
                return DocumentType.TEXT
            if cls.active_parser_accepts_any_format():
                return DocumentType.DOCUMENT
            return DocumentType.UNKNOWN

    @classmethod
    def _is_text_file(cls, file_path: str, sample_size: int = 8192) -> bool:
        """Detect if a file is text-based by examining its content."""
        try:
            with open(file_path, "rb") as f:
                chunk = f.read(sample_size)

            return b"\x00" not in chunk and decode_text(chunk) is not None
        except OSError:
            return False

    @classmethod
    def classify_files(cls, file_paths: List[str]) -> FileClassification:
        """Classify a list of files by processing method."""
        parser_files = []
        text_files = []
        image_files = []
        unsupported = []

        for path in file_paths:
            doc_type = cls.get_document_type(path)

            if doc_type in (
                DocumentType.PDF,
                DocumentType.DOCX,
                DocumentType.SPREADSHEET,
                DocumentType.PRESENTATION,
                DocumentType.EPUB,
                DocumentType.DOCUMENT,
            ):
                parser_files.append(path)
            elif doc_type in (DocumentType.TEXT, DocumentType.MARKDOWN):
                text_files.append(path)
            elif doc_type == DocumentType.IMAGE:
                image_files.append(path)
            else:
                unsupported.append(path)

        logger.debug(
            f"Classified {len(file_paths)} files: "
            f"{len(parser_files)} parser, {len(text_files)} text, "
            f"{len(image_files)} image, {len(unsupported)} unsupported"
        )

        return FileClassification(
            parser_files=parser_files,
            text_files=text_files,
            image_files=image_files,
            unsupported=unsupported,
        )

    @classmethod
    def decode_bytes(cls, data: bytes) -> str:
        """The text of a file in whatever encoding it was saved.

        Chat attachments, materials to read and knowledge bases all come here.
        """
        text = decode_text(data)
        return data.decode("latin-1") if text is None else text

    @classmethod
    async def read_text_file(cls, file_path: str) -> str:
        """Read a text file with automatic encoding detection."""
        text = cls.decode_bytes(Path(file_path).read_bytes())
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        if Path(file_path).suffix.lower() == ".bib":
            from deeptutor.utils.bibtex_converter import bibtex_to_markdown

            return bibtex_to_markdown(text, Path(file_path).stem)
        if Path(file_path).suffix.lower() in {".html", ".htm"}:
            from deeptutor.services.web_source.page_files import page_to_read

            return await asyncio.to_thread(page_to_read, text) or text
        return text

    @classmethod
    def needs_parser(cls, file_path: str) -> bool:
        """Quick check if a single file needs parser processing."""
        doc_type = cls.get_document_type(file_path)
        return doc_type in (
            DocumentType.PDF,
            DocumentType.DOCX,
            DocumentType.SPREADSHEET,
            DocumentType.PRESENTATION,
            DocumentType.EPUB,
            DocumentType.IMAGE,
            DocumentType.DOCUMENT,
        )

    @classmethod
    def is_text_readable(cls, file_path: str) -> bool:
        """Check if a file can be read directly as text."""
        doc_type = cls.get_document_type(file_path)
        return doc_type in (DocumentType.TEXT, DocumentType.MARKDOWN)

    @classmethod
    def get_supported_extensions(cls) -> set[str]:
        """The extensions that can be read here, so that an upload may hold them."""
        return cls.get_parser_extensions() | cls.TEXT_EXTENSIONS | cls.IMAGE_EXTENSIONS

    @classmethod
    def get_parser_extensions(cls) -> set[str]:
        """Formats that a parser of this computer reads for a knowledge base.

        The built-in set remains separate because ``document_extractor`` uses
        it for text-only parsing.
        """
        from deeptutor.services.parsing.service import readable_formats

        return cls.PARSER_EXTENSIONS | readable_formats()

    @classmethod
    def get_known_extensions(cls) -> set[str]:
        """Every extension that is a document to some engine, installed here or not.

        A folder is searched for these. What cannot be read here is then named
        in the list of files with the reason, and is not passed over in silence.
        """
        from deeptutor.services.parsing.engines.formats import known_parser_formats

        return cls.get_supported_extensions() | known_parser_formats()

    @classmethod
    def active_parser_accepts_any_format(cls) -> bool:
        """Whether the selected engine delegates format detection at runtime."""
        try:
            from deeptutor.services.parsing.engines.factory import get_parser
            from deeptutor.services.parsing.service import get_parse_service

            service = get_parse_service()
            return not get_parser(service.active_engine()).supported_formats()
        except Exception:
            return False

    @classmethod
    def get_extension(
        cls, file_path: str | Path, extensions: set[str] | frozenset[str] | None = None
    ) -> str:
        """Return the longest recognized suffix, including compound suffixes."""
        name = Path(file_path).name.lower()
        candidates = extensions if extensions is not None else cls.get_known_extensions()
        matches = [
            extension.lower() for extension in candidates if name.endswith(extension.lower())
        ]
        return max(matches, key=len) if matches else Path(file_path).suffix.lower()

    @classmethod
    def collect_supported_files(cls, directory: str | Path, recursive: bool = False) -> list[Path]:
        """The documents of a folder, by extension in any case, without system files."""
        root = Path(directory)
        if not root.exists() or not root.is_dir():
            return []

        any_format = cls.active_parser_accepts_any_format()
        known = cls.get_known_extensions()
        paths = root.rglob("*") if recursive else root.iterdir()
        return sorted(
            (
                path
                for path in paths
                if not DocumentValidator.left_by_a_program(path.relative_to(root).as_posix())
                and (any_format or cls.get_extension(path, known) in known)
                and path.is_file()
            ),
            key=lambda path: str(path).lower(),
        )

    @classmethod
    def collect_linked_files(cls, directory: str | Path) -> list[Path]:
        """What a linked folder brings along: every file of it is copied.

        A course folder also holds recordings, archives and programs, often many
        gigabytes. Nothing here reads them, so they stay where they are.
        """
        if cls.active_parser_accepts_any_format():
            return cls.collect_supported_files(directory, recursive=True)
        wanted = cls.get_supported_extensions() | cls.EXPECTED_EXTENSIONS
        return [
            path
            for path in cls.collect_supported_files(directory, recursive=True)
            if cls.get_extension(path, wanted) in wanted
        ]

    @classmethod
    def get_glob_patterns(cls) -> list[str]:
        """Get glob patterns for file searching."""
        return [f"*{ext}" for ext in sorted(cls.get_supported_extensions())]
