@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title Jiyuu - Cloudflare Tunnel
python -X utf8 tools\run_tunnel.py
if errorlevel 1 pause
