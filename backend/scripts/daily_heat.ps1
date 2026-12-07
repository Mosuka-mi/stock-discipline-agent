# Daily sector heat snapshot for Windows Task Scheduler.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File <this file>
$backend = Split-Path -Parent $PSScriptRoot
Set-Location $backend
$env:PYTHONPATH = $backend

$data = Join-Path $backend "data"
if (-not (Test-Path $data)) { New-Item -ItemType Directory -Path $data | Out-Null }
$log = Join-Path $data "sector_heat.log"

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
"[$stamp] start" | Out-File -FilePath $log -Append -Encoding utf8

# Scheduled tasks may start with a different PATH than an interactive shell.
$python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $python) {
    "[$stamp] python not found in PATH" | Out-File -FilePath $log -Append -Encoding utf8
    exit 2
}

# Out-File keeps the whole log in one encoding; Tee-Object writes UTF-16 on PS5
# and would mix encodings with the utf8 header lines above.
& $python -u scripts\fetch_sector_heat.py 2>&1 | Out-File -FilePath $log -Append -Encoding utf8
$code = $LASTEXITCODE

"[$stamp] exit=$code" | Out-File -FilePath $log -Append -Encoding utf8
exit $code
