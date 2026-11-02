@echo off
rem ============================================================
rem  stop.bat  … アプリ（サーバー）を停止します
rem  記録した PID とアプリの配置場所を確認してから停止します。
rem  ほかの Python アプリは停止しません。
rem
rem  ほかのプログラム（業務ツールのランチャーなど）から呼ぶときは
rem    "<このフォルダー>\stop.bat" /nopause
rem  のように、パス全体を "" で囲み /nopause を付けてください（最後の pause で止まりません）。
rem  終了コード: 0=停止した／起動していなかった  1=設定・Python の問題
rem              2=停止できなかった  3=処理中のため停止しなかった（--force で中断して停止）
rem ============================================================
setlocal EnableExtensions
set "HERE=%~dp0"
cd /d "%HERE%"
title コイル包装仕様表示 - 停止
set "NOPAUSE=%STOP_NOPAUSE%"
set "ARGS="
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="/nopause" (set "NOPAUSE=1") else if /i "%~1"=="--no-pause" (set "NOPAUSE=1") else set "ARGS=%ARGS% %1"
shift
goto parse
:parsed
call "%HERE%app_core\find_python.bat"
if errorlevel 1 goto nopython
"%PY%" %PYARG% "%HERE%process_manager.py" stop %ARGS%
set "RC=%ERRORLEVEL%"
if not defined NOPAUSE pause
exit /b %RC%

:nopython
echo [NG] Python が見つかりません。config\launcher.ini を確認してください。
if not defined NOPAUSE pause
exit /b 1
