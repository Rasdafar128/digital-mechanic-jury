"""Private-chat adapter for the Digital Mechanic API."""

import json
import os
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path
from urllib import error, request

import server
from order_delivery import PRIORITIES


HELP = (
    "Цифровой механик помогает разобрать результат проверки двигателя.\n\n"
    "Пришлите ML-отчёт текстом в формате JSON или файлом .json до 1 МБ.\n"
    "/fleet — выбрать машину и проверку\n"
    "/demo — открыть проверку ЯМЗ-536 из парка НейроДВС\n"
    "Напишите вопрос по текущему отчёту, например «Какой должен быть зазор?»\n"
    "/draft — посмотреть заявку на дефектовку\n"
    "/confirm ИД [low|medium|high] [согласен] — подтвердить черновик с выбранным приоритетом\n"
    "/export — скачать подтверждённую заявку в JSON"
)
NO_CASE = (
    "Пришлите отчёт текстом, файлом .json или откройте учебный разбор командой /demo."
)


def state_db():
    directory = Path(os.environ.get("DATA_DIR", server.ROOT / "data"))
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "telegram.sqlite3", timeout=8)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (chat INTEGER PRIMARY KEY, active TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS checkpoint (singleton INTEGER PRIMARY KEY, offset INTEGER NOT NULL);
        INSERT OR IGNORE INTO checkpoint VALUES(1,0);
        CREATE TABLE IF NOT EXISTS outbox (id INTEGER PRIMARY KEY, reply TEXT NOT NULL);
    """)
    columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
    if "verified_check" not in columns:
        with db:
            db.execute(
                "ALTER TABLE sessions ADD COLUMN verified_check INTEGER NOT NULL DEFAULT 0"
            )
    return db


class ServiceError(Exception):
    pass


def workflow(owner, method, path, payload=None):
    status, data, _ = server.dispatch(method, path, payload or {}, owner)
    if status >= 400:
        raise ServiceError(data.get("error", "Не удалось выполнить запрос."))
    return data


def citations(pages):
    return "\n".join(
        f"[{i}] {p['source']}, стр. PDF {p.get('pdf_page', p['page'])}\n{p.get('url', '')}".rstrip()
        for i, p in enumerate(pages[:3], 1)
    )


def parse_report(raw):
    try:
        obj = json.loads(raw)
    except (ValueError, RecursionError):
        raise ServiceError(
            "Не удалось прочитать JSON. Проверьте кодировку UTF-8 и синтаксис."
        )
    if not isinstance(obj, dict) or not obj:
        raise ServiceError("Отчёт должен быть непустым объектом JSON.")
    return obj


def show_case(db, chat, result, heading, verified_check=False):
    db.execute(
        "INSERT OR REPLACE INTO sessions(chat,active,verified_check) VALUES (?,?,?)",
        (chat, result["id"], verified_check),
    )
    a = result["analysis"]
    blocks = [f"{heading} · {a['model']}", a["summary"]]
    for label, field in (
        ("Возможные причины", "causes"),
        ("Риски", "risks"),
        ("Что проверить", "actions"),
        ("Что нужно уточнить", "limitations"),
    ):
        if a[field]:
            blocks.append(label + "\n" + "\n".join(a[field]))
    next_step = a.get("ticket_block_reason") or "Задайте вопрос или откройте /draft."
    blocks.extend([citations(a["sources"]), next_step])
    return "\n\n".join(filter(None, blocks))


def show_draft(ticket, report):
    if ticket["status"] == "confirmed":
        return f"Заявка {ticket['id']} уже подтверждена. Скачать файл командой /export."
    body = ticket["body"]
    packet = ticket.get("toir_payload")
    command = f"/confirm {ticket['id']}"
    blocks = [f"Черновик {ticket['id']} · {body['model']}", body["reason"]]
    if packet:
        blocks.append("\n".join(packet["operations"]))
        blocks.append("\n".join(f"[{i}] {ref['manual']}, стр. PDF {ref['pdf_page']}"
                                for i, ref in enumerate(packet["references"], 1)))
        blocks.append(f"Предложенный приоритет — {packet['urgency']}. Вы можете выбрать другой.\n"
                      + "\n".join(f"{key} — {PRIORITIES[key]}" for key in ("low", "medium", "high")))
        command += " " + packet["urgency"]
    else:
        blocks.extend(("\n".join(body["actions"]), citations(body["sources"])))
    if report.get("signal_quality") == "warning":
        blocks.append("Качество записи снижено. Чтобы подтвердить заявку с этим предупреждением, добавьте «согласен» в конце команды.")
        command += " согласен"
    consequence = "подтвердить и отправить в ТОиР" if packet else "подтвердить локальный черновик"
    blocks.append(f"Чтобы {consequence}, отправьте команду\n{command}")
    return "\n\n".join(filter(None, blocks))


def answer_message(db, msg, download=None):
    chat = msg["chat"]["id"]
    owner = f"telegram:{chat}"
    raw = msg.get("text", "").strip()
    document = msg.get("document")
    if document:
        if not document.get("file_name", "").lower().endswith(".json"):
            raise ServiceError("Прикрепите файл с расширением .json.")
        if document.get("file_size", 0) > server.MAX_BYTES:
            raise ServiceError("Размер файла должен быть не больше 1 МБ.")
        if download is None:
            raise ServiceError("Пришлите содержимое JSON текстом.")
        report = parse_report(download(document["file_id"]))
        return show_case(
            db,
            chat,
            workflow(owner, "POST", "/api/cases", {"report": report}),
            "Разбор отчёта",
        )
    if raw.startswith(("{", "[")):
        if len(raw.encode("utf-8")) > server.MAX_BYTES:
            raise ServiceError("Размер текста должен быть не больше 1 МБ.")
        return show_case(
            db,
            chat,
            workflow(owner, "POST", "/api/cases", {"report": parse_report(raw)}),
            "Разбор отчёта",
        )
    parts = raw.split(maxsplit=1)
    cmd = parts[0].split("@", 1)[0].lower() if parts else ""
    if cmd in ("/start", "/help"):
        return HELP
    arg = parts[1].upper().split() if len(parts) == 2 else []
    if cmd == "/fleet":
        vehicles = workflow(owner, "GET", "/api/fleet")["vehicles"]
        try:
            page = int(arg[0]) if arg else 1
        except ValueError:
            return "Укажите номер страницы, например /fleet 2."
        total = (len(vehicles) + 9) // 10
        if not 1 <= page <= total:
            return f"Укажите страницу от 1 до {total}."
        lines = [f"Парк НейроДВС · {len(vehicles)} машин · стр. {page} из {total}"]
        for v in vehicles[(page - 1) * 10 : page * 10]:
            lines.append(
                f"{v['model']} · {v['engine_model']}\n/check {v['vehicle_id']}"
            )
        if page < total:
            lines.append(f"Следующая страница: /fleet {page + 1}")
        return "\n\n".join(lines)
    if cmd == "/check" and len(arg) == 1:
        vehicles = workflow(owner, "GET", "/api/fleet")["vehicles"]
        v = next((v for v in vehicles if v["vehicle_id"] == arg[0]), None)
        if v is None:
            return "Машина не найдена. Откройте /fleet."
        lines = [f"{v['model']} · {v['vehicle_id']} · {v['engine_model']}"]
        for session in reversed(v["sessions"]):
            lines.append(
                f"{session['checked_at'][:10]} · /check {v['vehicle_id']} {session['session_id']}"
            )
        return "\n\n".join(lines)
    if cmd in ("/check", "/demo"):
        if cmd == "/demo":
            arg = ["O658MX98", "S-0063"]
        if len(arg) != 2:
            return "Выберите проверку в /fleet или укажите /check НОМЕР_ТС ID_ПРОВЕРКИ."
        case = workflow(
            owner, "POST", "/api/diagnose", {"vehicle_id": arg[0], "session_id": arg[1]}
        )
        return show_case(
            db, chat, case, f"Проверка {arg[0]} · {arg[1]}", verified_check=True
        )
    row = db.execute(
        "SELECT active,verified_check FROM sessions WHERE chat=?", (chat,)
    ).fetchone()
    if not row:
        return NO_CASE
    path = f"/api/cases/{row[0]}"
    if cmd == "/draft":
        ticket = workflow(owner, "POST", path + "/draft")["ticket"]
        return show_draft(ticket, workflow(owner, "GET", path)["report"])
    if cmd == "/confirm":
        valid = re.fullmatch(r"(DM-[A-F0-9]{10})(?:\s+(low|medium|high))?(?:\s+(согласен))?",
                             parts[1].strip() if len(parts) == 2 else "", re.I)
        if not valid:
            return "Посмотрите /draft. Формат команды /confirm ИД [low|medium|high] [согласен]."
        confirmation = {"ticket_id": valid[1].upper()}
        if valid[2]:
            confirmation["urgency"] = valid[2].lower()
        if valid[3]:
            confirmation["acknowledge_warning"] = True
        result = workflow(owner, "POST", path + "/confirm", confirmation)
        text = f"Заявка {result['ticket']['id']} подтверждена."
        if row[1]:
            delivery = workflow(owner, "POST", path + "/deliver")["delivery"]
            if delivery["status"] == "delivered":
                text += f" Номер ТОиР: {delivery['receipt_id']}."
            elif delivery["status"] == "not_sent":
                text += f" {delivery['message']} Для повтора: /confirm {result['ticket']['id']}."
            elif delivery["status"] == "pending":
                text += " " + (delivery.get("message") or "Ожидается подтверждение приёма в ТОиР.")
            else:
                text += " ТОиР отклонил передачу: " + delivery.get(
                    "message", "проверьте поля."
                )
        return text + " Скачать JSON: /export."
    if cmd == "/export":
        return {"ticket": workflow(owner, "GET", path + "/ticket.json")}
    if not raw or raw.startswith("/"):
        return HELP
    result = workflow(owner, "POST", path + "/chat", {"question": raw})
    if result.get("tool") == "draft" and result.get("ticket"):
        return show_draft(result["ticket"], workflow(owner, "GET", path)["report"])
    if result.get("tool") == "diagnose" and result.get("case_id"):
        db.execute(
            "UPDATE sessions SET active=?, verified_check=1 WHERE chat=?",
            (result["case_id"], chat),
        )
    return "\n\n".join(filter(None, (result["text"], citations(result["sources"]))))


def process_update(db, update, send, download=None):
    ident = update["update_id"]
    if ident < db.execute("SELECT offset FROM checkpoint").fetchone()[0]:
        return
    with db:
        stored = db.execute("SELECT reply FROM outbox WHERE id=?", (ident,)).fetchone()
        if stored:
            reply = json.loads(stored[0])
        else:
            msg = update.get("message", {})
            chat = msg.get("chat", {})
            reply = None
            if chat.get("type") == "private" and isinstance(chat.get("id"), int):
                try:
                    result = answer_message(db, msg, download)
                except ServiceError as exc:
                    result = str(exc)
                reply = {"chat": chat["id"], "result": result}
            db.execute(
                "INSERT INTO outbox VALUES(?,?)",
                (ident, json.dumps(reply, ensure_ascii=False)),
            )
    if reply:
        send(reply["chat"], reply["result"])
    with db:
        db.execute("UPDATE checkpoint SET offset=?", (ident + 1,))
        db.execute("DELETE FROM outbox WHERE id=?", (ident,))


class TelegramError(Exception):
    def __init__(self, code, retry_after=3):
        super().__init__(f"Telegram API: {code}")
        self.code, self.retry_after = code, retry_after


class Telegram:
    def __init__(self, token):
        self.base = "https://api.telegram.org/bot" + token + "/"
        self.file_base = "https://api.telegram.org/file/bot" + token + "/"

    def call(self, method, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = request.Request(
            self.base + method, data=data, headers={"Content-Type": content_type}
        )
        try:
            with request.urlopen(req, timeout=45) as response:
                obj = json.load(response)
        except error.HTTPError as exc:
            try:
                obj = json.load(exc)
            except (ValueError, OSError):
                obj = {"error_code": exc.code}
        if not obj.get("ok"):
            raise TelegramError(
                obj.get("error_code", 500),
                obj.get("parameters", {}).get("retry_after", 3),
            )
        return obj.get("result")

    def download(self, file_id):
        try:
            meta = self.call("getFile", {"file_id": file_id})
        except TelegramError as exc:
            if exc.code in (400, 403):
                raise ServiceError(
                    "Telegram не предоставил файл. Прикрепите его повторно."
                )
            raise
        if meta.get("file_size", 0) > server.MAX_BYTES:
            raise ServiceError("Размер файла должен быть не больше 1 МБ.")
        path = meta.get("file_path")
        if (
            not isinstance(path, str)
            or not re.fullmatch(r"[\w./-]+", path)
            or ".." in path.split("/")
        ):
            raise ServiceError(
                "Telegram не вернул путь к файлу. Прикрепите отчёт повторно."
            )
        try:
            with request.urlopen(self.file_base + path, timeout=30) as response:
                content = response.read(server.MAX_BYTES + 1)
        except error.HTTPError as exc:
            if exc.code in (400, 403, 404):
                raise ServiceError("Вложение недоступно. Прикрепите отчёт повторно.")
            raise
        if len(content) > server.MAX_BYTES:
            raise ServiceError("Размер файла должен быть не больше 1 МБ.")
        try:
            return content.decode("utf-8-sig")
        except UnicodeError:
            raise ServiceError("Сохраните JSON в кодировке UTF-8 и отправьте снова.")

    def send(self, chat, result):
        try:
            if isinstance(result, str):
                # Limit by UTF-16 code units, the Telegram message size unit.
                text = result.encode("utf-16-le")[:8100].decode("utf-16-le", "ignore")
                self.call(
                    "sendMessage",
                    {
                        "chat_id": chat,
                        "text": text,
                        "link_preview_options": {"is_disabled": True},
                    },
                )
                return
            ticket = result["ticket"]
            boundary = secrets.token_hex(18)
            document = json.dumps(ticket, ensure_ascii=False, indent=2)
            body = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
                f'filename="{ticket["id"]}.json"\r\nContent-Type: application/json\r\n\r\n'
                f"{document}\r\n--{boundary}--\r\n"
            ).encode()
            self.call("sendDocument", body, f"multipart/form-data; boundary={boundary}")
        except TelegramError as exc:
            # A blocked bot or deleted private chat cannot consume the queued response.
            if exc.code not in (400, 403):
                raise
            print(f"Доставка отклонена Telegram ({exc.code})", file=sys.stderr)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not re.fullmatch(r"[0-9]+:[\w-]+", token):
        sys.exit("Задайте TELEGRAM_BOT_TOKEN для запуска Telegram-бота.")
    client = Telegram(token)
    db = state_db()
    try:
        while True:
            try:
                offset = db.execute("SELECT offset FROM checkpoint").fetchone()[0]
                updates = client.call(
                    "getUpdates",
                    {"offset": offset, "timeout": 30, "allowed_updates": ["message"]},
                )
                for update in updates:
                    process_update(db, update, client.send, client.download)
            except TelegramError as exc:
                if exc.code in (401, 404, 409):
                    sys.exit(
                        f"Telegram вернул {exc.code}. Проверьте токен, webhook и другие экземпляры бота."
                    )
                time.sleep(max(1, min(exc.retry_after, 120)))
            except (OSError, ValueError) as exc:
                print(f"Повтор подключения: {type(exc).__name__}", file=sys.stderr)
                time.sleep(3)
    finally:
        db.close()


if __name__ == "__main__":
    main()
