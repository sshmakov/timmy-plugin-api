"""MIT-контракты трекер-оси Timmy: `TicketBackend` + нейтральные DTO (без импорта ядра).

`TicketBackend` — capability-интерфейс к внешней тикет-системе (issue/тикет-трекер),
по которому плагин реализует **write-back в трекер** (создание/обновление тикета,
комментарии) без импорта AGPL-кода ядра. Симметричен `VcsBackend`, но **главная
асимметрия — адресация**: VCS-бэкенд выбирается на ЦЕЛЬ (`Task.targets`), трекер — на
КАНАЛ, породивший задачу (`Task.source.channel`); реестры и гейты раздельные.

ВСЕ security-гейты (own-ticket по источнику задачи, `comment_foreign_issues`, запрет
смены состояния, approval-gate, `ActionLog`, дедуп) держит оркестратор/шлюз ядра, НЕ
бэкенд. Бэкенд поставляет транспорт + нейтральные DTO и честно объявляет, что площадка
умеет (`capabilities`).

В интерфейсе НЕТ глаголов `transition`/`close`/`assign`/`state_event` намеренно: смену
состояния трекера модели не отдаём (ровная симметрия «no merge»; страхует security-тест
ядра `test_ticket_backend.py`). `ask_clarification` — НЕ метод бэкенда: хост синтезирует
его из `comment_ticket` + state-machine, а ре-интейк ответа и `clarification_linker`
живут на канале.

Зачем это в MIT-пакете: ядро Timmy — AGPL-3.0. Чтобы плагин (MIT) реализовал
`TicketBackend`, не линкуя AGPL-код, Protocol и DTO живут здесь. Сигнатуры методов,
имена/типы аргументов и поля DTO скопированы 1-в-1 из ядра
(`timmy/tools/ticket_backend.py`, `timmy/tools/vcs_api.py`, `timmy/tools/vcs_backend.py`),
чтобы реализация плагина была **duck-type-совместима** с `tracker`-тулом ядра: ядро
резолвит бэкенд из реестра entry-point группы `timmy.trackers` (`TrackerConfig`) и
вызывает методы по этим сигнатурам. Пакет НЕ импортирует `timmy.*` — это закреплено
тестом `test_package_does_not_import_kernel`.

Discovery: плагин регистрирует реализацию `TicketBackend` в entry-point группе
`timmy.trackers` (параллельно `timmy.intake`/`timmy.chat` для каналов). Трекер
адресуется id канала (`channel_id`); зарегистрированный трекер не работает, пока
профиль не объявит этот канал в `Profile.channels` (маршрутизация — граница конфига).
"""

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

# Группа entry-points трекер-бэкендов (discovery). Отдельная от групп каналов
# (`timmy.intake`/`timmy.chat`): трекер — не канал, а бэкенд, адресуемый каналом.
# Совпадает с ядровым `timmy.channels.ticket_registry.TRACKER_GROUP`.
TRACKER_GROUP = "timmy.trackers"


@dataclass(frozen=True)
class Principal:
    """Идентичность владельца токена — для own-кросс-проверки в хосте.

    Копия ядрового `timmy.tools.vcs_backend.Principal` (поля/типы 1-в-1).
    """

    id: str
    username: str


@dataclass(frozen=True)
class Note:
    """Комментарий/запись тикета.

    Копия ядрового `timmy.tools.vcs_api.Note` (поля/типы 1-в-1). `id` — платформенный id
    заметки (`None`, если площадка его не отдаёт); `system=True` — системное событие
    (не реплика человека).
    """

    id: int | None
    body: str
    author: str
    system: bool


@dataclass(frozen=True)
class Ticket:
    """Нейтральный тикет трекера.

    Копия ядрового `timmy.tools.ticket_backend.Ticket` (поля/типы 1-в-1).

    `id` — СТРОКА: «12» (GitLab/GitHub/Gitea) или «ABC-123» (Jira). Это единственный
    ломающий DTO момент относительно платформенного `Issue.iid: int` — конвертация на
    границе бэкенда. `state` — платформенная лексика как есть, хост не нормализует.
    `fields` — кастомные поля (severity/epic/…; capability `fields`).
    """

    id: str
    title: str
    body: str
    state: str
    labels: list[str]
    web_url: str
    author: str = ""
    assignees: list[str] = field(default_factory=list)
    fields: dict[str, str] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class TicketCapabilities:
    """Graceful degradation при различиях трекеров (аналог `VcsCapabilities`).

    Копия ядрового `timmy.tools.ticket_backend.TicketCapabilities` (поля/типы/дефолты
    1-в-1). Хост по этим флагам решает, заводить ли op в наборе и что отвечать модели,
    если площадка функцию не поддерживает. Дефолт = «gitlab умеет notes/create, но не
    кастомных полей/связей/вложений через трекер-тул».
    """

    fields: bool = False  # кастомные поля (severity/epic/…)
    links: bool = False  # связи ticket↔ticket
    attachments: bool = False  # вложения тикета (у gitlab они на VCS-оси, не здесь)
    create: bool = True
    notes: bool = True


@runtime_checkable
class TicketBackend(Protocol):
    """Capability-интерфейс к внешней тикет-системе. Границы резолвит хост, не бэкенд.

    Копия ядрового `timmy.tools.ticket_backend.TicketBackend` — сигнатуры, имена и типы
    аргументов 1-в-1, чтобы реализация плагина была duck-type-совместима с `tracker`-тулом
    ядра. Обязательны атрибут `channel_id` и ВСЕ 8 методов; опциональность возможностей
    выражается флагами `capabilities()`, а не отсутствием методов.

    `channel_id` — канал-источник, породивший трекер (НЕ цель). Глаголов `transition`/
    `close`/`assign`/`state_event` в интерфейсе НЕТ намеренно (#192/#193; страхует
    security-тест ядра).
    """

    channel_id: str

    def capabilities(self) -> TicketCapabilities:
        """Что умеет площадка (create/notes/fields/links/attachments)."""
        ...

    def whoami(self) -> Principal:
        """Идентичность владельца токена (для own-кросс-проверки в хосте)."""
        ...

    def get_ticket(self, tid: str) -> Ticket:
        """Прочитать один тикет по строковому id."""
        ...

    def list_tickets(
        self,
        *,
        refs: list[str] | None = None,
        state: str = "",
        limit: int = 50,
    ) -> list[Ticket]:
        """Список тикетов. `refs` (области-проекты) валидирует ХОСТ (⊆ allowlist)."""
        ...

    def list_ticket_notes(self, tid: str, *, limit: int = 100) -> list[Note]:
        """Заметки/комментарии тикета."""
        ...

    def create_ticket(
        self, *, title: str, body: str = "", labels: list[str] | None = None
    ) -> Ticket:
        """Создать тикет (capability `create`)."""
        ...

    def update_ticket(
        self,
        tid: str,
        *,
        title: str | None = None,
        body: str | None = None,
        labels: list[str] | None = None,
    ) -> Ticket:
        """Обновить тикет (title/body/labels). БЕЗ смены состояния — `state_event` нет."""
        ...

    def comment_ticket(self, tid: str, body: str) -> Note:
        """Оставить комментарий на тикете (capability `notes`)."""
        ...


__all__ = [
    "TRACKER_GROUP",
    "Note",
    "Principal",
    "Ticket",
    "TicketBackend",
    "TicketCapabilities",
]
