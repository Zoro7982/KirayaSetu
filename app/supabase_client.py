"""Lightweight async Supabase HTTP client using httpx (PostgREST, Storage, Auth, Edge Functions)."""

import asyncio
from typing import Any, Dict, List, Optional, Tuple
import weakref
import httpx

from app.config import get_settings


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
            return str(msg), str(msg_hi), payload
        return str(payload), "", {}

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
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/functions/v1/{name}"
        headers = self._headers(access_token, {"Content-Type": "application/json"})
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
                "x-upsert": "true",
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


db = SupabaseClient()
