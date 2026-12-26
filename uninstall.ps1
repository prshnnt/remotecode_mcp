# Removes remotecode_mcp for the current user. Docker sandboxes and ~/.remotecode (tokens, backups) are kept.
$ErrorActionPreference = "Stop"
$home_ = Join-Path $env:LOCALAPPDATA "remotecode"
$bin = Join-Path $home_ "bin"

if (Get-Command code -ErrorAction SilentlyContinue) {
    code --uninstall-extension local.remotecode-mcp
}
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$kept = ($userPath -split ";" | Where-Object { $_ -ne $bin }) -join ";"
[Environment]::SetEnvironmentVariable("Path", $kept, "User")
if (Test-Path $home_) { Remove-Item -Recurse -Force $home_ }
Write-Host "remotecode_mcp removed."
