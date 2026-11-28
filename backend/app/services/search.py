"""Orquestrador do pipeline online de geolocalização (5 estágios)."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import resolve_project_path, settings
from app.db.models import ReferenceImage, Region, SearchCandidate, SearchJob
from app.ml.embeddings import vision_extractor
from app.ml.faiss_index import faiss_store
from app.ml.ocr import ocr_extractor
from app.ml.reranker import CandidateDraft, multimodal_reranker
from app.services.geo import (
    filter_candidate_ids_in_polygon,
    match_ocr_to_gazetteer,
    reverse_geocode_osm,
)

logger = logging.getLogger(__name__)


def execute_search_job(db: Session, job_id: str) -> SearchJob:
    """Executa busca visual completa: extração -> FAISS+PostGIS Top-100 -> Geo-NMS+VLM -> Top-10."""
    t0 = time.perf_counter()
    job = db.get(SearchJob, job_id)
    if job is None:
        raise ValueError(f"SearchJob {job_id} não encontrado.")

    region = db.get(Region, job.region_id)
    if region is None:
        job.status = "failed"
        job.error_message = "Região selecionada não encontrada."
        db.commit()
        return job

    try:
        # Estágio 1 & 2: Extração de características
        job.status = "extracting"
        job.stage_detail = "Extraindo embeddings DINOv2 + SigLIP e OCR auxiliar"
        db.commit()

        query_path = resolve_project_path(job.query_image_path)
        query_vec = vision_extractor.extract_one(query_path)
        query_ocr = ocr_extractor.extract_text(query_path)
        job.query_ocr_text = query_ocr or None
        gazetteer_hits = match_ocr_to_gazetteer(
            db, region.id, query_ocr, job.query_polygon_geojson, limit=8
        )
        job.gazetteer_hits_json = json.dumps(gazetteer_hits, ensure_ascii=False)

        # Estágio 3: Busca regional FAISS + filtro PostGIS
        job.status = "retrieving"
        job.stage_detail = f"Buscando até {settings.retrieval_top_k} candidatos em {region.name}"
        db.commit()

        has_sub_polygon = bool(job.query_polygon_geojson)
        fetch_k = settings.retrieval_top_k * 4 if has_sub_polygon else settings.retrieval_top_k
        raw_hits = faiss_store.search(region.slug, query_vec, top_k=fetch_k)

        if not raw_hits:
            job.status = "done"
            job.stage_detail = "Nenhuma imagem indexada encontrada nesta região"
            job.total_candidates_scanned = 0
            job.reranker_used = "none"
            job.latency_ms = int((time.perf_counter() - t0) * 1000)
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
            return job

        raw_ids = [img_id for img_id, _ in raw_hits]
        allowed_ids = filter_candidate_ids_in_polygon(
            db, region.id, raw_ids, job.query_polygon_geojson
        )
        filtered_hits = [(img_id, score) for img_id, score in raw_hits if img_id in allowed_ids]
        filtered_hits = filtered_hits[: settings.retrieval_top_k]

        if not filtered_hits:
            job.status = "done"
            job.stage_detail = "Sem candidatos indexados dentro do polígono delimitado"
            job.total_candidates_scanned = 0
            job.reranker_used = "none"
            job.latency_ms = int((time.perf_counter() - t0) * 1000)
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
            return job

        hit_ids = [img_id for img_id, _ in filtered_hits]
        score_map = {img_id: score for img_id, score in filtered_hits}
        ref_rows = db.scalars(select(ReferenceImage).where(ReferenceImage.id.in_(hit_ids))).all()
        ref_by_id = {r.id: r for r in ref_rows}

        drafts: list[CandidateDraft] = []
        for img_id, vscore in filtered_hits:
            ref = ref_by_id.get(img_id)
            if ref is None:
                continue
            addr = reverse_geocode_osm(
                db,
                region.id,
                ref.lat,
                ref.lon,
                fallback_hint=ref.address_hint or ref.title,
                city=region.city,
                state=region.state,
            )
            drafts.append(
                CandidateDraft(
                    reference_image_id=ref.id,
                    lat=ref.lat,
                    lon=ref.lon,
                    heading_deg=ref.heading_deg,
                    storage_path=str(resolve_project_path(ref.storage_path)),
                    ocr_text=ref.ocr_text,
                    title=ref.title,
                    address=addr,
                    vector_score=vscore,
                )
            )

        # Estágio 4: Re-ranking (Geo-NMS + Qwen3-VL)
        job.status = "reranking"
        job.stage_detail = f"Reclassificando {len(drafts)} candidatos com verificação multimodal"
        job.total_candidates_scanned = len(drafts)
        db.commit()

        top_candidates, reranker_used = multimodal_reranker.rerank(
            query_path=query_path,
            query_ocr=query_ocr,
            candidates=drafts,
            top_n=settings.final_top_k,
            gazetteer_hits=gazetteer_hits,
        )

        # Estágio 5: Persistência dos Top-10
        for rank, cand in enumerate(top_candidates, start=1):
            db.add(
                SearchCandidate(
                    job_id=job.id,
                    rank=rank,
                    reference_image_id=cand.reference_image_id,
                    vector_score=round(cand.vector_score, 4),
                    rerank_score=round(cand.rerank_score, 2),
                    final_score=round(cand.final_score, 2),
                    cluster_size=cand.cluster_size,
                    address=cand.address,
                    shared_elements_json=json.dumps(cand.shared_elements, ensure_ascii=False),
                    rationale=cand.rationale,
                )
            )

        job.status = "done"
        job.stage_detail = f"Concluído ({len(top_candidates)} candidatos selecionados)"
        job.reranker_used = reranker_used
        job.latency_ms = int((time.perf_counter() - t0) * 1000)
        job.completed_at = datetime.now(timezone.utc)
        db.commit()
        return job

    except Exception as exc:
        logger.exception("Erro ao processar SearchJob %s", job_id)
        db.rollback()
        job = db.get(SearchJob, job_id)
        if job is not None:
            job.status = "failed"
            job.error_message = str(exc)[:500]
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
        return job
