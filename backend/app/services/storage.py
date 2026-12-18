"""Image uploads: validated, re-encoded to PNG (strips metadata / hostile payloads), resized."""

import io
import os
import secrets
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from app.core.config import settings
from app.core.errors import AppError

ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP"}
Image.MAX_IMAGE_PIXELS = 25_000_000  # decompression-bomb guard


def _root() -> Path:
    p = Path(settings.UPLOAD_DIR).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_image(raw: bytes, folder: str, max_size: tuple[int, int] = (1024, 1024)) -> str:
    """Returns a relative path under UPLOAD_DIR."""
    if len(raw) > settings.MAX_UPLOAD_BYTES:
        raise AppError(f"La imagen supera el máximo de {settings.MAX_UPLOAD_BYTES // 1024 // 1024} MB", "file_too_large", 413)
    try:
        img = Image.open(io.BytesIO(raw))
        img.verify()
        img = Image.open(io.BytesIO(raw))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise AppError("Formato de imagen no válido (usa PNG, JPG o WEBP)", "invalid_image", 422) from exc
    if img.format not in ALLOWED_FORMATS:
        raise AppError("Formato de imagen no válido (usa PNG, JPG o WEBP)", "invalid_image", 422)
    img = img.convert("RGBA")
    img.thumbnail(max_size)
    rel = Path(folder) / f"{secrets.token_hex(12)}.png"
    dest = _root() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, format="PNG")
    return str(rel)


def read(rel: str | None) -> bytes | None:
    if not rel:
        return None
    path = (_root() / rel).resolve()
    if not str(path).startswith(str(_root())) or not path.exists():
        return None
    return path.read_bytes()


def absolute(rel: str) -> Path:
    path = (_root() / rel).resolve()
    if not str(path).startswith(str(_root())):
        raise AppError("Ruta inválida", "bad_path")
    return path


def public_url(rel: str | None) -> str | None:
    return f"{settings.API_BASE_URL}/media/{rel}" if rel else None


def delete(rel: str | None) -> None:
    if rel:
        try:
            os.remove(absolute(rel))
        except FileNotFoundError:
            pass
