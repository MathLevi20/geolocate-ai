"""Testes de enriquecimento: CNEFE IBGE, OSM POIs/mídia, Wikidata, Gazetteer e Analytics."""

from __future__ import annotations

import io

from sqlalchemy import select

from app.db.models import PlaceGazetteer, Region
from app.ingest.cnefe import parse_cnefe_csv_stream
from app.ingest.osm import extract_osm_media_candidates, import_osm_for_region
from app.ingest.wikidata import parse_wikidata_bindings
from app.services.geo import (
    compute_region_analytics,
    match_ocr_to_gazetteer,
    reverse_geocode_osm,
    search_place_gazetteer,
)


def _cnefe_row(
    cod_mun: str,
    cep: str,
    localidade: str,
    tipo_seg: str,
    nome_logr: str,
    num: str,
    lat: str,
    lon: str,
    estab: str,
) -> str:
    cols = {
        "COD_UNICO_ENDERECO": "1",
        "COD_UF": "22",
        "COD_MUNICIPIO": cod_mun,
        "CEP": cep,
        "DSC_LOCALIDADE": localidade,
        "NOM_TIPO_SEGLOGR": tipo_seg,
        "NOM_SEGLOGR": nome_logr,
        "NUM_ENDERECO": num,
        "DSC_MODIFICADOR": "SN",
        "LATITUDE": lat,
        "LONGITUDE": lon,
        "NV_GEO_COORD": "1",
        "COD_ESPECIE": "6" if estab else "1",
        "DSC_ESTABELECIMENTO": estab,
    }
    headers = [
        "COD_UNICO_ENDERECO", "COD_UF", "COD_MUNICIPIO", "COD_DISTRITO", "COD_SUBDISTRITO",
        "COD_SETOR", "NUM_QUADRA", "NUM_FACE", "CEP", "DSC_LOCALIDADE", "NOM_TIPO_SEGLOGR",
        "NOM_TITULO_SEGLOGR", "NOM_SEGLOGR", "NUM_ENDERECO", "DSC_MODIFICADOR",
        "NOM_COMP_ELEM1", "VAL_COMP_ELEM1", "NOM_COMP_ELEM2", "VAL_COMP_ELEM2",
        "NOM_COMP_ELEM3", "VAL_COMP_ELEM3", "NOM_COMP_ELEM4", "VAL_COMP_ELEM4",
        "NOM_COMP_ELEM5", "VAL_COMP_ELEM5", "LATITUDE", "LONGITUDE", "NV_GEO_COORD",
        "COD_ESPECIE", "DSC_ESTABELECIMENTO",
    ]
    return ";".join(cols.get(h, "") for h in headers)


def test_parse_cnefe_csv_stream():
    header = ";".join([
        "COD_UNICO_ENDERECO", "COD_UF", "COD_MUNICIPIO", "COD_DISTRITO", "COD_SUBDISTRITO",
        "COD_SETOR", "NUM_QUADRA", "NUM_FACE", "CEP", "DSC_LOCALIDADE", "NOM_TIPO_SEGLOGR",
        "NOM_TITULO_SEGLOGR", "NOM_SEGLOGR", "NUM_ENDERECO", "DSC_MODIFICADOR",
        "NOM_COMP_ELEM1", "VAL_COMP_ELEM1", "NOM_COMP_ELEM2", "VAL_COMP_ELEM2",
        "NOM_COMP_ELEM3", "VAL_COMP_ELEM3", "NOM_COMP_ELEM4", "VAL_COMP_ELEM4",
        "NOM_COMP_ELEM5", "VAL_COMP_ELEM5", "LATITUDE", "LONGITUDE", "NV_GEO_COORD",
        "COD_ESPECIE", "DSC_ESTABELECIMENTO",
    ])
    csv_data = "\n".join(
        [
            header,
            _cnefe_row("2211001", "64001020", "CENTRO", "AVENIDA", "FREI SERAFIM", "1500", "-5.0890", "-42.8010", "FARMACIA POPULAR PIAUI"),
            _cnefe_row("2211001", "64001020", "CENTRO", "AVENIDA", "FREI SERAFIM", "1520", "-5.0892", "-42.8015", ""),
            _cnefe_row("2211001", "64001020", "CENTRO", "AVENIDA", "FREI SERAFIM", "1530", "-5.0893", "-42.8016", "VAGO"),
            _cnefe_row("2200103", "64100000", "OUTRA CIDADE", "RUA", "XYZ", "10", "-5.0890", "-42.8010", "FORA TERESINA"),
        ]
    )
    estabs, addrs = parse_cnefe_csv_stream(
        io.StringIO(csv_data), min_lat=-5.12, min_lon=-42.84, max_lat=-5.05, max_lon=-42.76
    )
    assert len(estabs) == 1
    assert estabs[0]["name"] == "Farmacia Popular Piaui"
    assert estabs[0]["cep"] == "64001020"
    assert len(addrs) == 2
    assert addrs[0]["street"] == "Avenida Frei Serafim"
    assert addrs[0]["housenumber"] == "1520"


