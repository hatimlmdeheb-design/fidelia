import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import wallet
from app.api.v1 import auth, business, cards, crm, marketing, platform, platform_ops, public, stats, support, ai as ai_api
from app.core.config import settings
from app.core.db import db_healthcheck
from app.core.errors import install_error_handlers
from app.core.logging import setup_logging
from app.services import storage

log = logging.getLogger("app.http")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.validate_production()
    yield


def create_app() -> FastAPI:
    setup_logging(settings.LOG_LEVEL, json_logs=settings.ENV == "production")
    app = FastAPI(title=f"{settings.APP_NAME} API", version="0.1.0", lifespan=lifespan,
                  docs_url="/api/docs" if settings.ENV != "production" else None,
                  openapi_url="/api/openapi.json" if settings.ENV != "production" else None)
    install_error_handlers(app)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        t0 = time.perf_counter()
        response = await call_next(request)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/v1/") and request.method != "GET":
            response.headers.setdefault("Cache-Control", "no-store")
        log.info("request", extra={"rid": rid, "method": request.method, "path": request.url.path,
                                   "status": response.status_code, "ms": ms})
        return response

    v1 = "/api/v1"
    for r in (auth.router, platform.router, platform_ops.router, business.router, cards.router, crm.router,
              marketing.router, stats.router, public.router, support.router, ai_api.router):
        app.include_router(r, prefix=v1)
    app.include_router(wallet.router)
    from app.api.v1 import billing
    app.include_router(billing.router, prefix=v1)

    storage._root()
    app.mount("/media", StaticFiles(directory=settings.UPLOAD_DIR), name="media")

    @app.get("/api/health")
    def health():
        return {"status": "ok" if db_healthcheck() else "degraded"}

    return app


app = create_app()
