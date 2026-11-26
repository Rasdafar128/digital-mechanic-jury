"""Exercise duplicate clicks and lost acknowledgments on the normal delivery endpoint."""
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from server import dispatch


class DeliveryRecovery(unittest.TestCase):
    def exercise(self, truncate):
        accepted = threading.Event()
        reply_allowed = threading.Event()
        requests = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                accepted.set()
                reply_allowed.wait(timeout=5)
                self.send_response(201)
                if truncate:
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    # The receiver has accepted the ticket, but its response ends mid-chunk.
                    self.wfile.write(b'20\r\n{"ticket')
                else:
                    self.end_headers()
                    self.wfile.write(b'{"ticket_id":"TKT-0001","status":"created"}')

            def log_message(self, *args):
                pass

        receiver = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        self.addCleanup(receiver.server_close)
        thread = threading.Thread(target=receiver.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(receiver.shutdown)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "DATA_DIR": directory, "TOIR_API_BASE_URL": f"http://127.0.0.1:{receiver.server_port}",
            "ML_API_BASE_URL": "", "MOCK_ML_URL": "", "MODEL_BASE_URL": "",
        }):
            owner = "a" * 48

            def endpoint(method, path, payload=None):
                status, result, _ = dispatch(method, path, payload or {}, owner)
                return status, result

            status, case = endpoint("POST", "/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0063"})
            self.assertEqual(status, 201)
            path = "/api/cases/" + case["id"]
            _, draft = endpoint("POST", path + "/draft")
            self.assertEqual(endpoint("POST", path + "/confirm", {"ticket_id": draft["ticket"]["id"]})[0], 200)
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(endpoint, "POST", path + "/deliver")
                try:
                    self.assertTrue(accepted.wait(timeout=3))
                    status, second = endpoint("POST", path + "/deliver")
                    self.assertEqual((status, second["delivery"]["status"]), (202, "pending"))
                finally:
                    reply_allowed.set()
                status, result = first.result(timeout=5)

            delivery = result["delivery"]
            expected = (202, "pending", None) if truncate else (200, "delivered", "TKT-0001")
            self.assertEqual((status, delivery["status"], delivery["receipt_id"]), expected)
            if truncate:
                self.assertIn("O658MX98", delivery["message"])
                self.assertIn("S-0063", delivery["message"])
                history = endpoint("GET", path + "/history")[1]["cases"][0]
                self.assertEqual((history["ticket_state_label"], history["receipt_id"]), ("ожидает сверки с ТОиР", None))
            self.assertEqual(endpoint("GET", path)[1]["delivery"], delivery)
            self.assertEqual(endpoint("POST", path + "/deliver")[1]["delivery"], delivery)
            self.assertEqual([(p, b["session_id"]) for p, b in requests], [("/tickets", "S-0063")])

    def test_concurrent_confirmation_preserves_one_receipt(self):
        self.exercise(truncate=False)

    def test_lost_receipt_keeps_pending_and_skips_resubmission(self):
        self.exercise(truncate=True)
