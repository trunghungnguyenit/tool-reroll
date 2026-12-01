"""Vị trí dữ liệu của công cụ Admin (ngoài repo) và nơi tìm khóa/sổ cũ để nhập vào."""

import os
import sys
from pathlib import Path

DATA_ENV = "TFT_ADMIN_DATA"
PRIVATE_KEY_NAME = "private.key"
DB_NAME = "admin.db"
LEGACY_LEDGER_NAME = "issued.csv"


def data_dir(override: str | os.PathLike | None = None) -> Path:
    """Thư mục dữ liệu: tham số > biến môi trường TFT_ADMIN_DATA > %APPDATA%\\TFT_License_Admin."""
    if override:
        return Path(override)
    env = os.environ.get(DATA_ENV)
    if env:
        return Path(env)
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "TFT_License_Admin"


def key_path(base: Path) -> Path:
    return base / PRIVATE_KEY_NAME


def db_path(base: Path) -> Path:
    return base / DB_NAME


def backup_dir(base: Path) -> Path:
    return base / "backups"


def legacy_key_candidates(extra: list[Path] | None = None) -> list[Path]:
    """Các nơi từng chứa private.key của công cụ cấp Key cũ: cạnh mã nguồn/exe và thư mục tft_license_admin trên Desktop."""
    here = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    folders = [*(extra or []), here, Path.home() / "Desktop" / "tft_license_admin"]
    seen, found = set(), []
    for folder in folders:
        candidate = folder / PRIVATE_KEY_NAME
        try:
            real = candidate.resolve()
        except OSError:
            continue
        if real not in seen and candidate.is_file():
            seen.add(real)
            found.append(candidate)
    return found
