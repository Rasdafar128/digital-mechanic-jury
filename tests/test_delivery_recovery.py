"""Exercise duplicate clicks and lost acknowledgments on the normal delivery endpoint."""
import json
import os
import socket
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import neuro_api
from server import connect, dispatch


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
            self.assertEqual(endpoint("POST", path + "/confirm", {"ticket_id": draft["ticket"]["id"],
                                                                  "acknowledge_warning": True,"urgency":"low"})[0], 200)
            self.assertNotIn("delivery", endpoint("GET", path + "/ticket.json")[1])
            snapshot_only = patch("order_delivery.payload_for", side_effect=AssertionError("Must use the reviewed packet"))
            snapshot_only.start()
            self.addCleanup(snapshot_only.stop)
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(endpoint, "POST", path + "/deliver")
                try:
                    self.assertTrue(accepted.wait(timeout=3))
                    status, second = endpoint("POST", path + "/deliver")
                    self.assertEqual((status, second["delivery"]["status"]), (202, "pending"))
                    inflight = endpoint("GET", path + "/ticket.json")[1]
                    self.assertEqual(inflight["delivery"], second["delivery"])
                    self.assertIsNone(inflight["delivery"]["receipt_id"])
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
            exported = endpoint("GET", path + "/ticket.json")[1]
            self.assertEqual(exported["delivery"], delivery)
            self.assertEqual(exported["body"]["case_id"], case["id"])
            self.assertEqual(exported["toir_payload"], {**draft["ticket"]["toir_payload"], "urgency":"low"})
            self.assertEqual(endpoint("POST", path + "/deliver")[1]["delivery"], delivery)
            self.assertEqual(requests, [("/tickets", exported["toir_payload"])])

    def test_concurrent_confirmation_preserves_one_receipt(self):
        self.exercise(truncate=False)

    def test_lost_receipt_keeps_pending_and_skips_resubmission(self):
        self.exercise(truncate=True)

    def test_refused_connection_retries_same_packet_after_receiver_starts(self):
        captured = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                captured.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(201)
                self.end_headers()
                self.wfile.write(b'{"ticket_id":"TKT-0042","status":"created"}')

            def log_message(self, *args):
                pass

        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            address = unused.getsockname()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "DATA_DIR": directory, "TOIR_API_BASE_URL": f"http://127.0.0.1:{address[1]}",
            "ML_API_BASE_URL": "", "MOCK_ML_URL": "", "MODEL_BASE_URL": "",
        }):
            owner = "b" * 48
            def call(method, path, payload=None):
                status, response, _ = dispatch(method, path, payload or {}, owner)
                self.assertIn(status, (200, 201, 202), response)
                return response

            case = call("POST", "/api/diagnose", {"vehicle_id": "M333YK47", "session_id": "S-0005"})
            path = "/api/cases/" + case["id"]
            ticket_id = call("POST", path + "/draft")["ticket"]["id"]
            ticket = call("POST", path + "/confirm", {"ticket_id": ticket_id, "urgency": "low",
                                                       "acknowledge_warning": True})["ticket"]
            first = call("POST", path + "/deliver")["delivery"]
            self.assertEqual((first["status"], first["receipt_id"]), ("not_sent", None))
            self.assertEqual(call("GET", path + "/ticket.json")["delivery"], first)
            self.assertIn("повторная передача", call("GET", path + "/history")["cases"][0]["ticket_state_label"])

            with ThreadingHTTPServer(address, Receiver) as receiver:
                thread = threading.Thread(target=receiver.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
                thread.start()
                try:
                    receipt = call("POST", path + "/deliver")["delivery"]
                    self.assertEqual(receipt["receipt_id"], "TKT-0042")
                    self.assertEqual(call("POST", path + "/deliver")["delivery"], receipt)
                finally:
                    receiver.shutdown()
                    thread.join(2)
            self.assertEqual(captured, [ticket["toir_payload"]])
            self.assertEqual(call("GET", path + "/ticket.json")["id"], ticket_id)

    def test_redirect_after_post_is_ambiguous_even_when_next_host_is_offline(self):
        received = []
        class RedirectingReceiver(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/unavailable")
                self.end_headers()

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), RedirectingReceiver) as receiver:
            thread = threading.Thread(target=receiver.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
            thread.start()
            try:
                with self.assertRaises(neuro_api.NeuroError) as raised:
                    neuro_api._post(f"http://127.0.0.1:{receiver.server_port}/tickets", {}, 201, ticket=True)
                self.assertNotIsInstance(raised.exception, neuro_api.TicketNotSent)
                self.assertIn("302", str(raised.exception))
                self.assertEqual(len(received), 1)
            finally:
                receiver.shutdown()
                thread.join(2)

    def test_old_draft_is_reviewed_and_unverified_confirmed_work_cannot_be_sent(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "DATA_DIR": directory, "ML_API_BASE_URL": "", "MOCK_ML_URL": ""}):
            owner = "a" * 48
            _, case, _ = dispatch("POST", "/api/diagnose", {"vehicle_id":"O658MX98", "session_id":"S-0063"}, owner)
            path = "/api/cases/" + case["id"]
            draft = dispatch("POST", path + "/draft", {}, owner)[1]["ticket"]
            draft["schema_version"] = 1
            draft["toir_payload"]["operations"] = ["Неподтверждённая работа"]
            def save(ticket):
                with closing(connect()) as db, db:
                    db.execute("UPDATE cases SET ticket=? WHERE id=?", (json.dumps(ticket), case["id"]))
            save(draft)
            restored = dispatch("GET", path, {}, owner)[1]["ticket"]
            self.assertEqual(restored["id"], draft["id"])
            self.assertEqual(restored["schema_version"], 2)
            self.assertNotEqual(restored["toir_payload"]["operations"], draft["toir_payload"]["operations"])
            save({**draft, "status":"confirmed", "warning_acknowledged":True})
            with patch("neuro_api.submit") as submit:
                self.assertEqual(dispatch("POST", path + "/deliver", {}, owner)[0], 409)
                submit.assert_not_called()

    def test_legacy_order_freezes_its_packet_before_retrying_a_rejection(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "DATA_DIR": directory, "ML_API_BASE_URL": "", "MOCK_ML_URL": "", "MODEL_BASE_URL": ""}):
            owner = "a" * 48
            def post(path, payload=None):
                status, data, _ = dispatch("POST", path, payload or {}, owner)
                self.assertIn(status, (200, 201, 202), data)
                return data
            case = post("/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0063"})
            path = "/api/cases/" + case["id"]
            draft = post(path + "/draft")["ticket"]
            ticket = post(path + "/confirm", {"ticket_id": draft["id"], "acknowledge_warning":True})["ticket"]
            expected = ticket.pop("toir_payload")
            with closing(connect()) as db, db:
                db.execute("UPDATE cases SET ticket=? WHERE id=?", (json.dumps(ticket), case["id"]))
            with patch("neuro_api.submit", side_effect=[neuro_api.NeuroError(422, "Поля отклонены"),
                                                       {"status": "created", "ticket_id": "TKT-0099"}]) as receiver:
                self.assertEqual(post(path + "/deliver")["delivery"]["status"], "rejected")
                rejected = dispatch("GET", path + "/ticket.json", {}, owner)[1]
                self.assertEqual(rejected["toir_payload"], expected)
                self.assertEqual(rejected["delivery"]["status"], "rejected")
                self.assertIsNone(rejected["delivery"]["receipt_id"])
                with patch("order_delivery.payload_for", side_effect=AssertionError("Must reuse the legacy snapshot")):
                    self.assertEqual(post(path + "/deliver")["delivery"]["receipt_id"], "TKT-0099")
                final = dispatch("GET", path + "/ticket.json", {}, owner)[1]
                self.assertEqual(final["delivery"]["receipt_id"], "TKT-0099")
                self.assertEqual([call.args[0] for call in receiver.call_args_list], [expected, expected])
