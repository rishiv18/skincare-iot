def test_index_served_no_store(client):
    r = client.get('/')
    assert r.status_code == 200
    assert r.headers['cache-control'] == 'no-store'
    assert '/static/app.js' in r.text and '/static/app.css' in r.text


def test_static_assets_served(client):
    assert client.get('/static/app.js').status_code == 200
    assert client.get('/static/app.css').status_code == 200


def test_word_tracker_js():
    """The live-camera word tracker (static/tracker.js) is tested with node."""
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    node = shutil.which('node')
    if not node:
        pytest.skip('node not installed')
    test = Path(__file__).parent / 'js' / 'tracker.test.js'
    r = subprocess.run([node, str(test)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
