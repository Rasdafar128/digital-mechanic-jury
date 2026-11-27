import copy
import unittest

from evaluation.compare_model import APPROVED_COOLING_RULE, CASES, exit_code, grade


class EvidenceGrading(unittest.TestCase):
    def setUp(self):
        self.case = next(case for case in CASES if case.patterns)
        self.model = "ЯМЗ-536"
        self.claim = "Впуск: 0,30–0,40 мм. Выпуск: 0,40–0,50 мм."
        self.page = {"model": self.model, "doc_id": "ymz536-re", "source": "536.3902150 РЭ, 2016",
                     "pdf_page": 173, "url": "/manuals/ymz536-re.pdf#page=173", "text": self.claim}
        self.answer = {"mode": "model", "tool": "manual", "sources": [self.page], "text": self.claim + " [1]"}

    def test_live_reference_requires_the_model_edition_page_and_citation(self):
        self.assertEqual(grade(self.case, self.model, self.answer, through_api=True), "grounded_answer")
        for change in ({"model": "ЯМЗ-236М2"}, {"source": "536.3902150 РЭ, 2001"}, {"doc_id": "ymz536-rk"},
                       {"pdf_page": 172}, {"url": "/manuals/ymz536-re.pdf#page=172"}):
            with self.subTest(change=change):
                response = dict(self.answer, sources=[dict(self.page, **change)])
                self.assertEqual(grade(self.case, self.model, response, through_api=True), "incorrect_source")
        for suffix in ("", " [0]", " [2]"):
            self.assertEqual(grade(self.case, self.model, dict(self.answer, text=self.claim + suffix)), "incorrect_source")

    def test_numbers_must_belong_to_the_right_component_and_every_claim_needs_evidence(self):
        inverted = "Впуск: 0,40–0,50 мм. Выпуск: 0,30–0,40 мм."
        response = dict(self.answer, text=inverted + " [1]", sources=[dict(self.page, text=inverted)])
        self.assertEqual(grade(self.case, self.model, response), "incorrect_fact")
        extra = dict(self.answer, text=self.answer["text"] + "\n\nИнтервал замены — 5000 км. [1]")
        self.assertEqual(grade(self.case, self.model, extra), "unsupported_claim")

    def test_two_operations_require_their_own_source_even_when_both_pages_are_listed(self):
        case = next(case for case in CASES if case.other_pages)
        model = "ЯМЗ-236М2"
        maintenance, acceptance = " ".join(case.facts), " ".join(case.other_pages[0][2])
        sources = [{"model": model, "source": "236-3902150-Б РЭ, 2010", "doc_id": "ymz236-re", "pdf_page": 31, "text": maintenance},
                   {"model": model, "source": "236.01.01 РК, 2014", "doc_id": "ymz236-rk", "pdf_page": 276, "text": acceptance}]
        conclusion = "\n\n" + APPROVED_COOLING_RULE + " [1] [2]"
        claims = f"{maintenance} [1]\n\n{acceptance} [2]"
        answer = {"mode": "retrieval", "sources": sources, "text": claims + conclusion}
        self.assertEqual(grade(case, model, answer), "grounded_answer")
        for wrong in ("", conclusion.replace("не подтверждает", "подтверждает"),
                      conclusion + "\n\nПоддерживайте давление 900 кПа. [1]", conclusion.replace(" [1] [2]", " [2]")):
            self.assertNotEqual(grade(case, model, dict(answer, text=claims + wrong)), "grounded_answer")
        answer["sources"] = list(reversed(sources))
        self.assertEqual(grade(case, model, answer), "incorrect_source")
        answer["text"] = f"{maintenance} [2]\n\n{acceptance} [1]" + conclusion
        self.assertEqual(grade(case, model, answer), "grounded_answer")

    def test_distinguishes_missed_answers_false_answers_and_unavailable_gpu(self):
        abstain = next(case for case in CASES if case.mode == "abstain")
        self.assertEqual(grade(abstain, self.model, self.answer), "unsupported_answer")
        empty = {"mode": "abstain", "sources": [], "text": ""}
        self.assertEqual(grade(self.case, self.model, empty), "missed_answer")
        self.assertEqual(grade(abstain, self.model, empty), "incorrect_response")
        result = {"observations": {"stand": [{"pass": True}]}, "summary": {"stand": {"routes": {"model_selected": 1}}}}
        self.assertEqual(exit_code(result, "stand"), 0)
        failed = copy.deepcopy(result)
        failed["observations"]["stand"][0]["pass"] = False
        self.assertEqual(exit_code(failed, "stand"), 1)
        result["summary"]["stand"]["routes"] = {"local_fallback": 1}
        self.assertEqual(exit_code(result, "stand"), 2)
