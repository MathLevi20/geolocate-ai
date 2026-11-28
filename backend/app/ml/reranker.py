"""Geo-NMS e Re-ranking Multimodal com Qwen3-VL (GPU) / endpoint OpenAI-compatível."""

from __future__ import annotations

import base64
import json
import logging
import math
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from PIL import Image

from app.config import settings
from app.ml.ocr import ocr_token_overlap

logger = logging.getLogger(__name__)


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def heading_diff_deg(h1: float | None, h2: float | None) -> float:
    if h1 is None or h2 is None:
        return 0.0
    diff = abs((h1 - h2) % 360.0)
    return min(diff, 360.0 - diff)


@dataclass
class CandidateDraft:
    reference_image_id: int
    lat: float
    lon: float
    heading_deg: float | None
    storage_path: str
    ocr_text: str | None
    title: str | None
    address: str
    vector_score: float
    cluster_size: int = 1
    rerank_score: float = 0.0
    final_score: float = 0.0
    shared_elements: list[str] = field(default_factory=list)
    rationale: str = ""


def apply_geo_nms(
    candidates: list[CandidateDraft],
    radius_meters: float = 25.0,
    max_heading_diff: float = 35.0,
) -> list[CandidateDraft]:
    """Agrupa frames redundantes da mesma via/ângulo preservando o melhor representante."""
    ordered = sorted(candidates, key=lambda c: c.vector_score, reverse=True)
    kept: list[CandidateDraft] = []
    for cand in ordered:
        merged = False
        for rep in kept:
            dist = haversine_meters(cand.lat, cand.lon, rep.lat, rep.lon)
            if dist <= radius_meters and heading_diff_deg(cand.heading_deg, rep.heading_deg) <= max_heading_diff:
                rep.cluster_size += 1
                merged = True
                break
        if not merged:
            kept.append(cand)
    return kept


def _encode_image_b64(image_path: str | Path, max_side: int = 768) -> str:
    import io

    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _parse_vlm_json(raw_text: str) -> dict | None:
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass
    # Fallback se o JSON vier truncado ou sem chaves finais
    score_m = re.search(r'"match_score"\s*:\s*(\d{1,3})', cleaned)
    if score_m:
        rat_m = re.search(r'"rationale"\s*:\s*"([^"]*)', cleaned)
        return {
            "match_score": min(100, max(0, int(score_m.group(1)))),
            "shared_elements": [],
            "rationale": rat_m.group(1) if rat_m else cleaned[:220],
        }
    return None


RERANK_PROMPT = (
    "Você é um analista de geolocalização visual em nível de rua e edifício.\n"
    "Compare a IMAGEM 1 (foto investigada) com a IMAGEM 2 (candidata de referência georreferenciada).\n"
    "Avalie se ambas mostram o MESMO local físico (mesmo edifício, esquina ou trecho de rua), "
    "mesmo sob ângulos diferentes, mudança de iluminação, carros estacionados ou pessoas.\n"
    "Responda EXCLUSIVAMENTE em JSON válido com as chaves:\n"
    '{"match_score": <inteiro 0 a 100>, '
    '"shared_elements": [<lista curta de até 4 elementos compartilhados em português>], '
    '"rationale": "<frase objetiva em português explicando a compatibilidade ou divergência>"}'
)


