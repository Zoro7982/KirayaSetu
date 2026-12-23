from functools import lru_cache
import os
import secrets
from dotenv import load_dotenv

load_dotenv()
_EPHEMERAL_SECRET = secrets.token_hex(32)


class Settings:
    """Application configuration loaded from environment variables."""

    def __init__(self) -> None:
        self.supabase_url: str = os.getenv("SUPABASE_URL", "").rstrip("/")
        self.supabase_publishable_key: str = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
        self.app_secret_key: str = os.getenv("APP_SECRET_KEY") or _EPHEMERAL_SECRET
        self.app_env: str = os.getenv("APP_ENV", "development")
        self.port: int = int(os.getenv("PORT", "8000"))
        self.internal_proxy_secret: str = os.getenv("INTERNAL_PROXY_SECRET", "").strip()

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
