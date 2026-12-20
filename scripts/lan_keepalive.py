"""Keeps other devices on the LAN able to reach this laptop.

On ORBI20 the laptop's Wi-Fi adapter doesn't answer ARP broadcasts, so the ESP32 and the phone
can't find 192.168.1.23 until the laptop has contacted them (its ARP request tells them its MAC).
Sending one tiny UDP packet to every address on the /24 each minute makes the laptop ARP for each
device, which refreshes that device's cache. Proper fix: turn off power saving / ARP offload on the
Wi-Fi adapter (see README).
"""
import ipaddress
import socket
import subprocess
import sys
import time
from pathlib import Path

INTERVAL_S = 60


def lan_ip() -> str:
    script = Path(__file__).with_name('lan_ip.ps1')
    out = subprocess.run(['powershell', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
                         capture_output=True, text=True).stdout.strip()
    return out or socket.gethostbyname(socket.gethostname())


def main():
    ip = lan_ip()
    net = ipaddress.ip_network(f'{ip}/24', strict=False)
    print(f'LAN keepalive for {ip} on {net}, every {INTERVAL_S} s', flush=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    while True:
        for host in net.hosts():
            if str(host) != ip:
                try:
                    sock.sendto(b'', (str(host), 9))   # discard port; only the ARP exchange matters
                except OSError:
                    pass
        time.sleep(INTERVAL_S)


if __name__ == '__main__':
    sys.exit(main())
