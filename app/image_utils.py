"""Strict JPG & PDF validation and compression helpers (max 2 MB)."""

from io import BytesIO
from typing import Tuple
from PIL import Image, ImageOps

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MB hard cap
MAX_IMAGE_DIM = 1400


def _strip_jpeg_segments(data: bytes) -> bytes:
    """Remove APP1..APP15 (EXIF/GPS/XMP/ICC) and COM comment markers from JPEG bytes."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return data
    out = bytearray(b"\xff\xd8")
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            return data
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0x00, 0x01) or (0xD0 <= marker <= 0xD9):
            out.extend((0xFF, marker))
            if marker == 0xD9:
                break
            continue
        if marker == 0xDA:
            out.extend((0xFF, marker))
            out.extend(data[i:])
            return bytes(out)
        if i + 2 > n:
            break
        seg_len = int.from_bytes(data[i : i + 2], "big")
        if seg_len < 2 or i + seg_len > n:
            return data
        if (0xE1 <= marker <= 0xEF) or marker == 0xFE:
            i += seg_len
            continue
        out.extend((0xFF, marker))
        out.extend(data[i : i + seg_len])
        i += seg_len
    return bytes(out)


def process_id_upload(raw_bytes: bytes, content_type: str, filename: str = "") -> Tuple[bytes, str, str]:
    """
    Validate and process an uploaded file.
    Strictly allows ONLY JPG/JPEG and PDF up to 2 MB.
    Returns (processed_bytes, final_content_type, file_extension).
    Raises ValueError on invalid format or size > 2 MB.
    """
    if not raw_bytes:
        raise ValueError("Uploaded file is empty.")

    if len(raw_bytes) > MAX_FILE_BYTES:
        raise ValueError("File size must not exceed 2 MB.")

    ct = (content_type or "").lower().strip()
    lower_name = (filename or "").lower().strip()

    if lower_name and not (lower_name.endswith(".jpg") or lower_name.endswith(".jpeg") or lower_name.endswith(".pdf")):
        raise ValueError("Only JPG and PDF files are supported.")

    if ct == "application/pdf" or lower_name.endswith(".pdf"):
        if not raw_bytes[:5].startswith(b"%PDF"):
            raise ValueError("Invalid PDF file.")
        return raw_bytes, "application/pdf", "pdf"

    if ct not in ("", "image/jpeg", "image/jpg", "application/octet-stream"):
        raise ValueError("Only JPG and PDF files are supported.")

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            if (img.format or "").upper() != "JPEG":
                raise ValueError("Only JPG and PDF files are supported.")

            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")

            if max(img.size) > MAX_IMAGE_DIM:
                img.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS)

            img.info.clear()
            out = BytesIO()
            img.save(out, format="JPEG", quality=80, optimize=True)
            compressed = _strip_jpeg_segments(out.getvalue())
            if len(compressed) > MAX_FILE_BYTES:
                out = BytesIO()
                img.save(out, format="JPEG", quality=60, optimize=True)
                compressed = _strip_jpeg_segments(out.getvalue())
            if len(compressed) > MAX_FILE_BYTES:
                raise ValueError("File size must not exceed 2 MB.")
            return compressed, "image/jpeg", "jpg"
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Only valid JPG and PDF files (max 2 MB) are supported.") from exc
