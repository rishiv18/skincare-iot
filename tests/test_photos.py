import io

from PIL import Image


def jpeg(w=48, h=60):
    buf = io.BytesIO()
    Image.new('RGB', (w, h), (200, 170, 150)).save(buf, 'JPEG')
    return buf.getvalue()


def a_session(client):
    p = client.post('/api/products', json={'name': 'Day Cream', 'category': 'Moisturiser'}).json()
    client.post('/api/bottles', json={'product_id': p['id']})
    return client.post('/api/sessions', json={'routine': 'AM', 'event_id': 'e-photo'}).json()['session']['session_id']


def upload(client, sid, kind, data):
    return client.post(f'/api/sessions/{sid}/photos/{kind}', content=data,
                       headers={'Content-Type': 'image/jpeg'}, params={'quality': '{"yaw": 0.02}'})


def test_before_after_saved_listed_served_and_replaced(client, env):
    sid = a_session(client)
    r = upload(client, sid, 'before', jpeg())
    assert r.status_code == 200 and r.json()['kind'] == 'before'
    assert upload(client, sid, 'after', jpeg()).status_code == 200
    assert upload(client, sid, 'before', jpeg(64, 80)).status_code == 200          # retake replaces it
    listed = client.get('/api/photos').json()
    assert listed['enabled'] and sorted(p['kind'] for p in listed['photos']) == ['after', 'before']
    pair = client.get(f'/api/sessions/{sid}/photos').json()
    img = client.get(pair['before']['url'])
    assert img.status_code == 200 and img.headers['content-type'] == 'image/jpeg'
    assert Image.open(io.BytesIO(img.content)).size == (64, 80)
    assert (env.parent / 'face_photos').is_dir()


def test_photos_need_the_key_and_a_real_jpeg(client, env):
    sid = a_session(client)
    assert upload(client, sid, 'before', b'not an image').status_code == 422
    assert upload(client, sid, 'sideways', jpeg()).status_code == 422
    assert upload(client, 'nope', 'before', jpeg()).status_code == 404
    pid = upload(client, sid, 'before', jpeg()).json()['id']
    assert client.get(f'/api/photos/{pid}.jpg', headers={'X-API-Key': 'wrong'}).status_code == 401


def test_turning_photos_off_and_deleting(client, env):
    sid = a_session(client)
    pid = upload(client, sid, 'before', jpeg()).json()['id']
    assert client.put('/api/photos/settings', json={'enabled': False}).json() == {'enabled': False}
    assert upload(client, sid, 'after', jpeg()).status_code == 409
    assert client.delete(f'/api/photos/{pid}').status_code == 200
    assert client.get(f'/api/photos/{pid}.jpg').status_code == 404
    assert not list((env.parent / 'face_photos').glob('*.jpg'))
