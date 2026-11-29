from argparse import Namespace
from dataclasses import asdict, dataclass
import gzip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from .cli import ensure_week, import_markers
from .store import connect, setting


SYNC_SETTING = "marker_sync"
DEFAULT_REMOTE_PATH = "/root/.local/share/pread/markers.json"
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
DOWNLOAD_TIMEOUT = 180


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

    def download(self, destination):
        native = Path(os.environ.get("SystemRoot", "")) / "System32" / "OpenSSH" / "ssh.exe"
        executable = str(native) if sys.platform == "win32" and native.is_file() else shutil.which("ssh")
        if not executable:
            raise ValueError("找不到 ssh，请安装 Windows OpenSSH 客户端。")
        command = [executable, "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8",
                   "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]
        if self.port is not None:
            command.extend(["-p", str(self.port)])
        # The validated path contains no shell metacharacters. Compress on the VPS
        # to avoid transferring the full JSON file over a slow connection.
        command.extend([self.target, f"gzip -6c -- {self.path}"])
        compressed = destination.with_suffix(".json.gz")
        with compressed.open("wb") as stream, start_ssh(command, stream) as process:
            try:
                _, stderr = process.communicate(timeout=DOWNLOAD_TIMEOUT)
            except subprocess.TimeoutExpired as error:
                process.kill()
                raise ValueError(f"SSH 下载超过 {DOWNLOAD_TIMEOUT} 秒。") from error
            if process.returncode:
                detail = stderr.decode(errors="replace").strip()
                raise ValueError(detail or f"SSH 退出代码 {process.returncode}")
        with gzip.open(compressed, "rb") as stream:
            snapshot = stream.read(MAX_SNAPSHOT_BYTES + 1)
        if len(snapshot) > MAX_SNAPSHOT_BYTES:
            raise ValueError("快照超过 64 MiB。")
        destination.write_bytes(snapshot)

    def sync(self, db_path, config, today):
        with TemporaryDirectory(prefix="pread-sync-") as directory:
            snapshot = Path(directory) / "markers.json"
            self.download(snapshot)
            if snapshot.stat().st_size > MAX_SNAPSHOT_BYTES:
                raise ValueError("快照超过 64 MiB。")
            with connect(db_path) as db:
                result = import_markers(db, snapshot)
                if today is not None:
                    ensure_week(db, Namespace(no_collect=True, days=30, semantic=False), config, today)
            return result["imported"]
