"""
Rate limit middleware
"""

from starlette.middleware.base import BaseHTTPMiddleware
from fastapi import Request
from fastapi.responses import JSONResponse
from jose import JWTError

from app.core.config import JWT_SECRET
from app.core.security import decode_access_token
from app.database.redis import redis_client


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Give verified sessions their own budget and rate-limit public entry by IP."""

    REQUEST_LIMIT = 100
    WINDOW = 60

    @staticmethod
    def _request_key(request: Request) -> str:
        ip = request.client.host if request.client else "unknown"
        ip_key = f"rate:ip:{ip}"
        path = request.url.path.rstrip("/")
        # Authentication actions and contact submissions keep the IP limit even
        # when a caller sends a signed session cookie.
        if (path.startswith("/auth/") and path != "/auth/me") or path == "/contact":
            return ip_key

        token = request.cookies.get("access_token")
        if not token or not JWT_SECRET:
            return ip_key

        try:
            claims = decode_access_token(token)
        except JWTError:
            return ip_key

        subject = claims.get("sub")
        if isinstance(subject, str) and subject and claims.get("exp") is not None:
            return f"rate:request:account:{subject}"
        return ip_key

    async def dispatch(self, request: Request, call_next):
        key = self._request_key(request)
        count = await redis_client.incr(key)

        if count == 1:
            await redis_client.expire(key, self.WINDOW)

        if count > self.REQUEST_LIMIT:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests"},
            )

        return await call_next(request)
