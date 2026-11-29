@echo off
rem Abre a interface do Edito Drone no navegador. Feche esta janela para encerrar.
cd /d "%~dp0"
title Edito Drone
".venv\Scripts\python.exe" app.py
if errorlevel 1 pause
