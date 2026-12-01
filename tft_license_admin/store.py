"""Lưu trữ SQLite của công cụ Admin: khách hàng, thiết bị (Mã máy), Key đã cấp, sự kiện (lịch sử), cài đặt. Không biết gì về Qt hay luật nghiệp vụ."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    tag TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    machine_code TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    retired_at INTEGER,
    retired_reason TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS licenses (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    device_id INTEGER NOT NULL REFERENCES devices(id),
    kind TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT 'issue',
    days INTEGER,
    entry_hours INTEGER,
    issued_at INTEGER NOT NULL,
    entry_expires_at INTEGER NOT NULL,
    key_id TEXT NOT NULL,
    key_text TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'issued',
    activated_at INTEGER,
    price INTEGER NOT NULL DEFAULT 0,
    paid INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    replaces_id INTEGER,
    legacy INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts INTEGER NOT NULL,
    type TEXT NOT NULL,
    customer_id INTEGER,
    device_id INTEGER,
    license_id INTEGER,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_devices_customer ON devices(customer_id);
CREATE INDEX IF NOT EXISTS idx_licenses_device ON licenses(device_id);
CREATE INDEX IF NOT EXISTS idx_licenses_customer ON licenses(customer_id);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""

COLUMNS = {
    "customers": {"name", "contact", "tag", "notes", "archived", "created_at"},
    "devices": {"customer_id", "machine_code", "label", "status", "retired_at", "retired_reason", "created_at"},
    "licenses": {"customer_id", "device_id", "kind", "reason", "days", "entry_hours", "issued_at", "entry_expires_at", "key_id", "key_text",
                 "state", "activated_at", "price", "paid", "note", "replaces_id", "legacy"},
    "events": {"ts", "type", "customer_id", "device_id", "license_id", "detail"},
}


class Store:
    """Một kết nối SQLite. path=':memory:' cho test. Ghi ngoài `with store.tx()` thì tự lưu từng lệnh."""

    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, isolation_level=None)  # tự quản lý giao dịch bằng BEGIN/COMMIT
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        if self.conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self):
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[None]:
        """Nhiều thay đổi liên quan (cấp Key + ngưng máy cũ + ghi sự kiện) hoặc cùng thành công hoặc cùng bị hủy."""
        self.conn.execute("BEGIN")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    # ------------------------------------------------------------------ truy vấn chung
    def insert(self, table: str, **values) -> int:
        self._check(table, values)
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        return self.conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values())).lastrowid

    def update(self, table: str, row_id: int, **values) -> None:
        if not values:
            return
        self._check(table, values)
        sets = ", ".join(f"{c} = ?" for c in values)
        self.conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*values.values(), row_id))

    def get(self, table: str, row_id: int) -> dict | None:
        row = self.conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
        return dict(row) if row else None

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    @staticmethod
    def _check(table: str, values: dict) -> None:
        unknown = set(values) - COLUMNS[table]
        if unknown:
            raise KeyError(f"cột không có trong {table}: {sorted(unknown)}")

    # ------------------------------------------------------------------ cài đặt
    def setting(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ------------------------------------------------------------------ sao lưu
    def backup_to(self, dest: Path) -> None:
        """Bản sao nhất quán của cả cơ sở dữ liệu (dùng được khi đang mở)."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(str(dest))
        try:
            self.conn.backup(target)
        finally:
            target.close()
