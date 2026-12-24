"""A knowledge base keeps working when a file or the embedding service does not.

The real pipeline indexes and searches; only the embedding service is scripted.
"""
import asyncio
import importlib
import json
import logging
from pathlib import Path
import re

import httpx
import pytest

from deeptutor.knowledge import failures
from deeptutor.knowledge.manager import KnowledgeBaseManager
from deeptutor.knowledge.manifest import build_manifest, render_manifest_note
from deeptutor.knowledge.naming import validate_knowledge_base_name
from deeptutor.knowledge.progress_tracker import ProgressStage, ProgressTracker
from deeptutor.knowledge.unread_files import (
    REASONS,
    describe_unread,
    move_record,
    record_not_added,
    record_run,
    unread_files,
)
from deeptutor.services.embedding import failures as embedding_failures
from deeptutor.services.embedding.adapters.base import EmbeddingProviderError
from deeptutor.services.embedding.failures import explain_embedding_failure, passing_fault
from deeptutor.services.embedding.limits import rate_limit_wait, tell_embedding_waits

WEB = Path(__file__).resolve().parents[1] / "upstream/DeepTutor/web"


def refused(status, body=""):
    return EmbeddingProviderError(
        f"HTTP {status}", status=status, body=body, model="m", url="u", provider="p"
    )


# --- searching by words -----------------------------------------------------

PASSAGES = [
    "米氏常数 Km 是酶促反应速度达到最大反应速度一半时的底物浓度。",
    "糖酵解是葡萄糖分解为丙酮酸的过程，发生在细胞质中。",
    "细胞膜由磷脂双分子层构成。",
    "The Michaelis constant is the substrate concentration at half Vmax.",
]


@pytest.fixture
def index():
    schema = pytest.importorskip("llama_index.core.schema")
    pytest.importorskip("llama_index.retrievers.bm25")
    from llama_index.core.storage.docstore import SimpleDocumentStore

    class Index:
        docstore = SimpleDocumentStore()

    Index.docstore.add_documents([schema.TextNode(text=text) for text in PASSAGES])
    return Index()


@pytest.mark.parametrize(
    "question, expected",
    [
        ("什么是米氏常数", [0]),
        ("糖酵解发生在哪里", [1]),
        ("michaelis constant", [3]),
        ("完全无关的询问语句", []),
    ],
)
def test_word_search_understands_chinese_and_leaves_out_what_does_not_match(
    index, tmp_path, question, expected
):
    from deeptutor.services.rag.pipelines.llamaindex.retrievers import retrieve_by_words

    for _ in ("built now", "read from disk"):
        found = retrieve_by_words(index, tmp_path, question)
        assert [PASSAGES.index(item.node.text) for item in found] == expected


def test_an_index_with_the_old_word_rule_is_not_used(index, tmp_path):
    from deeptutor.services.rag.pipelines.llamaindex.retrievers import retrieve_by_words

    old = tmp_path / "bm25_retriever"
    old.mkdir()
    (old / "retriever.json").write_text("{}", encoding="utf-8")
    assert retrieve_by_words(index, tmp_path, "米氏常数")


# --- the embedding service --------------------------------------------------

# Alibaba Cloud's limit per minute has the sentence of OpenAI's empty account.
PER_MINUTE = (
    "You exceeded your current quota, please check your plan and billing details. "
    "For details, see: https://help.aliyun.com/zh/model-studio/error-code#token-limit"
)

