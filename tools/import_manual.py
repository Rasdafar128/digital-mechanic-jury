"""Extract selectable PDF text as page-addressed manual records using Poppler."""
import argparse
import json
import re
from textwrap import dedent
import subprocess
import sys
from pathlib import Path


def extract(pdf, model, source, start, end, offset, url=None):
    if start < 1 or end < start or start + offset < 1:
        raise ValueError("Проверьте диапазон листов и смещение печатной страницы.")
    proc = subprocess.run(["pdftotext", "-f", str(start), "-l", str(end), "-layout",
                           "-enc", "UTF-8", str(pdf.resolve()), "-"],
                          capture_output=True, check=True, timeout=120)
    pages = []
    for number, raw in enumerate(proc.stdout.decode().split("\f"), start):
        # Preserve column boundaries so a cause can stay paired with its action.
        lines = dedent(raw.expandtabs()).splitlines()
        text = "\n".join(re.sub(r" {3,}", "\t", line.rstrip()) for line in lines if line.strip())
        if not text:
            continue
        if len(text) > 24000:
            raise ValueError(f"Слишком много текста на листе {number}. Проверьте извлечение.")
        page = {"source": source, "model": model, "page": number + offset, "pdf_page": number,
                "title": text.splitlines()[0][:180], "text": text}
        if url:
            page["url"] = url.split("#")[0] + f"#page={number}"
        pages.append(page)
    if not pages:
        raise ValueError("Нет текстового слоя в выбранных листах. Для скана потребуется OCR.")
    return pages


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--first", type=int, required=True, help="Первый физический лист PDF (с 1)")
    parser.add_argument("--last", type=int, required=True)
    parser.add_argument("--offset", type=int, required=True, help="Печатная страница минус номер листа PDF")
    parser.add_argument("--url", help="Доступная читателю ссылка на PDF")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        pages = extract(args.pdf, args.model, args.source, args.first, args.last, args.offset, args.url)
    except (FileNotFoundError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(str(exc))
    args.out.write_text(json.dumps(pages, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Сохранено страниц: {len(pages)}")
