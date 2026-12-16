@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title Jiyuu - Cloudflare Tunnel
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 tools\run_tunnel.py
) else (
    python -X utf8 tools\run_tunnel.py
)
if errorlevel 1 pause
