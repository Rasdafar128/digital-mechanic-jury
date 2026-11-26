"""Expose only the two inference routes to the SSH tunnel and log token counts."""
import hmac
import json
import os
import time
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, Thread

MODEL = "qwen2.5:7b"
MAX_BODY = 64 * 1024
CAPACITY = BoundedSemaphore(4)

def prewarm():
    """Load weights and CUDA kernels before the first public request after a restart."""
    body = json.dumps({"model": MODEL, "messages": [{"role": "user", "content": "OK"}],
                       "stream": False, "keep_alive": -1,
                       "options": {"num_thread": 4, "num_predict": 2}}).encode()
    for _ in range(12):
        connection = HTTPConnection("127.0.0.1", 11434, timeout=60)
        try:
            connection.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
            result = connection.getresponse()
            if result.status == 200 and json.loads(result.read()).get("done"):
                return
        except (OSError, HTTPException, ValueError):
            pass
        finally:
            connection.close()
        time.sleep(5)


class Gateway(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        if hmac.compare_digest(self.headers.get("Authorization", "").encode(), self.server.bearer):
            return True
        self.send_json(401, {"error": "authentication required"})
        return False

    def do_GET(self):
        if self.path != "/v1/models":
            self.send_error(404)
        elif self.authorized():
            self.forward("GET")

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        if not self.authorized():
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                self.send_error(413)
                return
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or body.get("model") != MODEL or body.get("stream"):
                self.send_error(400)
                return
            messages = body.get("messages")
            if not isinstance(messages, list) or not 0 < len(messages) <= 16 or any(
                not isinstance(m, dict) or m.get("role") not in ("system", "user", "assistant")
                or not isinstance(m.get("content"), str) for m in messages
            ):
                self.send_error(400)
                return
            completion = {"model": MODEL, "messages": messages, "stream": False, "keep_alive": -1,
                          "options": {"temperature": 0, "num_thread": 4,
                                      "num_predict": max(1, min(int(body.get("max_tokens", 50)), 128))}}
        except (ValueError, TypeError, RecursionError):
            self.send_error(400)
            return
        self.forward("POST", json.dumps(completion).encode())

    def forward(self, method, data=None):
        if not CAPACITY.acquire(blocking=False):
            self.send_error(429)
            return
        start = time.monotonic()
        conn = HTTPConnection("127.0.0.1", 11434, timeout=25)
        try:
            path = "/api/chat" if method == "POST" else self.path
            conn.request(method, path, body=data, headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            payload = json.loads(response.read(256 * 1024))
            if method == "POST" and response.status == 200:
                prompt = payload["prompt_eval_count"]
                generated = payload["eval_count"]
                usage = {"prompt_tokens": prompt, "completion_tokens": generated, "total_tokens": prompt + generated}
                payload = {"model": MODEL, "choices": [{"index": 0, "message": payload["message"],
                                                        "finish_reason": payload.get("done_reason")}], "usage": usage}
                print(json.dumps({"model": MODEL, "usage": usage,
                                  "elapsed_ms": round((time.monotonic() - start) * 1000)}), flush=True)
            self.send_json(response.status, payload)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            self.send_error(502)
        finally:
            conn.close()
            CAPACITY.release()

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 11435), Gateway)
    key = Path(os.environ["MECHANIC_KEY_FILE"]).read_text().strip()
    if len(key) < 32:
        raise ValueError("Invalid gateway secret")
    server.bearer = ("Bearer " + key).encode()
    Thread(target=prewarm, daemon=True).start()
    server.serve_forever()
