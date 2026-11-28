"""Ingestor Wikimedia Commons Geosearch (fotos georreferenciadas abertas em Teresina)."""

from __future__ import annotations

import re
import httpx

from app.ingest.mapillary import IngestCandidate

WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text).strip()


def fetch_wikimedia_bbox(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    limit: int = 600,
    grid_n: int | None = None,
) -> list[IngestCandidate]:
    """Varre a caixa delimitadora em grade densa para coletar fotos georreferenciadas abertas."""
    if grid_n is None:
        span = max(abs(max_lat - min_lat), abs(max_lon - min_lon))
        grid_n = 12 if span >= 0.10 else 8
    centers = []
    for r in range(grid_n):
        for c in range(grid_n):
            clat = min_lat + (max_lat - min_lat) * (r + 0.5) / grid_n
            clon = min_lon + (max_lon - min_lon) * (c + 0.5) / grid_n
            centers.append((clat, clon))

    seen_pageids: dict[int, dict] = {}
    headers = {"User-Agent": "GeoLocateAI/0.1 (https://spearhead.local; contact@spearhead.local)"}
    with httpx.Client(timeout=20.0, headers=headers) as client:
        for clat, clon in centers:
            if len(seen_pageids) >= limit * 2:
                break
            gs_params = {
                "action": "query",
                "list": "geosearch",
                "gscoord": f"{clat:.6f}|{clon:.6f}",
                "gsradius": 2000,
                "gslimit": 250,
                "gsnamespace": 6,
                "format": "json",
            }
            resp = client.get(WIKIMEDIA_API_URL, params=gs_params)
            if resp.status_code != 200:
                continue
            for item in resp.json().get("query", {}).get("geosearch", []):
                lat = float(item["lat"])
                lon = float(item["lon"])
                if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
                    continue
                pid = int(item["pageid"])
                if pid not in seen_pageids:
                    seen_pageids[pid] = item

        if not seen_pageids:
            return []

        results: list[IngestCandidate] = []
        pids = list(seen_pageids.keys())
        for start in range(0, len(pids), 20):
            if len(results) >= limit:
                break
            chunk = pids[start : start + 20]
            info_params = {
                "action": "query",
                "pageids": "|".join(str(p) for p in chunk),
                "prop": "imageinfo",
                "iiprop": "url|extmetadata|mime",
                "iiurlwidth": 1024,
                "format": "json",
            }
            resp = client.get(WIKIMEDIA_API_URL, params=info_params)
            if resp.status_code != 200:
                continue
            pages = resp.json().get("query", {}).get("pages", {})
            for pid_str, page in pages.items():
                pid = int(pid_str)
                geo = seen_pageids.get(pid)
                iinfo_list = page.get("imageinfo") or []
                if not geo or not iinfo_list:
                    continue
                iinfo = iinfo_list[0]
                mime = iinfo.get("mime", "")
                if not mime.startswith("image/") or "svg" in mime or "tiff" in mime:
                    continue
                url = iinfo.get("thumburl") or iinfo.get("url")
                if not url:
                    continue
                ext = iinfo.get("extmetadata") or {}
                lic = _strip_html((ext.get("LicenseShortName") or {}).get("value", "CC-BY-SA"))
                artist = _strip_html((ext.get("Artist") or {}).get("value", "Wikimedia Commons"))
                title = str(page.get("title", "")).replace("File:", "")
                # Ignora capturas de satélite/mapas e eventos internos para manter foco em fachadas/ruas
                lower_title = title.lower()
                if any(
                    bad in lower_title
                    for bad in (
                        "iss ",
                        "satellite",
                        "mapa ",
                        "map_",
                        "brasão",
                        "flag",
                        "oficinas durante",
                        "congresso",
                        "palestra",
                    )
                ):
                    continue
                results.append(
                    IngestCandidate(
                        source="wikimedia",
                        external_id=str(pid),
                        lat=float(geo["lat"]),
                        lon=float(geo["lon"]),
                        heading_deg=None,
                        sequence_id=None,
                        sequence_index=None,
                        captured_at=None,
                        license_code=lic[:60] or "CC-BY-SA",
                        attribution=f"{artist[:160]} / Wikimedia Commons ({lic[:40]})",
                        title=title[:250],
                        image_url=str(url),
                        address_hint=title.rsplit(".", 1)[0].replace("_", " ")[:200],
                    )
                )
        return results
