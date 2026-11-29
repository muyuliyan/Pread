import argparse
from datetime import datetime
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from pread.desktop import Reader
from pread.ranking import load_config


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    app = QApplication([])
    app.setApplicationName("Pread")
    data_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    database = args.db or Path(data_dir) / "research.db"
    try:
        config = load_config(args.config)
        today = datetime.now(ZoneInfo(config["timezone"])).date()
        if args.smoke_test:
            import pymupdf

            with pymupdf.open() as document:
                document.new_page().insert_text((40, 40), "Pread")
                assert document[0].get_text().strip() == "Pread"
            config["hotkeys"] = dict.fromkeys(("reader", "lookup", "translate", "explain", "note"), False)
        window = Reader(database, today=today, config=config)
        if args.smoke_test:
            window.close()
            app.processEvents()
            return 0
        window.show()
        return app.exec()
    except (OSError, ValueError, sqlite3.Error) as error:
        if not args.smoke_test:
            QMessageBox.critical(None, "Pread", str(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
