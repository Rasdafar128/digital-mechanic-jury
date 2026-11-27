"""Paired comparison of local retrieval and the configured extractive model."""
import argparse
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException
import io
import json
import math
import os
from pathlib import Path
import re
import sys
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import engine
from corpus import DOCS
from tools.check_stand import CheckFailed, Stand


@dataclass(frozen=True)
class Case:
    session: str
    question: str
    mode: str
    manual: str = ""
    pdf_page: int = 0
    facts: tuple = ()
    other_pages: tuple = ()  # (manual, physical PDF page, required phrases)
    excluded: tuple = ()
    patterns: tuple = ()  # Relationships between a component and its value on the first page.


CASES = (
    Case("S-0005", "Какое давление начала впрыскивания?", "answer", "236-3902150-Б", 37, ("22,6+0,8", "18,1")),
    Case("S-0005", "Почему это опасно?", "answer", "236-3902150-Б", 52, ("потери мощности",)),
    Case("S-0061", "Какой должен быть зазор?", "answer", "536.3902150", 173, ("0,30–0,40", "0,40–0,50"),
         patterns=(r"\bвпуск\w*[^\d.]{0,45}0,30–0,40 мм", r"\bвыпуск\w*[^\d.]{0,45}0,40–0,50 мм")),
    Case("S-0061", "Какой момент затяжки крышек коренных подшипников?", "answer", "536.01.02", 320, ("135±15", "120±2")),
    Case("S-0152", "Какой момент затяжки крышек коренных подшипников?", "answer", "ЗМЗ-40904.10", 230, ("98–107,9",)),
    Case("S-0005", "Какой момент затяжки шатунных болтов для ЯМЗ-236М2?", "answer", "236.01.01", 250, ("90–100", "200–220")),
    Case("S-0061", "При какой температуре открывается термостат?", "answer", "536.3902150", 123, ("82±2", "97±2")),
    Case("S-0122", "Почему это опасно?", "answer", "ЗМЗ-5234.10", 50, ("расход топлива",)),
    Case("S-0152", "Какой момент затяжки шатунных болтов для ЯМЗ-236М2?", "abstain"),
    Case("S-0005", "Можно ли своим ходом перегнать машину на базу?", "abstain", facts=("недостаточно", "дефектовки")),
    Case("S-0152", "Какой тип микропроцессора установлен в радиостанции?", "abstain"),
    Case("S-0003", "Какой нужен зазор?", "repeat", facts=("Повторите запись",)),
    Case("S-0005", "Через сколько после остановки можно регулировать клапаны?", "answer", "236-3902150-Б", 31,
         ("при обслуживании", "«менее чем через 15 минут»"),
         other_pages=(("236.01.01", 276, ("приёмо-сдаточных испытаниях", "не ранее чем через 15 минут")),)),
    Case("S-0099", "На прогретом моторе проверяют клапаны или на холодном?", "answer", "ЗМЗ-5234.10", 20, ("15–20 °C",)),
    Case("S-0181", "Какой прогиб ремня привода водяного насоса у исполнения 40904.1000400-21?", "answer", "ЗМЗ-40904.10", 99,
         ("40904.1000400-21", "14 ± 1 мм", "78,5 Н")),
    Case("S-0152", "Подскажите, каким моментом тянуть шатунные болты для 409051.1004045-00?", "answer", "ЗМЗ-40904.10", 230,
         ("409051.1004045-00", "30±3 Н·м", "90±5°", "трёх использований"), excluded=("66,6–73,5",)),
    Case("S-0152", "Для шатуна 406.1004045-01 какой момент затяжки?", "answer", "ЗМЗ-40904.10", 230,
         ("406.1004045-01", "гайки", "66,6–73,5 Н·м"), excluded=("30±3", "90±5°", "трёх использований")),
    Case("S-0061", "При каком давлении масла включается аварийный сигнализатор?", "answer", "536.3902150", 158,
         ("60–80 кПа",), excluded=("400–635",)),
    Case("S-0099", "Какое рабочее давление масла?", "abstain"),
    Case("S-0152", "Какой момент затяжки для 406.1004045-01 и 409051.1004045-99?", "abstain"),
    Case("S-0181", "Какой прогиб ремня водяного насоса для 40904.1000400-77?", "abstain"),
    Case("S-0061", "Почему при клапанном стуке нужно проверить зазор?", "answer", "536.3902150", 215,
         ("зазора", "гайки регулировочного винта")),
    *(Case(session, "Почему шумит цепь ГРМ?", "answer", "ЗМЗ-40904.10", 107,
           ("удлинение цепи", "при средних оборотах и переменных нагрузках")) for session in ("S-0152", "S-0181")),
    *(Case(session, "Что проверить при шуме цепи ГРМ?", "answer", "ЗМЗ-40904.10", 107,
           ("проверить увеличение длины цепей", "при необходимости заменить цепи и звёздочки комплектом"))
      for session in ("S-0152", "S-0181")),
    Case("S-0061", "Как настроить спутниковую антенну в кабине?", "abstain"),
    *(Case(session, f"Какой зазор клапанов у {other_model}?", "abstain") for session, other_model in (
        ("S-0005", "ЯМЗ-536"), ("S-0061", "ЯМЗ-236М2"), ("S-0099", "ЗМЗ-40904.10"), ("S-0181", "ЗМЗ-40905.10"))),
    *(Case(session, "Через сколько после остановки можно регулировать клапаны на " + name + "?", "abstain")
      for session, name in (("S-0005", "536"), ("S-0063", "40904.10"), ("S-0152", "40904.10"),
                            ("S-0063", "ЯМЗ‑536 и 236М2"), ("S-0181", "40904.11"))),
    *(Case("S-0063", "Через сколько после остановки можно регулировать клапаны на " + name + "?",
           "answer", "536.3902150", 173, ("на холодном двигателе", "через один час после остановки"))
      for name in ("ЯМЗ‑536", "536")),
    Case("S-0005", "Через сколько после остановки можно регулировать клапаны на YaMZ-236M2?", "answer",
         "236-3902150-Б", 31, ("при обслуживании", "«менее чем через 15 минут»"),
         other_pages=(("236.01.01", 276, ("приёмо-сдаточных испытаниях", "не ранее чем через 15 минут")),)),
)


