"""Fixtures isoladas para testes do GeoLocate AI (SQLite + FAISS temp)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db.schema import ensure_schema
from app.db.session import create_db_engine
from app.ml.faiss_index import RegionFaissStore
import app.db.session as db_session_mod
import app.api.routes as routes_mod
import app.main as main_mod
import app.services.search as search_mod
import app.ingest.pipeline as pipe_mod


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    db_url = f"sqlite:///{db_path}"

    monkeypatch.setattr(settings, "database_url", db_url)
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "media_dir", tmp_path / "data" / "media")
    monkeypatch.setattr(settings, "faiss_dir", tmp_path / "data" / "faiss")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "data" / "uploads")
    monkeypatch.setattr(settings, "use_real_vision_models", False)
    monkeypatch.setattr(settings, "enable_ocr", False)
    monkeypatch.setattr(settings, "reranker_mode", "heuristic")
    monkeypatch.setattr(settings, "sync_execution", True)
    settings.ensure_dirs()

    test_engine = create_db_engine(db_url)
    ensure_schema(test_engine)
    from sqlalchemy.orm import sessionmaker

    TestSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    test_faiss = RegionFaissStore(base_dir=settings.faiss_dir)

    monkeypatch.setattr(db_session_mod, "engine", test_engine)
    monkeypatch.setattr(db_session_mod, "SessionLocal", TestSession)
    monkeypatch.setattr(main_mod, "engine", test_engine)
    monkeypatch.setattr(routes_mod, "SessionLocal", TestSession)
    monkeypatch.setattr(routes_mod, "faiss_store", test_faiss)
    monkeypatch.setattr(search_mod, "faiss_store", test_faiss)
    monkeypatch.setattr(pipe_mod, "faiss_store", test_faiss)

    yield {"engine": test_engine, "SessionLocal": TestSession, "faiss": test_faiss, "tmp_path": tmp_path}


@pytest.fixture()
def client(test_env):
    app = main_mod.create_app()
    with TestClient(app) as c:
        yield c
