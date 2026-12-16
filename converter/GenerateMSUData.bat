@echo off
setlocal
cd /d "%~dp0.."
python -c "import tkinter, PIL, numpy" >nul 2>&1
if not errorlevel 1 (
    python converter\gui.py %*
    if errorlevel 1 goto fail
    exit /b 0
)
where uv >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.10 or newer with Tk, then run python -m pip install -r requirements.txt
    goto fail
)
uv run --with Pillow --with numpy python converter/gui.py %*
if not errorlevel 1 exit /b 0
:fail
pause
exit /b 1
