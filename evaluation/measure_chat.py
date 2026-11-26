"""Replay six mechanic questions on the stand and count actual model calls per reply."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import statistics
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.check_stand import Stand


# All cases use the organizer's synthetic fleet. Drafts stay local to the browser session.
QUESTIONS = (
    ("S-0063", "Какой зазор на впуске?", "model", 173),
    ("S-0005", "Каким моментом затягивать крышки коренных подшипников?", "model", 68),
    ("S-0063", "Можно ли своим ходом перегнать машину на базу?", "abstain", None),
    ("S-0063", "Покажи динамику проверок", "history", None),
    ("S-0063", "Подготовь заявку на дефектовку", "draft", None),
    ("S-0003", "Какие проверки провести?", "report", None),
)
VEHICLES = {"S-0063": "O658MX98", "S-0005": "M333YK47", "S-0003": "P456AT178"}


def measure(url, repeats):
    rows = []
    for run in range(1, repeats + 1):
        stand = Stand(url)
        paths = {}
        for session, vehicle in VEHICLES.items():
            case = stand.api("/api/diagnose", {"vehicle_id": vehicle, "session_id": session})
            paths[session] = "/api/cases/" + case["id"]
        for session, question, expected_mode, page in QUESTIONS:
            start = perf_counter()
            reply = stand.api(paths[session] + "/chat", {"question": question})
            elapsed = round((perf_counter() - start) * 1000)
            pages = [s["pdf_page"] for s in reply["sources"]]
            if reply["mode"] != expected_mode or (page is not None and page not in pages):
                raise ValueError(f"Не пройдена проверка ответа для {session}, вопрос «{question}».")
            calls = reply["model_calls"]
            stages = [call["stage"] for call in calls]
            if stages != (["routing", "evidence"] if page else ["routing"]):
                raise ValueError(f"Изменился маршрут для {session}, получены этапы {stages}.")
            if any(type(call.get(k)) is not int for call in calls for k in ("prompt_tokens", "completion_tokens")):
                raise ValueError("Провайдер не вернул полный расход токенов.")
            rows.append({"run": run, "session": session, "question": question, "mode": reply["mode"],
                         "cited_pdf_pages": pages, "elapsed_ms": elapsed, "model_calls": calls})
    elapsed = sorted(r["elapsed_ms"] for r in rows)
    calls = [c for r in rows for c in r["model_calls"]]
    prompt = sum(c["prompt_tokens"] for c in calls)
    completion = sum(c["completion_tokens"] for c in calls)
    return {"measured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "method": "Последовательные HTTP-запросы к чату. В каждом повторе новая сессия. "
                      "Время включает сеть от клиента, обработку на HostVDS и обращения к модели на Vast. "
                      "Создание разбора и время работы механика исключены. Черновики не передавались в ТОиР.",
            "summary": {"requests": len(rows), "model_calls": len(calls), "stages": dict(Counter(c["stage"] for c in calls)),
                        "prompt_tokens": prompt, "completion_tokens": completion,
                        "tokens_per_request": round((prompt + completion) / len(rows), 2),
                        "median_ms": statistics.median(elapsed), "p95_ms": elapsed[math.ceil(.95 * len(elapsed)) - 1]},
            "observations": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--repeats", type=int, default=3, choices=range(1, 11))
    args = parser.parse_args()
    print(json.dumps(measure(args.url, args.repeats), indent=2, ensure_ascii=False))
