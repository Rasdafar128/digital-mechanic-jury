import json
import os
import tempfile
import unittest
from unittest.mock import patch

import neuro_api as api

SAMPLE = {
    "vehicle_id": "M333YK47",
    "session_id": "S-0005",
    "anomaly_type": "F08",
    "conclusion": "Требуется проверка топливоподачи.",
    "urgency": "medium",
    "operations": ["Проверка мотористом"],
    "spare_parts": [],
    "references": [{"manual": "236-3902150-Б РЭ", "pdf_page": 1}],
}
ENV = {
    "MOCK_ML_URL": "",
    "ML_API_BASE_URL": "",
    "MOCK_TOIR_URL": "",
    "TOIR_API_BASE_URL": "",
}


class Contract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(
            os.environ, {**ENV, "MOCK_DATA_PATH": "", "DATA_DIR": tmp.name}
        )
        env.start()
        self.addCleanup(env.stop)

    def test_contract_examples(self):
        self.assertEqual(len(api.fleet()), 50)
        self.assertEqual(sum(len(x["sessions"]) for x in api.fleet()), 195)
        result = api.diagnose("M333YK47", "S-0005")
        self.assertEqual(
            (result["status"], result["anomaly_type"], result["confidence"]),
            ("anomaly", "F08", 0.73),
        )
        failed = api.diagnose("P456AT178", "S-0003")
        self.assertEqual(failed["status"], "check_failed")
        self.assertIsNone(failed["confidence"])
        self.assertEqual(api.diagnose("P456AT178", "S-0001")["status"], "normal")
        self.assertEqual(
            api.submit(SAMPLE), {"ticket_id": "TKT-0001", "status": "created"}
        )
        self.assertEqual(api.submit(SAMPLE)["ticket_id"], "TKT-0002")

    def test_reject_invalid_and_old_payloads(self):
        for payload, status in [
            (dict(SAMPLE, references=[]), 422),
            (dict(SAMPLE, session_id="unknown"), 404),
            (dict(SAMPLE, anomaly_type="F15"), 422),
            (dict(SAMPLE, references=[{"document": "x", "page": 6}]), 418),
        ]:
            with (
                self.subTest(status=status),
                self.assertRaises(api.NeuroError) as error,
            ):
                api.submit(payload)
            self.assertEqual(error.exception.status, status)

    def test_external_clients_exact_wire_envelopes(self):
        expected = api.diagnose("M333YK47", "S-0005")
        raw = {k: v for k, v in expected.items() if k != "engine_model"}
        with patch.dict(
            os.environ,
            {
                "MOCK_ML_URL": "http://mock-ml:8001/",
                "TOIR_API_BASE_URL": "http://toir:8002",
            },
        ):
            self.assertEqual(api.modes(), {"ml": "http", "toir": "http"})
            with patch.object(api, "_post", return_value=raw) as call:
                self.assertEqual(api.diagnose("M333YK47", "S-0005"), expected)
                call.assert_called_once_with(
                    "http://mock-ml:8001/diagnose",
                    {"vehicle_id": "M333YK47", "session_id": "S-0005"},
                    200,
                )
            ticket = {"ticket_id": "TKT-1234", "status": "created"}
            with patch.object(api, "_post", return_value=ticket) as call:
                self.assertEqual(api.submit(SAMPLE), ticket)
                call.assert_called_once_with("http://toir:8002/tickets", SAMPLE, 201, ticket=True)
            with patch.object(api, "_post", side_effect=api.NeuroError(502, "offline")):
                with self.assertRaises(api.NeuroError):
                    api.submit(SAMPLE)

    def test_original_openapi_and_all_archive_responses(self):
        root = next((api.ROOT / "inputs").glob("neurodvs_hackathon_mock_*"), None)
        if root is None or not root.is_dir():
            self.skipTest("Предоставленный заказчиком архив не установлен.")
        spec = json.loads((root / "openapi_ml.json").read_text())
        fields = set(spec["components"]["schemas"]["DiagnoseResponse"]["required"])
        self.assertEqual(fields, set(api.DIAGNOSIS_FIELDS))
        for fixture in ("vehicles.json", "fault_types.json"):
            self.assertEqual(
                (root / "data" / fixture).read_bytes(),
                (api.ROOT / "fixtures" / fixture).read_bytes(),
            )
        vehicles = json.loads((root / "data/vehicles.json").read_text())["vehicles"]
        for vehicle in vehicles:
            for session in vehicle["sessions"]:
                self.assertEqual(
                    api.diagnose(vehicle["vehicle_id"], session["session_id"]),
                    {
                        **{k: session[k] for k in fields},
                        "engine_model": vehicle["engine_model"],
                    },
                )
        toir = json.loads((root / "openapi_toir.json").read_text())
        self.assertEqual(
            set(SAMPLE), set(toir["components"]["schemas"]["TicketRequest"]["required"])
        )
        self.assertEqual(
            set(SAMPLE["references"][0]),
            set(toir["components"]["schemas"]["Reference"]["required"]),
        )


@unittest.skipUnless(
    os.getenv("NEURO_LIVE_CONTRACT") == "1",
    "Требуются запущенные официальные тестовые Mock API.",
)
class LiveOfficialMocks(unittest.TestCase):
    def test_official_endpoints(self):
        self.assertEqual(api.modes(), {"ml": "http", "toir": "http"})
        for vehicle in api.fleet():
            for session in vehicle["sessions"]:
                result = api.diagnose(vehicle["vehicle_id"], session["session_id"])
                self.assertEqual(
                    result,
                    {
                        **{k: session[k] for k in api.DIAGNOSIS_FIELDS},
                        "engine_model": vehicle["engine_model"],
                    },
                )
        self.assertEqual(api.submit(SAMPLE)["status"], "created")
