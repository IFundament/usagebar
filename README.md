# VibeBar

Виджет для Touch Bar (через [MTMR](https://github.com/Toxblh/MTMR)), который показывает
остаток лимитов **OpenCode Go** и **Codex** и то, работают ли агенты прямо сейчас.

```
OC 5h 88% 7d 55% 30d 58% · CX 5h 93% 7d 59%
```

- `OC` — сколько **осталось** по каждой квоте OpenCode: 5 часов, неделя, месяц
- `CX` — сколько **осталось** по каждой квоте Codex: 5 часов и неделя
- `⚡N` — столько агентов (`codex`, `opencode`) запущено (только в общем режиме)
- `⛔` — какая-то квота выбрана до 0%

Коллектор — один файл на чистом Python (stdlib), без зависимостей. Работает и на
Windows (разработка), и на macOS (запуск из MTMR).

## Быстрый старт на Windows

```powershell
cd C:\Users\funda\Downloads\vibebar

# посмотреть, как выглядит строка, без ключей и логов
python collector\vibebar.py --demo --mtmr

# полный статус в JSON
python collector\vibebar.py --demo --json

# тесты
python tests\test_vibebar.py
```

Реальные данные:

```powershell
$env:OPENCODE_API_KEY = "ваш ключ Go"
python collector\vibebar.py --mtmr
python collector\vibebar.py --json
```

Ключ берётся из переменной окружения `OPENCODE_API_KEY` или из
`~/.vibebar/config.json` (поле `opencode.api_key`, но лучше не хранить его в файле).

## Режимы

| Флаг | Что делает |
|---|---|
| `--mtmr` | одна строка: `OC ... · CX ...` |
| `--mtmr oc` | только блок OpenCode (для отдельного виджета) |
| `--mtmr cx` | только блок Codex |
| `--json` | полный статус документом |
| `--write [PATH]` | записать статус в файл (по умолчанию `~/.vibebar/status.json`) |
| `--demo` | фейковые данные, без сети и логов |
| `--watch 5` | повторять каждые 5 секунд (удобно на Windows) |
| `--config PATH` | свой конфиг |

## Откуда берутся данные

| Источник | Что даёт | Надёжность |
|---|---|---|
| `GET https://opencode.ai/inference/go/v1/usage` | проценты 5 ч / неделя / месяц | документированный API |
| `~/.codex/sessions/**/rollout-*.jsonl` | `rate_limits.primary/secondary`, токены | неофициальный формат, парсер терпимый к мусору |
| процессы `codex` / `opencode` | индикатор активности | эвристика |

Если Codex-логи не найдены или формат изменился, виджет покажет `CX —`, а не упадёт.

## Остаток или расход

По умолчанию показывается **остаток**: API отдаёт «использовано», коллектор
вычитает из 100. Переключить можно в конфиге:

```json
{ "render": { "percent_mode": "used" } }
```

`remaining` — «осталось» (по умолчанию), `used` — «израсходовано». Это влияет
только на строку MTMR; в `--json` всегда лежат исходные значения.

## Установка на Mac (когда будет готово)

```bash
brew install --cask mtmr
git clone <repo> ~/dev/vibebar
cd ~/dev/vibebar
./scripts/install-mac.sh
```

Скрипт подставит пути в `mtmr/items.json`, сделает бэкап существующего конфига и
скопирует его в `~/Library/Application Support/MTMR/items.json`. Дальше:

1. MTMR → **Customize Touch Bar…** → перетащить виджет в панель.
2. System Settings → Privacy & Security → Accessibility → включить MTMR.
3. Прописать `OPENCODE_API_KEY` в профиль шелла.

## Структура

```
collector/vibebar.py     коллектор + рендер (stdlib)
tests/                   unittest + фикстура Codex-лога
mtmr/items.json          конфиг виджета (плейсхолдеры __VIBEBAR__/__HOME__)
scripts/install-mac.sh   установка на Mac
config.example.json      пример конфига
```

## Дальше

- [ ] сессии OpenCode через локальный API сервера (сейчас только процессы)
- [ ] тап по виджету → уведомление с деталями по всем окнам
- [ ] BTT-рендерер (цвета) поверх того же `status.json`
- [ ] launchd-агент, чтобы статус обновлялся без MTMR
