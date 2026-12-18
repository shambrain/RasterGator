#requires -Version 5.1
<#
.SYNOPSIS
  Build the RasterGator native C++17 kernels with Visual Studio (MSVC + CMake).
.DESCRIPTION
  Configures and builds native/ with the Visual Studio generator, producing
  rastergator\_native*.pyd. Safe to re-run after editing the C++ source.
.EXAMPLE
  .\native\build.ps1
  .\native\build.ps1 -Config Debug
#>
param(
  [string]$Config = "Release",
  [string]$Python = "",
  [switch]$Clean
)
$ErrorActionPreference = "Stop"
$nativeDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent $nativeDir
$buildDir = Join-Path $nativeDir "build"

if (-not $Python) {
  $candidate = Join-Path $repoRoot ".venv\Scripts\python.exe"
  if (Test-Path $candidate) { $Python = $candidate } else { $Python = "python" }
}
if (-not (Test-Path $Python)) {
  $resolved = Get-Command $Python -ErrorAction SilentlyContinue
  if ($resolved -and $resolved.Source) { $Python = $resolved.Source }
}

function Find-CMake {
  # Prefer the newest Visual Studio with C++ tools (and its bundled CMake).
  $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
  if (Test-Path $vswhere) {
    $found = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -find "Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe" 2>$null | Select-Object -First 1
    if ($found -and (Test-Path $found)) { return $found }
    $found = & $vswhere -latest -products * -sort -property installationPath 2>$null | Select-Object -First 1
    if ($found) {
      $hit = Get-ChildItem (Join-Path $found "Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe") -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($hit) { return $hit.FullName }
    }
  }
  $cmd = Get-Command cmake -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  return $null
}

$cmake = Find-CMake
if (-not $cmake) {
  throw "CMake was not found. Install Visual Studio (Desktop development with C++) or CMake and try again."
}
Write-Host "[native] CMake: $cmake"

$pybindDir = (& $Python -m pybind11 --cmakedir).Trim()
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $pybindDir)) {
  Write-Host "[native] Installing pybind11 into the local environment..."
  & $Python -m pip install "pybind11>=2.12" | Out-Null
  $pybindDir = (& $Python -m pybind11 --cmakedir).Trim()
}
$pyVersion = (& $Python -c "import sys; print(sys.version.split()[0])").Trim()
Write-Host "[native] Python: $Python ($pyVersion)"

if ($Clean -and (Test-Path $buildDir)) { Remove-Item -Recurse -Force $buildDir }

$generators = (& $cmake --help) -join "`n"
$generator = $null
foreach ($candidate in @("Visual Studio 18 2026", "Visual Studio 17 2022", "Visual Studio 16 2019")) {
  if ($generators.Contains($candidate)) { $generator = $candidate; break }
}
if (-not $generator) {
  throw "No Visual Studio CMake generator was found. Install the 'Desktop development with C++' workload."
}
Write-Host "[native] Generator: $generator (x64, $Config)"

$configureArgs = @(
  "-S", $nativeDir, "-B", $buildDir, "-G", $generator, "-A", "x64",
  "-Dpybind11_DIR=$pybindDir", "-DPython_EXECUTABLE=$Python", "-DCMAKE_BUILD_TYPE=$Config"
)
& $cmake @configureArgs
if ($LASTEXITCODE -ne 0) { throw "CMake configure failed." }

& $cmake --build $buildDir --config $Config --parallel
if ($LASTEXITCODE -ne 0) { throw "Native build failed." }

$pkgDir = Join-Path $repoRoot "rastergator"
$built = Get-ChildItem $pkgDir -Filter "_native*.pyd" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $built) { throw "Build finished but no _native*.pyd was produced in rastergator/." }
Write-Host "[native] Built $($built.Name) ($([math]::Round($built.Length / 1KB)) KB) -> $pkgDir"
$solution = Get-ChildItem $buildDir -Filter "RasterGatorNative.sln*" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($solution) {
  Write-Host "[native] Visual Studio solution: $($solution.FullName)"
} else {
  Write-Host "[native] CMake build directory: $buildDir"
}
