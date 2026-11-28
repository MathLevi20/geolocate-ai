"""Inicialização idempotente de schema, PostGIS e regiões padrão (Teresina, PI)."""

import json
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.db.models import Base, Region


def _bbox_polygon_geojson(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> str:
    return json.dumps(
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [min_lon, min_lat],
                    [max_lon, min_lat],
                    [max_lon, max_lat],
                    [min_lon, max_lat],
                    [min_lon, min_lat],
                ]
            ],
        }
    )


DEFAULT_REGIONS = [
    {
        "slug": "teresina-centro-leste",
        "name": "Teresina — Centro, Frei Serafim & Zona Leste",
        "city": "Teresina",
        "state": "PI",
        "country": "Brasil",
        "min_lat": -5.1150,
        "min_lon": -42.8350,
        "max_lat": -5.0550,
        "max_lon": -42.7600,
    },
    {
        "slug": "teresina-full",
        "name": "Teresina — Município Completo (Urbano + Rural)",
        "city": "Teresina",
        "state": "PI",
        "country": "Brasil",
        "min_lat": -5.5800,
        "min_lon": -42.9500,
        "max_lat": -4.7900,
        "max_lon": -42.6000,
    },
]


def ensure_schema(engine: Engine) -> None:
    """Cria tabelas, habilita PostGIS quando em PostgreSQL e semeia regiões piloto."""
    is_pg = engine.dialect.name == "postgresql"
    if is_pg:
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS unaccent"))

    Base.metadata.create_all(bind=engine)

    if is_pg:
        # Colunas geométricas PostGIS nativas + índices GiST/GIN para consultas espaciais e textuais
        pg_ddl = [
            "ALTER TABLE regions ADD COLUMN IF NOT EXISTS geom geometry(Polygon, 4326)",
            "ALTER TABLE reference_images ADD COLUMN IF NOT EXISTS geom geometry(Point, 4326)",
            "ALTER TABLE osm_roads ADD COLUMN IF NOT EXISTS geom geometry(Geometry, 4326)",
            "ALTER TABLE osm_buildings ADD COLUMN IF NOT EXISTS geom geometry(Point, 4326)",
            "ALTER TABLE place_gazetteer ADD COLUMN IF NOT EXISTS geom geometry(Point, 4326)",
            "ALTER TABLE search_jobs ADD COLUMN IF NOT EXISTS gazetteer_hits_json TEXT DEFAULT '[]'",
            "CREATE INDEX IF NOT EXISTS idx_regions_geom ON regions USING GIST (geom)",
            "CREATE INDEX IF NOT EXISTS idx_reference_images_geom ON reference_images USING GIST (geom)",
            "CREATE INDEX IF NOT EXISTS idx_osm_roads_geom ON osm_roads USING GIST (geom)",
            "CREATE INDEX IF NOT EXISTS idx_osm_buildings_geom ON osm_buildings USING GIST (geom)",
            "CREATE INDEX IF NOT EXISTS idx_place_gazetteer_geom ON place_gazetteer USING GIST (geom)",
            "CREATE INDEX IF NOT EXISTS idx_place_gazetteer_search_trgm ON place_gazetteer USING GIN (search_text gin_trgm_ops)",
            "CREATE INDEX IF NOT EXISTS idx_osm_roads_name_trgm ON osm_roads USING GIN (name gin_trgm_ops)",
        ]
        with engine.begin() as conn:
            for stmt in pg_ddl:
                conn.execute(text(stmt))

    with Session(engine) as session:
        for item in DEFAULT_REGIONS:
            exists = session.scalar(select(Region).where(Region.slug == item["slug"]))
            geojson = _bbox_polygon_geojson(
                item["min_lon"], item["min_lat"], item["max_lon"], item["max_lat"]
            )
            if exists is None:
                reg = Region(**item, boundary_geojson=geojson, status="active")
                session.add(reg)
                session.flush()
                if is_pg:
                    session.execute(
                        text(
                            "UPDATE regions SET geom = ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326) WHERE id = :id"
                        ),
                        {"gj": geojson, "id": reg.id},
                    )
            elif (
                abs(exists.min_lat - item["min_lat"]) > 1e-4
                or abs(exists.max_lat - item["max_lat"]) > 1e-4
                or abs(exists.min_lon - item["min_lon"]) > 1e-4
                or abs(exists.max_lon - item["max_lon"]) > 1e-4
            ):
                exists.name = item["name"]
                exists.min_lat = item["min_lat"]
                exists.min_lon = item["min_lon"]
                exists.max_lat = item["max_lat"]
                exists.max_lon = item["max_lon"]
                exists.boundary_geojson = geojson
                if is_pg:
                    session.execute(
                        text(
                            "UPDATE regions SET geom = ST_SetSRID(ST_GeomFromGeoJSON(:gj), 4326) WHERE id = :id"
                        ),
                        {"gj": geojson, "id": exists.id},
                    )
        session.commit()
