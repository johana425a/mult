"""DeepSteam offline regressions for reopened messages (ADR 0036).

A card, a result or the way a turn ended is the only record a settled message
is rendered from. No amount of tool output may push one out or cut it short.
"""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
MEMORY_TS = ROOT / "upstream/DeepTutor/web/features/chat/trace/memory.ts"
LONG = "米氏常数" * 15_000  # 180 KB in UTF-8, past the 128 KiB preview.


def setUpModule():
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    home = stack.enter_context(tempfile.TemporaryDirectory())
    stack.enter_context(patch.dict(os.environ, {key: home for key in (
        "DEEPTUTOR_HOME", "DEEPTUTOR_WORKSPACE_ROOT", "DEEPSTEAM_STATE_ROOT",
        "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
    )}))
    stack.enter_context(patch.object(sys, "path", [
        str(ROOT / "runtime/deeptutor-packages"), str(ROOT), *sys.path
    ]))
    stack.callback(os.chdir, Path.cwd())
    os.chdir(home)


def event(kind, content="", **metadata):
    return {"type": kind, "source": "chat", "stage": "", "content": content, "metadata": metadata}


def tool(name, content="", **tool_metadata):
    return event("tool_result", content, tool_name=name, call_id=f"call-{name}",
                 tool_metadata=tool_metadata)


def size(events):
    return len(json.dumps(events, ensure_ascii=False).encode("utf-8"))


