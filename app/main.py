"""
WattTipid API
"""

import logging
from typing import Any, Dict
from fastapi import (
    FastAPI,
    Response,
    Request,
    status,
)
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler

from app.routers import (
    auth,
    energy,
    dashboard,
    user_settings,
    agent,
    saving_tips,
    contact,
    admin_users,
    admin_content,
    content,
    admin_reference,
    admin_households,
    reference,
    admin_reports,
    admin_system,
    system,
    support,
    admin_support,
    bills,
    household,
    conversations,
    challenges,
    subscriptions,
    checkout,
)
from app.database.redis import redis_client
from app.middleware.rate_limit import RateLimitMiddleware
from app.core.config import CORS_ORIGINS, ENV
from app.core.logging_config import setup_logging
from app.middleware.logging_middleware import LoggingContextMiddleware

setup_logging()
logger = logging.getLogger(__name__)

is_dev = ENV == "dev"

_docs_config: Dict[str, Any] = (
    {
        "docs_url": "/docs",
        "redoc_url": "/redoc",
        "openapi_url": "/openapi.json",
    }
    if is_dev
    else {
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
    }
)

app = FastAPI(
    title="WattTipid API",
    description="WattTipid Agentic AI API",
    **_docs_config,
)

app.include_router(auth.router)
app.include_router(energy.router)
app.include_router(dashboard.router)
app.include_router(user_settings.router)
app.include_router(household.router)
app.include_router(agent.router)
app.include_router(saving_tips.router)
app.include_router(contact.router)
app.include_router(admin_users.router)
app.include_router(admin_content.router)
app.include_router(content.router)
app.include_router(admin_reference.router)
app.include_router(admin_households.router)
app.include_router(reference.router)
app.include_router(checkout.router)
app.include_router(admin_reports.router)
app.include_router(admin_system.router)
app.include_router(system.router)
app.include_router(support.router)
app.include_router(admin_support.router)
app.include_router(bills.router)
app.include_router(conversations.router)
app.include_router(challenges.router)
app.include_router(subscriptions.router)
app.include_router(subscriptions.admin_router)


# LoggingContextMiddleware wraps RateLimitMiddleware
# to ensure logging context is set during its execution
app.add_middleware(RateLimitMiddleware)
app.add_middleware(LoggingContextMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    if request.url.path.rstrip("/") == "/auth/password-reset/confirm":
        # The default FastAPI response can include the code or password verbatim.
        return JSONResponse(
            status_code=422,
            content={"detail": [
                {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
                for error in exc.errors()
            ]},
        )
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """
    Global handler for unexpected server exceptions.
    """
    logger.exception(
        "Unhandled server error occurred during %s %s %s",
        request.method,
        request.url.path,
        str(exc),
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal Server Error"},
    )


@app.get("/health")
async def health_check(response: Response):
    """Check the health of the API"""
    try:
        await redis_client.ping()
        return {"status": "healthy", "redis": "connected"}
    except Exception as e:  # pylint: disable=broad-except
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unhealthy", "error": str(e)}
