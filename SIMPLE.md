# LoomHarness

[English](README.md) · **Русский** · Версия **1.6.0**

LoomHarness помогает ИИ-агентам экономить токены в задачах любого типа, от разработки и исследований до работы с документами и данными. Он локально отбирает нужные фрагменты файлов, журналов и таблиц. Полный исходник остаётся доступным. LoomHarness также помогает повторно использовать результаты проверок и распределять работу между агентами. В крупных задачах координатор ведёт проект как продакт-менеджер и повторно использует агентов по ролям.

## Экономия токенов и денег

На двух тестовых задачах в Codex сравнили чтение целых файлов с выборкой нужных данных. Все ответы прошли одинаковые проверки.

| Модель | Всего токенов, без → с LoomHarness | Оценка стоимости API, без → с LoomHarness |
|---|---:|---:|
| GPT-6.2 Sol | 75 214 → 35 300 (**−53%**) | $0,0974 → $0,0173 (**−82%**) |
| GPT-6.2 Astra | 75 091 → 35 176 (**−53%**) | $0,3896 → $0,0501 (**−87%**) |

Стоимость рассчитана по тарифу OpenAI API Standard с учётом кеша. Миллион некешированных входных и миллион выходных токенов стоят соответственно $2 и $10 на Sol, $8 и $40 на Astra. [Подробные замеры и тарифы](docs/benchmarks.md#whole-task-token-usage-in-codex)

## Установка через ИИ-агента

Скопируйте этот промпт в чат агента с доступом к терминалу.

```text
Install and configure LoomHarness for this project. Detect my OS and the CLI I'm using.
Download the main branch from https://github.com/rubcov666/loomharness. If you cannot access the repository, ask me for its ZIP.
Follow integrations/README.md and use Python 3.11 or later. Choose the documented setup for this client.
To update or repair a native installation, run install.py from the fresh download, even if the installed harness.py is missing. Preserve existing project data and other hooks.
For native hooks, pass my actual project directory with --project. Show the setup question as a selectable chat dialog when available. After I approve, run enableArgv in the reported cwd and start using LoomHarness in this chat. If Codex still requires trust, show the listed handlers and where to confirm them.
For a CLI without a native adapter, connect loomharness/scripts/mcp_server.py through stdio MCP if supported. Otherwise, use the Python tools directly from the shell.
Verify the setup for this project and report what works. If a trust prompt or activation requires my input, show me that exact step.
```

### Поддерживаемые CLI

Codex CLI · Claude Code · Gemini CLI · OpenCode · Antigravity CLI (экспериментально) · DeepSeek Harness (MCP)

## Инструменты

| Инструмент | Для чего нужен |
|---|---|
| `view.py` | Находит нужные строки и читает выбранные поля. |
| `context.py run` | Сохраняет полный вывод команды и показывает основные ошибки. |
| `context.py start` · `wait` · `batch` | Отслеживает фоновые команды и возвращает краткий результат каждой проверки. |
| `context.py resources` | Даёт быстрый общий замер CPU, памяти и диска и помогает отложить тяжёлую работу при перегрузке. |
| `context.py map` | Находит подходящие файлы и строки исходников. |
| `records.py` · `metrics.py` | Фильтрует записи, считает итоги и срабатывания. |
| `context.py reuse` · `context.py build-check` | Проверяет, подходят ли результаты предыдущих проверок. |
| `context.py promotion-check` | Сверяет изменения со стенда, версию сборки и проверку работающего прода. |
| `history.py budget` · `checkpoint` | Помогает выбрать момент для сжатия истории и сохраняет краткую сводку этапа. |
| `team.py` · `team.py usage` | Ведёт задачи, ответственных, ревью и расход токенов. |
| `harness.py doctor` · `context.py audit` | Проверяет подключение хуков и находит повторы в инструкциях. |

[Справочник команд](loomharness/references/commands.md) · [Настройка команды](loomharness/references/adaptive-team.md#first-team-model-choice) · [Лицензия MIT](LICENSE)
