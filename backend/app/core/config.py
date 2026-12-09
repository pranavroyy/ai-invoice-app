from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    app_name: str = "InvoiceCheck AI API"
    app_env: str = "development"
    debug: bool = True
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    upload_dir: str = "uploads"
    invoice_metadata_file: str = "data/invoices.json"
    extractions_dir: str = "data/extractions"
    database_url: str = ""
    max_upload_size_mb: int = 10
    tesseract_cmd: str = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    min_pdf_text_chars: int = 10
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_timeout_seconds: int = 30
    verification_rounding_tolerance: Decimal = Decimal("0.01")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def upload_path(self) -> Path:
        path = Path(self.upload_dir)
        return path if path.is_absolute() else BACKEND_ROOT / path

    @property
    def metadata_path(self) -> Path:
        path = Path(self.invoice_metadata_file)
        return path if path.is_absolute() else BACKEND_ROOT / path

    @property
    def extractions_path(self) -> Path:
        path = Path(self.extractions_dir)
        return path if path.is_absolute() else BACKEND_ROOT / path

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def resolved_database_url(self) -> str:
        raw = (self.database_url or "").strip()
        if not raw:
            db_file = (self.metadata_path.parent / "invoicecheck.db").resolve()
            db_file.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{db_file.as_posix()}"

        if raw.startswith("postgres://"):
            return "postgresql+psycopg://" + raw[len("postgres://") :]
        if raw.startswith("postgresql://"):
            return "postgresql+psycopg://" + raw[len("postgresql://") :]

        if raw.startswith("sqlite:///") and not raw.startswith("sqlite:///:memory:"):
            sqlite_path_str = raw[len("sqlite:///") :]
            sqlite_path = Path(sqlite_path_str)
            if not sqlite_path.is_absolute():
                sqlite_path = (BACKEND_ROOT / sqlite_path).resolve()
            sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{sqlite_path.as_posix()}"

        return raw


@lru_cache
def get_settings() -> Settings:
    return Settings()