class MultimodalReranker:
    """Re-ranker multimodal com Qwen3-VL local na GPU, API OpenAI-compatível ou heurística."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._qwen_model = None
        self._qwen_processor = None
        self._qwen_failed = False

    def _ensure_local_qwen(self) -> bool:
        if self._qwen_model is not None:
            return True
        if self._qwen_failed:
            return False
        with self._lock:
            if self._qwen_model is not None:
                return True
            if self._qwen_failed:
                return False
            try:
                import torch
                from transformers import AutoModelForImageTextToText, AutoProcessor

                device = "cuda" if settings.device == "cuda" and torch.cuda.is_available() else "cpu"
                dtype = torch.bfloat16 if device == "cuda" else torch.float32
                logger.info("Carregando VLM de re-ranking %s em %s...", settings.qwen_vl_model, device)
                self._qwen_processor = AutoProcessor.from_pretrained(settings.qwen_vl_model)
                self._qwen_model = AutoModelForImageTextToText.from_pretrained(
                    settings.qwen_vl_model,
                    dtype=dtype,
                    device_map="auto" if device == "cuda" else None,
                )
                self._qwen_model.eval()
                return True
            except Exception as exc:
                logger.warning("Falha ao carregar Qwen3-VL local (%s); usando modo heurístico.", exc)
                self._qwen_failed = True
                return False

    def _score_pair_local_qwen(self, query_path: str | Path, cand_path: str | Path) -> dict | None:
        if not self._ensure_local_qwen():
            return None
        import torch

        with Image.open(query_path) as q_im, Image.open(cand_path) as c_im:
            q_rgb = q_im.convert("RGB")
            c_rgb = c_im.convert("RGB")
            q_rgb.thumbnail((672, 672), Image.Resampling.LANCZOS)
            c_rgb.thumbnail((672, 672), Image.Resampling.LANCZOS)

            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "image": q_rgb},
                        {"type": "image", "image": c_rgb},
                        {"type": "text", "text": RERANK_PROMPT},
                    ],
                }
            ]
            text = self._qwen_processor.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            inputs = self._qwen_processor(
                text=[text],
                images=[q_rgb, c_rgb],
                padding=True,
                return_tensors="pt",
            ).to(self._qwen_model.device)

            with torch.inference_mode():
                generated_ids = self._qwen_model.generate(**inputs, max_new_tokens=280, do_sample=False)
                trimmed = [
                    out_ids[len(in_ids) :]
                    for in_ids, out_ids in zip(inputs.input_ids, generated_ids)
                ]
                output_text = self._qwen_processor.batch_decode(
                    trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False
                )[0]
            return _parse_vlm_json(output_text)

    def _score_pair_openai_compat(self, query_path: str | Path, cand_path: str | Path) -> dict | None:
        q_b64 = _encode_image_b64(query_path)
        c_b64 = _encode_image_b64(cand_path)
        payload = {
            "model": settings.vlm_model_name,
            "temperature": 0.0,
            "max_tokens": 220,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": RERANK_PROMPT},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{q_b64}"}},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{c_b64}"}},
                    ],
                }
            ],
        }
        headers = {"Authorization": f"Bearer {settings.vlm_api_key}"}
        try:
            with httpx.Client(timeout=25.0) as client:
                resp = client.post(
                    f"{settings.vlm_api_base_url.rstrip('/')}/chat/completions",
                    json=payload,
                    headers=headers,
                )
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                return _parse_vlm_json(content)
        except Exception as exc:
            logger.warning("Erro no endpoint VLM OpenAI-compatível (%s).", exc)
            return None

    def rerank(
        self,
        query_path: str | Path,
        query_ocr: str,
        candidates: list[CandidateDraft],
        top_n: int = 10,
        gazetteer_hits: list[dict] | None = None,
    ) -> tuple[list[CandidateDraft], str]:
        """Executa Geo-NMS e re-ranking, retornando Top-N candidatos e o modo utilizado."""
        deduped = apply_geo_nms(
            candidates,
            radius_meters=settings.geo_nms_radius_meters,
            max_heading_diff=settings.geo_nms_heading_deg,
        )
        mode = settings.reranker_mode
        vlm_used = False
        g_hits = gazetteer_hits or []

        for idx, cand in enumerate(deduped):
            vec_pct = max(0.0, min(100.0, cand.vector_score * 100.0))
            ocr_bonus = ocr_token_overlap(query_ocr, cand.ocr_text) * 15.0
            cluster_bonus = min(8.0, (cand.cluster_size - 1) * 2.5)
            gaz_bonus = 0.0
            gaz_label: str | None = None
            for gh in g_hits:
                dist = haversine_meters(cand.lat, cand.lon, float(gh["lat"]), float(gh["lon"]))
                if dist <= 150.0:
                    b = min(14.0, float(gh.get("score", 0.7)) * 14.0 * (1.0 - dist / 200.0))
                    if b > gaz_bonus:
                        gaz_bonus = b
                        gaz_label = str(gh.get("name") or gh.get("display_label") or "")[:60]

            vlm_res: dict | None = None
            if idx < settings.rerank_top_k_vlm and Path(cand.storage_path).exists():
                if mode == "local_qwen":
                    vlm_res = self._score_pair_local_qwen(query_path, cand.storage_path)
                elif mode == "openai_compat":
                    vlm_res = self._score_pair_openai_compat(query_path, cand.storage_path)

            if vlm_res is not None and "match_score" in vlm_res:
                vlm_used = True
                vlm_score = float(max(0, min(100, int(vlm_res["match_score"]))))
                cand.rerank_score = vlm_score
                cand.final_score = round(
                    min(100.0, 0.45 * vec_pct + 0.45 * vlm_score + min(12.0, ocr_bonus + cluster_bonus + gaz_bonus)),
                    2,
                )
                raw_elements = vlm_res.get("shared_elements") or []
                elems = [str(x)[:80] for x in raw_elements[:4]]
                if gaz_label and len(elems) < 4:
                    elems.append(f"pista CNEFE/OSM: {gaz_label[:35]}")
                cand.shared_elements = elems
                cand.rationale = str(vlm_res.get("rationale") or "")[:320]
            else:
                heuristic = min(100.0, vec_pct + ocr_bonus + cluster_bonus + gaz_bonus)
                cand.rerank_score = round(heuristic, 2)
                cand.final_score = round(heuristic, 2)
                elements = ["similaridade estrutural/semântica (DINOv2+SigLIP)"]
                if cand.cluster_size > 1:
                    elements.append(f"consenso espacial ({cand.cluster_size} frames próximos)")
                if ocr_bonus > 0:
                    elements.append("coincidência parcial de texto (OCR)")
                if gaz_label:
                    elements.append(f"pista CNEFE/OSM: {gaz_label[:35]}")
                cand.shared_elements = elements
                cand.rationale = (
                    f"Similaridade vetorial {vec_pct:.1f}/100 na região"
                    + (f" com {cand.cluster_size} registros vizinhos" if cand.cluster_size > 1 else "")
                    + (f" e proximidade de '{gaz_label}'" if gaz_label else "")
                    + "."
                )

        deduped.sort(key=lambda c: c.final_score, reverse=True)
        used_label = mode if vlm_used else "heuristic"
        return deduped[:top_n], used_label


multimodal_reranker = MultimodalReranker()
