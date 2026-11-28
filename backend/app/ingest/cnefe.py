"""Importador IBGE CNEFE 2022 (endereços oficiais, CEPs e estabelecimentos de Teresina-PI)."""

from __future__ import annotations

import csv
import io
import logging
import zipfile
from pathlib import Path

import httpx
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import PlaceGazetteer, Region
from app.ingest.osm import normalize_search_text

logger = logging.getLogger(__name__)

CNEFE_PI_URL = (
    "https://ftp.ibge.gov.br/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/"
    "Censo_Demografico_2022/Arquivos_CNEFE/CSV/UF/22_PI.zip"
)
TERESINA_COD_MUNICIPIO = "2211001"
IGNORED_ESTAB_NAMES = {"VAGO", "NAO INFORMADO", "SEM DENOMINACAO", "S/N", "SN", "N/A"}


def ensure_cnefe_zip(zip_path: Path | None = None) -> Path:
    """Garante presença local do ZIP CNEFE 2022 do Piauí em data_dir/ibge/22_PI.zip."""
    target = zip_path or (Path(settings.data_dir) / "ibge" / "22_PI.zip")
    if target.exists() and target.stat().st_size > 1_000_000:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    logger.info("Baixando IBGE CNEFE 2022 (%s) para %s...", CNEFE_PI_URL, target)
    with httpx.Client(timeout=120.0, follow_redirects=True) as client:
        with client.stream("GET", CNEFE_PI_URL) as resp:
            resp.raise_for_status()
            with target.open("wb") as out:
                for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                    out.write(chunk)
    return target


def _format_street(row: dict[str, str]) -> str:
    parts = [
        row.get("NOM_TIPO_SEGLOGR", "").strip(),
        row.get("NOM_TITULO_SEGLOGR", "").strip(),
        row.get("NOM_SEGLOGR", "").strip(),
    ]
    raw = " ".join(p for p in parts if p)
    return raw.title()[:200] if raw else ""


def _format_housenumber(row: dict[str, str]) -> str | None:
    num = row.get("NUM_ENDERECO", "").strip()
    mod = row.get("DSC_MODIFICADOR", "").strip()
    if num and num != "0":
        return f"{num} {mod}".strip()[:40] if mod and mod != "SN" else num[:40]
    val1 = row.get("VAL_COMP_ELEM1", "").strip()
    nom1 = row.get("NOM_COMP_ELEM1", "").strip()
    if nom1 and val1:
        return f"{nom1} {val1}".title()[:40]
    return None


