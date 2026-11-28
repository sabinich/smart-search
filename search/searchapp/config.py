import os
from dataclasses import dataclass
from pathlib import Path

from .glossary import Glossary


def truth(name, default=False):
    return os.getenv(name, str(default)).lower() in {"true", "yes", "1"}


def secret(name):
    path = os.getenv(f"{name}_FILE")
    return Path(path).read_text(encoding="utf-8").strip() if path else os.getenv(name)


@dataclass(frozen=True)
class Settings:
    dsn: str
    model_path: Path | None
    analytics_token: str | None
    orders_token: str | None
    allow_eval_modes: bool
    model_threads: int
    query_budget_ms: int
    semantic_floor: float
    db_pool_size: int
    allowed_origins: tuple[str, ...]
    glossary: Glossary | None = None
    assistant_url: str | None = None
    assistant_timeout: float = 8.0
    assistant_key: str | None = None
    assistant_auto: bool = False
    public_analytics: bool = False
    property_planner_url: str | None = None
    property_planner_model: str = ""
    property_planner_timeout: float = 5.0
    external_assistant_url: str | None = None
    external_assistant_model: str | None = None
    external_assistant_token: str | None = None
    external_assistant_timeout: float = 4.0

    @classmethod
    def from_env(cls):
        from psycopg.conninfo import make_conninfo

        dsn = os.getenv("SOFTLINE_DSN")
        if not dsn:
            password_file = Path(os.getenv("SOFTLINE_DB_PASSWORD_FILE", ".runtime/db-password"))
            if not password_file.is_file():
                raise RuntimeError("Set SOFTLINE_DSN or configure SOFTLINE_DB_PASSWORD_FILE")
            dsn = make_conninfo(host=os.getenv("SOFTLINE_DB_HOST", "127.0.0.1"), port=os.getenv("SOFTLINE_DB_PORT", "55432"),
                                dbname=os.getenv("SOFTLINE_DB_NAME", "softline"), user=os.getenv("SOFTLINE_DB_USER", "softline"),
                                password=password_file.read_text(encoding="utf-8").strip(), connect_timeout=5)
        model = os.getenv("SOFTLINE_MODEL_PATH")
        glossary_path = os.getenv("SOFTLINE_PM_GLOSSARY_FILE")
        glossary = Glossary.from_csv(Path(glossary_path)) if glossary_path else None
        if glossary_path and not glossary.row_count:
            raise ValueError("Configured PM glossary is missing or empty")
        analytics_token = secret("SOFTLINE_ANALYTICS_TOKEN")
        orders_token = secret("SOFTLINE_ORDERS_TOKEN")
        if analytics_token and analytics_token == orders_token:
            raise ValueError("Analytics and order tokens must be different")
        external_url = os.getenv("SOFTLINE_EXTERNAL_ASSIST_URL") or None
        external_model = os.getenv("SOFTLINE_EXTERNAL_ASSIST_MODEL") or None
        external_token = secret("SOFTLINE_EXTERNAL_ASSIST_TOKEN") or None
        if any((external_url, external_model, external_token)) and not all((external_url, external_model, external_token)):
            raise ValueError("External search assistance requires a URL, model and token")
        return cls(
            dsn=dsn, model_path=Path(model) if model else None,
            analytics_token=analytics_token,
            public_analytics=os.getenv("SOFTLINE_PUBLIC_ANALYTICS") == "1",
            orders_token=orders_token,
            allow_eval_modes=truth("SOFTLINE_ALLOW_EVAL_MODES"),
            model_threads=max(1, int(os.getenv("SOFTLINE_MODEL_THREADS", "2"))),
            query_budget_ms=max(50, int(os.getenv("SOFTLINE_QUERY_BUDGET_MS", "450"))),
            semantic_floor=float(os.getenv("SOFTLINE_SEMANTIC_FLOOR", "0.78")),
            db_pool_size=max(2, int(os.getenv("SOFTLINE_DB_POOL_SIZE", "5"))),
            allowed_origins=tuple(origin.strip() for origin in os.getenv("SOFTLINE_ALLOWED_ORIGINS", "").split(",") if origin.strip()),
            glossary=glossary,
            property_planner_url=os.getenv("SOFTLINE_PROPERTY_PLANNER_URL"),
            property_planner_model=os.getenv("SOFTLINE_PROPERTY_PLANNER_MODEL", ""),
            property_planner_timeout=max(0.25, min(10, float(os.getenv("SOFTLINE_PROPERTY_PLANNER_TIMEOUT", "5")))),
            assistant_url=os.getenv("SOFTLINE_ASSIST_URL"),
            assistant_timeout=max(0.25, min(15.0, float(os.getenv("SOFTLINE_ASSIST_TIMEOUT", "8")))),
            assistant_key=secret("SOFTLINE_ASSIST_KEY"),
            assistant_auto=truth("SOFTLINE_ASSIST_AUTO"),
            external_assistant_url=external_url,
            external_assistant_model=external_model,
            external_assistant_token=external_token,
            external_assistant_timeout=max(0.25, min(15.0, float(os.getenv("SOFTLINE_EXTERNAL_ASSIST_TIMEOUT", "4")))),
        )
