"""Validation and formatting helpers for KirayaSetu Android app."""

from datetime import date, datetime, timezone
from typing import Any, Dict, Tuple

MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB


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


def validate_doc_bytes(data: bytes, filename: str) -> Tuple[bytes, str, str]:
    """Ensure uploaded file is JPG/JPEG or PDF and <= 2 MB."""
    if not data:
        raise ValueError("Selected file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("File exceeds 2 MB limit. Choose a JPG or PDF under 2 MB.")
    name_low = (filename or "").lower()
    is_pdf = data[:4] == b"%PDF" or name_low.endswith(".pdf")
    is_jpg = data[:3] == b"\xff\xd8\xff" or name_low.endswith(".jpg") or name_low.endswith(".jpeg")
    if is_pdf and data[:4] == b"%PDF":
        return data, "application/pdf", "pdf"
    if is_jpg and data[:3] == b"\xff\xd8\xff":
        return data, "image/jpeg", "jpg"
    raise ValueError("Only JPG/JPEG and PDF files up to 2 MB are supported.")


def current_billing_month() -> str:
    return date.today().strftime("%Y-%m")


def payment_seconds_remaining(payment: Dict[str, Any]) -> int:
    raw = payment.get("editable_until")
    if not raw:
        return 0
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        return max(0, int((dt - now).total_seconds()))
    except Exception:
        return 0


def can_edit_payment(payment: Dict[str, Any], role: str, user_id: str) -> bool:
    if role == "owner":
        return True
    return (
        payment.get("logged_by_user_id") == user_id
        and payment.get("approval_status") != "rejected"
        and payment_seconds_remaining(payment) > 0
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
