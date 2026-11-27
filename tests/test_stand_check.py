from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch

from tools import check_stand as check


@contextmanager
def file_server(body, mime="application/octet-stream"):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get("Cookie")))
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests
        finally:
            server.shutdown()
            worker.join()


class JuryCheck(unittest.TestCase):
    def setUp(self):
        self.stand = check.Stand("http://127.0.0.1")
        self.source = {"model": "ЯМЗ-536", "doc_id": "ymz536-re", "pdf_page": 173,
                       "url": "/manuals/ymz536-re.pdf#page=173"}
        self.answer = {"text": "Впуск: 0,30–0,40 мм. Выпуск: 0,40–0,50 мм. [1]", "sources": [self.source],
                       "mode": "model", "tool": "manual",
                       "model_calls": [{"stage": "evidence", "prompt_tokens": 208, "completion_tokens": 3}]}

    def test_anonymous_download_detects_payload_changes_after_a_valid_prefix(self):
        original = b"PK" + b"a" * 270_000
        digest = hashlib.sha256(original).hexdigest()
        for body in (original, original[:-1], original + b"b", original[:-1] + b"b"):
            with self.subTest(length=len(body)), file_server(body) as (url, requests):
                if body == original:
                    check.verify_download(url, "/file.xlsx", len(original), digest)
                else:
                    with self.assertRaises(check.CheckFailed):
                        check.verify_download(url, "/file.xlsx", len(original), digest)
                self.assertEqual(requests, [("/file.xlsx", None)])

    def test_requires_the_actual_source_cited_for_the_intake_value(self):
        failures = [
            {"sources": [dict(self.source, url="/manuals/zmz409-rk.pdf#page=173")]},
            {"sources": [dict(self.source, model="ЯМЗ-236М2")]},
            {"sources": [dict(self.source, pdf_page=172)]},
            {"sources": [dict(self.source, url=None)]},
            {"text": "Впуск: 0,40–0,50 мм. Выпуск: 0,30–0,40 мм. [1]"},
            {"text": "Впуск: 0,30–0,40 мм. [2]\nДругая тема. [1]", "sources": [self.source, {"pdf_page": 23}]},
        ]
        with patch.object(check, "verify_download") as download:
            for change in failures:
                with self.subTest(change=change), self.assertRaises(check.CheckFailed):
                    check.verify_jury_materials(self.stand, {**self.answer, **change})
            download.assert_not_called()

    def test_citation_is_scoped_and_full_manual_is_private(self):
        case = "1234567890abcdef"
        citation = {"doc_id":"ymz536-re", "pdf_page":173, "manual":"Руководство ЯМЗ-536",
                    "quote":"Регулировка зазоров в клапанном механизме."}
        with file_server(b"<html>Reader</html>", "text/html") as (url, requests):
            stand = check.Stand(url)
            with patch.object(stand, "api", return_value=citation) as api:
                check.verify_private_citation(stand, case)
                api.assert_called_once_with(f"/api/cases/{case}/citation/ymz536-re/173")
            self.assertEqual(requests, [("/manuals/ymz536-re.pdf?case="+case,None), ("/manuals/ymz536-re.pdf",None)])
        with file_server(b"%PDF-1.7", "application/pdf") as (url, _):
            stand = check.Stand(url)
            with patch.object(stand, "api", return_value=citation), patch.object(stand, "get_bytes", return_value=b"<html>"):
                with self.assertRaisesRegex(check.CheckFailed, "Прямая ссылка"):
                    check.verify_private_citation(stand, case)

    def test_requires_inference_for_evidence_and_checks_every_delivery_file(self):
        with patch.object(check, "verify_download") as download, patch("builtins.print"):
            check.verify_jury_materials(self.stand, self.answer)
            self.assertEqual([call.args[1] for call in download.call_args_list], ["/" + name for name in check.JURY_FILES])
            evidence = self.answer["model_calls"][0]
            for calls in ([], [dict(evidence, stage="routing")], [dict(evidence, endpoint_unavailable=True)],
                          [dict(evidence, prompt_tokens=None)], [dict(evidence, completion_tokens=0)]):
                with self.subTest(calls=calls), self.assertRaisesRegex(check.CheckFailed, "Вызов модели"):
                    check.verify_jury_materials(self.stand, {**self.answer, "model_calls": calls})
            with self.assertRaisesRegex(check.CheckFailed, "Модель ответила"):
                check.verify_jury_materials(self.stand, {**self.answer, "mode": "retrieval"})
