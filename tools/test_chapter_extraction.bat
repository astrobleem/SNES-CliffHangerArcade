@echo off
setlocal
cd /d "%~dp0.."
python tools\generate_msu_data_cliff.py --chapter csno_move02 --skip-package %*
exit /b %errorlevel%
