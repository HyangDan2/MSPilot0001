"""Environment-variable configuration (TASK-07: env-var based config).

All settings come from the environment (see ``.env.example``). No
credentials are ever committed; real-provider credentials are empty in
B0.1 because only the Mock provider is real.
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
    # Real providers (B0.2+). Empty in B0.1; adapters refuse to run without them.
    kis_app_key: str = ""
    kis_app_secret: str = ""
    kis_account: str = ""
    kiwoom_app_key: str = ""
    kiwoom_app_secret: str = ""
    dart_api_key: str = ""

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
