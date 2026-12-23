"""Async Supabase REST, RPC, Storage, and Edge Function client with HTTP keep-alive pooling."""

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
import weakref

import httpx


_DB_ERROR_MAP = [
    (
        "uq_payments_owner_txn",
        "This Transaction ID has already been recorded for this property owner.",
        "यह ट्रांज़ैक्शन आईडी इस मकान मालिक के पास पहले से दर्ज है।",
    ),
    (
        "PAYMENT_BAD_MONTH",
        "Billing month must be valid (YYYY-MM) within the last 24 and next 2 months.",
        "बिलिंग महीना सही (YYYY-MM) और पिछले 24 से अगले 2 महीनों के भीतर होना चाहिए।",
    ),
    (
        "PAYMENT_PROOF_MISSING",
        "Valid payment screenshot upload (JPG or PDF) is required for non-cash payments.",
        "गैर-नकद भुगतान के लिए अपलोड किया गया पेमेंट स्क्रीनशॉट (JPG या PDF) अनिवार्य है।",
    ),
    (
        "PAYMENT_EDIT_WINDOW_EXPIRED",
        "The 18-minute edit window has ended. Only the Owner can update this payment.",
        "18 मिनट की सुधार अवधि समाप्त हो चुकी है। अब केवल मकान मालिक ही बदल सकते हैं।",
    ),
    (
        "PAYMENT_FORBIDDEN_REVIEW_FIELDS",
        "Only the Owner can approve or reject payments.",
        "भुगतान की मंज़ूरी केवल मकान मालिक ही कर सकते हैं।",
    ),
    (
        "PAYMENT_ALREADY_REVIEWED",
        "This payment has already been reviewed by the Owner and can no longer be edited.",
        "यह भुगतान मकान मालिक द्वारा समीक्षित हो चुका है और अब इसमें बदलाव नहीं किया जा सकता।",
    ),
    (
        "PAYMENT_TXN_ID_REQUIRED",
        "Transaction ID is required for UPI, Bank, or Other payments.",
        "UPI, बैंक या अन्य भुगतान के लिए ट्रांज़ैक्शन आईडी अनिवार्य है।",
    ),
    (
        "PAYMENT_SCREENSHOT_REQUIRED",
        "Payment screenshot upload (JPG or PDF) is required for UPI, Bank, or Other payments.",
        "UPI, बैंक या अन्य भुगतान के लिए पेमेंट स्क्रीनशॉट (JPG या PDF) अपलोड करना अनिवार्य है।",
    ),
    (
        "PAYMENT_IMMUTABLE_METADATA",
        "Cannot alter payment ownership or edit-window timestamps.",
        "भुगतान के स्वामित्व या समय सीमा विवरण में बदलाव नहीं किया जा सकता।",
    ),
    (
        "PAYMENT_NOT_CREATOR",
        "You can only edit payments that you logged within the 18-minute window.",
        "आप केवल 18 मिनट के भीतर अपने दर्ज किए गए भुगतान में ही सुधार कर सकते हैं।",
    ),
    (
        "TENANT_FORBIDDEN_FIELDS",
        "Tenants cannot modify restricted account, rent, or approval fields.",
        "किरायेदार किराया, मंज़ूरी या प्रतिबंधित खाता फ़ील्ड नहीं बदल सकते।",
    ),
    (
        "MEMBER_LOCKED",
        "Approved co-residents cannot be overwritten directly. Submit an edit or removal request.",
        "मंज़ूर सह-निवासी की जानकारी सीधे बदली नहीं जा सकती। बदलाव या हटाने का अनुरोध भेजें।",
    ),
    (
        "OWNER_NOT_APPROVED",
        "Your owner account must be approved by Admin and active before managing tenants.",
        "किरायेदार प्रबंधित करने से पहले मालिक खाता एडमिन द्वारा मंज़ूर व सक्रिय होना चाहिए।",
    ),
    (
        "OWNER_FORBIDDEN_FIELDS",
        "Only Admin can change owner approval, active, or verification status.",
        "मालिक की मंज़ूरी, सक्रियता या सत्यापन स्थिति केवल एडमिन बदल सकते हैं।",
    ),
    (
        "PAYMENT_IMMUTABLE_HISTORY",
        "Payments cannot be edited silently. Reject pending or reverse approved payments with a reason.",
        "भुगतान चुपचाप बदला नहीं जा सकता। लंबित भुगतान अस्वीकार करें या मंज़ूर भुगतान कारण सहित निरस्त करें।",
    ),
    (
        "PAYMENT_REASON_REQUIRED",
        "Please enter a reason before rejecting or reversing a payment.",
        "भुगतान अस्वीकार या निरस्त करने से पहले कारण लिखना जरूरी है।",
    ),
    (
        "PAYMENT_NOT_APPROVED",
        "Only approved payments can be reversed.",
        "केवल मंज़ूर किए गए भुगतान ही निरस्त किए जा सकते हैं।",
    ),
    (
        "PAYMENT_DELETE_FORBIDDEN",
        "Payments cannot be deleted. Reject or reverse with a reason instead.",
        "भुगतान डिलीट नहीं किया जा सकता। इसके बजाय कारण सहित अस्वीकार या निरस्त करें।",
    ),
    (
        "PAYMENT_TENANT_INACTIVE",
        "Payments cannot be recorded for vacated or deleted tenants.",
        "कमरा खाली कर चुके या हटाए गए किरायेदारों के लिए भुगतान दर्ज नहीं किया जा सकता।",
    ),
    (
        "MONTHLY_DUES_IMMUTABLE",
        "Monthly rent records are fixed once created.",
        "मासिक किराये का रिकॉर्ड बनने के बाद बदला नहीं जा सकता।",
    ),
    (
        "PRIVACY_CONSENT_REQUIRED",
        "Please accept the privacy & data consent notice before submitting.",
        "सबमिट करने से पहले कृपया गोपनीयता और डेटा सहमति स्वीकार करें।",
    ),
    (
        "INVALID_PRIMARY_ID",
        "Please enter a valid approved ID number (12 digits for Aadhaar, or at least 4 characters for other IDs).",
        "कृपया सही पहचान पत्र नंबर दर्ज करें (आधार के लिए 12 अंक, या अन्य आईडी के लिए कम से कम 4 अक्षर)।",
    ),
    (
        "STAGED_FILE_MISSING",
        "Uploaded document could not be verified. Please re-attach the file and retry.",
        "अपलोड किया गया दस्तावेज़ सत्यापित नहीं हो सका। कृपया फाइल दोबारा चुनें।",
    ),
    (
        "CO_RESIDENT_REQUIRED",
        "Please fill compulsory details and ID uploads for every co-resident.",
        "कृपया हर सह-निवासी का अनिवार्य विवरण और आईडी अपलोड भरें।",
    ),
    (
        "OWNER_NOT_FOUND",
        "Selected Property Owner account is unavailable or not yet approved.",
        "चुना गया मकान मालिक खाता उपलब्ध नहीं है या अभी स्वीकृत नहीं हुआ है।",
    ),
    (
        "OWNER_MISMATCH",
        "Selected Property Owner does not match your registered account.",
        "चुना गया मकान मालिक आपके पंजीकृत खाते से मेल नहीं खाता।",
    ),
]


