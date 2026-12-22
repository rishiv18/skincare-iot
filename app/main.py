from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import clock
from app.config import REPO, get_settings
from app.db import init_db
from app.routes import barcode, catalogue, dock, health, ingest, locations, photos, plans, scale, sessions

STATIC = REPO / 'static'
COVERAGE = (REPO / 'coverage').resolve()
COVERAGE_FILES = {'coverage.js', 'face_map.js'}
COVERAGE_TYPES = {'.js': 'text/javascript', '.mjs': 'text/javascript', '.wasm': 'application/wasm',
                  '.task': 'application/octet-stream'}
# Device routes, also served on the plain-HTTP port. /api/locations is the iPhone automation, which
# reaches this port over Tailscale (encrypted end to end), so it needs no certificate.
DOCK_PATHS = {'/readings', '/api/readings/batch', '/api/scans', '/api/dock/cue', '/api/weights/batch',
              '/api/usage', '/api/locations', '/api/scale/report'}


def create_app() -> FastAPI:
    settings = get_settings()
    init_db(settings.db_path, settings.led_positions)
    app = FastAPI(title='Skincare Dock')
    app.state.settings = settings

    if settings.dock_only:
        @app.middleware('http')
        async def dock_only(request: Request, call_next):
            if request.url.path not in DOCK_PATHS:
                return JSONResponse({'detail': 'This port only serves dock routes'}, status_code=403)
            return await call_next(request)

    # Every phone location request is logged with its result, because Shortcuts hides server replies:
    # a refused request (wrong key, bad body) still shows a plain checkmark on the phone.
    @app.middleware('http')
    async def log_locations(request: Request, call_next):
        if request.url.path != '/api/locations' or request.method != 'POST':
            return await call_next(request)
        body = await request.body()
        response = await call_next(request)
        sent, want = request.headers.get('x-api-key'), settings.api_key or ''
        headers = [k for k in request.headers.keys() if k not in ('host', 'content-length', 'accept', 'accept-encoding',
                                                                   'accept-language', 'user-agent', 'connection')]
        if sent is None:
            key_ok = f'MISSING (headers sent: {headers})'
        elif sent == want:
            key_ok = 'ok'
        elif sent.strip() == want:
            key_ok = 'has extra spaces/line breaks'
        else:   # never log the key itself, only how it differs
            same = next((i for i, (a, b) in enumerate(zip(sent, want)) if a != b), min(len(sent), len(want)))
            key_ok = f'WRONG (length {len(sent)}, expected {len(want)}, first {same} characters match)'
        line = (f"{clock.iso(clock.utcnow())}  {request.client.host if request.client else '?'}  "
                f"status {response.status_code}  key {key_ok}  "
                f"content-type {request.headers.get('content-type')}  body {body[:300]!r}\n")
        with open(Path(settings.db_path).parent / 'locations_requests.log', 'a', encoding='utf-8') as f:
            f.write(line.replace(settings.api_key or '<no key set>', '<key>'))
        return response

    for module in (health, ingest, catalogue, barcode, plans, sessions, dock, scale, locations, photos):
        app.include_router(module.router)

    @app.get('/')
    def home():
        return FileResponse(STATIC / 'index.html', headers={'Cache-Control': 'no-store'})

    # The hand-on-face tracker for the phone's Apply camera: only these files from coverage/ (the prototype's
    # own server and scripts stay private). vendor/ and models/ come from `python coverage/setup.py`.
    @app.get('/coverage-lib/{path:path}')
    def coverage_lib(path: str):
        target = (COVERAGE / path).resolve()
        allowed = path in COVERAGE_FILES or (target.parent in (COVERAGE / 'vendor', COVERAGE / 'vendor' / 'wasm',
                                                               COVERAGE / 'models'))
        if (not allowed or COVERAGE not in target.parents or not target.is_file()
                or target.suffix not in COVERAGE_TYPES):
            return JSONResponse({'detail': 'Not found'}, status_code=404)
        kind = COVERAGE_TYPES.get(target.suffix)
        return FileResponse(target, media_type=kind, headers={'Cache-Control': 'public, max-age=3600'})

    app.mount('/static', StaticFiles(directory=STATIC), name='static')
    return app
