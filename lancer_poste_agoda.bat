@echo off
REM Lance le poste Agoda : ton PC fait le travail sur Agoda pour le serveur.
cd /d "%~dp0"
title Poste Agoda - Cherry Blossom
if exist venv\Scripts\python.exe (
  venv\Scripts\python.exe poste_agoda.py
) else (
  python poste_agoda.py
)
pause
