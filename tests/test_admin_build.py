"""Đóng gói công cụ Admin: mọi module phải khai báo trong spec, exe không chứa khóa riêng, dữ liệu nằm ngoài repo, file bí mật không vào git."""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

from tft_license_admin import paths

ROOT = Path(__file__).resolve().parent.parent
# Chỉ định rõ cả ba luồng chuẩn: nếu để mặc định, subprocess thừa kế tay cầm của console, và tay cầm đó có thể không hợp lệ (WinError 6) khi chạy từ build.bat.
QUIET = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
PKG = ROOT / "tft_license_admin"
SPEC = PKG / "TFT_License_Admin.spec"


def _spec_keyword(name: str) -> set[str]:
    tree = ast.parse(SPEC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == name:
            return {e.value for e in node.value.elts if isinstance(e, ast.Constant)}
    raise AssertionError(f"không thấy {name} trong spec")


def test_every_admin_module_is_in_spec_hiddenimports():
    modules = {f"tft_license_admin.{p.stem}" for p in PKG.glob("*.py") if p.stem not in ("__init__", "__main__", "run_admin", "keygen")}
    missing = (modules | {"tft_license_admin"}) - _spec_keyword("hiddenimports")
    assert not missing, f"module chưa có trong hiddenimports của spec Admin: {sorted(missing)}"


def test_spec_bundles_what_the_admin_imports_from_the_client_code():
    assert {"core.license", "core.build_info", "core.dpi", "ui.theme", "nacl.signing", "_cffi_backend", "sqlite3"} <= _spec_keyword("hiddenimports")


def test_spec_excludes_capture_and_ocr_libraries_and_unused_qt():
    excludes = _spec_keyword("excludes")
    assert {"cv2", "numpy", "mss", "dxcam", "keyboard", "winocr", "tkinter", "PySide6.QtNetwork"} <= excludes
    assert not excludes & {"PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"}


def test_spec_name_entry_and_no_secrets():
    text = SPEC.read_text(encoding="utf-8")
    assert 'name="TFT_License_Admin"' in text and "run_admin.py" in text and "console=False" in text
    assert "private.key" not in text.replace("private.key (", "").replace("\\private.key", "").split("hiddenimports")[1]  # không đóng file khóa vào exe
    assert "datas=[]" in text


def test_build_script_tests_first_then_builds_into_dist_admin():
    bat = (ROOT / "build_admin.bat").read_text(encoding="utf-8")
    assert bat.index("-m pytest") < bat.index("-m PyInstaller")
    assert "TFT_License_Admin.spec" in bat and r"dist\admin" in bat and "--noconfirm" in bat


def test_run_script_exists():
    assert "tft_license_admin" in (ROOT / "run_admin.bat").read_text(encoding="utf-8")


def test_package_source_contains_no_key_material():
    """Mã nguồn công cụ có thể nằm trong git: không được chứa khóa riêng thật (chuỗi base64 32 byte được gán vào biến)."""
    import re

    for path in PKG.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"""['"][A-Za-z0-9+/]{43}=['"]""", text), f"{path.name} có chuỗi giống khóa base64"


def test_data_dir_is_outside_the_repo_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.DATA_ENV, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    base = paths.data_dir()
    assert base == tmp_path / "roaming" / "TFT_License_Admin"
    assert ROOT not in base.parents


def test_data_dir_override_order(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.DATA_ENV, str(tmp_path / "env"))
    assert paths.data_dir() == tmp_path / "env"
    assert paths.data_dir(tmp_path / "arg") == tmp_path / "arg"


def test_legacy_candidates_find_only_existing_unique_keys(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "private.key").write_text("x", encoding="ascii")
    found = paths.legacy_key_candidates(extra=[a, a, b])
    assert found.count(a / "private.key") == 1 and b / "private.key" not in found


def test_secret_files_next_to_the_tool_are_ignored_by_git():
    """Thư mục công cụ nay được theo dõi bởi git, nhưng khóa riêng, sổ cấp Key, cơ sở dữ liệu và README cũ (có Key thật) không được commit."""
    if shutil.which("git") is None:
        pytest.skip("không có git")
    probes = ["tft_license_admin/private.key", "tft_license_admin/issued.csv", "tft_license_admin/admin.db", "tft_license_admin/README.txt",
              "tft_license_admin/backups/admin-20260101-000000.db"]
    for probe in probes:
        r = subprocess.run(["git", "check-ignore", "-q", probe], cwd=ROOT, **QUIET)
        assert r.returncode == 0, f"{probe} chưa bị .gitignore chặn"
    for source in ("tft_license_admin/service.py", "tft_license_admin/TFT_License_Admin.spec"):
        assert subprocess.run(["git", "check-ignore", "-q", source], cwd=ROOT, **QUIET).returncode == 1, f"{source} không được bị chặn"


class TestKeygenCli:
    """Dòng lệnh keygen dùng chung dữ liệu với giao diện (không nằm trong exe)."""

    @pytest.fixture
    def data(self, tmp_path, monkeypatch):
        from core import license as lic
        from tft_license_admin import keystore

        key = keystore.generate(paths.key_path(tmp_path))
        monkeypatch.setattr(lic, "PUBLIC_KEY_B64", keystore.public_b64(key))  # khóa vừa tạo đóng vai khóa của app
        return tmp_path

    def test_issue_then_list(self, data, capsys):
        from core import license as lic
        from tft_license_admin import keygen

        code = lic.format_machine_code(bytes(range(16)))
        assert keygen.main(["--data", str(data), "issue", code, "--customer", "Huy", "--days", "60", "--hours", "72", "--price", "99000", "--paid"]) == 0
        out = capsys.readouterr().out
        assert "60 ngày" in out and "Huy" in out
        assert keygen.main(["--data", str(data), "issue", code, "--customer", "huy", "--days", "30"]) == 0  # cùng khách, cùng máy: dùng lại
        capsys.readouterr()
        assert keygen.main(["--data", str(data), "list"]) == 0
        listing = capsys.readouterr().out
        assert listing.count("Huy") == 2 and code in listing

    def test_error_is_reported_without_traceback(self, data, capsys):
        from tft_license_admin import keygen

        assert keygen.main(["--data", str(data), "issue", "sai", "--customer", "Huy"]) == 1
        assert "Mã máy không đúng" in capsys.readouterr().err

    def test_key_that_does_not_match_the_app_is_refused(self, data, monkeypatch, capsys):
        """Khóa riêng khác khóa công khai trong app thì Key cấp ra bị app báo 'sai chữ ký': dòng lệnh phải từ chối ngay."""
        from core import license as lic
        from tft_license_admin import keygen

        monkeypatch.setattr(lic, "PUBLIC_KEY_B64", "A" * 43 + "=")
        code = lic.format_machine_code(bytes(range(16)))
        with pytest.raises(SystemExit) as e:
            keygen.main(["--data", str(data), "issue", code, "--customer", "Huy"])
        message = str(e.value)
        assert "KHÔNG khớp" in message and chr(13) not in message and ".\\run_admin.bat" in message

    def test_missing_key_points_to_the_admin_tool(self, tmp_path):
        from tft_license_admin import keygen

        with pytest.raises(SystemExit) as e:
            keygen.main(["--data", str(tmp_path), "list"])
        assert "Mở công cụ Admin" in str(e.value)


def test_build_script_runs_the_exe_selftest_before_declaring_success():
    bat = (ROOT / "build_admin.bat").read_text(encoding="utf-8")
    assert bat.index("-m PyInstaller") < bat.index("--selftest") < bat.index("Xong!")