class PreviewRules(unittest.TestCase):
    def preview(self, events, **limits):
        from deeptutor.services.session.event_preview import compact_trace_preview

        before = json.dumps(events, ensure_ascii=False)
        result = compact_trace_preview(events, **limits)
        self.assertEqual(json.dumps(events, ensure_ascii=False), before, "the stored trace is not edited")
        return result

    def test_every_card_larger_than_the_preview_is_returned_whole(self):
        from deeptutor.services.session import event_preview

        for key in event_preview.CARD_METADATA_KEYS:
            for nested in (True, False):
                with self.subTest(card=key, nested=nested):
                    card = {"prompt": LONG}
                    row = tool("card", **{key: card}) if nested else event("tool_result", **{key: card})
                    rows, _ = self.preview([tool("read", "x" * 9000), row, event("done", status="completed")])
                    shown = rows[1]["metadata"]
                    self.assertEqual((shown["tool_metadata"] if nested else shown)[key], card)
                    self.assertEqual([r["type"] for r in rows], ["tool_result", "tool_result", "done"])

    def test_a_report_still_says_which_outline_it_follows(self):
        """Without a search, nothing else in its events told it from any other answer."""
        confirmed = event("progress", confirmed_outline={"turn_id": "t1", "sub_topics": [{"title": "Km", "overview": ""}]})
        rows, _ = self.preview([event("progress"), confirmed, event("stage_start"), event("result", response="ok"),
                                event("done", status="completed")])
        self.assertEqual([row["type"] for row in rows], ["progress", "result", "done"])
        self.assertEqual(rows[0], confirmed)

    def test_a_large_result_is_returned_whole(self):
        quiz = {"response": LONG, "summary": {"questions": [{"question": "Km?"}] * 40}}
        rows, truncated = self.preview([event("result", **quiz), event("done", status="completed")])
        self.assertEqual(rows[0]["metadata"], quiz)
        self.assertFalse(truncated)

    def test_early_file_reads_leave_cards_results_and_the_ending_alone(self):
        reads = [tool(f"read-{n}", "x" * 200_000) for n in range(30)]
        rows, truncated = self.preview([
            *reads, tool("ask", ask_user={"questions": [{"id": "q", "prompt": "Pick"}]}),
            event("result", response="ok"), event("done", status="completed")])
        self.assertTrue(truncated)
        self.assertEqual([r["type"] for r in rows[-3:]], ["tool_result", "result", "done"])
        # Every step is still listed, and only the newest are shown at length.
        self.assertEqual([r["metadata"]["tool_name"] for r in rows[:30]], [f"read-{n}" for n in range(30)])
        self.assertGreater(len(rows[29]["content"]), 10_000)
        self.assertLess(len(rows[0]["content"]), 300)
        self.assertLessEqual(size(rows[:30]), 128 * 1024 + 200)

    def test_a_long_reading_turn_keeps_what_its_citations_are_linked_by(self):
        quoted = event("progress", reading_evidence={"material_id": "m", "locators": [2]})
        reads = [tool("read_material", "x" * 200_000, material_id="m", locators=[n], rows=[{"text": "x"}])
                 for n in range(1, 31)]
        rows, _ = self.preview([quoted, *reads, event("done", status="completed")])
        self.assertEqual(rows[0], quoted)
        self.assertEqual(rows[1]["metadata"]["tool_metadata"], {"material_id": "m", "locators": [1]})

    def test_one_tool_result_that_cannot_fit_is_shortened_not_dropped(self):
        row = tool("search", "found", provider="local", hits=[{"text": LONG}])
        row["metadata"]["args"] = {"query": "Km", "filters": ["a"]}
        rows, truncated = self.preview([row, event("done", status="completed")])
        self.assertTrue(truncated)
        self.assertEqual(rows[0]["content"], "found")
        self.assertTrue(rows[0]["_truncated"])
        self.assertEqual(rows[0]["metadata"], {
            "tool_name": "search", "call_id": "call-search",
            "tool_metadata": {"provider": "local"}, "args": {"query": "Km"}})

    def test_a_clipped_row_says_the_full_trace_holds_more(self):
        _, truncated = self.preview([tool("read", "x" * 20_000), event("done")])
        self.assertTrue(truncated)

    def test_a_recovered_error_never_displaces_the_ending(self):
        errors = [event("error", f"attempt {n}") for n in range(8)]
        rows, _ = self.preview([event("done", status="completed"), *errors], max_events=3)
        self.assertEqual([r["type"] for r in rows], ["done", "error", "error"])
        self.assertEqual(rows[-1]["content"], "attempt 7")

    def test_the_safety_limit_reduces_the_row_but_keeps_its_card(self):
        card = {"questions": [{"id": "q", "prompt": LONG}]}
        rows, truncated = self.preview([
            event("tool_result", ask_user_tool_call_id="c", tool_metadata={"ask_user": card, "raw": LONG}),
            event("result", response=LONG, metadata={"cost_summary": {"total_tokens": 9, "note": LONG}}),
            event("done", status="failed", error_code="timeout"),
        ], max_essential_bytes=1000)
        self.assertTrue(truncated)
        self.assertEqual(rows[0]["metadata"]["tool_metadata"], {"ask_user": card})
        self.assertEqual(rows[1]["metadata"], {"metadata": {"cost_summary": {"total_tokens": 9}}})
        self.assertEqual(rows[2]["metadata"], {"status": "failed", "error_code": "timeout"})

    def test_previewing_a_preview_changes_nothing(self):
        first, _ = self.preview([tool(f"read-{n}", "x" * 200_000) for n in range(20)] + [event("done")])
        again, truncated = self.preview(first)
        self.assertEqual(again, first)
        self.assertFalse(truncated)

    def test_an_empty_file_list_is_not_a_card(self):
        rows = [tool(f"run-{n}", artifacts=[], workspace_items=[]) for n in range(3)]
        kept, _ = self.preview([tool("quiz", artifacts=[{"url": "/f"}]), *rows], max_events=2)
        self.assertEqual([r["metadata"]["tool_name"] for r in kept], ["quiz", "run-2"])

    def test_malformed_stored_events_do_not_break_a_conversation(self):
        rows, truncated = self.preview([None, "x", {"type": "done", "metadata": None}, {"type": None},
                                        {"type": "tool_result", "content": None, "metadata": []}])
        self.assertEqual([r["type"] for r in rows], ["done", "tool_result"])
        self.assertTrue(truncated)

    def test_the_page_names_the_same_cards(self):
        from deeptutor.services.session import event_preview

        source = MEMORY_TS.read_text(encoding="utf-8")
        block = source.split("const CARD_METADATA_KEYS = [", 1)[1].split("]", 1)[0]
        self.assertEqual(
            [line.strip(' ",') for line in block.strip().splitlines()],
            [*event_preview.CARD_METADATA_KEYS, *event_preview.CARD_LIST_METADATA_KEYS])


