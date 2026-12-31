@echo off
chcp 65001 >nul
title Crab Brawl Server
cd /d "%~dp0"
if exist "python\python.exe" goto local
py -3 --version >nul 2>nul
if not errorlevel 1 goto pylaunch
python --version >nul 2>nul
if not errorlevel 1 goto pyplain
echo.
echo  파이썬이 없어서 공식 사이트(python.org)에서 작은 파이썬을 받아야 해요. (약 11MB)
echo  이 폴더 안에만 풀리고, 컴퓨터에 따로 설치되지 않아요.
echo  받으려면 아무 키나 누르고, 그만두려면 창을 닫으세요.
pause >nul
curl -L -f -o python.zip https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip
if errorlevel 1 goto fail
mkdir python
tar -xf python.zip -C python
if errorlevel 1 goto fail
del python.zip
:local
"python\python.exe" crab_server.py
goto end
:pylaunch
py -3 crab_server.py
goto end
:pyplain
python crab_server.py
goto end
:fail
echo.
echo  파이썬을 받지 못했어요. python.org 에서 파이썬을 설치한 뒤 다시 켜 주세요.
:end
pause
