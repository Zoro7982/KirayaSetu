"""Lightweight async Supabase HTTP client using httpx (PostgREST, Storage, Auth, Edge Functions)."""

import asyncio
from typing import Any, Dict, List, Optional, Tuple
import weakref
import httpx

from app.config import get_settings


_DB_ERROR_MAP: List[Tuple[str, str, str]] = [
    (
        "uq_payments_owner_txn",
        "This Transaction ID has already been recorded for this property owner. Please check before re-submitting.",
        "यह ट्रांज़ैक्शन आईडी इस मकान मालिक के पास पहले से दर्ज है। कृपया दोबारा दर्ज करने से पहले जाँच करें।",
    ),
    (
        "PAYMENT_BAD_MONTH",
        "Billing month must be valid (YYYY-MM) within the last 24 months and next 2 months.",
        "बिलिंग महीना सही (YYYY-MM) और पिछले 24 से अगले 2 महीनों के भीतर होना चाहिए।",
    ),
    (
        "PAYMENT_PROOF_MISSING",
        "Valid payment screenshot upload (JPG or PDF) is required for non-cash payments.",
        "गैर-नकद भुगतान के लिए अपलोड किया गया पेमेंट स्क्रीनशॉट (JPG या PDF) अनिवार्य है।",
    ),
    (
        "PAYMENT_EDIT_WINDOW_EXPIRED",
        "The 18-minute edit window has ended. Only the Owner can update this payment now.",
        "18 मिनट की सुधार अवधि समाप्त हो चुकी है। अब केवल मकान मालिक ही इस भुगतान को बदल सकते हैं।",
    ),
    (
        "PAYMENT_FORBIDDEN_REVIEW_FIELDS",
        "Only the Owner can approve, reject, or review payments.",
        "भुगतान की मंज़ूरी या समीक्षा केवल मकान मालिक ही कर सकते हैं।",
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
        "Approved co-resident details cannot be overwritten directly. Submit an edit or removal request for Owner approval.",
        "मंज़ूर सह-निवासी की जानकारी सीधे बदली नहीं जा सकती। बदलाव या हटाने का अनुरोध भेजें।",
    ),
    (
        "OWNER_NOT_APPROVED",
        "Your owner account must be approved by Admin and active before managing tenant records.",
        "किरायेदार रिकॉर्ड प्रबंधित करने से पहले आपका मालिक खाता एडमिन द्वारा मंज़ूर और सक्रिय होना आवश्यक है।",
    ),
    (
        "OWNER_FORBIDDEN_FIELDS",
        "Only Admin can change owner approval, active, or verification status.",
        "मालिक की मंज़ूरी, सक्रियता या सत्यापन स्थिति केवल एडमिन बदल सकते हैं।",
    ),
    (
        "PAYMENT_IMMUTABLE_HISTORY",
        "Payments cannot be edited silently. Reject pending or reverse approved payments with a reason.",
        "भुगतान को चुपचाप बदला नहीं जा सकता। लंबित भुगतान को अस्वीकार करें या मंज़ूर भुगतान को कारण सहित निरस्त करें।",
    ),
    (
        "PAYMENT_REASON_REQUIRED",
        "Please enter a reason before rejecting or reversing a payment.",
        "भुगतान अस्वीकार या निरस्त करने से पहले कारण लिखना जरूरी है।",
    ),
    (
        "PAYMENT_NOT_APPROVED",
        "Only approved payments can be reversed.",
        "केवल मंज़ूर किए गए भुगतान ही निरस्त (रिवर्स) किए जा सकते हैं।",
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
        "एक बार बनने के बाद मासिक किराये का रिकॉर्ड बदला नहीं जा सकता।",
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
        "Uploaded document could not be verified. Please re-attach the JPG or PDF file and retry.",
        "अपलोड किया गया दस्तावेज़ सत्यापित नहीं हो सका। कृपया JPG या PDF फाइल दोबारा चुनें।",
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


def map_db_error_message(raw_en: str, raw_hi: str = "") -> Tuple[str, str]:
    """Translate raw database constraint or trigger codes into clear English and Hindi user errors."""
    text = raw_en or ""
    for needle, en, hi in _DB_ERROR_MAP:
        if needle in text:
            return en, hi
    if "row-level security" in text.lower() or "permission denied" in text.lower():
        return (
            "Permission denied for this operation.",
            "इस कार्य के लिए आपके पास अनुमति नहीं है।",
        )
    return raw_en, (raw_hi or raw_en)


class SupabaseError(Exception):
    """Raised when Supabase returns an error response."""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        message_hi: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.message_hi = message_hi or message
        self.status_code = status_code
        self.payload: Dict[str, Any] = payload or {}


class SupabaseClient:
    """Thin async wrapper over Supabase REST, Auth, Storage, and Edge Functions."""

    def __init__(self) -> None:
        settings = get_settings()
        self.base_url = settings.supabase_url
        self.publishable_key = settings.supabase_publishable_key
        self._timeout = httpx.Timeout(20.0, connect=10.0)
        self._limits = httpx.Limits(max_keepalive_connections=20, max_connections=50, keepalive_expiry=30.0)
        self._clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = weakref.WeakKeyDictionary()

    def _get_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(timeout=self._timeout, limits=self._limits)
            self._clients[loop] = client
        return client

    def _headers(self, access_token: Optional[str] = None, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "apikey": self.publishable_key,
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        if extra:
            headers.update(extra)
        return headers

    @staticmethod
    def _extract_error_payload(resp: httpx.Response) -> Tuple[str, str, Dict[str, Any]]:
        try:
            payload = resp.json()
        except Exception:
            return (resp.text or f"Request failed ({resp.status_code})", "", {})
        if isinstance(payload, dict):
            msg = (
                payload.get("error_description")
                or payload.get("message")
                or payload.get("msg")
                or payload.get("error")
                or str(payload)
            )
            msg_hi = payload.get("error_hi", "")
            mapped_en, mapped_hi = map_db_error_message(str(msg), str(msg_hi))
            return mapped_en, mapped_hi, payload
        mapped_en, mapped_hi = map_db_error_message(str(payload), "")
        return mapped_en, mapped_hi, {}

    @classmethod
    def _extract_error(cls, resp: httpx.Response) -> Tuple[str, str]:
        msg, msg_hi, _ = cls._extract_error_payload(resp)
        return msg, msg_hi

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            client = self._get_client()
            return await client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise SupabaseError(
                "Unable to reach database service. Please try again.",
                503,
                "सर्वर से संपर्क नहीं हो पा रहा है। कृपया इंटरनेट जाँचें और दोबारा कोशिश करें।",
            ) from exc

    async def invoke_function(
        self,
        name: str,
        payload: Dict[str, Any],
        access_token: Optional[str] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/functions/v1/{name}"
        merged: Dict[str, str] = {"Content-Type": "application/json"}
        if extra_headers:
            merged.update(extra_headers)
        headers = self._headers(access_token, merged)
        resp = await self._request("POST", url, json=payload, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi, data = self._extract_error_payload(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi, data)
        return resp.json()

    async def exchange_pkce_code(self, auth_code: str, code_verifier: str) -> Dict[str, Any]:
        url = f"{self.base_url}/auth/v1/token?grant_type=pkce"
        headers = self._headers(None, {"Content-Type": "application/json"})
        resp = await self._request(
            "POST",
            url,
            json={"auth_code": auth_code, "code_verifier": code_verifier},
            headers=headers,
        )
        if resp.status_code >= 400:
            msg, msg_hi, data = self._extract_error_payload(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi, data)
        return resp.json()

    async def verify_token_hash(self, token_hash: str, token_type: str = "signup") -> Dict[str, Any]:
        url = f"{self.base_url}/auth/v1/verify"
        headers = self._headers(None, {"Content-Type": "application/json"})
        resp = await self._request(
            "POST",
            url,
            json={"token_hash": token_hash, "type": token_type},
            headers=headers,
        )
        if resp.status_code >= 400:
            msg, msg_hi, data = self._extract_error_payload(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi, data)
        return resp.json()

    async def refresh_session(self, refresh_token: str) -> Dict[str, Any]:
        url = f"{self.base_url}/auth/v1/token?grant_type=refresh_token"
        headers = self._headers(None, {"Content-Type": "application/json"})
        resp = await self._request("POST", url, json={"refresh_token": refresh_token}, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        return resp.json()

    async def sign_out(self, access_token: str) -> None:
        if not access_token:
            return
        url = f"{self.base_url}/auth/v1/logout"
        try:
            await self._request("POST", url, headers=self._headers(access_token))
        except SupabaseError:
            pass

    async def get_auth_user(self, access_token: str) -> Dict[str, Any]:
        url = f"{self.base_url}/auth/v1/user"
        headers = self._headers(access_token)
        resp = await self._request("GET", url, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        return resp.json()

    async def select(
        self,
        table: str,
        access_token: str,
        params: Optional[Dict[str, str]] = None,
        single: bool = False,
    ) -> Any:
        url = f"{self.base_url}/rest/v1/{table}"
        extra = {"Accept": "application/vnd.pgrst.object+json" if single else "application/json"}
        headers = self._headers(access_token, extra)
        resp = await self._request("GET", url, params=params or {}, headers=headers)
        if resp.status_code == 406 and single:
            return None
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        return resp.json()

    async def insert(
        self,
        table: str,
        access_token: str,
        data: Dict[str, Any],
        returning: bool = True,
    ) -> Any:
        url = f"{self.base_url}/rest/v1/{table}"
        prefer = "return=representation" if returning else "return=minimal"
        headers = self._headers(
            access_token,
            {
                "Content-Type": "application/json",
                "Prefer": prefer,
            },
        )
        resp = await self._request("POST", url, json=data, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        if not returning:
            return None
        rows = resp.json()
        return rows[0] if isinstance(rows, list) and rows else rows

    async def update(
        self,
        table: str,
        access_token: str,
        filters: Dict[str, str],
        data: Dict[str, Any],
        returning: bool = True,
    ) -> List[Dict[str, Any]]:
        url = f"{self.base_url}/rest/v1/{table}"
        prefer = "return=representation" if returning else "return=minimal"
        headers = self._headers(
            access_token,
            {
                "Content-Type": "application/json",
                "Prefer": prefer,
            },
        )
        resp = await self._request("PATCH", url, params=filters, json=data, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        if not returning:
            return []
        return resp.json()

    async def delete(
        self,
        table: str,
        access_token: str,
        filters: Dict[str, str],
    ) -> None:
        url = f"{self.base_url}/rest/v1/{table}"
        headers = self._headers(access_token)
        resp = await self._request("DELETE", url, params=filters, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)

    async def rpc(
        self,
        fn_name: str,
        access_token: str,
        params: Dict[str, Any],
    ) -> Any:
        url = f"{self.base_url}/rest/v1/rpc/{fn_name}"
        headers = self._headers(access_token, {"Content-Type": "application/json"})
        resp = await self._request("POST", url, json=params, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        return resp.json()

    async def upload_file(
        self,
        bucket: str,
        object_path: str,
        access_token: str,
        content: bytes,
        content_type: str,
    ) -> str:
        url = f"{self.base_url}/storage/v1/object/{bucket}/{object_path}"
        headers = self._headers(
            access_token,
            {
                "Content-Type": content_type,
            },
        )
        resp = await self._request("POST", url, content=content, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        return object_path

    async def download_file(
        self,
        bucket: str,
        object_path: str,
        access_token: str,
    ) -> Tuple[bytes, str]:
        url = f"{self.base_url}/storage/v1/object/authenticated/{bucket}/{object_path}"
        headers = self._headers(access_token)
        resp = await self._request("GET", url, headers=headers)
        if resp.status_code >= 400:
            msg, msg_hi = self._extract_error(resp)
            raise SupabaseError(msg, resp.status_code, msg_hi)
        ct = resp.headers.get("content-type", "application/octet-stream")
        return resp.content, ct

    async def delete_file(
        self,
        bucket: str,
        object_path: str,
        access_token: str,
    ) -> None:
        if not object_path:
            return
        url = f"{self.base_url}/storage/v1/object/{bucket}/{object_path}"
        headers = self._headers(access_token)
        try:
            await self._request("DELETE", url, headers=headers)
        except SupabaseError:
            pass

    async def delete_files(
        self,
        bucket: str,
        object_paths: List[str],
        access_token: str,
    ) -> None:
        for p in object_paths:
            if p:
                await self.delete_file(bucket, p, access_token)


db = SupabaseClient()
