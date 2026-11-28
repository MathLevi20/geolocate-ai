"""Aplicação Celery e tarefas assíncronas de busca e ingestão."""

from __future__ import annotations

from celery import Celery

from app.config import settings
from app.db.session import SessionLocal
from app.services.search import execute_search_job

celery_app = Celery(
    "geolocate_ai",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
)


@celery_app.task(name="geolocate.run_search_job")
def task_run_search_job(job_id: str) -> str:
    with SessionLocal() as db:
        job = execute_search_job(db, job_id)
        return job.status
