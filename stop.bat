@echo off
rem  --- keep this file in CP932 (Shift-JIS) with CRLF line endings ---
chcp 932 >nul 2>&1
rem  コイル包装仕様表示  止める(人が使う入口)。処理中・未保存なら止めずに理由を出す。強制は stop.bat --force
rem  0 = 止めた・動いていない / 3 = 処理中・未保存 / 1 = 失敗。前の版の /nopause は付いていてもかまわない(もう止まって待たない)
setlocal
set "EXE=%~dp0コイル包装仕様表示.exe"
if not exist "%EXE%" set "EXE=%~dp0CoilPackagingSpec.exe"
if not exist "%EXE%" (
    echo コイル包装仕様表示.exe が見つかりません: %~dp0
    exit /b 1
)
start "" /b /wait "%EXE%" --stop %*
exit /b %errorlevel%
