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

& $venvPython -m rastergator @args
