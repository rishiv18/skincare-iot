# Skincare dock firmware, stage 2 step 1: SHT31 logging with an offline queue.
# Tasks (asyncio): sensor sampling, batch upload, Wi-Fi/NTP upkeep.
# NFC taps and the LED cue are added in step 3.
import gc
import os
import time

import asyncio
from machine import I2C, Pin

import config
import net
from sampleq import SampleQueue, backoff_s, make_sample, next_due, to_payload
from sht31 import SHT31, SensorError

BOOT_ID = ''.join('%02x' % b for b in os.urandom(4))

state = {
    'synced': False,
    'seq': 0,
    'read_errors': 0,     # sampling intervals with no reading (sensor fault)
    'uploaded': 0,
    'last_upload_status': None,
}
queue = SampleQueue(config.QUEUE_MAX)
i2c = I2C(0, sda=Pin(config.I2C_SDA), scl=Pin(config.I2C_SCL), freq=config.I2C_FREQ)
sensor = SHT31(i2c, config.SHT31_ADDR)


async def sensor_task():
    interval_ms = config.SAMPLE_INTERVAL_S * 1000
    due = time.ticks_ms()
    while True:
        started = time.ticks_ms()
        try:
            t, rh = sensor.read()
            epoch = time.time() if state['synced'] else None
            queue.push(make_sample(config.DEVICE_ID, BOOT_ID, state['seq'], t, rh, started, epoch))
            print('[sht31] #%d %.2f C %.2f %%RH  queued=%d dropped=%d'
                  % (state['seq'], t, rh, len(queue), queue.dropped))
        except SensorError as e:
            state['read_errors'] += 1
            print('[sht31] read failed (%d so far): %s' % (state['read_errors'], e))
        # seq counts grid slots, so a gap in seq marks a missed interval
        due, missed = next_due(due, time.ticks_ms(), interval_ms, time.ticks_diff, time.ticks_add)
        if missed:
            print('[sht31] %d interval(s) missed' % missed)
        state['seq'] += 1 + missed
        await asyncio.sleep_ms(max(0, time.ticks_diff(due, time.ticks_ms())))


async def upload_task():
    failures = 0
    while True:
        await asyncio.sleep(backoff_s(failures, config.UPLOAD_EVERY_S, config.UPLOAD_BACKOFF_MAX_S))
        if len(queue) and not net.wifi_up():
            continue
        while len(queue):
            batch = queue.peek(config.UPLOAD_BATCH)
            now_epoch = time.time() if state['synced'] else None
            samples = [to_payload(s, now_epoch, time.ticks_ms(), time.ticks_diff) for s in batch]
            status, body = net.post_json('/api/readings/batch',
                                         {'device_id': config.DEVICE_ID, 'samples': samples})
            state['last_upload_status'] = status
            if status == 200:
                failures = 0
                queue.ack(len(batch))
                state['uploaded'] += len(batch)
                print('[upload] %d sent (%s), %d left' % (len(batch), body, len(queue)))
            elif status == 422:
                # The server rejected the batch's contents; retrying won't help.
                print('[upload] rejected 422, dropping %d: %s' % (len(batch), body))
                queue.ack(len(batch))
                queue.dropped += len(batch)
            else:
                failures += 1
                print('[upload] failed (status %s), retry in %ds' % (
                    status, backoff_s(failures, config.UPLOAD_EVERY_S, config.UPLOAD_BACKOFF_MAX_S)))
                break
            gc.collect()
            await asyncio.sleep_ms(0)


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
    await asyncio.gather(sensor_task(), upload_task(), network_task())


asyncio.run(main())
