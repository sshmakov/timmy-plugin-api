"""Контракт-тесты пакета `timmy_plugin_api`.

Пакет — единый источник истины контрактов плагин-каналов Timmy. Тесты проверяют, что
публичный контракт цел и самодостаточен:

  * все имена публичного контракта импортируются из корня пакета;
  * пакет НЕ импортирует ядро `timmy.*` (лицензионная изоляция MIT);
  * pydantic-модели переживают JSON round-trip (`model_dump_json`/`model_validate_json`)
    — именно так задача плагина проходит через ядровый стор;
  * value-типы (`GateDecision`/`ParsedSignal`/`IntakeCapabilities`/`ClarifyLink`) —
    frozen dataclass'ы со стабильными полями;
  * `StoreReader`/`PluginContext` — конкретные реализации (ядро их инстанцирует),
    `StoreReader` работает поверх произвольного стора (duck-typing, без импорта ядра);
  * `secret()` читает значение по ИМЕНИ env-переменной и fail-closed при отсутствии;
  * `serve_takes_context`/`call_channel_serve` — обратная совместимость сигнатуры `serve`.
"""

from __future__ import annotations

import asyncio
import dataclasses
import pathlib
import subprocess
import sys

import pytest
from pydantic import BaseModel, ValidationError

import timmy_plugin_api as api

SRC_ROOT = pathlib.Path(__file__).resolve().parents[1] / "src"


# --- публичный контракт ------------------------------------------------------


def test_public_contract_is_importable():
    for name in api.__all__:
        assert hasattr(api, name), f"нет публичного имени {name!r}"


def test_protocols_are_runtime_checkable():
    # runtime_checkable Protocol'ы можно использовать в isinstance (структурная типизация).
    for proto in (
        api.IntakeSource,
        api.PollingIntakeSource,
        api.PushingIntakeSource,
        api.ServingIntakeSource,
        api.PluginChatChannel,
    ):
        assert issubclass(proto, object)
        assert getattr(proto, "_is_runtime_protocol", False), proto


def test_entry_point_groups():
    assert api.ENTRY_POINT_GROUP == "timmy.channels"
    assert api.INTAKE_GROUP == "timmy.intake"
    assert api.CHAT_GROUP == "timmy.chat"
    assert api.TRACKER_GROUP == "timmy.trackers"


def test_ticket_backend_protocol_is_runtime_checkable():
    # `TicketBackend` — структурный Protocol: плагин реализует его без наследования.
    assert getattr(api.TicketBackend, "_is_runtime_protocol", False)
    assert issubclass(api.TicketBackend, object)


def test_ticket_backend_has_all_protocol_methods():
    # Ровно 8 методов + атрибут channel_id (состав 1-в-1 с ядром).
    required = {
        "capabilities",
        "whoami",
        "get_ticket",
        "list_tickets",
        "list_ticket_notes",
        "create_ticket",
        "update_ticket",
        "comment_ticket",
    }
    assert required <= set(dir(api.TicketBackend))
    assert "channel_id" in getattr(api.TicketBackend, "__annotations__", {})


def test_ticket_backend_exposes_no_state_changers():
    # Security-контракт (зеркало ядрового test_ticket_backend.py): в поверхности Protocol
    # нет глаголов смены состояния/слияния — их намеренно не отдаём модели.
    banned = ("transition", "close", "assign", "state_event", "merge", "accept")
    offenders = {
        m for m in dir(api.TicketBackend) if not m.startswith("_") and any(v in m for v in banned)
    }
    assert offenders == set()


def test_ticket_backend_structural_duck_typing():
    # Плагин реализует контракт без наследования — duck-type-совместимость с tracker-тулом.

    class _FakeBackend:
        channel_id = "jira"

        def capabilities(self):
            return api.TicketCapabilities()

        def whoami(self):
            return api.Principal(id="1", username="bot")

        def get_ticket(self, tid):
            return api.Ticket(id=tid, title="t", body="", state="open", labels=[], web_url="")

        def list_tickets(self, *, refs=None, state="", limit=50):
            return []

        def list_ticket_notes(self, tid, *, limit=100):
            return []

        def create_ticket(self, *, title, body="", labels=None):
            return api.Ticket(id="1", title=title, body=body, state="open", labels=[], web_url="")

        def update_ticket(self, tid, *, title=None, body=None, labels=None):
            return api.Ticket(
                id=tid, title=title or "", body=body or "", state="open", labels=[], web_url=""
            )

        def comment_ticket(self, tid, body):
            return api.Note(id=1, body=body, author="bot", system=False)

    assert isinstance(_FakeBackend(), api.TicketBackend)
    # Пустой объект контракту НЕ соответствует.
    assert not isinstance(object(), api.TicketBackend)


