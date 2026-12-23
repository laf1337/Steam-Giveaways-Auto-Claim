"""FastAPI-приложение: REST API и веб-панель."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.api import accounts, claims, giveaways, health, settings
from app.api.deps import Services, build_services
from app.config import Settings, setup_logging

WEB_DIR = Path(__file__).parent / "web"

log = logging.getLogger(__name__)


class _RevalidatedFiles(StaticFiles):
    """Без Cache-Control браузер после обновления сервиса сочетает новую страницу со старым app.js из кэша."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    settings = Settings()
    if not settings.api_key:
        raise RuntimeError("API_KEY не задан: заполните его в .env")
    app.state.services = build_services(settings)
    app.state.services.db.open()
    app.state.services.db.init_db()
    yield
    app.state.services.close()


def create_app(services: Services | None = None) -> FastAPI:
    """services передают тесты; в обычном запуске всё собирается из окружения при старте."""
    app = FastAPI(title="Steam Giveaways", version="2.0.0", lifespan=None if services else _lifespan)
    if services:
        app.state.services = services

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Стандартный ответ FastAPI содержит поле input, то есть вернул бы присланный пароль
        details = [{"loc": error["loc"], "msg": error["msg"]} for error in exc.errors()]
        return JSONResponse({"detail": details}, status_code=400)

    @app.exception_handler(psycopg.OperationalError)
    @app.exception_handler(PoolTimeout)
    @app.exception_handler(RedisConnectionError)
    @app.exception_handler(RedisTimeoutError)
    async def storage_unavailable(_: Request, exc: Exception) -> JSONResponse:
        log.error("Хранилище недоступно: %s", type(exc).__name__)
        return JSONResponse({"detail": "База данных или Redis недоступны"}, status_code=503)

    for module in (health, giveaways, accounts, claims, settings):
        app.include_router(module.router)

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/panel", status_code=302)

    @app.get("/panel", include_in_schema=False)
    def panel() -> FileResponse:
        return FileResponse(
            WEB_DIR / "index.html",
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            },
        )

    app.mount("/static", _RevalidatedFiles(directory=WEB_DIR), name="static")
    return app


app = create_app()
