# Skincare dock firmware: SHT31 logging, load-cell weight + usage detection, NFC taps.
# Tasks (asyncio): SHT31 sampling, weight sampling, NFC polling, upload, Wi-Fi/NTP upkeep.
# A missing sensor only disables its own task; the others keep going. The LED cue comes later.
import gc
import os
import time

import asyncio
from machine import I2C, Pin

import config
import net
from sampleq import SampleQueue, backoff_s, iso_utc, make_sample, make_weight, next_due, to_payload
from sht31 import SHT31, SensorError

BOOT_ID = ''.join('%02x' % b for b in os.urandom(4))

state = {
    'synced': False,
    'seq': 0,
    'read_errors': 0,     # sampling intervals with no reading (sensor fault)
    'uploaded': 0,
    'last_upload_status': None,
    'event_seq': 0,       # NFC taps and usage events
    'scale_cmd': None,    # zero/calibrate request from the app, delivered in a weights-upload reply
    'power': 'on',        # 'on' or 'standby' (temperature only); the server sets it in upload replies
    'last_ok': 0,         # ticks_ms of the last successful upload (standby fail-safe)
    'sht_ok': True,       # the temperature sensor answered last time (standby needs it)
}
queue = SampleQueue(config.QUEUE_MAX)
weights = SampleQueue(config.WEIGHT_QUEUE_MAX)
events = []               # (path, body) waiting to be POSTed, oldest first
i2c = I2C(0, sda=Pin(config.I2C_SDA), scl=Pin(config.I2C_SCL), freq=config.I2C_FREQ)
sensor = SHT31(i2c, config.SHT31_ADDR)


def set_power(mode):
    """Switch between on and standby. The scale and NFC tasks see state['power'] and sleep or wake their chips."""
    if mode not in ('on', 'standby') or mode == state['power']:
        return
    if mode == 'standby' and not state['sht_ok']:
        # standby only sends temperature: with the sensor not answering the dock would go silent, so stay on
        return
    state['power'] = mode
    standby = mode == 'standby'
    net.set_power_save(standby)
    try:
        import machine
        machine.freq(config.CPU_STANDBY_HZ if standby else config.CPU_ON_HZ)
    except Exception as e:
        print('[power] cpu freq not changed: %r' % (e,))
    print('[power] %s' % mode)


def now_iso():
    return iso_utc(time.time()) if state['synced'] else None


def new_event_id(kind):
    state['event_seq'] += 1
    return '%s-%s-%s%d' % (config.DEVICE_ID, BOOT_ID, kind, state['event_seq'])


async def sensor_task():
    interval_ms = config.SAMPLE_INTERVAL_S * 1000
    due = time.ticks_ms()
    while True:
        started = time.ticks_ms()
        try:
            t, rh = sensor.read()
            epoch = time.time() if state['synced'] else None
            queue.push(make_sample(config.DEVICE_ID, BOOT_ID, state['seq'], t, rh, started, epoch))
            state['sht_ok'] = True
            print('[sht31] #%d %.2f C %.2f %%RH  queued=%d dropped=%d'
                  % (state['seq'], t, rh, len(queue), queue.dropped))
        except SensorError as e:
            state['read_errors'] += 1
            if state['sht_ok']:
                state['sht_ok'] = False
                if state['power'] == 'standby':
                    set_power('on')          # nothing to send in standby without temperature: stay reachable
            print('[sht31] read failed (%d so far): %s' % (state['read_errors'], e))
        # seq counts grid slots, so a gap in seq marks a missed interval
        due, missed = next_due(due, time.ticks_ms(), interval_ms, time.ticks_diff, time.ticks_add)
        if missed:
            print('[sht31] %d interval(s) missed' % missed)
        state['seq'] += 1 + missed
        await asyncio.sleep_ms(max(0, time.ticks_diff(due, time.ticks_ms())))


