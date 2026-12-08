from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATASHEET_DIR = DATA_DIR / "datasheets"
UPLOAD_DIR = DATA_DIR / "uploads"

for _dir in (DATA_DIR, DATASHEET_DIR, UPLOAD_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


class Settings:
    APP_NAME: str = "芯替智审 · ChipSwap AI"
    APP_VERSION: str = "2.2.0"
    APP_HOST: str = os.getenv("APP_HOST", "0.0.0.0")
    APP_PORT: int = int(os.getenv("APP_PORT", "8000"))

    DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'chipswap.db').as_posix()}")
    REDIS_URL: str = os.getenv("REDIS_URL", "").strip()

    MAAS_BASE_URL: str = os.getenv("MAAS_BASE_URL", "https://api.modelarts-maas.com/v1").rstrip("/")
    MAAS_API_KEY: str = os.getenv("MAAS_API_KEY", "").strip()
    MAAS_MODEL: str = os.getenv("MAAS_MODEL", "DeepSeek-V3")
    MAAS_VISION_MODEL: str = os.getenv("MAAS_VISION_MODEL", "Qwen2.5-VL-72B-Instruct")

    # 安全与访问控制配置（生产部署必须通过环境变量设置强随机值）
    SESSION_SECRET: str = os.getenv("SESSION_SECRET", "").strip() or secrets.token_hex(32)
    ENGINEER_API_KEY: str = os.getenv("ENGINEER_API_KEY", "chipswap-eng-local-dev").strip()
    COOKIE_SECURE: bool = os.getenv("COOKIE_SECURE", "false").lower() == "true"

    # 上传、解析与渲染资源硬上限（防内存耗尽与 Zip Bomb DoS）
    MAX_BOM_BYTES: int = int(os.getenv("MAX_BOM_BYTES", str(2 * 1024 * 1024)))  # 2 MB
    MAX_XLSX_UNCOMPRESSED_BYTES: int = int(os.getenv("MAX_XLSX_UNCOMPRESSED_BYTES", str(10 * 1024 * 1024)))  # 10 MB
    MAX_BOM_ROWS: int = int(os.getenv("MAX_BOM_ROWS", "2000"))
    MAX_BOM_COLS: int = int(os.getenv("MAX_BOM_COLS", "50"))
    MAX_PDF_BYTES: int = int(os.getenv("MAX_PDF_BYTES", str(15 * 1024 * 1024)))  # 15 MB
    MAX_IMAGE_BYTES: int = int(os.getenv("MAX_IMAGE_BYTES", str(8 * 1024 * 1024)))  # 8 MB
    MAX_PDF_PAGES: int = int(os.getenv("MAX_PDF_PAGES", "300"))
    MAX_RENDER_PIXELS: int = int(os.getenv("MAX_RENDER_PIXELS", "2400"))
    MAX_HEAVY_CONCURRENCY: int = int(os.getenv("MAX_HEAVY_CONCURRENCY", "3"))

    @property
    def is_rds(self) -> bool:
        return not self.DATABASE_URL.startswith("sqlite")

    @property
    def maas_enabled(self) -> bool:
        return bool(self.MAAS_API_KEY)


settings = Settings()
