"""Importador de vias, edifícios, POIs e mídias do OpenStreetMap via Overpass API para PostGIS."""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from urllib.parse import quote

import httpx
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.db.models import OsmBuilding, OsmRoad, PlaceGazetteer, Region
from app.ingest.mapillary import IngestCandidate

logger = logging.getLogger(__name__)
OVERPASS_ENDPOINTS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

POI_KEYS = ("amenity", "shop", "tourism", "historic", "healthcare", "leisure", "office", "public_transport")
DRIVABLE_HIGHWAY_RE = "^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street)$"
UNNAMED_ROAD_LABEL = "Via sem nome OSM"


def normalize_search_text(raw: str) -> str:
    """Remove acentos e normaliza texto para índices pg_trgm e comparação lexical."""
    nfkd = unicodedata.normalize("NFKD", raw or "")
    ascii_txt = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_txt).strip().lower()


def _query_overpass_single_bbox(min_lat: float, min_lon: float, max_lat: float, max_lon: float) -> dict:
    bbox = f"{min_lat:.6f},{min_lon:.6f},{max_lat:.6f},{max_lon:.6f}"
    query = f"""
    [out:json][timeout:60];
    (
      way["highway"~"{DRIVABLE_HIGHWAY_RE}"]({bbox});
      way["highway"]["name"]({bbox});
      way["building"]["name"]({bbox});
      way["building"]["addr:street"]({bbox});
      node["addr:street"]["addr:housenumber"]({bbox});
      nwr["amenity"]["name"]({bbox});
      nwr["shop"]["name"]({bbox});
      nwr["tourism"]["name"]({bbox});
      nwr["historic"]["name"]({bbox});
      nwr["healthcare"]["name"]({bbox});
      nwr["leisure"]["name"]({bbox});
      nwr["office"]["name"]({bbox});
      nwr["wikimedia_commons"]({bbox});
      nwr["panoramax"]({bbox});
      nwr["image"]({bbox});
    );
    out center geom tags;
    """
    last_exc: Exception | None = None
    with httpx.Client(
        timeout=65.0,
        headers={"User-Agent": "GeoLocateAI/0.1 (Teresina Pilot; contact@spearhead.local)"},
    ) as client:
        for url in OVERPASS_ENDPOINTS:
            try:
                resp = client.post(url, data={"data": query})
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                logger.warning("Overpass %s falhou (%s); tentando próximo espelho...", url, exc)
                last_exc = exc
    raise RuntimeError(f"Todos os endpoints Overpass falharam: {last_exc}")


def fetch_osm_overpass(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    max_span_deg: float = 0.22,
) -> dict:
    """Consulta Overpass particionando áreas extensas em quadrantes para evitar timeouts."""
    lat_span = max(0.001, max_lat - min_lat)
    lon_span = max(0.001, max_lon - min_lon)
    n_rows = max(1, math.ceil(lat_span / max_span_deg))
    n_cols = max(1, math.ceil(lon_span / max_span_deg))

    if n_rows == 1 and n_cols == 1:
        return _query_overpass_single_bbox(min_lat, min_lon, max_lat, max_lon)

    merged: dict[tuple[str, int], dict] = {}
    for r in range(n_rows):
        t_min_lat = min_lat + lat_span * r / n_rows
        t_max_lat = min_lat + lat_span * (r + 1) / n_rows
        for c in range(n_cols):
            t_min_lon = min_lon + lon_span * c / n_cols
            t_max_lon = min_lon + lon_span * (c + 1) / n_cols
            logger.info("Consultando quadrante OSM (%d,%d)/(%d,%d)...", r + 1, c + 1, n_rows, n_cols)
            chunk = _query_overpass_single_bbox(t_min_lat, t_min_lon, t_max_lat, t_max_lon)
            for el in chunk.get("elements", []):
                key = (str(el.get("type") or "node"), int(el["id"]))
                if key not in merged:
                    merged[key] = el
    return {"elements": list(merged.values())}


def _poi_kind(tags: dict) -> str:
    for key in POI_KEYS:
        val = tags.get(key)
        if val:
            return f"{key}:{val}"[:64]
    if tags.get("building") and tags.get("building") != "yes":
        return f"building:{tags['building']}"[:64]
    return "osm_poi"


