#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec python3 - <<'PYTHON'
import threading
import webbrowser
from http.server import ThreadingHTTPServer
from server import Handler

httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
url = f"http://127.0.0.1:{httpd.server_port}/"
print(f"Цифровой механик: {url}\nДля остановки нажмите Ctrl+C.", flush=True)
threading.Timer(0.3, lambda: webbrowser.open(url)).start()
try:
    httpd.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    httpd.server_close()
PYTHON
