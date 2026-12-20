# Bounded in-RAM sample queue and the helpers that turn samples into upload
# payloads. No hardware imports, so the logic is tested on the host.
import time


class SampleQueue:
    def __init__(self, maxlen):
        self.maxlen = maxlen
        self.items = []
        self.dropped = 0      # samples lost because the queue was full

    def __len__(self):
        return len(self.items)

    def push(self, sample):
        if len(self.items) >= self.maxlen:
            self.items.pop(0)
            self.dropped += 1
        self.items.append(sample)

    def peek(self, n):
        return self.items[:n]

    def ack(self, n):
        """Remove the first n samples once the server has accepted them."""
        del self.items[:n]


def next_due(due, now, interval_ms, ticks_diff, ticks_add):
    """Fixed-grid scheduling. Given the slot that just ran (`due`) and the current
    tick, return (next_due, slots_missed). A late slot doesn't shift later slots;
    slots that passed entirely are skipped and counted, so they show as seq gaps."""
    due = ticks_add(due, interval_ms)
    missed = 0
    while ticks_diff(now, due) >= interval_ms:
        due = ticks_add(due, interval_ms)
        missed += 1
    return due, missed


def backoff_s(failures, base_s, cap_s):
    """Upload retry delay: base, 2x, 4x ... capped."""
    return min(cap_s, base_s * (1 << min(failures, 10)))


def iso_utc(epoch_s, epoch_offset=0):
    """Seconds since the board's epoch -> 'YYYY-MM-DDTHH:MM:SS+00:00'.
    MicroPython on ESP32 counts from 2000-01-01, CPython from 1970; epoch_offset bridges that in tests."""
    t = time.gmtime(int(epoch_s) + epoch_offset)
    return '%04d-%02d-%02dT%02d:%02d:%02d+00:00' % t[0:6]


def make_sample(device_id, boot_id, seq, temperature, humidity, ticks_ms, epoch_s=None):
    """A queued sample. epoch_s is None when the clock was not synced at sampling time."""
    return {
        'sample_id': '%s-%s-%d' % (device_id, boot_id, seq),
        'seq': seq,
        'temperature': temperature,
        'humidity': humidity,
        'ticks': ticks_ms,
        'epoch': epoch_s,
    }


def make_weight(device_id, boot_id, seq, raw, grams, ticks_ms, epoch_s=None):
    """A queued load-cell sample: median HX711 counts over one second, and grams if calibrated."""
    return {
        'sample_id': '%s-%s-w%d' % (device_id, boot_id, seq),
        'seq': seq,
        'raw': raw,
        'grams': None if grams is None else round(grams, 2),
        'ticks': ticks_ms,
        'epoch': epoch_s,
    }


def to_payload(sample, now_epoch=None, now_ticks=None, ticks_diff=None):
    """Upload form of a sample.

    - Sampled with a synced clock: exact time, 'synced'.
    - Sampled before sync, clock synced now: back-dated from the tick counter, 'uncertain'.
    - Clock never synced: no time; the server stamps it on receipt, 'uncertain'.
    """
    out = {k: v for k, v in sample.items() if k not in ('ticks', 'epoch')}
    if sample['epoch'] is not None:
        out['sampled_at'] = iso_utc(sample['epoch'])
        out['time_quality'] = 'synced'
    elif now_epoch is not None:
        age_s = ticks_diff(now_ticks, sample['ticks']) // 1000
        out['sampled_at'] = iso_utc(now_epoch - age_s)
        out['time_quality'] = 'uncertain'
    else:
        out['time_quality'] = 'uncertain'
    return out
