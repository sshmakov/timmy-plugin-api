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
| плагины-каналы (`team/timmy-jira-intake`, …) | реализуют `IntakeSource`/`PluginChatChannel`, получают `PluginContext`/`StoreReader`, строят `Task`/`ParsedSignal`/`GateDecision` |
| ядро `sshmakov/timmy` | `timmy.channels.protocol.*` и `timmy.channels.context.*` — реэкспорт из пакета (`PluginIntakeSource` = `IntakeSource`) |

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
* **группы entry-points**: `ENTRY_POINT_GROUP` (`timmy.channels`), `INTAKE_GROUP`
  (`timmy.intake`), `CHAT_GROUP` (`timmy.chat`).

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
