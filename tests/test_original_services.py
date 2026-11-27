"""Exercise the official FastAPI mocks and wire client in process, without a TCP listener."""

import os
import unittest
from contextlib import ExitStack
from io import BytesIO
from unittest.mock import patch

import neuro_api

try:
    from fastapi.testclient import TestClient

    with patch.dict(
        os.environ, {"MOCK_DATA_PATH": str(neuro_api.ROOT / "fixtures/vehicles.json")}
    ):
        from vendor.neurodvs.mock_ml.app import app as ml_app
        from vendor.neurodvs.mock_toir.app import app as toir_app
except ImportError:
    ml_app = toir_app = None


class BufferedResponse(BytesIO):
    def __init__(self, response):
        super().__init__(response.content)
        self.status = response.status_code


@unittest.skipUnless(
    ml_app is not None, "Требуются FastAPI, httpx и комплект НейроДВС."
)
class OfficialServices(unittest.TestCase):
    def test_all_ml_responses_and_ticket_through_real_asgi_apps(self):
        with ExitStack() as stack:
            ml = stack.enter_context(TestClient(ml_app))
            toir = stack.enter_context(TestClient(toir_app))
            env = {
                "ML_API_BASE_URL": "http://ml.local",
                "TOIR_API_BASE_URL": "http://toir.local",
            }
            stack.enter_context(patch.dict(os.environ, env))
            apps = {"ml.local": ml, "toir.local": toir}

            def dispatch(req, *, timeout, ticket):
                http = apps[req.host]
                response = http.post(
                    req.selector,
                    content=req.data,
                    headers={"Content-Type": "application/json"},
                )
                return BufferedResponse(response)

            stack.enter_context(
                patch.object(neuro_api, "_open_service", side_effect=dispatch)
            )
            for vehicle in neuro_api.fleet():
                for session in vehicle["sessions"]:
                    got = neuro_api.diagnose(
                        vehicle["vehicle_id"], session["session_id"]
                    )
                    expected = {
                        field: session[field] for field in neuro_api.DIAGNOSIS_FIELDS
                    }
                    self.assertEqual(
                        got, {**expected, "engine_model": vehicle["engine_model"]}
                    )
            ticket = {
                "vehicle_id": "O658MX98",
                "session_id": "S-0063",
                "anomaly_type": "F01",
                "conclusion": "Учебная проверка контракта.",
                "urgency": "medium",
                "operations": ["Проверка по руководству."],
                "spare_parts": [],
                "references": [{"manual": "536.3902150 РЭ", "pdf_page": 173}],
            }
            got = neuro_api.submit(ticket)
            self.assertRegex(got["ticket_id"], r"^TKT-[0-9]+$")
            self.assertEqual(got["status"], "created")
            self.assertEqual(
                ml.post(
                    "/diagnose", json={"vehicle_id": "??", "session_id": "??"}
                ).status_code,
                404,
            )
            self.assertEqual(
                toir.post("/tickets", json={"diagnosis": "прежнее поле"}).status_code,
                418,
            )
