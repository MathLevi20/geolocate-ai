"""Configuração centralizada do GeoLocate AI via variáveis de ambiente."""

from pathlib import Path
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "GeoLocate AI"
    app_version: str = "0.1.0"
    api_host: str = "127.0.0.1"
    api_port: int = 8012

    database_url: str = "postgresql+psycopg://geolocate:geolocate@127.0.0.1:5434/geolocate"
    redis_url: str = "redis://127.0.0.1:6380/0"

    data_dir: Path = ROOT_DIR / "data"
    media_dir: Path = ROOT_DIR / "data" / "media"
    faiss_dir: Path = ROOT_DIR / "data" / "faiss"
    upload_dir: Path = ROOT_DIR / "data" / "uploads"

    # true = executa busca na própria API (BackgroundTasks) para dev sem daemon Celery separado
    sync_execution: bool = True

    # Extração visual (GPU)
    device: str = "cuda"
    dinov2_model: str = "facebook/dinov2-base"
    siglip_model: str = "google/siglip-base-patch16-384"
    dinov2_weight: float = 0.60
    siglip_weight: float = 0.40
    use_real_vision_models: bool = True
    unload_vision_after_extract: bool = False

    # OCR auxiliar
    enable_ocr: bool = True

    # Re-ranking multimodal (VLM / LLM na GPU)
    # "local_qwen" | "openai_compat" | "heuristic"
    reranker_mode: str = "local_qwen"
    qwen_vl_model: str = "Qwen/Qwen3-VL-2B-Instruct"
    vlm_api_base_url: str = "http://127.0.0.1:8089/v1"
    vlm_api_key: str = "local"
    vlm_model_name: str = "Qwen/Qwen3-VL-2B-Instruct"
    rerank_top_k_vlm: int = 12
    retrieval_top_k: int = 100
    final_top_k: int = 10
    geo_nms_radius_meters: float = 25.0
    geo_nms_heading_deg: float = 35.0

    # Fontes externas
    mapillary_access_token: str = ""
    google_maps_api_key: str = ""
    # Opcional: "URL signing secret" do Google Maps Platform (recomendado em produção)
    google_maps_signing_secret: str = ""
    default_region_slug: str = "teresina-centro-leste"

    @model_validator(mode="after")
    def _resolve_relative_paths(self) -> "Settings":
        for attr in ("data_dir", "media_dir", "faiss_dir", "upload_dir"):
            val = Path(getattr(self, attr))
            if not val.is_absolute():
                setattr(self, attr, (ROOT_DIR / val).resolve())
        return self

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.media_dir, self.faiss_dir, self.upload_dir):
            Path(path).mkdir(parents=True, exist_ok=True)


settings = Settings()


def resolve_project_path(raw_path: str | Path) -> Path:
    """Resolve caminhos relativos ao diretório raiz do projeto (geolocate-ai/)."""
    p = Path(raw_path)
    if p.is_absolute():
        return p
    return (ROOT_DIR / p).resolve()

