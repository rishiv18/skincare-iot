# Runs scripts\run_server.ps1 in the background at every logon, so data collection
# (dock readings + Open-Meteo weather) keeps going without a terminal open.
# It runs outside Claude Code and any terminal, so closing those doesn't stop it.
#   Install:  powershell -ExecutionPolicy Bypass -File scripts\install_collector.ps1
#   Remove:   powershell -ExecutionPolicy Bypass -File scripts\install_collector.ps1 -Remove
#   Status:   .venv\Scripts\python.exe scripts\collection_status.py
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'Skincare Dock collector'
$repo = Split-Path -Parent $PSScriptRoot

if ($Remove) {
    Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed '$name'. Stop any running server with scripts\stop_collector.ps1."
    exit 0
}

$script = Join-Path $PSScriptRoot 'run_server.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`"" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$trigger.Delay = 'PT30S'   # let Wi-Fi connect first
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew -StartWhenAvailable
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Smart Skincare Dock: phone app, dock server, weather logger (scripts\run_server.ps1)' -Force | Out-Null
Start-ScheduledTask -TaskName $name
Write-Host "Installed '$name' and started it. It starts again at every logon."
