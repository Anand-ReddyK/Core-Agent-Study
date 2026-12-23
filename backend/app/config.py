"""Runtime configuration loaded from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
DEFAULT_DATA_DIR = BACKEND_DIR / "data"
DEFAULT_LESSON_PAGE_THRESHOLD = 2.0


def _parse_allowed_doc_roots(raw: str | None, data_dir: Path) -> tuple[Path, ...]:
    if raw is not None and raw.strip():
        roots = [
            Path(part.strip()).expanduser().resolve()
            for part in raw.split(os.pathsep)
            if part.strip()
        ]
        return tuple(roots)
    return (
        (REPO_ROOT / "docs").resolve(),
        (REPO_ROOT / "knowledge_packs").resolve(),
        (data_dir / "uploads").resolve(),
    )


@dataclass(frozen=True)
class Settings:
    workbench_db_path: Path
    checkpoints_db_path: Path
    frontend_dist_dir: Path
    env_file: Path | None = None
    seed_from_env: bool = True
    allowed_doc_roots: tuple[Path, ...] = ()
    lesson_page_threshold: float = DEFAULT_LESSON_PAGE_THRESHOLD

    def __post_init__(self) -> None:
        if not self.allowed_doc_roots:
            object.__setattr__(
                self,
                "allowed_doc_roots",
                _parse_allowed_doc_roots(None, self.workbench_db_path.parent),
            )


def get_settings() -> Settings:
    workbench_raw = os.getenv("WORKBENCH_DB_PATH")
    checkpoints_raw = os.getenv("CHECKPOINTS_DB_PATH")
    dist_raw = os.getenv("FRONTEND_DIST_DIR")
    seed_raw = os.getenv("WORKBENCH_SEED_FROM_ENV")
    env_file_raw = os.getenv("WORKBENCH_ENV_FILE")
    allowed_roots_raw = os.getenv("WORKBENCH_ALLOWED_DOC_ROOTS")
    threshold_raw = os.getenv("LESSON_PAGE_MASTERY_THRESHOLD")
    lesson_page_threshold = DEFAULT_LESSON_PAGE_THRESHOLD
    if threshold_raw is not None and threshold_raw.strip():
        try:
            parsed_threshold = float(threshold_raw)
            if parsed_threshold >= 0:
                lesson_page_threshold = parsed_threshold
        except ValueError:
            pass

    workbench_db_path = (
        Path(workbench_raw) if workbench_raw else DEFAULT_DATA_DIR / "workbench.db"
    )
    seed_from_env = True if seed_raw is None else seed_raw.strip().lower() not in {"0", "false"}
    if env_file_raw:
        env_file: Path | None = Path(env_file_raw)
    elif seed_from_env:
        env_file = REPO_ROOT / ".env"
    else:
        env_file = None

    return Settings(
        workbench_db_path=workbench_db_path,
        checkpoints_db_path=Path(checkpoints_raw) if checkpoints_raw else DEFAULT_DATA_DIR / "checkpoints.db",
        frontend_dist_dir=Path(dist_raw) if dist_raw else REPO_ROOT / "frontend" / "dist",
        env_file=env_file,
        seed_from_env=seed_from_env,
        allowed_doc_roots=_parse_allowed_doc_roots(allowed_roots_raw, workbench_db_path.parent),
        lesson_page_threshold=lesson_page_threshold,
    )