def extract_osm_media_candidates(raw_data: dict) -> list[IngestCandidate]:
    """Converte tags image / wikimedia_commons / panoramax de elementos OSM em IngestCandidates."""
    candidates: list[IngestCandidate] = []
    seen_ext: set[str] = set()

    for el in raw_data.get("elements", []):
        tags = el.get("tags") or {}
        center = el.get("center") or (
            {"lat": el["lat"], "lon": el["lon"]} if "lat" in el and "lon" in el else None
        )
        if not center:
            continue
        lat, lon = float(center["lat"]), float(center["lon"])
        name = str(tags.get("name") or tags.get("addr:street") or "").strip() or None

        wc = str(tags.get("wikimedia_commons") or "").strip()
        if wc.startswith("File:") or wc.startswith("file:"):
            fname = wc.split(":", 1)[1].strip()
            ext_id = f"osm_wc_{el['type']}_{el['id']}"
            if ext_id not in seen_ext:
                seen_ext.add(ext_id)
                candidates.append(
                    IngestCandidate(
                        source="osm_media",
                        external_id=ext_id,
                        lat=lat,
                        lon=lon,
                        heading_deg=None,
                        sequence_id=None,
                        sequence_index=None,
                        captured_at=None,
                        license_code="CC-BY-SA",
                        attribution="OpenStreetMap / Wikimedia Commons",
                        title=name or fname[:220],
                        image_url=f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(fname)}?width=1024",
                        address_hint=name,
                    )
                )

        px = str(tags.get("panoramax") or "").strip()
        if re.fullmatch(r"[0-9a-fA-F-]{32,40}", px):
            ext_id = f"osm_px_{px}"
            if ext_id not in seen_ext:
                seen_ext.add(ext_id)
                candidates.append(
                    IngestCandidate(
                        source="osm_media",
                        external_id=ext_id,
                        lat=lat,
                        lon=lon,
                        heading_deg=None,
                        sequence_id=None,
                        sequence_index=None,
                        captured_at=None,
                        license_code="CC-BY-SA-4.0",
                        attribution="OpenStreetMap / Panoramax",
                        title=name,
                        image_url=f"https://api.panoramax.xyz/api/pictures/{px}/sd.jpg",
                        address_hint=name,
                    )
                )

        img_url = str(tags.get("image") or "").strip()
        if img_url.startswith("http") and any(
            ext in img_url.lower() for ext in (".jpg", ".jpeg", ".png", ".webp", "special:filepath")
        ):
            ext_id = f"osm_img_{el['type']}_{el['id']}"
            if ext_id not in seen_ext:
                seen_ext.add(ext_id)
                candidates.append(
                    IngestCandidate(
                        source="osm_media",
                        external_id=ext_id,
                        lat=lat,
                        lon=lon,
                        heading_deg=None,
                        sequence_id=None,
                        sequence_index=None,
                        captured_at=None,
                        license_code="OSM-tag-image",
                        attribution="OpenStreetMap contributors",
                        title=name,
                        image_url=img_url,
                        address_hint=name,
                    )
                )
    return candidates


def fetch_osm_media_bbox(min_lat: float, min_lon: float, max_lat: float, max_lon: float) -> list[IngestCandidate]:
    raw_data = fetch_osm_overpass(min_lat, min_lon, max_lat, max_lon)
    return extract_osm_media_candidates(raw_data)


def enrich_unnamed_roads_from_cnefe(db: Session, region_id: int) -> int:
    """Preenche o nome oficial (IBGE CNEFE) em vias OSM que não possuem tag name."""
    if db.bind is None or db.bind.dialect.name != "postgresql":
        return 0
    res = db.execute(
        text(
            """
            UPDATE osm_roads target
            SET name = sub.street,
                suburb = COALESCE(target.suburb, sub.suburb)
            FROM (
                SELECT r.id, c.street, c.suburb
                FROM osm_roads r
                CROSS JOIN LATERAL (
                    SELECT g.street, g.suburb
                    FROM place_gazetteer g
                    WHERE g.region_id = r.region_id
                      AND g.geom IS NOT NULL
                      AND g.street IS NOT NULL
                      AND g.street <> ''
                      AND ST_DWithin(g.geom, r.geom, 0.00045)
                    ORDER BY r.geom <-> g.geom
                    LIMIT 1
                ) c
                WHERE r.region_id = :rid
                  AND r.geom IS NOT NULL
                  AND r.name = :unnamed
            ) sub
            WHERE target.id = sub.id
            """
        ),
        {"rid": region_id, "unnamed": UNNAMED_ROAD_LABEL},
    )
    db.commit()
    return int(res.rowcount or 0)


