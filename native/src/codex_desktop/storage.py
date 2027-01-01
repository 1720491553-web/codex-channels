"""Shared state, process ownership and OS credential storage."""
from __future__ import annotations
import json
import os
import sqlite3
import threading
from pathlib import Path
from platformdirs import user_data_dir


def data_root():
    return Path(os.environ.get("CODEX_SUITE_DATA") or user_data_dir("CodexSuite", appauthor=False))


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with temp.open("xb") as f:
            os.chmod(temp, 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class OwnershipError(RuntimeError):
    pass


class Lease:
    def __init__(self, root, capability):
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        self.stream = (root / (capability + ".lock")).open("a+b")
        try:
            self.stream.seek(0)
            if not self.stream.read(1):
                self.stream.write(b"0")
                self.stream.flush()
            self.stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise OwnershipError("该功能已由另一个单功能程序或工作台占用，请先在该程序中停止。") from None

    def close(self):
        if not self.stream.closed:
            self.stream.close()


class Credentials:
    service = "CodexSuite.channels.v1"

    def __init__(self):
        import keyring
        if os.name == "nt":
            from keyring.backends.Windows import WinVaultKeyring
            self.backend = WinVaultKeyring()
        elif __import__("sys").platform == "darwin":
            from keyring.backends.macOS import Keyring
            self.backend = Keyring()
        else:
            self.backend = keyring.get_keyring()
        name = type(self.backend).__module__.lower()
        if not any(x in name for x in ("windows", "macos", "secretservice", "kwallet")):
            raise RuntimeError("系统安全凭据库不可用。请启用 Windows 凭据管理器、macOS 钥匙串或 Secret Service。")

    def get(self, channel):
        return self.backend.get_password(self.service, channel) or ""

    def set(self, channel, value):
        if value:
            self.backend.set_password(self.service, channel, value)


    def delete(self, channel):
        if self.get(channel):
            self.backend.delete_password(self.service, channel)


class Store:
    def __init__(self, root=None):
        self.root = Path(root or data_root())
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "suite.sqlite3", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                              "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP, channel TEXT, model TEXT, effort TEXT, action TEXT, detail TEXT);")

    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.lock, self.db:
            self.db.execute("INSERT INTO kv VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (key, json.dumps(value, ensure_ascii=False)))

    def event(self, channel, model, effort, action, detail):
        with self.lock, self.db:
            self.db.execute("INSERT INTO events(channel,model,effort,action,detail) VALUES (?,?,?,?,?)",
                            (channel, model, effort, action, str(detail)[:200]))
            self.db.execute("DELETE FROM events WHERE id < (SELECT MAX(id)-1000 FROM events)")

    def events(self):
        with self.lock:
            return self.db.execute("SELECT datetime(at,'localtime'),channel,model,effort,action,detail FROM events ORDER BY id DESC LIMIT 100").fetchall()

    def close(self):
        self.db.close()
