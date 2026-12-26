from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Financial Intelligence GraphRAG"
    app_env: str = "development"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    auth_database_url: str = "sqlite:///./data/auth.db"
    api_base_url: str = "http://localhost:18000"
    ui_base_url: str = "http://localhost:18501"
    session_cookie_name: str = "figr_session"
    csrf_cookie_name: str = "figr_csrf"
    cookie_secure: bool | None = None
    session_hours: int = Field(default=12, ge=1, le=24 * 30)
    remember_session_days: int = Field(default=30, ge=1, le=90)
    admin_bootstrap_email: str | None = None
    admin_bootstrap_password: SecretStr | None = None
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    login_rate_limit: int = Field(default=5, ge=3, le=20)
    login_rate_window_minutes: int = Field(default=15, ge=1, le=120)
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    vector_dimensions: int = Field(default=1536, ge=1, le=8192)
    max_upload_mb: int = Field(default=20, ge=1, le=100)
    max_pdf_pages: int = Field(default=500, ge=1, le=5000)
    max_table_rows: int = Field(default=10000, ge=1, le=100000)
    chunk_size: int = Field(default=1200, ge=200, le=8000)
    chunk_overlap: int = Field(default=150, ge=0, le=1000)

    @field_validator("chunk_overlap")
    @classmethod
    def overlap_must_be_less_than_chunk_size(cls, value: int, info) -> int:
        chunk_size = info.data.get("chunk_size", 1200)
        if value >= chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return value

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def llm_configured(self) -> bool:
        return bool(self.openai_api_key and self.openai_api_key.get_secret_value().strip())

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.app_env.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
