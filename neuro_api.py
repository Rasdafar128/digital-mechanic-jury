"""Client for NeuroDVS v6 and standalone mock implementation on the supplied synthetic fleet."""

import argparse
import copy
import json
import os
import re
import socket
import sqlite3
from contextlib import closing
from functools import lru_cache
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import error, request

ROOT = Path(__file__).resolve().parent
LIMIT = 1024 * 1024
DIAGNOSIS_FIELDS = (
    "vehicle_id",
    "session_id",
    "status",
    "anomaly_type",
    "anomaly_title",
    "anomaly_score",
    "confidence",
    "signal_quality",
    "description",
    "model_version",
)
FAULT = re.compile(r"F(?:0[1-9]|1[0-4])\Z")
LEGACY = {"fault_id", "diagnosis", "priority", "works", "parts", "source_pages"}


class NeuroError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


class TicketNotSent(NeuroError):
    """The initial connection failed before the ticket POST could be sent."""


class _NoTicketRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The first receiver could already have accepted the POST.
        return None


def _open_service(req, *, timeout, ticket):
    if not ticket:
        return request.urlopen(req, timeout=timeout)
    try:
        return request.build_opener(_NoTicketRedirect).open(req, timeout=timeout)
    except error.URLError as exc:
        if isinstance(exc.reason, (ConnectionRefusedError, socket.gaierror)):
            raise TicketNotSent(502, "Не удалось установить соединение с ТОиР.") from exc
        raise


@lru_cache(maxsize=2)
def _fleet(path):
    with open(path, encoding="utf-8") as source:
        return {v["vehicle_id"]: v for v in json.load(source)["vehicles"]}


def _vehicles():
    return _fleet(os.environ.get("MOCK_DATA_PATH") or ROOT / "fixtures/vehicles.json")


def fleet():
    return copy.deepcopy(list(_vehicles().values()))


def _base(service):
    key, alias = {
        "ml": ("ML_API_BASE_URL", "MOCK_ML_URL"),
        "toir": ("TOIR_API_BASE_URL", "MOCK_TOIR_URL"),
    }[service]
    return (os.getenv(key) or os.getenv(alias) or "").strip().rstrip("/")


def modes():
    return {
        service: "http" if _base(service) else "fixture" for service in ("ml", "toir")
    }


def _post(url, payload, expected, *, ticket=False):
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
    req = request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with _open_service(req, timeout=7, ticket=ticket) as response:
            raw = response.read(LIMIT + 1)
            if response.status != expected or len(raw) > LIMIT:
                raise NeuroError(502, "Внешний сервис вернул ответ вне контракта.")
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                raise NeuroError(502, "Внешний сервис вернул неверный формат JSON.")
            return obj
    except error.HTTPError as exc:
        exc.close()
        if exc.code in (404, 418, 422):
            raise NeuroError(exc.code, f"Сервис отклонил запрос ({exc.code}).") from exc
        raise NeuroError(502, f"Внешний сервис вернул HTTP {exc.code}.") from exc
    except (OSError, ValueError, HTTPException) as exc:
        raise NeuroError(502, "Не получен корректный ответ внешнего сервиса.") from exc


def _session(vehicle_id, session_id):
    if not all(isinstance(x, str) and x for x in (vehicle_id, session_id)):
        raise NeuroError(422, "Заполните vehicle_id и session_id.")
    vehicle = _vehicles().get(vehicle_id)
    if not vehicle:
        raise NeuroError(404, "vehicle_id not found")
    session = next(
        (s for s in vehicle["sessions"] if s["session_id"] == session_id), None
    )
    if not session:
        raise NeuroError(404, "session_id not found for this vehicle_id")
    return vehicle, session


def _fixture_diagnose(vehicle_id, session_id):
    _, session = _session(vehicle_id, session_id)
    return {field: session[field] for field in DIAGNOSIS_FIELDS}


def diagnose(vehicle_id, session_id):
    vehicle, _ = _session(vehicle_id, session_id)
    base = _base("ml")
    if base:
        result = _post(
            base + "/diagnose",
            {"vehicle_id": vehicle_id, "session_id": session_id},
            200,
        )
        if (
            not set(DIAGNOSIS_FIELDS).issubset(result)
            or result["vehicle_id"] != vehicle_id
            or result["session_id"] != session_id
            or result["status"] not in ("normal", "anomaly", "check_failed")
            or result["signal_quality"] not in ("good", "warning", "bad")
        ):
            raise NeuroError(502, "Ответ ML не соответствует запрошенной проверке.")
        if any(
            x is not None and (type(x) not in (int, float) or not 0 <= x <= 1)
            for x in (result["confidence"], result["anomaly_score"])
        ):
            raise NeuroError(502, "Некорректные значения уверенности или оценки ML.")
        if result["status"] == "anomaly" and not FAULT.fullmatch(
            str(result["anomaly_type"])
        ):
            raise NeuroError(502, "ML вернул неизвестный тип отклонения.")
        result = {f: result[f] for f in DIAGNOSIS_FIELDS}
    else:
        result = _fixture_diagnose(vehicle_id, session_id)
    return {**result, "engine_model": vehicle["engine_model"]}


