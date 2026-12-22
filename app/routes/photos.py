import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import photos
from app.auth import require_key
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])


@router.post('/api/sessions/{session_id}/photos/{kind}')
async def add_photo(session_id: str, kind: str, request: Request, quality: str | None = Query(default=None, max_length=500),
                    conn=Depends(get_conn)):
    """Raw JPEG body. 404 unknown session; 409 photos turned off; 422 bad image."""
    session = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
    if session is None:
        raise HTTPException(404, 'No such routine')
    if not photos.enabled(conn):
        raise HTTPException(409, 'Photos are turned off')
    try:
        q = json.loads(quality) if quality else None
        return photos.save(conn, request.app.state.settings, session, kind, await request.body(),
                           q if isinstance(q, dict) else None)
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(422, str(e))


@router.get('/api/photos')
def list_photos(days: int = Query(default=60, ge=1, le=400), conn=Depends(get_conn)):
    return {'enabled': photos.enabled(conn), 'photos': photos.listing(conn, days)}


@router.get('/api/sessions/{session_id}/photos')
def session_photos(session_id: str, conn=Depends(get_conn)):
    return photos.for_session(conn, session_id)


@router.get('/api/photos/{photo_id}.jpg')
def photo_file(photo_id: int, request: Request, conn=Depends(get_conn)):
    p = photos.path_of(conn, request.app.state.settings, photo_id)
    if p is None or not p.exists():
        raise HTTPException(404, 'No such photo')
    return FileResponse(p, media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=86400'})


@router.delete('/api/photos/{photo_id}')
def delete_photo(photo_id: int, request: Request, conn=Depends(get_conn)):
    if not photos.delete(conn, request.app.state.settings, photo_id):
        raise HTTPException(404, 'No such photo')
    return {'deleted': photo_id}


class PhotoSetting(BaseModel):
    enabled: bool


@router.put('/api/photos/settings')
def photo_settings(body: PhotoSetting, conn=Depends(get_conn)):
    photos.set_enabled(conn, body.enabled)
    return {'enabled': photos.enabled(conn)}