@pytest.mark.parametrize(
    "error, code",
    [
        (refused(401), "embedding_key_rejected"),
        (refused(403), "embedding_key_rejected"),
        (refused(403, "Your request was blocked."), "embedding_access_blocked"),
        (refused(400, "User location is not supported for the API use."), "embedding_access_blocked"),
        (refused(429), "embedding_rate_limited"),
        (refused(429, "You exceeded your current quota"), "embedding_quota"),
        (refused(402), "embedding_quota"),
        # SiliconFlow and Alibaba Cloud say it with the status of a wrong key or a wrong model.
        (refused(403, "Sorry, your account balance is insufficient"), "embedding_quota"),
        (refused(400, "Arrearage: please make sure your account is in good standing"), "embedding_quota"),
        (refused(429, PER_MINUTE), "embedding_rate_limited"),
        (refused(404), "embedding_model_unavailable"),
        (refused(400, "maximum context length is 512 tokens"), "embedding_input_too_long"),
        (refused(503), "embedding_unreachable"),
        (httpx.ConnectError("no route"), "embedding_unreachable"),
        (ValueError("Embedding API key not set. Configure the active profile"), "embedding_not_set"),
        (
            ValueError("The embedding model bound to this knowledge base was deleted."),
            "embedding_not_set",
        ),
    ],
)
def test_every_refusal_has_one_plain_sentence(error, code):
    wrapped = RuntimeError("indexing stopped")
    wrapped.__cause__ = error
    failure = explain_embedding_failure(wrapped)
    assert failure.code == code
    assert "http" not in failure.message.lower()


def test_an_unrelated_error_is_not_blamed_on_the_embedding_service():
    assert explain_embedding_failure(ValueError("bad table of contents")) is None


def test_only_passing_faults_are_repeated():
    assert passing_fault(refused(500)) and passing_fault(refused(429))
    assert passing_fault(httpx.ReadTimeout("slow"))
    assert passing_fault(refused(401)) is None
    assert passing_fault(refused(429, "insufficient_quota")) is None
    assert passing_fault(refused(429, PER_MINUTE))


def test_waiting_follows_the_service_and_never_a_whole_day():
    assert rate_limit_wait(None, 1) == 10 and rate_limit_wait(None, 3) == 60
    assert rate_limit_wait(45, 1) == 45
    assert rate_limit_wait(86400, 1) is None
    # Somebody waits for the answer to a question.
    assert rate_limit_wait(None, 1, interactive=True) <= 8
    assert rate_limit_wait(45, 1, interactive=True) is None


@pytest.fixture
def client(monkeypatch):
    from deeptutor.services.embedding import client as module
    from deeptutor.services.embedding.adapters.openai_compatible import (
        OpenAICompatibleEmbeddingAdapter,
    )
    from deeptutor.services.embedding.config import EmbeddingConfig

    answers, waits = [], []

    def handler(request):
        status, headers = answers.pop(0) if answers else (200, {})
        if status != 200:
            return httpx.Response(status, headers=headers, text="refused")
        texts = json.loads(request.content)["input"]
        data = [{"index": i, "embedding": [1.0, 0.0, 0.0]} for i in range(len(texts))]
        return httpx.Response(200, json={"data": data, "model": "m", "usage": {}})

    real_client, real_sleep = httpx.AsyncClient, asyncio.sleep
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )

    async def sleep(seconds):
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    assert module.ADAPTER_BACKENDS["openai_compat"] is OpenAICompatibleEmbeddingAdapter
    config = EmbeddingConfig(
        model="m",
        binding="custom",
        api_key="k",
        base_url="http://embedding.test/v1/embeddings",
        effective_url="http://embedding.test/v1/embeddings",
        dim=3,
        batch_size=8,
    )
    instance = module.EmbeddingClient(config)
    instance.answers, instance.waits = answers, waits
    return instance


def test_one_server_error_does_not_end_the_indexing(client):
    client.answers[:] = [(500, {}), (502, {})]
    assert asyncio.run(client.embed(["甲", "乙"])) == [[1.0, 0.0, 0.0]] * 2


def test_a_limited_service_is_waited_for_and_the_wait_is_announced(client):
    client.answers[:] = [(429, {"Retry-After": "20"})]
    told = []
    with tell_embedding_waits(told.append):
        asyncio.run(client.embed(["甲"]))
    assert told == [20] and 20 in client.waits


