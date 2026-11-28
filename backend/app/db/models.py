"""Modelos ORM para regiões, imagens georreferenciadas, OSM e auditoria de buscas."""

from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Region(Base):
    __tablename__ = "regions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    city: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[str] = mapped_column(String(60), nullable=False)
    country: Mapped[str] = mapped_column(String(60), nullable=False, default="Brasil")
    min_lat: Mapped[float] = mapped_column(Float, nullable=False)
    min_lon: Mapped[float] = mapped_column(Float, nullable=False)
    max_lat: Mapped[float] = mapped_column(Float, nullable=False)
    max_lon: Mapped[float] = mapped_column(Float, nullable=False)
    boundary_geojson: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    images: Mapped[list["ReferenceImage"]] = relationship(back_populates="region")


class ReferenceImage(Base):
    __tablename__ = "reference_images"
    __table_args__ = (
        UniqueConstraint("region_id", "source", "external_id", name="uq_ref_region_source_ext"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(160), nullable=False)
    sequence_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    sequence_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lat: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    lon: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    heading_deg: Mapped[float | None] = mapped_column(Float, nullable=True)
    fov_deg: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_pano_crop: Mapped[bool] = mapped_column(Boolean, default=False)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    license_code: Mapped[str] = mapped_column(String(64), nullable=False)
    attribution: Mapped[str] = mapped_column(String(300), nullable=False)
    title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    google_maps_panorama_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    address_hint: Mapped[str | None] = mapped_column(String(300), nullable=True)
    indexed_in_faiss: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    region: Mapped["Region"] = relationship(back_populates="images")


class OsmRoad(Base):
    __tablename__ = "osm_roads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="CASCADE"), index=True)
    osm_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(250), nullable=False)
    highway: Mapped[str | None] = mapped_column(String(64), nullable=True)
    suburb: Mapped[str | None] = mapped_column(String(120), nullable=True)
    center_lat: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    center_lon: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    geometry_geojson: Mapped[str] = mapped_column(Text, nullable=False)


class OsmBuilding(Base):
    __tablename__ = "osm_buildings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="CASCADE"), index=True)
    osm_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(250), nullable=True)
    building_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    addr_street: Mapped[str | None] = mapped_column(String(200), nullable=True)
    addr_housenumber: Mapped[str | None] = mapped_column(String(40), nullable=True)
    suburb: Mapped[str | None] = mapped_column(String(120), nullable=True)
    center_lat: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    center_lon: Mapped[float] = mapped_column(Float, nullable=False, index=True)


class PlaceGazetteer(Base):
    """Gazetteer unificado de estabelecimentos, POIs OSM e endereços oficiais (IBGE CNEFE)."""

    __tablename__ = "place_gazetteer"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False, default="endereco")
    name: Mapped[str | None] = mapped_column(String(250), nullable=True, index=True)
    street: Mapped[str | None] = mapped_column(String(200), nullable=True)
    housenumber: Mapped[str | None] = mapped_column(String(40), nullable=True)
    suburb: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cep: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    display_label: Mapped[str] = mapped_column(String(350), nullable=False)
    search_text: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    lon: Mapped[float] = mapped_column(Float, nullable=False, index=True)


class SearchJob(Base):
    __tablename__ = "search_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id", ondelete="CASCADE"), index=True)
    query_polygon_geojson: Mapped[str | None] = mapped_column(Text, nullable=True)
    query_image_path: Mapped[str] = mapped_column(Text, nullable=False)
    query_image_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    query_ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    gazetteer_hits_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    stage_detail: Mapped[str | None] = mapped_column(String(200), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_candidates_scanned: Mapped[int] = mapped_column(Integer, default=0)
    reranker_used: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    candidates: Mapped[list["SearchCandidate"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class SearchCandidate(Base):
    __tablename__ = "search_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("search_jobs.id", ondelete="CASCADE"), index=True)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    reference_image_id: Mapped[int] = mapped_column(
        ForeignKey("reference_images.id", ondelete="CASCADE"), index=True
    )
    vector_score: Mapped[float] = mapped_column(Float, nullable=False)
    rerank_score: Mapped[float] = mapped_column(Float, nullable=False)
    final_score: Mapped[float] = mapped_column(Float, nullable=False)
    cluster_size: Mapped[int] = mapped_column(Integer, default=1)
    address: Mapped[str] = mapped_column(String(350), nullable=False)
    shared_elements_json: Mapped[str] = mapped_column(Text, default="[]")
    rationale: Mapped[str] = mapped_column(Text, default="")
    human_label: Mapped[str | None] = mapped_column(String(32), nullable=True)

    job: Mapped["SearchJob"] = relationship(back_populates="candidates")
    reference_image: Mapped["ReferenceImage"] = relationship()
