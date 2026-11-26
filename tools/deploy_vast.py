"""Deploy the stand over SSH with Python 3, retaining the previous release and SQLite."""

import argparse
import errno
import fcntl
import hashlib
import http.client
import ipaddress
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
    "neuro_api.py", "model_client.py", "corpus.py", "reference_pages.json", "corpus_index.json.gz",
    "fixtures/vehicles.json", "fixtures/fault_types.json",
    "static/index.html", "static/style.css", "static/app.js", "static/fleet.js",
    "fastapi_app.py", "runtime_stack.py", "vendor/neurodvs/mock_ml/app.py",
    "vendor/neurodvs/mock_toir/app.py", "vendor/neurodvs/mock_ml/__init__.py",
    "vendor/neurodvs/mock_toir/__init__.py", "vendor/neurodvs/requirements.txt",
    "economics/index.html", "economics/economics.css", "economics/model.js",
    "economics/view.js", "economics/unit-economics.xlsx", "economics/request-cost.xlsx", "economics/chat-usage.json",
    "demo/index.html", "demo/demo.mp4", "demo/pitch.mp4", "demo/pitch.ru.vtt",
    "submission/solution.pdf",
)
PRIVATE = (
    "ЯМЗ_236_руководство по эксплуатации.pdf", "ЯМЗ_236_руководство по РЕМОНТУ.pdf",
    "yamz-536_re_2016.pdf", "yamz-536_rk_2013.pdf", "zmz-5234_rk_2025.pdf",
    "zmz-40904-40905_rk_2025.pdf", "manuals_fts.sqlite3",
)
BASE = Path("/workspace/digital-mechanic")
ENV_KEYS = {"MODEL_BASE_URL", "MODEL_ID", "MODEL_API_KEY", "MANUALS_FILE", "COOKIE_SECURE",
            "ML_API_BASE_URL", "TOIR_API_BASE_URL", "MANUALS_DIR", "PYTHONUSERBASE"}


HOST_BASE = Path("/opt/digital-mechanic")
HOST_ACCOUNT = "digital-mechanic-svc"
HOST_UNIT = "digital-mechanic-hackathon.service"
HOST_PORT = 18080
MIB = 1024 * 1024


def unit_text():
    return f"""[Unit]
Description=Digital Mechanic hackathon stand
After=network.target

[Service]
Type=simple
User={HOST_ACCOUNT}
Group={HOST_ACCOUNT}
WorkingDirectory={HOST_BASE}/current
Environment=PORT={HOST_PORT} BIND=0.0.0.0 DATA_DIR={HOST_BASE}/data MANUALS_DIR={HOST_BASE}/current/private-manuals PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EnvironmentFile=-{HOST_BASE}/service.env
ExecStart=/usr/bin/python3 {HOST_BASE}/current/server.py --stack
Restart=on-failure
RestartSec=5
KillMode=control-group
TimeoutStopSec=15
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths={HOST_BASE}/data
RestrictSUIDSGID=yes
MemoryMax=384M
CPUQuota=75%
TasksMax=64

[Install]
WantedBy=multi-user.target
"""


def systemctl(*args, **kwargs):
    return subprocess.run(["systemctl", *args], check=True, **kwargs)


def prop(name):
    result = subprocess.run(["systemctl", "show", "-p", name, "--value", HOST_UNIT], capture_output=True, text=True)
    if result.returncode not in (0, 4):
        result.check_returncode()
    return result.stdout.strip()


def unit_path():
    return Path("/etc/systemd/system") / HOST_UNIT


