@echo off
cd /d "%~dp0"

set "PYTHON="
if exist "%LOCALAPPDATA%\Python\bin\python.exe" (
    set "PYTHON=%LOCALAPPDATA%\Python\bin\python.exe"
)
if not defined PYTHON (
    where python >nul 2>&1
    if not errorlevel 1 (
        for /f "delims=" %%i in ('where python ^| findstr /i /v "WindowsApps"') do (
            if not defined PYTHON set "PYTHON=%%i"
        )
    )
)
if not defined PYTHON (
    echo Khong tim thay Python.
    pause
    exit /b 1
)

echo Dang cai thu vien build (PyInstaller da ghim phien ban)...
"%PYTHON%" -m pip install -r requirements-build.txt -q
if errorlevel 1 (
    echo Cai thu vien that bai.
    pause
    exit /b 1
)

echo Dang chay test truoc khi dong goi...
"%PYTHON%" -m pytest -q -p no:cacheprovider
if errorlevel 1 (
    echo Test that bai - KHONG dong goi de tranh tao exe loi.
    pause
    exit /b 1
)

echo Dang dong goi TFT License Admin...
"%PYTHON%" -m PyInstaller --noconfirm --clean --distpath dist\admin --workpath build\admin tft_license_admin\TFT_License_Admin.spec
if errorlevel 1 (
    echo Build that bai.
    pause
    exit /b 1
)

echo Dang kiem tra exe vua tao (--selftest)...
if exist "%TEMP%\TFT_License_Admin_selftest.txt" del "%TEMP%\TFT_License_Admin_selftest.txt"
start /wait "" "dist\admin\TFT_License_Admin.exe" --selftest
set "SELFTEST_CODE=%errorlevel%"
if exist "%TEMP%\TFT_License_Admin_selftest.txt" type "%TEMP%\TFT_License_Admin_selftest.txt"
if not "%SELFTEST_CODE%"=="0" (
    echo.
    echo Exe vua tao tu kiem tra LOI - xem ket qua o tren.
    pause
    exit /b 1
)

echo.
echo Xong! File exe: dist\admin\TFT_License_Admin.exe
echo Cong cu nay CHI danh cho nguoi ban. Khoa rieng va so khach hang nam o %%APPDATA%%\TFT_License_Admin (khong nam trong exe).
echo Lan dau mo, cong cu se tim khoa cu (private.key) de sao chep vao thu muc du lieu.
pause
