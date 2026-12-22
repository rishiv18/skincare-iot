# Wi-Fi, NTP and JSON POST helpers for the dock.
import json
import time

import network

try:
    import requests
except ImportError:          # older MicroPython builds
    import urequests as requests

import config

wlan = network.WLAN(network.STA_IF)
POWER = {'standby': False}      # set by main.set_power, so a reconnect keeps the right Wi-Fi mode


def wifi_up():
    return wlan.active() and wlan.isconnected()


def set_power_save(on):
    """Wi-Fi modem sleep is NOT used, even in standby: on 2026-12-21 it made the standby dock's uploads fail
    for over an hour (the laptop's replies were missed), and the mode only travels in upload replies, so it
    could never be woken. Kept as a no-op so the power code stays in one place."""
    POWER['standby'] = on


def begin_connect():
    """Start (or restart) a connection attempt without waiting for it."""
    wlan.active(True)
    try:
        # Modem sleep makes the ESP32 miss packets (~300 ms pings, timed-out HTTP), so it is always off.
        wlan.config(pm=wlan.PM_NONE)
    except (AttributeError, ValueError, OSError):
        pass
    try:
        wlan.disconnect()
    except OSError:
        pass
    wlan.connect(config.WIFI_SSID, config.WIFI_PASSWORD)


async def connect_wifi(wait_s=15):
    """Connect, yielding to other tasks while waiting. Returns True once connected."""
    import asyncio
    if wifi_up():
        return True
    begin_connect()
    for _ in range(wait_s * 4):
        if wlan.isconnected():
            print('[wifi] connected', wlan.ifconfig()[0])
            return True
        await asyncio.sleep_ms(250)
    print('[wifi] not connected yet (status %s)' % wlan.status())
    return False


def sync_time():
    """Set the RTC to UTC over NTP. Returns True on success."""
    try:
        import ntptime
        ntptime.host = config.NTP_HOST
        ntptime.settime()
        print('[ntp] synced', time.gmtime()[0:6])
        return True
    except Exception as e:
        print('[ntp] failed:', e)
        return False


def post_json(path, payload):
    """POST JSON with the API key. Returns (status_code, parsed_body_or_None).
    status 0 means the request never reached the server."""
    try:
        r = requests.post(
            config.SERVER_BASE.rstrip('/') + path,
            data=json.dumps(payload),
            headers={'Content-Type': 'application/json', 'X-API-Key': config.API_KEY},
            timeout=config.HTTP_TIMEOUT_S,
        )
    except Exception as e:
        print('[http] %s failed: %s' % (path, e))
        return 0, None
    try:
        try:
            body = r.json()
        except Exception:
            body = None
        return r.status_code, body
    finally:
        r.close()
