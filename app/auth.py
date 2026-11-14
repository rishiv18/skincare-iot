import secrets

from fastapi import Header, HTTPException, Request

UNSET = 'SKINCARE_API_KEY is not set on the server'


def require_key(request: Request, x_api_key: str = Header(default='')) -> None:
    expected = request.app.state.settings.api_key
    if not expected:
        raise HTTPException(503, UNSET)
    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(401, 'Incorrect API key')
