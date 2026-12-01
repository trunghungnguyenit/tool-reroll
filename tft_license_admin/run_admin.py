"""Điểm vào để chạy và đóng gói (PyInstaller): python tft_license_admin/run_admin.py  hoặc  python -m tft_license_admin."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # chạy trực tiếp file này: thêm thư mục gốc repo để import core/ui
    from tft_license_admin.app import run_app

    sys.exit(run_app(sys.argv[1:]))
