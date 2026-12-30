@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || goto directory_error
set "URL=http://127.0.0.1:8765"
if /I "%~1"=="--check" goto setup
netstat -ano -p tcp | findstr /R /C:":8765  *[^ ]*  *LISTENING " >nul
if not errorlevel 1 goto running

:setup
for %%P in (".venv\Scripts\python.exe" "venv\Scripts\python.exe") do (
    if exist "%%~P" (
        "%%~P" -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
        if not errorlevel 1 (
            set "PYTHON_EXE=%%~P"
            goto launch
        )
    )
)
for /f "delims=" %%P in ('where python.exe 2^>nul ^| findstr /I /V WindowsApps') do (
    "%%P" -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
    if not errorlevel 1 (
        set "PYTHON_EXE=%%P"
        goto launch
    )
)
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable) if sys.version_info >= (3,10) else None" 2^>nul') do (
    set "PYTHON_EXE=%%P"
    goto launch
)
echo [ERROR] Python 3.10+ not found. Install Python or create a working .venv.
goto failed

:running
echo [Flow Harvester] Port 8765 is already listening. Opening %URL%
start "" "%URL%" || goto failed
exit /b 0

:launch
if not exist ".venv\Scripts\python.exe" (
    echo [Setup] Creating Python virtual environment...
    "%PYTHON_EXE%" -m venv .venv || goto failed
)
call ".venv\Scripts\activate.bat" || goto failed
set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
"%PYTHON_EXE%" -c "from pip._vendor.packaging.requirements import Requirement; from importlib.metadata import version; from pathlib import Path; import sys; sys.exit(not all(version(r.name) in r.specifier for r in map(Requirement,Path('requirements.txt').read_text().splitlines())))" >nul 2>&1
if errorlevel 1 (
    echo [Setup] Installing required Python packages...
    if defined PIP_INDEX_URL (
        "%PYTHON_EXE%" -m pip install -r requirements.txt || goto failed
    ) else (
        "%PYTHON_EXE%" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt || "%PYTHON_EXE%" -m pip install -r requirements.txt || goto failed
    )
)
where ffmpeg.exe >nul 2>&1 || echo [WARNING] FFmpeg missing from PATH. Install FFmpeg and add its bin directory to PATH or set the executable in Settings before transcoding.
if /I "%~1"=="--check" exit /b 0
echo [Flow Harvester] Starting %URL% with "%PYTHON_EXE%"
start "" /b "%PYTHON_EXE%" -c "import os,time; time.sleep(2); os.startfile('%URL%')"
"%PYTHON_EXE%" app.py --host 127.0.0.1 --port 8765 --no-browser
set "RESULT=%ERRORLEVEL%"
echo [Flow Harvester] Server stopped with exit code %RESULT%.
if not "%RESULT%"=="0" echo [ERROR] Check the messages above. For missing dependencies run "%PYTHON_EXE%" -m pip install -r requirements.txt
pause
exit /b %RESULT%

:directory_error
echo [ERROR] Cannot access the Flow Harvester directory.
:failed
pause
exit /b 1
