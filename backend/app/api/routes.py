"""Endpoints REST: regiões, cobertura, busca visual, vizinhos e validação humana."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import resolve_project_path, settings
from app.db.models import (
    OsmBuilding,
    OsmRoad,
    PlaceGazetteer,
    ReferenceImage,
    Region,
    SearchCandidate,
    SearchJob,
)
from app.db.session import SessionLocal, get_db
from app.ml.faiss_index import faiss_store
from app.ml.reranker import haversine_meters
from app.services.geo import (
    build_roads_coverage_geojson,
    compute_region_analytics,
    search_place_gazetteer,
    strip_exif_and_save,
)
from app.services.search import execute_search_job

router = APIRouter()

DISCLAIMER_TEXT = (
    "Os scores de similaridade servem apenas para ordenação relativa dentro da região "
    "selecionada e NÃO representam probabilidade estatística de acerto. Todos os candidatos "
    "exigem revisão e validação humana."
)


class FeedbackRequest(BaseModel):
    candidate_id: int
    label: str = Field(pattern="^(confirmed|plausible|rejected)$")


def _run_search_in_background(job_id: str) -> None:
    with SessionLocal() as db:
        execute_search_job(db, job_id)


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    regions = db.scalars(select(Region)).all()
    faiss_counts = {r.slug: faiss_store.count(r.slug) for r in regions}
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.app_version,
        "device": settings.device,
        "reranker_mode": settings.reranker_mode,
        "qwen_vl_model": settings.qwen_vl_model,
        "faiss_vectors": faiss_counts,
    }


@router.get("/regions")
def list_regions(db: Session = Depends(get_db)) -> list[dict]:
    regions = db.scalars(select(Region).order_by(Region.id)).all()
    out: list[dict] = []
    for reg in regions:
        img_count = db.scalar(
            select(func.count(ReferenceImage.id)).where(ReferenceImage.region_id == reg.id)
        ) or 0
        road_count = db.scalar(
            select(func.count(OsmRoad.id)).where(OsmRoad.region_id == reg.id)
        ) or 0
        building_count = db.scalar(
            select(func.count(OsmBuilding.id)).where(OsmBuilding.region_id == reg.id)
        ) or 0
        gaz_count = db.scalar(
            select(func.count(PlaceGazetteer.id)).where(PlaceGazetteer.region_id == reg.id)
        ) or 0
        src_rows = db.execute(
            select(ReferenceImage.source, func.count(ReferenceImage.id))
            .where(ReferenceImage.region_id == reg.id)
            .group_by(ReferenceImage.source)
        ).all()
        out.append(
            {
                "id": reg.id,
                "slug": reg.slug,
                "name": reg.name,
                "city": reg.city,
                "state": reg.state,
                "country": reg.country,
                "bbox": [reg.min_lon, reg.min_lat, reg.max_lon, reg.max_lat],
                "boundary_geojson": json.loads(reg.boundary_geojson),
                "status": reg.status,
                "image_count": int(img_count),
                "faiss_count": faiss_store.count(reg.slug),
                "osm_roads_count": int(road_count),
                "osm_buildings_count": int(building_count),
                "gazetteer_count": int(gaz_count),
                "source_counts": {str(s): int(c) for s, c in src_rows},
            }
        )
    return out


@router.get("/regions/{slug}/analytics")
def region_analytics(slug: str, db: Session = Depends(get_db)) -> dict:
    region = db.scalar(select(Region).where(Region.slug == slug))
    if region is None:
        raise HTTPException(status_code=404, detail="Região não encontrada.")
    return compute_region_analytics(db, region)


@router.get("/regions/{slug}/roads")
def region_roads(slug: str, limit: int = 20000, db: Session = Depends(get_db)) -> dict:
    region = db.scalar(select(Region).where(Region.slug == slug))
    if region is None:
        raise HTTPException(status_code=404, detail="Região não encontrada.")
    return build_roads_coverage_geojson(db, region, limit=limit)


@router.get("/regions/{slug}/coverage")
def region_coverage(slug: str, limit: int = 8000, db: Session = Depends(get_db)) -> dict:
    region = db.scalar(select(Region).where(Region.slug == slug))
    if region is None:
        raise HTTPException(status_code=404, detail="Região não encontrada.")
    rows = db.scalars(
        select(ReferenceImage)
        .where(ReferenceImage.region_id == region.id)
        .limit(min(limit, 15000))
    ).all()
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [r.lon, r.lat]},
            "properties": {
                "id": r.id,
                "source": r.source,
                "heading_deg": r.heading_deg,
                "title": r.title,
                "ocr_text": r.ocr_text,
                "address_hint": r.address_hint,
                "attribution": r.attribution,
            },
        }
        for r in rows
    ]
    return {"type": "FeatureCollection", "features": features}


@router.get("/gazetteer/search")
def search_gazetteer(
    q: str,
    region_slug: str = settings.default_region_slug,
    limit: int = 12,
    db: Session = Depends(get_db),
) -> dict:
    region = db.scalar(select(Region).where(Region.slug == region_slug))
    if region is None:
        raise HTTPException(status_code=404, detail="Região não encontrada.")
    hits = search_place_gazetteer(db, region.id, q, limit=min(max(limit, 1), 30))
    return {"region_slug": region.slug, "query": q, "results": hits}


@router.post("/search")
async def create_search(
    background_tasks: BackgroundTasks,
    image: UploadFile = File(...),
    region_slug: str = Form(default=settings.default_region_slug),
    polygon_geojson: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> dict:
    region = db.scalar(select(Region).where(Region.slug == region_slug))
    if region is None:
        raise HTTPException(status_code=404, detail=f"Região '{region_slug}' não encontrada.")

    if polygon_geojson:
        try:
            parsed = json.loads(polygon_geojson)
            if parsed.get("type") == "Feature":
                parsed = parsed.get("geometry", {})
            if parsed.get("type") not in ("Polygon", "MultiPolygon"):
                raise ValueError("GeoJSON deve ser Polygon ou MultiPolygon.")
            polygon_geojson = json.dumps(parsed)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Polígono inválido: {exc}") from exc

    raw_bytes = await image.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Arquivo de imagem vazio.")

    settings.ensure_dirs()
    job_id = uuid.uuid4().hex
    query_path = Path(settings.upload_dir) / f"{job_id}.jpg"
    try:
        saved_path, img_hash = strip_exif_and_save(raw_bytes, query_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Imagem inválida: {exc}") from exc

    job = SearchJob(
        id=job_id,
        region_id=region.id,
        query_polygon_geojson=polygon_geojson,
        query_image_path=str(saved_path),
        query_image_hash=img_hash,
        status="queued",
        stage_detail="Na fila para extração visual",
    )
    db.add(job)
    db.commit()

    if settings.sync_execution:
        background_tasks.add_task(_run_search_in_background, job_id)
    else:
        from app.workers.celery_app import task_run_search_job

        task_run_search_job.delay(job_id)

    return {"job_id": job_id, "status": job.status, "region_slug": region.slug}


@router.get("/search/{job_id}")
def get_search(job_id: str, db: Session = Depends(get_db)) -> dict:
    job = db.scalar(
        select(SearchJob)
        .options(joinedload(SearchJob.candidates).joinedload(SearchCandidate.reference_image))
        .where(SearchJob.id == job_id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job de busca não encontrado.")

    ordered = sorted(job.candidates, key=lambda c: c.rank)
    return {
        "job_id": job.id,
        "status": job.status,
        "stage_detail": job.stage_detail,
        "error_message": job.error_message,
        "disclaimer": DISCLAIMER_TEXT,
        "query_image_url": f"/api/media/query/{job.id}",
        "query_ocr_text": job.query_ocr_text,
        "gazetteer_hits": json.loads(job.gazetteer_hits_json or "[]"),
        "total_candidates_scanned": job.total_candidates_scanned,
        "reranker_used": job.reranker_used,
        "latency_ms": job.latency_ms,
        "candidates": [
            {
                "id": c.id,
                "rank": c.rank,
                "reference_image_id": c.reference_image_id,
                "lat": c.reference_image.lat,
                "lon": c.reference_image.lon,
                "heading_deg": c.reference_image.heading_deg,
                "address": c.address,
                "vector_score": c.vector_score,
                "rerank_score": c.rerank_score,
                "final_score": c.final_score,
                "cluster_size": c.cluster_size,
                "shared_elements": json.loads(c.shared_elements_json or "[]"),
                "rationale": c.rationale,
                "human_label": c.human_label,
                "source": c.reference_image.source,
                "title": c.reference_image.title,
                "ocr_text": c.reference_image.ocr_text,
                "captured_at": c.reference_image.captured_at.isoformat()
                if c.reference_image.captured_at
                else None,
                "license_code": c.reference_image.license_code,
                "attribution": c.reference_image.attribution,
                "image_url": f"/api/media/reference/{c.reference_image_id}",
                "sequence_id": c.reference_image.sequence_id,
            }
            for c in ordered
        ],
    }


@router.get("/candidates/{image_id}/neighbors")
def candidate_neighbors(image_id: int, radius_m: float = 120.0, db: Session = Depends(get_db)) -> dict:
    ref = db.get(ReferenceImage, image_id)
    if ref is None:
        raise HTTPException(status_code=404, detail="Imagem de referência não encontrada.")

    nearby = db.scalars(
        select(ReferenceImage).where(
            ReferenceImage.region_id == ref.region_id,
            ReferenceImage.lat.between(ref.lat - 0.002, ref.lat + 0.002),
            ReferenceImage.lon.between(ref.lon - 0.002, ref.lon + 0.002),
        )
    ).all()

    neighbors = []
    for item in nearby:
        dist = haversine_meters(ref.lat, ref.lon, item.lat, item.lon)
        if dist <= radius_m or (ref.sequence_id and item.sequence_id == ref.sequence_id):
            neighbors.append(
                {
                    "reference_image_id": item.id,
                    "lat": item.lat,
                    "lon": item.lon,
                    "heading_deg": item.heading_deg,
                    "distance_m": round(dist, 1),
                    "source": item.source,
                    "title": item.title,
                    "attribution": item.attribution,
                    "image_url": f"/api/media/reference/{item.id}",
                    "is_current": item.id == ref.id,
                }
            )
    neighbors.sort(key=lambda x: x["distance_m"])
    return {"reference_image_id": image_id, "neighbors": neighbors[:12]}


@router.post("/search/{job_id}/feedback")
def submit_feedback(job_id: str, body: FeedbackRequest, db: Session = Depends(get_db)) -> dict:
    cand = db.scalar(
        select(SearchCandidate).where(
            SearchCandidate.id == body.candidate_id,
            SearchCandidate.job_id == job_id,
        )
    )
    if cand is None:
        raise HTTPException(status_code=404, detail="Candidato não encontrado para este job.")
    cand.human_label = body.label
    db.commit()
    return {"candidate_id": cand.id, "human_label": cand.human_label}


@router.get("/media/reference/{image_id}")
def get_reference_media(image_id: int, db: Session = Depends(get_db)) -> FileResponse:
    ref = db.get(ReferenceImage, image_id)
    if ref is None:
        raise HTTPException(status_code=404, detail="Imagem não encontrada.")
    resolved = resolve_project_path(ref.storage_path)
    if not resolved.exists():
        raise HTTPException(status_code=404, detail="Arquivo de imagem não encontrado no disco.")
    return FileResponse(resolved, media_type="image/jpeg")


@router.get("/media/query/{job_id}")
def get_query_media(job_id: str, db: Session = Depends(get_db)) -> FileResponse:
    job = db.get(SearchJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job da consulta não encontrado.")
    resolved = resolve_project_path(job.query_image_path)
    if not resolved.exists():
        raise HTTPException(status_code=404, detail="Imagem da consulta não encontrada.")
    return FileResponse(resolved, media_type="image/jpeg")
