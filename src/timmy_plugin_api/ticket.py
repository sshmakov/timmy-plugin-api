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
`TicketBackend`, не линкуя AGPL-код, Protocol и DTO живут здесь.

ЕДИНЫЙ ИСТОЧНИК КОНТРАКТА (проектное решение по «DTO-дрейфу», тикет #2; roadmap
sshmakov/timmy#276/#300): DTO трекер-оси (`Ticket`/`TicketCapabilities`/`Note`/
`Principal`) — это pydantic-модели ЭТОГО пакета, а не копии ядра. Сейчас в AGPL-ядре
(`timmy/tools/ticket_backend.py`, `timmy/tools/vcs_api.py`, `timmy/tools/vcs_backend.py`)
живут эквивалентные dataclass-копии; на этапе #300 ядро будет РЕЭКСПОРТИРОВАТЬ модели
из пакета (`from timmy_plugin_api import Ticket, …`) вместо собственных определений.
Так определения классов живут ровно в одном месте — здесь — и дрейф полей между ядром
и out-of-process MIT-плагином становится структурно невозможен. Поля/типы/дефолты
моделей ниже 1-в-1 соответствуют нынешним ядровым dataclass, поэтому реэкспорт —
неполомающая замена; формы заморожены как wire-контракт (pydantic `model_dump`/
`model_validate`, `extra="ignore"` — см. `_TicketDto`).

Сигнатуры методов Protocol, имена/типы аргументов остаются **duck-type-совместимыми**
с `tracker`-тулом ядра: ядро резолвит бэкенд из реестра entry-point группы
`timmy.trackers` (`TrackerConfig`) и вызывает методы по этим сигнатурам. Пакет НЕ
импортирует `timmy.*` — это закреплено тестом `test_package_does_not_import_kernel`.

Discovery: плагин регистрирует реализацию `TicketBackend` в entry-point группе
`timmy.trackers` (параллельно `timmy.intake`/`timmy.chat` для каналов). Трекер
адресуется id канала (`channel_id`); зарегистрированный трекер не работает, пока
профиль не объявит этот канал в `Profile.channels` (маршрутизация — граница конфига).
"""

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

# Группа entry-points трекер-бэкендов (discovery). Отдельная от групп каналов
# (`timmy.intake`/`timmy.chat`): трекер — не канал, а бэкенд, адресуемый каналом.
# Совпадает с ядровым `timmy.channels.ticket_registry.TRACKER_GROUP`.
TRACKER_GROUP = "timmy.trackers"


class _TicketDto(BaseModel):
    """Общая база трекер-DTO: единый wire-контракт трекер-оси.

    Проектное решение по «DTO-дрейфу» (тикет #2, roadmap sshmakov/timmy#276/#300):
    трекер-DTO живут ЗДЕСЬ, в MIT-пакете, как ЕДИНЫЙ ИСТОЧНИК ИСТИНЫ, а AGPL-ядро на
    этапе #300 будет их РЕЭКСПОРТИРОВАТЬ (`from timmy_plugin_api import Ticket, …`)
    вместо собственных dataclass-копий. Это снимает дублирование: определения классов
    живут ровно в одном месте, оба потребителя (MIT-плагин и AGPL-ядро) линкуют пакет,
    а не копируют друг у друга — дрейф полей между ядром и плагином становится
    структурно невозможен.

    Почему pydantic `BaseModel`, а не `dataclass` (как в текущем ядре): DTO трекер-оси
    переходят через out-of-process границу (MCP-транспорт roadmap #276) — их нужно
    детерминированно сериализовать/десериализовать (`model_dump`/`model_validate`,
    `model_dump_json`/`model_validate_json`). pydantic даёт JSON-контракт «из коробки»
    (тот же механизм, что уже проверен на `Task` в `models.py`), тогда как dataclass
    требует отдельного ручного (де)сериализатора на каждой стороне. pydantic — внешняя
    MIT-библиотека, а не код ядра, поэтому AGPL-линковка не возникает.

    `model_config` замораживает форму как wire-контракт:
      * `extra="ignore"` — лишние/неизвестные поля на принимающей стороне молча
        отбрасываются, а не роняют валидацию: отправитель (более новая версия плагина
        или ядра) может добавить поле, и старый читатель не сломается → обратная
        совместимость через границы версий;
      * `frozen=True` — DTO неизменяемы (семантика прежних frozen dataclass в ядре;
        мутация поля поднимает `pydantic.ValidationError`);
      * все необязательные поля имеют ЯВНЫЕ дефолты (см. поля ниже), чтобы конструктор
        и JSON-контракт были самодокументируемыми.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")


class Principal(_TicketDto):
    """Идентичность владельца токена — для own-кросс-проверки в хосте.

    Структурная копия ядрового `timmy.tools.vcs_backend.Principal` (поля/типы 1-в-1);
    на этапе #300 ядро будет реэкспортировать ЭТУ модель.
    """

    id: str
    username: str


class Note(_TicketDto):
    """Комментарий/запись тикета.

    Структурная копия ядрового `timmy.tools.vcs_api.Note` (поля/типы 1-в-1). `id` —
    платформенный id заметки (`None`, если площадка его не отдаёт); `system=True` —
    системное событие (не реплика человека). `id` обязателен (как в ядре): площадка
    обязана явно передать id или `None`, а не опускать поле.
    """

    id: int | None
    body: str
    author: str
    system: bool


class Ticket(_TicketDto):
    """Нейтральный тикет трекера.

    Структурная копия ядрового `timmy.tools.ticket_backend.Ticket` (поля/типы/дефолты
    1-в-1); на этапе #300 ядро будет реэкспортировать ЭТУ модель.

    `id` — СТРОКА: «12» (GitLab/GitHub/Gitea) или «ABC-123» (Jira). Это единственный
    ломающий DTO момент относительно платформенного `Issue.iid: int` — конвертация на
    границе бэкенда. `state` — платформенная лексика как есть, хост не нормализует.
    `fields` — кастомные поля (severity/epic/…; capability `fields`). Необязательные
    поля имеют явные дефолты (пустые строки/коллекции).
    """

    id: str
    title: str
    body: str
    state: str
    labels: list[str]
    web_url: str
    author: str = ""
    assignees: list[str] = Field(default_factory=list)
    fields: dict[str, str] = Field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


class TicketCapabilities(_TicketDto):
    """Graceful degradation при различиях трекеров (аналог `VcsCapabilities`).

    Структурная копия ядрового `timmy.tools.ticket_backend.TicketCapabilities`
    (поля/типы/дефолты 1-в-1); на этапе #300 ядро будет реэкспортировать ЭТУ модель.
    Хост по этим флагам решает, заводить ли op в наборе и что отвечать модели, если
    площадка функцию не поддерживает. Дефолт = «gitlab умеет notes/create, но не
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