def map_db_error_message(raw_en: str, raw_hi: str = "") -> tuple[str, str]:
    text = raw_en or ""
    for needle, en, hi in _DB_ERROR_MAP:
        if needle in text:
            return en, hi
    if "row-level security" in text.lower() or "permission denied" in text.lower():
        return "Permission denied for this operation.", "इस कार्य के लिए आपके पास अनुमति नहीं है।"
    return raw_en, (raw_hi or raw_en)


class ApiError(Exception):
    def __init__(self, en: str, hi: Optional[str] = None, status: int = 400, payload: Optional[Dict[str, Any]] = None):
        super().__init__(en)
        self.en = en
        self.hi = hi or en
        self.status = status
        self.payload: Dict[str, Any] = payload or {}


def load_web_url() -> str:
    cfg_path = Path(__file__).resolve().parent / "config.json"
    web_url = os.getenv("KIRAYASETU_WEB_URL", "").strip()
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            web_url = web_url or str(data.get("web_url", "")).strip()
        except Exception:
            pass
    return (web_url or "https://kiraya-setu-five.vercel.app").rstrip("/")


def load_supabase_config() -> tuple[str, str]:
    cfg_path = Path(__file__).resolve().parent / "config.json"
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            url = url or str(data.get("supabase_url", "")).strip()
            key = key or str(data.get("supabase_publishable_key", "")).strip()
        except Exception:
            pass
    return url.rstrip("/"), key


