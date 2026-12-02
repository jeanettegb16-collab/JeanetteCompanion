@echo off
title Jeanette Companion
cd /d "D:\JeanetteCompanion"
call venv\Scripts\activate.bat
python -m companion.main %*
pause
