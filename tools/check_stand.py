"""Verify a deployed NeuroDVS stand from a clean HTTP session using the organizer's fixtures."""
import argparse
import hashlib
from http.client import HTTPException
from http.cookiejar import CookieJar
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
JURY_FILES = ("demo/pitch.mp4", "demo/demo.mp4", "demo/pitch.ru.vtt",
              "economics/request-cost.xlsx", "economics/unit-economics.xlsx", "submission/solution.pdf")


class CheckFailed(Exception):
    pass


def require(test, message):
    if not test:
        raise CheckFailed(message)


class Stand:
    def __init__(self, base):
        parsed = urlsplit(base)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise CheckFailed("Укажите HTTP(S) адрес стенда без учётных данных.")
        self.base = base.rstrip("/")
        self.http = build_opener(HTTPCookieProcessor(CookieJar()))

    def get_bytes(self, path, length):
        with self.http.open(Request(self.base + path), timeout=15) as res:
            return res.read(length)

    def api(self, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        with self.http.open(req, timeout=35) as res:
            return json.load(res)


def verify_download(base, path, size, expected_digest):
    # Jury downloads must work in a new browser, independent of the chat cookie.
    digest = hashlib.sha256()
    received = 0
    try:
        with urlopen(Request(base + path, headers={"Accept-Encoding": "identity"}), timeout=20) as res:
            require(res.status == 200, f"{path} вернул HTTP {res.status}.")
            while chunk := res.read(min(256 * 1024, size - received + 1)):
                received += len(chunk)
                require(received <= size, f"{path} превышает размер файла выпуска.")
                digest.update(chunk)
    except (OSError, HTTPException) as exc:
        if isinstance(exc, HTTPError):
            exc.close()
        raise CheckFailed(f"Не удалось скачать {path}. {exc}") from exc
    require(received == size, f"{path} скачан не полностью ({received} из {size} байт).")
    require(digest.hexdigest() == expected_digest, f"Содержимое {path} отличается от файла выпуска.")


def verify_private_citation(stand, case_id):
    page = stand.api(f"/api/cases/{case_id}/citation/ymz536-re/173")
    quote = page.get("quote") or ""
    require(page.get("doc_id") == "ymz536-re" and page.get("pdf_page") == 173 and page.get("manual")
            and 0 < len(quote) <= 600 and re.search("клапан|зазор", quote, re.I),
            "Для выбранной проверки не открылась короткая выдержка о клапанном механизме с листа 173.")
    reader = stand.get_bytes("/manuals/ymz536-re.pdf?case=" + case_id, 2048)
    require(b"<html" in reader.lower(), "Не открылась страница просмотра выдержки.")
    # A fresh client must never receive the original file, including a byte range.
    direct = Request(stand.base + "/manuals/ymz536-re.pdf", headers={"Range": "bytes=0-2047"})
    try:
        with urlopen(direct, timeout=15) as res:
            data = res.read(2048)
            require(res.headers.get_content_type() == "text/html" and b"<html" in data.lower(),
                    "Прямая ссылка на руководство отдаёт файл вместо страницы просмотра.")
    except HTTPError as exc:
        with exc:
            require(exc.code in (403, 404, 416), f"Прямая ссылка вернула неожиданный HTTP {exc.code}.")


def verify_jury_materials(stand, answer):
    norm = re.compile(r"\bвпуск[а-яё]*\b(?:(?!выпуск)[^\d.\n]){0,90}0[,.]30\s*[–—-]\s*0[,.]40\s*мм", re.I)
    paragraphs = [line for line in answer["text"].splitlines() if norm.search(line)]
    require(paragraphs, "В ответе отсутствует норматив для впускных клапанов со страницы 173.")
    citations = set(re.findall(r"\[(\d+)\]", "\n".join(paragraphs)))
    expected_url = "/manuals/ymz536-re.pdf#page=173"
    require(any(str(i) in citations and page.get("model") == "ЯМЗ-536" and page.get("doc_id") == "ymz536-re"
                and page.get("pdf_page") == 173 and page.get("url") == expected_url
                for i, page in enumerate(answer["sources"], 1)),
            "У норматива впускных клапанов должна быть ссылка на физический лист 173 оригинального руководства ЯМЗ-536 на стенде.")
    for name in JURY_FILES:
        local = (ROOT / name).read_bytes()
        verify_download(stand.base, "/" + name, len(local), hashlib.sha256(local).hexdigest())
    calls = answer.get("model_calls") or []
    evidence = next((c for c in reversed(calls) if c.get("stage") == "evidence"), {})
    usage = (evidence.get("prompt_tokens"), evidence.get("completion_tokens"))
    require(not evidence.get("endpoint_unavailable") and all(type(n) is int and n > 0 for n in usage),
            "Вызов модели для выбора выдержки не подтверждён токенами.")
    require(answer.get("mode") == "model" and answer.get("tool") == "manual",
            "Модель ответила, но выбор выдержки для контрольного вопроса не подтверждён.")
    print("Без авторизации скачаны описание решения, оба ролика, субтитры и оба XLSX. "
          f"Совпали SHA-256 всех файлов ({len(JURY_FILES)}). "
          f"Модель выбрала выдержку ({evidence['prompt_tokens']} входных и {evidence['completion_tokens']} выходных токенов).")


def run(stand, register=False, jury=False):
    require(stand.api("/api/health").get("status") == "ok", "Сервис не готов.")
    require(b"<html" in stand.get_bytes("/", 4096).lower(), "Главная страница недоступна.")
    require(stand.get_bytes("/demo/demo.mp4", 12)[4:8] == b"ftyp", "Конкурсный ролик недоступен.")
    require(stand.get_bytes("/economics/unit-economics.xlsx", 4).startswith(b"PK"), "XLSX недоступен.")
    require(stand.get_bytes("/economics/request-cost.xlsx", 4).startswith(b"PK"), "Шаблон стоимости недоступен.")
    require(stand.get_bytes("/demo/pitch.ru.vtt", 6) == b"WEBVTT", "Субтитры недоступны.")
    fleet = stand.api("/api/fleet")["vehicles"]
    require(len(fleet) == 50, "Состав учебного парка отличается от комплекта организатора.")
    case = stand.api("/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0063"})
    require(case["report"].get("anomaly_type") == "F01", "Нет ожидаемого результата ML (F01).")
    path = "/api/cases/" + case["id"]
    answer = stand.api(path + "/chat", {"question": "Какой зазор на впуске?"})
    require(any(s.get("pdf_page") == 173 for s in answer["sources"]), "В ответе нет ожидаемого листа PDF 173.")
    verify_private_citation(stand, case["id"])
    if jury:
        verify_jury_materials(stand, answer)
    drive = stand.api(path + "/chat", {"question": "Можно ли своим ходом перегнать машину на базу?"})
    require(drive["mode"] == "abstain", "Неожиданный ответ о допустимости перегона.")
    bad = stand.api("/api/diagnose", {"vehicle_id": "P456AT178", "session_id": "S-0003"})
    require(bad["report"]["status"] == "check_failed" and not bad["analysis"]["causes"],
            "Некорректно обработана плохая запись.")
    print("Открыты главная страница и парк из 50 машин. Для F01 в ответе указан лист 173. Проверен сбой записи.")
    if register:
        ticket = stand.api(path + "/draft", {})["ticket"]
        confirmed = stand.api(path + "/confirm", {"ticket_id": ticket["id"], "acknowledge_warning": True, "urgency": "low"})["ticket"]
        require(confirmed.get("warning_acknowledged") and confirmed.get("toir_payload", {}).get("urgency") == "low",
                "В подтверждённой заявке не сохранились выбранный приоритет или предупреждение.")
        delivery = stand.api(path + "/deliver", {})["delivery"]
        require(delivery.get("status") == "delivered" and re.fullmatch(r"TKT-\d+", delivery.get("receipt_id") or ""),
                "Не получена квитанция учебной ТОиР.")
        recorded = stand.api(path).get("delivery") or {}
        require(recorded.get("receipt_id") == delivery["receipt_id"], "Номер не сохранён в истории разбора.")
        exported = stand.api(path + "/ticket.json")
        require(exported.get("id") == ticket["id"] and exported.get("body", {}).get("case_id") == case["id"]
                and exported.get("toir_payload") == confirmed["toir_payload"] and exported.get("delivery") == delivery,
                "В скачанной заявке не совпали разбор, подтверждённый пакет ТОиР или квитанция.")
        print("Учебная ТОиР зарегистрировала заявку", delivery["receipt_id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--jury", action="store_true", help="Сверить файлы выпуска, страницу руководства и ответ API модели")
    parser.add_argument("--register-test-ticket", action="store_true",
                        help="Создать одну подтверждённую заявку в учебном Mock ТОиР")
    args = parser.parse_args()
    try:
        run(Stand(args.url), args.register_test_ticket, args.jury)
    except (CheckFailed, HTTPError, URLError, TimeoutError, OSError, KeyError, ValueError) as exc:
        sys.exit(f"Внешняя проверка не пройдена: {exc}")
    print("Проверенный адрес:", args.url)


if __name__ == "__main__":
    main()
