"""Script de inicialização e enriquecimento de Teresina (PI): OSM, IBGE CNEFE, Panoramax, Wikimedia, Wikidata e FAISS."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.config import settings
from app.db.models import Region
from app.db.schema import ensure_schema
from app.db.session import SessionLocal, engine
from app.ingest.cnefe import import_cnefe_for_regions
from app.ingest.kartaview import fetch_kartaview_bbox
from app.ingest.local_folder import scan_local_folder
from app.ingest.mapillary import IngestCandidate, fetch_mapillary_bbox
from app.ingest.googlemaps import fetch_street_view_images
from app.ingest.osm import (
    enrich_unnamed_roads_from_cnefe,
    extract_osm_media_candidates,
    fetch_osm_overpass,
    import_osm_for_region,
)
from app.ingest.panoramax import fetch_panoramax_bbox
from app.ingest.pipeline import ingest_candidates
from app.ingest.wikidata import fetch_wikidata_bbox
from app.ingest.wikimedia import fetch_wikimedia_bbox

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("bootstrap_teresina")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap e enriquecimento de Teresina-PI para GeoLocate AI")
    parser.add_argument("--region", default="teresina-centro-leste", help="Slug da região")
    parser.add_argument("--skip-osm", action="store_true", help="Não consultar Overpass OSM")
    parser.add_argument("--skip-cnefe", action="store_true", help="Não importar IBGE CNEFE")
    parser.add_argument("--only-cnefe", action="store_true", help="Importar apenas IBGE CNEFE")
    parser.add_argument("--only-mapillary", action="store_true", help="Ingerir apenas Mapillary")
    parser.add_argument("--only-panoramax", action="store_true", help="Ingerir apenas Panoramax STAC")
    parser.add_argument("--google-maps", action="store_true", help="Ingerir imagens Google Street View (requer GOOGLE_MAPS_API_KEY)")
    parser.add_argument("--max-google", type=int, default=400, help="Limite de imagens Google Street View (cada uma é cobrada)")
    parser.add_argument("--google-spacing-m", type=float, default=30.0, help="Espaçamento da grade de busca Street View (m)")
    parser.add_argument("--google-headings", default="0,90,180,270", help="Direções (graus) por panorama, separadas por vírgula")
    parser.add_argument("--limit-per-source", type=int, default=600, help="Limite por fonte aberta (Wikimedia/Wikidata/KartaView)")
    parser.add_argument("--max-panoramax", type=int, default=5000, help="Limite de imagens Panoramax por execução")
    parser.add_argument("--max-mapillary", type=int, default=3000, help="Limite de imagens Mapillary por execução")
    parser.add_argument("--mapillary-tile-km", type=float, default=1.5, help="Tamanho das células da grade Mapillary (km)")
    parser.add_argument("--no-pano-crops", action="store_true", help="Desativa recortes 0/90/180/270 em panoramas 360°")
    parser.add_argument("--local-dir", type=Path, default=None, help="Pasta opcional com fotos próprias")
    args = parser.parse_args()

    settings.ensure_dirs()
    ensure_schema(engine)

    with SessionLocal() as db:
        region = db.scalar(select(Region).where(Region.slug == args.region))
        if region is None:
            raise SystemExit(f"Região '{args.region}' não encontrada.")

        if args.only_cnefe:
            c_stats = import_cnefe_for_regions(db, region_slugs=[region.slug])
            logger.info("IBGE CNEFE importado: %s", c_stats)
            return

        raw_osm: dict | None = None
        if not args.skip_osm and not args.only_mapillary and not args.only_panoramax:
            logger.info("Importando malha viária, edifícios e POIs OSM de %s...", region.name)
            try:
                raw_osm = fetch_osm_overpass(region.min_lat, region.min_lon, region.max_lat, region.max_lon)
                osm_stats = import_osm_for_region(db, region, raw_data=raw_osm)
                logger.info("OSM importado: %s", osm_stats)
            except Exception as exc:
                db.rollback()
                logger.warning("Falha ao consultar Overpass API (%s); prosseguindo sem OSM novo.", exc)

        if not args.skip_cnefe and not args.only_mapillary and not args.only_panoramax:
            logger.info("Importando gazetteer oficial IBGE CNEFE 2022 para %s...", region.slug)
            try:
                c_stats = import_cnefe_for_regions(db, region_slugs=[region.slug])
                logger.info("CNEFE importado: %s", c_stats)
                enriched = enrich_unnamed_roads_from_cnefe(db, region.id)
                if enriched > 0:
                    logger.info("Nomeadas %d vias OSM sem tag name usando CNEFE/IBGE.", enriched)
            except Exception as exc:
                db.rollback()
                logger.warning("Falha ao importar IBGE CNEFE (%s); prosseguindo sem CNEFE.", exc)

        candidates: list[IngestCandidate] = []

        if settings.mapillary_access_token and not args.only_panoramax:
            logger.info(
                "Consultando Mapillary v4 em grade (%.1f km/célula, limite=%d, pano_crops=%s)...",
                args.mapillary_tile_km,
                args.max_mapillary,
                not args.no_pano_crops,
            )
            try:
                m_items = fetch_mapillary_bbox(
                    region.min_lat,
                    region.min_lon,
                    region.max_lat,
                    region.max_lon,
                    limit=args.max_mapillary,
                    tile_km=args.mapillary_tile_km,
                    expand_pano=not args.no_pano_crops,
                )
                logger.info("Mapillary retornou %d itens.", len(m_items))
                candidates.extend(m_items)
            except Exception as exc:
                logger.warning("Erro Mapillary: %s", exc)
        else:
            logger.info("MAPILLARY_ACCESS_TOKEN não definido; pulando Mapillary.")

        if args.google_maps:
            logger.info("Consultando Google Street View para %s...", region.slug)
            try:
                gm_items = fetch_street_view_images(
                    region.min_lat,
                    region.min_lon,
                    region.max_lat,
                    region.max_lon,
                    spacing_m=args.google_spacing_m,
                    headings=tuple(float(h) for h in args.google_headings.split(",") if h.strip()),
                    max_results=args.max_google,
                )
                logger.info("Google Street View retornou %d itens.", len(gm_items))
                candidates.extend(gm_items)
            except Exception as exc:
                logger.warning("Erro Google Street View: %s", exc)

        if not args.only_mapillary:
            logger.info("Consultando Panoramax STAC (limite=%d)...", args.max_panoramax)
            try:
                p_items = fetch_panoramax_bbox(
                    region.min_lat,
                    region.min_lon,
                    region.max_lat,
                    region.max_lon,
                    limit=args.max_panoramax,
                )
                logger.info("Panoramax retornou %d itens.", len(p_items))
                candidates.extend(p_items)
            except Exception as exc:
                logger.warning("Erro Panoramax: %s", exc)

        if not args.only_mapillary and not args.only_panoramax:
            if raw_osm:
                om_items = extract_osm_media_candidates(raw_osm)
                logger.info("Tags de mídia OSM retornaram %d itens.", len(om_items))
                candidates.extend(om_items)

            logger.info("Consultando Wikidata SPARQL (P625+P18) em %s...", region.slug)
            try:
                wd_items = fetch_wikidata_bbox(
                    region.min_lat, region.min_lon, region.max_lat, region.max_lon,
                    limit=args.limit_per_source,
                )
                logger.info("Wikidata retornou %d itens.", len(wd_items))
                candidates.extend(wd_items)
            except Exception as exc:
                logger.warning("Erro Wikidata: %s", exc)

            logger.info("Consultando Wikimedia Commons Geosearch (%s)...", region.slug)
            try:
                w_items = fetch_wikimedia_bbox(
                    region.min_lat, region.min_lon, region.max_lat, region.max_lon,
                    limit=args.limit_per_source,
                )
                logger.info("Wikimedia Commons retornou %d itens.", len(w_items))
                candidates.extend(w_items)
            except Exception as exc:
                logger.warning("Erro Wikimedia Commons: %s", exc)

            logger.info("Consultando KartaView v2...")
            try:
                k_items = fetch_kartaview_bbox(
                    region.min_lat, region.min_lon, region.max_lat, region.max_lon,
                    limit=args.limit_per_source,
                )
                logger.info("KartaView retornou %d itens.", len(k_items))
                candidates.extend(k_items)
            except Exception as exc:
                logger.warning("Erro KartaView: %s", exc)

        if args.local_dir and args.local_dir.exists():
            l_items = scan_local_folder(args.local_dir)
            logger.info("Acervo próprio local retornou %d itens.", len(l_items))
            candidates.extend(l_items)

        if not candidates:
            logger.warning("Nenhum candidato coletado pelas fontes.")
            return

        logger.info("Processando %d candidatos (dedup + OCR + embeddings GPU + FAISS)...", len(candidates))
        stats = ingest_candidates(db, region, candidates)
        logger.info("Bootstrap concluído: %s", stats)


if __name__ == "__main__":
    main()
