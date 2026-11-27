"""Install only the known manuals from the organizer's private ZIP and build the local index."""
import argparse
from contextlib import closing
import filecmp
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import corpus
from tools.build_corpus import build


def publish(staged, destination, backup):
    # Serialize installers on the same volume. The deployed stand switches releases separately.
    with closing(sqlite3.connect(destination / ".manuals-install.lock", timeout=60)) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        backup.mkdir()
        replaced = []
        changed = {}
        for name, source in staged.items():
            target = destination / name
            if not target.is_symlink() and target.is_file() and filecmp.cmp(source, target, shallow=False):
                continue
            changed[name] = source
            if target.is_symlink() or target.exists():
                try:
                    os.link(target, backup / name, follow_symlinks=False)
                except OSError:
                    shutil.copy2(target, backup / name, follow_symlinks=False)
        try:
            for name, source in changed.items():
                source.replace(destination / name)
                replaced.append(name)
        except BaseException:
            for name in reversed(replaced):
                old = backup / name
                if old.exists() or old.is_symlink():
                    old.replace(destination / name)
                else:
                    (destination / name).unlink()
            raise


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
        stage = Path(tmp)
        # Validate editions and finish indexing before publishing any new PDF.
        build(stage, stage / "corpus_index.json.gz", destination / "curation.txt")
        staged["corpus_index.json.gz"] = stage / "corpus_index.json.gz"
        staged["manuals_fts.sqlite3"] = stage / "manuals_fts.sqlite3"
        publish(staged, destination, stage / "previous")
    print("Готово: 6 руководств и поисковый индекс в", destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?", default=Path.home()/"Downloads"/"007_хакатон_ИИ.zip")
    parser.add_argument("--destination", type=Path, default=ROOT/"inputs")
    args = parser.parse_args()
    prepare(args.archive, args.destination)
