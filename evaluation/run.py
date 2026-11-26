"""Run from any working directory. No services or external packages required."""
import argparse
import json
import math
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import engine


def run(repeats):
    os.environ.pop("MODEL_ID", None)
    cases = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    pages = engine.demo_pages()
    results, elapsed = [], []
    for case in cases:
        report = engine.demo_report()
        report["engine_model"] = case.get("engine", report["engine_model"])
        for _ in range(repeats):
            started = perf_counter()
            answer = engine.answer(report, pages, case["question"])
            elapsed.append((perf_counter() - started) * 1000)
        cited = [p["page"] for p in answer["sources"]]
        if case.get("abstain"):
            passed = answer["mode"] == "abstain" and not cited
        else:
            passed = cited == [case["page"]] and case["contains"].casefold() in answer["text"].casefold()
        results.append({"question": case["question"], "passed": passed, "mode": answer["mode"],
                        "pages": cited, "expected_page": case.get("page")})

    def score(cases):
        return [sum(r["passed"] for r in cases), len(cases)]

    return {
        "corpus_pages": len(pages),
        "set": "Внутренняя регрессионная выборка, один синтетический отчёт",
        "supported_passed_total": score([r for r in results if r["expected_page"]]),
        "unsupported_passed_total": score([r for r in results if not r["expected_page"]]),
        "timing": {"mode": "local, engine.answer only", "calls": len(elapsed),
                   "p50_ms": round(median(elapsed), 3),
                   "p95_ms": round(sorted(elapsed)[math.ceil(0.95 * len(elapsed)) - 1], 3)},
        "questions": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=10)
    repeats = parser.parse_args().repeats
    if not 1 <= repeats <= 1000:
        parser.error("--repeats должен быть от 1 до 1000.")
    report = run(repeats)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if all(q["passed"] for q in report["questions"]) else 1)
