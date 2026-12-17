"""Контекст выполнения плагина канала (единый источник истины, без импорта ядра).

Плагин обязан получать ровно то, что нужно для его работы, и ничего лишнего. Поэтому
он не получает стор (`Store`) целиком (там `save`/`claim_dedup`/`append_action` — прямой
путь в обход шлюза), а получает:

  * `StoreReader` — read-only фасад стора (чтение задач/журнала/истории чата) плюс
    курсоры самого канала (`remember_state`/`recall_state`) — единственная разрешённая
    плагину запись в штатную таблицу `intake_state`;
  * `ChannelLimits` — бюджеты канала (шаги/стоимость/timeout, ходы разговора) и флаг
    возможности; приходят из конфига ядра/профиля, плагин их не назначает;
  * `ProfileView` — узкое представление профиля (только имя + allowlist-refs + каналы):
    плагину незачем чужой cred;
  * `PluginContext` — всё, что плагин имеет право видеть при исполнении; `secret()` —
    доступ к секрету по **ИМЕНИ** env-переменной (значение нигде не сериализуется и не
    возвращается в строке, а отсутствующая переменная даёт `""` — fail-closed).

Всё это — ДАННЫЕ для плагина, а не права: права (постановка в очередь, доставка в чат)
выдаёт только шлюз ядра.

Почему реализации (dataclass/класс), а не Protocol: ядро само инстанцирует эти типы
(`PluginContext(channel_id=…, store=StoreReader(store), …)`) и передаёт их плагину.
Чтобы определения классов жили ТОЛЬКО здесь (единый источник истины), а не дублировались
в ядре, конкретные реализации переносятся в пакет. AGPL-зависимости сведены к нулю:
`store`/`profile`/`settings` принимаются как `Any` (duck-typing), а `Task` — из
MIT-`models` этого же пакета. Ядро реэкспортирует эти имена из пакета.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .models import Task


class StoreReader:
    """Read-only фасад стора для плагина + курсоры канала.

    Только чтение задач/журнала. Запись в очередь/журнал — исключительное право
    шлюзов ядра: иначе плагин мог бы поставить задачу, минуя allowlist/approval/бюджеты,
    или подделать ActionLog.

    Единственное исключение — `remember_state`/`recall_state`: персистентный курсор
    poll-канала (`last_seen_updated`, offset). Это состояние САМОГО канала в штатной
    таблице `intake_state` (тот же механизм, что у `getUpdates`-offset longpoll'а), а не
    путь в очередь: курсор не обходит ни allowlist, ни approval, ни дедуп — дедуп интейка
    остаётся второй линией. Плагину незачем заводиться свой sqlite-файл рядом со стором.

    Методы — узкие, ровно те, что нужны каналу (найти свою задачу, прочитать журнал
    своей задачи, историю своего чата). `task_id` в `read_actions` не проверяется на
    «свою» задачу намеренно: плагин — доверенный код оператора (как адаптер), а не
    модель; граница риска здесь — «не писать», а не «не читать».

    `store` — ядровый стор (`Store`), принимаемый как `Any`: пакет не импортирует AGPL-код
    ядра, а вызывает методы структурно.
    """

    def __init__(self, store: Any) -> None:
        self._store = store

    def get_task(self, task_id: str) -> Task | None:
        return self._store.get(task_id)

    def list_tasks(self, state: Any = None) -> list[Task]:
        return self._store.list_tasks(state)

    def read_actions(self, task_id: str) -> list[Any]:
        return self._store.read_actions(task_id)

    def read_chat_messages(self, chat_id: str, limit: int = 50) -> list[Any]:
        return self._store.read_chat_messages(chat_id, limit=limit)

    def tasks_for_ref(self, ref: str, states: Sequence[Any] = ()) -> list[Task]:
        """Задачи по цели (цепочки). Только чтение."""
        if states:
            return self._store.tasks_for_ref(ref, states=tuple(states))
        return self._store.tasks_for_ref(ref)

    def intake_task_id(self, dedup_key: str) -> str | None:
        """Показать, какая задача уже заняла dedup-ключ (только чтение)."""
        return self._store.intake_task_id(dedup_key)

    # --- курсоры канала -----------------------------------------------------
    # Единственная запись, доступная плагину: состояние самого канала в штатной
    # таблице `intake_state` (offset/last_seen). Не очередь и не ActionLog.

    def remember_state(self, name: str, value: str) -> None:
        """Сохранить курсор poll-канала (переживает рестарт процесса)."""
        self._store.remember_state(name, str(value))

    def recall_state(self, name: str) -> str | None:
        """Значение курсора канала или None (курсор ещё не устанавливался)."""
        return self._store.recall_state(name)


@dataclass(frozen=True)
class ChannelLimits:
    """Бюджеты канала — приходят из конфига ядра, плагин их не назначает.

    Шлюз применяет их к задаче сам; плагину они даны только для планирования (напр.
    сколько событий забрать за один `poll`). Значения — те же поля, что у ядровых
    `Settings`, поэтому поведение плагинного канала совпадает с встроенным по умолчанию.
    """

    max_steps: int = 30
    max_cost_units: int = 200_000
    timeout_s: int = 900
    # Бюджеты хода разговора — применяются, когда сигнал помечен `turn=True`.
    conversation_max_steps: int = 6
    conversation_max_cost_units: int = 20_000
    conversation_timeout_s: int = 120
    # Сколько payload'ов за один `poll` (аналог `telegram_poll_*` у встроенного поллера).
    poll_batch: int = 10
    # Режим approval для задач канала: `"required"` (по умолчанию) или `"auto"`.
    # Задаёт КОНФИГ канала, а не плагин: плагин, выставивший `approval="auto"` в своей
    # задаче, получает значение из лимитов шлюза (шлюз перезаписывает `Policy`).
    approval_mode: str = "required"

    @staticmethod
    def from_settings(settings: Any) -> ChannelLimits:
        """Собрать лимиты из ядровых `Settings` (duck-typing: пакет не импортирует ядро)."""
        return ChannelLimits(
            max_steps=int(getattr(settings, "default_max_steps", 30)),
            max_cost_units=int(getattr(settings, "default_max_cost_units", 200_000)),
            timeout_s=int(getattr(settings, "default_timeout_s", 900)),
            conversation_max_steps=int(getattr(settings, "conversation_max_steps", 6)),
            conversation_max_cost_units=int(
                getattr(settings, "conversation_max_cost_units", 20_000)
            ),
            conversation_timeout_s=int(getattr(settings, "conversation_timeout_s", 120)),
        )


@dataclass(frozen=True)
class ProfileView:
    """Узкое представление профиля для плагина.

    Только то, что нужно каналу: имя, allowlist-refs (чтобы отклонить сигнал с чужой
    целью ещё до шлюза — быстрая отказка, не граница) и объявленные чаты канала.
    `repos` (с `cred`) наружу не отдаётся: имя env-переменной чужого токена плагину
    не нужен, а значение и подавно.

    `of(profile, …)` принимает ядровый `Profile` как `Any` (duck-typing): пакет читает
    только `name`/`allowlist_refs()`/`channels.get(...)`, не импортируя AGPL-класс.
    """

    name: str = ""
    allowlist_refs: frozenset[str] = frozenset()
    chat_ids: tuple[str, ...] = ()
    route: str = ""

    @staticmethod
    def of(profile: Any, channel_key: str = "") -> ProfileView:
        if profile is None:
            return ProfileView()
        route = profile.channels.get(channel_key) if channel_key else None
        chats = tuple(route.chat_ids) if route is not None else ()
        return ProfileView(
            name=profile.name,
            allowlist_refs=frozenset(profile.allowlist_refs()),
            chat_ids=chats,
            route=route.route if route is not None else "",
        )


@dataclass
class PluginContext:
    """Всё, что плагин имеет право видеть при исполнении.

    `store` — только `StoreReader` (запись недоступна). `secret_env` — ИМЯ env-переменной
    с секретом канала (конвенция `cred`/`secret_env`); значение читается лениво и нигде
    не печатается.
    """

    channel_id: str
    store: StoreReader
    limits: ChannelLimits = field(default_factory=ChannelLimits)
    profile: ProfileView = field(default_factory=ProfileView)
    secret_env: str = ""
    # Произвольная конфигурация канала из конфига (не-секретные параметры: base_url,
    # интервал опроса). Секреты сюда не кладутся — только `secret_env`.
    config: dict[str, Any] = field(default_factory=dict)
    # Источник эталонной учётки (для анти-петли: не принимать собственные реплики).
    # None — подтвердить учётку нельзя, канал обязан отнестись к этому fail-closed.
    identity: Any = None

    def secret(self, env: Any = None) -> str:
        """Значение секрета канала по ИМЕНИ переменной (`""` — не задан, fail-closed)."""
        if not self.secret_env:
            return ""
        source = os.environ if env is None else env
        return source.get(self.secret_env, "")

    def allows_chat(self, chat_id: str) -> bool:
        """Чат объявлен профилем в этом канале. Пустой набор — не ограничен."""
        if not self.profile.chat_ids:
            return True
        return str(chat_id).strip() in {c.strip() for c in self.profile.chat_ids}

    def target_allowed(self, ref: str) -> bool:
        """Цель ⊆ allowlist профиля (быстрая отказка; граница — `resolve_targets`)."""
        if not self.profile.allowlist_refs:
            return True
        return ref in self.profile.allowlist_refs


__all__ = [
    "ChannelLimits",
    "PluginContext",
    "ProfileView",
    "StoreReader",
]
