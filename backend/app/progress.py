"""Read-only wire contract for workflow-owned progress."""

from typing import Literal

from pydantic import BaseModel, Field

ProgressStatus = Literal["not_started", "in_progress", "completed", "skipped", "blocked"]


class ProgressRevision(BaseModel):
    run_id: str = Field(min_length=1)
    revision: int = Field(strict=True, ge=1)


class ProgressOwner(BaseModel):
    kind: Literal["research", "builder", "learn", "revise"]
    run_id: str
    subject_id: str | None = None
    session_id: str | None = None
    turn_id: str | None = None


class BuilderProgressOwner(ProgressOwner):
    kind: Literal["builder"] = "builder"
    draft_id: str


class ProgressTask(BaseModel):
    id: str
    label: str
    status: ProgressStatus
    depends_on: list[str] = Field(default_factory=list)
    required: bool
    reason: str | None = None


class OrderedProgressTask(ProgressTask):
    order: int = Field(ge=0)


class ProgressSnapshot(BaseModel):
    schema_version: Literal[1] = 1
    owner: ProgressOwner
    objective: str
    revision: int = Field(ge=1)
    tasks: list[OrderedProgressTask]


class BuilderProgressSnapshot(ProgressSnapshot):
    owner: BuilderProgressOwner

    def remaining_tasks(self, *, exclude_review: bool = False) -> list[OrderedProgressTask]:
        return [
            task for task in self.tasks
            if task.required and task.status != "completed" and (not exclude_review or task.id != "review")
        ]
