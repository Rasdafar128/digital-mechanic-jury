"""Web and integration API for the Digital Mechanic demonstration."""
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import engine
import agent_tools
import neuro_api
import order_delivery

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 1024 * 1024
JSON = "application/json; charset=utf-8"


WEB_ASSETS = {"/": "static/index.html", "/index.html": "static/index.html",
                          "/fleet.js": "static/fleet.js", "/app.js": "static/app.js", "/style.css": "static/style.css",
                          "/static/app.js": "static/app.js", "/static/style.css": "static/style.css",
                          "/economics/": "economics/index.html",
                          "/economics/model.js": "economics/model.js",
                          "/economics/view.js": "economics/view.js",
                          "/economics/economics.css": "economics/economics.css",
                          "/economics/index.html": "economics/index.html",
                          "/economics/unit-economics.xlsx": "economics/unit-economics.xlsx",
                          "/economics/request-cost.xlsx": "economics/request-cost.xlsx",
                          "/economics/chat-usage.json": "economics/chat-usage.json",
                          "/submission/solution.pdf": "submission/solution.pdf",
                          "/demo/pitch.ru.vtt": "demo/pitch.ru.vtt",
                          "/demo/pitch.mp4": "demo/pitch.mp4", "/demo/": "demo/index.html", "/demo/demo.mp4": "demo/demo.mp4"}