class SupabaseApi:
    def __init__(self) -> None:
        self.url, self.key = load_supabase_config()
        self._timeout = httpx.Timeout(25.0, connect=10.0)
        self._limits = httpx.Limits(max_keepalive_connections=20, max_connections=50, keepalive_expiry=30.0)
        self._clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = weakref.WeakKeyDictionary()

    def _get_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(timeout=self._timeout, limits=self._limits)
            self._clients[loop] = client
        return client

    def is_configured(self) -> bool:
        return bool(self.url and self.key and "YOUR_PROJECT_ID" not in self.url)

    def _headers(self, token: Optional[str] = None, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        h = {"apikey": self.key}
        if token:
            h["Authorization"] = f"Bearer {token}"
        if extra:
            h.update(extra)
        return h

    def _parse_err(self, res: httpx.Response) -> ApiError:
        data: Dict[str, Any] = {}
        try:
            parsed = res.json()
            if isinstance(parsed, dict):
                data = parsed
                en = data.get("error") or data.get("message") or res.text
                hi = data.get("error_hi") or en
            else:
                en = str(parsed)
                hi = en
        except Exception:
            en = res.text or f"HTTP {res.status_code}"
            hi = en
        m_en, m_hi = map_db_error_message(str(en), str(hi))
        return ApiError(m_en, m_hi, res.status_code, data)

    async def invoke(self, fn: str, payload: Dict[str, Any], token: Optional[str] = None) -> Dict[str, Any]:
        client = self._get_client()
        res = await client.post(
            f"{self.url}/functions/v1/{fn}",
            headers=self._headers(token, {"Content-Type": "application/json"}),
            json=payload,
        )
        if res.status_code >= 400:
            raise self._parse_err(res)
        return res.json()

    async def select(self, table: str, token: Optional[str], params: Dict[str, str], single: bool = False) -> Any:
        headers = self._headers(token)
        if single:
            headers["Accept"] = "application/vnd.pgrst.object+json"
        client = self._get_client()
        res = await client.get(f"{self.url}/rest/v1/{table}", headers=headers, params=params)
        if single and res.status_code == 406:
            return None
        if res.status_code >= 400:
            raise self._parse_err(res)
        return res.json()

    async def insert(self, table: str, token: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        client = self._get_client()
        res = await client.post(
            f"{self.url}/rest/v1/{table}",
            headers=self._headers(token, {"Content-Type": "application/json", "Prefer": "return=representation"}),
            json=payload,
        )
        if res.status_code >= 400:
            raise self._parse_err(res)
        rows = res.json()
        return rows[0] if isinstance(rows, list) and rows else rows

    async def update(self, table: str, token: str, params: Dict[str, str], payload: Dict[str, Any]) -> None:
        client = self._get_client()
        res = await client.patch(
            f"{self.url}/rest/v1/{table}",
            headers=self._headers(token, {"Content-Type": "application/json"}),
            params=params,
            json=payload,
        )
        if res.status_code >= 400:
            raise self._parse_err(res)

    async def rpc(self, fn: str, token: str, payload: Dict[str, Any]) -> Any:
        client = self._get_client()
        res = await client.post(
            f"{self.url}/rest/v1/rpc/{fn}",
            headers=self._headers(token, {"Content-Type": "application/json"}),
            json=payload,
        )
        if res.status_code >= 400:
            raise self._parse_err(res)
        return res.json() if res.text else None

    async def upload_file(self, path: str, token: str, data: bytes, content_type: str) -> str:
        client = self._get_client()
        res = await client.post(
            f"{self.url}/storage/v1/object/tenant-docs/{path}",
            headers=self._headers(token, {"Content-Type": content_type}),
            content=data,
        )
        if res.status_code >= 400:
            raise self._parse_err(res)
        return path

    async def delete_file(self, path: str, token: str) -> None:
        if not path:
            return
        try:
            client = self._get_client()
            await client.delete(
                f"{self.url}/storage/v1/object/tenant-docs/{path}",
                headers=self._headers(token),
            )
        except Exception:
            pass

    async def delete_files(self, paths: List[str], token: str) -> None:
        for p in paths:
            if p:
                await self.delete_file(p, token)

    async def signed_url(self, path: str, token: str) -> str:
        client = self._get_client()
        res = await client.post(
            f"{self.url}/storage/v1/object/sign/tenant-docs/{path}",
            headers=self._headers(token, {"Content-Type": "application/json"}),
            json={"expiresIn": 300},
        )
        if res.status_code >= 400:
            raise self._parse_err(res)
        rel = res.json().get("signedURL", "")
        if rel.startswith("/object"):
            return f"{self.url}/storage/v1{rel}"
        return f"{self.url}{rel}" if rel.startswith("/") else rel

    async def refresh_session(self, refresh_token: str) -> Optional[Dict[str, Any]]:
        client = self._get_client()
        res = await client.post(
            f"{self.url}/auth/v1/token?grant_type=refresh_token",
            headers=self._headers(extra={"Content-Type": "application/json"}),
            json={"refresh_token": refresh_token},
        )
        if res.status_code >= 400:
            return None
        return res.json()

    async def sign_out(self, token: str) -> None:
        if not token:
            return
        try:
            client = self._get_client()
            await client.post(f"{self.url}/auth/v1/logout", headers=self._headers(token))
        except Exception:
            pass

    async def get_user(self, token: str) -> Dict[str, Any]:
        client = self._get_client()
        res = await client.get(f"{self.url}/auth/v1/user", headers=self._headers(token))
        if res.status_code >= 400:
            raise self._parse_err(res)
        return res.json()
