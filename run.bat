@echo off
setlocal
set PYTHONPATH=%~dp0src
"%~dp0.venv\Scripts\pythonw.exe" -m laravel_log_analyzer %*
