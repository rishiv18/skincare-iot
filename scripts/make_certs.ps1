# Creates a locally trusted HTTPS certificate so the phone can use the camera
# (barcode scanning) and the API key is not sent in plain text.
# Run once: powershell -ExecutionPolicy Bypass -File scripts\make_certs.ps1
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (-not (Get-Command mkcert -ErrorAction SilentlyContinue)) {
    Write-Host 'mkcert is not installed. Install it with:  winget install FiloSottile.mkcert'
    Write-Host 'Then open a new terminal and run this script again.'
    exit 1
}
$ip = (Get-NetIPAddress -AddressFamily IPv4 |
       Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
       Select-Object -First 1).IPAddress
New-Item -ItemType Directory -Force (Join-Path $repo 'certs') | Out-Null
mkcert -install
mkcert -cert-file (Join-Path $repo 'certs\cert.pem') -key-file (Join-Path $repo 'certs\key.pem') localhost 127.0.0.1 $ip
$caroot = mkcert -CAROOT
Write-Host ''
Write-Host "Certificate created for localhost, 127.0.0.1 and $ip."
Write-Host "To trust it on your phone, copy $caroot\rootCA.pem to the phone and install it:"
Write-Host '  Android: Settings > Security > Encryption & credentials > Install a certificate > CA certificate'
Write-Host '  iPhone:  open the file, install the profile, then Settings > General > About > Certificate Trust Settings > enable it'
