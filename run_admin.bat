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

"%PYTHON%" -m tft_license_admin %*
