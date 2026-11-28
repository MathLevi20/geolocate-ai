"""Ingestor Google Street View (Metadata + Static API) para fotos de nível de rua.

Fluxo:
1. Gera uma grade em metros sobre a bounding box.
2. Consulta a Metadata API (gratuita, não consome cota de imagens) em cada ponto,
   que faz "snap" para o panorama mais próximo dentro de `search_radius_m`.
3. Deduplica pelo `pano_id` (vários pontos da grade caem no mesmo panorama).
4. Para cada panorama, baixa N vistas direcionais (ex.: 0/90/180/270°) da
   Static API usando `pano=<id>` e salva em cache local.

As imagens são baixadas aqui (e não pelo pipeline) para que a API key nunca
seja persistida no banco (`source_url`) e para que reexecuções reaproveitem o
cache em vez de pagar novamente pelas mesmas imagens.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx

from app.config import settings
from app.ingest.mapillary import IngestCandidate

logger = logging.getLogger(__name__)

METADATA_URL = "https://maps.googleapis.com/maps/api/streetview/metadata"
STATIC_URL = "https://maps.googleapis.com/maps/api/streetview"
MAX_STATIC_SIZE = 640  # limite da Static API sem plano premium
RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass(frozen=True)
class PanoMeta:
    pano_id: str
    lat: float
    lon: float
    captured_at: datetime | None
    copyright: str

    @property
    def is_official(self) -> bool:
        """Panoramas capturados pelo próprio Google (exclui fotos de usuários)."""
        return "google" in self.copyright.lower()


class GoogleStreetViewError(RuntimeError):
    pass


# --------------------------------------------------------------------------- helpers


def generate_grid_points(
    min_lat: float, min_lon: float, max_lat: float, max_lon: float, spacing_m: float
) -> list[tuple[float, float]]:
    """Grade regular com espaçamento aproximado em metros (centros das células)."""
    spacing_m = max(5.0, spacing_m)
    mid_lat = math.radians((min_lat + max_lat) / 2.0)
    m_per_deg_lat = 111_320.0
    m_per_deg_lon = 111_320.0 * max(0.2, math.cos(mid_lat))

    n_lat = max(1, math.ceil(abs(max_lat - min_lat) * m_per_deg_lat / spacing_m))
    n_lon = max(1, math.ceil(abs(max_lon - min_lon) * m_per_deg_lon / spacing_m))
    dlat = (max_lat - min_lat) / n_lat
    dlon = (max_lon - min_lon) / n_lon
    return [
        (min_lat + (i + 0.5) * dlat, min_lon + (j + 0.5) * dlon)
        for i in range(n_lat)
        for j in range(n_lon)
    ]


def parse_pano_date(raw: str | None) -> datetime | None:
    """A Metadata API retorna 'YYYY-MM' (às vezes só 'YYYY')."""
    if not raw:
        return None
    for fmt in ("%Y-%m", "%Y"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def parse_metadata(payload: dict) -> PanoMeta | None:
    if payload.get("status") != "OK" or not payload.get("pano_id"):
        return None
    loc = payload.get("location") or {}
    if "lat" not in loc or "lng" not in loc:
        return None
    return PanoMeta(
        pano_id=str(payload["pano_id"]),
        lat=float(loc["lat"]),
        lon=float(loc["lng"]),
        captured_at=parse_pano_date(payload.get("date")),
        copyright=str(payload.get("copyright") or "© Google"),
    )


def sign_url(url: str, secret: str) -> str:
    """Assina a URL com o 'URL signing secret' do Google Maps Platform (HMAC-SHA1)."""
    parsed = urlparse(url)
    to_sign = f"{parsed.path}?{parsed.query}".encode()
    key = base64.urlsafe_b64decode(secret)
    sig = base64.urlsafe_b64encode(hmac.new(key, to_sign, hashlib.sha1).digest()).decode()
    return f"{url}&signature={sig}"


def build_static_params(
    pano_id: str, heading: float, pitch: float, fov: int, size: int
) -> dict[str, str]:
    size = max(64, min(MAX_STATIC_SIZE, size))
    return {
        "size": f"{size}x{size}",
        "pano": pano_id,
        "heading": f"{heading % 360:.1f}",
        "pitch": f"{pitch:.1f}",
        "fov": str(max(10, min(120, fov))),
        # 404 em vez da imagem cinza "Sorry, we have no imagery here"
        "return_error_code": "true",
    }


class _Client:
    """Wrapper httpx com API key, assinatura opcional e retry com backoff."""

    def __init__(self, api_key: str, signing_secret: str | None, max_retries: int = 4):
        self.api_key = api_key
        self.signing_secret = signing_secret or None
        self.max_retries = max_retries
        self.http = httpx.Client(timeout=20.0, follow_redirects=True)

    def close(self) -> None:
        self.http.close()

    def _url(self, base: str, params: dict[str, str]) -> str:
        url = f"{base}?{urlencode({**params, 'key': self.api_key})}"
        return sign_url(url, self.signing_secret) if self.signing_secret else url

    def get(self, base: str, params: dict[str, str]) -> httpx.Response:
        url = self._url(base, params)
        delay = 1.0
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.http.get(url)
            except httpx.TransportError:
                if attempt == self.max_retries:
                    raise
            else:
                if resp.status_code not in RETRY_STATUS or attempt == self.max_retries:
                    return resp
            time.sleep(delay)
            delay = min(delay * 2, 16.0)
        raise AssertionError("unreachable")


# --------------------------------------------------------------------------- core


def _fetch_metadata(client: _Client, lat: float, lon: float, radius_m: int, outdoor_only: bool) -> PanoMeta | None:
    params = {"location": f"{lat:.6f},{lon:.6f}", "radius": str(radius_m)}
    if outdoor_only:
        params["source"] = "outdoor"
    resp = client.get(METADATA_URL, params)
    if resp.status_code != 200:
        logger.debug("Metadata HTTP %d em (%.6f, %.6f)", resp.status_code, lat, lon)
        return None
    data = resp.json()
    status = data.get("status")
    if status in {"REQUEST_DENIED", "OVER_QUERY_LIMIT", "INVALID_REQUEST"}:
        raise GoogleStreetViewError(f"Metadata API: {status} — {data.get('error_message', '')}".strip())
    return parse_metadata(data)


def discover_panoramas(
    client: _Client,
    points: list[tuple[float, float]],
    radius_m: int,
    outdoor_only: bool,
    official_only: bool,
    max_panos: int,
    workers: int,
) -> list[PanoMeta]:
    panos: dict[str, PanoMeta] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        # Processa em lotes para poder parar cedo ao atingir max_panos
        batch = max(1, workers) * 8
        for start in range(0, len(points), batch):
            chunk = points[start : start + batch]
            for meta in pool.map(lambda p: _fetch_metadata(client, p[0], p[1], radius_m, outdoor_only), chunk):
                if meta is None or meta.pano_id in panos:
                    continue
                if official_only and not meta.is_official:
                    continue
                panos[meta.pano_id] = meta
            if len(panos) >= max_panos:
                break
            logger.info(
                "Google Street View metadata: %d/%d pontos consultados, %d panoramas únicos",
                min(start + batch, len(points)), len(points), len(panos),
            )
    return list(panos.values())[:max_panos]


def fetch_street_view_images(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    *,
    spacing_m: float = 30.0,
    search_radius_m: int = 25,
    headings: tuple[float, ...] = (0.0, 90.0, 180.0, 270.0),
    pitch: float = 0.0,
    fov: int = 90,
    size: int = 640,
    max_results: int = 400,
    outdoor_only: bool = True,
    official_only: bool = True,
    workers: int = 8,
    cache_dir: Path | None = None,
    api_key: str | None = None,
    signing_secret: str | None = None,
) -> list[IngestCandidate]:
    """Descobre panoramas do Street View na bbox e baixa vistas direcionais.

    `max_results` limita o número de *imagens* (= panoramas × len(headings)),
    que é o que a Static API cobra. A Metadata API é gratuita.

    Retorna IngestCandidate com `local_file_path` preenchido (imagem em cache)
    e `image_url` sem API key, prontos para `ingest_candidates`.
    """
    key = api_key or settings.google_maps_api_key
    if not key:
        raise GoogleStreetViewError("GOOGLE_MAPS_API_KEY não definido.")
    secret = signing_secret if signing_secret is not None else settings.google_maps_signing_secret
    headings = tuple(headings) or (0.0,)
    cache = Path(cache_dir or Path(settings.data_dir) / "cache" / "google_streetview")
    cache.mkdir(parents=True, exist_ok=True)

    max_panos = max(1, math.ceil(max_results / len(headings)))
    points = generate_grid_points(min_lat, min_lon, max_lat, max_lon, spacing_m)
    logger.info(
        "Google Street View: grade de %d pontos (%.0f m), até %d panoramas × %d direções",
        len(points), spacing_m, max_panos, len(headings),
    )

    client = _Client(key, secret)
    try:
        panos = discover_panoramas(
            client, points, search_radius_m, outdoor_only, official_only, max_panos, workers
        )
        logger.info("Google Street View: %d panoramas únicos encontrados", len(panos))

        jobs = [(p, h) for p in panos for h in headings][:max_results]

        def download(job: tuple[PanoMeta, float]) -> IngestCandidate | None:
            pano, heading = job
            params = build_static_params(pano.pano_id, heading, pitch, fov, size)
            ext_id = f"{pano.pano_id}_h{int(round(heading % 360)):03d}"
            path = cache / f"{ext_id}.jpg"
            if not path.exists() or path.stat().st_size == 0:
                resp = client.get(STATIC_URL, params)
                ctype = resp.headers.get("content-type", "")
                if resp.status_code != 200 or not ctype.startswith("image/"):
                    logger.debug("Static API HTTP %d para %s", resp.status_code, ext_id)
                    return None
                tmp = path.with_suffix(".part")
                tmp.write_bytes(resp.content)
                tmp.replace(path)
            return IngestCandidate(
                source="google_streetview",
                external_id=ext_id,
                lat=pano.lat,
                lon=pano.lon,
                heading_deg=heading % 360,
                sequence_id=pano.pano_id,
                sequence_index=None,
                captured_at=pano.captured_at,
                license_code="Google-Maps-Platform-ToS",
                attribution=f"{pano.copyright} / Google Street View",
                title=f"Street View {pano.lat:.5f}, {pano.lon:.5f} ({heading % 360:.0f}°)",
                image_url=f"{STATIC_URL}?{urlencode(params)}",  # sem key
                local_file_path=str(path),
                is_pano_crop=True,
            )

        candidates: list[IngestCandidate] = []
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for cand in pool.map(download, jobs):
                if cand is not None:
                    candidates.append(cand)
    finally:
        client.close()

    logger.info(
        "Google Street View: %d imagens prontas (%d falharam, limite=%d)",
        len(candidates), len(jobs) - len(candidates), max_results,
    )
    return candidates
