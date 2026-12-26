# Installs remotecode_mcp for the current user. No administrator rights needed.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$home_ = Join-Path $env:LOCALAPPDATA "remotecode"
$venv = Join-Path $home_ "venv"
$bin = Join-Path $home_ "bin"

# Remove earlier names of this app. Their tokens are carried over on first run.
foreach ($name in "projectmcp", "tether") {
    $old = Join-Path $env:LOCALAPPDATA $name
    if (-not (Test-Path $old)) { continue }
    if (Get-Command code -ErrorAction SilentlyContinue) { code --uninstall-extension "local.$name" }
    $kept = ([Environment]::GetEnvironmentVariable("Path", "User") -split ";" |
        Where-Object { $_ -ne (Join-Path $old "bin") }) -join ";"
    [Environment]::SetEnvironmentVariable("Path", $kept, "User")
    Remove-Item -Recurse -Force $old
}

python -c "import sys; sys.exit(sys.version_info < (3, 10))"
if ($LASTEXITCODE -ne 0) { throw "Python 3.10 or newer is required (python.org, tick 'Add to PATH')." }

python -m venv $venv
if ($LASTEXITCODE -ne 0) { throw "Could not create the Python environment." }
& "$venv\Scripts\python.exe" -m pip install --upgrade $here
if ($LASTEXITCODE -ne 0) { throw "Install failed. Close VS Code and any running remotecode, then retry." }

# A small launcher, so the app's private Python is not added to your PATH.
New-Item -ItemType Directory -Force $bin | Out-Null
Set-Content "$bin\remotecode.cmd" "@`"%LOCALAPPDATA%\remotecode\venv\Scripts\remotecode.exe`" %*" -Encoding ascii
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($userPath -split ";") -notcontains $bin) {
    [Environment]::SetEnvironmentVariable("Path", "$userPath;$bin", "User")
}

if (Get-Command code -ErrorAction SilentlyContinue) {
    code --install-extension "$here\remotecode_mcp.vsix" --force
} else {
    Write-Host "VS Code 'code' command not found. In VS Code: Extensions > ... > Install from VSIX > $here\remotecode_mcp.vsix"
}
Write-Host "`nDone. Open a NEW PowerShell window, go to a project folder and run: remotecode"
