"""Utilitários geoespaciais: sanitização sem EXIF, PostGIS ST_Within, geocodificação OSM/CNEFE e busca textual."""

from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.models import OsmBuilding, OsmRoad, PlaceGazetteer, ReferenceImage, Region
from app.ingest.osm import UNNAMED_ROAD_LABEL, normalize_search_text
from app.ml.reranker import haversine_meters

OCR_GAZETTEER_STOPWORDS = {
    "teresina",
    "piaui",
    "brasil",
    "brazil",
    "rua",
    "avenida",
    "av",
    "travessa",
    "alameda",
    "praca",
    "centro",
    "norte",
    "sul",
    "leste",
    "oeste",
    "ltda",
    "eireli",
    "me",
    "epp",
    "s/a",
    "comercio",
    "servicos",
    "fone",
    "telefone",
    "whatsapp",
    "insta",
    "instagram",
    "loja",
    "sala",
    "casa",
    "cep",
}


def strip_exif_and_save(image_bytes: bytes, dest_path: Path, max_side: int = 1600) -> tuple[Path, str]:
    """Aplica orientação EXIF, remove todos os metadados e salva imagem limpa + SHA-256."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(image_bytes)) as img:
        oriented = ImageOps.exif_transpose(img).convert("RGB")
        oriented.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        clean = Image.frombytes(oriented.mode, oriented.size, oriented.tobytes())
        buf = io.BytesIO()
        clean.save(buf, format="JPEG", quality=92)
        payload = buf.getvalue()
    dest_path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    return dest_path, digest


def estimate_image_quality(image_path: Path) -> float:
    """Retorna score simples de qualidade (0..1) baseado em resolução, brilho e nitidez."""
    with Image.open(image_path) as img:
        w, h = img.size
        if w < 160 or h < 160:
            return 0.0
        gray = np.asarray(img.convert("L").resize((256, 256), Image.Resampling.BILINEAR), dtype=np.float32)
    mean_lum = float(gray.mean())
    if mean_lum < 15.0 or mean_lum > 245.0:
        return 0.1
    gx = np.diff(gray, axis=1)
    gy = np.diff(gray, axis=0)
    sharpness = float(np.mean(gx**2) + np.mean(gy**2))
    res_score = min(1.0, min(w, h) / 640.0)
    sharp_score = min(1.0, sharpness / 450.0)
    return round(0.4 * res_score + 0.6 * sharp_score, 3)


def _point_in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        intersect = ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) if (yj - yi) != 0 else 1e-12) + xi
        )
        if intersect:
            inside = not inside
        j = i
    return inside


def point_in_geojson(lon: float, lat: float, geojson_obj: dict[str, Any] | str) -> bool:
    """Verifica se (lon, lat) pertence a um Polygon ou MultiPolygon GeoJSON."""
    data = json.loads(geojson_obj) if isinstance(geojson_obj, str) else geojson_obj
    if data.get("type") == "Feature":
        data = data.get("geometry", {})
    gtype = data.get("type")
    coords = data.get("coordinates", [])
    if gtype == "Polygon" and coords:
        if not _point_in_ring(lon, lat, coords[0]):
            return False
        return not any(_point_in_ring(lon, lat, hole) for hole in coords[1:])
    if gtype == "MultiPolygon":
        for poly in coords:
            if poly and _point_in_ring(lon, lat, poly[0]):
                if not any(_point_in_ring(lon, lat, hole) for hole in poly[1:]):
                    return True
        return False
    return True


def filter_candidate_ids_in_polygon(
    db: Session,
    region_id: int,
    candidate_ids: list[int],
    polygon_geojson: str | None,
) -> set[int]:
    """Filtra IDs de reference_images que estão dentro da região e do polígono opcional."""
    if not candidate_ids:
        return set()
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    if is_pg and polygon_geojson:
        geom_obj = json.loads(polygon_geojson)
        if geom_obj.get("type") == "Feature":
            geom_obj = geom_obj["geometry"]
        sql = text(
            """
            SELECT id FROM reference_images
            WHERE region_id = :region_id
              AND id = ANY(:ids)
              AND geom IS NOT NULL
              AND ST_Within(geom, ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326))
            """
        )
        rows = db.execute(
            sql, {"region_id": region_id, "ids": candidate_ids, "gj": json.dumps(geom_obj)}
        ).scalars().all()
        return set(int(r) for r in rows)

    rows = db.execute(
        select(ReferenceImage.id, ReferenceImage.lat, ReferenceImage.lon).where(
            ReferenceImage.region_id == region_id,
            ReferenceImage.id.in_(candidate_ids),
        )
    ).all()
    if not polygon_geojson:
        return {int(r[0]) for r in rows}
    return {int(r[0]) for r in rows if point_in_geojson(r[2], r[1], polygon_geojson)}


def reverse_geocode_osm(
    db: Session,
    region_id: int,
    lat: float,
    lon: float,
    fallback_hint: str | None = None,
    city: str = "Teresina",
    state: str = "PI",
) -> str:
    """Resolve endereço enriquecido com IBGE CNEFE, POIs/edifícios OSM e vias OSM."""
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"

    g_est = None
    g_addr = None
    if is_pg:
        g_est = db.execute(
            text(
                """
                SELECT name, street, housenumber, suburb, cep,
                       ST_Distance(geom::geography, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) AS dist_m
                FROM place_gazetteer
                WHERE region_id = :region_id AND geom IS NOT NULL
                  AND source IN ('osm_poi', 'cnefe_estab')
                ORDER BY geom <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)
                LIMIT 1
                """
            ),
            {"region_id": region_id, "lat": lat, "lon": lon},
        ).first()
        g_addr = db.execute(
            text(
                """
                SELECT street, housenumber, suburb, cep,
                       ST_Distance(geom::geography, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) AS dist_m
                FROM place_gazetteer
                WHERE region_id = :region_id AND geom IS NOT NULL
                  AND street IS NOT NULL
                ORDER BY geom <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)
                LIMIT 1
                """
            ),
            {"region_id": region_id, "lat": lat, "lon": lon},
        ).first()
        b_row = db.execute(
            text(
                """
                SELECT name, addr_street, addr_housenumber, suburb,
                       ST_Distance(geom::geography, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) AS dist_m
                FROM osm_buildings
                WHERE region_id = :region_id AND geom IS NOT NULL
                ORDER BY geom <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)
                LIMIT 1
                """
            ),
            {"region_id": region_id, "lat": lat, "lon": lon},
        ).first()
        r_row = db.execute(
            text(
                """
                SELECT name, suburb,
                       ST_Distance(geom::geography, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) AS dist_m
                FROM osm_roads
                WHERE region_id = :region_id AND geom IS NOT NULL
                ORDER BY geom <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)
                LIMIT 1
                """
            ),
            {"region_id": region_id, "lat": lat, "lon": lon},
        ).first()
    else:
        gaz_rows = db.scalars(
            select(PlaceGazetteer).where(
                PlaceGazetteer.region_id == region_id,
                PlaceGazetteer.lat.between(lat - 0.002, lat + 0.002),
                PlaceGazetteer.lon.between(lon - 0.002, lon + 0.002),
            )
        ).all()
        best_est_d, best_addr_d = 999999.0, 999999.0
        for g in gaz_rows:
            d = haversine_meters(lat, lon, g.lat, g.lon)
            if g.source in ("osm_poi", "cnefe_estab") and d < best_est_d:
                best_est_d = d
                g_est = (g.name, g.street, g.housenumber, g.suburb, g.cep, d)
            if g.street and d < best_addr_d:
                best_addr_d = d
                g_addr = (g.street, g.housenumber, g.suburb, g.cep, d)

        buildings = db.scalars(
            select(OsmBuilding).where(
                OsmBuilding.region_id == region_id,
                OsmBuilding.center_lat.between(lat - 0.002, lat + 0.002),
                OsmBuilding.center_lon.between(lon - 0.002, lon + 0.002),
            )
        ).all()
        b_row = None
        best_bd = 999999.0
        for b in buildings:
            d = haversine_meters(lat, lon, b.center_lat, b.center_lon)
            if d < best_bd:
                best_bd = d
                b_row = (b.name, b.addr_street, b.addr_housenumber, b.suburb, d)

        roads = db.scalars(
            select(OsmRoad).where(
                OsmRoad.region_id == region_id,
                OsmRoad.center_lat.between(lat - 0.004, lat + 0.004),
                OsmRoad.center_lon.between(lon - 0.004, lon + 0.004),
            )
        ).all()
        r_row = None
        best_rd = 999999.0
        for r in roads:
            d = haversine_meters(lat, lon, r.center_lat, r.center_lon)
            if d < best_rd:
                best_rd = d
                r_row = (r.name, r.suburb, d)

    parts: list[str] = []
    # 1. Endereço CNEFE mais próximo (logradouro + número + bairro + CEP)
    if g_addr and g_addr[4] is not None and float(g_addr[4]) <= 40.0:
        g_street, g_num, g_suburb, g_cep, _ = g_addr
        if g_street:
            parts.append(f"{g_street}, {g_num}" if g_num else g_street)
        if g_suburb:
            parts.append(g_suburb)
        if g_cep:
            parts.append(f"CEP {g_cep}")
    elif b_row and b_row[4] is not None and float(b_row[4]) <= 45.0:
        b_name, b_street, b_num, b_suburb, _ = b_row
        if b_street:
            parts.append(f"{b_street}, {b_num}" if b_num else b_street)
        elif b_name:
            parts.append(b_name)
        if b_suburb:
            parts.append(b_suburb)

    if not parts and r_row and r_row[2] is not None and float(r_row[2]) <= 120.0:
        r_name, r_suburb, _ = r_row
        parts.append(r_name)
        if r_suburb:
            parts.append(r_suburb)

    # Anexa POI/estabelecimento próximo quando relevante (<= 22m)
    if g_est and g_est[5] is not None and float(g_est[5]) <= 22.0 and g_est[0]:
        parts.append(f"Próx. {g_est[0]}")

    if not parts and fallback_hint:
        parts.append(fallback_hint)

    if not parts:
        parts.append(f"Coord. {lat:.5f}, {lon:.5f}")

    parts.append(f"{city} - {state}")
    return " · ".join(parts)


def search_place_gazetteer(
    db: Session,
    region_id: int,
    query_text: str,
    limit: int = 12,
    polygon_geojson: str | None = None,
) -> list[dict]:
    """Busca textual (trigram/ILIKE) no gazetteer unificado (IBGE CNEFE + OSM POIs + vias)."""
    norm = normalize_search_text(query_text)
    if len(norm) < 2:
        return []

    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    results: list[dict] = []

    if is_pg:
        poly_clause = ""
        params: dict[str, Any] = {
            "rid": region_id,
            "q": norm,
            "pat": f"%{norm}%",
            "lim": max(limit * 2, 20),
        }
        if polygon_geojson:
            geom_obj = json.loads(polygon_geojson)
            if geom_obj.get("type") == "Feature":
                geom_obj = geom_obj["geometry"]
            params["gj"] = json.dumps(geom_obj)
            poly_clause = "AND geom IS NOT NULL AND ST_Within(geom, ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326))"

        gaz_sql = text(
            f"""
            SELECT id, source, kind, name, street, housenumber, suburb, cep,
                   display_label, lat, lon,
                   GREATEST(
                     CASE WHEN search_text LIKE :pat THEN 0.72 ELSE 0.0 END,
                     word_similarity(:q, search_text)
                   )
                   + CASE source
                       WHEN 'osm_poi' THEN 0.12
                       WHEN 'cnefe_estab' THEN 0.08
                       ELSE 0.0
                     END AS score
            FROM place_gazetteer
            WHERE region_id = :rid
              {poly_clause}
              AND (search_text LIKE :pat OR word_similarity(:q, search_text) >= 0.42)
            ORDER BY score DESC, id ASC
            LIMIT :lim
            """
        )
        for row in db.execute(gaz_sql, params).all():
            results.append(
                {
                    "id": int(row.id),
                    "source": row.source,
                    "kind": row.kind,
                    "name": row.name,
                    "street": row.street,
                    "housenumber": row.housenumber,
                    "suburb": row.suburb,
                    "cep": row.cep,
                    "display_label": row.display_label,
                    "lat": float(row.lat),
                    "lon": float(row.lon),
                    "score": round(float(row.score), 3),
                }
            )

        road_sql = text(
            """
            SELECT MIN(id) AS id, name, COALESCE(MAX(suburb), '') AS suburb,
                   AVG(center_lat) AS lat, AVG(center_lon) AS lon,
                   MAX(similarity(lower(name), :q)) AS score
            FROM osm_roads
            WHERE region_id = :rid
              AND name <> :unnamed
              AND (lower(name) LIKE :pat OR similarity(lower(name), :q) >= 0.45)
            GROUP BY name
            ORDER BY score DESC
            LIMIT 6
            """
        )
        for rrow in db.execute(
            road_sql, {"rid": region_id, "q": norm, "pat": f"%{norm}%", "unnamed": UNNAMED_ROAD_LABEL}
        ).all():
            results.append(
                {
                    "id": -int(rrow.id),
                    "source": "osm_road",
                    "kind": "via",
                    "name": rrow.name,
                    "street": rrow.name,
                    "housenumber": None,
                    "suburb": rrow.suburb or None,
                    "cep": None,
                    "display_label": f"{rrow.name} · {rrow.suburb}" if rrow.suburb else rrow.name,
                    "lat": float(rrow.lat),
                    "lon": float(rrow.lon),
                    "score": round(float(rrow.score) + 0.1, 3),
                }
            )
    else:
        # Fallback determinístico em SQLite / testes
        gaz_rows = db.scalars(select(PlaceGazetteer).where(PlaceGazetteer.region_id == region_id)).all()
        for g in gaz_rows:
            if polygon_geojson and not point_in_geojson(g.lon, g.lat, polygon_geojson):
                continue
            if norm in g.search_text:
                sc = 0.85 if g.source in ("osm_poi", "cnefe_estab") else 0.72
                results.append(
                    {
                        "id": g.id,
                        "source": g.source,
                        "kind": g.kind,
                        "name": g.name,
                        "street": g.street,
                        "housenumber": g.housenumber,
                        "suburb": g.suburb,
                        "cep": g.cep,
                        "display_label": g.display_label,
                        "lat": g.lat,
                        "lon": g.lon,
                        "score": sc,
                    }
                )
        roads = db.scalars(select(OsmRoad).where(OsmRoad.region_id == region_id)).all()
        seen_roads: set[str] = set()
        for rd in roads:
            if rd.name in seen_roads:
                continue
            if norm in normalize_search_text(rd.name):
                seen_roads.add(rd.name)
                results.append(
                    {
                        "id": -rd.id,
                        "source": "osm_road",
                        "kind": "via",
                        "name": rd.name,
                        "street": rd.name,
                        "housenumber": None,
                        "suburb": rd.suburb,
                        "cep": None,
                        "display_label": f"{rd.name} · {rd.suburb}" if rd.suburb else rd.name,
                        "lat": rd.center_lat,
                        "lon": rd.center_lon,
                        "score": 0.75,
                    }
                )

    results.sort(key=lambda item: item["score"], reverse=True)
    return results[:limit]


def match_ocr_to_gazetteer(
    db: Session,
    region_id: int,
    ocr_text: str | None,
    polygon_geojson: str | None = None,
    limit: int = 8,
) -> list[dict]:
    """Cruza textos/letreiros extraídos por OCR da foto contra estabelecimentos e vias CNEFE/OSM."""
    if not ocr_text or not ocr_text.strip():
        return []

    raw_phrases = [p.strip() for p in ocr_text.split("|") if len(p.strip()) >= 4]
    # Extrai termos candidatos priorizando frases inteiras e tokens específicos
    terms: list[str] = []
    seen_t: set[str] = set()
    for phrase in raw_phrases:
        norm_p = normalize_search_text(phrase)
        words = [w for w in re.findall(r"[a-z0-9]{3,}", norm_p) if w not in OCR_GAZETTEER_STOPWORDS]
        if len(words) >= 2 and norm_p not in seen_t:
            seen_t.add(norm_p)
            terms.append(norm_p)
        for w in words:
            if (len(w) >= 5 or (w.isdigit() and len(w) == 8)) and w not in seen_t:
                seen_t.add(w)
                terms.append(w)

    hits: list[dict] = []
    for term in terms[:6]:
        matches = search_place_gazetteer(
            db, region_id, term, limit=4, polygon_geojson=polygon_geojson
        )
        for m in matches:
            if m["score"] < 0.62:
                continue
            if any(
                haversine_meters(m["lat"], m["lon"], ex["lat"], ex["lon"]) < 35.0
                and ex["display_label"] == m["display_label"]
                for ex in hits
            ):
                continue
            hits.append({**m, "matched_term": term})

    hits.sort(key=lambda x: x["score"], reverse=True)
    return hits[:limit]


def compute_region_analytics(db: Session, region: Region) -> dict:
    """Retorna estatísticas detalhadas de cobertura de imagens, vias OSM e gazetteer IBGE/OSM."""
    source_rows = db.execute(
        select(ReferenceImage.source, func.count(ReferenceImage.id))
        .where(ReferenceImage.region_id == region.id)
        .group_by(ReferenceImage.source)
    ).all()
    source_counts = {str(src): int(cnt) for src, cnt in source_rows}

    gaz_rows = db.execute(
        select(PlaceGazetteer.source, func.count(PlaceGazetteer.id))
        .where(PlaceGazetteer.region_id == region.id)
        .group_by(PlaceGazetteer.source)
    ).all()
    gazetteer_counts = {str(src): int(cnt) for src, cnt in gaz_rows}

    ocr_indexed_count = int(
        db.scalar(
            select(func.count(ReferenceImage.id)).where(
                ReferenceImage.region_id == region.id,
                ReferenceImage.ocr_text.is_not(None),
                ReferenceImage.ocr_text != "",
            )
        )
        or 0
    )

    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    total_named_streets = 0
    covered_named_streets = 0

    total_road_segments = int(
        db.scalar(
            select(func.count(OsmRoad.id)).where(OsmRoad.region_id == region.id)
        )
        or 0
    )

    if is_pg:
        total_named_streets = int(
            db.scalar(
                text(
                    "SELECT COUNT(DISTINCT name) FROM osm_roads WHERE region_id = :rid AND name <> :unnamed"
                ),
                {"rid": region.id, "unnamed": UNNAMED_ROAD_LABEL},
            )
            or 0
        )
        covered_named_streets = int(
            db.scalar(
                text(
                    """
                    SELECT COUNT(DISTINCT r.name)
                    FROM osm_roads r
                    WHERE r.region_id = :rid
                      AND r.name <> :unnamed
                      AND r.geom IS NOT NULL
                      AND EXISTS (
                        SELECT 1 FROM reference_images i
                        WHERE i.region_id = :rid
                          AND i.geom IS NOT NULL
                          AND ST_DWithin(i.geom, r.geom, 0.00048)
                      )
                    """
                ),
                {"rid": region.id, "unnamed": UNNAMED_ROAD_LABEL},
            )
            or 0
        )
    else:
        roads = db.scalars(select(OsmRoad).where(OsmRoad.region_id == region.id)).all()
        imgs = db.scalars(select(ReferenceImage).where(ReferenceImage.region_id == region.id)).all()
        street_names = {r.name for r in roads if r.name != UNNAMED_ROAD_LABEL}
        covered_names = {
            r.name
            for r in roads
            if r.name != UNNAMED_ROAD_LABEL
            and any(haversine_meters(r.center_lat, r.center_lon, i.lat, i.lon) <= 50.0 for i in imgs)
        }
        total_named_streets = len(street_names)
        covered_named_streets = len(covered_names)

    pct = round(100.0 * covered_named_streets / total_named_streets, 1) if total_named_streets else 0.0
    return {
        "region_slug": region.slug,
        "image_count": sum(source_counts.values()),
        "source_counts": source_counts,
        "ocr_indexed_count": ocr_indexed_count,
        "gazetteer_counts": gazetteer_counts,
        "gazetteer_total": sum(gazetteer_counts.values()),
        "total_road_segments": total_road_segments,
        "total_named_streets": total_named_streets,
        "covered_named_streets": covered_named_streets,
        "street_coverage_pct": pct,
    }


def build_roads_coverage_geojson(db: Session, region: Region, limit: int = 20000) -> dict:
    """Retorna GeoJSON de vias OSM sinalizando trechos cobertos (<= 50m de foto indexada)."""
    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    features: list[dict] = []

    if is_pg:
        rows = db.execute(
            text(
                """
                SELECT r.name, r.highway, r.geometry_geojson,
                       EXISTS (
                         SELECT 1 FROM reference_images i
                         WHERE i.region_id = :rid
                           AND i.geom IS NOT NULL
                           AND r.geom IS NOT NULL
                           AND ST_DWithin(i.geom, r.geom, 0.00048)
                       ) AS covered
                FROM osm_roads r
                WHERE r.region_id = :rid
                ORDER BY covered DESC, (r.name <> :unnamed) DESC, r.id ASC
                LIMIT :lim
                """
            ),
            {"rid": region.id, "lim": min(limit, 35000), "unnamed": UNNAMED_ROAD_LABEL},
        ).all()
        for row in rows:
            try:
                geom = json.loads(row.geometry_geojson)
            except Exception:
                continue
            features.append(
                {
                    "type": "Feature",
                    "geometry": geom,
                    "properties": {
                        "name": row.name,
                        "highway": row.highway,
                        "covered": bool(row.covered),
                    },
                }
            )
    else:
        roads = db.scalars(
            select(OsmRoad).where(OsmRoad.region_id == region.id).limit(min(limit, 2000))
        ).all()
        imgs = db.scalars(select(ReferenceImage).where(ReferenceImage.region_id == region.id)).all()
        for r in roads:
            try:
                geom = json.loads(r.geometry_geojson)
            except Exception:
                continue
            covered = any(
                haversine_meters(r.center_lat, r.center_lon, i.lat, i.lon) <= 50.0 for i in imgs
            )
            features.append(
                {
                    "type": "Feature",
                    "geometry": geom,
                    "properties": {"name": r.name, "highway": r.highway, "covered": covered},
                }
            )

    return {"type": "FeatureCollection", "features": features}
