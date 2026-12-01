@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -E "%~dp0aura_monitor.py"
) else if exist "%SystemRoot%\py.exe" (
    "%SystemRoot%\py.exe" -3 -E "%~dp0aura_monitor.py"
) else if exist "%LocalAppData%\Programs\Python\Launcher\py.exe" (
    "%LocalAppData%\Programs\Python\Launcher\py.exe" -3 -E "%~dp0aura_monitor.py"
) else if exist "%LocalAppData%\Microsoft\WindowsApps\py.exe" (
    "%LocalAppData%\Microsoft\WindowsApps\py.exe" -3 -E "%~dp0aura_monitor.py"
) else (
    echo Python launcher not found. See README.md for setup.
    pause
    exit /b 1
)
if errorlevel 1 (
    pause
    exit /b 1
)
