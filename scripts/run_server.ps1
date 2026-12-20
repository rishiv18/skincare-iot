# Starts everything needed for data collection:
#   https://<lan-ip>:8443  phone app (HTTPS, all routes)
#   http://<lan-ip>:8000   dock (plain HTTP, dock routes only)
#   weather_logger.py      Open-Meteo outdoor weather every 15 min (second data source)
#   lan_keepalive.py       lets the ESP32 and phone find this laptop on ORBI20 (see the script)
# Usage: powershell -ExecutionPolicy Bypass -File scripts\run_server.ps1
# For the week-long collection, scripts\install_collector.ps1 runs this at every logon.
# The API key comes from $env:SKINCARE_API_KEY, or else from the git-ignored file .api_key.
# Optional Claude key for label photos: the git-ignored file .anthropic_key.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
if (-not $env:SKINCARE_API_KEY -and (Test-Path (Join-Path $repo '.api_key'))) {
    $env:SKINCARE_API_KEY = (Get-Content (Join-Path $repo '.api_key') -Raw).Trim()
}
if (-not $env:SKINCARE_API_KEY) { Write-Host 'Set $env:SKINCARE_API_KEY or create .api_key first.'; exit 1 }
# Optional: a Claude API key in the git-ignored file .anthropic_key switches label photos to Claude vision.
if (-not $env:ANTHROPIC_API_KEY -and (Test-Path (Join-Path $repo '.anthropic_key'))) {
    $env:ANTHROPIC_API_KEY = (Get-Content (Join-Path $repo '.anthropic_key') -Raw).Trim()
}
$cert = Join-Path $repo 'certs\cert.pem'
$key = Join-Path $repo 'certs\key.pem'
if (-not (Test-Path $cert)) { Write-Host 'No certificate yet. Run scripts\make_certs.ps1 first.'; exit 1 }
$python = Join-Path $repo '.venv\Scripts\python.exe'
$ip = & (Join-Path $PSScriptRoot 'lan_ip.ps1')
& $python (Join-Path $PSScriptRoot 'update_catalogue.py') --if-older-than 7   # product list for label matching

# Each part runs as its own process. The loop below restarts any part that stops,
# so a crash in one (or a network drop) doesn't end data collection for the week.
$log = Join-Path $repo 'collector.log'
function Write-Log($msg) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg" | Out-File -FilePath $log -Append -Encoding utf8 }
$parts = [ordered]@{
    app     = @{ args = @('-m', 'uvicorn', 'server:app', '--host', '0.0.0.0', '--port', '8443', '--ssl-keyfile', $key, '--ssl-certfile', $cert); port = 8443 }
    dock    = @{ args = @('-m', 'uvicorn', 'server:app', '--host', '0.0.0.0', '--port', '8000'); dockOnly = $true; port = 8000 }
    weather = @{ args = @('-u', 'weather_logger.py'); out = 'weather_logger' }
    lan     = @{ args = @('-u', 'scripts\lan_keepalive.py'); out = 'lan_keepalive' }
}
function Start-Part($name) {
    $p = $parts[$name]
    $opts = @{ FilePath = $python; ArgumentList = $p.args; PassThru = $true; NoNewWindow = $true }
    if ($p.out) {
        $opts.RedirectStandardOutput = Join-Path $repo "$($p.out).log"
        $opts.RedirectStandardError = Join-Path $repo "$($p.out).err"
    }
    if ($p.dockOnly) { $env:SKINCARE_DOCK_ONLY = '1' }
    try { $p.proc = Start-Process @opts } finally { Remove-Item Env:\SKINCARE_DOCK_ONLY -ErrorAction SilentlyContinue }
    $p.started = Get-Date
    $p.fails = 0
}
# A server can stay alive but stop accepting connections (seen after the laptop slept),
# so the web servers are also checked by connecting to their port.
function Test-Port($port) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { return $c.ConnectAsync('127.0.0.1', $port).Wait(3000) } catch { return $false } finally { $c.Close() }
}
function Stop-Part($name) {
    # taskkill /T also ends the child python.exe that the venv launcher starts, which holds the port.
    & taskkill.exe /T /F /PID $parts[$name].proc.Id 2>$null | Out-Null
}
foreach ($name in $parts.Keys) { Start-Part $name }
Write-Log "Started (app, dock, weather, lan)."
Write-Host "Dock server:  http://${ip}:8000  (dock routes only)"
Write-Host "Phone app:    https://${ip}:8443"
Write-Host "Weather:      logging every 15 min (weather_logger.log)"
Write-Host "Restarts:     logged to collector.log"
$ts = Get-Command tailscale -ErrorAction SilentlyContinue
if ($ts) { $tsip = (& tailscale ip -4 2>$null | Select-Object -First 1) }
if ($tsip) { Write-Host "Phone location: http://${tsip}:8000/api/locations  (Tailscale, see docs\LOCATION_SETUP.md)" }
if ($env:ANTHROPIC_API_KEY) { Write-Host "Label photos: Claude vision (falls back to Windows OCR)" } else { Write-Host "Label photos: Windows OCR (add .anthropic_key for Claude vision)" }
try {
    while ($true) {
        Start-Sleep -Seconds 15
        foreach ($name in $parts.Keys) {
            $p = $parts[$name]
            if ($p.proc.HasExited) {
                Write-Log "$name stopped (exit $($p.proc.ExitCode)); restarting."
                Start-Sleep -Seconds 5
                Start-Part $name
            } elseif ($p.port -and ((Get-Date) - $p.started).TotalSeconds -gt 120) {
                if (Test-Port $p.port) { $p.fails = 0 } else { $p.fails++ }
                if ($p.fails -ge 4) {   # about a minute of refused connections
                    Write-Log "$name not answering on port $($p.port); restarting."
                    Stop-Part $name
                    Start-Sleep -Seconds 5
                    Start-Part $name
                }
            }
        }
    }
} finally {
    foreach ($name in $parts.Keys) { Stop-Part $name }
    Write-Log "Stopped."
}
