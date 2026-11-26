"""Exercise the HTTP handler over in-memory streams with real SQLite transactions."""
import io
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from unittest.mock import patch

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

    def test_concurrent_drafts_share_a_single_id(self):
        path = self.setup_case() + "/draft"
        owner = self.cookie.split("=")[1]
        barrier = threading.Barrier(5)
        def make(_):
            barrier.wait()
            return dispatch("POST", path, {}, owner)[1]["ticket"]["id"]
        with ThreadPoolExecutor(max_workers=5) as pool:
            self.assertEqual(len(set(pool.map(make, range(5)))), 1)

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

    def test_video_seek_requests(self):
        status, prefix = self.call("GET", "/demo/demo.mp4", extra_headers="Range: bytes=0-15\r\n")
        self.assertEqual(status, 206)
        self.assertEqual(len(prefix), 16)
        self.assertEqual(prefix[4:8], b"ftyp")
        status, _ = self.call("GET", "/demo/demo.mp4", extra_headers="Range: bytes=999999999-\r\n")
        self.assertEqual(status, 416)

    def test_static_and_health(self):
        for path in ["/", "/style.css", "/economics/", "/economics/model.js", "/economics/view.js",
                     "/economics/economics.css", "/api/health"]:
            self.assertEqual(self.call("GET", path)[0], HTTPStatus.OK, path)
        self.assertEqual(self.call("GET", "/server.py")[0], 404)
