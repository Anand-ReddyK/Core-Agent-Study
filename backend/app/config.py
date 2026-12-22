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
    env_file: Path | None = None
    seed_from_env: bool = True


def get_settings() -> Settings:
    workbench_raw = os.getenv("WORKBENCH_DB_PATH")
    checkpoints_raw = os.getenv("CHECKPOINTS_DB_PATH")
    dist_raw = os.getenv("FRONTEND_DIST_DIR")
    seed_raw = os.getenv("WORKBENCH_SEED_FROM_ENV")
    env_file_raw = os.getenv("WORKBENCH_ENV_FILE")

    seed_from_env = True if seed_raw is None else seed_raw.strip().lower() not in {"0", "false"}
    if env_file_raw:
        env_file: Path | None = Path(env_file_raw)
    elif seed_from_env:
        env_file = REPO_ROOT / ".env"
    else:
        env_file = None

    return Settings(
        workbench_db_path=Path(workbench_raw) if workbench_raw else DEFAULT_DATA_DIR / "workbench.db",
        checkpoints_db_path=Path(checkpoints_raw) if checkpoints_raw else DEFAULT_DATA_DIR / "checkpoints.db",
        frontend_dist_dir=Path(dist_raw) if dist_raw else REPO_ROOT / "frontend" / "dist",
        env_file=env_file,
        seed_from_env=seed_from_env,
    )
