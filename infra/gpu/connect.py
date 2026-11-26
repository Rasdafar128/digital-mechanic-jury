"""Connect the existing systemd web installation to a loopback-only Vast inference API."""
import argparse
import base64
import ipaddress
from pathlib import Path
import re
import shlex
import subprocess

HERE = Path(__file__).resolve().parent
LINK_USER = "digital-mechanic-link"


def remote(target, command, data=None):
    return subprocess.run([*target, command], input=data, stdout=subprocess.PIPE,
                          check=True).stdout


def put(target, path, data, mode="0644"):
    remote(target, "umask 077; install -m " + mode + " /dev/stdin " + shlex.quote(path), data)


def ensure_account(target):
    remote(target, """set -eu
name=digital-mechanic-link
dir=/var/lib/$name
if ! id "$name" >/dev/null 2>&1; then
    test ! -e "$dir"
    useradd --system --create-home --home-dir "$dir" --shell /usr/sbin/nologin "$name"
fi
test "$(getent passwd "$name" | cut -d: -f6,7)" = "$dir:/usr/sbin/nologin"
install -d -m 700 -o "$name" -g "$name" "$dir/.ssh"
""")


def connect(args):
    ipaddress.ip_address(args.web)
    ipaddress.ip_address(args.gpu)
    if not 1 <= args.port <= 65535:
        raise ValueError("Invalid SSH port")
    ssh = ["ssh", "-T", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10"]
    web = [*ssh, *(["-S", args.control_path] if args.control_path else []), "root@" + args.web]
    gpu = [*ssh, "-p", str(args.port), "root@" + args.gpu]
    remote(web, 'test -f /opt/digital-mechanic/.managed-hostvds-v1')
    remote(gpu, 'test -x /workspace/mechanic-gpu/runtime/bin/ollama')
    ensure_account(web)
    ensure_account(gpu)
    home = "/var/lib/" + LINK_USER
    key = home + "/.ssh/id_ed25519"
    remote(web, f"test -s {key} || runuser -u {LINK_USER} -- ssh-keygen -q -t ed25519 -N '' -f {key}")
    public = remote(web, "cat " + key + ".pub").decode().split()[:2]
    server = remote(gpu, "cat /etc/ssh/ssh_host_ed25519_key.pub").decode().split()[:2]
    for pair in (public, server):
        if len(pair) != 2 or pair[0] != "ssh-ed25519" or len(base64.b64decode(pair[1], validate=True)) != 51:
            raise ValueError("Invalid Ed25519 public key")
    line = (f'from="{args.web}",restrict,port-forwarding,permitopen="127.0.0.1:11435",'
            'permitlisten="127.0.0.1:1",command="/bin/false" ' + " ".join(public))
    auth = home + "/.ssh/authorized_keys"
    remote(gpu, f'touch {auth} && chown {LINK_USER}:{LINK_USER} {auth} && chmod 600 {auth} && '
           f'(grep -qxF -- {shlex.quote(line)} {auth} || echo {shlex.quote(line)} >> {auth})')
    put(web, home + "/known_hosts", f"[{args.gpu}]:{args.port} {' '.join(server)}\n".encode())
    put(web, home + "/ssh.conf", f"""Host mechanic-vast
    HostName {args.gpu}
    Port {args.port}
    User {LINK_USER}
    IdentityFile {key}
    IdentitiesOnly yes
    BatchMode yes
    UserKnownHostsFile {home}/known_hosts
    StrictHostKeyChecking yes
    ConnectTimeout 8
    ExitOnForwardFailure yes
    ServerAliveInterval 15
    ServerAliveCountMax 3
    LocalForward 127.0.0.1:19001 127.0.0.1:11435
""".encode())
    put(gpu, "/workspace/mechanic-gpu/gateway.py", (HERE / "gateway.py").read_bytes())
    put(gpu, "/etc/supervisor/conf.d/mechanic-gateway.conf", (HERE / "gateway.conf").read_bytes())
    secret = remote(gpu, "umask 077; cd /workspace/mechanic-gpu && "
                    "(test -s gateway.key || openssl rand -hex 32 > gateway.key) && cat gateway.key").strip()
    if not re.fullmatch(rb"[a-f0-9]{64}", secret):
        raise ValueError("Invalid gateway key")
    remote(gpu, "supervisorctl reread && supervisorctl update && supervisorctl restart mechanic-gateway")
    put(web, "/etc/systemd/system/digital-mechanic-gpu.service", (HERE / "tunnel.service").read_bytes())
    remote(web, "systemctl daemon-reload && systemctl enable digital-mechanic-gpu && systemctl restart digital-mechanic-gpu")
    # Send the API key via SSH stdin so it never appears in a process command line or log.
    configure = """import json, os, sys, time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError
key = sys.stdin.read().strip()
base = 'http://127.0.0.1:19001/v1'
for attempt in range(20):
    try:
        req = Request(base+'/models', headers={'Authorization':'Bearer '+key})
        with urlopen(req, timeout=3) as r:
            ids = [m['id'] for m in json.load(r)['data']]
        if 'qwen2.5:7b' not in ids:
            raise ValueError('Pull qwen2.5:7b first')
        break
    except (URLError, OSError):
        if attempt == 19: raise
        time.sleep(1)
p = Path('/opt/digital-mechanic/service.env')
values = {'MODEL_API_KEY':key,'MODEL_BASE_URL':base, 'MODEL_ID':'qwen2.5:7b'}
if Path('/opt/digital-mechanic-python/lib/python%d.%d/site-packages/fastapi' % sys.version_info[:2]).is_dir():
    values['PYTHONUSERBASE']='/opt/digital-mechanic-python'
lines=[line for line in (p.read_text().splitlines() if p.exists() else []) if line.partition('=')[0] not in values]
lines.extend(k+'='+v for k,v in values.items())
os.umask(0o077)
tmp=p.with_suffix('.gpu-new')
tmp.write_text('\\n'.join(lines)+'\\n')
os.replace(tmp,p)
"""
    remote(web, shlex.join(["python3", "-c", configure]), secret)
    remote(web, "systemctl restart digital-mechanic-hackathon.service")
    remote(web, "install -d -m 755 /usr/local/lib/digital-mechanic")
    put(web, "/usr/local/lib/digital-mechanic/check_services.py", (HERE / "check_services.py").read_bytes())
    for suffix in ("service", "timer"):
        put(web, "/etc/systemd/system/digital-mechanic-watchdog." + suffix,
            (HERE / ("watchdog." + suffix)).read_bytes())
    remote(web, "systemctl daemon-reload && systemctl enable --now digital-mechanic-watchdog.timer && "
                "systemctl start digital-mechanic-watchdog.service")
    print("HostVDS can reach qwen2.5:7b over the private service tunnel.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web", required=True, help="Public IPv4 of the web server")
    parser.add_argument("--gpu", required=True, help="Verified direct IPv4 of the Vast instance")
    parser.add_argument("--port", required=True, type=int, help="Direct SSH port on Vast")
    parser.add_argument("--control-path", help="Active local SSH control socket for HostVDS")
    connect(parser.parse_args())
