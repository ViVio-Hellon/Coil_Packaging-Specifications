@echo off
rem ------------------------------------------------------------
rem  find_python.bat … start.bat / stop.bat 共通の Python 検索
rem  結果: PY（実行ファイル） PYARG（引数）  見つからなければ errorlevel 1
rem  コンソールに結果を表示するため python.exe（pythonw ではない）を使う
rem ------------------------------------------------------------
set "PY="
set "PYARG="
set "INI=%~dp0..\config\launcher.ini"
if not exist "%INI%" goto try_launcher
for /f "usebackq eol=; tokens=1,* delims==" %%A in ("%INI%") do if /i "%%A"=="python" set "PY=%%B"
if not defined PY goto try_launcher
call set "PY=%PY%"
set "PY=%PY:pythonw.exe=python.exe%"
if exist "%PY%" exit /b 0
echo launcher.ini の python が見つかりません: %PY%
set "PY="

:try_launcher
where py >nul 2>nul
if errorlevel 1 goto try_python
set "PY=py"
set "PYARG=-3"
exit /b 0

:try_python
for /f "delims=" %%P in ('where python 2^>nul ^| findstr /v /i "\\WindowsApps\\"') do if not defined PY set "PY=%%P"
if defined PY exit /b 0
exit /b 1
