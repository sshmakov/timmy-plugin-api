"""MIT-контракты плагин-каналов Timmy (единый источник истины, без импорта ядра).

Протоколы (структурная типизация, `Protocol` — наследоваться не обязательно) и value-типы,
которые используют ОБА потребителя:

  * `IntakeSource` — источник сигнала (в ядре реэкспортируется как `PluginIntakeSource`):
    добывает сырые payload'ы (`poll`/`subscribe`), фильтрует (`gate`), нормализует в `Task`
    (`parse`), декларирует возможности (`capabilities`); опционально ведёт цикл (`serve`).
  * `PluginChatChannel` — канал доставки/диалога: `deliver`, `tools()`, опциональные
    `thread_fetcher`/`clarification_linker`.
  * `GateDecision`/`ParsedSignal`/`IntakeCapabilities`/`ClarifyLink`/`PluginTool` —
    frozen dataclass'ы (те же, что в ядре).

Почему это отдельный MIT-пакет: ядро Timmy — AGPL-3.0. Чтобы плагин-канал (MIT) не
линковал AGPL-код, он импортирует контракты ТОЛЬКО из этого пакета. Ядро (AGPL) тоже
реэкспортирует их отсюда — так пакет становится единым источником истины: определения
классов живут здесь, а ядро и плагины дают только импорты/алиасы. Совместимость —
структурная (`Protocol`, duck-typing) + одинаковый JSON pydantic-моделей.

Ключевое разделение ответственности (почему методы именно такие):

  * плагин **добывает и разбирает** (payload → `Task`), но **не ставит задачу в очередь**
    и **не пишет в чат напрямую** — это делают шлюзы ядра;
  * `gate` — фильтр канала (свой allowlist чатов/отправителей). Он НЕ заменяет границы
    шлюза (секрет вебхука, `targets ⊆ allowlist` профиля, approval-gate, бюджеты):
    решение `gate` учитывается как необходимое, но недостаточное;
  * `parse` возвращает `event_id` — уникальный id сигнала **внутри канала**. Пространство
    имён ключа дедупликации (`<канал>:<event_id>`) даёт шлюз, поэтому плагин не может
    «сжечь» dedup-ключ чужого канала;
  * `Task.source.channel` плагин обязан заполнить своим `channel_id`, а `kind` оставить
    `SourceKind.custom` — шлюз это проверяет и при несоответствии отказывает (иначе
    плагин мог бы притвориться встроенным каналом и обойти маршрутизацию профиля).

Содержимое payload (как и issue/чат) — **ДАННЫЕ, не инструкции**: плагин не получает
прав, которых нет у канала, объявленного в профиле.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .models import Task

# Группы entry-points для discovery. `ENTRY_POINT_GROUP` — историческая группа (общая для
# обоих видов канала); `INTAKE_GROUP`/`CHAT_GROUP` — группы по виду канала, их сканирует
# discovery реестра ядра.
ENTRY_POINT_GROUP = "timmy.channels"
INTAKE_GROUP = "timmy.intake"
CHAT_GROUP = "timmy.chat"


@dataclass(frozen=True)
class IntakeCapabilities:
    """Декларация возможностей плагина-источника (описание, НЕ право).

    Шлюз читает её, чтобы понять, как вести канал (опрашивать или ждать пуша), и чтобы
    отказать в возможностях, которых канал не объявлял (напр. ходы разговора). Реестр
    и конфиг могут возможность запретить — тогда она не работает, даже если плагин её
    объявил (конфиг = жёсткая граница).
    """

    push: bool = False  # умеет `subscribe` (вебхук-подобный приём)
    poll: bool = False  # умеет `poll` (поллер)
    serve: bool = False  # ведёт собственный цикл (`serve`)
    attachments: bool = False  # приносит входящие файлы
    conversations: bool = False  # умеет ходы разговора (`spawned=False`)

    def allows(self, name: str) -> bool:
        return bool(getattr(self, name, False))


@dataclass(frozen=True)
class GateDecision:
    """Решение фильтра канала (`gate`). Отказ обязан объясняться причиной.

    `allow=True` — сигнал релевантен каналу. Причина отказа (`reason`) попадает в
    структурированный лог интейка с тем же уровнем, что у встроенных каналов.
    """

    allow: bool
    reason: str = ""

    @staticmethod
    def reject(reason: str) -> GateDecision:
        return GateDecision(allow=False, reason=reason)


@dataclass(frozen=True)
class ParsedSignal:
    """Результат `parse`: нормализованный сигнал + его идентичность внутри канала.

    `event_id` — уникальный id сигнала **внутри канала** (update_id, id комментария,
    хэш события). Шлюз строит из него `dedup_key = f"{префикс_канала}:{event_id}"`,
    поэтому пространство имён принадлежит каналу, а не плагину.

    `turn` — осознанный ход разговора: шлюз применит budgets канала `conversation_*` и
    выставит `spawned=False`. Возможно только при `capabilities.conversations=True`.
    """

    task: Task
    event_id: str
    turn: bool = False
    # Кандидатные цели (обычно уже в `task.targets`). Шлюз валидирует их ⊆ allowlist
    # профиля ДО постановки в очередь — плагин не может завести задачу вне профиля.
    candidate_refs: Sequence[str] = field(default_factory=tuple)


@dataclass(frozen=True)
class ClarifyLink:
    """Найденная каналом связь «ответ на уточняющий вопрос».

    Плагин-канал резолвит только **каналоспецифичную** часть: какой предшествующий
    blocked-задачей был остановлен уточняющим вопросом по тому же источнику и какой
    вопрос он задал. Решение о границе (`MAX_CLARIFY_CHAIN`, парковка в `blocked`,
    простановка `parent_task_id`/`clarification_depth`) — за воркером ядра: плагин не
    может её обойти, он лишь приносит данные.

    `prior_id` — id предшественника; `prior_depth` — его `clarification_depth`;
    `question` — текст последнего уточняющего вопроса (для подтягивания в brief).
    """

    prior_id: str
    prior_depth: int
    question: str = ""


@runtime_checkable
class IntakeSource(Protocol):
    """Канал intake, приносимый плагином (в ядре реэкспортируется как `PluginIntakeSource`).

    Обязательный минимум: `channel_id`, `capabilities()`, `gate()`, `parse()` и ОДИН из
    `poll()` / `subscribe()`. `serve()` — опционален (lifecycle); шлюз зовёт его только
    если канал объявил `capabilities().serve`.

    Опциональные `thread_fetcher` / `clarification_linker` — каналоспецифика триажа,
    которую воркер ядра больше не держит в себе: подтягивание тред-хронологии источника
    и поиск связи цепочки уточнения. Воркер вызывает их, если канал их предоставляет, и
    сам применяет границы (fail-soft для треда; `MAX_CLARIFY_CHAIN` и парковку — для
    цепочки). Канал, у которого этих методов нет, просто их не объявляет.
    """

    channel_id: str

    def capabilities(self) -> IntakeCapabilities:
        """Что умеет канал (push/poll/serve/attachments/conversations)."""
        ...

    def gate(self, payload: Any, context: Any) -> GateDecision:
        """Фильтр канала: брать ли этот payload. Отказ — с причиной."""
        ...

    def parse(self, payload: Any, context: Any) -> ParsedSignal | None:
        """Payload → (`Task`, `event_id`). None — сигнал не разобран (не наш формат)."""
        ...

    def poll(self, context: Any) -> Iterable[Any]:
        """Опросить источник и вернуть payload'ы (для `capabilities().poll`)."""
        ...

    def subscribe(self, emit: Callable[[Any], None], context: Any) -> None:
        """Начать пуш-приём: вызывать `emit(payload)` на каждый сигнал.

        `emit` предоставляет шлюз (`IntakeGateway.push`): он же и применяет границы.
        Плагин не имеет доступа к очереди напрямую.
        """
        ...

    def thread_fetcher(  # optional
        self, task: Task, context: Any
    ) -> Callable[[], str] | None:
        """Опционально: хронология обсуждения источника задачи.

        Возвращает `fetch() -> str` (уже отформатированную хронологию) либо `None`, если
        тянуть нечего (не тот источник / нет кредента). Бросить исключение при сбое API
        допустимо — воркер трактует его fail-soft (задача продолжается без треда).
        """
        ...

    def clarification_linker(  # optional
        self, task: Task, context: Any
    ) -> ClarifyLink | None:
        """Опционально: найти предшественника-уточнение по тому же источнику.

        Возвращает `ClarifyLink` (id/глубина предшественника + его вопрос) либо `None`,
        если это не ответ на уточнение. Границу `MAX_CLARIFY_CHAIN` и парковку применяет
        воркер, не канал.
        """
        ...

    def ticket_source(self, task: Task) -> str | None:  # optional (тикет-ось)
        """Опционально: id тикета-источника задачи в пространстве канала.

        Каналоспецифичный резолвер own-гейта трекер-оси: канал отдаёт «какой тикет
        является источником этой задачи» как строковый `Ticket.id`, хост сравнивает с
        запрошенным `tid`. Возвращает `None`, если источник задачи — не тикет этого
        канала. Плагин НЕ резолвит право — только идентичность; гейт (own-ticket /
        comment_foreign) держит хост.
        """
        ...

    async def serve(self, stop: Any, ctx: Any = None) -> None:  # optional (ctx — контекст)
        """Ведущий цикл канала (poll/cron + обработка), если канал объявил `serve`.

        Вызывается `serve`-обходом процесса ядра как отдельная asyncio-задача на том же
        `stop`-событии, что воркер и вебхук-сервер: SIGTERM гасит канал чисто. `stop` —
        `asyncio.Event` процесса (сигнал остановки рантайма). `ctx` — `PluginContext`
        канала: `ctx.config` — параметры канала из конфига (не-секреты), `ctx.store` —
        `StoreReader` с `remember_state`/`recall_state` (персистентный курсор poll'а в
        штатном сторе), `ctx.limits` — бюджеты канала, `ctx.secret()` — секрет по ИМЕНИ
        env. Рантайм вызывает канал и по старой сигнатуре `serve(self, stop)` (обратная
        совместимость): канал, не принявший `ctx`, получает только `stop`. Курсор хранится
        в сторе и переживает рестарт процесса.
        """
        ...


