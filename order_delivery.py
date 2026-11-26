"""Persist delivery intent before POST so a duplicate click cannot register twice."""
import json
import re
import neuro_api


class DeliveryError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def payload_for(report, analysis):
    if report.get("status") != "anomaly" or not re.fullmatch(r"F(0[1-9]|1[0-4])", str(report.get("anomaly_type", ""))):
        raise DeliveryError(409, "Для передачи требуется результат ML типа anomaly с кодом F01–F14.")
    if not report.get("vehicle_id") or not report.get("session_id"):
        raise DeliveryError(409, "Выберите машину и диагностическую сессию.")
    refs = []
    for page in analysis.get("sources", []):
        physical = page.get("pdf_page")
        if type(physical) is not int or physical < 1:
            continue
        item = {"manual": page["source"], "pdf_page": physical}
        if item not in refs:
            refs.append(item)
    if not refs:
        raise DeliveryError(409, "Передача требует хотя бы одну подтверждённую страницу PDF для этой модели.")
    score = report.get("anomaly_score")
    urgency = "high" if type(score) in (int, float) and score >= 0.85 else "medium"
    return {"vehicle_id": report["vehicle_id"], "session_id": report["session_id"],
            "anomaly_type": report["anomaly_type"], "conclusion": analysis["summary"],
            "urgency": urgency, "operations": analysis["actions"] or ["Провести очную дефектовку по указанному руководству."],
            "spare_parts": [], "references": refs}


def read_delivery(db, key):
    row = db.execute("SELECT record FROM deliveries WHERE case_id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def deliver(db, key, report, analysis):
    record = {"status": "pending", "receipt_id": None, "target": "demo", "transport": neuro_api.modes()["toir"]}
    with db:
        db.execute("BEGIN IMMEDIATE")
        ticket = json.loads(db.execute("SELECT ticket FROM cases WHERE id=?", (key,)).fetchone()[0] or "null")
        if not ticket or ticket.get("status") != "confirmed":
            raise DeliveryError(409, "Перед передачей заявки требуется подтверждение механика.")
        old = read_delivery(db, key)
        if old and old["status"] in {"delivered", "pending"}:
            return old
        if "toir_payload" not in ticket:
            # Older fleet tickets predate the stored ТОиР packet. Freeze it
            # with the first delivery attempt, including possible retries.
            ticket["toir_payload"] = payload_for(report, analysis)
            db.execute("UPDATE cases SET ticket=? WHERE id=?", (json.dumps(ticket, ensure_ascii=False), key))
        payload = ticket["toir_payload"]
        identity = ("vehicle_id", "session_id", "anomaly_type")
        if not isinstance(payload, dict) or any(payload.get(k) != report.get(k) for k in identity):
            raise DeliveryError(409, "Машина, сеанс или код отклонения в заявке не совпадают с результатом ML.")
        db.execute("INSERT OR REPLACE INTO deliveries VALUES(?,?)", (key, json.dumps(record)))
    try:
        receipt = neuro_api.submit(payload)
    except neuro_api.NeuroError as exc:
        # A timeout can follow a successful POST. Never generate a duplicate automatically.
        record["status"] = "rejected" if exc.status in (400, 404, 418, 422) else "pending"
        record["message"] = (str(exc) if record["status"] == "rejected" else
                             "Квитанция не получена. Проверьте регистрацию в ТОиР по машине "
                             f"{payload['vehicle_id']} и сеансу {payload['session_id']}.")
    else:
        record.update(status="delivered", receipt_id=receipt["ticket_id"])
    with db:
        db.execute("UPDATE deliveries SET record=? WHERE case_id=?", (json.dumps(record), key))
    return record
