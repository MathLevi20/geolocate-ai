"""Projeção de panoramas equiretangulares 360° em vistas perspectivas direcionais (fachadas e eixos)."""

from __future__ import annotations

import io
import math
import numpy as np
from PIL import Image


def extract_pano_views(
    image_bytes: bytes,
    base_heading_deg: float | None = 0.0,
    yaw_offsets: tuple[int, ...] = (0, 90, 180, 270),
    fov_deg: float = 90.0,
    pitch_deg: float = 4.0,
    out_width: int = 768,
    out_height: int = 576,
) -> list[tuple[int, float, bytes]]:
    """Converte panorama 360° (2:1) em recortes retilíneos (0°, 90°, 180°, 270°)."""
    with Image.open(io.BytesIO(image_bytes)) as im:
        rgb = im.convert("RGB")
        src = np.asarray(rgb)
    src_h, src_w = src.shape[:2]

    fov_rad = math.radians(fov_deg)
    f = 0.5 * out_width / math.tan(0.5 * fov_rad)
    xs = (np.arange(out_width, dtype=np.float32) - (out_width - 1) / 2.0) / f
    ys = ((out_height - 1) / 2.0 - np.arange(out_height, dtype=np.float32)) / f
    xv, yv = np.meshgrid(xs, ys)
    zv = np.ones_like(xv)

    norm = np.sqrt(xv * xv + yv * yv + zv * zv)
    x_cam = xv / norm
    y_cam = yv / norm
    z_cam = zv / norm

    pitch_rad = math.radians(pitch_deg)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    y_p = y_cam * cp + z_cam * sp
    z_p = -y_cam * sp + z_cam * cp
    x_p = x_cam

    base = float(base_heading_deg or 0.0)
    views: list[tuple[int, float, bytes]] = []

    try:
        import cv2
    except ImportError:
        cv2 = None

    for yaw in yaw_offsets:
        yaw_rad = math.radians(yaw)
        cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)
        xw = x_p * cy + z_p * sy
        zw = -x_p * sy + z_p * cy
        yw = y_p

        lon = np.arctan2(xw, zw)  # [-pi, pi]
        lat = np.arcsin(np.clip(yw, -1.0, 1.0))  # [-pi/2, pi/2]

        map_x = ((lon / math.pi + 1.0) * 0.5 * src_w).astype(np.float32)
        map_y = ((0.5 - lat / math.pi) * src_h).astype(np.float32)

        if cv2 is not None:
            proj = cv2.remap(
                src,
                map_x,
                map_y,
                interpolation=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_WRAP,
            )
        else:
            ix = np.mod(np.round(map_x).astype(np.int32), src_w)
            iy = np.clip(np.round(map_y).astype(np.int32), 0, src_h - 1)
            proj = src[iy, ix]

        buf = io.BytesIO()
        Image.fromarray(proj).save(buf, format="JPEG", quality=90)
        eff_heading = (base + yaw) % 360.0
        views.append((yaw, eff_heading, buf.getvalue()))

    return views
