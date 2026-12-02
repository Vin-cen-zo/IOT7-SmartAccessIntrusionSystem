@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "VENV_PY=%SCRIPT_DIR%.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [SETUP] Virtual environment .venv belum ditemukan. Membuat .venv...
    where uv >nul 2>&1
    if %errorlevel%==0 (
        uv venv --python 3.12 "%SCRIPT_DIR%.venv"
        uv pip install --python "%VENV_PY%" -r "%SCRIPT_DIR%requirements.txt"
    ) else (
        python -m venv "%SCRIPT_DIR%.venv"
        "%VENV_PY%" -m pip install -r "%SCRIPT_DIR%requirements.txt"
    )
)

pushd "%SCRIPT_DIR%"
set "CMD=%~1"
if "%CMD%"=="" (
    "%VENV_PY%" launcher.py
) else if /I "%CMD%"=="menu" (
    "%VENV_PY%" launcher.py %2 %3 %4 %5 %6 %7 %8 %9
) else if /I "%CMD%"=="run" (
    "%VENV_PY%" main.py %2 %3 %4 %5 %6 %7 %8 %9
) else if /I "%CMD%"=="dry-run" (
    "%VENV_PY%" main.py --dry-run %2 %3 %4 %5 %6 %7 %8 %9
) else if /I "%CMD%"=="headless" (
    "%VENV_PY%" main.py --no-gui %2 %3 %4 %5 %6 %7 %8 %9
) else if /I "%CMD%"=="enroll" (
    "%VENV_PY%" enroll.py %2 %3 %4 %5 %6 %7 %8 %9
) else if /I "%CMD%"=="download" (
    "%VENV_PY%" download_models.py %2 %3 %4 %5 %6 %7 %8 %9
) else if /I "%CMD%"=="test" (
    "%VENV_PY%" -m unittest test_vision_node.py -v
) else (
    echo Penggunaan: vision.bat [menu^|run^|dry-run^|headless^|enroll^|download^|test] [argumen]
    popd
    exit /b 1
)
set "EXIT_CODE=%errorlevel%"
popd
exit /b %EXIT_CODE%
