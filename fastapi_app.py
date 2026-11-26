"""ASGI deployment entry point, with the same domain/application layer as the offline launcher."""
import json
import os
import re
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

import server

app = FastAPI(title="Цифровой механик", version="2.0", docs_url=None, redoc_url=None)


@app.api_route("/api/{resource:path}", methods=["GET", "POST"])
async def application_api(resource: str, request: Request):
    owner = request.cookies.get("mechanic_sid", "")
    new_owner = not re.fullmatch(r"[0-9a-f]{48}", owner)
    if new_owner:
        owner = secrets.token_hex(24)
    payload = {}
    if request.method == "POST":
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            return JSONResponse({"error": "Требуется application/json."}, status_code=415)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > server.MAX_BYTES:
                return JSONResponse({"error": "Предел размера запроса — 1 МБ."}, status_code=413)
            data.extend(chunk)
        try:
            payload = json.loads(data)
        except (ValueError, UnicodeError, RecursionError):
            return JSONResponse({"error": "Некорректный запрос JSON."}, status_code=400)
    status, obj, _ = await run_in_threadpool(server.dispatch, request.method, "/api/" + resource, payload, owner)
    response = JSONResponse(obj, status_code=status, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    if status == 200 and resource.endswith("/ticket.json"):
        response.headers["Content-Disposition"] = f'attachment; filename="{obj["id"]}.json"'
    if new_owner:
        response.set_cookie("mechanic_sid", owner, httponly=True, secure=os.getenv("COOKIE_SECURE") == "1", samesite="strict")
    return response


@app.api_route("/{path:path}", methods=["GET", "HEAD"])
async def static_asset(path: str, request: Request):
    if "/" + path in server.OLD_LINKS:
        return RedirectResponse(server.OLD_LINKS["/" + path], status_code=308)
    target = server.web_file("/" + path)
    if target is None or not target.is_file():
        return JSONResponse({"error": "Файл не найден."}, status_code=404)
    headers = {"Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
    if target.suffix in {".html", ".css", ".js"}:
        headers["Cache-Control"] = "no-cache"
    response = FileResponse(target, headers=headers)
    if path in {"", "index.html"} and not re.fullmatch(r"[0-9a-f]{48}", request.cookies.get("mechanic_sid", "")):
        response.set_cookie("mechanic_sid", secrets.token_hex(24), httponly=True,
                            secure=os.getenv("COOKIE_SECURE") == "1", samesite="strict")
    return response
