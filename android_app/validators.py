"""Validation and formatting helpers for KirayaSetu Android app."""

from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from typing import Any, Dict, Optional, Tuple

IST = timezone(timedelta(hours=5, minutes=30))

MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB
APPROVED_PRIMARY_ID_TYPES = (
    "aadhaar",
    "voter_id",
    "pan",
    "driving_license",
    "passport",
    "ration_card",
)
PRIVACY_NOTICE_VERSION = "v1"


def mask_id_number(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    digits = "".join(ch for ch in val if ch.isdigit())
    if len(digits) == 12 and len("".join(ch for ch in val if ch.isalnum())) == 12:
        return f"XXXX-XXXX-{digits[-4:]}"
    if len(val) <= 4:
        return "*" * len(val)
    return ("*" * max(4, len(val) - 4)) + val[-4:]


def validate_primary_id(id_type: str, raw_number: str) -> Tuple[str, str]:
    clean_type = (id_type or "aadhaar").strip().lower()
    if clean_type not in APPROVED_PRIMARY_ID_TYPES:
        raise ValueError("Select a valid approved ID type.")
    if clean_type == "aadhaar":
        digits = "".join(ch for ch in (raw_number or "") if ch.isdigit())
        if len(digits) != 12:
            raise ValueError("Aadhaar number must be 12 digits.")
        return clean_type, digits
    clean_num = " ".join((raw_number or "").strip().split())
    if len(clean_num) < 4:
        raise ValueError("Enter a valid ID number (minimum 4 characters).")
    return clean_type, clean_num


def normalize_phone(raw: str) -> str:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def parse_whole_number(raw: str, label: str, minimum: int = 0, maximum: int = 10_000_000) -> int:
    val_str = (raw or "").strip()
    if not val_str or not val_str.isdigit():
        raise ValueError(f"{label} must be a whole number (digits only, no decimals).")
    num = int(val_str)
    if num < minimum or num > maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return num


def strip_jpeg_metadata(data: bytes) -> bytes:
    """Strip EXIF, GPS, XMP, IPTC, ICC (APP1..APP15) and COM segments from a JPEG stream."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return data
    out = bytearray(b"\xff\xd8")
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            # Corrupt marker alignment; return original if scan hasn't started
            return data
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        # Standalone markers (SOI/EOI/TEM/RST0..RST7)
        if marker in (0x00, 0x01) or (0xD0 <= marker <= 0xD9):
            out.extend((0xFF, marker))
            if marker == 0xD9:
                break
            continue
        # Start of Scan (SOS) copies compressed image payload cleanly through EOI
        if marker == 0xDA:
            out.extend((0xFF, marker))
            out.extend(data[i:])
            return bytes(out)
        if i + 2 > n:
            break
        seg_len = int.from_bytes(data[i : i + 2], "big")
        if seg_len < 2 or i + seg_len > n:
            return data
        # Strip APP1..APP15 (0xE1..0xEF, including EXIF/GPS/XMP) and COM (0xFE)
        if (0xE1 <= marker <= 0xEF) or marker == 0xFE:
            i += seg_len
            continue
        out.extend((0xFF, marker))
        out.extend(data[i : i + seg_len])
        i += seg_len
    return bytes(out)


def sanitize_jpeg_bytes(data: bytes) -> bytes:
    """Re-encode via Pillow (with EXIF orientation applied & metadata dropped) when available, else strip APP1..APP15/COM."""
    try:
        from PIL import Image, ImageOps  # type: ignore

        with Image.open(BytesIO(data)) as img:
            if (img.format or "").upper() != "JPEG":
                raise ValueError("Only JPG/JPEG and PDF files up to 2 MB are supported.")
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            if max(img.size) > 1400:
                img.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
            img.info.clear()
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=80, optimize=True)
            compressed = strip_jpeg_metadata(buf.getvalue())
            if len(compressed) > MAX_UPLOAD_BYTES:
                buf = BytesIO()
                img.save(buf, format="JPEG", quality=60, optimize=True)
                compressed = strip_jpeg_metadata(buf.getvalue())
            return compressed
    except ImportError:
        return strip_jpeg_metadata(data)


def validate_doc_bytes(data: bytes, filename: str) -> Tuple[bytes, str, str]:
    """Ensure uploaded file is JPG/JPEG or PDF <= 2 MB and strip JPEG metadata."""
    if not data:
        raise ValueError("Selected file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("File exceeds 2 MB limit. Choose a JPG or PDF under 2 MB.")
    name_low = (filename or "").lower().strip()
    is_pdf = data[:4] == b"%PDF" or name_low.endswith(".pdf")
    is_jpg = data[:3] == b"\xff\xd8\xff" or name_low.endswith(".jpg") or name_low.endswith(".jpeg")
    if is_pdf and data[:4] == b"%PDF":
        return data, "application/pdf", "pdf"
    if is_jpg and data[:3] == b"\xff\xd8\xff":
        clean_jpg = sanitize_jpeg_bytes(data)
        if len(clean_jpg) > MAX_UPLOAD_BYTES:
            raise ValueError("File exceeds 2 MB limit. Choose a JPG or PDF under 2 MB.")
        return clean_jpg, "image/jpeg", "jpg"
    raise ValueError("Only JPG/JPEG and PDF files up to 2 MB are supported.")


def today_ist(now_utc: Optional[datetime] = None) -> date:
    ref = now_utc or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return ref.astimezone(IST).date()


def today_ist_iso(now_utc: Optional[datetime] = None) -> str:
    return today_ist(now_utc).isoformat()


def current_billing_month(now_utc: Optional[datetime] = None) -> str:
    ref = now_utc or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return ref.astimezone(IST).strftime("%Y-%m")


def payment_seconds_remaining(payment: Dict[str, Any], now_utc: Optional[datetime] = None) -> int:
    raw = payment.get("editable_until")
    if not raw:
        return 0
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        now = now_utc or datetime.now(timezone.utc)
        return max(0, int((dt - now).total_seconds()))
    except Exception:
        return 0


def can_edit_payment(payment: Dict[str, Any], role: str, user_id: str, now_utc: Optional[datetime] = None) -> bool:
    if role == "owner":
        return False
    return (
        payment.get("logged_by_user_id") == user_id
        and payment.get("approval_status", "pending") == "pending"
        and payment_seconds_remaining(payment, now_utc) > 0
    )


def format_inr(amount: Any) -> str:
    try:
        val = int(round(float(amount or 0)))
    except Exception:
        return "0"
    neg = val < 0
    s = str(abs(val))
    if len(s) > 3:
        last3 = s[-3:]
        rest = s[:-3]
        parts = []
        while len(rest) > 2:
            parts.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.insert(0, rest)
        s = ",".join(parts) + "," + last3
    return ("-" if neg else "") + s


def format_ist_timestamp(raw_iso: Any, lang: str = "en") -> str:
    """Format an ISO timestamp into readable Asia/Kolkata date & time."""
    if not raw_iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(raw_iso).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ist_dt = dt.astimezone(IST)
        return ist_dt.strftime("%d %b %Y, %I:%M %p IST") if lang == "en" else ist_dt.strftime("%d/%m/%Y, %I:%M %p IST")
    except Exception:
        return str(raw_iso)[:16]
