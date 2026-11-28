"""Ingestor Panoramax STAC API (imagens de nível de rua abertas, sem API key)."""

from __future__ import annotations

from datetime import datetime
import logging
import httpx

from app.ingest.mapillary import IngestCandidate, generate_bbox_tiles

logger = logging.getLogger(__name__)
PANORAMAX_SEARCH_URL = "https://api.panoramax.xyz/api/search"
PANORAMAX_HOSTS = [
    "https://api.panoramax.xyz/api/search",
    "https://panoramax.openstreetmap.fr/api/search",
]


def parse_panoramax_features(payload: dict) -> list[IngestCandidate]:
    items: list[IngestCandidate] = []
    for feat in payload.get("features", []):
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue
        assets = feat.get("assets") or {}
        img_asset = assets.get("sd") or assets.get("hd") or assets.get("thumb")
        if not img_asset or not img_asset.get("href"):
            continue

        props = feat.get("properties") or {}
        azimuth = props.get("view:azimuth")
        dt_raw = props.get("datetime")
        captured = None
        if isinstance(dt_raw, str) and dt_raw:
            try:
                captured = datetime.fromisoformat(dt_raw.replace("Z", "+00:00"))
            except ValueError:
                captured = None

        col = feat.get("collection") or props.get("collection")
        if isinstance(col, dict):
            col = col.get("id")
        producer = props.get("geovisio:producer") or "Panoramax contributor"
        lic = str(props.get("license") or "CC-BY-SA-4.0")
        orient = props.get("pers:interior_orientation") or {}
        dims = orient.get("sensor_array_dimensions") or []
        is_pano = orient.get("field_of_view") == 360 or (
            len(dims) == 2 and float(dims[1] or 0) > 0 and float(dims[0]) / float(dims[1]) >= 1.95
        )

        items.append(
            IngestCandidate(
                source="panoramax",
                external_id=str(feat["id"]),
                lon=float(coords[0]),
                lat=float(coords[1]),
                heading_deg=float(azimuth) if azimuth is not None else None,
                sequence_id=str(col) if col else None,
                sequence_index=int(props["geovisio:rank_in_collection"])
                if props.get("geovisio:rank_in_collection") is not None
                else None,
                captured_at=captured,
                license_code=lic[:60],
                attribution=f"{producer} / Panoramax ({lic[:40]})",
                title=None,
                image_url=str(img_asset["href"]),
                is_equirectangular=is_pano,
            )
        )
    return items


def fetch_panoramax_bbox(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    limit: int = 8000,
    tile_km: float | None = None,
) -> list[IngestCandidate]:
    """Consulta instâncias Panoramax STAC em grade adaptativa (subdivide células densas)."""
    span = max(abs(max_lat - min_lat), abs(max_lon - min_lon))
    eff_tile_km = tile_km if tile_km is not None else (4.0 if span >= 0.20 else 1.2)
    queue = list(generate_bbox_tiles(min_lat, min_lon, max_lat, max_lon, tile_km=eff_tile_km))
    seen_ids: set[str] = set()
    collected: list[IngestCandidate] = []

    with httpx.Client(
        timeout=25.0,
        headers={"User-Agent": "GeoLocateAI/0.1 (https://spearhead.local; contact@spearhead.local)"},
    ) as client:
        for base_url in PANORAMAX_HOSTS:
            tiles_to_scan = list(queue)
            idx = 0
            while idx < len(tiles_to_scan) and len(collected) < limit:
                t_min_lat, t_min_lon, t_max_lat, t_max_lon = tiles_to_scan[idx]
                idx += 1
                next_url: str | None = (
                    f"{base_url}"
                    f"?bbox={t_min_lon:.6f},{t_min_lat:.6f},{t_max_lon:.6f},{t_max_lat:.6f}&limit=500"
                )
                tile_items: list[IngestCandidate] = []
                pages = 0
                while next_url and len(collected) + len(tile_items) < limit:
                    try:
                        resp = client.get(next_url)
                        if resp.status_code != 200:
                            logger.warning(
                                "Panoramax %s tile %d/%d retornou HTTP %d",
                                base_url,
                                idx,
                                len(tiles_to_scan),
                                resp.status_code,
                            )
                            break
                        payload = resp.json()
                    except Exception as exc:
                        logger.warning("Panoramax %s tile %d erro: %s", base_url, idx, exc)
                        break
                    pages += 1
                    tile_items.extend(parse_panoramax_features(payload))
                    next_link = next(
                        (lnk.get("href") for lnk in payload.get("links", []) if lnk.get("rel") == "next"),
                        None,
                    )
                    next_url = str(next_link) if next_link else None

                # Se a célula saturou em 500 itens sem paginação e ainda pode ser dividida, subdivide 2x2
                if (
                    len(tile_items) >= 480
                    and pages == 1
                    and (t_max_lat - t_min_lat) > 0.008
                ):
                    mid_lat = (t_min_lat + t_max_lat) / 2.0
                    mid_lon = (t_min_lon + t_max_lon) / 2.0
                    tiles_to_scan.extend(
                        [
                            (t_min_lat, t_min_lon, mid_lat, mid_lon),
                            (t_min_lat, mid_lon, mid_lat, t_max_lon),
                            (mid_lat, t_min_lon, t_max_lat, mid_lon),
                            (mid_lat, mid_lon, t_max_lat, t_max_lon),
                        ]
                    )
                    continue

                for item in tile_items:
                    if item.external_id not in seen_ids:
                        seen_ids.add(item.external_id)
                        collected.append(item)
                        if len(collected) >= limit:
                            break
    return collected
