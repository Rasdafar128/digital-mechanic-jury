"""Check the project services on HostVDS; only restart one that fails its own check."""
import fcntl
import json
from pathlib import Path
import subprocess
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

BASE = Path("/opt/digital-mechanic")


def healthy(url, match, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        with urlopen(Request(url, headers=headers), timeout=5) as response:
            return match(json.load(response))
    except (URLError, OSError, ValueError, TypeError, KeyError):
        return False


def restore(unit, check):
    if check():
        return True
    print("Restarting " + unit, flush=True)
    subprocess.run(["systemctl", "restart", unit], check=True, timeout=40)
    for _ in range(8):
        if check():
            return True
        time.sleep(2)
    return False


def main():
    with (BASE / "deploy.lock").open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        config = dict(line.split("=", 1) for line in (BASE / "service.env").read_text().splitlines()
                      if line and not line.startswith("#") and "=" in line)
        web = restore("digital-mechanic-hackathon.service", lambda: healthy(
            "http://127.0.0.1:18080/api/health", lambda body: body.get("status") == "ok"))
        gpu = restore("digital-mechanic-gpu.service", lambda: healthy(
            "http://127.0.0.1:19001/v1/models",
            lambda body: any(m["id"] == config["MODEL_ID"] for m in body["data"]), config["MODEL_API_KEY"]))
        return 0 if web and gpu else 1


if __name__ == "__main__":
    raise SystemExit(main())
