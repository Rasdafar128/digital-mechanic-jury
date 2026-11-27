"""Source verification through the same case/session boundary as the workbench."""
from contextlib import closing
from http.client import HTTPResponse
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import corpus
import server
from test_http import MemoryConnection


class CaseCitation(unittest.TestCase):
    doc = "ymz536-re"
    key = "1234567890abcdef"
    owner = "a" * 48
    reader = "/manuals/ymz536-re.pdf"

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"MANUALS_DIR": str(root), "DATA_DIR": str(root)}))
        self.index = root / "manuals_fts.sqlite3"
        (root / corpus.DOCS[self.doc][0]).write_bytes(b"%PDF-PRIVATE-COMPLETE")
        self.line = "Учебный щуп: допуск 0,30 мм при проверке."
        self.original = ("Вводная часть синтетической страницы.\n" * 31
                         + self.line + "\n" + "Заключение учебной записи.\n" * 32)
        with closing(sqlite3.connect(self.index)) as db, db:
            db.execute("CREATE VIRTUAL TABLE passages USING fts5(terms,doc UNINDEXED,pdf UNINDEXED,body UNINDEXED)")
            db.executemany("INSERT INTO passages VALUES('',?,?,?)",
                           [(self.doc, n, self.original) for n in (173, 174, 175, 176, 177)])

        page = {"doc_id": self.doc, "pdf_page": 173, "page": 172, "source": "Учебное руководство",
                "title": "Учебный зазор", "text": "Пересказ проверки щупом"}
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO cases VALUES(?,?,?,?,?,?,?)",
                       (self.key, self.owner, server.now(), "{}", json.dumps({"sources": [dict(page, pdf_page=175)],
                        "ticket_sources": []}), json.dumps([dict(page, pdf_page=174)]),
                        json.dumps({"body": {"sources": [dict(page, pdf_page=176)]}})))
            db.execute("INSERT INTO turns(case_id,question,answer) VALUES(?,?,?)",
                       (self.key, "Какой щуп?", json.dumps({"text": "Учебный щуп 0,30 мм.", "sources": [page]})))
            server.record_event(db, self.key, "diagnose", "anomaly")

    def api(self, page=173, doc=None, owner=None):
        path = f"/api/cases/{self.key}/citation/{doc or self.doc}/{page}"
        return server.dispatch("GET", path, {}, owner or self.owner)[:2]

    def test_authorizes_only_issued_pages_for_the_case_owner(self):
        status, ref = self.api()
        self.assertEqual(status, 200)
        self.assertEqual(set(ref), {"doc_id", "pdf_page", "title", "manual", "quote"})
        self.assertEqual((ref["doc_id"], ref["pdf_page"]), (self.doc, 173))
        self.assertIn(self.line, ref["quote"])
        self.assertIn(ref["quote"], self.original)
        self.assertLessEqual(len(ref["quote"]), 600)
        self.assertEqual(self.api(175)[0], 200)  # Issued with the diagnostic result.
        self.assertEqual(self.api(176)[0], 200)  # Previously saved ticket.
        for status, response in (self.api(174), self.api(177), self.api(doc="ymz236-re"),
                                 self.api(owner="b"*48), self.api(0)):
            self.assertEqual(status, 404)
            self.assertNotIn("quote", response)
        self.index.unlink()
        self.assertEqual(self.api()[0], 503)
        self.assertEqual(self.api(174)[0], 404)

    def test_import_cannot_authorize_private_sources(self):
        with closing(server.connect()) as db, db:
            db.execute("DELETE FROM audit")
            server.record_event(db, self.key, "chat.diagnose", "report")
        self.assertEqual(self.api()[0], 404)
        status, case, _ = server.dispatch("POST", "/api/cases", {"report": {"engine_model": "ЯМЗ-536",
                                 "status": "anomaly", "session_id": "S-0063", "anomaly_type": "F01"}}, self.owner)
        self.assertEqual(status, 201)
        path = f"/api/cases/{case['id']}/citation/{self.doc}/173"
        self.assertEqual(server.dispatch("GET", path, {}, self.owner)[0], 404)
        with patch("corpus._extra", side_effect=AssertionError("import accessed the private index")), \
                patch.dict(os.environ, {"MODEL_BASE_URL": ""}):
            status, reply, _ = server.dispatch("POST", f"/api/cases/{case['id']}/chat",
                                               {"question": "Какой норматив у учебного щупа?"}, self.owner)
            self.assertEqual((status, reply["sources"]), (200, []))
        with closing(server.connect()) as db, db:
            legacy = {"doc_id": self.doc, "pdf_page": 173, "fault_code": "", "text": self.original}
            db.execute("INSERT INTO turns(case_id,question,answer) VALUES(?,?,?)",
                       (case["id"], "Старая выписка", json.dumps({"text": self.original, "sources": [legacy]})))
        _, reopened, _ = server.dispatch("GET", f"/api/cases/{case['id']}", {}, self.owner)
        self.assertNotIn(self.line, json.dumps(reopened, ensure_ascii=False))
        self.assertEqual(reopened["messages"][-1]["sources"], [])

    def test_reopening_old_records_replaces_public_manual_links(self):
        page = {"doc_id": self.doc, "pdf_page": 173, "page": 172, "text": "Учебный пересказ",
                "source_url": "https://example.org/manual.pdf", "url": "https://example.org/manual.pdf#page=173"}
        record = {"ticket": {"body": {"sources": [page]}}, "analysis": {"sources": [dict(page)]}}
        server.public_source_links(record)
        for saved in [page, record["analysis"]["sources"][0]]:
            self.assertEqual(saved["url"], self.reader + "#page=173")
            self.assertNotIn("source_url", saved)

    def check_reader(self, fetch):
        for method, headers in (("GET", {}), ("GET", {"Range": "bytes=0-63"}), ("HEAD", {})):
            status, mime, body = fetch(method, self.reader + "?case=" + self.key, headers)
            self.assertIn(status, (200, 206))
            self.assertIn("text/html", mime)
            self.assertNotIn(b"%PDF", body)
            if method == "GET":
                self.assertIn(b"<!doctype html>", body)
        for path in ("/manuals/no-manual.pdf", "/manuals_fts.sqlite3", "/inputs/reference_pages.json",
                     "/corpus_index.json.gz"):
            self.assertEqual(fetch("GET", path, {})[0], 404)
        path = f"/api/cases/{self.key}/citation/{self.doc}/173"
        self.assertEqual(fetch("GET", path, {})[0], 404)
        status, _, content = fetch("GET", path, {"Cookie": "mechanic_sid=" + self.owner})
        self.assertEqual(status, 200)
        self.assertIn(self.line, json.loads(content)["quote"])

    def test_builtin_http_serves_reader_instead_of_manual_bytes(self):
        def fetch(method, path, headers):
            fields = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            socket = MemoryConnection(f"{method} {path} HTTP/1.0\r\nHost: local\r\n{fields}\r\n".encode())
            with patch.object(server.Handler, "log_message"):
                server.Handler(socket, ("local", 0), object())
            wire = HTTPResponse(MemoryConnection(socket.output.getvalue()), method=method)
            wire.begin()
            return wire.status, wire.getheader("Content-Type"), wire.read()
        self.check_reader(fetch)

    def test_asgi_serves_reader_instead_of_manual_bytes(self):
        try:
            from fastapi.testclient import TestClient
            from fastapi_app import app
        except ImportError:
            self.skipTest("FastAPI runtime is optional for the offline launcher")
        with TestClient(app) as client:
            def fetch(method, path, headers):
                response = client.request(method, path, headers=headers)
                return response.status_code, response.headers["content-type"], response.content
            self.check_reader(fetch)
