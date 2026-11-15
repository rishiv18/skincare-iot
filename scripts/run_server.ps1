# Starts the two servers:
#   https://<lan-ip>:8443  phone app (HTTPS, all routes)
#   http://<lan-ip>:8000   dock (plain HTTP, dock routes only)
# Usage: $env:SKINCARE_API_KEY = '<your key>'; powershell -ExecutionPolicy Bypass -File scripts\run_server.ps1
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
if (-not $env:SKINCARE_API_KEY) { Write-Host 'Set $env:SKINCARE_API_KEY first.'; exit 1 }
$cert = Join-Path $repo 'certs\cert.pem'
$key = Join-Path $repo 'certs\key.pem'
if (-not (Test-Path $cert)) { Write-Host 'No certificate yet. Run scripts\make_certs.ps1 first.'; exit 1 }
$python = Join-Path $repo '.venv\Scripts\python.exe'
$ip = (Get-NetIPAddress -AddressFamily IPv4 |
       Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
       Select-Object -First 1).IPAddress

$env:SKINCARE_DOCK_ONLY = '1'
$dock = Start-Process -FilePath $python -ArgumentList '-m', 'uvicorn', 'server:app', '--host', '0.0.0.0', '--port', '8000' -PassThru -NoNewWindow
Remove-Item Env:\SKINCARE_DOCK_ONLY
Write-Host "Dock server:  http://${ip}:8000  (dock routes only)"
Write-Host "Phone app:    https://${ip}:8443"
try {
    & $python -m uvicorn server:app --host 0.0.0.0 --port 8443 --ssl-keyfile $key --ssl-certfile $cert
} finally {
    Stop-Process -Id $dock.Id -ErrorAction SilentlyContinue
}