def test_a_question_gives_up_quickly(client):
    client.answers[:] = [(429, {"Retry-After": "60"})] * 9
    with pytest.raises(EmbeddingProviderError):
        asyncio.run(client.embed(["问题"], input_type="search_query"))
    assert sum(client.waits) < 10


@pytest.mark.parametrize("kind", ["off", "silent"])
def test_a_question_does_not_wait_for_a_service_that_is_not_there(client, monkeypatch, kind):
    from deeptutor.services.embedding import client as module

    asked = []

    async def send(self, url, **_):
        asked.append(url)
        if kind == "off":
            raise httpx.ConnectError("refused")
        await asyncio.Event().wait()

    monkeypatch.setattr(httpx, "AsyncClient", type("Client", (), {
        "__init__": lambda self, **_: None, "post": send,
        "__aenter__": lambda self: _self(self), "__aexit__": lambda self, *_: _self(None)}))
    monkeypatch.setattr(module, "QUESTION_LIMIT_S", 0.05)
    with pytest.raises((httpx.ConnectError, TimeoutError)) as failed:
        asyncio.run(client.embed(["问题"], input_type="search_query"))
    assert explain_embedding_failure(failed.value).code == "embedding_unreachable"
    assert len(asked) <= 2 and sum(client.waits) <= 1
    if kind == "off":
        # Preparing a whole knowledge base has time: the service may come back.
        asked.clear()
        with pytest.raises(httpx.ConnectError):
            asyncio.run(client.embed(["甲"]))
        assert len(asked) == 6


async def _self(value):
    return value


def test_a_missing_token_table_does_not_stop_the_indexing(monkeypatch):
    from llama_index.core import Settings

    from deeptutor.services.rag.pipelines.llamaindex import embedding_adapter

    def unavailable(*args, **kwargs):
        raise RuntimeError("Tokenizer table is being repaired")

    monkeypatch.setattr("tiktoken.get_encoding", unavailable)
    monkeypatch.setattr("tiktoken.encoding_for_model", unavailable)
    monkeypatch.setattr(Settings, "_tokenizer", None, raising=False)
    embedding_adapter._ensure_token_counter()
    assert len(Settings.tokenizer("酶促反应 enzyme")) >= 5


# --- files that cannot be read ----------------------------------------------


@pytest.fixture
def kb(tmp_path):
    raw = tmp_path / "生化" / "raw"
    (raw / "第一章").mkdir(parents=True)
    for name in ("好.md", "坏.pdf", "空.txt", "第一章/图.xyz"):
        (raw / name).write_text("x", encoding="utf-8")
    return tmp_path / "生化"


OUTCOME = {
    "好.md": {"status": "completed"},
    "坏.pdf": {"status": "failed", "reason": "ParserError"},
    "空.txt": {"status": "failed", "reason": "invalid_output"},
    "第一章/图.xyz": {"status": "excluded", "reason": "unsupported_input"},
}


def test_files_left_out_are_remembered_with_their_reason(kb):
    record_run(kb, OUTCOME, whole=True)
    assert unread_files(kb) == {
        "坏.pdf": "unreadable",
        "空.txt": "no_text",
        "第一章/图.xyz": "unsupported",
    }
    # A later upload says nothing about them and must not make them look indexed.
    record_run(kb, {"新.md": {"status": "completed"}}, whole=False)
    assert "坏.pdf" in unread_files(kb)
    record_run(kb, {"坏.pdf": {"status": "completed"}}, whole=False)
    assert "坏.pdf" not in unread_files(kb)


def test_a_failed_rebuild_does_not_disown_the_files_of_the_old_index(kb):
    record_run(kb, OUTCOME | {"好.md": {"status": "unknown"}}, whole=True, failed=True)
    assert "好.md" not in unread_files(kb) and "坏.pdf" in unread_files(kb)