def host_identity(base):
    import grp
    import pwd
    marker = base / ".managed-hostvds-v1"
    managed = (not base.is_symlink() and marker.is_file() and not marker.is_symlink()
               and marker.stat().st_uid == 0 and marker.read_text() == HOST_UNIT)
    if (base.exists() or base.is_symlink()) and not managed:
        raise RuntimeError("Каталог для стенда уже существует без метки установки.")
    if managed and (base.stat().st_uid != 0 or base.stat().st_mode & 0o022):
        raise RuntimeError("Небезопасные права на каталог установки.")
    found = None
    try:
        found = pwd.getpwnam(HOST_ACCOUNT)
    except KeyError:
        pass
    if found and (not managed or found.pw_uid == 0 or found.pw_dir != str(base)
                  or found.pw_shell.rsplit("/", 1)[-1] != "nologin"
                  or grp.getgrgid(found.pw_gid).gr_name != HOST_ACCOUNT):
        raise RuntimeError("Имя системной учётной записи уже занято.")
    if found and any(HOST_ACCOUNT in g.gr_mem and g.gr_gid != found.pw_gid for g in grp.getgrall()):
        raise RuntimeError("Служебный пользователь входит в другие группы.")
    if not found:
        try:
            grp.getgrnam(HOST_ACCOUNT)
        except KeyError:
            pass
        else:
            raise RuntimeError("Имя системной группы уже занято.")
    unit = unit_path()
    if unit.exists() or unit.is_symlink():
        if not managed or unit.is_symlink() or unit.stat().st_uid != 0 or unit.read_text() != unit_text():
            raise RuntimeError("Системная служба с таким именем уже существует.")
    fragment = prop("FragmentPath")
    if (fragment and fragment != str(unit)) or prop("DropInPaths"):
        raise RuntimeError("Служба уже определена внешней конфигурацией systemd.")
    return found


def check_host_port():
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", HOST_PORT))
            return
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    # Only allow occupied sockets when all listeners belong to the stand's cgroup.
    group = prop("ControlGroup")
    if not group:
        raise RuntimeError("Порт занят. Чужой процесс оставлен работающим.")
    sockets = set()
    for table in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
        if table.is_file():
            for row in table.read_text().splitlines()[1:]:
                fields = row.split()
                if fields[3] == "0A" and int(fields[1].split(":")[-1], 16) == HOST_PORT:
                    sockets.add(f"socket:[{fields[9]}]")
    if not sockets:
        raise RuntimeError("Не удалось подтвердить владельца занятого порта.")
    for membership in Path("/proc").glob("[0-9]*/cgroup"):
        try:
            if group not in [line.split(":", 2)[-1] for line in membership.read_text().splitlines()]:
                continue
            for descriptor in membership.with_name("fd").iterdir():
                try:
                    sockets.discard(os.readlink(descriptor))
                except FileNotFoundError:
                    pass
        except (FileNotFoundError, ProcessLookupError):
            continue
    if sockets:
        raise RuntimeError("Порт занят посторонним процессом.")


