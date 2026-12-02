@echo off
chcp 65001 >nul
python -X utf8 "%~dp0..\scripts\invoice_kit.py" interactive-append %*
echo.
pause
