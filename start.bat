@echo off
rem ============================================================
rem  start.bat  … 診断起動（起動しないときの原因調査用）
rem  通常の起動は Start.vbs を使います。
rem  このウィンドウにログが表示され、閉じるとサーバーも停止します。
rem ============================================================
setlocal EnableExtensions
cd /d "%~dp0"
title コイル包装仕様表示 - 診断起動
echo ============================================================
echo  診断起動（原因調査用）  ※通常の起動は Start.vbs
echo ============================================================
call "%~dp0app_core\find_python.bat"
if errorlevel 1 goto nopython
echo Python: %PY% %PYARG%
echo.
"%PY%" %PYARG% "%~dp0start_app.py" --diagnose
set "RC=%ERRORLEVEL%"
echo.
echo 終了コード: %RC%
pause
exit /b %RC%

:nopython
echo.
echo [NG] Python が見つかりません。
echo      config\launcher.ini に python=C:\...\python.exe を指定してください。
echo      （config\launcher.ini.sample を参照）
pause
exit /b 1