def _validate_ticket(payload):
    if not isinstance(payload, dict):
        raise NeuroError(422, "Нужен JSON заявки.")
    operations, parts, refs = (
        payload.get(k) for k in ("operations", "spare_parts", "references")
    )
    valid = (
        all(
            isinstance(payload.get(k), str) and payload[k]
            for k in ("vehicle_id", "session_id", "conclusion")
        )
        and FAULT.fullmatch(str(payload.get("anomaly_type", "")))
        and payload.get("urgency") in ("low", "medium", "high")
        and isinstance(operations, list)
        and operations
        and all(isinstance(x, str) for x in operations)
        and isinstance(parts, list)
        and all(isinstance(x, str) for x in parts)
        and isinstance(refs, list)
        and refs
        and all(
            isinstance(r, dict)
            and isinstance(r.get("manual"), str)
            and r["manual"]
            and type(r.get("pdf_page")) is int
            and r["pdf_page"] >= 1
            for r in refs
        )
    )
    if not valid:
        old = LEGACY.intersection(payload) or (
            isinstance(refs, list)
            and any(
                isinstance(r, dict) and {"document", "page"}.intersection(r)
                for r in refs
            )
        )
        raise NeuroError(
            418 if old else 422, "Ожидается заявка в формате Mock ТОиР v6."
        )
    _session(payload["vehicle_id"], payload["session_id"])


def _ticket_db():
    directory = Path(os.getenv("DATA_DIR") or ROOT / "data")
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "neuro_fixture.sqlite3", timeout=8)
    db.execute(
        "CREATE TABLE IF NOT EXISTS tickets (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
    )
    return db


def _fixture_submit(payload):
    _validate_ticket(payload)
    with closing(_ticket_db()) as db, db:
        row = db.execute(
            "INSERT INTO tickets(payload) VALUES (?)",
            (json.dumps(payload, ensure_ascii=False),),
        )
        return {"ticket_id": f"TKT-{row.lastrowid:04d}", "status": "created"}


def submit(ticket_payload):
    base = _base("toir")
    if not base:
        return _fixture_submit(ticket_payload)
    _validate_ticket(ticket_payload)
    result = _post(base + "/tickets", ticket_payload, 201, ticket=True)
    if (
        result.get("status") != "created"
        or not isinstance(result.get("ticket_id"), str)
        or not result["ticket_id"].strip()
    ):
        raise NeuroError(502, "Сервис ТОиР не вернул номер созданной заявки.")
    return {"ticket_id": result["ticket_id"], "status": "created"}


class MockHandler(BaseHTTPRequestHandler):
    def reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, {"detail": "Not Found"})
        if self.server.service == "ml":
            vehicles = _vehicles().values()
            data = {
                "service": "mock-ml",
                "vehicles": len(vehicles),
                "sessions": sum(len(v["sessions"]) for v in vehicles),
            }
        else:
            with closing(_ticket_db()) as db:
                data = {
                    "service": "mock-toir",
                    "tickets": db.execute("SELECT count(*) FROM tickets").fetchone()[0],
                }
        self.reply(200, {"status": "ok", **data})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= LIMIT:
                return self.reply(413, {"detail": "Нужен JSON до 1 МБ."})
            obj = json.loads(self.rfile.read(length))
            if not isinstance(obj, dict):
                raise NeuroError(422, "Нужен объект JSON.")
            if self.server.service == "ml" and self.path == "/diagnose":
                self.reply(
                    200, _fixture_diagnose(obj.get("vehicle_id"), obj.get("session_id"))
                )
            elif self.server.service == "toir" and self.path == "/tickets":
                self.reply(201, _fixture_submit(obj))
            else:
                self.reply(404, {"detail": "Not Found"})
        except NeuroError as exc:
            self.reply(exc.status, {"detail": str(exc)})
        except (ValueError, RecursionError):
            self.reply(422, {"detail": "Некорректный JSON."})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", choices=("ml", "toir"), required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), MockHandler) as httpd:
        httpd.service = args.service
        httpd.serve_forever()
