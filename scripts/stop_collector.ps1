# Stops the running server stack (the scheduled task and every part it started).
# Use it before restarting the server by hand, e.g. after a code change; then
# Start-ScheduledTask 'Skincare Dock collector' (or log off and on) brings it back.
Stop-ScheduledTask -TaskName 'Skincare Dock collector' -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match 'run_server\.ps1|uvicorn server:app|weather_logger\.py|lan_keepalive\.py' -and $_.ProcessId -ne $PID } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host 'Stopped the server stack.'
