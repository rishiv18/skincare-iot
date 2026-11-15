def test_index_served_no_store(client):
    r = client.get('/')
    assert r.status_code == 200
    assert r.headers['cache-control'] == 'no-store'
    assert '/static/app.js' in r.text and '/static/app.css' in r.text


def test_static_assets_served(client):
    assert client.get('/static/app.js').status_code == 200
    assert client.get('/static/app.css').status_code == 200
