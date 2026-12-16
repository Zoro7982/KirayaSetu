"""Strict JPG & PDF validation and compression helpers (max 2 MB)."""

from io import BytesIO
from typing import Tuple
from PIL import Image, ImageOps

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MB hard cap
MAX_IMAGE_DIM = 1400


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

            out = BytesIO()
            img.save(out, format="JPEG", quality=80, optimize=True)
            compressed = out.getvalue()
            if len(compressed) > MAX_FILE_BYTES:
                out = BytesIO()
                img.save(out, format="JPEG", quality=60, optimize=True)
                compressed = out.getvalue()
            if len(compressed) > MAX_FILE_BYTES:
                raise ValueError("File size must not exceed 2 MB.")
            return compressed, "image/jpeg", "jpg"
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Only valid JPG and PDF files (max 2 MB) are supported.") from exc
