"""Điểm vào của công cụ Admin: nạp (hoặc thiết lập) khóa riêng, mở cơ sở dữ liệu, tự sao lưu mỗi ngày, hiện cửa sổ chính."""

import argparse
import sys
import traceback
from pathlib import Path

from nacl.signing import SigningKey

from . import APP_NAME, keystore, paths
from .service import LicenseService
from .store import Store


def load_or_setup_key(base: Path, parent=None) -> tuple[SigningKey | None, Path | None]:
    """Trả (khóa, file khóa cũ vừa nhập hoặc None). Chưa có khóa thì hỏi người dùng; đóng hộp thoại thì trả (None, None)."""
    from PySide6.QtWidgets import QDialog, QMessageBox

    from .dialogs import KeySetupDialog

    target = paths.key_path(base)
    if target.exists():
        try:
            return keystore.load(target), None
        except keystore.KeyStoreError as e:
            QMessageBox.critical(parent, APP_NAME, f"{e}\n\nKhông ghi đè khóa đang có. Hãy sửa hoặc khôi phục file rồi mở lại.")
            return None, None
    dlg = KeySetupDialog(base, paths.legacy_key_candidates())
    if dlg.exec() != QDialog.DialogCode.Accepted or dlg.key is None:
        return None, None
    return dlg.key, dlg.source


def offer_ledger_import(service: LicenseService, source_key: Path | None, parent=None) -> None:
    """Vừa nhập khóa cũ và cạnh nó có issued.csv: hỏi có nhập sổ cũ vào cơ sở dữ liệu mới không."""
    if source_key is None:
        return
    ledger = source_key.parent / paths.LEGACY_LEDGER_NAME
    if not ledger.is_file():
        return
    from PySide6.QtWidgets import QMessageBox

    if QMessageBox.question(parent, APP_NAME, f"Tìm thấy sổ Key cũ:\n{ledger}\n\nNhập vào công cụ mới? (Chạy lại không tạo trùng; file gốc giữ nguyên.)") \
            != QMessageBox.StandardButton.Yes:
        return
    imported, skipped = service.import_legacy_ledger(ledger)
    QMessageBox.information(parent, APP_NAME, f"Đã nhập {imported} Key ({skipped} dòng bỏ qua).")


MODULES = ("app", "dialogs", "keystore", "main_window", "pages", "paths", "service", "store", "style")


def selftest(out_path: Path | None = None) -> int:
    """Tự kiểm tra bản đóng gói (exe không có console nên kết quả ghi vào file): nạp mọi module, ký và đọc lại một Key, dựng cửa sổ chính
    trên cơ sở dữ liệu tạm. Không đụng dữ liệu thật, không cần khóa riêng thật."""
    import importlib
    import tempfile

    out = out_path or Path(tempfile.gettempdir()) / "TFT_License_Admin_selftest.txt"
    lines: list[str] = []
    ok = True

    def step(name, fn):
        nonlocal ok
        try:
            lines.append(f"OK    {name}: {fn()}")
        except Exception as e:
            ok = False
            lines.append(f"LỖI   {name}: {type(e).__name__}: {e}")

    def load_modules():
        for m in MODULES:
            importlib.import_module(f"tft_license_admin.{m}")
        return f"{len(MODULES)} module"

    def sign_and_read():
        from core import license as lic

        service = LicenseService(Store(":memory:"), SigningKey.generate())
        cid = service.add_customer("Kiểm tra")
        code = lic.format_machine_code(bytes(range(16)))
        row = service.issue(cid, code, 30)
        info = lic.verify_key(row["key_text"], lic.parse_machine_code(code), service.public)
        revoke = service.revoke_device(row["device_id"])
        if info.days != 30 or lic.verify_key(revoke["key_text"], lic.parse_machine_code(code), service.public).kind != lic.KIND_REVOKE:
            raise RuntimeError("Key giải mã sai")
        return "ký và đọc lại Key 30 ngày + Key thu hồi"

    def build_window():
        from PySide6.QtWidgets import QApplication

        from .main_window import MainWindow

        app = QApplication.instance() or QApplication(sys.argv[:1])
        with tempfile.TemporaryDirectory() as tmp:
            service = LicenseService(Store(":memory:"), SigningKey.generate())
            service.add_customer("Kiểm tra")
            window = MainWindow(service, Path(tmp))
            pages = len(window.pages)
            window.close()
            window.deleteLater()
        del app
        return f"cửa sổ chính dựng được ({pages} trang)"

    step("module", load_modules)
    step("giấy phép", sign_and_read)
    step("giao diện", build_window)
    lines.append("KẾT QUẢ: " + ("TẤT CẢ ĐẠT" if ok else "CÓ LỖI"))
    try:
        out.write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass
    return 0 if ok else 1


def run_app(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--data", help="thư mục dữ liệu (mặc định %%APPDATA%%\\TFT_License_Admin hoặc biến TFT_ADMIN_DATA)")
    parser.add_argument("--selftest", action="store_true", help="kiểm tra bản đóng gói rồi thoát (kết quả ghi vào %%TEMP%%\\TFT_License_Admin_selftest.txt)")
    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication(sys.argv[:1])
    try:
        from core.dpi import enable_dpi_awareness

        enable_dpi_awareness()
        base = paths.data_dir(args.data)
        key, source = load_or_setup_key(base)
        if key is None:
            return 0
        store = Store(paths.db_path(base))
        service = LicenseService(store, key)
        service.auto_backup(paths.backup_dir(base))
        offer_ledger_import(service, source)
        from .main_window import MainWindow

        window = MainWindow(service, base)
        window.show()
        code = app.exec()
        store.close()
        return code
    except Exception:
        QMessageBox.critical(None, f"{APP_NAME} — Lỗi", traceback.format_exc())
        return 1