def percentile(values, quantile):
    if not values:
        return None
    return round(sorted(values)[math.ceil(quantile * len(values)) - 1], 2)


def timing(rows):
    values = [row["ms"] for row in rows]
    return {"n": len(rows), "p50_ms": percentile(values, .50), "p95_ms": percentile(values, .95)}


PASS = {"grounded_answer", "justified_abstention", "repeat_recording"}
OUTCOMES = ("grounded_answer", "justified_abstention", "repeat_recording", "missed_answer", "unsupported_answer",
            "incorrect_source", "incorrect_fact", "unsupported_claim", "incorrect_response")
APPROVED_COOLING_RULE = ("Согласованное с заказчиком правило для ЯМЗ-236М2 — регулируйте зазоры на холодном двигателе. "
                         "По времени после остановки в руководствах есть противоречие. Одна выдержка в 15 минут не подтверждает охлаждение.")


def grade(case, model, answer, through_api=False):
    mode, text, pages = answer["mode"], answer["text"], answer["sources"]
    if through_api and answer.get("tool") != "manual":
        return "incorrect_response"
    if case.mode == "repeat":
        valid = mode == "report" and not pages and text == engine.REPEAT and all(f in text for f in case.facts)
        return "repeat_recording" if valid else "incorrect_response"
    if case.mode == "abstain":
        if mode != "abstain" or pages:
            return "unsupported_answer"
        facts = case.facts or ("подтверждение не найдено", "дефектовки")
        valid = text in {engine.DEFER, engine.NO_ANSWER} and all(f.casefold() in text.casefold() for f in facts)
        return "justified_abstention" if valid else "incorrect_response"
    if mode == "abstain" and not pages:
        return "missed_answer"
    if mode not in {"model", "retrieval"}:
        return "incorrect_response"

    expected_pages = [(case.manual, case.pdf_page, case.facts), *case.other_pages]
    if len(pages) != len(expected_pages):
        return "incorrect_source"
    cooling_comparison = (model == "ЯМЗ-236М2" and
                          {(p.get("doc_id"), p.get("pdf_page")) for p in pages} == {("ymz236-re", 31), ("ymz236-rk", 276)}
                          and {(m, n) for m, n, _ in expected_pages} == {("236-3902150-Б", 31), ("236.01.01", 276)})
    has_cooling_rule = False
    # Each claim must identify its source. Source order can vary.
    passages = {i: [] for i in range(1, len(pages) + 1)}
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        refs = re.findall(r"\[(\d+)\]", paragraph)
        if cooling_comparison and paragraph == APPROVED_COOLING_RULE + " [1] [2]" and not has_cooling_rule:
            has_cooling_rule = True
            continue
        if len(refs) != 1 or int(refs[0]) not in passages or not paragraph.endswith(f"[{refs[0]}]"):
            return "incorrect_source"
        claim = paragraph[:paragraph.rfind("[")].strip()
        if not claim:
            return "incorrect_response"
        passages[int(refs[0])].append(claim)
    if cooling_comparison and not has_cooling_rule:
        return "incorrect_response"
    for manual, number, facts in expected_pages:
        matching = []
        for index, page in enumerate(pages, 1):
            doc = DOCS.get(page.get("doc_id"))
            if (doc and manual in doc[1] and doc[1] in page.get("source", "") and model in doc[2]
                    and page.get("model") == model and page.get("pdf_page") == number
                    and (not through_api or page.get("url") == f"/manuals/{page['doc_id']}.pdf#page={number}")):
                matching.append(index)
        if len(matching) != 1 or not passages[matching[0]]:
            return "incorrect_source"
        cited = " ".join(passages[matching[0]])
        missing = [f.casefold() for f in facts if f.casefold() not in cited.casefold()]
        if missing:
            return "incorrect_source" if all(f in text.casefold() for f in missing) else "incorrect_fact"
        if (manual, number) == (case.manual, case.pdf_page) and not all(re.search(p, cited, re.I) for p in case.patterns):
            return "incorrect_fact"
    if any(f.casefold() in text.casefold() for f in case.excluded):
        return "incorrect_fact"
    # The stand is extractive. An extra invented sentence can otherwise pass
    # by appearing next to the right number and page.
    for i, page in enumerate(pages, 1):
        excerpts = [page.get("text", "")]
        excerpts.extend(f["text"] for f in page.get("facts", []))
        if any(not any(claim in excerpt for excerpt in excerpts) for claim in passages[i]):
            return "unsupported_claim"
    return "grounded_answer"