def test_the_record_follows_moves_and_forgets_deleted_files(kb):
    record_run(kb, OUTCOME, whole=True)
    (kb / "raw/第二章").mkdir()
    (kb / "raw/第一章/图.xyz").rename(kb / "raw/第二章/图.xyz")
    move_record(kb, "第一章", "第二章")
    (kb / "raw/坏.pdf").unlink()
    assert set(unread_files(kb)) == {"空.txt", "第二章/图.xyz"}
    record_not_added(kb, ["好.md"])
    assert unread_files(kb)["好.md"] == "not_added"


def test_the_model_is_told_which_files_no_search_reaches(kb):
    record_run(kb, OUTCOME, whole=True)
    line = describe_unread(unread_files(kb))
    assert "坏.pdf" in line and "Tell the learner" in line
    assert describe_unread({}) == ""
    manifest = build_manifest(name="生化", kb_dir=kb, entry={"status": "ready"})
    assert "坏.pdf" in render_manifest_note([manifest], language="zh")


@pytest.fixture
def upload(tmp_path, monkeypatch):
    """Run the real upload task; ``outcome(file name)`` replaces reading and embedding."""
    import deeptutor.services.config as config

    monkeypatch.setattr(config, "load_config_with_main", lambda *args, **kwargs: {})
    router = importlib.import_module("deeptutor.api.routers.knowledge")
    base = tmp_path / "bases"
    (base / "生化" / "raw").mkdir(parents=True)
    entry = {"path": "生化", "rag_provider": "llamaindex", "status": "ready"}
    (base / "kb_config.json").write_text(
        json.dumps({"knowledge_bases": {"生化": entry}}), encoding="utf-8"
    )
    asked = []

    def run(names, outcome):
        class Service:
            def __init__(self, *args, **kwargs):
                pass

            async def add_documents(self, kb_name, file_paths, **kwargs):
                asked.append(Path(file_paths[0]).name)
                return outcome(asked[-1])

        monkeypatch.setattr("deeptutor.knowledge.add_documents.RAGService", Service)
        paths = []
        for name in names:
            source = tmp_path / name
            source.write_text(name, encoding="utf-8")
            paths.append(str(source))
        asyncio.run(
            router.run_upload_processing_task(
                kb_name="生化",
                base_dir=str(base),
                uploaded_file_paths=paths,
                task_id="t",
                rag_provider="llamaindex",
            )
        )
        stored = json.loads((base / "kb_config.json").read_text(encoding="utf-8"))
        progress = ProgressTracker("生化", base).get_progress()
        return stored["knowledge_bases"]["生化"], progress, asked

    run.kb_dir = base / "生化"
    return run


def test_one_unreadable_file_does_not_fail_the_others(upload):
    entry, progress, _ = upload(["坏.pdf", "好.md"], lambda name: name == "好.md")
    assert entry["status"] == "ready" and progress["stage"] == "completed"
    assert progress["indexed_count"] == 1


def test_a_service_that_is_out_is_not_asked_for_every_file(upload):
    def outcome(name):
        raise refused(401, "invalid key sk-123")

    entry, progress, asked = upload(["一.md", "二.md", "三.md"], outcome)
    assert len(asked) == 1
    assert progress["error_code"] == "embedding_key_rejected"
    assert "sk-123" not in json.dumps([entry, progress])
    assert set(unread_files(upload.kb_dir)) == {"一.md", "二.md", "三.md"}


def test_a_failed_upload_leaves_the_knowledge_base_usable(tmp_path):
    manager = KnowledgeBaseManager(base_dir=str(tmp_path))
    manager.update_kb_status("生化", "ready")
    tracker = ProgressTracker("生化", tmp_path)
    failure = tracker.fail(failures.nothing_readable(), kb_usable=True)
    assert failure.code == "nothing_readable"
    entry = json.loads((tmp_path / "kb_config.json").read_text(encoding="utf-8"))
    assert entry["knowledge_bases"]["生化"]["status"] == "ready"
    assert tracker.get_progress()["message_key"] == failures.NOTHING_READABLE


