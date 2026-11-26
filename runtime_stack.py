"""Start a private pair of mock services and the public web worker on a Docker-free host."""
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def healthy(port):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/health")
        resp = conn.getresponse()
        return resp.status == 200 and json.loads(resp.read()).get("status") == "ok"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def asgi_available():
    try:
        from fastapi import FastAPI
        from pydantic import BaseModel
        from uvicorn import Config
    except (ImportError, AttributeError):
        return False
    return hasattr(BaseModel, "model_fields") and callable(FastAPI) and callable(Config)


def serve():
    children = []
    live = True
    def stop(_sig, _frame):
        nonlocal live
        live = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    env = dict(os.environ)
    env.setdefault("MOCK_DATA_PATH", str(Path(__file__).resolve().parent / "fixtures/vehicles.json"))
    asgi = asgi_available()
    try:
        for name, variable in (("ml", "ML_API_BASE_URL"), ("toir", "TOIR_API_BASE_URL")):
            if env.get(variable):
                continue
            port = free_port()
            args = (["-m", "uvicorn", f"vendor.neurodvs.mock_{name}.app:app"] if asgi else
                    ["neuro_api.py", "--service", name])
            proc = subprocess.Popen([sys.executable, *args, "--host", "127.0.0.1", "--port", str(port)], env=env)
            children.append(proc)
            for _ in range(100):
                if not live or proc.poll() is not None:
                    raise RuntimeError(f"Mock {name} остановлен до запуска.")
                if healthy(port):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"Нет ответа от Mock {name}.")
            env[variable] = f"http://127.0.0.1:{port}"
        args = (["-m", "uvicorn", "fastapi_app:app", "--host", env.get("BIND", "0.0.0.0"),
                 "--port", env.get("PORT", "8080")] if asgi else ["server.py"])
        print("Mock runtime:", "official ASGI" if asgi else "stdlib contract emulator", flush=True)
        children.append(subprocess.Popen([sys.executable, *args], env=env))
        while live:
            if any(proc.poll() is not None for proc in children):
                raise RuntimeError("Один из сервисов стенда остановлен.")
            time.sleep(0.2)
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
