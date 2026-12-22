from tests.conftest import query


def sample(i, **kw):
    s = {'sample_id': f'dev1-boot-{i}', 'seq': i, 'sampled_at': f'2026-11-14T10:0{i}:00+00:00',
         'temperature': 21.5, 'humidity': 50.0, 'time_quality': 'synced'}
    s.update(kw)
    return s


def test_legacy_reading_saved(client, env):
    r = client.post('/readings', json={'device_id': 'dev1', 'temperature': 22.1, 'humidity': 48.0})
    assert r.status_code == 200 and r.json()['saved'] is True
    row = query(env, 'SELECT * FROM readings')[0]
    assert row['time_quality'] == 'server'
    assert row['sampled_at'] == row['received_at'] == row['timestamp']


def test_legacy_reading_requires_key(client):
    r = client.post('/readings', json={'device_id': 'dev1', 'temperature': 22.1, 'humidity': 48.0},
                    headers={'X-API-Key': 'bad'})
    assert r.status_code == 401


def test_batch_dedupes(client, env):
    body = {'device_id': 'dev1', 'samples': [sample(i) for i in range(3)]}
    assert {k: v for k, v in (client.post('/api/readings/batch', json=body).json()).items() if k != 'power'} == {'saved': 3, 'duplicates': 0}
    assert {k: v for k, v in (client.post('/api/readings/batch', json=body).json()).items() if k != 'power'} == {'saved': 0, 'duplicates': 3}
    rows = query(env, 'SELECT * FROM readings ORDER BY seq')
    assert len(rows) == 3
    assert rows[0]['sampled_at'] == '2026-11-14T10:00:00+00:00'
    assert rows[0]['timestamp'] == rows[0]['received_at'] != rows[0]['sampled_at']


def test_batch_null_time_is_uncertain(client, env):
    body = {'device_id': 'dev1', 'samples': [sample(0, sampled_at=None, time_quality='synced')]}
    client.post('/api/readings/batch', json=body)
    row = query(env, 'SELECT * FROM readings')[0]
    assert row['time_quality'] == 'uncertain'
    assert row['sampled_at'] == row['received_at']


def test_batch_rejects_501(client):
    body = {'device_id': 'dev1', 'samples': [sample(i) for i in range(501)]}
    assert client.post('/api/readings/batch', json=body).status_code == 422


def test_batch_rejects_out_of_range_humidity(client):
    body = {'device_id': 'dev1', 'samples': [sample(0, humidity=101)]}
    assert client.post('/api/readings/batch', json=body).status_code == 422