class StoredConversations(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = SQLiteSessionStore(Path(folder.name) / "chat.db")
        self.session = (await self.store.create_session("t"))["id"]

    async def turn_with(self, events):
        turn = await self.store.create_turn(self.session, "chat")
        await self.store.append_turn_events(turn["id"], [{**item, "seq": n} for n, item in enumerate(events, 1)])
        message = await self.store.add_message(self.session, "assistant", "answer", events=[])
        await self.store.link_turn_message(turn["id"], message)
        return message

    async def reopened(self, message):
        rows = await self.store.get_messages(self.session)
        return next(row for row in rows if row["id"] == message)

    async def whole_trace(self, message, limit):
        events, after = [], 0
        while True:
            page = await self.store.get_message_trace(self.session, message, after, limit)
            events += page["events"]
            if page["complete"]:
                return events, page
            self.assertGreater(page["next_seq"], after)
            after = page["next_seq"]

    async def test_cards_posed_before_hundreds_of_tool_rows_survive_a_reload(self):
        from deeptutor.services.session import event_preview

        cards = [tool(key, **{key: {"prompt": key}}) for key in event_preview.CARD_METADATA_KEYS]
        cards += [tool(key, **{key: [{"url": "/f"}]}) for key in event_preview.CARD_LIST_METADATA_KEYS]
        noise = [tool(f"read-{n}", "x" * 5000, artifacts=[]) for n in range(400)]
        message = await self.turn_with([*cards, *noise, event("result", response="ok"), event("done")])
        shown = await self.reopened(message)
        names = [row["metadata"].get("tool_name") for row in shown["events"]]
        self.assertEqual(names[:len(cards)], [card["metadata"]["tool_name"] for card in cards])
        self.assertEqual([row["type"] for row in shown["events"][-2:]], ["result", "done"])
        self.assertLessEqual(len(shown["events"]), 200)
        self.assertTrue(shown["trace"]["truncated"])
        events, page = await self.whole_trace(message, 150)
        self.assertEqual(len(events), len(cards) + 402)
        self.assertEqual(page["total"], len(events))

    async def test_a_long_turn_still_says_how_many_tools_it_called(self):
        steps = [row for n in range(350) for row in (event("tool_call", tool_name=f"t{n}"), tool(f"t{n}", "ok"))]
        old = await self.store.add_message(self.session, "assistant", "answer", events=[*steps, event("done")])
        for message in (await self.turn_with([*steps, event("done")]), old):
            shown = await self.reopened(message)
            self.assertLess(sum(row["type"] == "tool_call" for row in shown["events"]), 200)
            self.assertEqual(shown["trace"]["tool_calls"], 350)

    async def test_the_title_written_after_an_answer_does_not_lengthen_it(self):
        turn = [{**event("session"), "timestamp": 100.0}, {**event("content", "answer"), "timestamp": 103.0},
                {**event("done"), "timestamp": 104.0}, {**event("session_meta", title="Membranes"), "timestamp": 150.0}]
        trace = (await self.reopened(await self.turn_with(turn)))["trace"]
        self.assertEqual((trace["started_at"], trace["ended_at"], trace["total"]), (100.0, 104.0, 4))

    async def test_nor_does_it_with_pocketbase(self):
        from deeptutor.services.session.pocketbase_store import PocketBaseSessionStore

        rows = [SimpleNamespace(type=kind, seq=seq, event_timestamp=stamp) for seq, (kind, stamp) in enumerate(
            [("session", 100.0), ("content", 103.0), ("done", 104.0), ("session_meta", 150.0)], 1)]

        def get_list(_page, count, query_params):
            newest_first = query_params["sort"] == "-seq"
            return SimpleNamespace(items=sorted(rows, key=lambda row: row.seq, reverse=newest_first)[:count], total_items=4)

        base = SimpleNamespace(collection=lambda _name: SimpleNamespace(get_list=get_list))
        _, trace = PocketBaseSessionStore._trace_preview(
            PocketBaseSessionStore.__new__(PocketBaseSessionStore), base, session_id="s", turn_id="turn1")
        self.assertEqual((trace["started_at"], trace["ended_at"], trace["total"]), (100.0, 104.0, 4))

    async def test_a_message_older_than_turns_opens_its_whole_trace(self):
        events = [event("thinking", "plan"), *(tool(f"read-{n}", "x" * 40_000) for n in range(12)), event("done")]
        message = await self.store.add_message(self.session, "assistant", "answer", events=events)
        shown = await self.reopened(message)
        self.assertIsNone(shown["trace"]["turn_id"])
        self.assertEqual(shown["trace"]["total"], 14)
        self.assertTrue(shown["trace"]["truncated"])
        loaded, page = await self.whole_trace(message, 5)
        self.assertEqual(loaded, events)
        self.assertEqual((page["total"], page["last_seq"], page["next_seq"]), (14, 14, None))

    async def test_a_message_without_any_trace_is_complete_and_empty(self):
        message = await self.store.add_message(self.session, "assistant", "answer")
        page = await self.store.get_message_trace(self.session, message)
        self.assertEqual((page["events"], page["total"], page["complete"]), ([], 0, True))


if __name__ == "__main__":
    unittest.main()