def test_a_task_still_fails_when_its_progress_cannot_be_written(tmp_path, monkeypatch):
    tracker = ProgressTracker("生化", tmp_path)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tracker, "update", full)
    assert tracker.fail(OSError(28, "No space left on device")).code == "disk_full"


def test_technical_text_never_reaches_the_learner(tmp_path):
    secret = RuntimeError("Traceback at C:\\Users\\me\\kb: 0x80070005 http://127.0.0.1:8011")
    assert str(failures.explain(secret)) == failures.UNKNOWN


def test_the_page_reads_what_is_done_with_the_files_and_no_library_lines(
    upload, caplog, monkeypatch
):
    from deeptutor.api.utils.task_log_stream import get_task_stream_manager
    from deeptutor.knowledge import progress_events

    caplog.set_level(logging.INFO)
    # The server connects the two when it starts.
    monkeypatch.setattr(progress_events, "_emit_task_event", get_task_stream_manager().emit)

    def outcome(name):
        logging.getLogger("faiss.loader").info("ModuleNotFoundError(\"No module named 'x'\")")
        logging.getLogger("deeptutor.services.rag").warning("Adding 1 documents")
        return True

    async def shown():
        return get_task_stream_manager().subscribe("t")[1]

    before = len(asyncio.run(shown()))
    upload(["一.md"], outcome)
    assert "ModuleNotFoundError" in caplog.text
    events = [(item["event"], item["payload"].get("message_key")) for item in asyncio.run(shown())]
    assert events[before:] == [
        ("progress", "Validating {{count}} file(s)..."),
        ("progress", "Staged {{count}} new file(s)"),
        ("progress", "Indexing {{name}}"),
        ("progress", "Indexed {{name}}"),
        ("progress", "Saving metadata..."),
        ("progress", "Successfully processed {{count}} files!"),
        ("complete", None),
    ]


def test_every_progress_line_is_translated():
    package = WEB.parent / "deeptutor"
    keys = set()
    for path in [*package.glob("knowledge/*.py"), package / "api/routers/knowledge.py"]:
        text = path.read_text(encoding="utf-8")
        keys.update(re.findall(r'message_key"?\s*[:=]\s*"([^"]+)"', text))
        keys.update(re.findall(r'\.notice\(\s*"([^"]+)"', text))
    assert len(keys) > 20
    chinese = json.loads((WEB / "locales/zh/app.json").read_text(encoding="utf-8"))
    assert [key for key in sorted(keys) if not re.search("[\u4e00-\u9fff]", chinese.get(key, ""))] == []


# --- names and words of the interface ----------------------------------------


@pytest.mark.parametrize("name", ["con", "NUL.txt", "com1", "生化."])
def test_names_windows_cannot_store_are_refused(name):
    with pytest.raises(ValueError, match="reserved by Windows"):
        validate_knowledge_base_name(name)


@pytest.mark.parametrize("name", ["生化", "console", "com10", "v1.2"])
def test_ordinary_names_stay_allowed(name):
    assert validate_knowledge_base_name(name) == name


def test_every_failure_and_reason_is_translated():
    catalogs = {
        code: json.loads((WEB / f"locales/{code}/app.json").read_text(encoding="utf-8"))
        for code in ("en", "zh")
    }
    helpers = (WEB / "lib/knowledge-helpers.ts").read_text(encoding="utf-8")
    block = helpers.split("UNREAD_REASONS = {")[1].split("} as const")[0]
    reasons = dict(re.findall(r'(\w+):\s*"([^"]+)"', block))
    assert set(reasons) == set(REASONS)
    sentences = [
        *failures.SENTENCES,
        *(item.message for item in embedding_failures.FAILURES),
        *reasons.values(),
        "Added {{count}} files. Not readable and therefore not searchable - {{names}}",
        "The embedding service is limiting requests. Continuing in {{seconds}} seconds.",
        "Knowledge base created (no documents yet).",
    ]
    for sentence in sentences:
        # The catalog splits a key at a colon, so such a sentence stays English.
        assert ":" not in sentence
        assert catalogs["en"][sentence] == sentence
        assert re.search("[\u4e00-\u9fff]", catalogs["zh"][sentence]), sentence
        for value in re.findall(r"{{\w+}}", sentence):
            assert value in catalogs["zh"][sentence]


