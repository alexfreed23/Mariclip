@echo off
REM Build MariClip.exe. One click: creates venv, installs deps, runs PyInstaller.
setlocal
chcp 65001 > nul
cd /d "%~dp0"

echo === MariClip build ===
where python > nul 2>&1 || (echo [ERROR] Python not on PATH & pause & exit /b 1)

if not exist .venv-build (
    echo Creating build venv...
    python -m venv .venv-build || (pause & exit /b 1)
)
call .venv-build\Scripts\activate.bat

python -m pip install --upgrade pip > nul
pip install -r requirements.txt pyinstaller>=6.0 || (pause & exit /b 1)

if exist build rmdir /s /q build
if exist dist  rmdir /s /q dist

pyinstaller mariclip.spec --noconfirm --clean || (pause & exit /b 1)

echo.
echo === DONE ===
if exist dist\MariClip.exe for %%A in (dist\MariClip.exe) do echo Size: %%~zA bytes
start "" "%CD%\dist"
endlocal
pause
