"""
Authentication dependencies
"""

from jose import jwt

from fastapi import Request, HTTPException, status, Depends
from app.core.config import JWT_SECRET, JWT_ALGORITHM
from app.database.models import UserRole
from app.database.redis import redis_client
from app.schemas.auth import User
from app.core.logging_config import bind_user_context
from app.dependencies.repositories import get_user_repository
from app.repositories.user import UserRepository


async def get_current_user(
    request: Request,
    user_repo: UserRepository = Depends(get_user_repository),
) -> User:
    """
    Get current user from HttpOnly access_token cookie
    """
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user_id = payload.get("sub")
        if not user_id:
            raise ValueError("sub is missing")
        bind_user_context(user_id)

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid token: {e}",
        ) from e

    cache_key = f"user:{user_id}"

    # 1. Check Redis
    cached_user = await redis_client.get(cache_key)
    if cached_user:
        user = User.model_validate_json(cached_user)
    else:
        # 2. Redis miss -> MongoDB
        user_db = user_repo.get_by_id(user_id)
        if not user_db:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )

        user = User(
            id=user_db.id,
            email=user_db.email,
            password=user_db.password,
            first_name=user_db.first_name,
            last_name=user_db.last_name,
            is_active=user_db.is_active,
            role=user_db.role,
            barangay_city=user_db.barangay_city,
            created_at=user_db.created_at,
        )

        # 3. Store in Redis for 15 minutes
        await redis_client.set(cache_key, user.model_dump_json(), ex=900)

    # Suspended accounts lose access immediately (admin actions clear the cache)
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been suspended",
        )

    return user


async def get_current_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Allow the request only for an active admin account
    """
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return current_user
