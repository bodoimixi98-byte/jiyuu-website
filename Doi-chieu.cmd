@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title Jiyu - Doi chieu tien da nhan
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 tools\doi_chieu.py
) else (
    python -X utf8 tools\doi_chieu.py
)
pause