def test_settings_problems_lead_to_the_settings():
    helpers = (WEB / "lib/knowledge-helpers.ts").read_text(encoding="utf-8")
    listed = helpers.split("embeddingConfigurationCodes = new Set([")[1].split("])")[0]
    for failure in embedding_failures.FAILURES:
        assert (f'"{failure.code}"' in listed) == (not failure.retryable), failure.code


# --- files that were deleted, replaced or moved ------------------------------


@pytest.fixture
def searchable(tmp_path, monkeypatch):
    """A knowledge base with a real index and scripted embeddings."""
    pytest.importorskip("llama_index.retrievers.bm25")
    from llama_index.core.embeddings import MockEmbedding
    from llama_index.core.schema import Document

    from deeptutor.services.rag.index_versioning import (
        EmbeddingSignature,
        drop_superseded_versions,
        resolve_storage_dir_for_read,
        resolve_storage_dir_for_rebuild,
        write_version_meta,
    )
    from deeptutor.services.rag.pipelines.llamaindex import (
        embedding_adapter,
        source_changes,
        storage,
        vector_store,
    )

    embedding = MockEmbedding(embed_dim=4)
    from llama_index.core import Settings

    monkeypatch.setattr(Settings, "_embed_model", embedding, raising=False)
    for module in (embedding_adapter, vector_store):
        monkeypatch.setattr(module, "current_embedding", lambda: embedding, raising=False)
    signature = EmbeddingSignature("custom", "m", 4, "http://embedding.test", "")
    kb_dir = tmp_path / "生化"
    (kb_dir / "raw").mkdir(parents=True)

    class KnowledgeBase:
        path = kb_dir

        def add(self, name, text):
            (kb_dir / "raw" / name).write_text(text, encoding="utf-8")
            path = str(kb_dir / "raw" / name)
            document = Document(text=text, metadata={"file_name": name, "file_path": path})
            before = resolve_storage_dir_for_read(kb_dir, signature)
            target = resolve_storage_dir_for_rebuild(kb_dir, signature, publication_guard=True)
            if before is None:
                storage.create_index([document], target)
            else:
                storage.insert_documents(before, target, [document])
            write_version_meta(kb_dir, signature, storage_dir=target)
            source_changes.withdraw_replaced(kb_dir, [document])
            drop_superseded_versions(kb_dir, target)

        def ask(self, question, find=storage.retrieve_nodes):
            changes = source_changes.load(kb_dir)
            nodes = find(
                resolve_storage_dir_for_read(kb_dir, signature),
                question,
                gone=source_changes.gone(changes),
            )
            return {
                node.node.text: source_changes.current_path(node.node, changes, kb_dir)
                for node in nodes
            }

        def by_words(self, question):
            return self.ask(question, storage.retrieve_by_words)

    return KnowledgeBase()


OLD, NEW = "糖酵解发生在细胞质中。", "糖酵解的限速酶是磷酸果糖激酶。"


def test_a_deleted_file_is_not_quoted_any_more(searchable):
    from deeptutor.knowledge.add_documents import remove_raw_document

    searchable.add("糖.md", OLD)
    searchable.add("酶.md", PASSAGES[0])
    assert OLD in searchable.ask("糖酵解")
    remove_raw_document(searchable.path, searchable.path / "raw/糖.md")
    assert set(searchable.ask("糖酵解")) == {PASSAGES[0]}
    assert searchable.by_words("糖酵解") == {}
    # The same file again has equal passages; the new ones must be found.
    searchable.add("糖.md", OLD)
    assert OLD in searchable.ask("糖酵解") and OLD in searchable.by_words("糖酵解")


