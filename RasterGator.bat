@echo off
rem RasterGator launcher — double-click or run from a terminal.
rem Creates a local .venv on first launch, installs runtime requirements, then opens the app.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [RasterGator] Creating a local Python environment in .venv ...
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3.11 -m venv .venv 2>nul || py -3 -m venv .venv 2>nul || python -m venv .venv
  ) else (
    python -m venv .venv
  )
  if not exist ".venv\Scripts\python.exe" (
    echo [RasterGator] Could not create .venv. Install Python 3.10+ and try again.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [RasterGator] Dependency installation failed. See the messages above.
    pause
    exit /b 1
  )
)

if not exist "rastergator\_native*.pyd" (
  if exist "native\build.bat" (
    if not "%RASTERGATOR_NO_NATIVE%"=="1" (
      echo [RasterGator] Building optional C++17 native kernels with Visual Studio ^(first launch only^)...
      call "native\build.bat" > "%TEMP%\rastergator-native-build.log" 2>&1
      if errorlevel 1 echo [RasterGator] Native build skipped - using the Python fallback. Log: %TEMP%\rastergator-native-build.log
    )
  )
)

".venv\Scripts\python.exe" -m rastergator %*
if errorlevel 1 pause
endlocal
