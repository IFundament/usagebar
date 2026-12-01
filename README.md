# VibeBar

Виджет для Touch Bar (через [MTMR](https://github.com/Toxblh/MTMR)), который показывает
остаток лимитов **OpenCode Go** и **Codex**.

```
[ ✕ ] [ ⬡ ] 5h ◯ 100%  7d ◯ 99%  30d ◯ 59%    ✳  5h ◯ 26%  7d ◯ 59%
              OpenCode                                        Codex
```

- Кнопка выхода сворачивает панель и возвращает системную полосу с esc,
  громкостью и яркостью (`exitTouchbar` в MTMR).
- Слева иконка приложения OpenCode, справа — знак OpenAI.
- Каждое окно — подпись, **кольцо** и остаток: `5h ◯ 100%`.
- Кольцо 24×24 pt: дуга заполнена остатком, цвет идёт по непрерывному рампу
  расхода из [QuotaBar](https://github.com/QuotaBar/QuotaBar)
  (`#34C759 → #A8A81E → #DC2626`), поэтому почти пустое кольцо красное.
- Тап по любому элементу открывает `~/.vibebar/status.html` с полосами,
  временем сброса и планом.

Кольцо — PNG 24×24, которое демон отдаёт MTMR как
`{"title": "100%", "image": {"base64": "..."}}`. Квадрат выбран не случайно:
MTMR пропускает любую картинку через `Data.image` → `resize(maxSize: 24×24)`
и ужимает её до 24 pt по длинной стороне, так что вытянутая шкала невозможна,
а кольцо помещается ровно. Нужен MTMR 0.28+ (разбор JSON из shell-виджета).

Подпись окна — отдельный статичный элемент MTMR, поэтому кольцо оказывается
ровно между `5h` и процентом: картинка всегда рисуется слева от текста.

## Агенты в центре

В центре панели два компактных элемента, по одному на агента:

```
OC ● vibebar        CX ○ codex
```

- `●` бирюзовый — сессия работает. OpenCode: `time_busy` новее `time_idle` и
  сессия обновлялась за последние 30 минут; Codex: лог писался меньше
  90 секунд назад.
- `●` зелёный — сессия жива, но сейчас ждёт.
- `○` полый — ничего не запущено.
- Подпись — название сессии OpenCode (`title` из `session_v2`) или папка
  проекта Codex (`cwd` из лога). Длинные обрезаются до 16 символов,
  настраивается через `agent_label_width`.

Эти два элемента обновляются раз в 2 секунды — чаще, чем кольца, потому что
статус меняется мгновенно. Логика повторяет AgentStatusBar: цветные состояния,
имя сессии и проект, только вместо пяти состояний — три, которые можно честно
вывести из локальных логов.

Коллектор — один файл на чистом Python (stdlib), без зависимостей. Работает и на
Windows (разработка), и на macOS (запуск демоном).

## Как это работает

MTMR умеет только опрашивать команду, поэтому «подписка» живёт на уровне данных:
демон `daemon/vibebar_daemon.py` следит за активностью и сам решает, как часто
обновлять статус.

```
OpenCode DB ─┐
Codex logs ──┼─> vibebar-daemon ──> ~/.vibebar/widgets/*.txt ──> MTMR (cat, 5s)
Go API ──────┘         │
                       └─> ~/.vibebar/status.json + status.html
```

| Состояние | Полосы перерисовываются | Запрос к Go API | Разбор логов Codex |
|---|---|---|---|
| агент работает | каждые **3 с** | не чаще **60 с** | не чаще **30 с** |
| всё простаивает | каждые **30 с** | не чаще **300 с** | не чаще **120 с** |

Активность проверяется каждые 2 секунды: SQLite-запрос к `opencode.db` и mtime
свежего Codex-лога. Как только работа началась, демон сразу перерисовывает
файлы; как закончилась — возвращается к ленивому режиму и перестаёт дёргать API.
MTMR при этом читает крошечный текстовый файл через `cat` — это почти бесплатно.
Каждый опрос — это новый процесс shell, поэтому виджеты обновляются раз в 5 секунд:
компромисс между отзывчивостью и расходом батареи (`refreshInterval` в `mtmr/items.json`).

## Быстрый старт на Windows

```powershell
cd C:\Users\funda\Downloads\vibebar

# посмотреть, как выглядит строка, без ключей и логов
python collector\vibebar.py --demo --mtmr

# полный статус в JSON
python collector\vibebar.py --demo --json

# демон: один проход и запись виджетов в ~/.vibebar/widgets
python daemon\vibebar_daemon.py --once --demo

# тесты
python tests\test_vibebar.py
python tests\test_daemon.py
```

Реальные данные:

```powershell
$env:OPENCODE_API_KEY = "ваш ключ Go"
python collector\vibebar.py --mtmr
python daemon\vibebar_daemon.py --once
```

Ключ берётся из переменной окружения `OPENCODE_API_KEY` или из
`~/.vibebar/config.json` (поле `opencode.api_key`). На Mac лучше второе:
launchd не видит переменные из профиля шелла.

## Режимы коллектора

| Флаг | Что делает |
|---|---|
| `--mtmr` | одна строка: `OC ... · CX ...` |
| `--mtmr oc` | все окна OpenCode одной строкой |
| `--mtmr cx` | все окна Codex одной строкой |
| `--mtmr oc:5h` | виджет одного окна (`oc:5h`, `oc:7d`, `oc:30d`, `cx:5h`, `cx:7d`) |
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
| `~/.local/share/opencode/opencode.db` | `time_busy` / `time_idle` сессий | локальная база OpenCode, read-only |
| mtime свежего Codex-лога | работает ли Codex | эвристика с окном 90 с |

Если Codex-логи не найдены или формат изменился, виджет покажет `CX —`, а не упадёт.
Если OpenCode-база недоступна, активность откатывается к нулю.

Если момент сброса окна уже прошёл, а в логе (или в кэше API) лежит последнее
измерение, оно относится к предыдущему окну. Такой процент считается нулём
расхода: иначе Codex показывал 0 % остатка, хотя пятичасовой лимит уже
обновился. В статусе у таких окон стоит `stale_reset: true`.

## Остаток или расход

По умолчанию показывается **остаток**: API отдаёт «использовано», коллектор
вычитает из 100. Переключить можно в конфиге:

```json
{ "render": { "percent_mode": "used" } }
```

`remaining` — «осталось» (по умолчанию), `used` — «израсходовано». Цвет шкалы
всегда считается по расходу, чтобы почти пустая шкала была красной.

Вид виджета:

```json
{ "render": { "widget_style": "ring" } }
```

`ring` — кольцо 24 pt (по умолчанию). `gauge` — текстовая шкала из 12 клеток
(`gauge_width`), `pill` — залитый статусом бейзел (экспериментальный, в MTMR
рисует лишнюю плашку под текстом).

## Установка на Mac

```bash
brew install --cask mtmr
git clone git@github.com:IFundament/usagebar.git ~/dev/usagebar
cd ~/dev/usagebar
./scripts/install-mac.sh
```

Скрипт:

- делает бэкап существующего `items.json` и подставляет пути;
- рендерит виджеты один раз, чтобы панель не была пустой;
- ставит launchd-агент `local.vibebar.daemon` (автозапуск, `KeepAlive`);
- пишет логи в `~/.vibebar/daemon.log` и `~/.vibebar/daemon.err`.

Дальше:

1. MTMR → **Customize Touch Bar…** → перетащить виджеты в панель.
2. System Settings → Privacy & Security → Accessibility → включить MTMR.
3. Положить ключ в `~/.vibebar/config.json` и перезапустить демон:

```bash
cat > ~/.vibebar/config.json <<'JSON'
{ "opencode": { "api_key": "oc_sk_..." } }
JSON
chmod 600 ~/.vibebar/config.json
launchctl kickstart -k gui/$(id -u)/local.vibebar.daemon
```

Остановить и убрать агент:

```bash
./scripts/install-mac.sh --uninstall
```

## Проверка на Mac

Одна команда проверяет всю цепочку и говорит, что чинить:

```bash
python3 scripts/doctor.py
```

Она смотрит: версию python, ключ и права на `config.json`, живой ли
launchd-агент, свежие ли файлы `~/.vibebar/widgets/*.txt`, обновилась ли
`status.html`, все ли 5 виджетов, 2 логотипа и кнопка выхода в пресете MTMR, нет ли
ошибок в `daemon.err`. Код выхода 1, если что-то сломано.

Если нужно по шагам:

| Что | Команда | Ожидаемо |
|---|---|---|
| Коллектор живой | `python3 collector/vibebar.py --mtmr` | `OC 5h …% · CX 5h …%` |
| Демон запущен | `launchctl print gui/$(id -u)/local.vibebar.daemon` | `state = running` |
| Виджеты пишутся | `ls -l ~/.vibebar/widgets` | mtime свежий, < 1 мин |
| Логи | `tail -5 ~/.vibebar/daemon.err` | пусто |
| Пресет | `python3 -m json.tool ~/Library/Application\ Support/MTMR/items.json` | валидный JSON |

Если виджеты на панели не появились, при чём тут именно MTMR:

1. MTMR → **Customize Touch Bar…** — виджеты должны быть в списке, их надо
   перетащить в панель.
2. Accessibility для MTMR включён, иначе MTMR не может рисовать в Touch Bar.
3. В самом MTMR нажать **Refresh** после установки пресета.

## Структура

```
collector/vibebar.py        сбор данных + рендер (stdlib)
collector/ring.py           кольцо 24 pt в стиле QuotaBar
daemon/vibebar_daemon.py    адаптивный демон и HTML-страница статуса
tests/                      unittest + фикстура Codex-лога
mtmr/items.json             пресет MTMR (выход + 2 логотипа + 5 подписей + 5 колец)
scripts/install-mac.sh      установка на Mac (MTMR + launchd)
scripts/doctor.py           диагностика установки одной командой
config.example.json         пример конфига
```

## Дальше

- [ ] сессии OpenCode по именам (сейчас только счётчик активных)
- [ ] пауза демона по расписанию / при работе от батареи
- [ ] BTT-рендерер поверх того же `status.json`
- [x] launchd-агент, чтобы статус обновлялся без MTMR
- [x] тап по виджету → HTML-страница с деталями
