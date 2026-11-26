"""Download an organizer's shared Yandex Disk folder into the local workspace."""

import argparse
import hashlib
import http.client
import json
import os
import tempfile
import time
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

API = "https://cloud-api.yandex.net/v1/disk/public/resources"
DESTINATION = Path(__file__).resolve().parents[1] / "inputs"
PAGE_SIZE = 100
CHUNK_SIZE = 1024 * 1024


class TransferError(Exception):
    pass


def open_url(url):
    if urlsplit(url).scheme != "https":
        raise TransferError("Сервер вернул ссылку без HTTPS.")
    return urlopen(Request(url, headers={"User-Agent": "DigitalMechanicImporter/1"}), timeout=60)


def retry(operation, refresh_link=False):
    for attempt in range(4):
        try:
            return operation()
        except HTTPError as exc:
            retryable = exc.code in {408, 429, 500, 502, 503, 504} or (refresh_link and exc.code == 403)
            delay = exc.headers.get("Retry-After", "")
            exc.close()
            reason = f"HTTP {exc.code}"
        except (URLError, TimeoutError, ConnectionError, http.client.IncompleteRead) as exc:
            retryable, delay, reason = True, "", type(exc).__name__
        if not retryable or attempt == 3:
            raise TransferError(f"Ошибка запроса ({reason}). Проверьте ссылку и доступ к сети.")
        time.sleep(min(60, int(delay)) if delay.isdigit() else 2 ** attempt)


def api(public_url, remote_path, download=False, **params):
    query = {"public_key": public_url, **params}
    if remote_path != "/":
        query["path"] = remote_path
    url = API + ("/download" if download else "") + "?" + urlencode(query)
    with open_url(url) as response:
        return json.load(response)


def safe_name(name):
    if not isinstance(name, str) or name in {"", ".", ".."} or any(c in "/\\" or ord(c) < 32 for c in name):
        raise TransferError("Сервис вернул недопустимое имя файла.")
    return name


def checksum(info):
    for algorithm in ("sha256", "md5"):
        if info.get(algorithm):
            return algorithm, info[algorithm].lower()
    return None, None


def matches(path, info):
    if not path.is_file() or path.stat().st_size != info.get("size"):
        return False
    algorithm, expected = checksum(info)
    if not algorithm:
        return False
    with path.open("rb") as stream:
        digest = hashlib.new(algorithm)
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
        return digest.hexdigest() == expected


def save(public_url, remote, target, info):
    if matches(target, info):
        print(f"Проверен  {remote}", flush=True)
        return
    algorithm, expected = checksum(info)

    def transfer():
        link = api(public_url, remote, download=True)["href"]
        digest = hashlib.new(algorithm) if algorithm else None
        temp_path = None
        try:
            with open_url(link) as response, tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
                temp_path = Path(out.name)
                while chunk := response.read(CHUNK_SIZE):
                    out.write(chunk)
                    if digest:
                        digest.update(chunk)
                size = out.tell()
            if info.get("size") is not None and size != info["size"]:
                raise ConnectionError("incomplete file")
            if digest and digest.hexdigest() != expected:
                raise ConnectionError("checksum mismatch")
            os.replace(temp_path, target)
        finally:
            if temp_path:
                temp_path.unlink(missing_ok=True)

    print(f"Загрузка  {remote}", flush=True)
    retry(transfer, refresh_link=True)


def import_tree(public_url, destination):
    if destination.is_symlink():
        raise TransferError("Каталог назначения является символьной ссылкой.")
    destination.mkdir(exist_ok=True, parents=True)

    def visit(remote, directory):
        offset = 0
        while True:
            meta = retry(lambda: api(public_url, remote, limit=PAGE_SIZE, offset=offset, sort="name"))
            if meta["type"] == "file" and remote == "/":
                target = directory / safe_name(meta["name"])
                if target.is_symlink():
                    raise TransferError("Путь назначения содержит символьную ссылку.")
                save(public_url, remote, target, meta)
                return
            listing = meta["_embedded"]
            children = listing["items"]
            for item in children:
                name = safe_name(item["name"])
                target = directory / name
                if target.is_symlink():
                    raise TransferError("Путь назначения содержит символьную ссылку.")
                child = str(PurePosixPath(remote) / name)
                if item["type"] == "dir":
                    target.mkdir(exist_ok=True)
                    visit(child, target)
                elif item["type"] == "file":
                    save(public_url, child, target, item)
                else:
                    raise TransferError("Неизвестный тип объекта в папке.")
            offset += len(children)
            if offset >= listing.get("total", float("inf")) or (not children and "total" not in listing):
                return
            if not children:
                raise TransferError("Содержимое папки изменилось во время загрузки. Повторите команду.")

    visit("/", destination)


def main():
    parser = argparse.ArgumentParser(description="Скачать публичную папку Яндекс Диска с проверкой целостности.")
    parser.add_argument("url", help="Публичная ссылка организаторов")
    parser.add_argument("--output", type=Path, default=DESTINATION, help="Каталог для файлов (по умолчанию inputs/)")
    args = parser.parse_args()
    try:
        import_tree(args.url, args.output)
    except TransferError as exc:
        parser.exit(1, f"Импорт остановлен. {exc}\n")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"Импорт остановлен ({type(exc).__name__}). Проверьте каталог и формат ответа.\n")
    print(f"Готово. Материалы сохранены в {args.output}")


if __name__ == "__main__":
    main()