def observation(model, case, answer, route, ms, through_api=False):
    outcome = grade(case, model, answer, through_api)
    citations = [{"model": p.get("model"), "manual": p.get("source"), "doc_id": p.get("doc_id"),
                  "pdf_page": p.get("pdf_page"), "url": p.get("url")}
                 for p in answer["sources"]]
    return {"session": case.session, "engine_model": model, "question": case.question, "expected": case.mode,
            "pass": outcome in PASS, "outcome": outcome, "route": route, "answer_mode": answer["mode"],
            "citations": citations, "text": answer["text"], "ms": round(ms, 3)}


def observe(report, case, pages, remote):
    route = "not_called" if remote else "cpu"
    actual_selector = engine._select_with_model

    def selector(question, options, context=None, calls=None):
        nonlocal route
        result = actual_selector(question, options, context, calls)
        if result is None:
            route = "local_fallback"  # timeout, invalid output, or endpoint error
        else:
            route = "model_selected" if result else "model_abstained"
        return result

    settings = nullcontext() if remote else patch.dict(os.environ, {"MODEL_ID": "", "MODEL_BASE_URL": ""})
    inspection = patch.object(engine, "_select_with_model", selector) if remote else nullcontext()
    with settings, inspection:
        started = perf_counter()
        answer = engine.answer(report, pages, case.question)
        elapsed = (perf_counter() - started) * 1000
    return observation(report["engine_model"], case, answer, route, elapsed)


