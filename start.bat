@echo off
chcp 65001 >nul
cd /d "%~dp0backend"
echo Starting Lark Assistant at http://127.0.0.1:8787 ...
python -m uvicorn app.main:app --host 127.0.0.1 --port 8787
pause
