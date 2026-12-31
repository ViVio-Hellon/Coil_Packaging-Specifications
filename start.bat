@echo off
rem  --- keep this file in CP932 (Shift-JIS) with CRLF line endings ---
chcp 932 >nul 2>&1
rem  コイル包装仕様表示  診断起動(起動しないときの原因調査用)。通常の起動は Start.vbs
rem      start.bat            設定と DB の読込を確かめてから、ブラウザ版を起動
rem      start.bat --check    確かめるだけで終わる
setlocal
pushd "%~dp0" || (echo [エラー] フォルダに移動できません: %~dp0 & pause & exit /b 1)
title コイル包装仕様表示 - 診断起動 (この窓は閉じないでください)
set "EXE="
if exist "コイル包装仕様表示.exe" set "EXE=コイル包装仕様表示.exe"
if not defined EXE if exist "CoilPackagingSpec.exe" set "EXE=CoilPackagingSpec.exe"
if not defined EXE (
    echo [エラー] コイル包装仕様表示.exe が見つかりません。start.bat と同じフォルダに置いてください。
    pause
    exit /b 1
)
"%EXE%" --browser --diagnose %*
echo.
echo 終了コード %errorlevel%
pause
popd