def parse_cnefe_csv_stream(
    stream: io.TextIOBase,
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    cod_municipio: str = TERESINA_COD_MUNICIPIO,
    include_residential_addrs: bool = True,
) -> tuple[list[dict], list[dict]]:
    """Extrai estabelecimentos (cnefe_estab) e endereços únicos (cnefe_addr) dentro do bbox."""
    reader = csv.DictReader(stream, delimiter=";")
    estab_rows: list[dict] = []
    addr_rows: list[dict] = []
    seen_addrs: set[tuple[str, str | None, str | None, int, int]] = set()
    seen_estabs: set[tuple[str, str, int, int]] = set()

    for row in reader:
        if row.get("COD_MUNICIPIO") != cod_municipio:
            continue
        lat_s = row.get("LATITUDE", "").strip()
        lon_s = row.get("LONGITUDE", "").strip()
        if not lat_s or not lon_s:
            continue
        try:
            lat = float(lat_s)
            lon = float(lon_s)
        except ValueError:
            continue
        if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
            continue

        street = _format_street(row)
        num = _format_housenumber(row)
        suburb = (row.get("DSC_LOCALIDADE", "").strip().title()[:120]) or None
        cep = (row.get("CEP", "").strip()[:16]) or None
        estab = row.get("DSC_ESTABELECIMENTO", "").strip()

        coord_key = (round(lat * 10000), round(lon * 10000))  # ~11m grid dedup

        if estab and estab.upper() not in IGNORED_ESTAB_NAMES and len(estab) >= 3:
            est_title = estab.title()[:250]
            ekey = (est_title.upper(), street.upper(), coord_key[0], coord_key[1])
            if ekey not in seen_estabs:
                seen_estabs.add(ekey)
                addr_str = f"{street}, {num}" if street and num else street
                label = " · ".join(p for p in (est_title, addr_str, suburb) if p)[:350]
                estab_rows.append(
                    {
                        "source": "cnefe_estab",
                        "kind": "estabelecimento",
                        "name": est_title,
                        "street": street or None,
                        "housenumber": num,
                        "suburb": suburb,
                        "cep": cep,
                        "display_label": label,
                        "search_text": normalize_search_text(
                            " ".join(x for x in (est_title, street, num, suburb, cep) if x)
                        ),
                        "lat": lat,
                        "lon": lon,
                    }
                )
        elif include_residential_addrs and street:
            akey = (street.upper(), num, suburb.upper() if suburb else None, coord_key[0], coord_key[1])
            if akey not in seen_addrs:
                seen_addrs.add(akey)
                addr_str = f"{street}, {num}" if num else street
                label = " · ".join(p for p in (addr_str, suburb, f"CEP {cep}" if cep else None) if p)[:350]
                addr_rows.append(
                    {
                        "source": "cnefe_addr",
                        "kind": "endereco",
                        "name": None,
                        "street": street,
                        "housenumber": num,
                        "suburb": suburb,
                        "cep": cep,
                        "display_label": label,
                        "search_text": normalize_search_text(
                            " ".join(x for x in (street, num, suburb, cep) if x)
                        ),
                        "lat": lat,
                        "lon": lon,
                    }
                )

    return estab_rows, addr_rows


def import_cnefe_for_regions(
    db: Session,
    region_slugs: list[str] | None = None,
    zip_path: Path | None = None,
    include_residential_addrs: bool = True,
) -> dict[str, dict[str, int]]:
    """Importa CNEFE 2022 (Teresina) para uma ou mais regiões no PostGIS."""
    zfile = ensure_cnefe_zip(zip_path)
    query = select(Region)
    if region_slugs:
        query = query.where(Region.slug.in_(region_slugs))
    regions = db.scalars(query.order_by(Region.id)).all()
    if not regions:
        return {}

    is_pg = db.bind is not None and db.bind.dialect.name == "postgresql"
    stats: dict[str, dict[str, int]] = {}

    for reg in regions:
        db.execute(
            delete(PlaceGazetteer).where(
                PlaceGazetteer.region_id == reg.id,
                PlaceGazetteer.source.in_(["cnefe_estab", "cnefe_addr"]),
            )
        )
        db.commit()

        with zipfile.ZipFile(zfile) as zf:
            csv_name = zf.namelist()[0]
            with zf.open(csv_name) as raw_stream:
                text_stream = io.TextIOWrapper(raw_stream, encoding="utf-8", errors="replace")
                estabs, addrs = parse_cnefe_csv_stream(
                    text_stream,
                    reg.min_lat,
                    reg.min_lon,
                    reg.max_lat,
                    reg.max_lon,
                    include_residential_addrs=include_residential_addrs,
                )

        combined = estabs + addrs
        for row in combined:
            row["region_id"] = reg.id

        for start in range(0, len(combined), 5000):
            db.execute(PlaceGazetteer.__table__.insert(), combined[start : start + 5000])
        db.flush()

        if is_pg and combined:
            db.execute(
                text(
                    """
                    UPDATE place_gazetteer
                    SET geom = ST_SetSRID(ST_MakePoint(lon, lat), 4326)
                    WHERE region_id = :rid AND source IN ('cnefe_estab', 'cnefe_addr') AND geom IS NULL
                    """
                ),
                {"rid": reg.id},
            )
        db.commit()
        stats[reg.slug] = {"estabelecimentos": len(estabs), "enderecos": len(addrs)}
        logger.info("CNEFE importado em %s: %s", reg.slug, stats[reg.slug])

    return stats
