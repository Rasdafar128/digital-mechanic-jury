import io
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import engine


class TestMechanic(unittest.TestCase):
    def setUp(self):
        self.report = engine.demo_report()
        self.pages = engine.demo_pages()
        self.env = patch.dict(os.environ, {"MODEL_BASE_URL": "", "MODEL_ID": ""})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_confirmed_evidence_and_demo(self):
        a = engine.analyze(self.report, self.pages)
        self.assertEqual(a["severity"], "warning")
        self.assertEqual(a["findings"][0]["reference"], "≤ 0.65")
        self.assertEqual(len(a["findings"]), 3)
        self.assertEqual(a["findings"][1]["status"], "unknown")
        self.assertIn(214, [p["page"] for p in a["sources"]])
        for field in ["causes", "risks", "actions"]:
            self.assertTrue(a[field])
            for fact in a[field]:
                index = int(fact.split("[")[-1][:-1]) - 1
                self.assertIn(fact.split(" [")[0], [f["text"] for f in a["sources"][index]["facts"]])

    def test_rank_on_question(self):
        for q, pages in [
            ("Какой должен быть зазор?", {172}),
            ("Какая норма давления масла?", {157}),
            ("Почему появляется вибрация?", {217}),
            ("Когда проверять клапаны на ТО?", {161}),
            ("Почему стучит клапан?", {214}),
            ("Чем это опасно?", {172}),
            ("Какие причины возможны?", {214}),
            ("Как часто проверять клапаны?", {161}),
            ("Чем грозит отклонение?", {172}),
            ("Почему стучат клапаны?", {214}),
            ("Какими могут быть причины вибрации?", {217}),
            ("Какие зазоры у клапанов?", {172}),
        ]:
            with self.subTest(q=q):
                a = engine.answer(self.report, self.pages, q)
                self.assertEqual({p["page"] for p in a["sources"]}, pages)
                self.assertIn("[1]", a["text"])

    def test_missing_evidence_and_engine_compatibility(self):
        for q in ["Какой момент затяжки клапанной крышки?", "Что проверить в редукторе?",
                  "Какой зазор у КамАЗ-740?", "Какой зазор у ЯМЗ-650?", "Какой уровень антифриза?"]:
            with self.subTest(q=q):
                self.assertEqual(engine.answer(self.report, self.pages, q)["mode"], "abstain")
        self.report["engine_model"] = "Иной-101"
        self.assertFalse(engine.analyze(self.report, self.pages)["sources"])
        self.assertEqual(engine.answer(self.report, self.pages, "Какой норматив зазора?")["mode"], "abstain")

    def test_history_matches_http_format(self):
        q = "Почему появляется вибрация?"
        first = engine.answer(self.report, self.pages, q)
        hist = [{"question": q, **first}]
        for followup in ("Откуда это?", "Что проверить дальше?"):
            with self.subTest(q=followup):
                result = engine.answer(self.report, self.pages, followup, hist)
                self.assertEqual([s["page"] for s in result["sources"]], [217])

    def test_signal_not_mistaken_for_diagnosis(self):
        r = {"engine": {"model": "КД-1"}, "sensors": {"X": {"value": 0, "range": [-1, 1]}}}
        a = engine.analyze(r, self.pages)
        self.assertEqual((a["model"], a["severity"]), ("КД-1", "normal"))
        self.assertFalse(a["causes"])
        r["sensors"]["X"]["status"] = "critical"
        a = engine.analyze(r, self.pages)
        self.assertEqual(a["severity"], "unknown")
        self.assertTrue(a["findings"][0]["conflict"])
        other = engine.analyze({"data": {"unexpected": "new schema"}}, self.pages)
        self.assertEqual(other["severity"], "unknown")
        self.assertFalse(other["sources"])

    def test_optional_model_can_only_select_indexed_evidence(self):
        question = "Какой зазор на выпуске?"
        config = {"MODEL_ID": "test-model", "MODEL_BASE_URL": "http://localhost/v1"}
        with patch.dict(os.environ, config):
            for content, mode in [("[1]", "model"), ("[]", "abstain"), ('["инструкция"]', "retrieval"), ("[999]", "retrieval")]:
                reply = {"choices": [{"message": {"content": content}}]}
                response = io.BytesIO(json.dumps(reply).encode())
                with self.subTest(content=content), patch("engine.request.urlopen", return_value=response):
                    result = engine.answer(self.report, self.pages, question)
                    self.assertEqual(result["mode"], mode)
                    self.assertNotIn("инструкция", result["text"])
                    if mode != "abstain":
                        self.assertEqual(result["sources"][0]["page"], 172)
            with patch("engine.request.urlopen", side_effect=TimeoutError):
                self.assertEqual(engine.answer(self.report, self.pages, question)["mode"], "retrieval")

    def test_short_model_queries_keep_the_component_and_section(self):
        import neuro_api
        reports = {s["session_id"]: dict(s, engine_model=v["engine_model"])
                   for v in neuro_api.fleet() for s in v["sessions"]}
        cases = (
            ("S-0005", "Почему это опасно?", "Дизельная топливоподача", "Топливная аппаратура", 52),
            ("S-0122", "Почему это опасно?", "Рециркуляция отработавших газов", "Рециркуляция газов", 50),
            ("S-0061", "Какой тепловой зазор клапанов?", "Клапанный механизм", "тепловые зазоры", 173),
        )
        config = {"MODEL_ID": "test-model", "MODEL_BASE_URL": "http://localhost/v1"}
        with patch.dict(os.environ, config):
            for session, question, topic, section, physical_page in cases:
                response = io.BytesIO(b'{"choices":[{"message":{"content":"[1]"}}]}')
                with self.subTest(question=question, session=session), patch("engine.request.urlopen", return_value=response) as call:
                    answer = engine.answer(reports[session], self.pages, question)
                    data = json.loads(call.call_args.args[0].data)
                    evidence = json.loads(data["messages"][1]["content"])
                    self.assertEqual(evidence["двигатель"], reports[session]["engine_model"])
                    self.assertEqual(evidence["тема"], topic)
                    self.assertIn(section, evidence["выписки"][0])
                    self.assertEqual([p["pdf_page"] for p in answer["sources"]], [physical_page])

    @unittest.skipUnless(shutil.which("pdftotext"), "Для проверки PDF нужен Poppler.")
    def test_second_engine_pdf_table_extraction(self):
        from tools.import_manual import extract
        # Local typeset extract of a real two-column table, printed page 52.
        # Original: td.eag.su/files/1067-2325/dvigateli-yamz-236m2-yamz-238m2-rukovodstvo-po-ekspluatatsii-236-3902150-b-re.pdf
        fixture = Path(__file__).parent / "fixtures" / "manual-excerpt.pdf"
        records = extract(fixture, "ЯМЗ-236М2", "236-3902150-Б РЭ", 1, 1, 51)
        pages = [engine.validate_page(raw) for raw in records]
        self.assertNotIn("facts", pages[0])
        r = {"engine_model": "ЯМЗ-236М2", "readings": [
            {"label": "Стук клапанного механизма", "status": "warning", "value": 0.8}
        ]}
        analysis = engine.analyze(r, pages + self.pages)
        self.assertEqual([p["page"] for p in analysis["sources"]], [52])
        self.assertEqual(analysis["causes"], ["Нарушена регулировка клапанного механизма [1]"])
        self.assertIn("клапанном механизме [1]", analysis["actions"][0])
        self.assertNotIn("манометр", str(analysis["causes"]))
        answer = engine.answer(r, pages, "Что проверить при стуке клапанного механизма?")
        self.assertEqual(answer["text"], analysis["actions"][0])
        self.assertEqual(answer["sources"][0]["source"], "236-3902150-Б РЭ")

    def test_manual_import(self):
        page = {"source": "Тестовый журнал", "title": "Контроль фаз", "page": 8,
                "model": "КД-1", "text": "Контроль фаз выполняют по эталонной записи механизма."}
        p = engine.validate_page(page)
        self.assertEqual(p["page"], 8)
        r = {"engine_model": "КД-1", "readings": [{"label": "Контроль фаз", "value": 2, "status": "anomaly"}]}
        a = engine.answer(r, [p], "Как выполнить контроль фаз?")
        self.assertEqual(a["sources"], [p])
        direct = engine.answer(r, [p], "Контроль фаз")
        self.assertEqual(direct["sources"], [p])
        self.assertIn(page["text"], direct["text"])
        for field, invalid in [("page", True), ("page", 0), ("text", ""), ("model", []), ("url", "javascript:void(0)")]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                engine.validate_page({**p, field: invalid})


if __name__ == "__main__":
    unittest.main()