def web_file(path):
    if path in WEB_ASSETS:
        return ROOT / WEB_ASSETS[path]
    manual = re.fullmatch(r"/manuals/([a-zA-Z0-9_-]+)\.pdf", path)
    if manual:
        import corpus
        return corpus.manual_file(manual.group(1))
    return None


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
        CREATE TABLE IF NOT EXISTS deliveries (case_id TEXT PRIMARY KEY, record TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, case_id TEXT, at TEXT, tool TEXT, outcome TEXT);
        CREATE INDEX IF NOT EXISTS by_case ON turns(case_id);
    """)
    return db


class RequestError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def case_row(db, owner, key):
    row = db.execute("SELECT c.*, d.record AS delivery FROM cases c LEFT JOIN deliveries d ON d.case_id=c.id "
                     "WHERE c.owner=? AND c.id=?", (owner, key)).fetchone()
    if row is None:
        raise RequestError(404, "Разбор не найден в этой сессии.")
    return row


def turns(db, key):
    rows = db.execute("SELECT question,answer FROM turns WHERE case_id=? ORDER BY id", (key,))
    return [{"question": r["question"], **json.loads(r["answer"])} for r in rows]


def snapshot(db, row):
    return dict(id=row["id"], created_at=row["created"], report=json.loads(row["report"]),
                analysis=json.loads(row["analysis"]), ticket=json.loads(row["ticket"] or "null"),
                messages=turns(db, row["id"]), delivery=json.loads(row["delivery"] or "null"))


def vehicle_history(db, owner, asset):
    if not asset:
        return {"asset_id": None, "cases": [], "sessions": []}
    previous = []
    for res in db.execute("SELECT * FROM cases WHERE owner=? ORDER BY created DESC,rowid DESC", (owner,)):
        r = json.loads(res["report"])
        if (r.get("vehicle_id") or r.get("vehicle") or r.get("asset_id")) != asset:
            continue
        t = json.loads(res["ticket"] or "{}")
        receipt = order_delivery.read_delivery(db, res["id"]) or {}
        state = {"delivered": "зарегистрирована в ТОиР", "rejected": "ТОиР отклонила заявку",
                 "pending": "ожидает сверки с ТОиР"}.get(receipt.get("status"))
        state = state or {"confirmed": "подтверждена механиком", "draft": "черновик"}.get(t.get("status"))
        previous.append({"id": res["id"], "created_at": res["created"], "summary": json.loads(res["analysis"])["summary"],
                         "session_id": r.get("session_id"), "ticket_id": t.get("id"),
                         "ticket_created_at": t.get("created_at"), "ticket_status": t.get("status"),
                         "ticket_state_label": state, "delivery_status": receipt.get("status"),
                         "receipt_id": receipt.get("receipt_id")})
    sessions = next((v["sessions"] for v in neuro_api.fleet() if v["vehicle_id"] == asset), [])
    return {"asset_id": asset, "cases": previous, "sessions": sessions}


def _history_score(check):
    score = check.get("anomaly_score")
    if check.get("status") in ("normal", "anomaly") and type(score) in (int, float) and 0 <= score <= 1:
        return score
    return None


def _check_line(check):
    status = {"normal": "норма", "anomaly": "отклонение", "check_failed": "сбой записи"}.get(check["status"], "нет вердикта")
    score = _history_score(check)
    value = "индекс не рассчитан" if score is None else "индекс " + str(score).replace(".", ",")
    title = check.get("anomaly_title") if check["status"] == "anomaly" else None
    return " · ".join(str(s) for s in (check["checked_at"][:10], check["session_id"], status, title, value) if s)


def _compare_checks(checks, selected, report, question):
    if not selected:
        return ["В истории машины нет выбранного сеанса для сравнения."]
    current = {**selected, **{key: report[key] for key in ("status", "anomaly_score", "anomaly_title", "model_version") if key in report}}
    successful = "успешн" in question
    previous = next((s for s in checks if s["checked_at"] < selected["checked_at"] and
                     (not successful or _history_score(s) is not None)), None)
    lines = ["Выбранная проверка: " + _check_line(current)]
    if not previous:
        lines.append("Более ранней успешной проверки нет." if successful else "Это первая проверка в истории машины.")
        return lines
    lines.append(("Предыдущая успешная проверка: " if successful else "Предыдущая проверка: ") + _check_line(previous))
    before, after = _history_score(previous), _history_score(current)
    if before is None or after is None:
        lines.append("Для расчёта изменения нужны два измеренных индекса.")
        if after is not None and any(s["checked_at"] < previous["checked_at"] and _history_score(s) is not None for s in checks):
            lines.append("Чтобы посмотреть последнее доступное измерение, спросите «Сравни с предыдущей успешной проверкой».")
    elif previous.get("model_version") != current.get("model_version"):
        lines.append("Проверки выполнены разными версиями ML. Сопоставимость индексов требует подтверждения.")
    elif before == after:
        lines.append("Индекс не изменился.")
    else:
        difference = format(abs(after - before), ".10g").replace(".", ",")
        direction = "вырос" if after > before else "снизился"
        lines.append(f"Индекс {direction} на {difference}.")
    return lines


def history_answer(history, question, report):
    checks = sorted(history["sessions"], key=lambda s: s["checked_at"], reverse=True)
    current_session = report.get("session_id")
    selected = next((s for s in checks if s["session_id"] == current_session), None)
    text = [f"История машины {history['asset_id']}." if history["asset_id"] else "История машины."]
    query = agent_tools.normalized_request(question)
    if agent_tools.CHECK_COMPARISON.fullmatch(query):
        text.extend(_compare_checks(checks, selected, report, query))
        return {"text": "\n".join(text), "sources": [], "mode": "history"}
    asks_tickets = bool(re.search(r"заявк|квитанци", question, re.I))
    asks_checks = bool(re.search(r"проверк|диагностик|динамик", question, re.I))
    if asks_checks or not asks_tickets:
        older = re.search(r"предыдущ|прошл|раньше", question, re.I)
        if older and selected:
            checks = [s for s in checks if s["checked_at"] < selected["checked_at"]]
        text.append(f"Проверки до {current_session}:" if older and selected else "Последние проверки:")
        text.extend(_check_line(s) for s in checks[:5])
        if not checks:
            text.append("Проверок за этот период нет.")
    if asks_tickets or not asks_checks:
        tickets = sorted((t for t in history["cases"] if t["ticket_status"]),
                         key=lambda t: t["ticket_created_at"] or t["created_at"], reverse=True)
        text.append(f"Заявок в вашей истории по этой машине: {len(tickets)}.")
        for t in tickets[:5]:
            fields = (t["session_id"], t["ticket_id"], t["ticket_state_label"] or t["ticket_status"], t["receipt_id"])
            text.append(" · ".join(str(field) for field in fields if isinstance(field, (str, int)) and field))
    return {"text": "\n".join(text), "sources": [], "mode": "history"}


def record_event(db, key, tool, outcome):
    with db:
        db.execute("INSERT INTO audit(case_id,at,tool,outcome) VALUES(?,?,?,?)", (key, now(), tool, outcome))


def api(method, path, payload, owner):
    if method == "GET":
        if path == "/api/health":
            with closing(connect()) as db:
                db.execute("SELECT 1")
            return 200, {"status": "ok"}
        history_path = re.fullmatch(r"/api/fleet/([A-Za-zА-Яа-я0-9_-]{1,80})/history", path)
        if history_path:
            with closing(connect()) as db:
                return 200, vehicle_history(db, owner, history_path.group(1))
        if path == "/api/fleet":
            return 200, {"vehicles": neuro_api.fleet(), "modes": neuro_api.modes()}
        if path == "/api/demo":
            return 200, {"report": engine.demo_report()}
    if not isinstance(payload, dict):
        raise RequestError(400, "Тело запроса должно быть объектом JSON.")
    if len(encode(payload).encode()) > MAX_BYTES:
        raise RequestError(413, "Предел размера запроса — 1 МБ.")
    if method == "POST" and path == "/api/diagnose":
        vehicle, session = payload.get("vehicle_id"), payload.get("session_id")
        if not all(isinstance(v, str) and len(v) <= 80 and v.strip() for v in (vehicle, session)):
            raise RequestError(422, "Укажите машину и сессию диагностики.")
        report = neuro_api.diagnose(vehicle, session)
        status, case = api("POST", "/api/cases", {"report": report}, owner)
        with closing(connect()) as db:
            record_event(db, case["id"], "diagnose", report["status"])
        return status, case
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
        match = re.fullmatch(r"/api/cases/([0-9a-f]{16})(?:/(chat|draft|confirm|deliver|instruction|history|ticket\.json))?", path)
        if not match:
            raise RequestError(404, "Маршрут не найден.")
        key, action = match.groups()
        row = case_row(db, owner, key)
        if method == "GET" and not action:
            return 200, snapshot(db, row)
        report = json.loads(row["report"])
        asset_id = report.get("vehicle_id") or report.get("vehicle") or report.get("asset_id")
        if method == "GET" and action == "history":
            return 200, vehicle_history(db, owner, asset_id)
        if method == "POST" and action == "instruction":
            return 200, engine.localize(json.loads(row["analysis"]), payload.get("language", "ru"))
        if method == "POST" and action == "deliver":
            if not db.execute("SELECT 1 FROM audit WHERE case_id=? AND tool='diagnose' LIMIT 1", (key,)).fetchone():
                raise RequestError(409, "Для передачи в ТОиР выполните диагностику машины из парка.")
            delivery = order_delivery.deliver(db, key, report, json.loads(row["analysis"]))
            record_event(db, key, "toir", delivery["status"])
            return (200 if delivery["status"] == "delivered" else 202), {"delivery": delivery}
        if method == "POST" and action == "chat":
            question = payload.get("question")
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000:
                raise RequestError(400, "Введите вопрос длиной до 2000 символов.")
            history = turns(db, key)
            if len(history) >= 80:
                raise RequestError(429, "Достигнут лимит вопросов для этого разбора.")
            report = json.loads(row["report"])
            pages = json.loads(row["pages"])
            model_calls = []
            tool = agent_tools.choose(question, calls=model_calls)
            if tool == "diagnose" and not (report.get("vehicle_id") and report.get("session_id")):
                tool = "manual"
            def read_manual():
                return engine.answer(report, pages, question.strip(), calls=model_calls, history=[
                    entry for turn in history[-8:] for entry in (
                        {"role": "user", "content": turn["question"]},
                        {"role": "assistant", "text": turn.get("original_text") or turn["text"], "sources": turn["sources"]})])
            def fresh_diagnosis():
                _, case = api("POST", "/api/diagnose", report, owner)
                return {"text": case["analysis"]["summary"], "sources": case["analysis"]["sources"],
                        "case_id": case["id"], "mode": "report"}
            def make_draft():
                _, result = api("POST", f"/api/cases/{key}/draft", {}, owner)
                return {"text": "Черновик " + result["ticket"]["id"] + " готов. Проверьте работы в разделе «Заявка ТОиР».",
                        "sources": [], "mode": "draft", **result}
            def history_summary():
                h = vehicle_history(db, owner, asset_id)
                return history_answer(h, question, report)
            registry = {"manual": read_manual, "diagnose": fresh_diagnosis, "draft": make_draft, "history": history_summary}
            result = registry[tool]()
            if payload.get("language", "ru") != "ru":
                result = engine.localize_answer(result, payload["language"])
            result["tool"] = tool
            result["model_calls"] = model_calls
            record_event(db, key, "chat." + tool, result["mode"])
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
                    if report.get("status") in {"normal", "check_failed"}:
                        raise RequestError(409, "Заявка на дефектовку доступна при выявленном отклонении.")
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
                    if report.get("status") == "anomaly" and db.execute(
                            "SELECT 1 FROM audit WHERE case_id=? AND tool='diagnose' LIMIT 1", (key,)).fetchone():
                        ticket["toir_payload"] = order_delivery.payload_for(report, a)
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
            if row["delivery"]:
                ticket["delivery"] = json.loads(row["delivery"])
            return 200, ticket
        raise RequestError(405, "Метод недоступен.")


def dispatch(method, path, payload, owner):
    try:
        status, obj = api(method, path, payload, owner)
    except (RequestError, order_delivery.DeliveryError, neuro_api.NeuroError) as exc:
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
            if self.command == "GET" and path.startswith("/manuals/"):
                target = web_file(path)
                if not target or not target.is_file():
                    raise RequestError(404, "Руководство отсутствует на этом стенде.")
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Length", str(target.stat().st_size))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "private, max-age=3600")
                self.end_headers()
                try:
                    with target.open("rb") as stream:
                        shutil.copyfileobj(stream, self.wfile, length=128 * 1024)
                except (ConnectionResetError, BrokenPipeError):
                    pass
                return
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
                target = web_file(path)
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
    import sys
    if "--stack" in sys.argv[1:]:
        from runtime_stack import serve
        serve()
        sys.exit(0)
    ThreadingHTTPServer((os.getenv("BIND", "0.0.0.0"), int(os.getenv("PORT", "8080"))), Handler).serve_forever()
