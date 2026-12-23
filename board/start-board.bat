@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -Command "if(Get-NetTCPConnection -LocalPort 8088 -State Listen -ErrorAction SilentlyContinue){exit 0}else{exit 1}" >nul 2>nul
if not errorlevel 1 goto RUNNING
where py >nul 2>nul
if errorlevel 1 goto TRYPYTHON
set "PY=py -3"
goto GETPYW
:TRYPYTHON
where pythonw >nul 2>nul
if errorlevel 1 goto NOPY
set "PY=python"
set "PYW=pythonw"
goto HAVE
:GETPYW
for /f "delims=" %%P in ('%PY% -c "import sys;print(sys.executable)"') do set "PYEXE=%%P"
set "PYW=%PYEXE:python.exe=pythonw.exe%"
if not exist "%PYW%" set "PYW=%PYEXE%"
:HAVE
%PY% -c "import psutil, PIL" >nul 2>nul
if errorlevel 1 goto INSTALL
goto RUN
:INSTALL
echo 第一次运行，正在安装 psutil 和 Pillow，请稍等……
%PY% -m pip install --quiet psutil pillow
:RUN
start "" "%PYW%" "board.py"
ping -n 4 127.0.0.1 >nul
echo 看板已经启动了：
echo   电脑预览  http://127.0.0.1:8088/board
echo   Kindle    http://电脑局域网IP:8088/p1
ping -n 7 127.0.0.1 >nul
exit /b 0
:RUNNING
echo 看板已经在运行了，不用再启动：
echo   电脑预览  http://127.0.0.1:8088/board
ping -n 7 127.0.0.1 >nul
exit /b 0
:NOPY
echo 没找到 Python，请先安装 Python 3.10 以上，安装时勾选 Add Python to PATH。
pause
exit /b 1