async def weight_task():
    """HX711 at ~10 Hz -> one median per second -> weight series + usage detector."""
    from hx711 import HX711, HX711Error
    from scale import AutoZero, CalibrationJob, UsageDetector, load_cal, median, save_cal
    hx = HX711(config.HX711_DT, config.HX711_SCK)
    cal = load_cal(config.SCALE_CAL_FILE)
    detector = UsageDetector(lift_g=config.LIFT_G)
    autozero = AutoZero()
    job = None
    done_cmd = None       # id of the last app request handled (the server repeats it until the report lands)
    print('[scale] %s' % ('offset=%d counts/g=%.2f' % (cal.offset, cal.counts_per_g)
                          if cal.counts_per_g else 'NOT CALIBRATED: logging raw counts only (see calibrate.py)'))
    seq = 0
    buf = []
    errors = 0
    second = time.ticks_ms()
    asleep = False
    last_raw = None       # last 1 s median while awake
    pre_sleep = None      # raw just before standby; the HX711's zero jumps 5-12 g over a power-down cycle
    wake_raws = None      # first medians after waking, to restore the zero once they are steady
    while True:
        if state['power'] == 'standby' and job is None:
            if not asleep:
                pre_sleep = last_raw
                hx.power_down()
                asleep = True
                print('[scale] standby: HX711 powered down')
            await asyncio.sleep_ms(500)
            continue
        if asleep:
            hx.power_up()
            asleep = False
            await asyncio.sleep_ms(500)                       # first conversion after power-up
            detector = UsageDetector(lift_g=config.LIFT_G)    # the bottle may have moved while asleep
            buf = []
            now = time.ticks_ms()
            seq += max(0, time.ticks_diff(now, second) // 1000)   # the seconds asleep are a gap in seq
            second = now
            wake_raws = [] if pre_sleep is not None and cal.counts_per_g else None
            print('[scale] awake')
        if hx.ready():
            try:
                buf.append(hx.read())
            except HX711Error as e:
                errors += 1
                if errors % 50 == 1:
                    print('[scale] %s (%d errors)' % (e, errors))
        now = time.ticks_ms()
        if time.ticks_diff(now, second) >= 1000:
            if buf:
                raw = median(buf)
                last_raw = raw
                if wake_raws is not None:
                    # Restore the zero after standby: steady for WAKE_STEADY_N s and within WAKE_REZERO_G of the
                    # reading before sleep = power-up drift, not a bottle put on or taken off while asleep.
                    wake_raws.append(raw)
                    if len(wake_raws) >= config.WAKE_STEADY_N:
                        recent = wake_raws[-config.WAKE_STEADY_N:]
                        spread_g = abs((max(recent) - min(recent)) / cal.counts_per_g)
                        shift_g = (median(recent) - pre_sleep) / cal.counts_per_g
                        if spread_g <= config.WAKE_STEADY_G:
                            if abs(shift_g) <= config.WAKE_REZERO_G:
                                cal.offset += median(recent) - pre_sleep
                                save_cal(config.SCALE_CAL_FILE, cal)
                                report_scale({'kind': 'auto_zero', 'ok': True, 'offset': cal.offset,
                                              'counts_per_g': cal.counts_per_g, 'shift_g': round(shift_g, 2),
                                              'message': 'Zero restored after standby (%.1f g)' % shift_g})
                            wake_raws = None
                        elif len(wake_raws) > 30:
                            wake_raws = None          # never settled (being used): leave the zero alone
                cmd = state['scale_cmd']
                if job is None and cmd and cmd.get('id') != done_cmd:
                    job = CalibrationJob(cmd.get('id'), cmd.get('kind'), cmd.get('grams'))
                    print('[scale] app request: %s %s' % (cmd.get('kind'), cmd.get('grams') or ''))
                if job is not None:
                    result = job.feed(raw, cal)
                    if result is not None:
                        if result['ok']:
                            save_cal(config.SCALE_CAL_FILE, cal)
                            detector = UsageDetector(lift_g=config.LIFT_G)   # old baseline is in old units
                        report_scale(result)
                        done_cmd, job, state['scale_cmd'] = job.cmd_id, None, None
                grams = cal.grams(raw)
                if job is None:
                    moved = autozero.feed(raw, grams, detector.lifted is not None)
                    if moved:
                        cal.offset = moved[0]
                        save_cal(config.SCALE_CAL_FILE, cal)
                        report_scale({'kind': 'auto_zero', 'ok': True, 'offset': cal.offset,
                                      'counts_per_g': cal.counts_per_g, 'shift_g': round(moved[1], 2),
                                      'message': 'Zero moved %.1f g' % moved[1]})
                        grams = cal.grams(raw)
                epoch = time.time() if state['synced'] else None
                weights.push(make_weight(config.DEVICE_ID, BOOT_ID, seq, raw, grams, second, epoch))
                if seq % 60 == 0:
                    print('[scale] #%d raw=%d %s queued=%d' % (seq, raw, '' if grams is None else '%.1f g' % grams,
                                                               len(weights)))
                if grams is not None and job is None:
                    ev = detector.feed(grams, seq, stamp=epoch)
                    if ev:
                        report_usage(ev)
            elif seq % 60 == 0:
                print('[scale] no HX711 data: check power, DT=GPIO%d, SCK=GPIO%d' % (config.HX711_DT, config.HX711_SCK))
            buf = []
            # one-second grid; seconds lost while blocked (e.g. a slow upload) leave a gap in seq
            lost = time.ticks_diff(now, second) // 1000 - 1
            seq += 1 + lost
            second = time.ticks_add(second, 1000 * (1 + lost))
        await asyncio.sleep_ms(20)


def report_usage(ev):
    to_iso = lambda e: iso_utc(e) if e is not None else None  # noqa: E731
    body = {'event_id': new_event_id('u'), 'device_id': config.DEVICE_ID,
            'lifted_at': to_iso(ev['lifted_stamp']), 'returned_at': to_iso(ev['returned_stamp']),
            'off_s': ev['off_s'], 'before_g': round(ev['before_g'], 2), 'after_g': round(ev['after_g'], 2),
            'used_g': round(ev['used_g'], 2)}
    events.append(('/api/usage', body))
    print('[scale] use: %.1f g (off the scale %d s)' % (ev['used_g'], ev['off_s']))


def report_scale(result):
    body = dict(result, device_id=config.DEVICE_ID)
    if state['synced']:
        body['at'] = now_iso()
    events.append(('/api/scale/report', body))
    print('[scale] %s: %s' % (result['kind'], result.get('message', '')))


async def nfc_task():
    from pn532 import PN532_I2C
    nfc = None
    last_uid = None
    last_seen = 0
    while True:
        if state['power'] == 'standby':
            if nfc is not None:
                try:
                    nfc.power_down()
                    print('[nfc] standby: PN532 powered down')
                except Exception as e:
                    print('[nfc] power down failed %r' % (e,))
                nfc = None                                   # re-initialised (which wakes it) when back on
            await asyncio.sleep(1)
            continue
        if nfc is None:
            try:
                reader = PN532_I2C(i2c)
                ver = reader.firmware_version()
                reader.set_mode()
                nfc = reader
                print('[nfc] PN532 ready, firmware', list(ver))
            except Exception as e:
                print('[nfc] PN532 not answering at 0x24 (%r); retry in %d s' % (e, config.NFC_RETRY_S))
                await asyncio.sleep(config.NFC_RETRY_S)
                continue
        try:
            target = nfc.list_passive_target(timeout=config.NFC_LISTEN_MS)
        except Exception as e:
            print('[nfc] read error %r, re-initialising' % (e,))
            nfc = None
            await asyncio.sleep(1)
            continue
        if target:
            uid = ':'.join('%02X' % b for b in target[3])
            now = time.ticks_ms()
            if uid != last_uid or time.ticks_diff(now, last_seen) > config.NFC_REPEAT_MS:
                body = {'uid': uid, 'device_id': config.DEVICE_ID, 'event_id': new_event_id('t')}
                if state['synced']:
                    body['event_time'] = now_iso()
                events.append(('/api/scans', body))
                print('[nfc] tap', uid)
            last_uid, last_seen = uid, now
        await asyncio.sleep_ms(config.NFC_GAP_MS)


async def event_task():
    """Send NFC taps and usage events straight away, retrying until the server answers."""
    failures = 0
    while True:
        await asyncio.sleep_ms(100 if not failures else 1000 * backoff_s(failures, 2, 30))
        while events and net.wifi_up():
            path, body = events[0]
            status, resp = net.post_json(path, body)
            if status == 200 or status in (400, 404, 422):
                events.pop(0)
                failures = 0
                print('[event] %s -> %s %s' % (path, status, (resp or {}).get('result', '')))
            else:
                failures += 1
                break
            await asyncio.sleep_ms(0)


async def flush(q, path):
    """Upload a sample queue in batches. Returns False if the server couldn't be reached."""
    while len(q):
        batch = q.peek(config.UPLOAD_BATCH)
        now_epoch = time.time() if state['synced'] else None
        samples = [to_payload(s, now_epoch, time.ticks_ms(), time.ticks_diff) for s in batch]
        status, body = net.post_json(path, {'device_id': config.DEVICE_ID, 'samples': samples, 'power': state['power']})
        state['last_upload_status'] = status
        if status == 200:
            state['last_ok'] = time.ticks_ms()
            q.ack(len(batch))
            state['uploaded'] += len(batch)
            if body and 'command' in body:      # weights replies carry any pending zero/calibrate request
                state['scale_cmd'] = body['command']
            if body and body.get('power'):      # every reply carries the mode the server wants
                set_power(body['power'])
        elif status == 422:
            # The server rejected the batch's contents; retrying won't help.
            print('[upload] %s rejected 422, dropping %d: %s' % (path, len(batch), body))
            q.ack(len(batch))
            q.dropped += len(batch)
        else:
            print('[upload] %s failed (status %s)' % (path, status))
            return False
        gc.collect()
        await asyncio.sleep_ms(0)
    return True


async def upload_task():
    failures = 0
    state['last_ok'] = time.ticks_ms()
    while True:
        # Fail-safe: the mode only arrives in upload replies, so a standby dock that can't upload wakes itself
        # (everything on) rather than staying asleep where nobody can reach it.
        if state['power'] == 'standby' and time.ticks_diff(time.ticks_ms(), state['last_ok']) > config.STANDBY_FAILSAFE_S * 1000:
            print('[power] no upload for %d s: waking up' % config.STANDBY_FAILSAFE_S)
            set_power('on')
        await asyncio.sleep(backoff_s(failures, config.UPLOAD_EVERY_S, config.UPLOAD_BACKOFF_MAX_S))
        if not net.wifi_up():
            continue
        ok = await flush(queue, '/api/readings/batch') and await flush(weights, '/api/weights/batch')
        failures = 0 if ok else failures + 1


async def network_task():
    last_ntp_try = None
    while True:
        if not net.wifi_up():
            await net.connect_wifi()
        if net.wifi_up() and not state['synced']:
            if last_ntp_try is None or time.ticks_diff(time.ticks_ms(), last_ntp_try) > config.NTP_RETRY_S * 1000:
                last_ntp_try = time.ticks_ms()
                state['synced'] = net.sync_time()
        await asyncio.sleep(5)


async def main():
    print('[boot] %s boot_id=%s interval=%ds server=%s'
          % (config.DEVICE_ID, BOOT_ID, config.SAMPLE_INTERVAL_S, config.SERVER_BASE))
    addrs = i2c.scan()
    print('[boot] I2C devices:', [hex(a) for a in addrs])
    if config.SHT31_ADDR not in addrs:
        print('[boot] SHT31 not found at 0x44 - check power, GND, SDA=GPIO%d, SCL=GPIO%d'
              % (config.I2C_SDA, config.I2C_SCL))
    # network_task connects Wi-Fi and syncs NTP; sampling starts straight away.
    await asyncio.gather(sensor_task(), weight_task(), nfc_task(), event_task(), upload_task(), network_task())


asyncio.run(main())
