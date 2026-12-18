@echo off
rem Build the RasterGator C++17 native kernels using Visual Studio (MSVC + CMake).
setlocal
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1" %*
if errorlevel 1 (
  echo [native] Build failed. See messages above.
  exit /b 1
)
endlocal
