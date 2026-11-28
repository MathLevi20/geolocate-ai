"""Ingestor de imagens próprias locais (EXIF GPS/heading ou manifesto JSON/CSV)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from PIL import Image, ExifTags

from app.ingest.mapillary import IngestCandidate


def _dms_to_deg(dms, ref: str) -> float | None:
    try:
        vals = [float(x) for x in dms]
        deg = vals[0] + vals[1] / 60.0 + vals[2] / 3600.0
        if ref in ("S", "W"):
            deg = -deg
        return deg
    except Exception:
        return None


def read_exif_gps(image_path: Path) -> tuple[float, float, float | None] | None:
    with Image.open(image_path) as img:
        exif = img.getexif()
        if not exif:
            return None
        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        if not gps_ifd:
            return None
        gps_tags = {ExifTags.GPSTags.get(k, k): v for k, v in gps_ifd.items()}
        lat = _dms_to_deg(gps_tags.get("GPSLatitude"), gps_tags.get("GPSLatitudeRef", "N"))
        lon = _dms_to_deg(gps_tags.get("GPSLongitude"), gps_tags.get("GPSLongitudeRef", "E"))
        if lat is None or lon is None:
            return None
        heading = gps_tags.get("GPSImgDirection")
        return lat, lon, float(heading) if heading is not None else None


def scan_local_folder(folder: Path) -> list[IngestCandidate]:
    """Lê manifesto (manifest.json/csv) ou extrai coordenadas do EXIF de imagens locais."""
    items: list[IngestCandidate] = []
    manifest_json = folder / "manifest.json"
    manifest_csv = folder / "manifest.csv"

    if manifest_json.exists():
        rows = json.loads(manifest_json.read_text(encoding="utf-8"))
        for row in rows:
            fpath = folder / row["filename"]
            if not fpath.exists():
                continue
            items.append(
                IngestCandidate(
                    source="own",
                    external_id=row.get("id") or fpath.name,
                    lat=float(row["lat"]),
                    lon=float(row["lon"]),
                    heading_deg=float(row["heading_deg"]) if row.get("heading_deg") is not None else None,
                    sequence_id=row.get("sequence_id"),
                    sequence_index=row.get("sequence_index"),
                    captured_at=None,
                    license_code="PROPRIETARY",
                    attribution=row.get("attribution") or "Acervo próprio GeoLocate AI",
                    title=row.get("title") or fpath.stem,
                    image_url=None,
                    local_file_path=str(fpath),
                    address_hint=row.get("address_hint"),
                )
            )
        return items

    if manifest_csv.exists():
        with manifest_csv.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                fpath = folder / row["filename"]
                if not fpath.exists():
                    continue
                items.append(
                    IngestCandidate(
                        source="own",
                        external_id=row.get("id") or fpath.name,
                        lat=float(row["lat"]),
                        lon=float(row["lon"]),
                        heading_deg=float(row["heading_deg"]) if row.get("heading_deg") else None,
                        sequence_id=row.get("sequence_id") or None,
                        sequence_index=int(row["sequence_index"]) if row.get("sequence_index") else None,
                        captured_at=None,
                        license_code="PROPRIETARY",
                        attribution=row.get("attribution") or "Acervo próprio GeoLocate AI",
                        title=row.get("title") or fpath.stem,
                        image_url=None,
                        local_file_path=str(fpath),
                        address_hint=row.get("address_hint") or None,
                    )
                )
        return items

    for p in sorted(folder.iterdir()):
        if p.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        gps = read_exif_gps(p)
        if gps is None:
            continue
        lat, lon, heading = gps
        items.append(
            IngestCandidate(
                source="own",
                external_id=p.name,
                lat=lat,
                lon=lon,
                heading_deg=heading,
                sequence_id=None,
                sequence_index=None,
                captured_at=None,
                license_code="PROPRIETARY",
                attribution="Acervo próprio GeoLocate AI",
                title=p.stem,
                image_url=None,
                local_file_path=str(p),
            )
        )
    return items
