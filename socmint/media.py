"""Perceptual hashing of profile images (to detect re-used avatars across accounts)."""
from __future__ import annotations

import io

from PIL import Image


def dhash(image_bytes: bytes, size: int = 8) -> str | None:
    """64-bit difference hash. Robust to re-compression, resizing and small colour shifts."""
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    except Exception:
        return None
    px = list(img.get_flattened_data()) if hasattr(img, "get_flattened_data") else list(img.getdata())
    bits = 0
    for row in range(size):
        for col in range(size):
            left = px[row * (size + 1) + col]
            right = px[row * (size + 1) + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def is_blank_hash(h: str | None) -> bool:
    """Flat/default avatars hash to (nearly) all zeros; they must not count as 're-use'."""
    return not h or bin(int(h, 16)).count("1") <= 2