def import_osm_for_region(db: Session, region: Region, raw_data: dict | None = None) -> dict[str, int]:
    """Importa todas as vias trafegáveis/nomeadas, edifícios e POIs OSM no PostGIS."""
    data = raw_data or fetch_osm_overpass(
        region.min_lat, region.min_lon, region.max_lat, region.max_lon
    )
    elements = data.get("elements", [])
    if not elements:
        return {"roads": 0, "buildings": 0, "pois": 0}

    db.execute(delete(OsmRoad).where(OsmRoad.region_id == region.id))
    db.execute(delete(OsmBuilding).where(OsmBuilding.region_id == region.id))
    db.execute(
        delete(PlaceGazetteer).where(
            PlaceGazetteer.region_id == region.id, PlaceGazetteer.source == "osm_poi"
        )
    )

    roads_added = 0
    buildings_added = 0
    pois_added = 0
    seen_roads: set[int] = set()
    seen_buildings: set[tuple[str, int]] = set()
    road_rows: list[dict] = []
    building_rows: list[dict] = []
    gazetteer_rows: list[dict] = []

    for el in elements:
        tags = el.get("tags") or {}
        el_type = str(el.get("type") or "node")
        el_id = int(el["id"])

        if el_type == "way" and "highway" in tags and el_id not in seen_roads:
            geom_pts = el.get("geometry") or []
            if len(geom_pts) >= 2:
                seen_roads.add(el_id)
                coords = [[p["lon"], p["lat"]] for p in geom_pts]
                mid = geom_pts[len(geom_pts) // 2]
                road_name = str(tags.get("name") or UNNAMED_ROAD_LABEL)[:250]
                road_rows.append(
                    {
                        "region_id": region.id,
                        "osm_id": el_id,
                        "name": road_name,
                        "highway": str(tags.get("highway") or "")[:64] or None,
                        "suburb": str(tags.get("addr:suburb") or tags.get("suburb") or "")[:120] or None,
                        "center_lat": float(mid["lat"]),
                        "center_lon": float(mid["lon"]),
                        "geometry_geojson": json.dumps({"type": "LineString", "coordinates": coords}),
                    }
                )
                roads_added += 1

        has_poi_tag = any(k in tags for k in POI_KEYS)
        has_building_or_addr = "building" in tags or "addr:street" in tags
        if (has_building_or_addr or has_poi_tag) and (tags.get("name") or tags.get("addr:street")):
            center = el.get("center") or (
                {"lat": el["lat"], "lon": el["lon"]} if "lat" in el and "lon" in el else None
            )
            if not center:
                continue
            clat, clon = float(center["lat"]), float(center["lon"])
            b_name = str(tags.get("name") or "").strip()[:250] or None
            b_street = str(tags.get("addr:street") or "").strip()[:200] or None
            b_num = str(tags.get("addr:housenumber") or "").strip()[:40] or None
            b_suburb = str(tags.get("addr:suburb") or tags.get("suburb") or "").strip()[:120] or None
            b_cep = str(tags.get("addr:postcode") or "").strip()[:16] or None

            b_key = (el_type, el_id)
            if b_key not in seen_buildings and has_building_or_addr:
                seen_buildings.add(b_key)
                building_rows.append(
                    {
                        "region_id": region.id,
                        "osm_id": el_id,
                        "name": b_name,
                        "building_type": str(tags.get("building") or _poi_kind(tags))[:64] or None,
                        "addr_street": b_street,
                        "addr_housenumber": b_num,
                        "suburb": b_suburb,
                        "center_lat": clat,
                        "center_lon": clon,
                    }
                )
                buildings_added += 1

            if b_name:
                kind = _poi_kind(tags)
                addr_bits = [b_name]
                if b_street:
                    addr_bits.append(f"{b_street}, {b_num}" if b_num else b_street)
                if b_suburb:
                    addr_bits.append(b_suburb)
                label = " · ".join(addr_bits)[:350]
                gazetteer_rows.append(
                    {
                        "region_id": region.id,
                        "source": "osm_poi",
                        "kind": kind,
                        "name": b_name,
                        "street": b_street,
                        "housenumber": b_num,
                        "suburb": b_suburb,
                        "cep": b_cep,
                        "display_label": label,
                        "search_text": normalize_search_text(
                            " ".join(x for x in (b_name, b_street, b_num, b_suburb, b_cep, kind) if x)
                        ),
                        "lat": clat,
                        "lon": clon,
                    }
                )
                pois_added += 1

    for start in range(0, len(road_rows), 2000):
        db.execute(OsmRoad.__table__.insert(), road_rows[start : start + 2000])
    for start in range(0, len(building_rows), 2000):
        db.execute(OsmBuilding.__table__.insert(), building_rows[start : start + 2000])
    for start in range(0, len(gazetteer_rows), 2000):
        db.execute(PlaceGazetteer.__table__.insert(), gazetteer_rows[start : start + 2000])

    db.flush()
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(
            text(
                """
                UPDATE osm_roads
                SET geom = ST_SetSRID(ST_GeomFromGeoJSON(geometry_geojson), 4326)
                WHERE region_id = :rid AND geom IS NULL
                """
            ),
            {"rid": region.id},
        )
        db.execute(
            text(
                """
                UPDATE osm_buildings
                SET geom = ST_SetSRID(ST_MakePoint(center_lon, center_lat), 4326)
                WHERE region_id = :rid AND geom IS NULL
                """
            ),
            {"rid": region.id},
        )
        db.execute(
            text(
                """
                UPDATE place_gazetteer
                SET geom = ST_SetSRID(ST_MakePoint(lon, lat), 4326)
                WHERE region_id = :rid AND source = 'osm_poi' AND geom IS NULL
                """
            ),
            {"rid": region.id},
        )
    db.commit()
    return {"roads": roads_added, "buildings": buildings_added, "pois": pois_added}
