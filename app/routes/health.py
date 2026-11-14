from fastapi import APIRouter, Depends

from app import clock
from app.auth import require_key

router = APIRouter()


@router.get('/api/health/auth', dependencies=[Depends(require_key)])
def health_auth():
    return {'ok': True, 'server_time': clock.iso(clock.utcnow())}