def preflight_host(base, upload_bytes):
    if os.getuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise RuntimeError("Для настройки выделенной службы нужен Linux с systemd и SSH-вход root.")
    subprocess.run(["/usr/bin/python3", "-c", "import sqlite3,sys; assert sys.version_info >= (3, 10), 'Требуется Python 3.10+'"], check=True)
    user = host_identity(base)
    check_host_port()
    available = int(re.search(r"^MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    free = shutil.disk_usage(base if base.exists() else base.parent).free
    # 160 MiB leaves room for the stdlib workers; 64 MiB reserves writable space for the stand.
    print(f"HostVDS: доступно RAM {available // MIB} МиБ, диск {free // MIB} МиБ; порт {HOST_PORT} проверен.", file=sys.stderr)
    own_rss = prop("MemoryCurrent") if user and prop("ActiveState") == "active" else "0"
    reusable = int(own_rss) if own_rss.isdecimal() and int(own_rss) < 384 * MIB else 0
    if available + reusable < 160 * MIB or free < upload_bytes + 64 * MIB:
        raise RuntimeError("Недостаточно свободной памяти или диска для установки.")
    return user


def prepare_host(base, user):
    import pwd
    if not base.exists():
        base.mkdir(mode=0o750)
        (base / ".managed-hostvds-v1").write_text(HOST_UNIT)
    if user is None:
        shell = shutil.which("nologin") or "/usr/sbin/nologin"
        subprocess.run(["useradd", "--system", "--user-group", "--no-create-home",
                        "--home-dir", str(base), "--shell", shell, HOST_ACCOUNT], check=True)
        user = pwd.getpwnam(HOST_ACCOUNT)
    os.chown(base, 0, user.pw_gid)
    base.chmod(0o750)
    data = base / "data"
    data.mkdir(exist_ok=True)
    os.chown(data, user.pw_uid, user.pw_gid)
    data.chmod(0o700)
    return user


def grant_readonly(path, gid):
    if path.is_symlink():
        raise RuntimeError("Неожиданная ссылка внутри нового релиза.")
    os.chown(path, 0, gid)
    if path.is_dir():
        path.chmod(0o750)
        for item in path.iterdir():
            grant_readonly(item, gid)
    else:
        path.chmod(0o640)


def switch_current(base, release):
    temp = base / ".next"
    temp.unlink(missing_ok=True)
    temp.symlink_to(release)
    os.replace(temp, base / "current")


def host_healthy():
    conn = http.client.HTTPConnection("127.0.0.1", HOST_PORT, timeout=2)
    try:
        conn.request("GET", "/api/health")
        resp = conn.getresponse()
        return resp.status == 200 and json.loads(resp.read(2048)).get("status") == "ok"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def activate_host(base, release, user, private_stage):
    # Grant traverse on parents without touching any earlier release.
    for parent in (base / "releases", base / "manuals"):
        if parent.exists():
            os.chown(parent, 0, user.pw_gid)
            parent.chmod(0o750)
    grant_readonly(release, user.pw_gid)
    if private_stage:
        grant_readonly(private_stage, user.pw_gid)
    (release / "private-manuals").symlink_to(private_dir(base, release))
    env = service_env(base, release)
    env = {key: value for key, value in env.items() if key in ENV_KEYS or key in {"DATA_DIR", "PORT", "BIND"}}
    env.update(PYTHONDONTWRITEBYTECODE="1", PATH="/usr/bin:/bin", HOME=str(base))
    subprocess.run(["/usr/bin/python3", "-c", "import server; server.installed_pages()"], cwd=release,
                   env=env, user=user.pw_uid, group=user.pw_gid, extra_groups=[], check=True)
    unit = unit_path()
    if not unit.exists():
        with unit.open("x") as file:
            file.write(unit_text())
        unit.chmod(0o644)
        systemctl("daemon-reload")
    current = base / "current"
    previous = current.resolve(strict=True) if current.is_symlink() else None
    switch_current(base, release)
    try:
        systemctl("restart", HOST_UNIT)
        # Two official mocks and the web app start in sequence under the service CPU quota.
        for _ in range(120):
            if host_healthy() and prop("ActiveState") == "active":
                check_host_port()
                systemctl("enable", HOST_UNIT)
                return
            time.sleep(.5)
        raise RuntimeError("Новая версия не прошла проверку готовности.")
    except BaseException:
        if previous:
            switch_current(base, previous)
            systemctl("restart", HOST_UNIT)
        else:
            systemctl("stop", HOST_UNIT)
            current.unlink(missing_ok=True)
        raise


def verify_public(host, expected_asset):
    conn = http.client.HTTPConnection(host, HOST_PORT, timeout=5)
    try:
        addresses = socket.getaddrinfo(host, HOST_PORT, type=socket.SOCK_STREAM)
        if not addresses or not all(ipaddress.ip_address(info[4][0]).is_global for info in addresses):
            return False
        conn.request("GET", "/api/health")
        health = conn.getresponse()
        if health.status != 200 or json.loads(health.read(2048)).get("status") != "ok":
            return False
        conn.close()
        conn.request("GET", "/app.js")
        asset = conn.getresponse()
        return asset.status == 200 and hashlib.sha256(asset.read(2 * MIB)).digest() == expected_asset
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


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


def receive(metadata, hostvds=False, upload_bytes=0):
    os.umask(0o077)
    user = None
    if hostvds:
        user = prepare_host(BASE, preflight_host(BASE, upload_bytes))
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
            if hostvds:
                activate_host(BASE, release, user, private_stage)
            else:
                activate(BASE, release)
        except BaseException:
            shutil.rmtree(release)
            if private_stage:
                shutil.rmtree(private_stage)
            raise
    port = HOST_PORT if hostvds else 8080
    print(f"Релиз {release.name}: внутренняя проверка готовности на порте {port} пройдена.")


def upload():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="SSH destination, e.g. user@host")
    parser.add_argument("port", type=int, help="SSH port")
    parser.add_argument("--control-path", help="Сокет существующего SSH ControlMaster")
    parser.add_argument("--with-manuals", action="store_true",
                        help="Загрузить на свой инстанс шесть PDF и локальный индекс из inputs/")
    parser.add_argument("--hostvds", action="store_true", help="Установить изолированную службу HostVDS на порте 18080")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", args.target) or not 1 <= args.port <= 65535:
        parser.error("Ожидаются пользователь@хост и порт от 1 до 65535.")
    source = Path(__file__).resolve()
    root = source.parents[1]
    program = source.read_text()
    ssh = ["ssh", "-T", "-o", "ConnectTimeout=12"]
    if args.control_path:
        ssh.extend(["-S", args.control_path])
    ssh.extend(["-p", str(args.port), args.target])
    metadata = {}
    changed = []
    if args.with_manuals:
        for name in PRIVATE:
            path = root / "inputs" / name
            if not path.is_file():
                parser.error(f"Сначала подготовьте inputs/{name}.")
            metadata[name] = fingerprint(path)
    app_bytes = sum((root / name).stat().st_size for name in FILES)
    mode = "hostvds" if args.hostvds else "vast"
    remote_python = "/usr/bin/python3" if args.hostvds else "python3"
    if args.with_manuals or args.hostvds:
        probe = shlex.join([remote_python, "-c", program, "--probe", mode, str(app_bytes), json.dumps(metadata)])
        result = subprocess.run([*ssh, probe], stdout=subprocess.PIPE)
        if result.returncode:
            print("SSH не удалось подключиться для проверки каталога. Релиз не передан.", file=sys.stderr)
            return result.returncode
        existing = json.loads(result.stdout)
        changed = [name for name in metadata if existing.get(name) != metadata[name]]
        if metadata:
            print(f"Пересылка файлов корпуса: {len(changed)} из {len(PRIVATE)}.", flush=True)
    upload_bytes = app_bytes + sum(metadata[name][0] for name in changed)
    command = shlex.join([remote_python, "-c", program, "--receive", mode, str(upload_bytes), json.dumps(metadata)])
    with tempfile.TemporaryFile() as payload:
        with tarfile.open(fileobj=payload, mode="w:gz", compresslevel=1) as archive:
            for name in FILES:
                archive.add(root / name, arcname=name, recursive=False)
            for name in changed:
                archive.add(root / "inputs" / name, arcname="manuals/" + name, recursive=False)
        payload.seek(0)
        installed = subprocess.run([*ssh, command], stdin=payload)
    if installed.returncode or not args.hostvds:
        return installed.returncode
    host = args.target.split("@", 1)[1]
    if verify_public(host, hashlib.sha256((root / "static/app.js").read_bytes()).digest()):
        print(f"Проверена публичная ссылка: http://{host}:{HOST_PORT}/")
        return 0
    print("Установка завершилась; внешний доступ с этого компьютера не подтверждён. Проверьте TCP/18080 в панели хостинга.", file=sys.stderr)
    return 3


if __name__ == "__main__":
    if sys.argv[0] == "-c" and sys.argv[1:2] in (["--receive"], ["--probe"]):
        hostvds = sys.argv[2] == "hostvds"
        BASE = HOST_BASE if hostvds else BASE
        upload_bytes = int(sys.argv[3])
        metadata = json.loads(sys.argv[4])
        if sys.argv[1] == "--probe":
            if hostvds:
                host_identity(BASE)
            directory = private_dir(BASE, BASE / "current")
            files = {name: fingerprint(directory / name) for name in metadata if name in PRIVATE and (directory / name).is_file()}
            if hostvds:
                needed = sum(v[0] for name, v in metadata.items() if files.get(name) != v)
                preflight_host(BASE, upload_bytes + needed)
            print(json.dumps(files))
        else:
            receive(metadata, hostvds, upload_bytes)
    else:
        sys.exit(upload())
