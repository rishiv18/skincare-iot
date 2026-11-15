from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import REPO, get_settings
from app.db import init_db
from app.routes import catalogue, dock, health, ingest, plans, sessions

STATIC = REPO / 'static'
DOCK_PATHS = {'/readings', '/api/readings/batch', '/api/scans', '/api/dock/cue'}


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

    for module in (health, ingest, catalogue, plans, sessions, dock):
        app.include_router(module.router)

    @app.get('/')
    def home():
        return FileResponse(STATIC / 'index.html', headers={'Cache-Control': 'no-store'})

    app.mount('/static', StaticFiles(directory=STATIC), name='static')
    return app
