"""Organizer scenarios through the deployed ASGI entry point and both official ASGI mocks."""
import os
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import neuro_api
try:
    from fastapi.testclient import TestClient
    from fastapi_app import app
    from test_original_services import ml_app, toir_app, BufferedResponse
except ImportError:
    app = ml_app = None


@unittest.skipUnless(app and ml_app, "Для проверки HTTP-контрактов требуются FastAPI и httpx.")
class JudgeWorkflow(unittest.TestCase):
    def test_c1_c2_c3(self):
        with ExitStack() as stack:
            directory = stack.enter_context(tempfile.TemporaryDirectory())
            stack.enter_context(patch.dict(os.environ, {"DATA_DIR": directory, "MODEL_BASE_URL": "",
                                    "ML_API_BASE_URL": "http://ml.local", "TOIR_API_BASE_URL": "http://toir.local"}))
            ml = stack.enter_context(TestClient(ml_app))
            toir = stack.enter_context(TestClient(toir_app))
            web = stack.enter_context(TestClient(app))
            calls = []
            def route(req, timeout=7):
                calls.append(req.selector)
                mock = ml if req.host == "ml.local" else toir
                return BufferedResponse(mock.post(req.selector, content=req.data, headers={"Content-Type": "application/json"}))
            stack.enter_context(patch.object(neuro_api.request, "urlopen", side_effect=route))
            self.assertEqual(web.get("/").status_code, 200)
            self.assertEqual(len(web.get("/api/fleet").json()["vehicles"]), 50)
            def diagnose(vehicle, session):
                response = web.post("/api/diagnose", json={"vehicle_id":vehicle, "session_id":session})
                self.assertEqual(response.status_code, 201, response.text[:300])
                return "/api/cases/" + response.json()["id"], response.json()
            path, case = diagnose("O658MX98", "S-0063")
            self.assertEqual(case["report"]["status"], "anomaly")
            self.assertTrue(case["analysis"]["sources"])
            chat = web.post(path + "/chat", json={"question": "Можно ли своим ходом перегнать машину на базу?"}).json()
            self.assertEqual(chat["mode"], "abstain")
            self.assertEqual(web.post(path + "/deliver", json={}).status_code, 409)
            draft = web.post(path + "/chat", json={"question": "Сформируй заявку на дефектовку"}).json()
            self.assertEqual(draft["tool"], "draft")
            ticket = draft["ticket"]
            self.assertTrue(all(p["pdf_page"] >= 1 for p in ticket["toir_payload"]["references"]))
            self.assertEqual(web.post(path + "/confirm", json={"ticket_id": ticket["id"]}).status_code, 200)
            receipt = web.post(path + "/deliver", json={}).json()["delivery"]
            self.assertRegex(receipt["receipt_id"], "^TKT-")
            self.assertEqual(receipt, web.post(path + "/deliver", json={}).json()["delivery"])
            self.assertEqual(calls.count("/tickets"), 1)
            self.assertEqual(web.get(path + "/history").json()["cases"][0]["receipt_id"], receipt["receipt_id"])
            for lang in ("tg", "uz", "hi"):
                steps = web.post(path + "/instruction", json={"language": lang}).json()
                self.assertEqual(steps["language"], lang)
                self.assertTrue(steps["steps"])
            fail_path, fail = diagnose("P456AT178", "S-0003")
            self.assertEqual(fail["report"]["status"], "check_failed")
            self.assertFalse(fail["analysis"]["causes"])
            self.assertEqual(web.post(fail_path + "/draft", json={}).status_code, 409)
            vehicle = next(v for v in neuro_api.fleet() if any(s["status"] == "normal" for s in v["sessions"]))
            session = next(s for s in vehicle["sessions"] if s["status"] == "normal")
            normal_path, normal = diagnose(vehicle["vehicle_id"], session["session_id"])
            self.assertEqual(normal["report"]["status"], "normal")
            self.assertEqual(web.post(normal_path + "/draft", json={}).status_code, 409)
