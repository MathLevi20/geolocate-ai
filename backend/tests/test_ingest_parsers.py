"""Testes dos parsers OSM, Mapillary e KartaView."""

from __future__ import annotations

import io
from PIL import Image, ImageDraw
from sqlalchemy import select

from app.db.models import OsmBuilding, OsmRoad, ReferenceImage, Region
from app.ingest.kartaview import parse_kartaview_photos
from app.ingest.mapillary import generate_bbox_tiles, parse_mapillary_payload
from app.ingest.osm import import_osm_for_region
from app.ingest.pano import extract_pano_views
from app.ingest.panoramax import parse_panoramax_features
from app.ingest.pipeline import ingest_candidates


def test_parse_mapillary_payload():
    payload = {
        "data": [
            {
                "id": "123456",
                "computed_geometry": {"type": "Point", "coordinates": [-42.8015, -5.0892]},
                "computed_compass_angle": 142.5,
                "sequence": "seq_abc",
                "captured_at": 1700000000000,
                "thumb_1024_url": "https://example.org/img.jpg",
                "thumb_2048_url": "https://example.org/img2k.jpg",
                "is_pano": True,
                "creator": {"username": "teresina_mapper"},
            }
        ]
    }
    items = parse_mapillary_payload(payload)
    assert len(items) == 1
    assert items[0].source == "mapillary"
    assert items[0].lat == -5.0892
    assert items[0].lon == -42.8015
    assert items[0].heading_deg == 142.5
    assert items[0].license_code == "CC-BY-SA-4.0"
    assert items[0].is_equirectangular is True
    assert items[0].image_url == "https://example.org/img2k.jpg"


def test_generate_bbox_tiles_covers_teresina_full():
    tiles = generate_bbox_tiles(-5.19, -42.88, -4.98, -42.70, tile_km=2.0)
    assert len(tiles) >= 100
    assert min(t[0] for t in tiles) == -5.19
    assert max(t[2] for t in tiles) == -4.98
    assert min(t[1] for t in tiles) == -42.88
    assert max(t[3] for t in tiles) == -42.70


def test_extract_pano_views_and_pipeline_expansion(test_env):
    img = Image.new("RGB", (1024, 512), color=(45, 90, 140))
    draw = ImageDraw.Draw(img)
    for x in range(0, 1024, 64):
        draw.rectangle([x, 120, x + 36, 380], fill=(210, (x * 3) % 255, 80), outline=(15, 15, 15), width=3)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)

    views = extract_pano_views(buf.getvalue(), base_heading_deg=30.0)
    assert len(views) == 4
    assert [v[0] for v in views] == [0, 90, 180, 270]
    assert [v[1] for v in views] == [30.0, 120.0, 210.0, 300.0]

    pano_path = test_env["tmp_path"] / "pano_test.jpg"
    pano_path.write_bytes(buf.getvalue())

    SessionLocal = test_env["SessionLocal"]
    with SessionLocal() as db:
        region = db.scalar(select(Region).where(Region.slug == "teresina-centro-leste"))
        cand = parse_mapillary_payload(
            {
                "data": [
                    {
                        "id": "pano999",
                        "computed_geometry": {"type": "Point", "coordinates": [-42.801, -5.089]},
                        "computed_compass_angle": 30.0,
                        "is_pano": True,
                        "thumb_2048_url": "http://unused",
                    }
                ]
            }
        )[0]
        cand.local_file_path = str(pano_path)
        stats = ingest_candidates(db, region, [cand])
        assert stats["ingested"] == 4
        stored = db.scalars(
            select(ReferenceImage).where(ReferenceImage.region_id == region.id).order_by(ReferenceImage.id)
        ).all()
        assert len(stored) == 4
        assert all(s.is_pano_crop is True for s in stored)
        assert sorted(s.heading_deg for s in stored) == [30.0, 120.0, 210.0, 300.0]


def test_parse_panoramax_features():
    payload = {
        "features": [
            {
                "id": "55d552c7-ca70-4f2a-8616-1b7abf0576cf",
                "collection": "088a6838-68cc-4269-8b93-cf0887f1c834",
                "geometry": {"type": "Point", "coordinates": [-42.7899, -5.0858]},
                "properties": {
                    "datetime": "2023-02-06T21:03:04+00:00",
                    "license": "CC-BY-SA-4.0",
                    "view:azimuth": 243,
                    "geovisio:producer": "TeresinaMapper",
                    "geovisio:rank_in_collection": 280,
                },
                "assets": {"sd": {"href": "https://panoramax.openstreetmap.fr/sd.jpg"}},
            }
        ]
    }
    items = parse_panoramax_features(payload)
    assert len(items) == 1
    assert items[0].source == "panoramax"
    assert items[0].heading_deg == 243.0
    assert items[0].sequence_id == "088a6838-68cc-4269-8b93-cf0887f1c834"
    assert items[0].sequence_index == 280


def test_parse_kartaview_photos():
    payload = {
        "result": {
            "data": [
                {
                    "id": 999,
                    "lat": -5.076,
                    "lng": -42.791,
                    "heading": 45,
                    "sequenceId": 77,
                    "sequenceIndex": 4,
                    "shotDate": "2025-02-10 14:20:00",
                    "fileurlLTh": "https://example.org/kv.jpg",
                }
            ]
        }
    }
    items = parse_kartaview_photos(payload)
    assert len(items) == 1
    assert items[0].source == "kartaview"
    assert items[0].sequence_id == "77"
    assert items[0].heading_deg == 45.0


def test_import_osm_for_region(test_env):
    SessionLocal = test_env["SessionLocal"]
    mock_overpass = {
        "elements": [
            {
                "type": "way",
                "id": 1001,
                "tags": {"highway": "primary", "name": "Avenida Raul Lopes", "suburb": "Fátima"},
                "geometry": [{"lat": -5.075, "lon": -42.795}, {"lat": -5.070, "lon": -42.794}],
            },
            {
                "type": "way",
                "id": 2002,
                "tags": {
                    "building": "yes",
                    "name": "Ponte Estaiada",
                    "addr:street": "Avenida Raul Lopes",
                    "addr:suburb": "Ininga",
                },
                "center": {"lat": -5.069, "lon": -42.794},
            },
        ]
    }
    with SessionLocal() as db:
        region = db.scalar(select(Region).where(Region.slug == "teresina-centro-leste"))
        stats = import_osm_for_region(db, region, raw_data=mock_overpass)
        assert stats == {"roads": 1, "buildings": 1, "pois": 1}
        assert db.scalar(select(OsmRoad).where(OsmRoad.region_id == region.id)).name == "Avenida Raul Lopes"
        assert db.scalar(select(OsmBuilding).where(OsmBuilding.region_id == region.id)).name == "Ponte Estaiada"
