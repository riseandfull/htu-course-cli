@echo off
setlocal EnableExtensions DisableDelayedExpansion
for /f "tokens=2 delims=:" %%C in ('chcp') do set "HTU_OLD_CP=%%C"
chcp 65001 >nul
set "HTU_ROOT=%~dp0"
if not exist "%HTU_ROOT%htu_cli\web.py" goto missing
pushd "%HTU_ROOT%" || goto missing
python.exe -B -X utf8 -c "import sys,cryptography,PIL.Image,json5;sys.exit(sys.version_info < (3,11))" 2>nul
if errorlevel 1 goto requirements
python.exe -B -X utf8 -m htu_cli.web
set "HTU_RC=%ERRORLEVEL%"
popd
goto finish

:requirements
popd
echo 请检查 Python 3.11 或更高版本，以及 Pillow、cryptography 和 json5 是否可用。
set "HTU_RC=1"
goto finish

:missing
echo 未找到本地网页服务，请双击项目目录中的启动脚本。
set "HTU_RC=1"

:finish
if not "%HTU_RC%"=="0" pause
if defined HTU_OLD_CP chcp %HTU_OLD_CP% >nul
exit /b %HTU_RC%
