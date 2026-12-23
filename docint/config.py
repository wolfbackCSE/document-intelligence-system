"""All settings come from environment variables (or a .env file next to the project)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))


_load_env_file(ROOT / ".env")


def _int(name, default):
    return int(os.environ.get(name, default))


def _flag(name, default="0"):
    return os.environ.get(name, default).lower() in ("1", "true", "yes")


class Settings:
    def __init__(self):
        e = os.environ
        self.data_dir = Path(e.get("DOCINT_DATA_DIR", ROOT / "data"))
        self.db_path = self.data_dir / "docint.sqlite3"
        self.files_dir = self.data_dir / "files"
        # security
        self.api_keys = [k.strip() for k in e.get("DOCINT_API_KEYS", "").split(",") if k.strip()]
        self.auth_disabled = _flag("DOCINT_AUTH_DISABLED")
        self.rate_limit_per_min = _int("DOCINT_RATE_LIMIT_PER_MIN", 600)
        self.max_upload_mb = _int("DOCINT_MAX_UPLOAD_MB", 200)
        self.max_files_per_upload = _int("DOCINT_MAX_FILES_PER_UPLOAD", 50)
        self.max_pages = _int("DOCINT_MAX_PAGES", 5000)
        self.max_image_pixels = _int("DOCINT_MAX_IMAGE_PIXELS", 80_000_000)
        self.max_sheet_rows = _int("DOCINT_MAX_SHEET_ROWS", 200_000)
        # processing
        self.workers = _int("DOCINT_WORKERS", os.cpu_count() or 2)
        self.pages_per_job = _int("DOCINT_PAGES_PER_JOB", 10)
        self.job_timeout_s = _int("DOCINT_JOB_TIMEOUT_S", 600)
        self.max_attempts = _int("DOCINT_MAX_ATTEMPTS", 3)
        self.ocr_lang = e.get("DOCINT_OCR_LANG", "eng")
        self.ocr_dpi = _int("DOCINT_OCR_DPI", 200)
        # interpretation of dates such as 03/04/2026 (always flagged for review)
        self.day_first = _flag("DOCINT_DAY_FIRST", "1")
        self.review_confidence = float(e.get("DOCINT_REVIEW_CONFIDENCE", "0.6"))
        self.min_scan_quality = float(e.get("DOCINT_MIN_SCAN_QUALITY", "0.88"))   # below this OCR confidence a person always checks
        # AI: rules | hybrid | llm
        self.extractor = e.get("DOCINT_EXTRACTOR", "rules")
        self.llm_provider = e.get("DOCINT_LLM_PROVIDER", "anthropic")  # or openai (any compatible server)
        self.llm_model = e.get("DOCINT_LLM_MODEL", "claude-haiku-5-5")
        self.llm_api_key = e.get("DOCINT_LLM_API_KEY", "")
        self.llm_base_url = e.get("DOCINT_LLM_BASE_URL", "")
        self.llm_concurrency = _int("DOCINT_LLM_CONCURRENCY", 4)
        # embeddings: local | openai (any compatible /embeddings endpoint, e.g. Ollama)
        self.embedder = e.get("DOCINT_EMBEDDER", "local")
        self.embed_model = e.get("DOCINT_EMBED_MODEL", "text-embedding-3-small")
        self.embed_base_url = e.get("DOCINT_EMBED_BASE_URL", "https://api.openai.com/v1")
        self.embed_api_key = e.get("DOCINT_EMBED_API_KEY", "")


settings = Settings()


def reload_settings():
    """Re-read the environment into the existing object (used by tests)."""
    settings.__init__()
    return settings
