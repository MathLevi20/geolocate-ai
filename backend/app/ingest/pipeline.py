"""Pipeline unificado de ingestão incremental: dedup, projeção 360°, GPU embeddings e FAISS."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import resolve_project_path, settings
from app.db.models import ReferenceImage, Region
from app.ingest.mapillary import IngestCandidate
from app.ingest.pano import extract_pano_views
from app.ml.embeddings import vision_extractor
from app.ml.faiss_index import faiss_store
from app.ml.ocr import ocr_extractor
from app.ml.reranker import haversine_meters, heading_diff_deg
from app.services.geo import estimate_image_quality, strip_exif_and_save

logger = logging.getLogger(__name__)


def is_space_angular_duplicate(
    cand: IngestCandidate,
    existing_points: list[tuple[float, float, float | None]],
    min_distance_m: float = 6.0,
    heading_tol_deg: float = 20.0,
) -> bool:
    for elat, elon, ehead in existing_points:
        dist = haversine_meters(cand.lat, cand.lon, elat, elon)
        if cand.heading_deg is None or ehead is None:
            if dist < min(min_distance_m, 2.5):
                return True
        elif dist < min_distance_m and heading_diff_deg(cand.heading_deg, ehead) < heading_tol_deg:
            return True
    return False


def _flush_chunk_to_db_and_faiss(
    db: Session,
    region: Region,
    accepted_records: list[tuple[ReferenceImage, Path]],
) -> int:
    if not accepted_records:
        return 0
    db.flush()
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        ids = [r.id for r, _ in accepted_records]
        db.execute(
            text(
                """
                UPDATE reference_images
                SET geom = ST_SetSRID(ST_MakePoint(lon, lat), 4326)
                WHERE id = ANY(:ids)
                """
            ),
            {"ids": ids},
        )

    batch_size = 16
    all_ids: list[int] = []
    all_vecs: list[np.ndarray] = []
    for start in range(0, len(accepted_records), batch_size):
        chunk = accepted_records[start : start + batch_size]
        vecs = vision_extractor.extract_batch([p for _, p in chunk])
        for idx, (ref, _) in enumerate(chunk):
            ref.indexed_in_faiss = True
            all_ids.append(ref.id)
            all_vecs.append(vecs[idx])

    db.commit()
    matrix = np.stack(all_vecs, axis=0)
    faiss_store.add_vectors(region.slug, all_ids, matrix)
    return len(accepted_records)


def ingest_candidates(
    db: Session,
    region: Region,
    candidates: list[IngestCandidate],
    dedup_distance_m: float = 6.0,
    min_quality: float = 0.15,
    chunk_commit_size: int = 48,
) -> dict[str, int]:
    """Baixa/salva imagens válidas, expande panoramas 360°, deduplica e indexa incrementalmente."""
    settings.ensure_dirs()
    existing_rows = db.execute(
        select(
            ReferenceImage.source,
            ReferenceImage.external_id,
            ReferenceImage.lat,
            ReferenceImage.lon,
            ReferenceImage.heading_deg,
        ).where(ReferenceImage.region_id == region.id)
    ).all()

    seen_keys = {(r[0], r[1]) for r in existing_rows}
    existing_points = [(float(r[2]), float(r[3]), r[4]) for r in existing_rows]

    accepted_records: list[tuple[ReferenceImage, Path]] = []
    total_ingested = 0
    skipped_dup = 0
    skipped_quality = 0
    failed_download = 0

    with httpx.Client(
        timeout=20.0,
        headers={"User-Agent": "GeoLocateAI/0.1 (https://spearhead.local; contact@spearhead.local)"},
    ) as client:
        for cand in candidates:
            base_key = (cand.source, cand.external_id)
            if not cand.is_equirectangular and base_key in seen_keys:
                skipped_dup += 1
                continue
            if not cand.is_equirectangular and is_space_angular_duplicate(
                cand, existing_points, min_distance_m=dedup_distance_m
            ):
                skipped_dup += 1
                continue

            try:
                if cand.local_file_path:
                    raw_bytes = Path(cand.local_file_path).read_bytes()
                elif cand.image_url:
                    resp = client.get(cand.image_url, follow_redirects=True)
                    resp.raise_for_status()
                    raw_bytes = resp.content
                else:
                    failed_download += 1
                    continue
            except Exception as exc:
                logger.debug("Falha ao obter imagem %s: %s", base_key, exc)
                failed_download += 1
                continue

            dest_dir = (Path(settings.media_dir) / region.slug / cand.source).resolve()
            dest_dir.mkdir(parents=True, exist_ok=True)
            safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in cand.external_id)

            if cand.is_equirectangular:
                sub_items = [
                    (f"{cand.external_id}_yaw{yaw}", eff_h, view_bytes, True)
                    for yaw, eff_h, view_bytes in extract_pano_views(raw_bytes, cand.heading_deg)
                ]
            else:
                sub_items = [(cand.external_id, cand.heading_deg, raw_bytes, cand.is_pano_crop)]

            for ext_id, eff_heading, payload_bytes, is_crop in sub_items:
                sub_key = (cand.source, ext_id)
                if sub_key in seen_keys:
                    skipped_dup += 1
                    continue
                sub_cand = IngestCandidate(
                    source=cand.source,
                    external_id=ext_id,
                    lat=cand.lat,
                    lon=cand.lon,
                    heading_deg=eff_heading,
                    sequence_id=cand.sequence_id,
                    sequence_index=cand.sequence_index,
                    captured_at=cand.captured_at,
                    license_code=cand.license_code,
                    attribution=cand.attribution,
                    title=cand.title,
                    image_url=cand.image_url,
                )
                if is_space_angular_duplicate(sub_cand, existing_points, min_distance_m=dedup_distance_m):
                    skipped_dup += 1
                    continue

                safe_sub = "".join(c if c.isalnum() or c in "-_" else "_" for c in ext_id)
                dest_path = (dest_dir / f"{safe_sub}.jpg").resolve()
                strip_exif_and_save(payload_bytes, dest_path)

                q_score = estimate_image_quality(dest_path)
                if q_score < min_quality:
                    dest_path.unlink(missing_ok=True)
                    skipped_quality += 1
                    continue

                ocr_txt = ocr_extractor.extract_text(dest_path)
                ref = ReferenceImage(
                    region_id=region.id,
                    source=cand.source,
                    external_id=ext_id,
                    sequence_id=cand.sequence_id,
                    sequence_index=cand.sequence_index,
                    lat=cand.lat,
                    lon=cand.lon,
                    heading_deg=eff_heading,
                    fov_deg=90.0 if is_crop else None,
                    is_pano_crop=is_crop,
                    captured_at=cand.captured_at,
                    license_code=cand.license_code,
                    attribution=cand.attribution,
                    title=cand.title,
                    storage_path=str(dest_path),
                    source_url=cand.image_url,
                    quality_score=q_score,
                    ocr_text=ocr_txt or None,
                    address_hint=cand.address_hint,
                    indexed_in_faiss=False,
                )
                db.add(ref)
                seen_keys.add(sub_key)
                existing_points.append((cand.lat, cand.lon, eff_heading))
                accepted_records.append((ref, dest_path))

                if len(accepted_records) >= chunk_commit_size:
                    total_ingested += _flush_chunk_to_db_and_faiss(db, region, accepted_records)
                    accepted_records.clear()

    total_ingested += _flush_chunk_to_db_and_faiss(db, region, accepted_records)
    if total_ingested == 0:
        db.commit()

    return {
        "ingested": total_ingested,
        "skipped_dup": skipped_dup,
        "skipped_quality": skipped_quality,
        "failed_download": failed_download,
    }


def rebuild_region_faiss_index(db: Session, region: Region) -> int:
    """Reconstrói integralmente o índice FAISS de uma região a partir do banco."""
    refs = db.scalars(
        select(ReferenceImage)
        .where(ReferenceImage.region_id == region.id)
        .order_by(ReferenceImage.id)
    ).all()
    valid_refs = [r for r in refs if resolve_project_path(r.storage_path).exists()]
    if not valid_refs:
        return 0

    all_ids: list[int] = []
    all_vecs: list[np.ndarray] = []
    batch_size = 16
    for start in range(0, len(valid_refs), batch_size):
        chunk = valid_refs[start : start + batch_size]
        vecs = vision_extractor.extract_batch([resolve_project_path(r.storage_path) for r in chunk])
        for i, ref in enumerate(chunk):
            ref.indexed_in_faiss = True
            all_ids.append(ref.id)
            all_vecs.append(vecs[i])
    db.commit()

    matrix = np.stack(all_vecs, axis=0)
    return faiss_store.build_and_save(region.slug, all_ids, matrix)
