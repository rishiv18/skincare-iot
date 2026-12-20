# The laptop's LAN address: the adapter with a default gateway (skips VMware/VPN/link-local adapters).
(Get-NetIPConfiguration |
    Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } |
    Select-Object -First 1).IPv4Address.IPAddress
