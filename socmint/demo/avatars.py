"""Deterministic synthetic profile images (no real photos are ever used in demo mode)."""
from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw, ImageEnhance


def make_avatar(seed: int, label: str = "") -> bytes:
    rng = random.Random(seed)
    img = Image.new("RGB", (128, 128), tuple(rng.randint(40, 215) for _ in range(3)))
    d = ImageDraw.Draw(img)
    for _ in range(5):
        x0, y0 = rng.randint(0, 100), rng.randint(0, 100)
        x1, y1 = x0 + rng.randint(15, 60), y0 + rng.randint(15, 60)
        colour = tuple(rng.randint(0, 255) for _ in range(3))
        (d.ellipse if rng.random() < 0.5 else d.rectangle)((x0, y0, x1, y1), fill=colour)
    if label:
        d.text((8, 108), label[:14], fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def variant(png: bytes, brightness: float = 1.06, quality: int = 70) -> bytes:
    """Same picture re-encoded with a slight brightness shift (simulates a re-uploaded avatar)."""
    img = Image.open(io.BytesIO(png)).convert("RGB")
    img = ImageEnhance.Brightness(img).enhance(brightness)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    out = io.BytesIO()
    Image.open(io.BytesIO(buf.getvalue())).save(out, "PNG")
    return out.getvalue()