def test_extract_osm_media_and_wikidata_parsers():
    raw_osm = {
        "elements": [
            {
                "type": "node",
                "id": 1001,
                "lat": -5.088,
                "lon": -42.804,
                "tags": {"name": "Igreja São Benedito", "wikimedia_commons": "File:SaoBeneditoTHE.jpg"},
            },
            {
                "type": "node",
                "id": 1002,
                "lat": -5.070,
                "lon": -42.798,
                "tags": {
                    "name": "Ponte Estaiada",
                    "panoramax": "12345678-1234-1234-1234-1234567890ab",
                },
            },
        ]
    }
    media = extract_osm_media_candidates(raw_osm)
    assert len(media) == 2
    assert media[0].source == "osm_media"
    assert "Special:FilePath/SaoBeneditoTHE.jpg" in media[0].image_url
    assert media[1].image_url.endswith("/12345678-1234-1234-1234-1234567890ab/sd.jpg")

    wd = parse_wikidata_bindings(
        [
            {
                "item": {"value": "http://www.wikidata.org/entity/Q10351335"},
                "itemLabel": {"value": "Ponte Estaiada João Isidoro França"},
                "itemDescription": {"value": "ponte estaiada em Teresina"},
                "coord": {"value": "Point(-42.7989 -5.0702)"},
                "img": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Ponte_Estaiada.jpg"},
            }
        ],
        min_lat=-5.2,
        min_lon=-42.9,
        max_lat=-4.9,
        max_lon=-42.6,
    )
    assert len(wd) == 1
    assert wd[0].source == "wikidata"
    assert wd[0].external_id == "Q10351335"


def test_gazetteer_ocr_matching_and_enriched_api(test_env, client):
    SessionLocal = test_env["SessionLocal"]
    with SessionLocal() as db_session:
        region = db_session.scalar(select(Region).where(Region.slug == "teresina-centro-leste"))
        assert region is not None

        import_osm_for_region(
            db_session,
            region,
            raw_data={
                "elements": [
                    {
                        "type": "way",
                        "id": 5001,
                        "tags": {"highway": "primary", "name": "Avenida Frei Serafim"},
                        "geometry": [{"lat": -5.089, "lon": -42.805}, {"lat": -5.089, "lon": -42.799}],
                    },
                    {
                        "type": "node",
                        "id": 5002,
                        "lat": -5.0891,
                        "lon": -42.8011,
                        "tags": {
                            "amenity": "pharmacy",
                            "name": "Farmácia Central do Piauí",
                            "addr:street": "Avenida Frei Serafim",
                        },
                    },
                ]
            },
        )

        db_session.add(
            PlaceGazetteer(
                region_id=region.id,
                source="cnefe_estab",
                kind="estabelecimento",
                name="Padaria Sabor Do Centro",
                street="Rua Paissandu",
                housenumber="840",
                suburb="Centro",
                cep="64001120",
                display_label="Padaria Sabor Do Centro · Rua Paissandu, 840 · Centro",
                search_text="padaria sabor do centro rua paissandu 840 centro 64001120",
                lat=-5.0902,
                lon=-42.8115,
            )
        )
        db_session.commit()

        addr = reverse_geocode_osm(db_session, region.id, -5.09021, -42.81151)
        assert "Rua Paissandu, 840" in addr
        assert "Padaria Sabor Do Centro" in addr

        hits = search_place_gazetteer(db_session, region.id, "Padaria Sabor")
        assert len(hits) >= 1
        assert hits[0]["name"] == "Padaria Sabor Do Centro"

        ocr_hits = match_ocr_to_gazetteer(db_session, region.id, "PADARIA SABOR DO CENTRO | TERESINA")
        assert len(ocr_hits) >= 1
        assert ocr_hits[0]["cep"] == "64001120"

        analytics = compute_region_analytics(db_session, region)
        assert analytics["total_named_streets"] >= 1
        assert analytics["gazetteer_total"] >= 2

    r_reg = client.get("/api/regions")
    assert r_reg.status_code == 200
    assert r_reg.json()[0]["gazetteer_count"] >= 2
    r_ana = client.get("/api/regions/teresina-centro-leste/analytics")
    assert r_ana.status_code == 200
    assert r_ana.json()["gazetteer_total"] >= 2
    r_rds = client.get("/api/regions/teresina-centro-leste/roads")
    assert r_rds.status_code == 200
    assert r_rds.json()["type"] == "FeatureCollection"
    r_gaz = client.get("/api/gazetteer/search", params={"q": "Paissandu", "region_slug": "teresina-centro-leste"})
    assert r_gaz.status_code == 200
    assert len(r_gaz.json()["results"]) >= 1
