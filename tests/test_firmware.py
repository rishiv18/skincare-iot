"""Host tests for the hardware-independent parts of the MicroPython firmware."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'firmware'))

from sampleq import SampleQueue, iso_utc, make_sample, to_payload  # noqa: E402
from sht31 import SensorError, convert, crc8  # noqa: E402


def ticks_diff(a, b):
    return a - b


def test_crc8_matches_datasheet_example():
    # Sensirion SHT3x datasheet: CRC(0xBEEF) = 0x92
    assert crc8(b'\xbe\xef') == 0x92


def raw(t_word, h_word):
    t = t_word.to_bytes(2, 'big')
    h = h_word.to_bytes(2, 'big')
    return t + bytes([crc8(t)]) + h + bytes([crc8(h)])


def test_convert_scales_to_physical_units():
    assert convert(raw(0, 0)) == (-45.0, 0.0)
    assert convert(raw(65535, 65535)) == (130.0, 100.0)
    t, rh = convert(raw(0x6666, 0x8000))   # 0.4 and 0.5 of full scale
    assert t == pytest.approx(25.0, abs=0.01)
    assert rh == pytest.approx(50.0, abs=0.01)


def test_convert_rejects_bad_crc_and_short_reads():
    bad = bytearray(raw(0x6666, 0x8000))
    bad[2] ^= 0xFF
    with pytest.raises(SensorError):
        convert(bytes(bad))
    with pytest.raises(SensorError):
        convert(b'\x00\x00\x81')


def test_queue_drops_oldest_when_full_and_counts_it():
    q = SampleQueue(3)
    for i in range(5):
        q.push(i)
    assert q.items == [2, 3, 4]
    assert q.dropped == 2
    assert q.peek(2) == [2, 3]
    q.ack(2)
    assert q.items == [4]


def test_sample_ids_are_unique_per_boot_and_seq():
    a = make_sample('dev', 'b00t', 7, 21.5, 40.0, 1000)
    assert a['sample_id'] == 'dev-b00t-7'
    assert a['seq'] == 7


def test_iso_utc_format():
    assert iso_utc(0) == '1970-01-01T00:00:00+00:00'
    assert iso_utc(1_794_787_200) == '2026-11-16T00:00:00+00:00'


def test_payload_synced_sample_keeps_its_own_time():
    s = make_sample('dev', 'b', 1, 21.0, 40.0, ticks_ms=5000, epoch_s=1_794_787_200)
    p = to_payload(s, now_epoch=1_794_787_900, now_ticks=999_999, ticks_diff=ticks_diff)
    assert p == {'sample_id': 'dev-b-1', 'seq': 1, 'temperature': 21.0, 'humidity': 40.0,
                 'sampled_at': '2026-11-16T00:00:00+00:00', 'time_quality': 'synced'}


def test_payload_unsynced_sample_is_backdated_once_clock_syncs():
    s = make_sample('dev', 'b', 2, 21.0, 40.0, ticks_ms=10_000, epoch_s=None)
    p = to_payload(s, now_epoch=1_794_787_200, now_ticks=70_000, ticks_diff=ticks_diff)
    assert p['sampled_at'] == '2026-11-15T23:59:00+00:00'   # 60 s before "now"
    assert p['time_quality'] == 'uncertain'


def test_payload_without_any_clock_leaves_time_to_server():
    s = make_sample('dev', 'b', 3, 21.0, 40.0, ticks_ms=0)
    p = to_payload(s)
    assert 'sampled_at' not in p
    assert p['time_quality'] == 'uncertain'


def test_payload_is_accepted_by_the_batch_route(client):
    s1 = to_payload(make_sample('esp', 'b', 0, 21.0, 40.0, 0, epoch_s=1_794_787_200))
    s2 = to_payload(make_sample('esp', 'b', 1, 21.1, 40.1, 0))
    r = client.post('/api/readings/batch', json={'device_id': 'esp', 'samples': [s1, s2]})
    assert r.status_code == 200, r.text
    assert {k: v for k, v in (r.json()).items() if k != 'power'} == {'saved': 2, 'duplicates': 0}
    again = client.post('/api/readings/batch', json={'device_id': 'esp', 'samples': [s1]})
    assert {k: v for k, v in (again.json()).items() if k != 'power'} == {'saved': 0, 'duplicates': 1}


def ticks_add(a, b):
    return a + b


def test_next_due_keeps_a_fixed_grid_when_a_slot_runs_late():
    # Slot due at 0 actually finished at 4 s (blocked by an upload): next is still 5 s.
    from sampleq import next_due
    assert next_due(0, 4_000, 5_000, ticks_diff, ticks_add) == (5_000, 0)


def test_next_due_skips_and_counts_whole_missed_slots():
    from sampleq import next_due
    # Woke at 17 s for the slot due at 0: slots at 5 s and 10 s are gone, next is 15 s... already past,
    # so it runs immediately at 15 s with 2 missed.
    assert next_due(0, 17_000, 5_000, ticks_diff, ticks_add) == (15_000, 2)


def test_backoff_doubles_and_caps():
    from sampleq import backoff_s
    assert [backoff_s(n, 10, 120) for n in range(6)] == [10, 20, 40, 80, 120, 120]