def test_ticket_dto_shape_matches_kernel():
    t = api.Ticket(
        id="ABC-123",
        title="Заголовок",
        body="тело",
        state="In Progress",
        labels=["bug"],
        web_url="https://jira.invalid/ABC-123",
        author="alice",
        assignees=["bob"],
        fields={"severity": "high"},
        created_at="2026-01-01",
        updated_at="2026-01-02",
    )
    assert t.id == "ABC-123"  # id — СТРОКА (единственный ломающий DTO момент vs Issue.iid)
    assert t.fields == {"severity": "high"}
    # Форма — wire-контракт: набор полей pydantic-модели 1-в-1 с ядровым dataclass.
    assert set(api.Ticket.model_fields) == {
        "id",
        "title",
        "body",
        "state",
        "labels",
        "web_url",
        "author",
        "assignees",
        "fields",
        "created_at",
        "updated_at",
    }


def test_ticket_dto_optional_defaults():
    t = api.Ticket(id="1", title="t", body="", state="open", labels=[], web_url="")
    assert t.author == ""
    assert t.assignees == []
    assert t.fields == {}
    assert t.created_at == "" and t.updated_at == ""
    # Явные дефолты в модели (wire-контракт): у опциональных полей есть default,
    # у обязательных — нет.
    for name in ("author", "assignees", "fields", "created_at", "updated_at"):
        assert api.Ticket.model_fields[name].is_required() is False
    for name in ("id", "title", "body", "state", "labels", "web_url"):
        assert api.Ticket.model_fields[name].is_required() is True


def test_ticket_capabilities_defaults_match_kernel():
    caps = api.TicketCapabilities()
    # Дефолт = «gitlab умеет notes/create, но не кастомных полей/связей/вложений».
    assert caps.create is True
    assert caps.notes is True
    assert caps.fields is False
    assert caps.links is False
    assert caps.attachments is False


def test_note_and_principal_dto():
    note = api.Note(id=None, body="hi", author="bot", system=False)
    assert note.id is None
    assert set(api.Note.model_fields) == {"id", "body", "author", "system"}

    principal = api.Principal(id="42", username="bot")
    assert (principal.id, principal.username) == ("42", "bot")


# --- трекер-DTO: wire-контракт (pydantic round-trip + extra ignore + frozen) --


def test_ticket_dto_are_pydantic_models():
    # Проектное решение (#2): DTO — pydantic BaseModel (единый источник контракта),
    # а не dataclass: их нужно детерминированно (де)сериализовать на out-of-process
    # границе (roadmap #276).
    for model in (api.Ticket, api.TicketCapabilities, api.Note, api.Principal):
        assert issubclass(model, BaseModel)


def test_ticket_json_round_trip():
    t = api.Ticket(
        id="ABC-123",
        title="Заголовок",
        body="тело",
        state="In Progress",
        labels=["bug", "p0"],
        web_url="https://jira.invalid/ABC-123",
        author="alice",
        assignees=["bob"],
        fields={"severity": "high"},
        created_at="2026-01-01",
        updated_at="2026-01-02",
    )
    blob = t.model_dump_json()
    restored = api.Ticket.model_validate_json(blob)
    assert restored == t
    # dict round-trip (тот же контракт через MCP/JSON).
    assert api.Ticket.model_validate(t.model_dump(mode="json")) == t


def test_note_capabilities_principal_json_round_trip():
    note = api.Note(id=7, body="hi", author="bot", system=True)
    assert api.Note.model_validate_json(note.model_dump_json()) == note
    assert (
        api.Note.model_validate({"id": None, "body": "", "author": "x", "system": False}).id is None
    )

    caps = api.TicketCapabilities(fields=True, links=True, attachments=True)
    assert api.TicketCapabilities.model_validate_json(caps.model_dump_json()) == caps

    principal = api.Principal(id="42", username="bot")
    assert api.Principal.model_validate_json(principal.model_dump_json()) == principal


def test_ticket_dto_extra_fields_are_ignored():
    # Обратная совместимость через границы версий: отправитель добавил новое поле —
    # принимающая сторона (extra="ignore") не роняет валидацию, а молча отбрасывает.
    payload = {
        "id": "12",
        "title": "t",
        "body": "",
        "state": "open",
        "labels": [],
        "web_url": "",
        "future_field": "неизвестное поле из более новой версии",
    }
    t = api.Ticket.model_validate(payload)
    assert t.id == "12"
    assert "future_field" not in t.model_dump()
    # То же для остальных DTO.
    assert api.Note.model_validate(
        {"id": 1, "body": "b", "author": "a", "system": False, "x": 1}
    ) == api.Note(id=1, body="b", author="a", system=False)
    assert api.Principal.model_validate({"id": "1", "username": "u", "x": 1}) == api.Principal(
        id="1", username="u"
    )
    assert api.TicketCapabilities.model_validate({"create": True, "zzz": 1}).create is True


