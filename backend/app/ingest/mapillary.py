"""Ingestor Mapillary API v4 (CC BY-SA 4.0) com tiling em grade e suporte a panoramas 360°."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import math
import httpx

from app.config import settings

logger = logging.getLogger(__name__)
MAPILLARY_GRAPH_URL = "https://graph.mapillary.com/images"


@dataclass
class IngestCandidate:
    source: str
    external_id: str
    lat: float
    lon: float
    heading_deg: float | None
    sequence_id: str | None
    sequence_index: int | None
    captured_at: datetime | None
    license_code: str
    attribution: str
    title: str | None
    image_url: str | None
    local_file_path: str | None = None
    address_hint: str | None = None
    is_pano_crop: bool = False
    is_equirectangular: bool = False


def generate_bbox_tiles(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    tile_km: float = 1.5,
) -> list[tuple[float, float, float, float]]:
    """Fatia uma região em sub-caixas regulares (~tile_km x tile_km) para contornar limite por chamada."""
    lat_span_km = abs(max_lat - min_lat) * 111.32
    mid_lat_rad = math.radians((min_lat + max_lat) / 2.0)
    lon_span_km = abs(max_lon - min_lon) * (111.32 * max(0.2, math.cos(mid_lat_rad)))

    n_rows = max(1, math.ceil(lat_span_km / max(0.3, tile_km)))
    n_cols = max(1, math.ceil(lon_span_km / max(0.3, tile_km)))

    dlat = (max_lat - min_lat) / n_rows
    dlon = (max_lon - min_lon) / n_cols

    tiles: list[tuple[float, float, float, float]] = []
    for r in range(n_rows):
        for c in range(n_cols):
            tiles.append(
                (
                    min_lat + r * dlat,
                    min_lon + c * dlon,
                    min_lat + (r + 1) * dlat,
                    min_lon + (c + 1) * dlon,
                )
            )
    return tiles


def parse_mapillary_payload(payload: dict, expand_pano: bool = True) -> list[IngestCandidate]:
    items: list[IngestCandidate] = []
    for row in payload.get("data", []):
        geom = row.get("computed_geometry") or row.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue
        is_pano = bool(row.get("is_pano", False))
        thumb = (
            row.get("thumb_2048_url") if (is_pano and row.get("thumb_2048_url")) else row.get("thumb_1024_url")
        ) or row.get("thumb_2048_url")
        if not thumb:
            continue
        cap_ms = row.get("captured_at")
        captured = None
        if isinstance(cap_ms, (int, float)):
            captured = datetime.fromtimestamp(cap_ms / 1000.0)
        creator = (row.get("creator") or {}).get("username") or "Mapillary contributor"
        items.append(
            IngestCandidate(
                source="mapillary",
                external_id=str(row["id"]),
                lon=float(coords[0]),
                lat=float(coords[1]),
                heading_deg=float(row["computed_compass_angle"])
                if row.get("computed_compass_angle") is not None
                else None,
                sequence_id=str(row["sequence"]) if row.get("sequence") else None,
                sequence_index=None,
                captured_at=captured,
                license_code="CC-BY-SA-4.0",
                attribution=f"{creator} / Mapillary (CC BY-SA 4.0)",
                title=None,
                image_url=thumb,
                is_equirectangular=bool(is_pano and expand_pano),
            )
        )
    return items


def fetch_mapillary_bbox(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    limit: int = 500,
    token: str | None = None,
    tile_km: float = 1.5,
    expand_pano: bool = True,
) -> list[IngestCandidate]:
    """Busca imagens Mapillary v4 fatiando a região em grade para cobertura densa de ruas."""
    access_token = token or settings.mapillary_access_token
    if not access_token:
        return []

    tiles = generate_bbox_tiles(min_lat, min_lon, max_lat, max_lon, tile_km=tile_km)
    fields = "id,computed_geometry,computed_compass_angle,sequence,captured_at,thumb_1024_url,thumb_2048_url,creator,is_pano"
    seen_ids: set[str] = set()
    collected: list[IngestCandidate] = []

    with httpx.Client(
        timeout=25.0,
        headers={"User-Agent": "GeoLocateAI/0.1 (https://spearhead.local; contact@spearhead.local)"},
    ) as client:
        for idx, (t_min_lat, t_min_lon, t_max_lat, t_max_lon) in enumerate(tiles, start=1):
            if len(collected) >= limit:
                break
            per_tile = min(500, max(50, limit - len(collected)))
            params = {
                "access_token": access_token,
                "fields": fields,
                "bbox": f"{t_min_lon:.6f},{t_min_lat:.6f},{t_max_lon:.6f},{t_max_lat:.6f}",
                "limit": per_tile,
            }
            resp = client.get(MAPILLARY_GRAPH_URL, params=params)
            if resp.status_code != 200:
                logger.warning("Mapillary tile %d/%d retornou HTTP %d", idx, len(tiles), resp.status_code)
                continue
            parsed = parse_mapillary_payload(resp.json(), expand_pano=expand_pano)
            for item in parsed:
                if item.external_id not in seen_ids:
                    seen_ids.add(item.external_id)
                    collected.append(item)
                    if len(collected) >= limit:
                        break
    return collected
