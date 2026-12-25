# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Upload validation: magic-byte sniffing, size caps, image re-encoding, spreadsheet checks."""
from __future__ import annotations

import io
import secrets
import zipfile
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

FORMATS = ("PNG", "JPEG", "WEBP")  # every other Pillow decoder stays unreachable
Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard

IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF", b"GIF87a", b"GIF89a")


class UploadError(ValueError):
    pass


def check_size(data: bytes, max_mb: int) -> None:
    if not data:
        raise UploadError("empty_file")
    if len(data) > max_mb * 1024 * 1024:
        raise UploadError("file_too_large")


def reencode_image(data: bytes, max_mb: int, max_side: int = 720, quality: int = 80) -> bytes:
    """Validate an image by content and re-encode it to a clean JPEG (drops EXIF/GPS metadata and any payload)."""
    check_size(data, max_mb)
    if not data.startswith(IMAGE_MAGIC) or (data.startswith(b"RIFF") and data[8:12] != b"WEBP"):
        raise UploadError("not_an_image")
    try:
        with Image.open(io.BytesIO(data), formats=FORMATS) as im:
            im.verify()
        with Image.open(io.BytesIO(data), formats=FORMATS) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            else:
                im = im.convert("RGB")
            im.thumbnail((max_side, max_side))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=quality, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise UploadError("not_an_image") from exc


def save_private_image(data: bytes, folder: Path) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16) + ".jpg"
    (folder / name).write_bytes(data)
    return name


def safe_private_path(folder: Path, name: str) -> Path | None:
    """Resolve a stored file name; refuses anything that is not a plain generated name."""
    if not name or len(name) != 36 or not name.endswith(".jpg") or not all(c in "0123456789abcdef" for c in name[:32]):
        return None
    p = (folder / name).resolve()
    if p.parent != folder.resolve() or not p.is_file():
        return None
    return p


def sniff_spreadsheet(filename: str, data: bytes, max_mb: int) -> str:
    """Return 'xlsx' or 'csv' after checking the content really is that type."""
    check_size(data, max_mb)
    lower = filename.lower()
    if lower.endswith(".xlsx"):
        if not data.startswith(b"PK\x03\x04"):
            raise UploadError("bad_spreadsheet")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                total = sum(i.file_size for i in z.infolist())
        except zipfile.BadZipFile as exc:
            raise UploadError("bad_spreadsheet") from exc
        if "[Content_Types].xml" not in names or total > 80 * 1024 * 1024:
            raise UploadError("bad_spreadsheet")
        return "xlsx"
    if lower.endswith(".csv") or lower.endswith(".txt"):
        if b"\x00" in data[:4096]:
            raise UploadError("bad_spreadsheet")
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadError("bad_encoding") from exc
        return "csv"
    raise UploadError("bad_spreadsheet")
