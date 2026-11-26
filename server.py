"""Web and integration API for the Digital Mechanic demonstration."""
import json
import mimetypes
import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import engine

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 1024 * 1024
JSON = "application/json; charset=utf-8"


def installed_pages():
    pages = engine.demo_pages()
    location = os.getenv("MANUALS_FILE")
    if location:
        custom = json.loads(Path(location).read_text(encoding="utf-8"))
        if not isinstance(custom, list):
            raise ValueError("Файл MANUALS_FILE должен содержать массив страниц.")
        pages = [engine.validate_page(page) for page in custom] + pages
    return pages


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def connect():
    directory = Path(os.environ.get("DATA_DIR", ROOT / "data"))
    directory.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(directory / "mechanic.sqlite3", timeout=8)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS cases (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, created TEXT NOT NULL,
            report TEXT NOT NULL, analysis TEXT NOT NULL, pages TEXT NOT NULL, ticket TEXT
        );
        CREATE INDEX IF NOT EXISTS by_owner ON cases(owner);
        CREATE TABLE IF NOT EXISTS turns (
            id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, question TEXT NOT NULL,
            answer TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS by_case ON turns(case_id);
    """)
    return db


class RequestError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def case_row(db, owner, key):
    row = db.execute("SELECT * FROM cases WHERE owner=? AND id=?", (owner, key)).fetchone()
    if row is None:
        raise RequestError(404, "Разбор не найден в этой сессии.")
    return row


def turns(db, key):
    rows = db.execute("SELECT question,answer FROM turns WHERE case_id=? ORDER BY id", (key,))
    return [{"question": r["question"], **json.loads(r["answer"])} for r in rows]


def snapshot(db, row):
    return dict(id=row["id"], created_at=row["created"], report=json.loads(row["report"]),
                analysis=json.loads(row["analysis"]), ticket=json.loads(row["ticket"] or "null"),
                messages=turns(db, row["id"]))


def api(method, path, payload, owner):
    if method == "GET":
        if path == "/api/health":
            with closing(connect()) as db:
                db.execute("SELECT 1")
            return 200, {"status": "ok"}
        if path == "/api/demo":
            return 200, {"report": engine.demo_report()}
    if not isinstance(payload, dict):
        raise RequestError(400, "Тело запроса должно быть объектом JSON.")
    if len(encode(payload).encode()) > MAX_BYTES:
        raise RequestError(413, "Предел размера запроса — 1 МБ.")
    with closing(connect()) as db:
        if method == "POST" and path == "/api/cases":
            report = payload.get("report")
            if not isinstance(report, dict) or not report:
                raise RequestError(400, "Добавьте непустой JSON-отчёт.")
            pages = payload.get("pages", [])
            if not isinstance(pages, list) or len(pages) > 120:
                raise RequestError(400, "Передайте массив до 120 страниц.")
            if any(not isinstance(p, dict) for p in pages):
                raise RequestError(400, "Каждая страница должна быть объектом.")
            pages = [engine.validate_page(page) for page in pages] + installed_pages()
            analysis = engine.analyze(report, pages)
            key = secrets.token_hex(8)
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT count(*) FROM cases WHERE owner=?", (owner,)).fetchone()[0] >= 200:
                    raise RequestError(429, "Лимит разборов в демосессии исчерпан.")
                db.execute("INSERT INTO cases VALUES(?,?,?,?,?,?,NULL)",
                           (key, owner, now(), encode(report), encode(analysis), encode(pages)))
            return 201, snapshot(db, case_row(db, owner, key))
        match = re.fullmatch(r"/api/cases/([0-9a-f]{16})(?:/(chat|draft|confirm|ticket\.json))?", path)
        if not match:
            raise RequestError(404, "Маршрут не найден.")
        key, action = match.groups()
        row = case_row(db, owner, key)
        if method == "GET" and not action:
            return 200, snapshot(db, row)
        if method == "POST" and action == "chat":
            question = payload.get("question")
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000:
                raise RequestError(400, "Введите вопрос длиной до 2000 символов.")
            history = turns(db, key)
            if len(history) >= 80:
                raise RequestError(429, "Достигнут лимит вопросов для этого разбора.")
            result = engine.answer(json.loads(row["report"]), json.loads(row["pages"]),
                                   question.strip(), history=[entry for turn in history[-8:] for entry in (
                                       {"role": "user", "content": turn["question"]},
                                       {"role": "assistant", "text": turn["text"], "sources": turn["sources"]},
                                   )])
            with db:
                db.execute("INSERT INTO turns(case_id, question, answer) VALUES(?,?,?)",
                           (key, question.strip(), encode(result)))
            return 200, result
        if method == "POST" and action in {"draft", "confirm"}:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = case_row(db, owner, key)
                ticket = json.loads(row["ticket"] or "null")
                if action == "draft" and ticket is None:
                    a = json.loads(row["analysis"])
                    report = json.loads(row["report"])
                    asset = report.get("vehicle") or report.get("asset_id") or report.get("vehicle_id")
                    ticket = {"id": "DM-" + key[:10].upper(), "status": "draft",
                              "created_at": now(), "schema_version": 1,
                              "body": {"case_id": key, "model": a["model"], "reason": a["summary"],
                                       "request_type": "Дефектовка ДВС",
                                       "asset_id": asset if isinstance(asset, (str, int)) else None,
                                       "source_report_id": report.get("report_id") or report.get("id"),
                                       "risks": a["risks"],
                                       "findings": a["findings"], "actions": a["actions"],
                                       "sources": a["sources"], "limitations": a["limitations"]}}
                if action == "confirm":
                    if ticket is None or payload.get("ticket_id") != ticket["id"]:
                        raise RequestError(409, "Сначала откройте актуальный черновик.")
                    if ticket["status"] == "draft":
                        ticket.update(status="confirmed", confirmed_at=now())
                db.execute("UPDATE cases SET ticket=? WHERE id=?", (encode(ticket), key))
            return 200, {"ticket": ticket}
        if method == "GET" and action == "ticket.json":
            ticket = json.loads(row["ticket"] or "null")
            if not ticket or ticket["status"] != "confirmed":
                raise RequestError(409, "Экспорт доступен после подтверждения механиком.")
            return 200, ticket
        raise RequestError(405, "Метод недоступен.")


def dispatch(method, path, payload, owner):
    try:
        status, obj = api(method, path, payload, owner)
    except RequestError as exc:
        status, obj = exc.status, {"error": str(exc)}
    except (ValueError, RecursionError) as exc:
        status, obj = 400, {"error": str(exc)[:250]}
    return status, obj, JSON


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def respond(self):
        path = urlsplit(self.path).path
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except (ValueError, CookieError):
            pass
        token = cookies.get("mechanic_sid")
        owner = token.value if token and re.fullmatch(r"[0-9a-f]{48}", token.value) else secrets.token_hex(24)
        attachment = None
        content_range = None
        try:
            if path.startswith("/api/"):
                data = {}
                if self.command == "POST":
                    if self.headers.get_content_type() != "application/json":
                        raise RequestError(415, "Требуется application/json.")
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= MAX_BYTES:
                        raise RequestError(413, "Требуется JSON размером до 1 МБ.")
                    data = json.loads(self.rfile.read(size))
                status, obj, kind = dispatch(self.command, path, data, owner)
                body = encode(obj).encode()
                if status == 200 and path.endswith("/ticket.json"):
                    attachment = obj["id"] + ".json"
            elif self.command == "GET":
                if path in {"/economics", "/demo"}:
                    self.send_response(308)
                    self.send_header("Location", path + "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                static = {"/": "static/index.html", "/index.html": "static/index.html",
                          "/app.js": "static/app.js", "/style.css": "static/style.css",
                          "/static/app.js": "static/app.js", "/static/style.css": "static/style.css",
                          "/economics/": "economics/index.html",
                          "/economics/model.js": "economics/model.js",
                          "/economics/view.js": "economics/view.js",
                          "/economics/economics.css": "economics/economics.css",
                          "/economics/index.html": "economics/index.html",
                          "/economics/unit-economics.xlsx": "economics/unit-economics.xlsx",
                          "/demo/pitch.mp4": "demo/pitch.mp4", "/demo/": "demo/index.html", "/demo/demo.mp4": "demo/demo.mp4"}
                target = ROOT / static[path] if path in static else None
                if target is None or not target.is_file():
                    raise RequestError(404, "Файл не найден.")
                status, kind = 200, mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                requested = self.headers.get("Range") if kind == "video/mp4" else None
                if requested:
                    size = target.stat().st_size
                    match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", requested)
                    if not match or not any(match.groups()):
                        raise RequestError(416, "Некорректный диапазон видео.")
                    left, right = match.groups()
                    start = int(left) if left else max(0, size - int(right))
                    end = min(size - 1, int(right)) if left and right else size - 1
                    if start > end:
                        content_range = f"bytes */{size}"
                        raise RequestError(416, "Диапазон вне файла.")
                    with target.open("rb") as video:
                        video.seek(start)
                        body = video.read(end - start + 1)
                    status, content_range = 206, f"bytes {start}-{end}/{size}"
                else:
                    body = target.read_bytes()
            else:
                raise RequestError(405, "Метод недоступен.")
        except (ValueError, RecursionError, UnicodeError):
            status, body, kind = 400, encode({"error": "Некорректный запрос JSON."}).encode(), JSON
        except RequestError as exc:
            status, body, kind = exc.status, encode({"error": str(exc)}).encode(), JSON
        except Exception:
            import traceback
            traceback.print_exc()
            status, body, kind = 500, encode({"error": "Не удалось обработать запрос."}).encode(), JSON
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store" if path.startswith("/api/") else "no-cache")
        self.send_header("Set-Cookie", f"mechanic_sid={owner}; HttpOnly; SameSite=Strict; Path=/"
                         + ("; Secure" if os.getenv("COOKIE_SECURE") == "1" else ""))
        if kind == "video/mp4":
            self.send_header("Accept-Ranges", "bytes")
        if content_range:
            self.send_header("Content-Range", content_range)
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer((os.getenv("BIND", "0.0.0.0"), int(os.getenv("PORT", "8080"))), Handler).serve_forever()
