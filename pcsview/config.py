"""Runtime settings, read from environment variables."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("PCS_DATA_DIR", "data")).resolve())
    max_upload_mb: int = field(default_factory=lambda: _int("PCS_MAX_UPLOAD_MB", 2048))
    max_points: int = field(default_factory=lambda: _int("PCS_MAX_POINTS", 20_000_000))
    api_key: str = field(default_factory=lambda: os.environ.get("PCS_API_KEY", ""))
    cors_origins: list = field(default_factory=lambda: [o for o in os.environ.get("PCS_CORS_ORIGINS", "").split(",") if o])
    max_grid_cells: int = field(default_factory=lambda: _int("PCS_MAX_GRID_CELLS", 25_000_000))
    max_tin_points: int = field(default_factory=lambda: _int("PCS_MAX_TIN_POINTS", 1_500_000))


def get_settings() -> Settings:
    return Settings()
