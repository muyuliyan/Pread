from dataclasses import asdict, replace
from datetime import date
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pread.marker_sync import MarkerSource
from pread.ranking import load_config
from pread.store import Paper, connect, latest_papers


class MarkerSyncTests(unittest.TestCase):
    def test_sync_imports_and_preserves_catalog_when_snapshot_is_invalid(self):
        source = MarkerSource("reader@example.com")
        paper = Paper("2611.12345", 1, "Example", "GPU Kernel", "2026-11-20", "2026-11-20", [], [])
        config = load_config()
        today = date(2026, 11, 29)

        def download(_, destination):
            destination.write_text(json.dumps({"format": 1, "versions": records}), encoding="utf-8")

        with TemporaryDirectory() as folder, patch.object(MarkerSource, "download", download):
            path = Path(folder) / "research.db"
            records = [asdict(paper)]
            self.assertEqual(source.sync(path, config, today), {"imported": 1, "added": 1, "updated": 0})
            self.assertEqual(source.sync(path, config, today), {"imported": 1, "added": 0, "updated": 0})
            revised = replace(paper, abstract="Updated metadata")
            records = [asdict(revised)]
            self.assertEqual(source.sync(path, config, today), {"imported": 1, "added": 0, "updated": 1})
            records = [asdict(paper) | {"id": "2611.99999"}, asdict(paper) | {"version": 0}]
            with self.assertRaises(ValueError):
                source.sync(path, config, today)
            with connect(path) as db:
                self.assertEqual(latest_papers(db), [revised])
                self.assertIsNotNone(db.execute("SELECT 1 FROM recommendation").fetchone())
                log = db.execute("SELECT * FROM sync_log ORDER BY id").fetchall()
                self.assertEqual(len(log), 4)
                self.assertEqual(json.loads(log[1]["result"])["added"], 0)
                self.assertTrue(log[3]["error"])
                self.assertTrue(all(row["finished_at"] for row in log))

    def test_probe_records_reachable_server_and_missing_snapshot(self):
        source = MarkerSource("reader@example.com")
        responses = iter((b"1760000000 1024\n", b"missing\n"))

        def remote(_, command, stream, timeout):
            self.assertIn("stat", command)
            self.assertEqual(timeout, 15)
            stream.write(next(responses))

        with TemporaryDirectory() as folder, patch.object(MarkerSource, "run_remote", remote):
            path = Path(folder) / "research.db"
            self.assertEqual(source.probe(path)["bytes"], 1024)
            self.assertFalse(source.probe(path)["readable"])
            with connect(path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sync_log WHERE kind = 'probe'").fetchone()[0], 2)

    def test_download_uses_noninteractive_ssh_and_configured_port(self):
        source = MarkerSource("root@127.0.0.1", "/home/reader/markers.json", 2222)
        with TemporaryDirectory() as folder, patch("pread.marker_sync.start_ssh") as run:
            process = run.return_value.__enter__.return_value
            process.returncode = 0

            def start(_, stream):
                stream.write(gzip.compress(b'{"format":1,"versions":[]}'))
                return run.return_value

            run.side_effect = start
            process.communicate.return_value = (None, b"")
            destination = Path(folder) / "markers.json"
            source.download(destination)
            self.assertEqual(json.loads(destination.read_text())["versions"], [])
        command = run.call_args.args[0]
        self.assertIn("BatchMode=yes", command)
        self.assertIn("StrictHostKeyChecking=yes", command)
        self.assertEqual(command[-4:], ["-p", "2222", "root@127.0.0.1", "gzip -6c -- /home/reader/markers.json"])
        with self.assertRaises(ValueError):
            MarkerSource("-some-option")
