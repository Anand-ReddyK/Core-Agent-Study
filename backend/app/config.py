"""Runtime configuration loaded from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
DEFAULT_DATA_DIR = BACKEND_DIR / "data"


@dataclass(frozen=True)
class Settings:
    workbench_db_path: Path
    checkpoints_db_path: Path
    frontend_dist_dir: Path


def get_settings() -> Settings:
    workbench_raw = os.getenv("WORKBENCH_DB_PATH")
    checkpoints_raw = os.getenv("CHECKPOINTS_DB_PATH")
    dist_raw = os.getenv("FRONTEND_DIST_DIR")

    return Settings(
        workbench_db_path=Path(workbench_raw) if workbench_raw else DEFAULT_DATA_DIR / "workbench.db",
        checkpoints_db_path=Path(checkpoints_raw) if checkpoints_raw else DEFAULT_DATA_DIR / "checkpoints.db",
        frontend_dist_dir=Path(dist_raw) if dist_raw else REPO_ROOT / "frontend" / "dist",
    )
