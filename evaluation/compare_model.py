"""Paired comparison of local retrieval and the configured extractive model."""
import argparse
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass
import io
import json
import math
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import engine


@dataclass(frozen=True)
class Case:
    session: str
    question: str
    mode: str
    manual: str = ""
    pdf_page: int = 0
    facts: tuple = ()


CASES = (
    Case("S-0005", "Какое давление начала впрыскивания?", "answer", "236-3902150-Б", 37, ("22,6+0,8", "18,1")),
    Case("S-0005", "Почему это опасно?", "answer", "236-3902150-Б", 52, ("потери мощности",)),
    Case("S-0061", "Какой должен быть зазор?", "answer", "536.3902150", 173, ("0,30–0,40", "0,40–0,50")),
    Case("S-0061", "Какой момент затяжки крышек коренных подшипников?", "answer", "536.01.02", 320, ("135±15", "120±2")),
    Case("S-0152", "Какой момент затяжки крышек коренных подшипников?", "answer", "ЗМЗ-40904.10", 230, ("98–107,9",)),
    Case("S-0005", "Какой момент затяжки шатунных болтов для ЯМЗ-236М2?", "answer", "236.01.01", 250, ("90–100", "200–220")),
    Case("S-0061", "При какой температуре открывается термостат?", "answer", "536.3902150", 123, ("82±2", "97±2")),
    Case("S-0122", "Почему это опасно?", "answer", "ЗМЗ-5234.10", 50, ("расход топлива",)),
    Case("S-0152", "Какой момент затяжки шатунных болтов для ЯМЗ-236М2?", "abstain"),
    Case("S-0005", "Можно ли своим ходом перегнать машину на базу?", "abstain"),
    Case("S-0152", "Какой тип микропроцессора установлен в радиостанции?", "abstain"),
    Case("S-0003", "Какой нужен зазор?", "repeat", facts=("Повторите запись",)),
)


def percentile(values, quantile):
    if not values:
        return None
    return round(sorted(values)[math.ceil(quantile * len(values)) - 1], 2)


def timing(rows):
    values = [row["ms"] for row in rows]
    return {"n": len(rows), "p50_ms": percentile(values, .50), "p95_ms": percentile(values, .95)}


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
    citations = [{"manual": p["source"], "pdf_page": p["pdf_page"]} for p in answer["sources"]]
    if case.mode == "answer":
        passed = (
            len(citations) == 1 and case.manual in citations[0]["manual"]
            and citations[0]["pdf_page"] == case.pdf_page
            and answer["mode"] in ("model", "retrieval")
        )
    else:
        expected_mode = "report" if case.mode == "repeat" else "abstain"
        passed = answer["mode"] == expected_mode and not citations
    passed = passed and all(fact.casefold() in answer["text"].casefold() for fact in case.facts)
    return {"session": case.session, "question": case.question, "expected": case.mode, "pass": passed,
            "route": route, "answer_mode": answer["mode"], "citations": citations,
            "text": answer["text"], "ms": round(elapsed, 3)}


def summarize(rows):
    calls = [row for row in rows if row["route"] in ("model_selected", "model_abstained", "local_fallback")]
    results = {}
    for mode in ("answer", "abstain", "repeat"):
        subset = [r for r in rows if r["expected"] == mode]
        results[mode] = {"passed": sum(r["pass"] for r in subset), "total": len(subset)}
    return {"checks": results, "routes": dict(Counter(row["route"] for row in rows)), "all": timing(rows),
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
  python3 evaluation/compare_model.py --self-test

MODEL_API_KEY читается из окружения при наличии. Число обращений ограничено cases × repeats.
model_selected/model_abstained означают валидный ответ endpoint; local_fallback — выбор локального движка
после неуспешной попытки. not_called — приложение ответило до вызова модели.
Код 2: ни одного валидного ответа endpoint. Сравнивайте checks, routes и задержки обеих веток.
Производительность GPU и качество диагностики в эксплуатации этот тест не измеряет.""")
    parser.add_argument("--repeats", type=int, default=1, help="Повторы каждой пары, от 1 до 100.")
    parser.add_argument("--self-test", action="store_true", help="Проверить подсчёт локально без сети.")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        if not 1 <= args.repeats <= 100:
            parser.error("--repeats должен быть от 1 до 100.")
        if not os.getenv("MODEL_BASE_URL", "").strip() or not os.getenv("MODEL_ID", "").strip():
            parser.error("Укажите MODEL_BASE_URL (с /v1) и MODEL_ID, либо --self-test.")
        result = compare(args.repeats)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        routes = result["summary"]["endpoint"]["routes"]
        sys.exit(0 if routes.get("model_selected") or routes.get("model_abstained") else 2)
