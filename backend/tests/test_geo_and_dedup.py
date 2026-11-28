"""Testes de sanitização EXIF, geometria GeoJSON, deduplicação e Geo-NMS."""

from __future__ import annotations

import io
import json
from PIL import Image

from app.ingest.mapillary import IngestCandidate
from app.ingest.pipeline import is_space_angular_duplicate
from app.ml.reranker import CandidateDraft, apply_geo_nms
from app.services.geo import point_in_geojson, strip_exif_and_save


def test_strip_exif_removes_gps_metadata(tmp_path):
    img = Image.new("RGB", (320, 240), color=(40, 120, 200))
    exif = Image.Exif()
    exif[271] = "FakeCameraBrand"
    exif[34853] = {1: "S", 2: (5, 5, 20), 3: "W", 4: (42, 48, 3)}
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)

    out_path, sha = strip_exif_and_save(buf.getvalue(), tmp_path / "clean.jpg")
    assert out_path.exists()
    assert len(sha) == 64

    with Image.open(out_path) as cleaned:
        cleaned_exif = cleaned.getexif()
        assert 271 not in cleaned_exif
        assert 34853 not in cleaned_exif


def test_point_in_geojson_teresina_polygon():
    poly = json.dumps(
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [-42.83, -5.11],
                    [-42.77, -5.11],
                    [-42.77, -5.06],
                    [-42.83, -5.06],
                    [-42.83, -5.11],
                ]
            ],
        }
    )
    # Av. Frei Serafim (-5.088, -42.805) deve estar dentro
    assert point_in_geojson(-42.805, -5.088, poly) is True
    # Ponto distante fora da caixa
    assert point_in_geojson(-42.90, -5.20, poly) is False


def test_space_angular_dedup_and_geo_nms():
    existing = [(-5.0890, -42.8010, 90.0)]
    near_same_dir = IngestCandidate(
        source="mapillary",
        external_id="2",
        lat=-5.08901,
        lon=-42.80101,
        heading_deg=95.0,
        sequence_id="s1",
        sequence_index=2,
        captured_at=None,
        license_code="CC-BY-SA-4.0",
        attribution="x",
        title=None,
        image_url="http://x",
    )
    near_opposite_dir = IngestCandidate(
        source="mapillary",
        external_id="3",
        lat=-5.08901,
        lon=-42.80101,
        heading_deg=270.0,
        sequence_id="s1",
        sequence_index=3,
        captured_at=None,
        license_code="CC-BY-SA-4.0",
        attribution="x",
        title=None,
        image_url="http://x",
    )
    assert is_space_angular_duplicate(near_same_dir, existing) is True
    assert is_space_angular_duplicate(near_opposite_dir, existing) is False

    drafts = [
        CandidateDraft(1, -5.0890, -42.8010, 90.0, "/a", None, "A", "Rua A", 0.92),
        CandidateDraft(2, -5.08905, -42.80105, 100.0, "/b", None, "B", "Rua A", 0.89),
        CandidateDraft(3, -5.0750, -42.7900, 90.0, "/c", None, "C", "Rua C", 0.80),
    ]
    nms = apply_geo_nms(drafts, radius_meters=25.0, max_heading_diff=35.0)
    assert len(nms) == 2
    assert nms[0].reference_image_id == 1
    assert nms[0].cluster_size == 2
    assert nms[1].reference_image_id == 3