def test_a_replaced_file_answers_with_its_new_text_only(searchable):
    searchable.add("糖.md", OLD)
    searchable.add("糖.md", NEW)
    assert set(searchable.ask("糖酵解")) == {NEW}


def test_citations_follow_a_moved_file(searchable):
    from deeptutor.services.rag.pipelines.llamaindex.source_changes import relocate, withdraw

    searchable.add("糖.md", OLD)
    (searchable.path / "raw/代谢").mkdir()
    moved = (searchable.path / "raw/糖.md").rename(searchable.path / "raw/代谢/糖.md")
    relocate(searchable.path, "糖.md", "代谢/糖.md")
    assert Path(searchable.ask("糖酵解")[OLD]) == moved
    # Another file may take the old place without touching the moved one.
    searchable.add("糖.md", NEW)
    assert set(searchable.ask("糖酵解")) == {OLD, NEW}
    withdraw(searchable.path, "代谢")
    assert set(searchable.ask("糖酵解")) == {NEW}


def test_added_files_do_not_pile_up_copies_of_the_index(searchable):
    for number in range(5):
        searchable.add(f"{number}.md", f"第{number}章讲的是糖酵解。")
    versions = sorted(path.name for path in searchable.path.glob("version-*"))
    assert versions == ["version-4", "version-5"]
    assert len(searchable.ask("糖酵解")) == 5


def test_the_content_of_a_new_knowledge_base_is_not_added_twice(tmp_path):
    from deeptutor.knowledge.add_documents import move_indexed_hashes, record_indexed_hashes

    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "糖.md").write_text(OLD, encoding="utf-8")
    record_indexed_hashes(tmp_path, [str(raw / "糖.md")])
    move_indexed_hashes(tmp_path, "糖.md", "代谢/糖.md")
    stored = json.loads((tmp_path / "metadata.json").read_text(encoding="utf-8"))
    assert list(stored["file_hashes"]) == ["代谢/糖.md"]


def test_a_deleted_knowledge_base_is_an_answer_and_not_an_error(monkeypatch):
    from fastapi import HTTPException

    from deeptutor.multi_user import knowledge_access
    from deeptutor.tools.builtin import RAGTool

    def missing(name):
        raise HTTPException(status_code=404, detail="not found")

    monkeypatch.setattr(knowledge_access, "resolve_for_rag", missing)
    result = asyncio.run(RAGTool().execute(query="米氏常数", kb_name="生化"))
    assert result.success is False
    assert "生化" in result.content and "404" not in result.content


def test_a_failed_search_never_becomes_source_material(monkeypatch):
    from deeptutor.book.agents.source_explorer import SourceExplorer
    from deeptutor.learning import topic_generation
    from deeptutor.learning.models import TopicSource, TopicSourceKind
    from deeptutor.tools import rag_tool

    async def failed(query, kb_name, **kwargs):
        return {
            "answer": "The knowledge base could not be searched.",
            "error_type": "retrieval_failed",
        }

    monkeypatch.setattr(rag_tool, "rag_search", failed)
    with pytest.raises(rag_tool.KnowledgeBaseUnavailable, match="could not be searched"):
        asyncio.run(rag_tool.retrieve_material("糖酵解", "生化"))

    explorer = object.__new__(SourceExplorer)
    explorer.chunks_per_query, explorer.skipped_knowledge_bases = 4, []
    explorer.failed_knowledge_bases = {}
    monkeypatch.setattr(explorer, "partition_knowledge_bases", lambda names: (names, []))
    assert asyncio.run(explorer._retrieve_kb_chunks(["糖酵解"], ["生化"])) == []
    assert "生化" in explorer.failed_knowledge_bases

    async def inventory(name):
        return (["糖.md"], 1, False)

    monkeypatch.setattr(topic_generation, "_knowledge_base_inventory", inventory)
    monkeypatch.setattr(topic_generation, "_inventory_metadata", lambda value: {})
    source = TopicSource(id="s", kind=TopicSourceKind.KNOWLEDGE_BASE, source_id="生化", label="生化")
    grounded = asyncio.run(topic_generation._ground_knowledge_base_source(source, query="糖酵解"))
    assert grounded.available and not grounded.excerpt


