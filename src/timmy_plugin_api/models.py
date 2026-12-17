"""MIT-модели задачи Timmy (единый источник истины контрактов, без импорта ядра).

Точно повторяют поля/типы/значения enum'ов ядровых pydantic-моделей (`timmy.core.task`),
но живут в MIT-пакете и НЕ импортируют AGPL-ядро. Оба потребителя — плагин-каналы
(MIT) и ядро (AGPL) — линкуют ТОЛЬКО этот пакет, поэтому он становится единым
источником истины контрактов: определения классов живут здесь, а ядро и плагины
реэкспортируют/используют их.

Почему pydantic BaseModel, а не dataclass: живой `SqliteStore.save` плагинной задачи
вызывает `task.model_dump_json()`, а обратная загрузка — `Task.model_validate_json()`.
Чтобы задача, собранная плагином, проходила через реальный шлюз/стор ядра без правок,
модели должны быть pydantic-совместимы (тот же JSON-контракт). pydantic — внешняя
MIT-библиотека, а не код ядра, так что AGPL-линковка не возникает.

Enum'ы — `enum.StrEnum` (как в ядре; py3.11+, пакет требует py3.12): значения совпадают
со строками ядра (`SourceKind.custom == "custom"`, `Intent.fix_bug == "fix_bug"`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_task_id() -> str:
    date = utcnow().strftime("%Y-%m-%d")
    return f"T-{date}-{uuid4().hex[:8]}"


class SourceKind(StrEnum):
    """Вид источника сигнала. Плагинный канал — всегда `custom` (иначе притворился бы
    встроенным; шлюз это проверяет)."""

    telegram = "telegram"
    gitlab_issue = "gitlab_issue"
    github_issue = "github_issue"
    nc_chat = "nc_chat"
    web_chat = "web_chat"
    cron = "cron"
    custom = "custom"


class State(StrEnum):
    """Состояние задачи в жизненном цикле Timmy (только чтение для плагина)."""

    intake = "intake"
    triaged = "triaged"
    planned = "planned"
    executing = "executing"
    needs_approval = "needs_approval"
    applied = "applied"
    verifying = "verifying"
    done = "done"
    blocked = "blocked"
    held = "held"
    failed = "failed"
    cancelled = "cancelled"


class Intent(StrEnum):
    """Намерение задачи (маппится из типа issue/тикета)."""

    fix_bug = "fix_bug"
    feature = "feature"
    review = "review"
    question = "question"
    chore = "chore"


class Source(BaseModel):
    kind: SourceKind
    channel: str = ""
    ref: str = ""
    url: str = ""
    raw: str = ""
    title: str = ""
    comment_id: str = ""
    context: str = ""
    thread: str = ""


class Requester(BaseModel):
    id: str = ""
    name: str = ""
    trusted: bool = False


class Target(BaseModel):
    ref: str = ""
    repo: str = ""
    base_branch: str = "main"
    role: Literal["source", "primary", "aux"] = "primary"


class TaskAttachment(BaseModel):
    file_id: str = ""
    name: str = "file"
    mime: str = ""
    size: int = 0


class Policy(BaseModel):
    approval: Literal["required", "auto"] = "required"
    max_steps: int = 30
    max_cost_units: int = 200_000
    timeout_s: int = 900
    network: Literal["allowlist", "open", "none"] = "allowlist"


class Task(BaseModel):
    id: str = Field(default_factory=new_task_id)
    source: Source
    requester: Requester = Field(default_factory=Requester)
    intent: Intent = Intent.chore
    targets: list[Target] = Field(default_factory=list)
    profile: str = ""
    policy: Policy = Field(default_factory=Policy)
    state: State = State.intake
    steps_used: int = 0
    cost_used: int = 0
    parent_task_id: str = ""
    clarification_depth: int = 0
    resume_note: str = ""
    resume_attempts: int = 0
    transient_attempts: int = 0
    subagent_depth: int = 0
    partial_result: str = ""
    spawned: bool = True
    conversation_id: str = ""
    related_task_ids: list[str] = Field(default_factory=list)
    attachments: list[TaskAttachment] = Field(default_factory=list)
    inbox_files: list[str] = Field(default_factory=list)
    file_refs: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def primary_target(self) -> Target:
        """Первая цель задачи (в связанном режиме — ровно одна). Пустой Target, если нет."""
        return self.targets[0] if self.targets else Target()

    def elapsed_seconds(self, now: datetime | None = None) -> float | None:
        """Длительность жизни задачи: `finished_at − started_at`, для незавершённой —
        `now − started_at`. None, если задача ещё не начиналась (`started_at` не задан).

        Есть и в ядре: пакет — источник истины модели `Task`, поэтому метод перенесён
        сюда, а ядро получает его через реэкспорт.
        """
        if self.started_at is None:
            return None
        end = self.finished_at if self.finished_at is not None else (now or utcnow())
        return max(0.0, (end - self.started_at).total_seconds())


__all__ = [
    "Intent",
    "Policy",
    "Requester",
    "Source",
    "SourceKind",
    "State",
    "Target",
    "Task",
    "TaskAttachment",
    "new_task_id",
    "utcnow",
]
