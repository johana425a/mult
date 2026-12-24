"""The reading toolbar understands a model's reply instead of refusing it (ADR 0042)."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import reading_extensions
from deeptutor.reading.extensions import ReadingContext, ReadingExtensionRegistry
from deeptutor.reading.page_words import spoken_language, spoken_text
from deeptutor.reading.quiz import ReadingQuizExtension
from deeptutor.reading.read_aloud import ReadAloudExtension
from deeptutor.reading.store import ReadingStore
from deeptutor.reading.study_guidance import StudyGuidanceExtension
from deeptutor.reading.translation import TranslationExtension
from deeptutor.reading.vocabulary import VocabularyExtension
from deeptutor.services.llm.exceptions import LLMAPIError, LLMTimeoutError

PASSAGE = "**酶** 是生物催化剂。Km 是半最大速度时的底物浓度；\nVmax 是最大速度。"


class Reply(unittest.TestCase):
    extension = None
    action = ""

    def ask(self, *replies, action="", selection=PASSAGE, text=PASSAGE, locale="zh"):
        self.calls = []

        async def complete(**call):
            self.calls.append(call)
            reply = replies[min(len(self.calls), len(replies)) - 1]
            if isinstance(reply, Exception):
                raise reply
            return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)

        context = ReadingContext(
            material_id="ab" * 8, locator=1, locale=locale, selection=selection, visible_text=text
        )
        module = self.extension.__module__
        with patch(f"{module}.complete", complete):
            return asyncio.run(self.extension().run_action(action or self.action, context)).payload


def question(prompt="什么是 Km？", key=1, evidence="Km 是半最大速度时的底物浓度", **extra):
    return {
        "prompt": prompt, "choices": ["酶量", "底物浓度", "温度", "pH"],
        "correct_choice_index": key, "evidence": evidence, **extra,
    }


class Quiz(Reply):
    extension, action = ReadingQuizExtension, "start"

    def three(self, **extra):
        return [question(f"第{n}问：Km 是？", **extra) for n in ("一", "二", "三")]

    def test_short_chinese_questions_and_choices_are_fine(self):
        rows = [
            question("什么是 Km？"),
            question("酶是催化剂吗？", key=0, evidence="酶 是生物催化剂", choices=["对", "错"]),
            question("Vmax 是？", key=2, evidence="最大速度", choices=["1", "2", "最大速度"]),
        ]
        payload = self.ask({"questions": rows})
        self.assertEqual([row["prompt"] for row in payload["questions"]], [row["prompt"] for row in rows])
        self.assertEqual([row["correct_choice_index"] for row in payload["questions"]], [1, 0, 2])
        self.assertEqual(len(self.calls), 1)

    def test_one_bad_question_does_not_take_the_others_with_it(self):
        good = question()
        bad = [question("外面的事？", evidence="书里没有的话"), question("没有答案？", key=None)]
        payload = self.ask({"questions": [good, *bad]})
        self.assertEqual([row["prompt"] for row in payload["questions"]], ["什么是 Km？"])
        self.assertEqual(len(self.calls), 2, "a short quiz is asked for once more")

    def test_the_fuller_reply_is_kept_and_a_failed_second_request_costs_nothing(self):
        first = {"questions": [question()]}
        self.assertEqual(len(self.ask(first, {"questions": self.three()})["questions"]), 3)
        self.assertEqual(len(self.ask(first, LLMTimeoutError("late"))["questions"]), 1)

    def test_the_answer_key_is_read_in_every_form(self):
        for key in (1, "1", 1.0, "B", "b.", "(B)", "选项 B", "底物浓度", ["B"]):
            with self.subTest(key=key):
                payload = self.ask({"questions": self.three(key=key)})
                self.assertEqual({row["correct_choice_index"] for row in payload["questions"]}, {1})
        for name in ("answer", "correct_answer", "correct_index"):
            with self.subTest(name=name):
                rows = [{**row, name: "B"} for row in self.three()]
                for row in rows:
                    del row["correct_choice_index"]
                self.assertEqual(self.ask({"questions": rows})["questions"][0]["correct_choice_index"], 1)

    def test_a_reply_that_counts_from_one_is_noticed(self):
        rows = self.three()
        for row, key in zip(rows, (2, 4, 1)):
            row["correct_choice_index"] = key
        payload = self.ask({"questions": rows})
        self.assertEqual([row["correct_choice_index"] for row in payload["questions"]], [1, 3, 0])

    def test_choices_lose_only_the_letters_the_page_adds(self):
        labelled = ["A. 酶量", "B. 底物浓度", "C. 温度", "D. pH"]
        rows = self.three(choices=labelled)
        rows[1]["choices"] = {"A": "酶量", "B": "底物浓度", "C": "温度", "D": "pH"}
        rows[2]["choices"] = [{"text": "酶量"}, {"text": "A. thaliana"}]
        payload = self.ask(rows)
        self.assertEqual(payload["questions"][0]["choices"], ["酶量", "底物浓度", "温度", "pH"])
        self.assertEqual(payload["questions"][1]["choices"], ["酶量", "底物浓度", "温度", "pH"])
        self.assertEqual(payload["questions"][2]["choices"], ["酶量", "A. thaliana"])

    def test_a_quote_may_differ_in_marks_and_spacing_but_not_in_words(self):
        for evidence in ("酶是生物催化剂", "Km是半最大速度时的底物浓度; Vmax 是最大速度", "酶…底物浓度"):
            with self.subTest(evidence):
                self.assertTrue(self.ask({"questions": self.three(evidence=evidence)})["questions"])
        for evidence in ("酶是蛋白质", "", "——"):
            with self.subTest(evidence), self.assertRaises(ValueError):
                self.ask({"questions": self.three(evidence=evidence)})


class Vocabulary(Reply):
    extension, action = VocabularyExtension, "explain"

    def test_one_character_terms_and_short_meanings_are_fine(self):
        rows = [
            {"term": "酶", "meaning": "生物催化剂"},
            {"term": "Km", "meaning": "米氏常数", "usage": "底物浓度"},
            {"term": "核酶", "meaning": "不在选文里"},
        ]
        terms = self.ask({"terms": rows})["terms"]
        self.assertEqual([row["term"] for row in terms], ["酶", "Km"])
        self.assertEqual(len(self.calls), 1)

    def test_a_word_fragment_is_not_a_term(self):
        with self.assertRaises(ValueError):
            self.ask({"terms": [{"term": "max", "meaning": "最大"}]})

    def test_more_than_five_terms_and_other_shapes(self):
        text = "甲 乙 丙 丁 戊 己"
        rows = [{"word": word, "definition": "释义"} for word in text.split()]
        self.assertEqual(len(self.ask(rows, selection=text, text=text)["terms"]), 5)
        mapped = {"terms": {"甲": "第一", "乙": "第二"}}
        self.assertEqual(len(self.ask(mapped, selection=text, text=text)["terms"]), 2)


class Guidance(Reply):
    extension, action = StudyGuidanceExtension, "guide"

    def test_short_steps_are_fine_and_lose_their_numbers(self):
        payload = self.ask({"focus": "弄懂 Km", "steps": ["1. 找定义", "步骤二：连起来", {"text": "复述"}]})
        self.assertEqual(payload["steps"], ["找定义", "连起来", "复述"])
        self.assertEqual(len(self.calls), 1)

    def test_a_step_that_begins_with_a_number_of_its_own_keeps_it(self):
        steps = ["3 种抑制各举一例", "第一段的定义抄一遍"]
        self.assertEqual(self.ask({"focus": "抑制", "steps": steps})["steps"], steps)


class Translation(Reply):
    extension, action = TranslationExtension, "translate_en"

    def test_the_translation_is_judged_by_what_it_says(self):
        english = "Km is the substrate concentration at half Vmax."
        for reply in (
            {"translation": english, "alternatives": None, "note": None},
            {"translation": english, "target_language": "English", "alternatives": english},
            {"translation": [english], "alternatives": [english, "a", "b", "c", "d"]},
            english,
        ):
            with self.subTest(reply=reply):
                payload = self.ask(reply)
                self.assertEqual(payload["translation"], english)
                self.assertLessEqual(len(payload["alternatives"]), 3)
                self.assertEqual(len(self.calls), 1)

    def test_a_reply_in_the_wrong_language_is_asked_again(self):
        self.assertEqual(
            self.ask({"translation": "米氏常数是底物浓度"}, {"translation": "a constant"})["translation"],
            "a constant",
        )
        with self.assertRaises(ValueError):
            self.ask({"translation": "The Michaelis constant"}, action="translate_zh")
        self.assertEqual(self.ask({"translation": "ATP"}, action="translate_zh")["translation"], "ATP")

    def test_paragraphs_stay_and_a_long_selection_gets_room(self):
        self.assertEqual(self.ask({"translation": "One.\n\nTwo."})["translation"], "One.\n\nTwo.")
        long = "底物" * 4000
        self.ask({"translation": "substrate"}, selection=long, text=long)
        self.assertGreaterEqual(self.calls[0]["max_tokens"], 12_000)


class OnThePage(unittest.TestCase):
    """Through the address the page calls."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="reading-toolbar-")
        self.addCleanup(folder.cleanup)
        self.store = ReadingStore(Path(folder.name) / "store")
        registry = ReadingExtensionRegistry([VocabularyExtension(), ReadAloudExtension()])
        for name, value in (
            ("ReadingStore", lambda: self.store),
            ("get_reading_extension_registry", lambda: registry),
            ("assert_learning_material", lambda _material: None),
            ("allowed_reading_extensions", lambda: None),
            ("_record_reading_activity", lambda *_args, **_kwargs: None),
        ):
            replaced = patch.object(reading_extensions, name, value)
            replaced.start()
            self.addCleanup(replaced.stop)
        app = FastAPI()
        app.include_router(reading_extensions.router, prefix="/r")
        self.client = TestClient(app)

    def post(self, text, extension, action, **body):
        material = self.store.ingest_units("cd" * 8, filename="a.md", title="a", units=[text]).material_id
        return self.client.post(
            f"/r/materials/{material}/extensions/{extension}/actions/{action}",
            json={"locator": 1, "locale": "zh", **body},
        )

    def explain(self, text, selection):
        async def complete(**call):
            return json.dumps({"terms": [{"term": "Km", "meaning": json.loads(call["prompt"])["selection"]}]})

        with patch("deeptutor.reading.vocabulary.complete", complete):
            return self.post(text, "vocabulary", "explain", selection=selection)

    def test_a_selection_is_found_behind_the_marks_the_page_hides(self):
        response = self.explain("前文。**Km** 是底物的 `浓度`。", "Km 是底物的 浓度")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["payload"]["terms"][0]["meaning"], "Km** 是底物的 `浓度")
        self.assertEqual(self.explain("Km 是底物的浓度。", "书里没有的话").status_code, 400)

    def test_a_very_long_unit_still_works(self):
        response = self.explain("前" * 70_000 + "Km 是浓度。" + "后" * 9_000, "Km 是浓度")
        self.assertEqual(response.status_code, 200, response.text)

    def test_a_page_that_is_only_a_picture_says_so(self):
        response = self.post("\n[图片 1: original-page-1.png]", "read_aloud", "read")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "reading_page_without_text")

    def test_an_empty_account_is_named(self):
        async def refused(**_call):
            raise LLMAPIError("Error: HTTP 402: {'message': 'Insufficient Balance'}", status_code=402)

        with patch("deeptutor.reading.vocabulary.complete", refused):
            response = self.post(PASSAGE, "vocabulary", "explain", selection="Km")
        self.assertEqual((503, "reading_action_model"), (response.status_code, response.json()["detail"]["code"]))
        self.assertIn("usage limit for this account", response.json()["detail"]["message"])

    def test_the_server_goes_on_while_a_page_is_read(self):
        """The first look at a page of a PDF reads it, which takes seconds."""
        async def spoken(_text):
            return b"RIFF", "audio/wav"

        read, threads = self.store.unit_text, {}

        def page(material, locator):
            threads["page"] = threading.get_ident()
            return read(material, locator)

        def request(_material):
            threads["server"] = threading.get_ident()

        asks = {
            "a button": lambda: self.post(PASSAGE, "read_aloud", "read"),
            "the voice": lambda: self.client.post(
                f"/r/materials/{'cd' * 8}/read-aloud", json={"locator": 1}),
        }
        with (patch.object(self.store, "unit_text", page),
              patch.object(reading_extensions, "assert_learning_material", request),
              patch.object(reading_extensions, "synthesize_speech", spoken)):
            for name, ask in asks.items():
                with self.subTest(name):
                    threads.clear()
                    self.assertEqual(ask().status_code, 200)
                    self.assertNotEqual(threads["page"], threads["server"])

    def test_every_stop_has_a_sentence_on_the_page(self):
        root = Path(__file__).resolve().parents[1] / "upstream/DeepTutor"
        source = (root / "deeptutor/api/routers/reading_extensions.py").read_text(encoding="utf-8")
        page = (root / "web/lib/reading-notes.ts").read_text(encoding="utf-8")
        import re

        codes = set(re.findall(r'"(reading_(?:action|page)_\w+)"', source))
        self.assertGreaterEqual(len(codes), 5)
        for code in codes:
            self.assertIn(f"{code}:", page)

    def test_a_voice_reads_words_only_in_their_own_language(self):
        text = "# 标题\n\n**Km** 见[讲义](https://a.b/c)\n[图片 1: a.png]\n- 甲\t乙\n| - | - |"
        self.assertEqual(spoken_text(text), "标题\nKm 见讲义\n甲, 乙")
        payload = self.post("The enzyme binds.", "read_aloud", "read").json()["payload"]
        self.assertEqual(payload, {"text": "The enzyme binds.", "locale": "en-US"})
        self.assertEqual(spoken_language("酶 enzyme 是催化剂", "en"), "zh-CN")
        self.assertEqual(spoken_language("酵素は触媒です", "zh"), "ja-JP")
        self.assertEqual(spoken_language("Bonjour", "fr"), "fr")


if __name__ == "__main__":
    unittest.main()
