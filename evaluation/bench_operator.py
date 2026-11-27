"""Sequential one-operator replay, including the official ASGI mocks and SQLite persistence."""

import io
import json
import os
import platform
import re
import resource
import statistics
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import neuro_api
import telegram_bot


def run(repeats=20):
    from fastapi import __version__ as fastapi_version
    from fastapi.testclient import TestClient

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        stack.enter_context(
            patch.dict(
                os.environ,
                {
                    "DATA_DIR": tmp,
                    "MOCK_DATA_PATH": str(ROOT / "fixtures/vehicles.json"),
                    "ML_API_BASE_URL": "http://ml.local",
                    "TOIR_API_BASE_URL": "http://toir.local",
                    "MODEL_BASE_URL": "",
                    "MODEL_ID": "",
                    "MODEL_API_KEY": "",
                },
            )
        )
        from vendor.neurodvs.mock_ml.app import app as ml
        from vendor.neurodvs.mock_toir.app import app as toir

        apps = {
            name: stack.enter_context(TestClient(app))
            for name, app in (("ml.local", ml), ("toir.local", toir))
        }

        def transport(req, *, timeout, ticket):
            response = apps[req.host].post(
                req.selector,
                content=req.data,
                headers={"Content-Type": "application/json"},
            )
            buffer = io.BytesIO(response.content)
            buffer.status = response.status_code
            return buffer

        stack.enter_context(
            patch.object(neuro_api, "_open_service", side_effect=transport)
        )
        db = telegram_bot.state_db()
        stack.callback(db.close)
        elapsed = []
        cpu = time.process_time()
        for i in range(repeats):

            def step(raw):
                with db:
                    return telegram_bot.answer_message(
                        db, {"chat": {"id": 100 + i}, "text": raw}
                    )

            before = time.perf_counter()
            step("/demo")
            norm = step("Какой должен быть зазор?")
            assert "мм" in norm
            transfer = step("Можно ли своим ходом перегнать машину на базу?")
            assert (
                "источник" in transfer.lower()
                or "нет" in transfer.lower()
                or "не" in transfer.lower()
            )
            draft = step("/draft")
            ticket = re.search(r"DM-[A-F0-9]{10}", draft).group()
            assert "TKT-" in step("/confirm " + ticket + " medium согласен")
            assert step("/export")["ticket"]["status"] == "confirmed"
            assert "Повторите запись" in step("/check P456AT178 S-0003")
            elapsed.append((time.perf_counter() - before) * 1000)
        cpu_s = time.process_time() - cpu
    mib = 1048576 if sys.platform == "darwin" else 1024
    return {
        "synthetic": True,
        "scenario": "F01, two manual questions, draft, confirmation + official mock TOiR, export, failed check",
        "transport": "Core app and original ASGI mocks in process. No external LLM, Telegram or TCP.",
        "operator_count": 1,
        "repetitions": repeats,
        "python": platform.python_version(),
        "fastapi": fastapi_version,
        "platform": platform.system(),
        "architecture": platform.machine(),
        "first_cycle_ms": round(elapsed[0], 3),
        "median_cycle_ms": round(statistics.median(elapsed), 3),
        "p95_cycle_ms": round(sorted(elapsed)[max(0, round(repeats * 0.95) - 1)], 3),
        "cpu_seconds_sum": round(cpu_s, 4),
        "cpu_ms_per_cycle": round(1000 * cpu_s / repeats, 3),
        "peak_process_rss_mib": round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / mib, 1
        ),
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
