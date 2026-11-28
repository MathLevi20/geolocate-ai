"""Ponto de entrada FastAPI do GeoLocate AI."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api.routes import router as api_router
from app.config import settings
from app.db.schema import ensure_schema
from app.db.session import engine


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.ensure_dirs()
    ensure_schema(engine)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Geolocalização visual em nível de rua e edifício (Piloto Teresina, PI)",
        lifespan=lifespan,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix="/api")
    return app


app = create_app()
