"""Async Supabase REST, RPC, Storage, and Edge Function client with HTTP keep-alive pooling."""

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional
import weakref

import httpx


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
        return ApiError(str(en), str(hi), res.status_code, data)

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
            headers=self._headers(token, {"Content-Type": content_type, "x-upsert": "true"}),
            content=data,
        )
        if res.status_code >= 400:
            raise self._parse_err(res)
        return path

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

    async def get_user(self, token: str) -> Dict[str, Any]:
        client = self._get_client()
        res = await client.get(f"{self.url}/auth/v1/user", headers=self._headers(token))
        if res.status_code >= 400:
            raise self._parse_err(res)
        return res.json()
