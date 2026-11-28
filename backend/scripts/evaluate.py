"""Avaliação offline do GeoLocate AI (Recall@K a 25m/50m/100m e erro mediano)."""

from __future__ import annotations

import argparse
import json
import statistics
import uuid
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.config import settings
from app.db.models import Region, SearchJob
from app.db.schema import ensure_schema
from app.db.session import SessionLocal, engine
from app.ingest.local_folder import scan_local_folder
from app.ml.reranker import haversine_meters
from app.services.geo import strip_exif_and_save
from app.services.search import execute_search_job


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark offline Recall@K em Teresina")
    parser.add_argument("--eval-dir", type=Path, required=True, help="Pasta com fotos de teste + manifest.json ou EXIF")
    parser.add_argument("--region", default="teresina-centro-leste", help="Slug da região")
    args = parser.parse_args()

    ensure_schema(engine)
    items = scan_local_folder(args.eval_dir)
    if not items:
        raise SystemExit("Nenhuma imagem de avaliação com coordenadas encontrada.")

    with SessionLocal() as db:
        region = db.scalar(select(Region).where(Region.slug == args.region))
        if region is None:
            raise SystemExit(f"Região '{args.region}' não encontrada.")

        top1_errors: list[float] = []
        best10_errors: list[float] = []
        r1_25 = r1_50 = r1_100 = 0
        r10_25 = r10_50 = r10_100 = 0

        for item in items:
            job_id = f"eval-{uuid.uuid4().hex[:12]}"
            q_path = Path(settings.upload_dir) / f"{job_id}.jpg"
            raw = Path(item.local_file_path).read_bytes()
            saved, img_hash = strip_exif_and_save(raw, q_path)

            job = SearchJob(
                id=job_id,
                region_id=region.id,
                query_image_path=str(saved),
                query_image_hash=img_hash,
                status="queued",
            )
            db.add(job)
            db.commit()

            done_job = execute_search_job(db, job_id)
            cands = sorted(done_job.candidates, key=lambda c: c.rank)
            if not cands:
                continue

            dists = [
                haversine_meters(item.lat, item.lon, c.reference_image.lat, c.reference_image.lon)
                for c in cands
            ]
            d1 = dists[0]
            d_best = min(dists)
            top1_errors.append(d1)
            best10_errors.append(d_best)

            if d1 <= 25:
                r1_25 += 1
            if d1 <= 50:
                r1_50 += 1
            if d1 <= 100:
                r1_100 += 1
            if d_best <= 25:
                r10_25 += 1
            if d_best <= 50:
                r10_50 += 1
            if d_best <= 100:
                r10_100 += 1

        total = len(items)
        summary = {
            "total_queries": total,
            "recall_at_1_25m": round(r1_25 / total, 4),
            "recall_at_1_50m": round(r1_50 / total, 4),
            "recall_at_1_100m": round(r1_100 / total, 4),
            "recall_at_10_25m": round(r10_25 / total, 4),
            "recall_at_10_50m": round(r10_50 / total, 4),
            "recall_at_10_100m": round(r10_100 / total, 4),
            "median_error_top1_m": round(statistics.median(top1_errors), 1) if top1_errors else None,
            "median_error_best10_m": round(statistics.median(best10_errors), 1) if best10_errors else None,
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
