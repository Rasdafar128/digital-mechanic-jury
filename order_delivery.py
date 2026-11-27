"""Persist delivery intent before POST so a duplicate click cannot register twice."""
import json
import re
import neuro_api

PRIORITIES = {
    "high": "Дефектовка до выпуска в рейс.",
    "medium": "Дефектовка на ближайшем ТО, машина работает под наблюдением.",
    "low": "Машина работает, узел проверяют на следующей проверке.",
}


class DeliveryError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)

def check_admissible(report, analysis):
    if analysis.get("ticket_block_reason"):
        raise DeliveryError(409, analysis["ticket_block_reason"])
    if report.get("signal_quality") == "bad" or analysis.get("status") == "check_failed":
        raise DeliveryError(409, "Запись отклонена. Повторите запись до оформления заявки.")
    if analysis.get("status") == "model_mismatch":
        raise DeliveryError(409, "Тип отклонения не соответствует двигателю. Уточните данные до оформления заявки.")
    if report.get("status") in {"normal", "check_failed"}:
        raise DeliveryError(409, "Заявка на дефектовку доступна при выявленном отклонении.")


def payload_for(report, analysis):
    check_admissible(report, analysis)
    if report.get("status") != "anomaly" or not re.fullmatch(r"F(0[1-9]|1[0-4])", str(report.get("anomaly_type", ""))):
        raise DeliveryError(409, "Для передачи требуется результат ML типа anomaly с кодом F01–F14.")
    if not report.get("vehicle_id") or not report.get("session_id"):
        raise DeliveryError(409, "Выберите машину и диагностическую сессию.")
    refs = []
    for page in analysis.get("ticket_sources", []):
        physical = page.get("pdf_page")
        if type(physical) is not int or physical < 1:
            continue
        item = {"manual": page["source"], "pdf_page": physical}
        if item not in refs:
            refs.append(item)
    operations = analysis.get("ticket_operations")
    if not refs or not operations:
        raise DeliveryError(409, "В руководстве на этот двигатель нет подтверждённой процедуры для найденного отклонения. Оформите очную дефектовку по порядку автопарка.")
    score = report.get("anomaly_score")
    urgency = "high" if type(score) in (int, float) and score >= 0.85 else "medium"
    return {"vehicle_id": report["vehicle_id"], "session_id": report["session_id"],
            "anomaly_type": report["anomaly_type"], "conclusion": analysis["summary"],
            "urgency": urgency, "operations": operations,
            "spare_parts": [], "references": refs}

def attach_packet(ticket, report, analysis):
    packet = payload_for(report, analysis)
    ticket["toir_payload"] = packet
    ticket["recommended_urgency"] = packet["urgency"]
    # Risk citations use the analysis list. Procedure citations in the wire
    # packet instead count only pages that support this fault on this engine.
    pages = list(analysis["sources"])
    by_page = {(p.get("source"), p.get("pdf_page")): i for i, p in enumerate(pages, 1)}
    indexes = {}
    for i, source in enumerate(analysis["ticket_sources"], 1):
        key = (source.get("source"), source.get("pdf_page"))
        if key not in by_page:
            pages.append(source)
            by_page[key] = len(pages)
        indexes[i] = by_page[key]
    def body_citation(match):
        return f"[{indexes[int(match[1])]}]"
    ticket["body"]["actions"] = [re.sub(r"\[(\d+)\]", body_citation, action) for action in packet["operations"]]
    ticket["body"]["sources"] = pages


def read_delivery(db, key):
    row = db.execute("SELECT record FROM deliveries WHERE case_id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def deliver(db, key, report, analysis):
    record = {"status": "pending", "receipt_id": None, "target": "demo", "transport": neuro_api.modes()["toir"]}
    with db:
        db.execute("BEGIN IMMEDIATE")
        ticket = json.loads(db.execute("SELECT ticket FROM cases WHERE id=?", (key,)).fetchone()[0] or "null")
        old = read_delivery(db, key)
        if ticket and ticket.get("status") == "confirmed" and old and old["status"] in {"delivered", "pending"}:
            return old
        check_admissible(report, analysis)
        if not ticket or ticket.get("status") != "confirmed":
            raise DeliveryError(409, "Перед передачей заявки требуется подтверждение механика.")
        if report.get("signal_quality") == "warning" and not ticket.get("warning_acknowledged"):
            raise DeliveryError(409, "Перед передачей необходимо подтвердить предупреждение о качестве записи.")
        if "toir_payload" not in ticket:
            # Older fleet tickets predate the stored ТОиР packet. Freeze it
            # with the first delivery attempt, including possible retries.
            ticket["toir_payload"] = payload_for(report, analysis)
            ticket["schema_version"] = 2
            db.execute("UPDATE cases SET ticket=? WHERE id=?", (json.dumps(ticket, ensure_ascii=False), key))
        payload = ticket["toir_payload"]
        identity = ("vehicle_id", "session_id", "anomaly_type")
        if not isinstance(payload, dict) or any(payload.get(k) != report.get(k) for k in identity):
            raise DeliveryError(409, "Машина, сеанс или код отклонения в заявке не совпадают с результатом ML.")
        if ticket.get("schema_version", 1) < 2:
            reviewed = payload_for(report, analysis)
            if any(payload.get(k) != reviewed[k] for k in ("operations", "spare_parts", "references")):
                raise DeliveryError(409, "Работы в сохранённой заявке не подтверждены актуальными страницами руководства. Откройте новую диагностику и проверьте черновик.")
        db.execute("INSERT OR REPLACE INTO deliveries VALUES(?,?)", (key, json.dumps(record)))
    try:
        receipt = neuro_api.submit(payload)
    except neuro_api.TicketNotSent:
        record.update(status="not_sent", message="ТОиР недоступна. Заявка сохранена. Повторите передачу после восстановления связи.")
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
