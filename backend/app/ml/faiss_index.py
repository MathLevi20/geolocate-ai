"""Gerenciamento do índice vetorial FAISS por região com versionamento e IDs do PostGIS."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

import faiss
import numpy as np

from app.config import settings


class RegionFaissStore:
    """Mantém índices FAISS IndexIDMap2(IndexFlatIP) mapeados aos IDs de reference_images."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = Path(base_dir or settings.faiss_dir)
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cache: dict[str, faiss.Index] = {}

    def index_path(self, region_slug: str) -> Path:
        return self._base_dir / f"{region_slug}.faiss"

    def manifest_path(self, region_slug: str) -> Path:
        return self._base_dir / f"{region_slug}.manifest.json"

    def build_and_save(
        self,
        region_slug: str,
        image_ids: list[int],
        vectors: np.ndarray,
    ) -> int:
        if len(image_ids) == 0:
            raise ValueError("Não é possível construir índice FAISS vazio.")
        if len(image_ids) != vectors.shape[0]:
            raise ValueError("Quantidade de IDs diverge da matriz de vetores.")

        vecs = np.ascontiguousarray(vectors, dtype=np.float32)
        ids = np.asarray(image_ids, dtype=np.int64)
        dim = int(vecs.shape[1])

        base_index = faiss.IndexFlatIP(dim)
        index = faiss.IndexIDMap2(base_index)
        index.add_with_ids(vecs, ids)

        tmp_idx = self.index_path(region_slug).with_suffix(".faiss.tmp")
        faiss.write_index(index, str(tmp_idx))
        tmp_idx.replace(self.index_path(region_slug))

        manifest = {
            "region_slug": region_slug,
            "dim": dim,
            "count": int(index.ntotal),
            "dinov2_model": settings.dinov2_model if settings.use_real_vision_models else "lightweight",
            "siglip_model": settings.siglip_model if settings.use_real_vision_models else "lightweight",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.manifest_path(region_slug).write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        with self._lock:
            self._cache[region_slug] = index
        return int(index.ntotal)

    def add_vectors(
        self,
        region_slug: str,
        image_ids: list[int],
        vectors: np.ndarray,
    ) -> int:
        if len(image_ids) == 0:
            return self.count(region_slug)
        idx = self.load(region_slug)
        if idx is None:
            return self.build_and_save(region_slug, image_ids, vectors)

        vecs = np.ascontiguousarray(vectors, dtype=np.float32)
        ids = np.asarray(image_ids, dtype=np.int64)
        if vecs.shape[1] != idx.d:
            # Dimensão mudou (ex.: troca de modelo): reconstrução necessária pelo caller
            return self.build_and_save(region_slug, image_ids, vectors)

        # Remove IDs pré-existentes antes de reinserir para idempotência
        try:
            idx.remove_ids(ids)
        except Exception:
            pass
        idx.add_with_ids(vecs, ids)

        tmp_idx = self.index_path(region_slug).with_suffix(".faiss.tmp")
        faiss.write_index(idx, str(tmp_idx))
        tmp_idx.replace(self.index_path(region_slug))

        manifest = {
            "region_slug": region_slug,
            "dim": int(idx.d),
            "count": int(idx.ntotal),
            "dinov2_model": settings.dinov2_model if settings.use_real_vision_models else "lightweight",
            "siglip_model": settings.siglip_model if settings.use_real_vision_models else "lightweight",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.manifest_path(region_slug).write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        with self._lock:
            self._cache[region_slug] = idx
        return int(idx.ntotal)

    def load(self, region_slug: str) -> faiss.Index | None:
        with self._lock:
            if region_slug in self._cache:
                return self._cache[region_slug]
            path = self.index_path(region_slug)
            if not path.exists():
                return None
            idx = faiss.read_index(str(path))
            self._cache[region_slug] = idx
            return idx

    def invalidate(self, region_slug: str) -> None:
        with self._lock:
            self._cache.pop(region_slug, None)

    def count(self, region_slug: str) -> int:
        idx = self.load(region_slug)
        return int(idx.ntotal) if idx is not None else 0

    def search(
        self,
        region_slug: str,
        query_vector: np.ndarray,
        top_k: int = 100,
    ) -> list[tuple[int, float]]:
        idx = self.load(region_slug)
        if idx is None or idx.ntotal == 0:
            return []
        q = np.ascontiguousarray(query_vector.reshape(1, -1), dtype=np.float32)
        if q.shape[1] != idx.d:
            raise ValueError(
                f"Dimensão do vetor ({q.shape[1]}) diverge do índice FAISS ({idx.d}). Reindexe a região."
            )
        k = min(top_k, int(idx.ntotal))
        scores, ids = idx.search(q, k)
        results: list[tuple[int, float]] = []
        for img_id, score in zip(ids[0].tolist(), scores[0].tolist()):
            if img_id >= 0:
                results.append((int(img_id), float(score)))
        return results


faiss_store = RegionFaissStore()
