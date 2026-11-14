import json

from app.catalogue import resolve_tag
from app.db import connect
from tests.conftest import query


def new_bottle(client, name='Cleanser', led=None, **product):
    p = client.post('/api/products', json={'name': name, **product}).json()
    return client.post('/api/bottles', json={'product_id': p['id'], 'led_position': led})


def test_create_product_and_bottle(client):
    r = new_bottle(client, 'Hydrating Cleanser', led=0, brand='CeraVe', category='Cleanser')
    assert r.status_code == 200
    b = r.json()
    assert b['name'] == 'Hydrating Cleanser' and b['brand'] == 'CeraVe'
    assert b['led_position'] == 0 and b['status'] == 'active' and b['tag_uid'] is None
    products = client.get('/api/products').json()
    assert products[0]['bottles'][0]['bottle_id'] == b['bottle_id']


def test_product_name_required(client):
    assert client.post('/api/products', json={'name': ''}).status_code == 422


def test_led_position_out_of_range_422(client):
    assert new_bottle(client, led=5).status_code == 422
    assert new_bottle(client, led=-1).status_code == 422


def test_led_position_conflict_409(client):
    assert new_bottle(client, 'A', led=1).status_code == 200
    assert new_bottle(client, 'B', led=1).status_code == 409


def test_led_position_freed_when_finished(client):
    a = new_bottle(client, 'A', led=1).json()
    client.patch(f"/api/bottles/{a['bottle_id']}", json={'status': 'finished'})
    assert new_bottle(client, 'B', led=1).status_code == 200


def test_pair_tag_then_resolve(client, env):
    b = new_bottle(client, 'A').json()
    r = client.put(f"/api/bottles/{b['bottle_id']}/tag", json={'uid': '04 9a 6a 30'})
    assert r.status_code == 200 and r.json()['tag_uid'] == '04:9A:6A:30'
    conn = connect(str(env))
    assert resolve_tag(conn, '04:9A:6A:30')['bottle_id'] == b['bottle_id']
    assert resolve_tag(conn, '04:00:00:99') is None
    conn.close()


def test_invalid_uid_422(client):
    b = new_bottle(client, 'A').json()
    assert client.put(f"/api/bottles/{b['bottle_id']}/tag", json={'uid': 'xyz'}).status_code == 422


def test_repair_tag_moves_to_new_bottle(client, env):
    a = new_bottle(client, 'A').json()
    b = new_bottle(client, 'B').json()
    client.put(f"/api/bottles/{a['bottle_id']}/tag", json={'uid': '04:00:00:01'})
    client.put(f"/api/bottles/{b['bottle_id']}/tag", json={'uid': '04:00:00:01'})
    conn = connect(str(env))
    assert resolve_tag(conn, '04:00:00:01')['bottle_id'] == b['bottle_id']
    conn.close()
    open_a = query(env, 'SELECT * FROM tag_pairings WHERE bottle_id=? AND unpaired_at IS NULL', (a['bottle_id'],))
    assert open_a == []


def test_new_tag_replaces_bottles_old_tag(client, env):
    a = new_bottle(client, 'A').json()
    client.put(f"/api/bottles/{a['bottle_id']}/tag", json={'uid': '04:00:00:01'})
    client.put(f"/api/bottles/{a['bottle_id']}/tag", json={'uid': '04:00:00:02'})
    conn = connect(str(env))
    assert resolve_tag(conn, '04:00:00:01') is None
    assert resolve_tag(conn, '04:00:00:02')['bottle_id'] == a['bottle_id']
    conn.close()


def test_legacy_put_tags_creates_then_updates(client):
    r = client.put('/api/tags/04:00:00:07', json={'name': 'Toner', 'brand': 'X', 'category': 'Toner', 'routine': 'AM'})
    assert r.status_code == 200
    first = r.json()['bottle']
    r = client.put('/api/tags/04:00:00:07', json={'name': 'Toner 2', 'brand': 'X', 'category': 'Toner', 'routine': 'PM'})
    second = r.json()['bottle']
    assert second['bottle_id'] == first['bottle_id'] and second['name'] == 'Toner 2'
    assert len(client.get('/api/products').json()) == 1


def test_finishing_bottle_unpairs(client, env):
    a = new_bottle(client, 'A').json()
    client.put(f"/api/bottles/{a['bottle_id']}/tag", json={'uid': '04:00:00:01'})
    r = client.patch(f"/api/bottles/{a['bottle_id']}", json={'status': 'finished'})
    assert r.json()['status'] == 'finished' and r.json()['tag_uid'] is None
    conn = connect(str(env))
    assert resolve_tag(conn, '04:00:00:01') is None
    conn.close()


def test_user_overrides_recorded(client, env):
    p = client.post('/api/products', json={'name': 'A', 'brand': 'B'}).json()
    client.patch(f"/api/products/{p['id']}", json={'brand': 'C', 'size': '50 ml'})
    row = query(env, 'SELECT * FROM products WHERE id=?', (p['id'],))[0]
    assert row['brand'] == 'C' and row['size'] == '50 ml'
    assert set(json.loads(row['user_overrides'])) == {'brand', 'size'}


def test_unknown_bottle_404(client):
    assert client.patch('/api/bottles/999', json={'status': 'finished'}).status_code == 404


def test_history_keeps_bottle_at_capture(client, env):
    a = new_bottle(client, 'A').json()
    b = new_bottle(client, 'B').json()
    client.put(f"/api/bottles/{a['bottle_id']}/tag", json={'uid': '04:00:00:01'})
    conn = connect(str(env))
    conn.execute("INSERT INTO events(event_id, type, received_at, tag_uid, bottle_id) VALUES ('e1','nfc_idle','t','04:00:00:01',?)",
                 (a['bottle_id'],))
    conn.close()
    client.put(f"/api/bottles/{b['bottle_id']}/tag", json={'uid': '04:00:00:01'})
    assert query(env, "SELECT bottle_id FROM events WHERE event_id='e1'")[0][0] == a['bottle_id']
