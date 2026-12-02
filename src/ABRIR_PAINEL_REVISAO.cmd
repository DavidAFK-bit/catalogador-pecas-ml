@echo off
chcp 65001 >nul
cd /d "%~dp0"
python triagem_revisao.py
if not errorlevel 1 start "" "%~dp0..\revisao_pendencias\ABRIR_PAINEL_REVISAO.html"
pause
