"""Deploy the stand over SSH with Python 3, retaining the previous release and SQLite."""

import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time


FILES = (
    "server.py", "engine.py", "mechanic_languages.py", "agent_tools.py", "order_delivery.py",
    "neuro_api.py", "corpus.py", "reference_pages.json", "corpus_index.json.gz",
    "fixtures/vehicles.json", "fixtures/fault_types.json",
    "static/index.html", "static/style.css", "static/app.js", "static/fleet.js",
    "fastapi_app.py", "runtime_stack.py", "vendor/neurodvs/mock_ml/app.py",
    "vendor/neurodvs/mock_toir/app.py", "vendor/neurodvs/mock_ml/__init__.py",
    "vendor/neurodvs/mock_toir/__init__.py", "vendor/neurodvs/requirements.txt",
    "economics/index.html", "economics/economics.css", "economics/model.js",
    "economics/view.js", "economics/unit-economics.xlsx",
    "demo/index.html", "demo/demo.mp4", "demo/pitch.mp4",
)
PRIVATE = (
    "ЯМЗ_236_руководство по эксплуатации.pdf", "ЯМЗ_236_руководство по РЕМОНТУ.pdf",
    "yamz-536_re_2016.pdf", "yamz-536_rk_2013.pdf", "zmz-5234_rk_2025.pdf",
    "zmz-40904-40905_rk_2025.pdf", "manuals_fts.sqlite3",
)
BASE = Path("/workspace/digital-mechanic")
ENV_KEYS = {"MODEL_BASE_URL", "MODEL_ID", "MODEL_API_KEY", "MANUALS_FILE", "COOKIE_SECURE",
            "ML_API_BASE_URL", "TOIR_API_BASE_URL", "MANUALS_DIR"}