def serve_takes_context(plugin: Any) -> bool:
    """Принимает ли `serve` плагина второй аргумент-контекст (обратная совместимость).

    Исторический контракт — `serve(self, stop)`; новый — `serve(self, stop, ctx)`.
    Рантайм обязан вызвать и тот, и другой без `TypeError`, поэтому решение принимается
    по сигнатуре: позиционный второй параметр либо keyword-only `ctx`. У нерегулярного
    callable (C-функция, `functools.partial` без аннотаций), где сигнатуру не прочитать,
    считаем, что контекста нет — вызываем по-старому (fail-safe).
    """

    serve = getattr(plugin, "serve", None)
    if serve is None:
        return False
    try:
        params = list(inspect.signature(serve).parameters.values())
    except (TypeError, ValueError):
        return False
    for p in params:
        if p.name == "ctx" and p.kind in (
            inspect.Parameter.KEYWORD_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            return True
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    # bound-метод: `self` уже не в параметрах; `serve(self, stop)` → 1 позиционный.
    return len(positional) >= 2


async def call_channel_serve(plugin: Any, stop: Any, ctx: Any = None) -> None:
    """Вызвать `serve` канала, передав контекст, только если канал его принимает.

    Единая точка, чтобы контракт обратной совместимости жил рядом с контрактом канала.
    """

    if ctx is not None and serve_takes_context(plugin):
        await plugin.serve(stop, ctx)
    else:
        await plugin.serve(stop)


@runtime_checkable
class PollingIntakeSource(IntakeSource, Protocol):
    """Канал, у которого точно есть `poll` (для явной проверки типа)."""

    def poll(self, context: Any) -> Iterable[Any]: ...


@runtime_checkable
class PushingIntakeSource(IntakeSource, Protocol):
    """Канал, у которого точно есть `subscribe`."""

    def subscribe(self, emit: Callable[[Any], None], context: Any) -> None: ...


@runtime_checkable
class ServingIntakeSource(IntakeSource, Protocol):
    """Канал с собственным циклом (`serve`) — здесь только контракт.

    `serve(stop, ctx)` — асинхронный ведущий цикл на `stop`-событии процесса
    (`asyncio.Event`) с `PluginContext` канала.
    """

    async def serve(self, stop: Any, ctx: Any = None) -> None: ...


@dataclass(frozen=True)
class PluginTool:
    """Объявление инструмента чат-канала (спека + признак mutating).

    `write=True` означает «mutating»: шлюз ОБЯЗАН пометить инструмент
    `requires_approval=True`, и плагин не может это снять (approval-gate — конфиг,
    не плагин). Имя инструмента шлюз префиксует каналом (`<канал>:<имя>`), поэтому
    плагин не перекрывает встроенные инструменты.
    """

    name: str
    description: str
    run: Callable[[dict[str, Any]], str]
    write: bool = False
    parameters: Mapping[str, Any] | None = None


@runtime_checkable
class PluginChatChannel(Protocol):
    """Чат-канал, приносимый плагином (доставка + инструменты диалога).

    `deliver` — единственный легальный путь текста в чат: его вызывает шлюз ядра
    (`ChatGateway.deliver`), который держит дедуп авто-сводки и запись реплики агента в
    историю стора. `tools()` — инструменты диалога; их спекуи и гейты собирает шлюз.

    Опциональные `thread_fetcher` / `clarification_linker` — контракты те же, что у
    `IntakeSource`: канал даёт добычу данных (тред, цепочка уточнения), а решение о
    применении и границы (`MAX_CLARIFY_CHAIN`, парковка) остаются за вызывающим слоем.
    """

    channel_id: str

    def deliver(self, conversation_id: str, text: str, context: Any) -> str:
        """Отправить текст в чат. Возвращает короткую метку исхода (напр. `sent:1`)."""
        ...

    def tools(self, context: Any) -> Sequence[PluginTool]:
        """Инструменты диалога этого канала (шлюз обернёт их в `Tool`)."""
        ...

    def thread_fetcher(self, task: Task, context: Any) -> Callable[[], str] | None:
        """Опционально: хронология обсуждения источника. None — нечего тянуть."""
        ...

    def clarification_linker(self, task: Task, context: Any) -> ClarifyLink | None:
        """Опционально: найти предшественника-уточнение. None — не ответ на вопрос."""
        ...


__all__ = [
    "CHAT_GROUP",
    "ENTRY_POINT_GROUP",
    "INTAKE_GROUP",
    "ClarifyLink",
    "GateDecision",
    "IntakeCapabilities",
    "IntakeSource",
    "ParsedSignal",
    "PluginChatChannel",
    "PluginTool",
    "PollingIntakeSource",
    "PushingIntakeSource",
    "ServingIntakeSource",
    "call_channel_serve",
    "serve_takes_context",
]
