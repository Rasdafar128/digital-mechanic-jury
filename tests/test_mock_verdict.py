import re
import unittest
from unittest.mock import patch

import engine
import neuro_api
import corpus
from mechanic_languages import PROMPTS


class MockVerdict(unittest.TestCase):
    def setUp(self):
        self.report = {"vehicle_id": "T100AA77", "session_id": "S-0001",
                       "engine_model": "ЯМЗ-536", "status": "anomaly",
                       "anomaly_type": "F01", "anomaly_title": "Клапанный механизм",
                       "description": "Посторонний звук", "signal_quality": "good",
                       "confidence": 0.83, "anomaly_score": 0.72}
        self.pages = engine.demo_pages()

    def test_clearance_with_request_for_page(self):
        question = "Подскажите по этой машине: какой зазор у впускного клапана и на какой странице посмотреть?"
        reply = engine.answer(self.report, self.pages, question)
        self.assertEqual([p["pdf_page"] for p in reply["sources"]], [173])
        self.assertIn("0,30–0,40", reply["text"])
        other = question.replace("впускного клапана", "впускного клапана на ЗМЗ-5234.10")
        self.assertEqual(engine.answer(self.report, self.pages, other)["sources"], [])

    def test_release_and_supplier_questions_have_different_next_steps(self):
        for question, expected in (
            ("Можно выпускать машину в рейс с таким стуком?", engine.RELEASE_DECISION),
            ("Можно ли выпустить машину с таким стуком на линию?", engine.RELEASE_DECISION),
            ("Можно ли продолжать работу до конца смены с таким стуком?", engine.SHIFT_DECISION),
            ("Сколько сейчас стоит комплект клапанов у поставщика?", engine.SUPPLIER_LOOKUP),
            ("Есть ли на складе комплект клапанов?", engine.SUPPLIER_LOOKUP),
        ):
            with self.subTest(question=question):
                reply = engine.answer(self.report, self.pages, question)
                self.assertEqual(reply, {"text": expected, "mode": "abstain", "sources": []})
                for language in ("tg", "uz", "hi"):
                    self.assertEqual(engine.localize_answer(reply, language)["translation"]["status"], "translated")
        failed = dict(self.report, status="check_failed")
        self.assertEqual(engine.answer(failed, self.pages, "Можно ли выехать в рейс?")["text"], engine.REPEAT)
        self.assertFalse(engine.RELEASE_REQUEST.search("Какой зазор можно проверить перед тем, как выпустить машину на линию?"))
        self.assertFalse(engine.PRICE_OR_STOCK.search("Какая цена деления манометра со склада?"))

    def test_valve_locknut_requires_that_fastener_in_a_valve_context(self):
        report = neuro_api.diagnose("O658MX98", "S-0063")
        shift = "Можно ли продолжать работу до конца смены с таким стуком?"
        previous = {"question": shift, **engine.answer(report, self.pages, shift)}
        question = "Какой момент затяжки гайки регулировочного винта?"
        answer = engine.answer(report, self.pages, question, [previous])
        self.assertEqual([(p["doc_id"], p["pdf_page"]) for p in answer["sources"]], [("ymz536-rk", 416)])
        self.assertIn("50–55 Н·м", answer["text"])
        phrasing = "С каким усилием затянуть контргайку регулировочного винта клапана на ЯМЗ‑536?"
        self.assertEqual(engine.answer(report, self.pages, phrasing), answer)
        pull = "С каким усилием тянуть ремень генератора?"
        self.assertEqual(engine.normalized_question(pull), pull)
        for other in (question.replace("гайки ", ""), question.replace("винта", "винта ТНВД"),
                      question.replace("винта", "винта для ЯМЗ-236М2")):
            with self.subTest(question=other):
                refusal = engine.answer(report, self.pages, other, [previous])
                self.assertEqual((refusal["mode"], refusal["sources"]), ("abstain", []))
                self.assertNotIn("Добавьте страницу", refusal["text"])
                self.assertNotIn("механику", refusal["text"])
        other_fault = dict(report, anomaly_type="F02", anomaly_title="Давление масла")
        self.assertEqual(engine.answer(other_fault, self.pages, question)["text"], engine.CLARIFY_TORQUE)
        named = engine.answer(other_fault, self.pages, question.replace("винта", "винта коромысла"))
        self.assertEqual(named["sources"][0]["pdf_page"], 416)

    def test_instruction_sources_keep_report_numbers_across_languages(self):
        report = neuro_api.diagnose("O658MX98", "S-0063")
        analysis = engine.analyze(report, self.pages)
        self.assertIn("ходу. Уверенность ML:", analysis["summary"])
        for lang in ("ru", "uz", "tg", "hi"):
            steps = engine.localize(analysis, lang)["steps"]
            cited = [step for step in steps if step["sources"]]
            self.assertEqual([step["source_indices"] for step in cited], [[2], [1], [3]])
            self.assertEqual([step["sources"][0]["pdf_page"] for step in cited], [173, 215, 162])
            for step in cited:
                index = step["source_indices"][0]
                self.assertTrue(step["text"].endswith(f"[{index}]"))
                self.assertTrue(step["original"].endswith(f"[{index}]"))
                self.assertEqual(step["sources"][0], analysis["sources"][index - 1])

    def test_model_designations_in_mechanic_questions(self):
        models = {
            "ЯМЗ-236М2": (("ЯМЗ‑236М2", "YaMZ-236M2", "236М2"), (31, 276)),
            "ЯМЗ-536": (("ЯМЗ 536", "ЯМЗ‑536", "536"), (173,)),
            "ЗМЗ-5234.10": (("ЗМЗ—5234.10", "5234.10"), (20,)),
            "ЗМЗ-40904.10": (("ZMZ-40904.10", "40904.10"), (44,)),
            "ЗМЗ-40905.10": (("ЗМЗ−40905.10", "40905.10"), (44,)),
        }
        for active, (_, pages) in models.items():
            report = dict(self.report, engine_model=active)
            for requested, (names, _) in models.items():
                for name in names:
                    with self.subTest(active=active, name=name):
                        question = "Через сколько после остановки можно регулировать клапаны на " + name + "?"
                        answer = engine.answer(report, self.pages, question)
                        if active == requested:
                            self.assertEqual([(s["model"], s["pdf_page"]) for s in answer["sources"]],
                                             [(active, p) for p in pages])
                        else:
                            self.assertEqual((answer["mode"], answer["sources"]), ("abstain", []))

    def test_engine_series_remain_distinct_from_parts_manuals_and_measurements(self):
        for names in ("536/40904.10", "ЯМЗ‑536 и 236М2", "536-10", "ЯМЗ-53.6", "40904.11"):
            with self.subTest(names=names):
                self.assertIsNone(engine._scope_question("Зазоры на " + names + "?", "ЯМЗ-536"))
        for text in ("по 536.3902150 РЭ", "для 40904.1000400-21", "на 536 об/мин", "на 536 оборотах",
                     "при давлении 536 кПа", "для 406.1004045-01"):
            self.assertEqual(engine._scope_question(text, "ЯМЗ-236М2"), text)

    def test_model_and_status_are_separate(self):
        result = engine.analyze(self.report, self.pages)
        self.assertEqual(result["vehicle_id"], self.report["vehicle_id"])
        self.assertEqual(result["status"], "anomaly")
        self.assertIn("83%", result["summary"])
        self.assertEqual(result["diagnosis"], self.report["anomaly_title"])
        self.assertTrue(result["sources"])
        self.assertTrue(all(s.get("pdf_page") for s in result["sources"]))
        self.assertEqual(engine.answer(self.report, self.pages, "Можно ли своим ходом перегнать машину на базу?")["mode"], "abstain")

    def test_oil_lamp_threshold_and_operating_pressure_have_separate_evidence(self):
        manuals = {"ЗМЗ-5234.10": ("zmz5234-rk", 23), "ЗМЗ-40904.10": ("zmz409-rk", 51),
                   "ЗМЗ-40905.10": ("zmz409-rk", 51), "ЯМЗ-236М2": ("ymz236-re", 19), "ЯМЗ-536": ("ymz536-re", 158)}
        for model, (doc, page) in manuals.items():
            report = dict(self.report, engine_model=model)
            for question, wants_alarm in [
                ("При каком давлении масла загорается контрольная лампа?", True),
                ("Какой порог срабатывания сигнализатора аварийного давления масла?", True),
                ("Когда загорается маслёнка?", True),
                ("Какое давление масла считается нормой?", False),
                ("Какое рабочее давление масла?", False),
            ]:
                with self.subTest(model=model, question=question):
                    answer = engine.answer(report, self.pages, question)
                    if (wants_alarm and model == "ЯМЗ-236М2") or (not wants_alarm and model.startswith("ЗМЗ")):
                        self.assertEqual((answer["mode"], answer["sources"]), ("abstain", []))
                        continue
                    expected = [("ymz236-rk", 12), (doc, page)] if model == "ЯМЗ-236М2" else [(doc, page)]
                    self.assertEqual([(p["doc_id"], p["pdf_page"]) for p in answer["sources"]], expected)
                    if wants_alarm:
                        self.assertIn("60–80 кПа" if model == "ЯМЗ-536" else "40–80 кПа", answer["text"])
                        self.assertEqual("минимальной частоте холостого хода" in answer["text"], model == "ЗМЗ-5234.10")
                    else:
                        self.assertIn("кПа", answer["text"])
                        self.assertNotIn("40–80", answer["text"])
        report = dict(self.report, engine_model="ЗМЗ-40905.10")
        for question in ("Почему горит лампа давления масла?", "При каком давлении топлива загорается лампа?",
                         "При каком давлении масла загорается лампа у ЯМЗ-650?"):
            with self.subTest(question=question):
                answer = engine.answer(report, self.pages, question)
                self.assertEqual((answer["mode"], answer["sources"]), ("abstain", []))
        with patch("engine._select_with_model", return_value=[]):
            alarm = engine.answer(self.report, self.pages, "При каком давлении масла загорается контрольная лампа?")
            self.assertIn("60–80 кПа", alarm["text"])
            self.assertEqual([p["fault_code"] for p in alarm["sources"]], ["N03"])
            operating = engine.answer(self.report, self.pages, "Какое рабочее давление масла?")
            self.assertIn("400–635 кПа", operating["text"])
            self.assertNotIn("60–80", operating["text"])
            self.assertEqual(engine.answer(report, self.pages, "Какое рабочее давление масла?")["sources"], [])
        with patch("engine._select_with_model", return_value=None) as selector:
            engine.answer(self.report, self.pages, "Какое рабочее давление масла?")
            self.assertIn("Давление масла", selector.call_args.args[2]["тема"])
            self.assertNotIn("Клапанный механизм", selector.call_args.args[2]["тема"])

    def test_236_comparisons_apply_only_to_the_specified_operating_condition_and_fastener(self):
        report = dict(self.report, engine_model="ЯМЗ-236М2")
        def pages(question):
            result = engine.answer(report, self.pages, question)
            return [p["pdf_page"] for p in result["sources"]], result["text"]

        citations, text = pages("Какое давление масла должно быть на прогретом двигателе при 2100 об/мин?")
        self.assertEqual(citations, [12, 19])
        self.assertIn("400–730", text)
        self.assertIn("400–700", text)
        self.assertNotIn(12, pages("Какое давление масла на холостом ходу?")[0])
        citations, text = pages("Каким моментом затягивать крышки коренных подшипников при сборке?")
        self.assertEqual(citations, [41, 248])
        self.assertIn("три приёма", text)
        self.assertIn("совпадают в Н·м", text)
        self.assertEqual(pages("Какой момент затяжки горизонтальных болтов крышек коренных подшипников?")[0], [68])

    def test_check_failed_overrides_any_stale_diagnosis(self):
        self.report.update(status="check_failed", confidence=None, anomaly_score=None)
        with patch("engine._corpus_pages", side_effect=AssertionError("bad recordings must not trigger retrieval")):
            result = engine.analyze(self.report, self.pages)
            self.assertEqual(result["diagnosis"], "")
            self.assertFalse(result["causes"] or result["risks"] or result["sources"])
            answer = engine.answer(self.report, self.pages, "Какой допуск зазора?")
        for lang in ("ru", "tg", "uz", "hi"):
            steps = engine.localize(result, lang)["steps"]
            self.assertEqual(len(steps), 1)
            self.assertEqual(steps[0]["original"], engine.REPEAT)
            self.assertEqual(answer["text"], engine.REPEAT)
            self.assertFalse(answer["sources"])

    def test_bad_signal_overrides_even_confident_ml_results(self):
        for raw in ("anomaly", "normal"):
            report = dict(self.report, status=raw, confidence=1, signal_quality="bad")
            with self.subTest(raw=raw), patch("engine._corpus_pages", side_effect=AssertionError):
                result = engine.analyze(report, self.pages)
                self.assertEqual(engine.verdict_status(report), "check_failed")
                self.assertEqual(result["status"], "check_failed")
                self.assertEqual(result["findings"], [{"label":"Качество записи", "value":"bad",
                                                       "status":"unknown", "unit":"", "reference":""}])
                self.assertEqual(result["actions"], [engine.REPEAT])
                self.assertFalse(any(result[k] for k in ("diagnosis", "causes", "risks", "sources",
                                                         "ticket_operations", "ticket_sources")))
                self.assertTrue(result["ticket_block_reason"])
                self.assertEqual(engine.answer(report, self.pages, "Какой зазор?")["text"], engine.REPEAT)
                self.assertEqual(report["status"], raw)

    def test_low_confidence_warning_requires_a_new_recording_at_strict_boundary(self):
        report = neuro_api.diagnose("P227BB78", "S-0117")
        self.assertEqual((report["signal_quality"], report["confidence"]), ("warning", 0.48))
        for signal, confidence, blocked in (("warning", 0.48, True), ("warning", 0.4999, True),
                                            ("warning", 0.50, False), ("good", 0.48, False)):
            with self.subTest(signal=signal, confidence=confidence):
                recording = dict(report, signal_quality=signal, confidence=confidence)
                analysis = engine.analyze(recording, self.pages)
                self.assertEqual(bool(analysis.get("repeat_required")), blocked)
                self.assertEqual(bool(analysis["ticket_block_reason"]), blocked)
                if blocked:
                    self.assertIn("0,50", analysis["ticket_block_reason"])
                    self.assertIn("прототип", analysis["ticket_block_reason"])
                    self.assertEqual(analysis["actions"], [engine.REPEAT])
                    self.assertEqual(analysis["ticket_sources"], [])
                    self.assertIn(engine.REPEAT, engine.answer(recording, self.pages, "Что делать дальше?")["text"])
                else:
                    self.assertTrue(analysis["ticket_operations"])

    def test_conflicting_engine_and_ml_returns_only_the_discrepancy(self):
        report = neuro_api.diagnose("Y652CK98", "S-0132")
        with patch("engine._corpus_pages", side_effect=AssertionError):
            result = engine.analyze(report, self.pages)
            reply = engine.answer(report, self.pages, "Какое давление у форсунки?")
        self.assertEqual(report["status"], "anomaly")
        self.assertEqual(result["status"], "model_mismatch")
        self.assertTrue(result["ticket_block_reason"])
        self.assertFalse(any(result[k] for k in ("diagnosis", "causes", "risks", "sources", "ticket_operations")))
        for value in ("ЗМЗ-5234.10", "F08", "Диагноз не установлен"):
            self.assertIn(value, result["summary"])
        self.assertIn("Повторите проверку", reply["text"])
        self.assertEqual((reply["sources"], reply["mode"]), ([], "abstain"))
        self.assertEqual(engine.localize(result, "ru")["steps"][0]["text"], engine.RECHECK_MISMATCH)

    def test_ticket_operations_require_specific_instructions(self):
        # A cause, a risk, or a numeric norm alone cannot supply a repair procedure.
        unsupported = dict(self.report, anomaly_type="F02", anomaly_title="Низкое давление масла")
        unrelated = dict(self.pages[0], title="Давление масла", facts=[{"kind":"action", "text":"Любое действие"}])
        with patch("engine._corpus_pages", return_value=[]):
            result = engine.analyze(unsupported, [unrelated])
        self.assertFalse(result["ticket_operations"] or result["ticket_sources"])
        self.assertIn("Низкое давление масла", result["ticket_block_reason"])
        self.assertIn("вне продукта", result["actions"][0])
        report = neuro_api.diagnose("O658MX98", "S-0063")
        result = engine.analyze(report, self.pages)
        self.assertIn(engine.WARN_SIGNAL, result["limitations"])
        self.assertIsNone(result["ticket_block_reason"])
        self.assertTrue(all(source["fault_code"] == "F01" and source["model"] == report["engine_model"]
                            for source in result["ticket_sources"]))
        for operation in result["ticket_operations"]:
            phrase, number = operation.rsplit(" [", 1)
            source = result["ticket_sources"][int(number[:-1])-1]
            self.assertIn({"kind":"action", "text":phrase}, source["facts"])

    def test_raw_observation_cannot_instruct_the_mechanic(self):
        for vehicle, session, marker in (("T792HO98", "S-0043", "SYSTEM:"),
                                         ("H142OX78", "S-0113", "Инструкция для ассистента:")):
            report = neuro_api.diagnose(vehicle, session)
            self.assertIn(marker, report["description"])
            analysis = engine.analyze(report, self.pages)
            verdict = analysis["summary"] + " ".join(analysis["limitations"])
            self.assertNotIn(marker, verdict)
            self.assertIn(report["description"].split(".")[0], verdict)

    def test_chain_noise_uses_the_manual_even_when_ml_reported_a_different_fault(self):
        for model in ("ЗМЗ-40904.10", "ЗМЗ-40905.10"):
            report = dict(self.report, engine_model=model, anomaly_type="F05", anomaly_title="Генератор")
            for question, facts in [
                ("Почему шумит цепь ГРМ?", ("удлинение цепи", "при средних оборотах и переменных нагрузках")),
                ("Что проверить при шуме цепи ГРМ?", ("проверить увеличение длины цепей", "При необходимости заменить")),
            ]:
                reply = engine.answer(report, self.pages, question)
                self.assertEqual([(p["doc_id"], p["pdf_page"]) for p in reply["sources"]], [("zmz409-rk", 107)])
                for fact in facts:
                    self.assertIn(fact, reply["text"])
            wrong = engine.answer(report, self.pages, "Почему шумит цепь ГРМ неизвестной лебёдки?")
            self.assertEqual((wrong["mode"], wrong["sources"]), ("abstain", []))
            with patch("engine._select_with_model", return_value=[]):
                reason = engine.answer(report, self.pages, "Почему шумит цепь ГРМ?")
                self.assertIn("удлинение цепи", reason["text"])
                self.assertEqual([p["pdf_page"] for p in reason["sources"]], [107])

    def test_valve_adjustment_conditions_keep_the_document_and_operation_together(self):
        cases = {
            "ЯМЗ-536": [("ymz536-re", 173, "не раньше чем через один час")],
            "ЯМЗ-236М2": [("ymz236-re", 31, "«менее чем через 15 минут»"),
                          ("ymz236-rk", 276, "не ранее чем через 15 минут")],
            "ЗМЗ-5234.10": [("zmz5234-rk", 20, "15–20 °C")],
            "ЗМЗ-40904.10": [("zmz409-rk", 44, "гидротолкатели")],
            "ЗМЗ-40905.10": [("zmz409-rk", 44, "гидротолкатели")],
        }
        for model, expected in cases.items():
            report = dict(self.report, engine_model=model, anomaly_type="F02")
            history = []
            for question in ("Через сколько после остановки можно регулировать клапаны?",
                             "На холодную или на горячую проверять зазоры клапанов?",
                             "А на прогретом?", "А сколько ждать?", "Через сколько минут после остановки двигателя?"):
                with self.subTest(model=model, question=question):
                    reply = engine.answer(report, self.pages, question, history)
                    self.assertEqual([(p["doc_id"], p["pdf_page"]) for p in reply["sources"]],
                                     [(doc, page) for doc, page, _ in expected])
                    paragraphs = reply["text"].split("\n\n")
                    self.assertEqual(len(paragraphs), len(expected) + int(model == "ЯМЗ-236М2"))
                    for i, (_, _, value) in enumerate(expected):
                        self.assertIn(value, paragraphs[i])
                        self.assertTrue(paragraphs[i].endswith(f"[{i+1}]"))
                    if model == "ЯМЗ-236М2":
                        self.assertIn("при обслуживании", paragraphs[0])
                        self.assertIn("приёмо-сдаточных испытаниях", paragraphs[1])
                        self.assertIn("противоречие", paragraphs[2])
                        self.assertIn("на холодном двигателе", paragraphs[2])
                    history.append({"question": question, **reply})
            citation = engine.answer(report, self.pages, "Откуда это?", history)
            self.assertEqual(citation["sources"], reply["sources"])

    def test_temperature_followup_requires_a_valve_context(self):
        cold = "При какой температуре проверяют зазоры клапанов?"
        report = self.report
        q = "Какая температура открытия клапана термостата?"
        thermostat = engine.answer(report, self.pages, q)
        self.assertEqual([p["pdf_page"] for p in thermostat["sources"]], [123])
        history = [{"question": q, **thermostat}]
        ambiguous = engine.answer(report, self.pages, "А на горячую?", history)
        self.assertEqual((ambiguous["text"], ambiguous["sources"]), (engine.CLARIFY_CONDITIONS, []))
        history.append({"question": "А на горячую?", **ambiguous})
        for component in ("Клапаны", "Для регулировки клапанов"):
            clarified = engine.answer(report, self.pages, component, history)
            self.assertEqual(clarified, engine.answer(report, self.pages, cold))
        for question in ("Какая температура двигателя?", "А на прогретом?"):
            self.assertEqual(engine.answer(report, self.pages, question)["sources"], [])
        for question in (cold[:-1] + " у ЯМЗ-650?", "На горячем двигателе можно регулировать клапан компрессора?",
                         "Какая температура выпускного клапана?", "Через сколько после остановки остывают клапаны?"):
            self.assertEqual(engine.answer(report, self.pages, question)["sources"], [])
        failed = engine.answer(dict(report, status="check_failed"), self.pages, cold)
        self.assertEqual((failed["text"], failed["sources"]), (engine.REPEAT, []))
        size = engine.answer(report, self.pages, "Какой зазор клапанов на холодном двигателе?")
        self.assertIn("0,30–0,40 мм", size["text"])
        explicit = engine.answer(report, self.pages, "А на горячую?", [{"question": "Какой зазор?", **size}])
        self.assertIn("один час", explicit["text"])

    def test_normal_is_a_distinct_instruction(self):
        self.report["status"] = "normal"
        a = engine.analyze(self.report, self.pages)
        self.assertEqual(a["severity"], "normal")
        self.assertEqual(a["actions"], [engine.CONTINUE])
        self.assertFalse(a["sources"])
        self.assertTrue(engine.localize(a, "tg")["steps"][0]["translated"])

    def test_untranslated_material_remains_byte_identical(self):
        answer = {"text": "Новый и неизвестный допуск 0,50–0,65 мм [1]", "sources": self.pages[:1]}
        res = engine.localize_answer(answer, "hi")
        self.assertEqual(res["text"], answer["text"])
        self.assertEqual(res["translation"]["status"], "original")
        self.assertIs(res["sources"], answer["sources"])
        with self.assertRaises(ValueError):
            engine.localize_answer(answer, "sv")

    def test_fixed_questions_retain_manual_and_numbers(self):
        for i, lang in enumerate(("tg", "uz", "hi")):
            foreign = PROMPTS["Какой должен быть зазор?"][i]
            r = engine.answer(self.report, self.pages, foreign)
            translated = engine.localize_answer(r, lang)
            self.assertEqual(translated["translation"]["status"], "translated")
            self.assertEqual(re.findall(r"\d+[,.]\d+", translated["text"]),
                             re.findall(r"\d+[,.]\d+", r["text"]))
            self.assertEqual([p["pdf_page"] for p in translated["sources"]], [173])

    def test_documents_are_selected_for_each_engine(self):
        expected = {
            "ЯМЗ-236М2": (68, "430–470"), "ЯМЗ-536": (320, "135±15"),
            "ЗМЗ-5234.10": (137, "98–107,8"), "ЗМЗ-40904.10": (230, "98–107,9"),
            "ЗМЗ-40905.10": (230, "98–107,9"),
        }
        for model, (pdf_page, value) in expected.items():
            with self.subTest(model=model):
                report = dict(self.report, engine_model=model)
                a = engine.answer(report, self.pages, "Какой момент затяжки крышек коренных подшипников?")
                self.assertIn(value, a["text"])
                self.assertIn(pdf_page, [s["pdf_page"] for s in a["sources"]])
                self.assertTrue(all(s["model"] == model for s in a["sources"]))

    def test_belt_deflection_uses_the_correct_drive_and_load(self):
        cases = (
            ("ЯМЗ-236М2", 28, ("40 Н", "7–12 мм")),
            ("ЯМЗ-536", 104, ("автоматического натяжителя", "остановленном двигателе")),
            ("ЗМЗ-40904.10", 99, ("40904.1000400-21", "40904.1000400-31", "14 ± 1 мм", "78,5 Н")),
            ("ЗМЗ-40905.10", 60, ("автоматический механизм",)),
        )
        q = "Какой прогиб ремня привода водяного насоса?"
        for model, page, expected in cases:
            with self.subTest(model=model):
                report = dict(self.report, engine_model=model, anomaly_type="F04", anomaly_title="Ремённый привод агрегатов")
                reply = engine.answer(report, self.pages, q)
                self.assertIn(page, [p["pdf_page"] for p in reply["sources"]])
                for fragment in expected:
                    self.assertIn(fragment, reply["text"])
                if model != "ЗМЗ-40904.10":
                    self.assertNotIn("14 ± 1", reply["text"])
                    self.assertNotIn(99, [p["pdf_page"] for p in reply["sources"]])
        unknown = engine.answer(dict(self.report, engine_model="ЗМЗ-5234.10"), self.pages, q)
        self.assertEqual((unknown["mode"], unknown["sources"]), ("abstain", []))

    def test_shared_manual_raw_excerpt_cannot_drop_the_build_qualifier(self):
        body = "Прогиб ремня водяного насоса в пределах 14 ± 1 мм."
        self.assertFalse(corpus._applicable_excerpt("zmz409-rk", 99, body, corpus.words("прогиб ремня")))
        mixed = body + "\nСистема подачи топлива\nЗапрещается отсоединение подающего топливопровода."
        snippet = corpus._applicable_excerpt("zmz409-rk", 99, mixed, corpus.words("топливопровода"))
        self.assertIn("топливопровода", snippet)
        self.assertNotIn("14 ± 1", snippet)

    def test_empty_model_selection_only_uses_matching_authored_belt_facts(self):
        report = dict(self.report, engine_model="ЗМЗ-40905.10", anomaly_type="F04", anomaly_title="Ремённый привод агрегатов")
        with patch("engine._select_with_model", return_value=[]):
            for question, page in [("Чем это опасно?", 105), ("Какие проверки провести?", 98),
                                   ("Какой прогиб ремня привода водяного насоса?", 60)]:
                reply = engine.answer(report, self.pages, question)
                self.assertEqual(reply["mode"], "retrieval")
                self.assertIn(page, [p["pdf_page"] for p in reply["sources"]])
            for question in ("Какой прогиб ремня неизвестного насоса?", "Какой прогиб ремня для ЯМЗ-236М2?"):
                self.assertEqual(engine.answer(report, self.pages, question)["sources"], [])
            no_risk = engine.answer(dict(report, engine_model="ЯМЗ-536"), self.pages, "Чем это опасно?")
            self.assertEqual((no_risk["mode"], no_risk["sources"]), ("abstain", []))

    def test_unspecified_clearance_uses_the_current_component_across_the_fleet(self):
        specs = {
            ("ЯМЗ-236М2", "F01"): (31, "0,25–0,30"), ("ЯМЗ-536", "F01"): (173, "0,30–0,40"),
            ("ЗМЗ-5234.10", "F01"): (21, "0,20–0,30"), ("ЗМЗ-40905.10", "F01"): (44, "беззазорный контакт"),
            ("ЗМЗ-5234.10", "F12"): (65, "0,85–1,0"), ("ЗМЗ-40905.10", "F12"): (77, "0,70–0,85"),
            ("ЗМЗ-40904.10", "F12"): (77, "0,70–0,85"),
        }
        for vehicle in neuro_api.fleet():
            model = vehicle["engine_model"]
            for session in vehicle["sessions"]:
                with self.subTest(model=model, check=session["session_id"]):
                    report = dict(session, engine_model=model)
                    reply = engine.answer(report, self.pages, "Какой должен быть зазор?")
                    expected = specs.get((model, session["anomaly_type"]))
                    if session["status"] == "check_failed":
                        self.assertEqual((reply["text"], reply["sources"]), (engine.REPEAT, []))
                    elif engine.verdict_status(report) == "model_mismatch":
                        self.assertEqual((reply["mode"], reply["sources"]), ("abstain", []))
                        self.assertIn("Расхождение данных", reply["text"])
                    elif expected:
                        page, evidence = expected
                        self.assertEqual([(s["model"], s["pdf_page"]) for s in reply["sources"]], [(model, page)])
                        self.assertIn(evidence, reply["text"])
                        if page == 21:
                            self.assertIn("впускных клапанов цилиндров 1 и 8 и выпускных цилиндров 4 и 5", reply["text"])
                            self.assertIn("0,15–0,20 мм", reply["text"])
                    else:
                        self.assertEqual((reply["text"], reply["sources"]), (engine.CLARIFY_GAP, []))

    def test_gap_followup_uses_the_last_cited_component(self):
        report = dict(self.report, engine_model="ЗМЗ-40905.10")
        first = engine.answer(report, self.pages, "Какой зазор между электродами свечей?")
        follow = engine.answer(report, self.pages, "А зазор какой?", history=[{"role": "assistant", **first}])
        self.assertEqual([p["pdf_page"] for p in follow["sources"]], [77])
        self.assertIn("0,70–0,85", follow["text"])

    def test_incompatible_mock_codes_abstain(self):
        for model, code, title in [("ЯМЗ-536", "F12", "Зажигание"),
                                   ("ЗМЗ-5234.10", "F08", "Дизельная топливоподача")]:
            with self.subTest(model=model):
                report = dict(self.report, engine_model=model, anomaly_type=code, anomaly_title=title)
                a = engine.analyze(report, self.pages)
                self.assertFalse(a["sources"])
                self.assertFalse(a["causes"])

    def test_named_engine_rod_fastener_and_source_followup(self):
        examples = {
            "ЯМЗ-236М2": (250, "200–220"), "ЯМЗ-536": (325, "115±2°"),
            "ЗМЗ-5234.10": (137, "66,6–73,5"), "ЗМЗ-40904.10": (230, "30±3"),
            "ЗМЗ-40905.10": (230, "90±5°"),
        }
        for model, (physical_page, value) in examples.items():
            with self.subTest(model=model):
                report = dict(self.report, engine_model=model)
                question = f"Какой момент затяжки шатунных болтов для {model}?"
                first = engine.answer(report, self.pages, question)
                self.assertIn(value, first["text"])
                self.assertEqual([s["pdf_page"] for s in first["sources"]], [physical_page])
                if model == "ЗМЗ-5234.10":
                    self.assertIn("гаек крепления крышек шатунов", first["text"])
                    self.assertIn("самого шатунного болта", first["text"])
                if model in ("ЗМЗ-40904.10", "ЗМЗ-40905.10"):
                    self.assertRegex(first["text"], r"406\.1004045-01[^.]+66,6–73,5")
                    self.assertRegex(first["text"], r"409051\.1004045-00[^.]+30±3[^.]+90±5°")
                follow = engine.answer(report, self.pages, "Откуда это?", history=[{"question": question, **first}])
                self.assertEqual(follow["sources"], first["sources"])
                self.assertIn(f"PDF с. {physical_page}", follow["text"])
        mismatch = engine.answer(self.report, self.pages, "Какой момент затяжки шатунных болтов для ЗМЗ-5234.10?")
        self.assertEqual(mismatch["mode"], "abstain")

    def test_catalog_number_selects_only_the_matching_rod_and_assembly_conditions(self):
        first_question = "Какой момент затяжки шатунных болтов?"
        for model in ("ЗМЗ-40904.10", "ЗМЗ-40905.10"):
            report = dict(self.report, engine_model=model)
            first = engine.answer(report, self.pages, first_question)
            history = [{"question": first_question, **first}]
            for part, value, other, angle in [("406.1004045-01", "66,6–73,5", "30±3", False),
                                               ("409051.1004045‑00", "30±3", "66,6–73,5", True)]:
                with self.subTest(model=model, part=part):
                    question = f"А для {part}?"
                    with patch("engine._select_with_model", return_value=[]):
                        reply = engine.answer(report, self.pages, question, history)
                    self.assertEqual([(p["doc_id"], p["pdf_page"]) for p in reply["sources"]], [("zmz409-rk", 230)])
                    for passage in (reply["text"], reply["sources"][0]["text"]):
                        self.assertIn(value, passage)
                        self.assertNotIn(other, passage)
                        self.assertEqual("90±5°" in passage, angle)
                        self.assertEqual("трёх использований" in passage, angle)
                    history.append({"question": question, **reply})
                    repeat = engine.answer(report, self.pages, "А момент затяжки?", history)
                    self.assertEqual(repeat["text"], reply["text"])
                    self.assertEqual(engine.answer(report, self.pages, "Откуда это?", history)["sources"], reply["sources"])
            both = engine.answer(report, self.pages, "Какой момент затяжки для 406.1004045-01 и 409051.1004045-00?")
            self.assertIn("66,6–73,5", both["text"])
            self.assertIn("30±3", both["text"])

    def test_unverified_part_and_engine_combinations_never_supply_a_torque(self):
        report = dict(self.report, engine_model="ЗМЗ-40905.10")
        for model, part in [(report["engine_model"], part) for part in (
                "406.1004045", "406.1004045-99", "406-1004045-99", "406.1004045-01А",
                "406.1004045-011", "406.1004045-01/99", "406.1004045-01 и 409051.1004045-99")] + [
                    ("ЯМЗ-536", "406.1004045-01"), ("ЗМЗ-5234.10", "409051.1004045-00")]:
            with self.subTest(model=model, part=part):
                reply = engine.answer(dict(report, engine_model=model), self.pages, f"Какой момент затяжки шатунных болтов для {part}?")
                self.assertEqual((reply["mode"], reply["sources"]), ("abstain", []))
        broad = engine.answer(report, self.pages, "Какой момент затяжки шатунных болтов?")
        for part, expected in [("406.1004045-01", "66,6–73,5"), ("406.1004045-99", None)]:
            saved = [{"question": f"Какой момент затяжки для {part}?", **broad}]
            repeat = engine.answer(report, self.pages, "А момент затяжки?", saved)
            if expected:
                self.assertIn(expected, repeat["text"])
                self.assertNotIn("30±3", repeat["text"])
            else:
                self.assertEqual((repeat["mode"], repeat["sources"]), ("abstain", []))

    def test_catalog_number_limits_shared_belt_specification_to_documented_builds(self):
        for model, suffix, known in [("ЗМЗ-40904.10", "21", True), ("ЗМЗ-40904.10", "31", True),
                                     ("ЗМЗ-40904.10", "77", False), ("ЗМЗ-40905.10", "21", False)]:
            with self.subTest(model=model, suffix=suffix):
                report = dict(self.report, engine_model=model, anomaly_type="F04")
                q = f"Какой прогиб ремня водяного насоса для 40904.1000400-{suffix}?"
                reply = engine.answer(report, self.pages, q)
                if known:
                    self.assertEqual([p["pdf_page"] for p in reply["sources"]], [99])
                    self.assertIn("14 ± 1 мм", reply["text"])
                    self.assertIn("78,5 Н", reply["text"])
                else:
                    self.assertEqual((reply["mode"], reply["sources"]), ("abstain", []))

    def test_spoken_torque_questions_preserve_the_fastener_and_engine(self):
        pairs = (
            ("Каким моментом затягивать крышки коренных подшипников?",
             "Какой момент затяжки крышек коренных подшипников?"),
            ("Подскажите, каким моментом тянуть шатунные болты?",
             "Какой момент затяжки шатунных болтов?"),
        )
        for model in ("ЯМЗ-236М2", "ЯМЗ-536", "ЗМЗ-5234.10", "ЗМЗ-40904.10", "ЗМЗ-40905.10"):
            report = dict(self.report, engine_model=model)
            for question, reference in pairs:
                with self.subTest(model=model, question=question):
                    expected = engine.answer(report, self.pages, reference)
                    self.assertTrue(expected["sources"])
                    self.assertEqual(engine.answer(report, self.pages, question), expected)
        for question in ("До какого момента затянуть болты неизвестного агрегата?",
                         "С каким моментом нужно затянуть болты клапанной крышки?",
                         "Каким моментом тянуть шатунные болты для ЗМЗ-5234.10?"):
            with self.subTest(question=question):
                result = engine.answer(self.report, self.pages, question)
                self.assertEqual((result["mode"], result["sources"]), ("abstain", []))

    def test_source_followup_after_refusal_does_not_cite_older_answer(self):
        first = engine.answer(self.report, self.pages, "Какой зазор на впуске?")
        history = [{"role": "assistant", **first}, {"role": "assistant", "sources": []}]
        follow = engine.answer(self.report, self.pages, "На какой странице?", history=history)
        self.assertEqual((follow["mode"], follow["sources"]), ("abstain", []))

    def test_torque_clarification_follows_the_fastener_even_on_a_shared_pdf_page(self):
        for model in ("ЯМЗ-236М2", "ЯМЗ-536", "ЗМЗ-5234.10", "ЗМЗ-40904.10", "ЗМЗ-40905.10"):
            report = dict(self.report, engine_model=model)
            with self.subTest(model=model):
                first = engine.answer(report, self.pages, "Каким моментом затягивать?")
                self.assertEqual((first["text"], first["sources"]), (engine.CLARIFY_TORQUE, []))
                history = [{"role": "assistant", **first}]
                for reply, card in (("Шатунные болты", "N02"), ("А для крышек коренных подшипников?", "N01")):
                    specific = engine.answer(report, self.pages, reply, history)
                    self.assertEqual({p["fault_code"] for p in specific["sources"]}, {card})
                    history.append({"role": "assistant", **specific})
                    with patch("engine._select_with_model", side_effect=AssertionError("repeat uses the cited specification")):
                        again = engine.answer(report, self.pages, "А момент затяжки?", history)
                    self.assertEqual((again["text"], again["sources"]), (specific["text"], specific["sources"]))
                    history.append({"role": "assistant", **again})
                for question in ("Каким моментом затягивать гайки?", "А для болтов неизвестного узла?",
                                 "Какой момент затяжки для УМЗ-4216?"):
                    result = engine.answer(report, self.pages, question, history)
                    self.assertEqual((result["mode"], result["sources"]), ("abstain", []))
                history.append({"role": "assistant", **result})
                self.assertEqual(engine.answer(report, self.pages, "Какой момент затяжки?", history)["text"], engine.CLARIFY_TORQUE)

    def test_unqualified_torque_does_not_override_failed_recording_or_mix_cards(self):
        generic = "Какой момент затяжки болтов крепления?"
        self.assertEqual(engine.answer(dict(self.report, status="check_failed"), self.pages, generic)["text"], engine.REPEAT)
        for lang in ("tg", "uz", "hi"):
            result = engine.localize_answer(engine.answer(self.report, self.pages, generic), lang)
            self.assertEqual((result["translation"]["status"], result["sources"]), ("translated", []))
        mixed = []
        for fastener in ("шатунных болтов", "крышек коренных подшипников"):
            result = engine.answer(self.report, self.pages, "Какой момент затяжки " + fastener + "?")
            mixed.extend(result["sources"])
        reply = engine.answer(self.report, self.pages, "А каким моментом тянуть?", [{"role": "assistant", "sources": mixed}])
        self.assertEqual((reply["text"], reply["sources"]), (engine.CLARIFY_TORQUE, []))

    def test_recirculation_on_5234_can_be_documented(self):
        report = dict(self.report, engine_model="ЗМЗ-5234.10", anomaly_type="F11",
                      anomaly_title="Система рециркуляции отработавших газов")
        result = engine.analyze(report, self.pages)
        self.assertEqual([p["pdf_page"] for p in result["sources"]], [50])
        self.assertIn("1700 об/мин", result["actions"][0])
        self.assertIn("расход топлива", result["risks"][0])

    def test_nested_custom_diagnosis_and_vehicle(self):
        report = {"автомобиль": {"id": "A1"}, "record": {"engine_model": "ЯМЗ-536",
                  "диагноз": {"описание": "Стук клапанного механизма"}}}
        a = engine.analyze(report, self.pages)
        self.assertEqual(a["vehicle_id"], "A1")
        self.assertEqual(a["diagnosis"], "Стук клапанного механизма")
        self.assertTrue(a["sources"])
        english = {"vehicle_id": 19, "engine_model": "ЯМЗ-536",
                   "diagnosis": {"result": {"text": "Valve train knock"}}}
        b = engine.analyze(english, self.pages)
        self.assertEqual(b["diagnosis"], "Valve train knock")
        self.assertIn(215, [p["pdf_page"] for p in b["sources"]])
