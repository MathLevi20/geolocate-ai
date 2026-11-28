"""Extrator combinado de embeddings visuais: DINOv2 (estrutural) + SigLIP (semântico)."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image

from app.config import settings

logger = logging.getLogger(__name__)


def l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-12:
        return vec.astype(np.float32)
    return (vec / norm).astype(np.float32)


def fuse_embeddings(
    dino_vec: np.ndarray,
    siglip_vec: np.ndarray,
    dino_weight: float = 0.60,
    siglip_weight: float = 0.40,
) -> np.ndarray:
    """Funde vetores L2-normalizados ponderados em um único vetor unitário."""
    d_norm = l2_normalize(dino_vec)
    s_norm = l2_normalize(siglip_vec)
    fused = np.concatenate(
        [np.sqrt(max(dino_weight, 0.0)) * d_norm, np.sqrt(max(siglip_weight, 0.0)) * s_norm]
    ).astype(np.float32)
    return l2_normalize(fused)


def _extract_tensor_output(out) -> "np.ndarray":
    import torch

    if isinstance(out, torch.Tensor):
        tensor = out
    elif hasattr(out, "pooler_output") and out.pooler_output is not None:
        tensor = out.pooler_output
    elif hasattr(out, "last_hidden_state"):
        tensor = out.last_hidden_state[:, 0]
    else:
        tensor = out[0][:, 0]
    return tensor.detach().float().cpu().numpy()


class VisionExtractor:
    """Gerencia DINOv2 + SigLIP em GPU (ou modo leve determinístico para testes)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded = False
        self._dino_proc = None
        self._dino_model = None
        self._siglip_proc = None
        self._siglip_model = None
        self._device = "cpu"

    @property
    def embedding_dim(self) -> int:
        # Both facebook/dinov2-base and google/siglip-base-patch16-384 output 768-d => 1536-d fused
        if not settings.use_real_vision_models:
            return 256
        if self._loaded and self._dino_model is not None and self._siglip_model is not None:
            d1 = getattr(self._dino_model.config, "hidden_size", 768)
            d2 = getattr(self._siglip_model.config.vision_config, "hidden_size", 768)
            return int(d1 + d2)
        return 1536

    def _resolve_device(self) -> str:
        import torch

        if settings.device == "cuda" and torch.cuda.is_available():
            return "cuda"
        return "cpu"

    def ensure_loaded(self) -> None:
        if not settings.use_real_vision_models or self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            import torch
            from transformers import AutoImageProcessor, AutoModel, SiglipVisionModel

            self._device = self._resolve_device()
            dtype = torch.float16 if self._device == "cuda" else torch.float32
            logger.info(
                "Carregando modelos de visão (%s, %s) em %s...",
                settings.dinov2_model,
                settings.siglip_model,
                self._device,
            )
            self._dino_proc = AutoImageProcessor.from_pretrained(settings.dinov2_model)
            self._dino_model = AutoModel.from_pretrained(
                settings.dinov2_model, dtype=dtype
            ).to(self._device)
            self._dino_model.eval()

            self._siglip_proc = AutoImageProcessor.from_pretrained(settings.siglip_model)
            self._siglip_model = SiglipVisionModel.from_pretrained(
                settings.siglip_model, dtype=dtype
            ).to(self._device)
            self._siglip_model.eval()
            self._loaded = True

    def unload(self) -> None:
        """Libera VRAM dos extratores quando necessário (ex.: antes de carregar VLM maior)."""
        with self._lock:
            self._dino_model = None
            self._siglip_model = None
            self._dino_proc = None
            self._siglip_proc = None
            self._loaded = False
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    def _lightweight_descriptor(self, image: Image.Image) -> np.ndarray:
        """Descritor espacial multi-grade determinístico (usado apenas em testes sem pesos HF)."""
        rgb = image.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
        arr = np.asarray(rgb, dtype=np.float32) / 255.0
        # 4x4 grid stats (mean + std per RGB channel = 96) + gradient/edge histograms (32) = 128 per branch
        feats: list[float] = []
        for gy in range(4):
            for gx in range(4):
                patch = arr[gy * 16 : (gy + 1) * 16, gx * 16 : (gx + 1) * 16]
                feats.extend(patch.mean(axis=(0, 1)).tolist())
                feats.extend(patch.std(axis=(0, 1)).tolist())
        gray = arr.mean(axis=2)
        dx = np.abs(np.diff(gray, axis=1)).reshape(4, 16, 63)[:, :, :60].reshape(4, 16, 4, 15).mean(axis=(1, 3))
        dy = np.abs(np.diff(gray, axis=0))[:60, :].reshape(4, 15, 4, 16).mean(axis=(1, 3))
        grad = np.concatenate([dx.flatten(), dy.flatten()]).tolist()
        v1 = np.array(feats + grad, dtype=np.float32)  # 128-d
        # Segundo ramo: histograma de cor global 128-d
        hist_parts = [np.histogram(arr[:, :, c], bins=42, range=(0.0, 1.0))[0] for c in range(3)]
        v2 = np.concatenate(hist_parts + [np.array([gray.mean(), gray.std()])]).astype(np.float32)
        return fuse_embeddings(v1, v2, settings.dinov2_weight, settings.siglip_weight)

    def extract_one(self, image_path: str | Path) -> np.ndarray:
        with Image.open(image_path) as img:
            rgb = img.convert("RGB")
            return self.extract_batch([rgb])[0]

    def extract_batch(self, images: Iterable[Image.Image | str | Path]) -> np.ndarray:
        pil_images: list[Image.Image] = []
        for item in images:
            if isinstance(item, Image.Image):
                pil_images.append(item.convert("RGB"))
            else:
                with Image.open(item) as im:
                    pil_images.append(im.convert("RGB"))

        if not pil_images:
            return np.zeros((0, self.embedding_dim), dtype=np.float32)

        if not settings.use_real_vision_models:
            return np.stack([self._lightweight_descriptor(im) for im in pil_images], axis=0)

        self.ensure_loaded()
        import torch

        dtype = torch.float16 if self._device == "cuda" else torch.float32
        with torch.inference_mode():
            d_inputs = self._dino_proc(images=pil_images, return_tensors="pt")
            d_inputs = {k: v.to(self._device, dtype=dtype if v.is_floating_point() else None) for k, v in d_inputs.items()}
            d_out = self._dino_model(**d_inputs)
            d_vecs = _extract_tensor_output(d_out)

            s_inputs = self._siglip_proc(images=pil_images, return_tensors="pt")
            s_inputs = {k: v.to(self._device, dtype=dtype if v.is_floating_point() else None) for k, v in s_inputs.items()}
            if hasattr(self._siglip_model, "get_image_features"):
                s_out = self._siglip_model.get_image_features(**s_inputs)
            else:
                s_out = self._siglip_model(**s_inputs)
            s_vecs = _extract_tensor_output(s_out)

        fused = np.stack(
            [
                fuse_embeddings(d_vecs[i], s_vecs[i], settings.dinov2_weight, settings.siglip_weight)
                for i in range(len(pil_images))
            ],
            axis=0,
        )
        if settings.unload_vision_after_extract:
            self.unload()
        return fused


vision_extractor = VisionExtractor()
