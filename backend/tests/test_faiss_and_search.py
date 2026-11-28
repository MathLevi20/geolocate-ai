"""Testes end-to-end do pipeline de ingestão, FAISS, geocodificação OSM e busca API."""

from __future__ import annotations

import io
import json
from PIL import Image, ImageDraw
from sqlalchemy import select

from app.db.models import OsmRoad, Region
from app.ingest.mapillary import IngestCandidate
from app.ingest.pipeline import ingest_candidates


def _make_scene_image(path, seed_idx: int) -> None:
    """Gera cena sintética estruturalmente distinta para cada ponto geográfico."""
    img = Image.new("RGB", (320, 240), color=(30 + (seed_idx * 17) % 180, 70 + (seed_idx * 31) % 140, 120))
    draw = ImageDraw.Draw(img)
    # Desenha geometria única de fachada/rua
    x0 = 20 + (seed_idx * 19) % 140
    draw.rectangle([x0, 40, x0 + 90, 200], fill=(220, 200 - (seed_idx * 15) % 150, 60), outline=(10, 10, 10), width=4)
    for win in range(3):
        wx = x0 + 12 + win * 26
        draw.rectangle([wx, 65, wx + 16, 105], fill=(20, 40, 90))
    img.save(path, format="JPEG", quality=92)


def test_end_to_end_teresina_search_and_feedback(client, test_env):
    SessionLocal = test_env["SessionLocal"]
    tmp_path = test_env["tmp_path"]
    src_dir = tmp_path / "raw_scenes"
    src_dir.mkdir(parents=True, exist_ok=True)

    with SessionLocal() as db:
        region = db.scalar(select(Region).where(Region.slug == "teresina-centro-leste"))
        assert region is not None

        # Seed de via OSM real em Teresina
        db.add(
            OsmRoad(
                region_id=region.id,
                osm_id=187871661,
                name="Avenida Frei Serafim",
                highway="primary",
                suburb="Centro",
                center_lat=-5.0885,
                center_lon=-42.8045,
                geometry_geojson=json.dumps(
                    {"type": "LineString", "coordinates": [[-42.81, -5.0885], [-42.798, -5.0885]]}
                ),
            )
        )
        db.commit()

        cands: list[IngestCandidate] = []
        for idx in range(12):
            fpath = src_dir / f"scene_{idx}.jpg"
            _make_scene_image(fpath, idx)
            cands.append(
                IngestCandidate(
                    source="own",
                    external_id=f"the_{idx}",
                    lat=-5.0885 + idx * 0.0012,
                    lon=-42.8045 + idx * 0.0011,
                    heading_deg=float((idx * 30) % 360),
                    sequence_id="seq_teresina",
                    sequence_index=idx,
                    captured_at=None,
                    license_code="PROPRIETARY",
                    attribution="Acervo Piloto Teresina",
                    title=f"Ponto Teresina {idx}",
                    image_url=None,
                    local_file_path=str(fpath),
                )
            )
        stats = ingest_candidates(db, region, cands)
        assert stats["ingested"] == 12

    # Verifica regiões e cobertura
    reg_resp = client.get("/api/regions")
    assert reg_resp.status_code == 200
    teresina = next(r for r in reg_resp.json() if r["slug"] == "teresina-centro-leste")
    assert teresina["faiss_count"] == 12
    assert teresina["osm_roads_count"] == 1

    cov_resp = client.get("/api/regions/teresina-centro-leste/coverage")
    assert cov_resp.status_code == 200
    assert len(cov_resp.json()["features"]) == 12

    # Consulta usando cena 0 (localizada na Av. Frei Serafim) com pequeno crop/perturbação
    with Image.open(src_dir / "scene_0.jpg") as im:
        cropped = im.crop((8, 6, 312, 234))
        q_buf = io.BytesIO()
        cropped.save(q_buf, format="JPEG")

    search_resp = client.post(
        "/api/search",
        data={"region_slug": "teresina-centro-leste"},
        files={"image": ("query.jpg", q_buf.getvalue(), "image/jpeg")},
    )
    assert search_resp.status_code == 200
    job_id = search_resp.json()["job_id"]

    res_resp = client.get(f"/api/search/{job_id}")
    assert res_resp.status_code == 200
    data = res_resp.json()
    assert data["status"] == "done"
    assert "NÃO representam probabilidade" in data["disclaimer"]
    assert len(data["candidates"]) == 10
    top1 = data["candidates"][0]
    assert top1["title"] == "Ponto Teresina 0"
    assert "Avenida Frei Serafim" in top1["address"]

    # Testa vizinhos e feedback humano
    nb_resp = client.get(f"/api/candidates/{top1['reference_image_id']}/neighbors")
    assert nb_resp.status_code == 200
    assert len(nb_resp.json()["neighbors"]) >= 1

    fb_resp = client.post(
        f"/api/search/{job_id}/feedback",
        json={"candidate_id": top1["id"], "label": "confirmed"},
    )
    assert fb_resp.status_code == 200
    assert fb_resp.json()["human_label"] == "confirmed"