def test_ticket_dto_are_frozen():
    # Неизменяемость DTO (семантика прежних frozen dataclass в ядре): мутация поля
    # поднимает pydantic.ValidationError.
    t = api.Ticket(id="1", title="t", body="", state="open", labels=[], web_url="")
    with pytest.raises(ValidationError):
        t.title = "другое"  # type: ignore[misc]
    caps = api.TicketCapabilities()
    with pytest.raises(ValidationError):
        caps.create = False  # type: ignore[misc]
    principal = api.Principal(id="1", username="u")
    with pytest.raises(ValidationError):
        principal.username = "x"  # type: ignore[misc]


# --- лицензионная изоляция (MIT не тянет AGPL-ядро) --------------------------


def test_package_does_not_import_kernel():
    """Ни один модуль пакета не импортирует `timmy.*` (AGPL) — иначе MIT-линковка ядра."""
    offenders: list[str] = []
    for path in SRC_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if stripped.startswith(("import timmy", "from timmy")) and not stripped.startswith(
                "from timmy_plugin_api"
            ):
                offenders.append(f"{path.name}: {stripped}")
    assert not offenders, offenders


def test_import_timmy_plugin_api_leaves_no_timmy_module():
    """Свежий интерпретатор: импорт пакета не должен подтянуть `timmy` в sys.modules."""
    code = (
        "import sys, timmy_plugin_api as a; "
        "bad=[m for m in sys.modules if m=='timmy' or m.startswith('timmy.')]; "
        "print('BAD', bad)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(SRC_ROOT)},
        check=True,
    )
    assert "BAD []" in out.stdout, out.stdout


# --- pydantic-модели: JSON round-trip (контракт со стором ядра) --------------


def test_task_json_round_trip():
    task = api.Task(
        source=api.Source(kind=api.SourceKind.custom, channel="jira", ref="BE-123"),
        requester=api.Requester(id="alice", name="alice"),
        intent=api.Intent.fix_bug,
        targets=[api.Target(ref="grp/backend", role="source")],
    )
    blob = task.model_dump_json()
    restored = api.Task.model_validate_json(blob)
    assert restored.id == task.id
    assert restored.source.channel == "jira"
    assert restored.source.kind == api.SourceKind.custom
    assert restored.intent == api.Intent.fix_bug
    assert [t.ref for t in restored.targets] == ["grp/backend"]
    assert restored.state == api.State.intake


def test_enum_values_match_kernel_strings():
    # Значения enum'ов — строки ядра; это контракт JSON, а не имена классов.
    assert api.SourceKind.custom == "custom"
    assert api.Intent.fix_bug == "fix_bug"
    assert api.State.needs_approval == "needs_approval"
    assert {s.value for s in api.State} >= {"intake", "done", "blocked", "held", "failed"}


def test_task_defaults_and_helpers():
    task = api.Task(source=api.Source(kind=api.SourceKind.web_chat))
    assert task.spawned is True  # регресс-якорь: обычная задача-исполнение
    assert task.primary_target().ref == ""  # пустой Target, если целей нет
    assert task.id.startswith("T-")
    assert task.elapsed_seconds() is None  # started_at не задан


def test_new_task_id_unique():
    ids = {api.new_task_id() for _ in range(50)}
    assert len(ids) == 50


# --- value-типы: frozen dataclass'ы ------------------------------------------


def test_gate_decision():
    ok = api.GateDecision(allow=True)
    assert ok.allow and ok.reason == ""
    rej = api.GateDecision.reject("project_not_allowed")
    assert rej.allow is False
    assert rej.reason == "project_not_allowed"
    with pytest.raises(dataclasses.FrozenInstanceError):
        rej.allow = True  # type: ignore[misc]


def test_parsed_signal_defaults():
    task = api.Task(source=api.Source(kind=api.SourceKind.custom, channel="jira"))
    sig = api.ParsedSignal(task=task, event_id="BE-123", candidate_refs=("grp/backend",))
    assert sig.turn is False
    assert tuple(sig.candidate_refs) == ("grp/backend",)
    with pytest.raises(dataclasses.FrozenInstanceError):
        sig.event_id = "X"  # type: ignore[misc]


def test_intake_capabilities_allows():
    caps = api.IntakeCapabilities(poll=True, serve=True)
    assert caps.allows("poll") and caps.allows("serve")
    assert not caps.allows("push")
    assert not caps.allows("unknown_capability")


def test_clarify_link_fields():
    link = api.ClarifyLink(prior_id="T-1", prior_depth=1, question="уточни")
    assert (link.prior_id, link.prior_depth, link.question) == ("T-1", 1, "уточни")