def fingerprint(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return [path.stat().st_size, digest.hexdigest()]


def private_dir(base, release):
    marker = release / ".manuals-dir"
    return Path(marker.read_text()) if marker.is_file() else base / "manuals"


def service_env(base, release):
    env = dict(os.environ)
    env["MANUALS_DIR"] = str(private_dir(base, release))
    config = base / "service.env"
    if config.exists():
        for line in config.read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                name, sep, value = line.partition("=")
                if not sep or name not in ENV_KEYS:
                    raise ValueError("Некорректная строка service.env.")
                env[name] = value.strip()
    env.update(BIND="0.0.0.0", PORT="8080", DATA_DIR=str(base / "data"), PYTHONUNBUFFERED="1")
    return env


def managed_process(pid, release):
    if not pid or not release:
        return False
    proc = Path("/proc") / str(pid)
    try:
        return (proc.joinpath("cwd").resolve(strict=True) == release and
                proc.joinpath("cmdline").read_bytes().split(b"\0")[1:2] == [b"server.py"])
    except FileNotFoundError:
        return False


def stop(pid, release):
    if managed_process(pid, release):
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not managed_process(pid, release):
                return
            time.sleep(.05)
        raise RuntimeError("Старая версия ещё работает. Её процесс сохранён.")


def start(base, release, env):
    with (base / "web.log").open("ab") as log:
        proc = subprocess.Popen([sys.executable, "server.py", "--stack"], cwd=release, env=env,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    try:
        for _ in range(50):
            if proc.poll() is not None:
                break
            conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=2)
            try:
                conn.request("GET", "/api/health")
                response = conn.getresponse()
                if response.status == 200 and json.loads(response.read()).get("status") == "ok" and proc.poll() is None:
                    (base / "web.pid").write_text(str(proc.pid))
                    return proc.pid
            except (OSError, ValueError, http.client.HTTPException):
                pass
            finally:
                conn.close()
            time.sleep(.15)
        raise RuntimeError(f"Сервис не прошёл проверку. Подробности в {base}/web.log.")
    except BaseException:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
        raise


def extract_release(release, private_stage=None):
    seen = set()
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz") as archive:
        for member in archive:
            if member.name in seen or not member.isfile():
                raise ValueError("Неожиданный файл в архиве.")
            if member.name in FILES:
                target = release / member.name
            elif private_stage and member.name in {"manuals/" + name for name in PRIVATE}:
                target = private_stage / Path(member.name).name
            else:
                raise ValueError("Имя файла отсутствует в списке релиза.")
            target.parent.mkdir(exist_ok=True, parents=True)
            with archive.extractfile(member) as source, target.open("xb") as dest:
                shutil.copyfileobj(source, dest)
            seen.add(member.name)
    if not set(FILES).issubset(seen):
        raise ValueError("Неполный архив релиза.")


def activate(base, release):
    env = service_env(base, release)
    subprocess.run([sys.executable, "-c", "import server; server.installed_pages()"],
                   cwd=release, env=env, check=True)
    current = base / "current"
    previous = current.resolve(strict=True) if current.is_symlink() else None
    pidfile = base / "web.pid"
    old_pid = int(pidfile.read_text()) if pidfile.is_file() else None
    was_running = managed_process(old_pid, previous)
    if was_running:
        stop(old_pid, previous)
    try:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", 8080))
        new_pid = start(base, release, env)
        try:
            pending = base / ".next"
            pending.unlink(missing_ok=True)
            pending.symlink_to(release)
            os.replace(pending, current)
        except BaseException:
            stop(new_pid, release)
            raise
    except BaseException:
        if was_running:
            start(base, previous, service_env(base, previous))
        raise


def complete_manuals(stage, previous, metadata):
    if set(metadata) != set(PRIVATE):
        raise ValueError("Ожидались шесть PDF и индекс FTS.")
    for name in PRIVATE:
        path = stage / name
        if not path.is_file():
            os.link(previous / name, path)
        if fingerprint(path) != metadata[name]:
            raise ValueError(f"Ошибка проверки контрольной суммы файла {name}.")


def receive(metadata):
    os.umask(0o077)
    releases = BASE / "releases"
    releases.mkdir(exist_ok=True, parents=True)
    (BASE / "data").mkdir(exist_ok=True)
    with (BASE / "deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release = Path(tempfile.mkdtemp(prefix="release-", dir=releases))
        previous = private_dir(BASE, BASE / "current")
        private_stage = None
        try:
            if metadata:
                directory = BASE / "manuals"
                directory.mkdir(exist_ok=True)
                private_stage = Path(tempfile.mkdtemp(prefix="set-", dir=directory))
            extract_release(release, private_stage)
            if metadata:
                complete_manuals(private_stage, previous, metadata)
                (release / ".manuals-dir").write_text(str(private_stage))
            elif (BASE / "current" / ".manuals-dir").is_file():
                (release / ".manuals-dir").write_text(str(previous))
            activate(BASE, release)
        except BaseException:
            shutil.rmtree(release)
            if private_stage:
                shutil.rmtree(private_stage)
            raise
    print(f"Запущено: {release}. На GPU-машине GET http://127.0.0.1:8080/api/health → ok.")


def upload():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="SSH destination, e.g. user@host")
    parser.add_argument("port", type=int, help="SSH port")
    parser.add_argument("--with-manuals", action="store_true",
                        help="Загрузить на свой инстанс шесть PDF и локальный индекс из inputs/")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", args.target) or not 1 <= args.port <= 65535:
        parser.error("Ожидаются пользователь@хост и порт от 1 до 65535.")
    source = Path(__file__).resolve()
    root = source.parents[1]
    program = source.read_text()
    ssh = ["ssh", "-T", "-o", "ConnectTimeout=12", "-p", str(args.port), args.target]
    metadata = {}
    changed = []
    if args.with_manuals:
        for name in PRIVATE:
            path = root / "inputs" / name
            if not path.is_file():
                parser.error(f"Сначала подготовьте inputs/{name}.")
            metadata[name] = fingerprint(path)
        probe = shlex.join(["python3", "-c", program, "--probe"])
        result = subprocess.run([*ssh, probe], stdout=subprocess.PIPE)
        if result.returncode:
            print("SSH не удалось подключиться для проверки каталога. Релиз не передан.", file=sys.stderr)
            return result.returncode
        existing = json.loads(result.stdout)
        changed = [name for name in PRIVATE if existing.get(name) != metadata[name]]
        print(f"Пересылка файлов корпуса: {len(changed)} из {len(PRIVATE)}.", flush=True)
    command = shlex.join(["python3", "-c", program, "--receive", json.dumps(metadata)])
    with tempfile.TemporaryFile() as payload:
        with tarfile.open(fileobj=payload, mode="w:gz", compresslevel=1) as archive:
            for name in FILES:
                archive.add(root / name, arcname=name, recursive=False)
            for name in changed:
                archive.add(root / "inputs" / name, arcname="manuals/" + name, recursive=False)
        payload.seek(0)
        return subprocess.run([*ssh, command], stdin=payload).returncode


if __name__ == "__main__":
    if sys.argv[0] == "-c" and sys.argv[1:2] == ["--receive"]:
        receive(json.loads(sys.argv[2]))
    elif sys.argv[0] == "-c" and sys.argv[1:] == ["--probe"]:
        directory = private_dir(BASE, BASE / "current")
        print(json.dumps({name: fingerprint(directory / name) for name in PRIVATE if (directory / name).is_file()}))
    else:
        sys.exit(upload())
