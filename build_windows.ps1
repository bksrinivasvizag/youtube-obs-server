# Builds YouTube OBS Server for Windows.
#   dist\YouTubeOBSServer\                      the app (portable folder)
#   dist\YouTubeOBSServer-Setup-<version>.exe   the installer (needs Inno Setup 6)
#
# Usage (PowerShell in this folder):   .\build_windows.ps1
#          reuse the last app build:   .\build_windows.ps1 -SkipBuild
# If scripts are blocked, run once:    Set-ExecutionPolicy -Scope Process Bypass
param([switch]$SkipBuild)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$AppExe = Join-Path $PSScriptRoot "dist\YouTubeOBSServer\YouTubeOBSServer.exe"

if (-not $SkipBuild) {
    # Find Python 3.10+ (the "py" launcher first, because "python" can be a Microsoft Store shortcut).
    if ($env:PYTHON) { $PyExe = $env:PYTHON; $PyArgs = @() }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { $PyExe = "py"; $PyArgs = @("-3") }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $PyExe = "python"; $PyArgs = @() }
    else { throw "Python 3.10 or newer is needed. Install it from https://www.python.org/downloads/windows/ and run this script again." }

    $Venv = Join-Path $PSScriptRoot ".venv"
    $VenvPython = Join-Path $Venv "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPython)) {
        Write-Host "Creating the build environment (.venv)..."
        & $PyExe @PyArgs -m venv $Venv
        if ($LASTEXITCODE -ne 0) { throw "Could not create the build environment." }
    }
    & $VenvPython -m pip install --upgrade pip --quiet
    & $VenvPython -m pip install -r requirements-build.txt --quiet
    if ($LASTEXITCODE -ne 0) { throw "Could not install the build tools (PyInstaller)." }

    Write-Host "Building the app..."
    & $VenvPython -m PyInstaller --noconfirm --clean --windowed --onedir --name YouTubeOBSServer `
        --icon assets\app.ico --add-data "assets;assets" --version-file installer\version_info.txt app.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
}

if (-not (Test-Path -LiteralPath $AppExe)) { throw "dist\YouTubeOBSServer\YouTubeOBSServer.exe is missing. Run without -SkipBuild." }

$Iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $Iscc) {
    foreach ($Candidate in @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
                             "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
                             "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")) {
        if (Test-Path -LiteralPath $Candidate) { $Iscc = $Candidate; break }
    }
}
if (-not $Iscc) {
    Write-Host ""
    Write-Host "The app is built in dist\YouTubeOBSServer (you can run YouTubeOBSServer.exe from there)."
    Write-Host "To make the installer, install Inno Setup 6 (for example: winget install JRSoftware.InnoSetup)"
    Write-Host "and run:  .\build_windows.ps1 -SkipBuild"
    exit 0
}

Write-Host "Building the installer..."
& $Iscc (Join-Path $PSScriptRoot "installer\windows.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup installer build failed." }
$Setup = Get-ChildItem (Join-Path $PSScriptRoot "dist") -Filter "YouTubeOBSServer-Setup-*.exe" | Sort-Object LastWriteTime | Select-Object -Last 1
Write-Host ""
Write-Host "Done. Installer: dist\$($Setup.Name)"
