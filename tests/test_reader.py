from contextlib import redirect_stdout
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from pread.cli import main
from pread.marker_sync import MarkerSource
from pread.model import MODEL_SETTING, Model
from pread.reading import (
    add_note, export_notes, paragraphs, prepare, progress, save_progress, translate,
)
from pread.store import Paper, connect, save_papers, setting

try:
    import pymupdf
except ImportError:
    pymupdf = None


class ModelStub:
    def __init__(self, name="test"):
        self.name = name
        self.calls = []

    def identity(self):
        return self.name

    def complete(self, instructions, source):
        self.calls.append((instructions, source))
        return "中文译文"


@unittest.skipUnless(pymupdf is not None, "Install the reader extra to test PDF handling")
class ReaderTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.db_path = self.root / "research.db"
        self.paper = Paper("2601.12345", 2, "Paper", "Summary", "2026-01-01", "2026-01-02", [], [])
        self.source = self.root / "source.pdf"
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((60, 60), "Introduction\nGPU kernel throughput improved.")
            pdf.new_page().insert_text((60, 60), "Results\nThe baseline uses 16 GPUs.")
            pdf.save(self.source)
        with connect(self.db_path) as db:
            save_papers(db, [self.paper])

    def test_download_parse_and_keep_exact_version(self):
        urls = []

        def fetch(url):
            urls.append(url)
            return BytesIO(self.source.read_bytes())

        with connect(self.db_path) as db:
            with self.assertRaises(ValueError):
                prepare(db, self.root, self.paper, open_url=lambda _: BytesIO(b"html"))
            first = prepare(db, self.root, self.paper, open_url=fetch)
            self.assertEqual(prepare(db, self.root, self.paper, open_url=fetch), first)
            self.assertEqual(first["paragraphs"], 2)
            self.assertEqual(Path(first["pdf"]).read_bytes(), self.source.read_bytes())
            self.assertEqual([row["section"] for row in paragraphs(db, self.paper)], ["Introduction", "Results"])
        self.assertEqual(urls, ["https://arxiv.org/pdf/2601.12345v2"])

    def test_cache_progress_notes_and_cli_version(self):
        with redirect_stdout(StringIO()):
            self.assertEqual(main(["--db", str(self.db_path), "prepare", self.paper.id,
                                   "--version", "2", "--pdf", str(self.source)]), 0)
        with connect(self.db_path) as db:
            first, second = paragraphs(db, self.paper)
            model = ModelStub()
            self.assertIsNone(translate(db, self.paper, first, model, cached_only=True))
            self.assertEqual(translate(db, self.paper, first, model), "中文译文")
            self.assertEqual(translate(db, self.paper, first, model), "中文译文")
            self.assertEqual(len(model.calls), 1)
            self.assertIsNone(translate(db, self.paper, first, ModelStub("other"), cached_only=True))
            save_progress(db, self.paper, first["anchor"], 32)
            save_progress(db, self.paper, second["anchor"], 13)
            self.assertEqual(tuple(progress(db, self.paper)), (second["anchor"], 45))
            add_note(db, self.paper, second["anchor"], "Benchmark note")
            self.assertIn("Results · p. 2", export_notes(db, self.paper))

    def test_desktop_navigation_pdf_and_modes(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtTest import QTest
            from PySide6.QtWidgets import QApplication
            from pread.desktop import Reader
        except ImportError:
            self.skipTest("Qt is unavailable")
        app = QApplication.instance() or QApplication([])
        with connect(self.db_path) as db:
            prepare(db, self.root, self.paper, self.source)
        window = Reader(self.db_path, self.paper.id, self.paper.version)
        window.show()
        app.processEvents()
        self.assertTrue(window.pdf_loaded)
        window.outline.setCurrentRow(1)
        self.assertIn("16 GPUs", window.original.toPlainText())
        self.assertEqual(window.pdf.pageNavigator().currentPage(), 1)
        window.modes.setCurrentIndex(2)
        self.assertFalse(window.original.isVisible())
        window.modes.setCurrentIndex(3)
        self.assertEqual(window.views.currentWidget(), window.pdf)
        window.lookup_window.query.setText("throughput")
        window.lookup_window.lookup()
        for _ in range(100):
            if not window.busy:
                break
            QTest.qWait(20)
        self.assertEqual(window.lookup_window.sources.count(), 1)
        window.lookup_window.open_source(window.lookup_window.sources.item(0))
        self.assertEqual(window.paragraph_list.currentRow(), 0)
        self.assertTrue(window.close())
        window.deleteLater()
        QTest.qWait(50)

    def test_desktop_preview_and_continuous_reading(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtTest import QTest
            from PySide6.QtWidgets import QApplication
            from pread.desktop import Reader
        except ImportError:
            self.skipTest("Qt is unavailable")
        app = QApplication.instance() or QApplication([])
        window = Reader(self.db_path, self.paper.id, self.paper.version)
        window.show()
        app.processEvents()
        try:
            self.assertEqual(window.original.toPlainText(), self.paper.abstract)
            self.assertTrue(window.prepare_button.isVisible())
            self.assertFalse(window.nav_tabs.isVisible())
            self.assertFalse(window.translation_card.isVisible())

            with connect(self.db_path) as db:
                prepare(db, self.root, self.paper, self.source)
                db.execute("UPDATE paragraph SET ordinal = 2 WHERE ordinal = 1")
                db.execute(
                    "INSERT INTO paragraph VALUES (?, ?, 1, 'p0001-002', 1, 'Introduction', ?)",
                    (self.paper.id, self.paper.version, "Another paragraph in the same section."),
                )
            window.load_paper()
            self.assertIn("GPU kernel throughput", window.original.toPlainText())
            self.assertIn("Another paragraph", window.original.toPlainText())
            window.move_paragraph(1)
            self.assertEqual(window.paragraph_list.currentRow(), 1)
            window.modes.setCurrentIndex(0)
            self.assertEqual(window.original.toPlainText(), "Another paragraph in the same section.")
            window.rail_toggle.click()
            self.assertFalse(window.rail.isVisible())
        finally:
            window.close()
            window.deleteLater()
            QTest.qWait(50)

    def test_searchable_library_and_model_settings(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtTest import QTest
            from PySide6.QtWidgets import QApplication
            from pread.desktop import Reader
            from pread.reader_dialogs import ModelSettings, PaperPicker
        except ImportError:
            self.skipTest("Qt is unavailable")
        app = QApplication.instance() or QApplication([])
        with connect(self.db_path) as db:
            save_papers(db, [Paper("2601.99999", 1, "Parallel$^2$ Reading", "Second summary",
                                   "2026-01-02", "2026-01-02", ["Example Author"], [])])
        window = Reader(self.db_path, self.paper.id, self.paper.version)
        picker = PaperPicker(window.papers, window.paper_index, window)
        picker.show()
        app.processEvents()
        picker.search.setText("example 2601.99999")
        self.assertEqual(picker.results.count(), 1)
        picker.search.setText("parallel2 reading")
        self.assertEqual(picker.results.currentItem().text(), "Parallel² Reading")
        picker.accept_paper()
        window.open_paper(picker.selected)
        self.assertEqual(window.title.text(), "Parallel² Reading")
        self.assertEqual(window.paper.title, "Parallel$^2$ Reading")

        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, self.headers.get("Authorization"), body))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"OK"}}]}')

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                dialog = ModelSettings(window, None)
                dialog.endpoint.setText(f"http://127.0.0.1:{server.server_port}/v1")
                dialog.name.setText("test-model")
                dialog.key.setText("session-key")
                dialog.test_connection()
                for _ in range(100):
                    if not window.busy:
                        break
                    QTest.qWait(20)
                self.assertIn("连接成功", dialog.status.text())
                self.assertEqual(requests[0][:2], ("/v1/chat/completions", "Bearer session-key"))
                self.assertEqual(requests[0][2]["model"], "test-model")
                dialog.save_values()
                with connect(self.db_path) as db:
                    dialog.model.save_connection(db)
                    self.assertEqual(Model.configured(db).name, "test-model")
                    self.assertNotIn("session-key", setting(db, MODEL_SETTING))
            finally:
                server.shutdown()
                thread.join()
                window.close()
                window.deleteLater()
                QTest.qWait(50)

    def test_reader_synchronizes_on_open_and_reopen(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtTest import QTest
            from PySide6.QtWidgets import QApplication
            from pread.desktop import Reader
        except ImportError:
            self.skipTest("Qt is unavailable")
        app = QApplication.instance() or QApplication([])
        with connect(self.db_path) as db:
            MarkerSource("root@example.com").save(db)
        calls = []
        new_paper = Paper("2601.99999", 1, "New paper", "", "2026-01-02", "2026-01-02", [], [])

        def download(_, destination):
            calls.append(destination)
            destination.write_text(json.dumps({"format": 1, "versions": [asdict(new_paper)]}), encoding="utf-8")

        def wait_for_sync(window, expected):
            for _ in range(100):
                if len(calls) == expected and window.sync_job is None:
                    break
                QTest.qWait(20)
            self.assertEqual(len(calls), expected)
            self.assertIsNone(window.sync_job)
            self.assertEqual(window.sync_button.text(), "已同步")

        with patch.object(MarkerSource, "download", download):
            window = Reader(self.db_path, self.paper.id, self.paper.version)
            try:
                window.show()
                wait_for_sync(window, 1)
                self.assertEqual({paper.id for paper, _ in window.papers}, {self.paper.id, new_paper.id})
                self.assertEqual(window.paper, self.paper)
                window.hide()
                app.processEvents()
                window.show()
                wait_for_sync(window, 2)
                window.show_sync_history()
                self.assertIn("新增 1 条", window.sync_history.entries.toPlainText())
                self.assertIn("新增 0 条", window.sync_history.entries.toPlainText())
            finally:
                window.close()
                window.deleteLater()
                QTest.qWait(50)
