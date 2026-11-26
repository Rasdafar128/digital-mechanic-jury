"""Install only the known manuals from the organizer's private ZIP and build the local index."""
import argparse
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import corpus
from build_corpus import build


def prepare(archive, destination):
    destination.mkdir(exist_ok=True, parents=True)
    expected = {doc[0] for doc in corpus.DOCS.values()}
    with zipfile.ZipFile(archive) as source, tempfile.TemporaryDirectory(dir=destination) as tmp:
        staged = {}
        for entry in source.infolist():
            raw = entry.filename
            names = [Path(raw).name]
            if not entry.flag_bits & 0x800:
                try:
                    names.append(Path(raw.encode("cp437").decode("cp866")).name)
                except UnicodeError:
                    pass
            name = next((n for n in names if n in expected), None)
            if name is None:
                continue
            if name in staged or entry.file_size > 250_000_000:
                raise ValueError("Неожиданная структура архива: " + name)
            target = Path(tmp, name)
            with source.open(entry) as reader, target.open("wb") as writer:
                shutil.copyfileobj(reader, writer)
            with target.open("rb") as check:
                if check.read(5) != b"%PDF-":
                    raise ValueError("Отсутствует заголовок PDF: " + name)
            staged[name] = target
        missing = expected.difference(staged)
        if missing:
            raise ValueError("Отсутствуют руководства: " + ", ".join(sorted(missing)))
        for name, path in staged.items():
            path.replace(destination / name)
        # Check anchors against the actual edition and retain full text only in private storage.
        build(destination, Path(tmp, "corpus_index.json.gz"))
    print("Готово: 6 руководств и поисковый индекс в", destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?", default=Path.home()/"Downloads"/"007_хакатон_ИИ.zip")
    parser.add_argument("--destination", type=Path, default=ROOT/"inputs")
    args = parser.parse_args()
    prepare(args.archive, args.destination)
