"""Exercise the HTTP handler over in-memory streams with real SQLite transactions."""
import io
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.client import IncompleteRead
from urllib.error import HTTPError
from unittest.mock import patch

import neuro_api
from server import Handler, dispatch


class MemoryConnection:
    def __init__(self, wire):
        self.input = io.BytesIO(wire)
        self.output = io.BytesIO()

    def makefile(self, *args):
        return self.input

    def sendall(self, data):
        self.output.write(data)


class Workflow(unittest.TestCase):
    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        env = patch.dict(os.environ, {"DATA_DIR": store.name, "MODEL_BASE_URL": "", "MANUALS_FILE": ""})
        env.start()
        self.addCleanup(env.stop)
        self.cookie = ""

    def call(self, method, path, payload=None, cookie=None, extra_headers=""):
        body = json.dumps(payload).encode() if payload is not None else b""
        wire = (f"{method} {path} HTTP/1.0\r\nHost: example.test\r\nCookie: "
                f"{self.cookie if cookie is None else cookie}\r\nContent-Type: application/json\r\n"
                f"{extra_headers}Content-Length: {len(body)}\r\n\r\n").encode() + body
        socket = MemoryConnection(wire)
        with patch.object(Handler, "log_message"):
            Handler(socket, ("local", 0), object())
        headers, body = socket.output.getvalue().split(b"\r\n\r\n", 1)
        lines = headers.decode().splitlines()
        fields = dict(h.split(": ", 1) for h in lines[1:])
        if cookie is None and "Set-Cookie" in fields:
            self.cookie = fields["Set-Cookie"].split(";")[0]
        return int(lines[0].split()[1]), json.loads(body) if "application/json" in fields.get("Content-Type", "") else body

    def setup_case(self):
        _, demo = self.call("GET", "/api/demo")
        status, case = self.call("POST", "/api/cases", demo)
        self.assertEqual(status, 201)
        return "/api/cases/" + case["id"]

    def test_workflow_is_persistent_and_owner_scoped(self):
        case = self.setup_case()
        self.assertEqual(self.call("GET", case, cookie="")[0], 404)
        self.assertEqual(self.call("GET", case + "/ticket.json")[0], 409)
        _, reply = self.call("POST", case + "/chat", {"question": "Какие зазоры у клапанов?"})
        self.assertIn(172, [p["page"] for p in reply["sources"]])
        _, data = self.call("POST", case + "/draft", {})
        ticket = data["ticket"]
        self.assertEqual(ticket["status"], "draft")
        self.assertEqual(self.call("POST", case + "/confirm", {"ticket_id": "wrong"})[0], 409)
        for _ in range(2):
            status, data = self.call("POST", case + "/confirm", {"ticket_id": ticket["id"]})
            self.assertEqual(status, 200)
            self.assertEqual(data["ticket"]["status"], "confirmed")
        _, exported = self.call("GET", case + "/ticket.json")
        self.assertEqual(exported["body"]["case_id"], case.rsplit("/", 1)[1])
        _, reopened = self.call("GET", case)
        self.assertEqual(reopened["ticket"], exported)
        self.assertEqual(len(reopened["messages"]), 1)

    def test_low_confidence_case_cannot_send_and_old_analysis_is_reevaluated(self):
        from contextlib import closing
        from server import connect
        status, case = self.call("POST", "/api/diagnose", {"vehicle_id": "P227BB78", "session_id": "S-0117"})
        self.assertEqual(status, 201)
        path = "/api/cases/" + case["id"]
        self.assertTrue(case["analysis"]["repeat_required"])
        with closing(connect()) as db, db:
            old = dict(case["analysis"], ticket_block_reason=None)
            old.pop("repeat_required")
            db.execute("UPDATE cases SET analysis=? WHERE id=?", (json.dumps(old), case["id"]))
        self.assertTrue(self.call("GET", path)[1]["analysis"]["repeat_required"])
        for action in ("/draft", "/confirm", "/deliver"):
            status, reply = self.call("POST", path + action, {"acknowledge_warning": True, "urgency": "high"})
            self.assertEqual(status, 409)
            self.assertIn("0,50", reply["error"])

    def test_concurrent_drafts_share_a_single_id(self):
        path = self.setup_case() + "/draft"
        owner = self.cookie.split("=")[1]
        barrier = threading.Barrier(5)
        def make(_):
            barrier.wait()
            return dispatch("POST", path, {}, owner)[1]["ticket"]["id"]
        with ThreadPoolExecutor(max_workers=5) as pool:
            self.assertEqual(len(set(pool.map(make, range(5)))), 1)

    def test_token_usage_is_per_turn_and_survives_reopening(self):
        _, case = self.call("POST", "/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0063"})
        path = "/api/cases/" + case["id"]
        def ask():
            status, answer = self.call("POST", path + "/chat", {"question": "Какой зазор на впуске?"})
            self.assertEqual(status, 200)
            return answer["model_calls"]
        def reply(content, usage):
            data = {"choices": [{"message": {"content": content}}], "usage": usage}
            return io.BytesIO(json.dumps(data).encode())

        self.assertEqual(ask(), [])
        with patch.dict(os.environ, {"MODEL_BASE_URL": "http://test/v1", "MODEL_ID": "test",
                                     "MODEL_TOOL_ROUTING": "1"}):
            responses = [reply("manual", {"prompt_tokens": 18, "completion_tokens": 2}),
                         reply("[1]", {"prompt_tokens": 21, "completion_tokens": 4}),
                         reply("manual", None), reply("[1]", {"prompt_tokens": True, "completion_tokens": -5})]
            with patch("model_client.urlopen", side_effect=responses):
                complete = ask()
                incomplete = ask()
        self.assertEqual(complete, [{"stage": "routing", "prompt_tokens": 18, "completion_tokens": 2},
                                    {"stage": "evidence", "prompt_tokens": 21, "completion_tokens": 4}])
        self.assertEqual(incomplete, [{"stage": s, "prompt_tokens": None, "completion_tokens": None}
                                      for s in ("routing", "evidence")])
        history = self.call("GET", path)[1]["messages"]
        self.assertEqual([row["model_calls"] for row in history], [[], complete, incomplete])

    def test_vehicle_history_tracks_receipts_and_checks_by_vehicle_and_owner(self):
        def diagnose(vehicle, session):
            status, case = self.call("POST", "/api/diagnose", {"vehicle_id": vehicle, "session_id": session})
            self.assertEqual(status, 201)
            return "/api/cases/" + case["id"]

        def ask(path, question):
            status, reply = self.call("POST", path + "/chat", {"question": question})
            self.assertEqual((status, reply["tool"]), (200, "history"))
            return reply["text"]

        path = diagnose("O658MX98", "S-0063")
        ticket = self.call("POST", path + "/draft", {})[1]["ticket"]["id"]
        self.assertIn(ticket + " · черновик", ask(path, "Были ли заявки?"))
        self.call("POST", path + "/confirm", {"ticket_id": ticket, "acknowledge_warning": True})
        self.assertIn("подтверждена механиком", ask(path, "Покажи заявки"))
        receipt = self.call("POST", path + "/deliver", {})[1]["delivery"]["receipt_id"]
        earlier = diagnose("O658MX98", "S-0061")
        saved = ask(earlier, "Покажи квитанции")
        self.assertIn("S-0063 · " + ticket + " · зарегистрирована в ТОиР · " + receipt, saved)
        past = ask(earlier, "Что было на прошлой проверке?")
        self.assertIn("S-0060 · норма · индекс 0,36", past)
        self.assertNotIn("S-0062", past)
        self.assertNotIn("S-0063", past)
        self.assertIn("сбой записи · индекс не рассчитан", ask(path, "Покажи динамику проверок"))
        for vehicle, session in [("P456AT178", "S-0001"), ("O658MX98", "S-0063")]:
            if vehicle == "O658MX98":
                self.cookie = ""
            empty = ask(diagnose(vehicle, session), "Покажи предыдущие заявки")
            self.assertIn("по этой машине: 0", empty)
            self.assertNotIn(receipt, empty)

    def test_chat_compares_the_selected_report_only_to_an_earlier_check(self):
        def compare(session, question="Сравни с предыдущей проверкой", **updated):
            report = neuro_api.diagnose("O658MX98", session)
            with patch("neuro_api.diagnose", return_value={**report, **updated}):
                _, case = self.call("POST", "/api/diagnose", {"vehicle_id": "O658MX98", "session_id": session})
            status, reply = self.call("POST", "/api/cases/" + case["id"] + "/chat", {"question": question})
            self.assertEqual((status, reply["mode"], reply["tool"], reply["sources"]), (200, "history", "history", []))
            return reply["text"]

        first = compare("S-0060")
        self.assertIn("первая проверка", first)
        self.assertNotIn("S-0061", first)
        self.assertIn("вырос на 0,27", compare("S-0061"))
        self.assertIn("снизился на 0,16", compare("S-0061", anomaly_score=0.20))
        self.assertIn("не изменился", compare("S-0061", anomaly_score=0.36))
        self.assertIn("разными версиями", compare("S-0061", model_version="recalibrated"))
        for session in ("S-0062", "S-0063"):
            result = compare(session, "Как изменился индекс с прошлой проверки?")
            self.assertIn("нужны два измеренных индекса", result)
            self.assertIn("S-0062 · сбой записи · индекс не рассчитан", result)
        skipped = compare("S-0063", "Сравни эту проверку с предыдущей успешной проверкой")
        self.assertIn("S-0061", skipped)
        self.assertIn("вырос на 0,14", skipped)

    def test_model_outage_uses_local_sources_and_retries_on_the_next_question(self):
        _, case = self.call("POST", "/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0063"})
        path = "/api/cases/" + case["id"] + "/chat"
        question = {"question": "Какой зазор на впуске?"}
        def completion(text):
            return io.BytesIO(json.dumps({"choices": [{"message": {"content": text}}]}).encode())

        with patch.dict(os.environ, {"MODEL_BASE_URL": "http://test/v1", "MODEL_ID": "test", "MODEL_TOOL_ROUTING": "1"}):
            for failure in (TimeoutError(), IncompleteRead(b"short"),
                            HTTPError("http://test/v1", 503, "offline", {}, None),
                            HTTPError("http://test/v1", 429, "busy", {}, None)):
                with self.subTest(failure=str(failure)), patch("model_client.urlopen", side_effect=[
                    failure, completion("manual"), completion("[1]")
                ]) as send:
                    status, local = self.call("POST", path, question)
                    self.assertEqual((status, local["mode"], send.call_count), (200, "retrieval", 1))
                    self.assertEqual(local["model_calls"], [{"stage": "routing", "prompt_tokens": None,
                                                            "completion_tokens": None, "endpoint_unavailable": True}])
                    status, recovered = self.call("POST", path, question)
                    self.assertEqual((status, recovered["mode"], send.call_count), (200, "model", 3))
                    for result in (local, recovered):
                        self.assertEqual([p["pdf_page"] for p in result["sources"]], [173])
                        self.assertIn("0,30–0,40", result["text"])
            # A request-specific rejection does not establish that the endpoint is down.
            with patch("model_client.urlopen", side_effect=[
                HTTPError("http://test/v1", 400, "bad request", {}, None), completion("[1]")
            ]) as send:
                _, reply = self.call("POST", path, question)
                self.assertEqual((reply["mode"], send.call_count), ("model", 2))

    def test_norm_risk_and_source_follow_the_cited_manual(self):
        def dialogue(first):
            _, case = self.call("POST", "/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0063"})
            path = f"/api/cases/{case['id']}/chat"
            return [self.call("POST", path, {"question": q})[1]
                    for q in (first, "Почему это опасно?", "Откуда это?")]

        norm, risk, citation = dialogue("Какой тепловой зазор клапанов?")
        self.assertIn("0,30–0,40", norm["text"])
        self.assertIn("результат измерения", risk["text"])
        self.assertIn("Большой зазор", risk["text"])
        self.assertIn("износ", risk["text"])
        for result in (norm, risk, citation):
            self.assertEqual([p["pdf_page"] for p in result["sources"]], [173])

        for question in ("Какой момент затяжки шатунных болтов у ЗМЗ-5234.10?",
                         "Какой момент затяжки шатунных болтов?"):
            with self.subTest(question=question):
                _, risk, citation = dialogue(question)
                self.assertEqual((risk["mode"], risk["sources"]), ("abstain", []))
                self.assertEqual((citation["mode"], citation["sources"]), ("abstain", []))

    def test_unknown_model_is_not_matched_to_demo_manual(self):
        _, data = self.call("POST", "/api/cases", {"report": {"engine_model": "Other", "defect": "стук"}})
        self.assertEqual(data["analysis"]["sources"], [])
        self.assertEqual(self.call("POST", "/api/cases", {"report": {}, "pages": [123]})[0], 400)

    def test_mechanic_can_clarify_a_gap_after_a_translated_prompt(self):
        _, case = self.call("POST", "/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0060"})
        path = "/api/cases/" + case["id"] + "/chat"
        _, prompt = self.call("POST", path, {"question": "Какой нужен зазор?", "language": "uz"})
        self.assertEqual((prompt["mode"], prompt["sources"], prompt["translation"]["status"]), ("abstain", [], "translated"))
        _, norm = self.call("POST", path, {"question": "У клапанов"})
        self.assertIn("0,30–0,40", norm["text"])
        self.assertEqual([p["pdf_page"] for p in norm["sources"]], [173])

    def test_video_seek_requests(self):
        status, prefix = self.call("GET", "/demo/demo.mp4", extra_headers="Range: bytes=0-15\r\n")
        self.assertEqual(status, 206)
        self.assertEqual(len(prefix), 16)
        self.assertEqual(prefix[4:8], b"ftyp")
        status, _ = self.call("GET", "/demo/demo.mp4", extra_headers="Range: bytes=999999999-\r\n")
        self.assertEqual(status, 416)

    def test_static_and_health(self):
        for path in ["/", "/style.css", "/api/health", "/economics/request-cost.xlsx"]:
            self.assertEqual(self.call("GET", path)[0], HTTPStatus.OK, path)
        for path in ("/demo/", "/economics/"):
            self.assertEqual(self.call("GET", path)[0], HTTPStatus.PERMANENT_REDIRECT)
        status, description = self.call("GET", "/submission/solution.pdf", cookie="")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(description.startswith(b"%PDF-"))
        for path in ("/server.py", "/submission/solution.html", "/submission/plan.md"):
            self.assertEqual(self.call("GET", path)[0], HTTPStatus.NOT_FOUND, path)
