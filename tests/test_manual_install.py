import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import corpus
from tools.prepare_official import prepare, publish


class ManualInstall(unittest.TestCase):
    def test_failed_edition_check_keeps_existing_pdfs_and_index(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            dest = base / "inputs"
            dest.mkdir()
            names = [doc[0] for doc in corpus.DOCS.values()]
            with zipfile.ZipFile(base / "manuals.zip", "w") as archive:
                for name in names:
                    archive.writestr(name, b"%PDF-unverified")
                    (dest / name).write_bytes(b"%PDF-installed")
            (dest / "manuals_fts.sqlite3").write_bytes(b"installed index")
            with patch("tools.prepare_official.build", side_effect=ValueError("wrong edition")):
                with self.assertRaisesRegex(ValueError, "wrong edition"):
                    prepare(base / "manuals.zip", dest)
            for name in names:
                self.assertEqual((dest / name).read_bytes(), b"%PDF-installed")
            self.assertEqual((dest / "manuals_fts.sqlite3").read_bytes(), b"installed index")

    def test_publish_restores_replaced_files_and_preserves_unchanged_permissions(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp)
            stage = dest / "stage"
            stage.mkdir()
            staged = {}
            for name in ("old", "same", "new", "index"):
                staged[name] = stage / name
                staged[name].write_text(name)
            (dest / "old").write_text("previous")
            (dest / "same").write_text("same")
            (dest / "same").chmod(0o600)
            unchanged = (dest / "same").stat()
            staged["index"].unlink()
            with self.assertRaises(FileNotFoundError):
                publish(staged, dest, stage / "backup")
            self.assertEqual((dest / "old").read_text(), "previous")
            self.assertFalse((dest / "new").exists())
            self.assertEqual((dest / "same").stat().st_ino, unchanged.st_ino)
            self.assertEqual((dest / "same").stat().st_mode, unchanged.st_mode)

    def test_unreadable_full_corpus_keeps_curated_answers_available(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"MANUALS_DIR": temp}):
            import gzip
            import json
            record = {"fault_code": "N01", "pdf_page": 320, "page": 319, "doc_id": "ymz536-rk",
                      "title": "Учебная таблица", "text": "Учебная проверка крышек коренных подшипников", "tags": ["крышки", "коренные", "подшипники"]}
            (Path(temp) / "corpus_index.json.gz").write_bytes(gzip.compress(json.dumps([record]).encode()))
            (Path(temp) / corpus.DOCS["ymz536-rk"][0]).touch()
            (Path(temp) / "manuals_fts.sqlite3").touch()
            with patch("corpus.os.access", return_value=False):
                results = corpus.search("ЯМЗ-536", question="момент затяжки крышек коренных подшипников")
                self.assertIn(320, [p["pdf_page"] for p in results])
                self.assertTrue(all(p["url"] == "/manuals/ymz536-rk.pdf#page=320" for p in results))
                self.assertEqual(corpus.search("ЯМЗ-536", question="радиостанция"), [])

    def test_offline_reference_never_links_back_to_the_external_full_pdf(self):
        import json
        import engine
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"MANUALS_DIR": temp}):
            page = {"doc_id": "ymz536-re", "pdf_page": 173, "page": 172, "model": "ЯМЗ-536",
                    "source": "Учебная ссылка", "title": "Зазор клапана", "text": "Учебная проверка щупом.",
                    "url": "https://din76.ru/full-reference.pdf#page=173", "facts": [{"kind": "norm", "text": "Учебный допуск."}]}
            (Path(temp) / "reference_pages.json").write_text(json.dumps([page]), encoding="utf-8")
            pages = engine.demo_pages()
            self.assertEqual(pages[0]["url"], "/manuals/ymz536-re.pdf#page=173")
            steps = engine.localize({"sources": pages, "actions": []}, "ru")["steps"]
            cited = [step for step in steps if step["sources"]]
            self.assertEqual(cited[0]["source_indices"], [1])
            self.assertEqual(cited[0]["sources"][0]["url"], pages[0]["url"])
            self.assertNotIn("din76", str(steps))
