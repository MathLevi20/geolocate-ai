"""Ingestor Wikidata SPARQL (P625 coordenadas + P18 imagem Wikimedia Commons em Teresina)."""

from __future__ import annotations

import logging
import time
from urllib.parse import unquote, urlparse

import httpx

from app.ingest.mapillary import IngestCandidate

logger = logging.getLogger(__name__)
WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"


def _commons_thumb_url(raw_p18_url: str, width: int = 1024) -> str:
    # Ex.: http://commons.wikimedia.org/wiki/Special:FilePath/Ponte%20Estaiada.jpg -> ?width=1024
    parsed = urlparse(raw_p18_url)
    path = parsed.path
    if "/Special:FilePath/" in path:
        return f"https://commons.wikimedia.org{path}?width={width}"
    fname = unquote(path.rsplit("/", 1)[-1])
    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{fname}?width={width}"


def parse_wikidata_bindings(bindings: list[dict], min_lat: float, min_lon: float, max_lat: float, max_lon: float) -> list[IngestCandidate]:
    items: list[IngestCandidate] = []
    seen_qids: set[str] = set()
    for row in bindings:
        coord_raw = (row.get("coord") or {}).get("value", "")
        # WKT: Point(-42.801 -5.089)
        if not coord_raw.startswith("Point(") or not coord_raw.endswith(")"):
            continue
        parts = coord_raw[6:-1].split()
        if len(parts) != 2:
            continue
        try:
            lon, lat = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
            continue

        item_uri = (row.get("item") or {}).get("value", "")
        qid = item_uri.rsplit("/", 1)[-1]
        img_raw = (row.get("img") or {}).get("value", "")
        if not qid or not img_raw or qid in seen_qids:
            continue
        lower_img = img_raw.lower()
        if any(ext in lower_img for ext in (".svg", ".tif", ".tiff", ".ogv", ".webm", ".pdf")):
            continue
        seen_qids.add(qid)

        label = ((row.get("itemLabel") or {}).get("value") or qid)[:240]
        desc = ((row.get("itemDescription") or {}).get("value") or "")[:160]
        items.append(
            IngestCandidate(
                source="wikidata",
                external_id=qid,
                lat=lat,
                lon=lon,
                heading_deg=None,
                sequence_id=None,
                sequence_index=None,
                captured_at=None,
                license_code="CC-BY-SA",
                attribution="Wikidata / Wikimedia Commons Contributors",
                title=label,
                image_url=_commons_thumb_url(img_raw),
                address_hint=f"{label} — {desc}".strip(" —")[:250] if desc else label,
            )
        )
    return items


def fetch_wikidata_bbox(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    limit: int = 500,
) -> list[IngestCandidate]:
    """Busca marcos georreferenciados no Wikidata (P625+P18) dentro do bbox."""
    query = f"""
    SELECT ?item ?itemLabel ?itemDescription ?coord ?img WHERE {{
      SERVICE wikibase:box {{
        ?item wdt:P625 ?coord .
        bd:serviceParam wikibase:cornerSouthWest "Point({min_lon} {min_lat})"^^geo:wktLiteral .
        bd:serviceParam wikibase:cornerNorthEast "Point({max_lon} {max_lat})"^^geo:wktLiteral .
      }}
      ?item wdt:P18 ?img .
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "pt,pt-br,en". }}
    }} LIMIT {limit}
    """
    headers = {
        "User-Agent": "GeoLocateAI/0.1 (https://spearhead.local; contact@spearhead.local)",
        "Accept": "application/sparql-results+json",
    }
    try:
        with httpx.Client(timeout=30.0, headers=headers, follow_redirects=True) as client:
            for attempt in range(2):
                resp = client.get(WIKIDATA_SPARQL_URL, params={"query": query, "format": "json"})
                if resp.status_code == 429 and attempt == 0:
                    time.sleep(3.0)
                    continue
                resp.raise_for_status()
                bindings = resp.json().get("results", {}).get("bindings", [])
                return parse_wikidata_bindings(bindings, min_lat, min_lon, max_lat, max_lon)
    except Exception as exc:
        logger.warning("Wikidata SPARQL falhou: %s", exc)
        return []
    return []
