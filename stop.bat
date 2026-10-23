@echo off
rem ============================================================
rem  stop.bat  … アプリ（サーバー）を停止します
rem  記録した PID とアプリの配置場所を確認してから停止します。
rem  ほかの Python アプリは停止しません。
rem ============================================================
setlocal EnableExtensions
cd /d "%~dp0"
title コイル包装仕様表示 - 停止
call "%~dp0app_core\find_python.bat"
if errorlevel 1 goto nopython
"%PY%" %PYARG% "%~dp0process_manager.py" stop %*
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%

:nopython
echo [NG] Python が見つかりません。config\launcher.ini を確認してください。
pause
exit /b 1
