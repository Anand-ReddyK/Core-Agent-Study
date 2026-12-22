from pathlib import Path

import pytest


@pytest.fixture()
def temp_db_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    workbench_db = tmp_path / "workbench.db"
    checkpoints_db = tmp_path / "checkpoints.db"
    missing_dist = tmp_path / "nonexistent-dist"
    monkeypatch.setenv("WORKBENCH_DB_PATH", str(workbench_db))
    monkeypatch.setenv("CHECKPOINTS_DB_PATH", str(checkpoints_db))
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(missing_dist))
    monkeypatch.setenv("WORKBENCH_SEED_FROM_ENV", "0")
    return {
        "workbench_db": workbench_db,
        "checkpoints_db": checkpoints_db,
        "tmp_path": tmp_path,
    }
