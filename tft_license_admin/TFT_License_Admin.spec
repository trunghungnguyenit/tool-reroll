# PyInstaller spec cho công cụ Admin — chạy: build_admin.bat (hoặc pyinstaller tft_license_admin\TFT_License_Admin.spec từ thư mục gốc repo)
# Exe KHÔNG chứa khóa riêng: khóa nằm ở %APPDATA%\TFT_License_Admin\private.key (hoặc thư mục đặt bằng --data / TFT_ADMIN_DATA).

from pathlib import Path

block_cipher = None
root = Path(SPECPATH).parent  # thư mục gốc repo (spec nằm trong tft_license_admin/)

a = Analysis(
    [str(root / "tft_license_admin" / "run_admin.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "tft_license_admin",
        "tft_license_admin.app",
        "tft_license_admin.dialogs",
        "tft_license_admin.keystore",
        "tft_license_admin.main_window",
        "tft_license_admin.pages",
        "tft_license_admin.paths",
        "tft_license_admin.service",
        "tft_license_admin.store",
        "tft_license_admin.style",
        "core",
        "core.build_info",
        "core.dpi",
        "core.license",
        "ui",
        "ui.theme",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "sqlite3",
        "_cffi_backend",  # PyNaCl nạp libsodium qua cffi
        "nacl",
        "nacl.signing",
        "nacl.exceptions",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Admin chỉ cần QtCore/QtGui/QtWidgets; loại phần còn lại của Qt và các thư viện chụp màn hình/OCR của app khách.
    excludes=[
        "tkinter", "_tkinter",
        "cv2", "numpy", "mss", "dxcam", "keyboard", "winocr", "winrt", "requests", "comtypes", "PIL",
        "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets", "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
        "PySide6.QtDBus", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtConcurrent", "PySide6.QtXml",
        "PySide6.QtPrintSupport", "PySide6.QtHelp", "PySide6.QtDesigner", "PySide6.QtUiTools", "PySide6.QtWebEngineCore",
        "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtBluetooth", "PySide6.QtCharts",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="TFT_License_Admin",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX hay bị antivirus báo nhầm
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
