# timmy-plugin-api

MIT-пакет **контрактов плагин-каналов** автономного агента
[Timmy](https://gitlab.shmakov.ru/sshmakov/timmy): единый источник истины Protocol'ов,
value-типов и pydantic-моделей на границе «плагин-канал ↔ ядро».

## Зачем отдельный пакет

Ядро Timmy лицензировано **AGPL-3.0**. Чтобы плагин-канал под лицензией **MIT** не
линковал AGPL-код, он импортирует контракты не из `timmy.*`, а из этого пакета. Ядро
(AGPL), в свою очередь, **реэкспортирует** те же имена из пакета вместо собственных
определений. Так определения классов живут ровно в одном месте — здесь — а оба
потребителя дают только импорты/алиасы:

| потребитель | как использует |
|---|---|
| плагины-каналы (`team/timmy-jira-intake`, …) | реализуют `IntakeSource`/`PluginChatChannel`, получают `PluginContext`/`StoreReader`, строят `Task`/`ParsedSignal`/`GateDecision`; реализуют `TicketBackend` для write-back в трекер |
| ядро `sshmakov/timmy` | `timmy.channels.protocol.*` и `timmy.channels.context.*` — реэкспорт из пакета (`PluginIntakeSource` = `IntakeSource`); `tracker`-тул резолвит `TicketBackend` из реестра `timmy.trackers` |

Совместимость — **структурная** (duck-typing + одинаковый JSON pydantic-моделей): шлюз
`IntakeGateway` читает поля сигнала/задачи и вызывает `task.model_dump_json()`, поэтому
MIT-модель проходит через реальный стор ядра без AGPL-линковки.

## Что внутри

* **протоколы**: `IntakeSource` (= ядровый `PluginIntakeSource`), `PollingIntakeSource`,
  `PushingIntakeSource`, `ServingIntakeSource`, `PluginChatChannel`;
* **контракты сигнала**: `GateDecision`, `ParsedSignal`, `IntakeCapabilities`,
  `ClarifyLink`, `PluginTool`;
* **контекст плагина** (конкретные реализации, которые инстанцирует ядро): `PluginContext`,
  `StoreReader`, `ChannelLimits`, `ProfileView`;
* **хелперы `serve`**: `serve_takes_context`, `call_channel_serve` (обратная совместимость
  сигнатуры `serve(self, stop)` → `serve(self, stop, ctx)`);
* **модели задачи**: `Task`, `Source`, `SourceKind`, `Requester`, `Target`, `Intent`,
  `State`, `Policy`, `TaskAttachment`;
* **контракты трекер-оси** (write-back в трекер): `TicketBackend` + нейтральные
  pydantic-DTO `Ticket`, `TicketCapabilities`, `Note`, `Principal` — ЕДИНЫЙ ИСТОЧНИК
  контракта (см. ниже); поля/типы/дефолты 1-в-1 с нынешними ядровыми dataclass, на
  этапе #300 ядро будет их реэкспортировать из пакета;
* **группы entry-points**: `ENTRY_POINT_GROUP` (`timmy.channels`), `INTAKE_GROUP`
  (`timmy.intake`), `CHAT_GROUP` (`timmy.chat`), `TRACKER_GROUP` (`timmy.trackers`).

## Трекер-ось: write-back в трекер (`TicketBackend`)

`TicketBackend` — capability-интерфейс к внешней тикет-системе (issue/тикет-трекер). Он
позволяет плагину реализовать **write-back в трекер** (создание/обновление тикета,
комментарии) без импорта AGPL-кода ядра. В ядре по этому же контракту работает
`tracker`-тул: он резолвит бэкенд из реестра entry-point группы `timmy.trackers`
(`TrackerConfig`) и вызывает методы по сигнатурам пакета — поэтому реализация плагина
обязана быть **duck-type-совместимой** (сигнатуры, имена/типы аргументов и поля DTO).

### DTO трекер-оси = единый источник контракта (тикет #2, roadmap #276/#300)

`Ticket` / `TicketCapabilities` / `Note` / `Principal` — это **pydantic-модели этого
пакета**, а не копии ядра. Проектное решение по открытому вопросу «DTO-дрейф»: пакет —
единый источник истины контракта трекер-оси, а AGPL-ядро на этапе #300 будет
**реэкспортировать** эти модели из пакета (`from timmy_plugin_api import Ticket, …`)
вместо собственных dataclass-копий. Это снимает дублирование: определения классов живут
ровно в одном месте, оба потребителя (MIT-плагин и AGPL-ядро) линкуют пакет, и дрейф
полей между ядром и out-of-process плагином становится структурно невозможен.

Почему pydantic `BaseModel`, а не `dataclass` (как в текущем ядре): DTO переходят через
out-of-process границу (MCP-транспорт roadmap #276) и должны детерминированно
(де)сериализоваться (`model_dump`/`model_validate`, `model_dump_json`/
`model_validate_json`) — pydantic даёт JSON-контракт «из коробки» (тот же механизм, что
уже проверен на `Task`). Поля/типы/дефолты моделей 1-в-1 соответствуют нынешним ядровым
dataclass, поэтому реэкспорт — неполомающая замена.

Формы заморожены как **wire-контракт** (`model_config = ConfigDict(frozen=True,
extra="ignore")`): `frozen=True` — DTO неизменяемы (как прежние frozen dataclass в ядре);
`extra="ignore"` — лишние/неизвестные поля на принимающей стороне молча отбрасываются, а
не роняют валидацию, поэтому более новый отправитель может добавить поле и старый читатель
не сломается (обратная совместимость через границы версий). Все опциональные поля имеют
явные дефолты. Покрыто round-trip тестами (`test_ticket_json_round_trip`,
`test_ticket_dto_extra_fields_are_ignored`, `test_ticket_dto_are_frozen`).

Состав контракта (обязательны атрибут `channel_id` и ВСЕ 8 методов; опциональность
возможностей выражается флагами `capabilities()`, а не отсутствием методов):

```python
class TicketBackend(Protocol):
    channel_id: str
    def capabilities(self) -> TicketCapabilities: ...
    def whoami(self) -> Principal: ...
    def get_ticket(self, tid: str) -> Ticket: ...
    def list_tickets(self, *, refs: list[str] | None = None, state: str = "",
                     limit: int = 50) -> list[Ticket]: ...
    def list_ticket_notes(self, tid: str, *, limit: int = 100) -> list[Note]: ...
    def create_ticket(self, *, title: str, body: str = "",
                      labels: list[str] | None = None) -> Ticket: ...
    def update_ticket(self, tid: str, *, title: str | None = None,
                      body: str | None = None,
                      labels: list[str] | None = None) -> Ticket: ...
    def comment_ticket(self, tid: str, body: str) -> Note: ...
```

В интерфейсе **нет** глаголов `transition`/`close`/`assign`/`state_event` намеренно:
смену состояния трекера модели не отдаём (страхует security-тест ядра
`test_ticket_backend.py`, зеркало — `test_ticket_backend_exposes_no_state_changers` в
тестах пакета). Все security-гейты (own-ticket по источнику задачи,
`comment_foreign_issues`, approval-gate, `ActionLog`, дедуп) держит оркестратор/шлюз
ядра, **не** бэкенд.

### Как плагин регистрирует реализацию

1. Реализовать `TicketBackend` (структурно — наследоваться не обязательно) и фабрику
   `(secret, config) -> TicketBackend` (zero-arg фабрика тоже принимается — плагин сам
   читает env).
2. Зарегистрировать её в entry-point группе `timmy.trackers` в `pyproject.toml` плагина.
   Id entry-point = `channel_id` канала, который обслуживает трекер:

```toml
[project.entry-points."timmy.trackers"]
jira = "my_jira_plugin.tracker:build_backend"
```

3. Ядро поднимает боевой реестр трекеров (`runtime_ticket_backend_registry`):
   `builtin → конфиг (Settings.trackers) → discovery timmy.trackers`. Приоритет:
   `builtin (0) → entry-point (1) → import-string (2)` — встроенный gitlab-трекер
   вытеснить плагином нельзя. Зарегистрированный трекер **не работает**, пока профиль не
   объявит его канал в `Profile.channels` (маршрутизация — граница конфига). Секрет —
   ИМЯ env-переменной (`secret_env`), значение не хранится и не печатается.

## Установка

Пакет **не публикуется в PyPI**. Потребители подключают его по git-URL:

```bash
pip install "git+https://gitlab.shmakov.ru/team/timmy-plugin-api.git@<rev>"
```

В `pyproject.toml` потребителя (для uv — с `[tool.uv.sources]`):

```toml
dependencies = ["timmy-plugin-api @ git+https://gitlab.shmakov.ru/team/timmy-plugin-api.git@<rev>"]
```

## Разработка

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check src/ && ruff format --check src/
```

Единственная runtime-зависимость — `pydantic>=2.12` (MIT). Пакет не импортирует `timmy.*`;
это закреплено тестом `test_package_does_not_import_kernel`.

## Лицензия

MIT (см. `LICENSE`).