def test_plugin_tool_write_flag():
    tool = api.PluginTool(name="x", description="d", run=lambda args: "ok")
    assert tool.write is False  # mutating только по явной декларации
    assert tool.parameters is None


# --- контекст плагина: конкретные реализации ---------------------------------


class _FakeStore:
    """Мини-стор: только то, что читает `StoreReader` (duck-typing вместо ядра)."""

    def __init__(self) -> None:
        self._state: dict[str, str] = {}
        self._tasks: dict[str, api.Task] = {}

    def get(self, task_id: str):
        return self._tasks.get(task_id)

    def list_tasks(self, state=None):
        return list(self._tasks.values())

    def read_actions(self, task_id: str):
        return [{"task_id": task_id}]

    def read_chat_messages(self, chat_id: str, limit: int = 50):
        return []

    def tasks_for_ref(self, ref: str, states=()):
        return []

    def intake_task_id(self, dedup_key: str):
        return None

    def remember_state(self, name: str, value: str) -> None:
        self._state[name] = str(value)

    def recall_state(self, name: str):
        return self._state.get(name)


def test_store_reader_cursors_and_reads():
    store = _FakeStore()
    task = api.Task(source=api.Source(kind=api.SourceKind.custom, channel="jira", ref="BE-1"))
    store._tasks[task.id] = task
    reader = api.StoreReader(store)

    assert reader.get_task(task.id) is not None
    assert len(reader.list_tasks()) == 1
    assert reader.read_actions(task.id) == [{"task_id": task.id}]

    reader.remember_state("jira_cursor", "2026-12-16T10:00:00.000+0000")
    assert reader.recall_state("jira_cursor") == "2026-12-16T10:00:00.000+0000"
    assert reader.recall_state("absent") is None


def test_plugin_context_secret_by_env_name(monkeypatch):
    ctx = api.PluginContext(
        channel_id="jira",
        store=api.StoreReader(_FakeStore()),
        secret_env="JIRA_TOKEN",
        config={"base_url": "https://jira.invalid"},
    )
    monkeypatch.setenv("JIRA_TOKEN", "s3cr3t")
    assert ctx.secret() == "s3cr3t"
    assert ctx.config["base_url"] == "https://jira.invalid"
    # fail-closed: имя не задано — пусто, без исключения.
    assert api.PluginContext(channel_id="x", store=api.StoreReader(_FakeStore())).secret() == ""


def test_plugin_context_gates_are_advisory():
    ctx = api.PluginContext(
        channel_id="jira",
        store=api.StoreReader(_FakeStore()),
        profile=api.ProfileView(
            name="team",
            allowlist_refs=frozenset({"grp/backend"}),
            chat_ids=("42",),
        ),
    )
    assert ctx.target_allowed("grp/backend")
    assert not ctx.target_allowed("grp/other")
    assert ctx.allows_chat("42")
    assert not ctx.allows_chat("7")
    # пустой allowlist/чаты = не ограничено (быстрая отказка, граница — за шлюзом).
    bare = api.PluginContext(channel_id="jira", store=api.StoreReader(_FakeStore()))
    assert bare.target_allowed("anything") and bare.allows_chat("999")


def test_channel_limits_from_settings_duck_typed():
    from types import SimpleNamespace

    limits = api.ChannelLimits.from_settings(
        SimpleNamespace(default_max_steps=7, conversation_max_steps=3)
    )
    assert limits.max_steps == 7
    assert limits.conversation_max_steps == 3
    assert limits.max_cost_units == 200_000  # дефолт, когда поля нет


# --- serve: обратная совместимость сигнатуры ---------------------------------


class _OldServe:
    async def serve(self, stop):
        return None


class _NewServe:
    async def serve(self, stop, ctx=None):
        self.got_ctx = ctx
        return None


class _NewServeKeyword:
    async def serve(self, stop, *, ctx=None):
        self.got_ctx = ctx


def test_serve_takes_context():
    assert api.serve_takes_context(_NewServe()) is True
    assert api.serve_takes_context(_NewServeKeyword()) is True
    assert api.serve_takes_context(_OldServe()) is False
    assert api.serve_takes_context(object()) is False  # нет `serve` вообще


def test_call_channel_serve_passes_ctx_when_accepted():
    plugin = _NewServe()
    asyncio.run(api.call_channel_serve(plugin, stop=object(), ctx={"k": 1}))
    assert plugin.got_ctx == {"k": 1}

    old = _OldServe()
    # старая сигнатура: ctx НЕ передаётся, TypeError не летит.
    asyncio.run(api.call_channel_serve(old, stop=object(), ctx={"k": 1}))
