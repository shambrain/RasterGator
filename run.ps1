# RasterGator launcher for Windows PowerShell:  .\run.ps1  (optional args: --port 8800 --no-browser)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "[RasterGator] Creating a local Python environment in .venv ..."
    $created = $false
    foreach ($py in @("py -3.11", "py -3", "python")) {
        $parts = $py.Split(" ")
        $exe = $parts[0]
        $pre = @()
        if ($parts.Length -gt 1) { $pre = $parts[1..($parts.Length - 1)] }
        if (Get-Command $exe -ErrorAction SilentlyContinue) {
            & $exe @pre -m venv .venv
            if ($LASTEXITCODE -eq 0) { $created = $true; break }
        }
    }
    if (-not $created) { throw "Could not create .venv. Install Python 3.10+ and try again." }
    & $venvPython -m pip install --upgrade pip
    & $venvPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
}

# Best-effort first-run build of the optional C++17 kernels using Visual Studio (MSVC + CMake).
# Set RASTERGATOR_NO_NATIVE=1 to skip; the app falls back to Python/NumPy automatically.
$nativePyd = Get-ChildItem (Join-Path $PSScriptRoot "rastergator") -Filter "_native*.pyd" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $nativePyd -and $env:RASTERGATOR_NO_NATIVE -ne "1" -and (Test-Path (Join-Path $PSScriptRoot "native\build.ps1"))) {
    Write-Host "[RasterGator] Building optional C++17 native kernels with Visual Studio (first launch only) ..."
    $buildLog = Join-Path $env:TEMP "rastergator-native-build.log"
    try {
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "native\build.ps1") *> $buildLog
        if ($LASTEXITCODE -eq 0) {
            Write-Host "[RasterGator] Native C++17 core ready."
        } else {
            Write-Host "[RasterGator] Native build skipped - using the Python fallback. Log: $buildLog"
        }
    } catch {
        Write-Host "[RasterGator] Native build skipped - using the Python fallback. Log: $buildLog"
    }
}

& $venvPython -m rastergator @args