"""Extrator OCR auxiliar para placas, letreiros e numeração predial."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)


class OcrExtractor:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine = None
        self._init_attempted = False

    def _ensure_loaded(self) -> None:
        if self._init_attempted or not settings.enable_ocr:
            return
        with self._lock:
            if self._init_attempted:
                return
            self._init_attempted = True
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._engine = RapidOCR()
            except Exception as exc:
                logger.warning("OCR auxiliar indisponível (%s); seguindo sem OCR.", exc)
                self._engine = None

    def extract_text(self, image_path: str | Path) -> str:
        if not settings.enable_ocr:
            return ""
        self._ensure_loaded()
        if self._engine is None:
            return ""
        try:
            result, _ = self._engine(str(image_path))
            if not result:
                return ""
            tokens = [item[1].strip() for item in result if len(item) >= 2 and item[2] >= 0.45]
            return " | ".join(t for t in tokens if len(t) >= 2)[:500]
        except Exception as exc:
            logger.debug("Falha OCR em %s: %s", image_path, exc)
            return ""


def ocr_token_overlap(query_text: str | None, ref_text: str | None) -> float:
    """Calcula sobreposição lexical simples (0..1) entre textos detectados por OCR."""
    if not query_text or not ref_text:
        return 0.0
    q_tokens = {t for t in re.findall(r"[a-z0-9]{3,}", query_text.lower())}
    r_tokens = {t for t in re.findall(r"[a-z0-9]{3,}", ref_text.lower())}
    if not q_tokens or not r_tokens:
        return 0.0
    inter = len(q_tokens & r_tokens)
    return min(1.0, inter / max(1, min(len(q_tokens), 4)))


ocr_extractor = OcrExtractor()