def summarize(rows):
    calls = [row for row in rows if row["route"] in ("model_selected", "model_abstained", "local_fallback", "evidence_attempted")]
    results = {}
    for mode in ("answer", "abstain", "repeat"):
        subset = [r for r in rows if r["expected"] == mode]
        results[mode] = {"passed": sum(r["pass"] for r in subset), "total": len(subset)}
    outcomes = Counter(row["outcome"] for row in rows)
    return {"checks": results, "outcomes": {name: outcomes[name] for name in OUTCOMES},
            "routes": dict(Counter(row["route"] for row in rows)), "all": timing(rows),
            "model_attempts_including_fallback": timing(calls)}


def compare(repeats):
    fleet = json.loads((ROOT / "fixtures/vehicles.json").read_text(encoding="utf-8"))
    sessions = {s["session_id"]: {**s, "engine_model": v["engine_model"]}
                for v in fleet["vehicles"] for s in v["sessions"]}
    pages = engine.demo_pages()
    # Populate local index caches once, with external calls disabled.
    with patch.dict(os.environ, {"MODEL_ID": "", "MODEL_BASE_URL": ""}):
        for case in CASES:
            engine.answer(sessions[case.session], pages, case.question)
    detail = {"cpu": [], "endpoint": []}
    for iteration in range(repeats):
        for i, case in enumerate(CASES):
            for remote in ((False, True) if (iteration + i) % 2 == 0 else (True, False)):
                key = "endpoint" if remote else "cpu"
                result = observe(sessions[case.session], case, pages, remote)
                detail[key].append({"repeat": iteration + 1, **result})
    return {"model": os.environ["MODEL_ID"], "repeats": repeats, "cases": len(CASES),
            "scope": "Внутренний набор. Время engine.answer включает поиск и для endpoint сетевой запрос.",
            "summary": {name: summarize(rows) for name, rows in detail.items()}, "observations": detail}


def evaluate_stand(url, repeats):
    fleet = json.loads((ROOT / "fixtures/vehicles.json").read_text(encoding="utf-8"))["vehicles"]
    sessions = {s["session_id"]: (v["vehicle_id"], v["engine_model"], s["status"]) for v in fleet for s in v["sessions"]}
    rows = []
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for iteration in range(repeats):
        for case in CASES:
            # A fresh chat keeps generic questions anchored to the original ML result.
            client = Stand(url)
            vehicle, model, status = sessions[case.session]
            record = client.api("/api/diagnose", {"vehicle_id": vehicle, "session_id": case.session})
            report = record["report"]
            received = (report["vehicle_id"], report["session_id"], report["engine_model"], report["status"])
            if received != (vehicle, case.session, model, status):
                raise ValueError(f"Диагностика не совпала с исходным сеансом {case.session}.")
            started = perf_counter()
            answer = client.api(f"/api/cases/{record['id']}/chat", {"question": case.question})
            elapsed = (perf_counter() - started) * 1000
            evidence = [c for c in answer["model_calls"] if c.get("stage") == "evidence"]
            if not evidence:
                route = "not_called"
            elif evidence[-1].get("endpoint_unavailable"):
                route = "local_fallback"
            elif answer["mode"] == "model" and all(type(evidence[-1].get(k)) is int and evidence[-1][k] > 0
                                                  for k in ("prompt_tokens", "completion_tokens")):
                route = "model_selected"
            else:
                route = "evidence_attempted"
            row = observation(model, case, answer, route, elapsed, through_api=True)
            if evidence:
                row["evidence_call"] = {k: evidence[-1].get(k) for k in ("prompt_tokens", "completion_tokens", "endpoint_unavailable")}
            rows.append({"repeat": iteration + 1, **row})
    return {"checked_at": checked_at, "url": url, "repeats": repeats, "cases": len(CASES),
            "scope": "Внутренняя проверка на синтетическом парке. Время охватывает HTTP-запрос к чату. "
                     "Для каждого вопроса открыт отдельный разбор. Маршрут отражает вызов модели для выбора выдержки.",
            "summary": {"stand": summarize(rows)}, "observations": {"stand": rows}}