def test_the_list_of_users_of_a_model_names_only_the_learners_own_workspaces(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    import deeptutor.services.config as config
    from deeptutor.services.rag import embedding_binding

    monkeypatch.setattr(config, "load_config_with_main", lambda *args, **kwargs: {})
    knowledge = importlib.import_module("deeptutor.api.routers.knowledge")
    place = {"folder": "account"}

    @contextmanager
    def inside(workspace_id):
        place["folder"] = workspace_id
        yield

    folder = lambda: SimpleNamespace(get_knowledge_bases_root=lambda: tmp_path / place["folder"])
    monkeypatch.setattr(knowledge, "_current_kb_base_dir", lambda: tmp_path / "account")
    monkeypatch.setattr("deeptutor.multi_user.paths.get_account_path_service", folder)
    monkeypatch.setattr("deeptutor.services.path_service.get_path_service", folder)
    monkeypatch.setattr("deeptutor.services.workspace.context.workspace_context", inside)
    monkeypatch.setattr(
        "deeptutor.services.workspace.get_content_workspace_service",
        lambda: SimpleNamespace(
            list_workspaces=lambda: [
                {"workspace_id": "ws_g", "kind": "general", "status": "ready", "display_name": "General workspace"},
                {"workspace_id": "ws_1", "kind": "workspace", "status": "ready", "display_name": "生化"},
            ]
        ),
    )
    monkeypatch.setattr(embedding_binding, "load_catalog", dict)
    monkeypatch.setattr(embedding_binding, "migrate_binding", lambda *_: None)
    monkeypatch.setattr(embedding_binding, "uses_bound_embedding", lambda _: True)
    for name in ("ws_g", "ws_1"):
        (tmp_path / name).mkdir()
        entry = {"embedding_selection": {"profile_id": "p", "model_id": "m"}}
        (tmp_path / name / "kb_config.json").write_text(
            json.dumps({"knowledge_bases": {f"库 {name}": entry}}), encoding="utf-8"
        )

    usage = asyncio.run(knowledge.get_embedding_usage())["knowledge_bases"]
    assert [(row["name"], row["workspace_name"]) for row in usage] == [("库 ws_g", ""), ("库 ws_1", "生化")]


# --- what the page of the running state says --------------------------------


@pytest.mark.parametrize("size, detail", [(0, "m-small"), (1536, "m-small · 1536d"), (None, "")])
def test_a_working_base_is_not_reported_as_incomplete(monkeypatch, size, detail):
    """The size of the embedding model is optional, so an unset one is no fault."""
    from types import SimpleNamespace

    from deeptutor.services import embedding
    from deeptutor.services.config.readiness import knowledge_base_rows
    from deeptutor.services.rag.preflight import engine_preflight

    def config():
        if size is None:
            raise ValueError("Embedding model not set.")
        return SimpleNamespace(model="m-small", dim=size)

    monkeypatch.setattr(embedding, "get_embedding_config", config)
    report = engine_preflight("llamaindex")
    check = next(row for row in report["checks"] if row["key"] == "embedding")
    assert report["ok"] is (size is not None)
    assert check["detail"] == detail or size is None
    [row] = knowledge_base_rows(
        [{"label": "讲义库", "status": "ready", "prerequisites_ready": report["ok"]}]
    )
    assert row["detail_code"] == (
        "rag_prerequisite_missing" if size is None else "knowledge_base_ready"
    )
