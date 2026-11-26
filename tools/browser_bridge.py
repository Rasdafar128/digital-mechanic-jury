"""Exercise the same API dispatcher as HTTP, where local sockets are unavailable."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import dispatch

for line in sys.stdin:
    try:
        req = json.loads(line)
        status, body, _ = dispatch(req["method"], req["path"], req.get("payload", {}), req.get("owner", "browser-test"))
        result = {"status": status, "body": body}
    except Exception as exc:
        result = {"status": 500, "body": {"error": repr(exc)}}
    print(json.dumps(result, ensure_ascii=False), flush=True)