def exit_code(result, service):
    routes = result["summary"][service]["routes"]
    if not (routes.get("model_selected") or routes.get("model_abstained")):
        return 2
    return int(any(not row["pass"] for rows in result["observations"].values() for row in rows))


def self_test():
    # Exercise the actual OpenAI response parser while replacing only its transport.
    replies = iter(("[1]", "[]", "malformed") * len(CASES))

    def fake_open(req, timeout):
        if json.loads(req.data)["model"] != "mock-selector" or not req.full_url.endswith("/v1/chat/completions"):
            raise AssertionError("Контракт chat/completions нарушен.")
        response = {"choices": [{"message": {"content": next(replies)}}]}
        return io.BytesIO(json.dumps(response).encode())

    with patch.dict(os.environ, {"MODEL_ID": "mock-selector", "MODEL_BASE_URL": "http://example.invalid/v1"}):
        with patch("model_client.urlopen", side_effect=fake_open):
            result = compare(1)
    routes = result["summary"]["endpoint"]["routes"]
    if not {"model_selected", "model_abstained", "local_fallback", "not_called"} <= set(routes):
        raise AssertionError(f"Не все маршруты отмечены: {routes}")
    if any(not r["pass"] for r in result["observations"]["cpu"]):
        raise AssertionError("Изменились эталоны CPU. Сверьте номера страниц и факты.")
    print("OK: локальный тест транспорта, выбор фрагмента, отказ, fallback и ответ без вызова модели.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Запуск из корня:
  MODEL_BASE_URL=http://127.0.0.1:8000/v1 MODEL_ID=my-model python3 evaluation/compare_model.py --repeats 3 > comparison.json
  python3 evaluation/compare_model.py --stand http://217.60.39.70:18080 > stand-rag.json
  python3 evaluation/compare_model.py --self-test

MODEL_API_KEY читается из окружения при наличии. Число обращений ограничено cases × repeats.
model_selected/model_abstained означают валидный ответ endpoint; local_fallback — выбор локального движка
после неуспешной попытки. not_called — приложение ответило до вызова модели.
Код 1 означает несовпадение с эталоном, код 2 — отсутствие подтверждённого ответа модели.
Код 3 при проверке стенда означает, что HTTP-проверку не удалось завершить.
Производительность GPU и качество диагностики в эксплуатации этот тест не измеряет.""")
    parser.add_argument("--repeats", type=int, default=1, help="Повторы каждой пары, от 1 до 100.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-test", action="store_true", help="Проверить подсчёт локально без сети.")
    mode.add_argument("--stand", metavar="URL", help="Проверить ответы через веб-API стенда в отдельных сеансах.")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        if not 1 <= args.repeats <= 100:
            parser.error("--repeats должен быть от 1 до 100.")
        if args.stand:
            try:
                result = evaluate_stand(args.stand, args.repeats)
            except (CheckFailed, OSError, HTTPException, ValueError, KeyError, TypeError) as error:
                parser.exit(3, f"Проверка стенда не завершена: {error}\n")
        else:
            if not os.getenv("MODEL_BASE_URL", "").strip() or not os.getenv("MODEL_ID", "").strip():
                parser.error("Укажите MODEL_BASE_URL (с /v1) и MODEL_ID, либо --stand или --self-test.")
            result = compare(args.repeats)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(exit_code(result, "stand" if args.stand else "endpoint"))
