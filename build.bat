@echo off
REM Збірка MariClip: exe + інсталятор (див. packaging\build.py)
chcp 65001 > nul
cd /d "%~dp0"
py -3.13 packaging\build.py %*
if errorlevel 1 (echo. & echo ЗБІРКА НЕ ВДАЛАСЯ) else (echo. & echo ГОТОВО)
pause
