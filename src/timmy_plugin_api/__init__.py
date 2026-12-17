"""timmy_plugin_api — MIT-контракты плагин-каналов Timmy (единый источник истины).

Набор Protocol'ов, value-типов и pydantic-моделей, описывающих границу «плагин-канал ↔
ядро Timmy». Пакет НЕ импортирует ядро (`timmy.*`) и не тянет AGPL-код: это отдельный
MIT-пакет, который линкуют ОБА потребителя:

  * внешние плагины-каналы (MIT) — реализуют `IntakeSource`/`PluginChatChannel`,
    получают `PluginContext`/`StoreReader`, строят `Task`/`ParsedSignal`/`GateDecision`;
  * ядро Timmy (AGPL) — реэкспортирует эти имена из пакета (`timmy.channels.protocol.*`,
    `timmy.channels.context.*`) вместо собственных определений, так что классы живут
    только здесь, а ядро даёт импорты/алиасы (`PluginIntakeSource` = `IntakeSource`).

Совместимость с ядром — структурная (duck-typing) + одинаковый JSON pydantic-моделей:
шлюз `IntakeGateway` читает поля сигнала/задачи (`parsed.task`, `task.id`,
`task.source.channel`, `parsed.event_id`, `parsed.candidate_refs`) и вызывает
`task.model_dump_json()`, поэтому MIT-модель проходит через реальный стор ядра без
AGPL-линковки.

Публичный контракт пакета:
  * протоколы: `IntakeSource` (= ядровый `PluginIntakeSource`), `PollingIntakeSource`,
    `PushingIntakeSource`, `ServingIntakeSource`, `PluginChatChannel`;
  * контракты сигнала: `GateDecision`, `ParsedSignal`, `IntakeCapabilities`,
    `ClarifyLink`, `PluginTool`;
  * контекст плагина (конкретные реализации, которые инстанцирует ядро): `PluginContext`,
    `StoreReader`, `ChannelLimits`, `ProfileView`;
  * хелперы обратной совместимости `serve`: `serve_takes_context`, `call_channel_serve`;
  * модели задачи: `Task`, `Source`, `SourceKind`, `Requester`, `Target`, `Intent`,
    `State`, `Policy`, `TaskAttachment`;
  * группы entry-points: `ENTRY_POINT_GROUP`, `INTAKE_GROUP`, `CHAT_GROUP`.
"""

from .context import ChannelLimits, PluginContext, ProfileView, StoreReader
from .models import (
    Intent,
    Policy,
    Requester,
    Source,
    SourceKind,
    State,
    Target,
    Task,
    TaskAttachment,
    new_task_id,
    utcnow,
)
from .protocol import (
    CHAT_GROUP,
    ENTRY_POINT_GROUP,
    INTAKE_GROUP,
    ClarifyLink,
    GateDecision,
    IntakeCapabilities,
    IntakeSource,
    ParsedSignal,
    PluginChatChannel,
    PluginTool,
    PollingIntakeSource,
    PushingIntakeSource,
    ServingIntakeSource,
    call_channel_serve,
    serve_takes_context,
)

__all__ = [
    "CHAT_GROUP",
    "ENTRY_POINT_GROUP",
    "INTAKE_GROUP",
    "ChannelLimits",
    "ClarifyLink",
    "GateDecision",
    "Intent",
    "IntakeCapabilities",
    "IntakeSource",
    "ParsedSignal",
    "PluginChatChannel",
    "PluginContext",
    "PluginTool",
    "Policy",
    "PollingIntakeSource",
    "ProfileView",
    "PushingIntakeSource",
    "Requester",
    "ServingIntakeSource",
    "Source",
    "SourceKind",
    "State",
    "StoreReader",
    "Target",
    "Task",
    "TaskAttachment",
    "call_channel_serve",
    "new_task_id",
    "serve_takes_context",
    "utcnow",
]
