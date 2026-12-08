from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATASHEET_DIR = DATA_DIR / "datasheets"
UPLOAD_DIR = DATA_DIR / "uploads"


def _load_dotenv_file(env_path: Path) -> None:
    """纯标准库自动加载项目根目录 .env（不覆盖已显式设置的系统环境变量）"""
    if not env_path.exists() or not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        pass


_load_dotenv_file(BASE_DIR / ".env")

for _dir in (DATA_DIR, DATASHEET_DIR, UPLOAD_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


class Settings:
    APP_NAME: str = "芯替智审 · ChipSwap AI"
    APP_VERSION: str = "2.2.0"
    APP_ENV: str = os.getenv("APP_ENV", "dev").strip().lower()  # dev | prod
    APP_HOST: str = os.getenv("APP_HOST", "0.0.0.0")
    APP_PORT: int = int(os.getenv("APP_PORT", "8000"))

    DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'chipswap.db').as_posix()}")
    REDIS_URL: str = os.getenv("REDIS_URL", "").strip()

    MAAS_BASE_URL: str = os.getenv("MAAS_BASE_URL", "https://api.modelarts-maas.com/v1").rstrip("/")
    MAAS_API_KEY: str = os.getenv("MAAS_API_KEY", "").strip()
    MAAS_MODEL: str = os.getenv("MAAS_MODEL", "DeepSeek-V3")
    MAAS_VISION_MODEL: str = os.getenv("MAAS_VISION_MODEL", "Qwen2.5-VL-72B-Instruct")

    # 安全与访问控制配置（生产部署必须通过环境变量设置强随机值）
    DEFAULT_DEV_ENGINEER_KEY: str = "chipswap-eng-local-dev"
    SESSION_SECRET: str = os.getenv("SESSION_SECRET", "").strip() or secrets.token_hex(32)
    ENGINEER_API_KEY: str = os.getenv("ENGINEER_API_KEY", DEFAULT_DEV_ENGINEER_KEY).strip()
    COOKIE_SECURE: bool = (
        os.getenv("COOKIE_SECURE", "true" if APP_ENV == "prod" else "false").lower() == "true"
    )
    CORS_ORIGINS: list[str] = [
        o.strip()
        for o in os.getenv(
            "CORS_ORIGINS",
            "" if APP_ENV == "prod" else "http://127.0.0.1:8000,http://localhost:8000,http://127.0.0.1:8001,http://localhost:8001,http://127.0.0.1:5173,http://localhost:5173",
        ).split(",")
        if o.strip()
    ]

    # 上传、解析、速率限制与渲染资源硬上限
    MAX_BOM_BYTES: int = int(os.getenv("MAX_BOM_BYTES", str(2 * 1024 * 1024)))  # 2 MB
    MAX_XLSX_UNCOMPRESSED_BYTES: int = int(os.getenv("MAX_XLSX_UNCOMPRESSED_BYTES", str(10 * 1024 * 1024)))  # 10 MB
    MAX_BOM_ROWS: int = int(os.getenv("MAX_BOM_ROWS", "2000"))
    MAX_BOM_COLS: int = int(os.getenv("MAX_BOM_COLS", "50"))
    MAX_PDF_BYTES: int = int(os.getenv("MAX_PDF_BYTES", str(15 * 1024 * 1024)))  # 15 MB
    MAX_IMAGE_BYTES: int = int(os.getenv("MAX_IMAGE_BYTES", str(8 * 1024 * 1024)))  # 8 MB
    MAX_PDF_PAGES: int = int(os.getenv("MAX_PDF_PAGES", "300"))
    MAX_RENDER_PIXELS: int = int(os.getenv("MAX_RENDER_PIXELS", "2400"))
    MAX_HEAVY_CONCURRENCY: int = int(os.getenv("MAX_HEAVY_CONCURRENCY", "3"))
    RATE_LIMIT_AUDIT_PER_MIN: int = int(os.getenv("RATE_LIMIT_AUDIT_PER_MIN", "60"))
    RATE_LIMIT_PRESCREEN_PER_MIN: int = int(os.getenv("RATE_LIMIT_PRESCREEN_PER_MIN", "30"))
    LIVE_CATALOG_ENABLED: bool = os.getenv("LIVE_CATALOG_ENABLED", "true").strip().lower() == "true"
    LIVE_CATALOG_TIMEOUT_SEC: float = float(os.getenv("LIVE_CATALOG_TIMEOUT_SEC", "6.0"))
    # MaaS 额度保护：默认仅在库外复杂芯片国产提名/图档视觉/PDF入库时按需调用，且严格缓存+单次上限
    MAAS_MAX_RECALL_CALLS_PER_BOM: int = int(os.getenv("MAAS_MAX_RECALL_CALLS_PER_BOM", "5"))
    MAAS_ADVICE_ENABLED: bool = os.getenv("MAAS_ADVICE_ENABLED", "false").strip().lower() == "true"

    @property
    def is_prod(self) -> bool:
        return self.APP_ENV == "prod"

    @property
    def is_rds(self) -> bool:
        return not self.DATABASE_URL.startswith("sqlite")

    @property
    def maas_enabled(self) -> bool:
        return bool(self.MAAS_API_KEY)

    def assert_production_safety(self) -> None:
        if not self.is_prod:
            return
        if not self.ENGINEER_API_KEY or self.ENGINEER_API_KEY == self.DEFAULT_DEV_ENGINEER_KEY:
            raise RuntimeError("生产模式 (APP_ENV=prod) 严禁使用默认 ENGINEER_API_KEY，请通过环境变量设置强随机口令")
        if not os.getenv("SESSION_SECRET", "").strip():
            raise RuntimeError("生产模式 (APP_ENV=prod) 必须显式配置 SESSION_SECRET 环境变量")
        if not self.COOKIE_SECURE:
            raise RuntimeError("生产模式 (APP_ENV=prod) 必须启用 COOKIE_SECURE=true")
        if "*" in self.CORS_ORIGINS:
            raise RuntimeError("生产模式 (APP_ENV=prod) 禁止 CORS_ORIGINS 包含通配符 '*'")


settings = Settings()
