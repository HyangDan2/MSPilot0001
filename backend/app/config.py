"""Environment-variable configuration (TASK-07: env-var based config).

Base settings come from the environment (see ``.env.example``). Since
Stage 06 the Settings UI can override provider enablement, paper mode,
rate limits, the active provider, and credentials at runtime; those
overrides live server-side (credentials Fernet-encrypted in SQLite,
see ``app.security`` / ``app.settings_service``) and are merged over
this base by ``SettingsService.effective_settings()``. Environment
credentials remain supported as a fallback. Never commit values.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Server settings, read from ``MSP_*`` environment variables."""

    host: str = "127.0.0.1"
    port: int = 8000
    data_dir: Path = Path("./data")
    default_provider: str = "mock"
    # Mock provider scenario (WO-MSP-0002 §3.3); deterministic seed.
    mock_scenario: str = "normal"
    mock_seed: int = 42
    # Real providers. Empty until the Final API Configuration Gate;
    # adapters refuse live calls without them. Never commit values.
    kis_app_key: str = ""
    kis_app_secret: str = ""
    kis_account: str = ""
    kis_paper: bool = False
    kiwoom_app_key: str = ""
    kiwoom_app_secret: str = ""
    kiwoom_paper: bool = False
    krx_api_key: str = ""
    dart_api_key: str = ""
    # Data platform policy (Stage 02).
    retention_intraday_days: int = 400  # 1m/5m bars kept this long
    retention_daily_days: int = 0  # 0 = keep forever
    collection_batch_size: int = 50
    # Stage 06 security. admin_password (MSP_ADMIN_PASSWORD) enables the
    # admin auth gate; it is also settable via the Settings UI (stored
    # PBKDF2-hashed). vault_key (MSP_VAULT_KEY) is the Fernet key for
    # credential encryption; empty = generated key file in data_dir.
    admin_password: str = ""
    vault_key: str = ""
    # Set MSP_COOKIE_SECURE=true behind an HTTPS reverse proxy.
    cookie_secure: bool = False
    # Runtime override merged by SettingsService (not env-driven):
    # provider name -> requests-per-second cap chosen in Settings UI.
    rate_limit_overrides: dict[str, float] = {}

    model_config = {"env_prefix": "MSP_", "env_file": ".env", "extra": "ignore"}

    @property
    def duckdb_path(self) -> Path:
        return self.data_dir / "duckdb" / "mspilot.duckdb"

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "meta.sqlite"

    @property
    def parquet_dir(self) -> Path:
        return self.data_dir / "datasets"

    def ensure_dirs(self) -> None:
        self.duckdb_path.parent.mkdir(parents=True, exist_ok=True)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        self.parquet_dir.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    settings = Settings()
    # Allow MSP_DATA_DIR to be given as a relative path; resolve against CWD.
    settings.data_dir = Path(os.environ.get("MSP_DATA_DIR", str(settings.data_dir))).expanduser()
    settings.ensure_dirs()
    return settings
