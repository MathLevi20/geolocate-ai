"""Ingestor KartaView API v2."""

from __future__ import annotations

from datetime import datetime
import httpx

from app.ingest.mapillary import IngestCandidate

KARTAVIEW_SEQ_URL = "https://api.kartaview.org/2.0/sequence/"
KARTAVIEW_PHOTO_URL = "https://api.kartaview.org/2.0/photo/"


def parse_kartaview_photos(payload: dict) -> list[IngestCandidate]:
    rows = payload.get("result", {}).get("data", [])
    items: list[IngestCandidate] = []
    for row in rows:
        lat = row.get("lat")
        lng = row.get("lng")
        url = row.get("fileurlProc") or row.get("fileurlLTh") or row.get("fileurl")
        if lat is None or lng is None or not url:
            continue
        shot_raw = row.get("shotDate")
        captured = None
        if isinstance(shot_raw, str) and shot_raw:
            try:
                captured = datetime.fromisoformat(shot_raw.replace("Z", "+00:00"))
            except ValueError:
                captured = None
        heading = row.get("heading")
        items.append(
            IngestCandidate(
                source="kartaview",
                external_id=str(row["id"]),
                lat=float(lat),
                lon=float(lng),
                heading_deg=float(heading) if heading is not None else None,
                sequence_id=str(row["sequenceId"]) if row.get("sequenceId") else None,
                sequence_index=int(row["sequenceIndex"])
                if row.get("sequenceIndex") is not None
                else None,
                captured_at=captured,
                license_code="CC-BY-SA-4.0",
                attribution="KartaView contributors (CC BY-SA 4.0)",
                title=None,
                image_url=str(url),
            )
        )
    return items


def fetch_kartaview_bbox(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    limit: int = 150,
) -> list[IngestCandidate]:
    items: list[IngestCandidate] = []
    params = {
        "bbTopLeft": f"{max_lat},{min_lon}",
        "bbBottomRight": f"{min_lat},{max_lon}",
        "ipp": 50,
    }
    with httpx.Client(timeout=20.0, headers={"User-Agent": "GeoLocateAI/0.1"}) as client:
        seq_resp = client.get(KARTAVIEW_SEQ_URL, params=params)
        if seq_resp.status_code != 200:
            return []
        sequences = seq_resp.json().get("result", {}).get("data", [])
        for seq in sequences:
            seq_id = seq.get("id")
            if not seq_id:
                continue
            p_resp = client.get(
                KARTAVIEW_PHOTO_URL, params={"sequenceId": seq_id, "ipp": 100}
            )
            if p_resp.status_code != 200:
                continue
            items.extend(parse_kartaview_photos(p_resp.json()))
            if len(items) >= limit:
                break
    return items[:limit]
