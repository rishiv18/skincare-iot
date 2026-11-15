"""Software stand-in for the ESP32 dock.

Behaves like the firmware: polls the LED cue, posts NFC taps (echoing the last cue's
session/step/revision) and posts sensor readings. Use it to test the routine loop before
the hardware is wired, and as a load generator.

    python tools/dock_emulator.py --url https://192.168.1.20:8443 --key $SKINCARE_API_KEY --insecure
    > tap 04:00:00:01
    > read 21.4 55
    > quit
"""
import argparse
import json
import os
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

SYMBOL = {'guide': '*', 'selected': '#', 'wrong': '!'}


def render(cue: dict, positions: int) -> str:
    """ASCII picture of the LED strip for a cue."""
    state = cue.get('state', 'idle')
    cells = ['~' if state == 'done' else ' '] * positions
    pos = cue.get('led_position')
    if pos is not None and 0 <= pos < positions:
        cells[pos] = SYMBOL.get(state, '*')
    return ''.join(f'[{c}]' for c in cells) + f'  {state}'


class DockEmulator:
    def __init__(self, base_url: str, api_key: str, device_id: str = 'emulator-01', transport=None,
                 insecure: bool = False):
        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self.device_id = device_id
        self.boot_id = uuid.uuid4().hex[:8]
        self.seq = 0
        self.cue: dict = {}
        self.context = ssl._create_unverified_context() if insecure else None
        self.transport = transport or self._urllib

    def _urllib(self, method, path, json_body=None, params=None):
        url = self.base_url + path + ('?' + urllib.parse.urlencode(params) if params else '')
        data = json.dumps(json_body).encode() if json_body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={'X-API-Key': self.api_key, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=5, context=self.context) as resp:
            return json.loads(resp.read())

    def _next_id(self) -> str:
        self.seq += 1
        return f'{self.device_id}-{self.boot_id}-{self.seq}'

    def poll_cue(self) -> dict:
        self.cue = self.transport('GET', '/api/dock/cue', None, {'device_id': self.device_id})
        return self.cue

    def tap(self, uid: str) -> dict:
        body = {'uid': uid, 'device_id': self.device_id, 'event_id': self._next_id(),
                'session_id': self.cue.get('session_id'), 'step_id': self.cue.get('step_id'),
                'revision': self.cue.get('revision'),
                'event_time': time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime())}
        return self.transport('POST', '/api/scans', body, None)

    def send_reading(self, temperature: float, humidity: float) -> dict:
        sample = {'sample_id': self._next_id(), 'seq': self.seq, 'temperature': temperature, 'humidity': humidity,
                  'sampled_at': time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime()), 'time_quality': 'synced'}
        return self.transport('POST', '/api/readings/batch', {'device_id': self.device_id, 'samples': [sample]}, None)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--url', default='http://127.0.0.1:8000')
    ap.add_argument('--key', default=os.environ.get('SKINCARE_API_KEY', ''))
    ap.add_argument('--device-id', default='emulator-01')
    ap.add_argument('--positions', type=int, default=int(os.environ.get('LED_POSITIONS') or 5))
    ap.add_argument('--interval', type=float, default=0.75)
    ap.add_argument('--insecure', action='store_true', help='accept a self-signed HTTPS certificate')
    args = ap.parse_args(argv)
    dock = DockEmulator(args.url, args.key, args.device_id, insecure=args.insecure)
    stop = threading.Event()

    def poll():
        shown = None
        while not stop.is_set():
            try:
                cue = dock.poll_cue()
                key = (cue['revision'], cue['state'], cue['led_position'])
                if key != shown:
                    print(f"\r{render(cue, args.positions)}  (rev {cue['revision']})\n> ", end='', flush=True)
                    shown = key
            except Exception as e:  # dock behaviour: clear the light when the server is unreachable
                if shown != 'offline':
                    print(f'\r[offline: {e}] light cleared\n> ', end='', flush=True)
                    shown = 'offline'
            stop.wait(args.interval)

    threading.Thread(target=poll, daemon=True).start()
    print('Commands: tap <uid> | read <temp> <humidity> | quit')
    try:
        for line in sys.stdin:
            parts = line.split()
            try:
                if not parts:
                    pass
                elif parts[0] == 'quit':
                    break
                elif parts[0] == 'tap' and len(parts) == 2:
                    r = dock.tap(parts[1])
                    print(f"tap -> {r['result']}" + (f" ({r['bottle']['name']})" if r.get('bottle') else ''))
                elif parts[0] == 'read' and len(parts) == 3:
                    print(dock.send_reading(float(parts[1]), float(parts[2])))
                else:
                    print('Commands: tap <uid> | read <temp> <humidity> | quit')
            except Exception as e:
                print(f'error: {e}')
            print('> ', end='', flush=True)
    finally:
        stop.set()


if __name__ == '__main__':
    main()
