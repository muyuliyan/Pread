from argparse import Namespace
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Lock

from .cli import ensure_week, import_markers
from .store import connect, setting


SYNC_SETTING = "marker_sync"
DEFAULT_REMOTE_PATH = "/root/.local/share/pread/markers.json"
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
DOWNLOAD_TIMEOUT = 180
SSH_START_LOCK = Lock()


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def finish_activity(db, log_id, *, result=None, error=None):
    db.execute("UPDATE sync_log SET finished_at = ?, result = ?, error = ? WHERE id = ?",
               (timestamp(), json.dumps(result) if result is not None else None, error, log_id))


@contextmanager
def activity(db_path, source, kind):
    with connect(db_path) as db:
        log_id = db.execute("INSERT INTO sync_log (kind, target, started_at) VALUES (?, ?, ?)",
                            (kind, source.target, timestamp())).lastrowid
    try:
        yield log_id
    except Exception as error:
        with connect(db_path) as db:
            finish_activity(db, log_id, error=str(error)[:2000])
        raise


def start_ssh(command, destination):
    options = dict(stdin=subprocess.DEVNULL, stdout=destination, stderr=subprocess.PIPE,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    bundle = getattr(sys, "_MEIPASS", None)
    if sys.platform != "win32" or bundle is None:
        return subprocess.Popen(command, **options)

    import ctypes

    # Windows OpenSSH must load its own DLLs instead of PyInstaller's bundled versions.
    environment = os.environ.copy()
    bundle_root = Path(bundle).resolve()
    path_entries = environment.get("PATH", "").split(os.pathsep)
    environment["PATH"] = os.pathsep.join(entry for entry in path_entries if not
                                         (Path(entry).is_absolute() and Path(entry).is_relative_to(bundle_root)))
    set_dll_directory = ctypes.windll.kernel32.SetDllDirectoryW
    with SSH_START_LOCK:
        set_dll_directory(None)
        try:
            return subprocess.Popen(command, env=environment, **options)
        finally:
            set_dll_directory(str(bundle_root))


@dataclass(frozen=True)
class MarkerSource:
    target: str
    path: str = DEFAULT_REMOTE_PATH
    port: int | None = None

    def __post_init__(self):
        if not re.fullmatch(r"(?:(?:[a-zA-Z0-9_][\w.-]*)@)?(?:[a-zA-Z0-9][a-zA-Z0-9_.-]*|\[[0-9a-fA-F:]+\])",
                            self.target, re.ASCII):
            raise ValueError("请输入 user@主机名、IP 或 SSH 别名。")
        if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", self.path) or self.path.endswith("/"):
            raise ValueError("请输入 VPS 上的快照绝对路径。")
        if self.port is not None and (type(self.port) is not int or not 1 <= self.port <= 65535):
            raise ValueError("SSH 端口必须在 1 到 65535 之间。")

    @classmethod
    def load(cls, db):
        saved = setting(db, SYNC_SETTING)
        return cls(**json.loads(saved)) if saved else None

    def save(self, db):
        db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (SYNC_SETTING, json.dumps(asdict(self))))

    def run_remote(self, remote_command, destination, timeout):
        native = Path(os.environ.get("SystemRoot", "")) / "System32" / "OpenSSH" / "ssh.exe"
        executable = str(native) if sys.platform == "win32" and native.is_file() else shutil.which("ssh")
        if not executable:
            raise ValueError("找不到 ssh，请安装 Windows OpenSSH 客户端。")
        command = [executable, "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8",
                   "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]
        if self.port is not None:
            command.extend(["-p", str(self.port)])
        command.extend([self.target, remote_command])
        with start_ssh(command, destination) as process:
            try:
                _, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as error:
                process.kill()
                raise ValueError(f"SSH 操作超过 {timeout} 秒。") from error
            if process.returncode:
                detail = stderr.decode(errors="replace").strip()
                raise ValueError(detail or f"SSH 退出代码 {process.returncode}")

    def probe(self, db_path):
        with activity(db_path, self, "probe") as log_id, TemporaryFile() as output:
            self.run_remote(f"if [ -f {self.path} ] && [ -r {self.path} ]; then "
                            f"stat -c '%Y %s' -- {self.path}; else printf 'missing\\n'; fi",
                            output, 15)
            output.seek(0)
            response = output.read(1024).decode(errors="replace").strip()
            result = {"readable": response != "missing"}
            if result["readable"]:
                match = re.fullmatch(r"(-?\d+) (\d+)", response)
                if not match:
                    raise ValueError("SSH 已连接，但无法识别快照信息。")
                result.update(modified_at=datetime.fromtimestamp(int(match[1]), timezone.utc).isoformat(),
                              bytes=int(match[2]))
            with connect(db_path) as db:
                finish_activity(db, log_id, result=result)
            return result

    def download(self, destination):
        compressed = destination.with_suffix(".json.gz")
        with compressed.open("wb") as stream:
            self.run_remote(f"gzip -6c -- {self.path}", stream, DOWNLOAD_TIMEOUT)
        with gzip.open(compressed, "rb") as stream:
            snapshot = stream.read(MAX_SNAPSHOT_BYTES + 1)
        if len(snapshot) > MAX_SNAPSHOT_BYTES:
            raise ValueError("快照超过 64 MiB。")
        destination.write_bytes(snapshot)

    def sync(self, db_path, config, today):
        with activity(db_path, self, "sync") as log_id, TemporaryDirectory(prefix="pread-sync-") as directory:
            snapshot = Path(directory) / "markers.json"
            self.download(snapshot)
            if snapshot.stat().st_size > MAX_SNAPSHOT_BYTES:
                raise ValueError("快照超过 64 MiB。")
            with connect(db_path) as db:
                db.execute("BEGIN IMMEDIATE")
                before = db.execute("SELECT COUNT(*) FROM paper_version").fetchone()[0]
                changes = db.total_changes
                result = import_markers(db, snapshot)
                added = db.execute("SELECT COUNT(*) FROM paper_version").fetchone()[0] - before
                result.update(added=added, updated=db.total_changes - changes - added)
                if today is not None:
                    ensure_week(db, Namespace(no_collect=True, days=30, semantic=False), config, today)
                finish_activity(db, log_id, result=result)
            return result
