"""Measure whole synthetic S-0063 cases against the demo and register each in Mock TOiR.

Run from the project root: python3 economics/measure_scenario.py http://host:port
Add --manuals-dir inputs to time a one-off local corpus build from the six PDFs.
The JSON contains counts from the actual HTTP responses. Unknown billing stays unknown.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.check_stand import Stand


QUESTIONS = (
    "Какой зазор на впуске?",
    "Можно ли своим ходом перегнать машину на базу?",
    "Какой зазор на выпуске?",
)


def measure_index(source):
    import resource
    from corpus import DOCS
    manuals = [source / filename for filename, _, _ in DOCS.values()]
    if not all(pdf.is_file() for pdf in manuals):
        raise ValueError("Для замера нужны все шесть PDF заказчика.")
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        for pdf in manuals:
            (temp / pdf.name).symlink_to(pdf.resolve())
        seed = source / "curation.txt"
        if seed.is_file():
            (temp / seed.name).symlink_to(seed.resolve())
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        start = time.monotonic()
        run = subprocess.run(
            [sys.executable, str(ROOT / "tools/build_corpus.py"), "--input-dir", str(temp),
             "--out", str(temp / "index.json.gz")], check=True, capture_output=True, text=True)
        elapsed = time.monotonic() - start
        end = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {"measured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "method": "Чистая локальная сборка tools/build_corpus.py во временном каталоге, включая pdftotext.",
            "result": run.stdout.strip(), "wall_seconds": round(elapsed, 4),
            "cpu_seconds": round(end.ru_stime + end.ru_utime - usage.ru_stime - usage.ru_utime, 4),
            "llm_calls": 0, "embedding_calls": 0}


def replay(url, questions, repeat=False):
    stand = Stand(url)
    case = stand.api("/api/diagnose", {"vehicle_id": "O658MX98", "session_id": "S-0063"})
    prefix = "/api/cases/" + case["id"]
    if case["report"]["status"] != "anomaly":
        raise ValueError("Ожидалось отклонение из тестового сеанса S-0063.")
    steps = []

    def chat(label, question):
        result = stand.api(prefix + "/chat", {"question": question})
        calls = result["model_calls"]
        if not calls or any(type(c.get(k)) is not int or c[k] < 0 for c in calls
                            for k in ("prompt_tokens", "completion_tokens")):
            raise ValueError("Провайдер не передал полный usage. Токены нельзя считать нулевыми.")
        steps.append({"step": label, "question": question, "mode": result["mode"],
                      "pages": [page["pdf_page"] for page in result["sources"]], "model_calls": calls})
        return result

    for i, question in enumerate(questions, 1):
        chat("question_" + str(i), question)
    if repeat:
        chat("repeat", questions[0])
    draft = chat("draft", "Подготовь заявку на дефектовку")
    ticket = draft["ticket"]["id"]
    stand.api(prefix + "/confirm", {"ticket_id": ticket, "acknowledge_warning": True, "urgency": "medium"})
    receipt = stand.api(prefix + "/deliver", {})["delivery"]
    if not receipt["receipt_id"].startswith("TKT-"):
        raise ValueError("Mock ТОиР не вернул ожидаемую квитанцию.")
    return {"questions": len(questions), "extra_repeats": int(repeat),
            "status": case["report"]["status"], "steps": steps, "mock_registration": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="URL демонстрационного стенда с Mock ТОиР")
    parser.add_argument("--manuals-dir", type=Path, help="Измерить отдельную индексацию шести локальных PDF на Unix")
    args = parser.parse_args()
    url = args.url
    result = {"measured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "vehicle": "O658MX98", "session": "S-0063",
              "method": "Три раздельные cookie-сессии. Диагностика, вопросы, отдельная просьба о черновике, подтверждение и регистрация в Mock ТОиР.",
              "runs": [replay(url, QUESTIONS[:2]), replay(url, QUESTIONS), replay(url, QUESTIONS, repeat=True)]}
    if args.manuals_dir:
        result["index_build"] = measure_index(args.manuals_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
