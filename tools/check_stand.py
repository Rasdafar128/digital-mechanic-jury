"""Verify a deployed NeuroDVS stand from a clean HTTP session using the organizer's fixtures."""
import argparse
from http.cookiejar import CookieJar
import json
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, Request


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


def run(stand, register=False):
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
    drive = stand.api(path + "/chat", {"question": "Можно ли своим ходом перегнать машину на базу?"})
    require(drive["mode"] == "abstain", "Неожиданный ответ о допустимости перегона.")
    bad = stand.api("/api/diagnose", {"vehicle_id": "P456AT178", "session_id": "S-0003"})
    require(bad["report"]["status"] == "check_failed" and not bad["analysis"]["causes"],
            "Некорректно обработана плохая запись.")
    print("Готовы главная страница, видео, XLSX и 50 машин. Проверены F01, лист PDF 173 и плохая запись.")
    if register:
        ticket = stand.api(path + "/draft", {})["ticket"]
        stand.api(path + "/confirm", {"ticket_id": ticket["id"]})
        delivery = stand.api(path + "/deliver", {})["delivery"]
        require(delivery.get("status") == "delivered" and re.fullmatch(r"TKT-\d+", delivery.get("receipt_id") or ""),
                "Не получена квитанция учебной ТОиР.")
        recorded = stand.api(path).get("delivery") or {}
        require(recorded.get("receipt_id") == delivery["receipt_id"], "Номер не сохранён в истории разбора.")
        print("Учебная ТОиР зарегистрировала заявку", delivery["receipt_id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--register-test-ticket", action="store_true",
                        help="Создать одну подтверждённую заявку в учебном Mock ТОиР")
    args = parser.parse_args()
    try:
        run(Stand(args.url), args.register_test_ticket)
    except (CheckFailed, HTTPError, URLError, TimeoutError, OSError, KeyError, ValueError) as exc:
        sys.exit(f"Внешняя проверка не пройдена: {exc}")
    print("Проверенный адрес:", args.url)


if __name__ == "__main__":
    main()
