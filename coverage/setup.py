"""One-off download of the tracking library and models, so the demo runs offline afterwards.

    python coverage/setup.py

Fetches @mediapipe/tasks-vision (the browser bundle and its WebAssembly) into coverage/vendor/ and the face and
hand landmarker models into coverage/models/. Files already present are skipped.
"""
import io
import tarfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = '1.5.0'
TARBALL = f'https://registry.npmjs.org/@mediapipe/tasks-vision/-/tasks-vision-{VERSION}.tgz'
FROM_TARBALL = ['vision_bundle.mjs', 'wasm/vision_wasm_internal.js', 'wasm/vision_wasm_internal.wasm']
MODELS = {
    'face_landmarker.task': 'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task',
    'hand_landmarker.task': 'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task',
}


def fetch(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def main():
    vendor, models = HERE / 'vendor', HERE / 'models'
    if all((vendor / f).exists() for f in FROM_TARBALL):
        print('Library already there')
    else:
        print(f'Downloading @mediapipe/tasks-vision {VERSION}…')
        with tarfile.open(fileobj=io.BytesIO(fetch(TARBALL)), mode='r:gz') as tar:
            for name in FROM_TARBALL:
                dest = vendor / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(tar.extractfile(f'package/{name}').read())
    models.mkdir(exist_ok=True)
    for name, url in MODELS.items():
        if (models / name).exists():
            print(f'{name} already there')
            continue
        print(f'Downloading {name}…')
        (models / name).write_bytes(fetch(url))
    print('Done. Start the demo with: python coverage/serve.py')


if __name__ == '__main__':
    main()
