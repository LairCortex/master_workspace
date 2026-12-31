# Proposal

## Why

Статический аудит безопасности 2026-12-29 (`docs/qa/2026-12-29-security-audit.md`)
зафиксировал три высокоприоритетных находки — запись каталога игры в произвольное
место при импорте `.nri` (H1), path traversal в image GC из колонок свёрстанной БД
(H2) и перебираемый 6-значный PIN LAN-стола без лимита попыток, с токенами в логах
(H3) — плюс набор дешёвых средних правок (промпты в логах на INFO, неатомарная
запись конфига с ключом, HTML-инъекция в сводку деталей, утечки fd/ImageStore) и
функциональную ловушку weakref-слушателей темы. Угровая модель: локальный
пользователь — не атакующий; векторы — присланный `.nri`/`.xlsx` и LAN-стол.

## What Changes

Порядок починки отчёта (п.1–4) берётся как скоуп change; п.5 (M4, остальные M6, M7)
— отдельный change, как и предписано отчётом.

- **H1 — санитайзер имени каталога игры**: импорт `.nri` отвергает архив, чей
  `meta.json` объявляет не-имя (`../`, абсолютный путь, пусто, `.`, `..`) или цель
  вне `games/`; тот же хелпер закрывает создание и удаление игры (реализация, без
  изменения UX).
- **H2 — валид формата в image GC**: `sha256` обязана быть 64 hex, `ext` —
  `[a-z0-9]{1,8}`; невалидная строка читается битой записью без каких-либо
  ФС-операций (ни unlink, ни атомарной записи по traversal-пути).
- **M5 — миграция больше не исполняет DDL из чужой БД**: целевой `CREATE`
  собирается из эталона в коде, а не подменой имени из `sqlite_master`
  импортированной базы (реализация; user-facing поведение — тот же отказ при
  битой структуре).
- **H3 — стол против подбора и логирования секретов**: бан адреса после 5 неверных
  PIN до конца стола; сравнение PIN через `secrets.compare_digest`; middleware
  Host-allowlist по адресам хоста; `access_log=None` у раннера; PIN больше не
  ездит в query-строке и не попадает в access-лог/файл лога. TLS и длина PIN —
  вне скоупа (продуктовое решение, фиксируется отчётом).
- **M1 — контент игры и враждебные тела не оседают в журнале**: промпты
  генерации пишутся на `DEBUG`, не на `INFO`; файл журнала создаётся `0600`;
  `server_message` LLM обрезается (~200 симв.) и в UI, и в логе.
- **M2 — атомарная запись конфига с ключом**: `llm_config.json` пишется через
  `os.open(..., 0o600)` + `os.replace` (ключ недоступен сторонним процессам в
  окне записи, symlink не перезаписывается); каталог `~/.nri_manager` — `0700`.
  Тот же паттерн у `ui.json` (реализация).
- **M3 — экранирование текста в сводку DetailPanel**: `characteristics` /
  `backstory` / `personality` проходят `html.escape` до вставки в RichText-разметку
  (по образцу `mention_html.py`).
- **L2/L3 — жёсткий HTTP-клиент**: `follow_redirects=False`, `trust_env=False` —
  тело промпта не переотправляется на чужой хост и не везёт прокси/`.netrc`-креды.
- **M6.2/M6.3 — точечные утечки**: `bind_sheet_image_store(None)` при закрытии
  листов (ImageStore закрытой игры не живёт до конца процесса); `shutdown()` окна
  снимает `_file_handler` с root logger (fd не течёт через смену игры, нет двойной
  записи).
- **Функциональный фикс — ловушка weakref-слушателей темы**: `ThemeRuntime.add_listener`
  перестаёт терять лямбда-слушателей в момент регистрации; appearance-синхронизация
  title bar и слушатели лаунчера/`SheetFrame` работают, отписка по handle — нет.

Косметика и находки, требующие продуктового решения или отдельного плана
(M4 xlsx-DoS, M6.1/M6.4/M6.5, M7 use-after-free, L1 http-warning, L5–L10), в этот
change НЕ входят — остаются в реестре отчёта для follow-up change.

## Capabilities

### New Capabilities

- `table-host`: скоуп и аутентификация LAN-стола — лимит попыток PIN, постоянный
  по времени константный сверка, проверка Host, отсутствие секретов в URL и логах
  (создаётся: существующие спеки стола не описывают, только `modal-sheets`/`main-window`
  затрагивают панель вскользь).

### Modified Capabilities

- `game-archive`: «Атомарный верифицируемый импорт» получает санитизацию имени и
  цели каталога — архив с не-именем в `meta.json` отвергается до любых ФС-операций.
- `image-storage`: «Startup-сканирование и инвариант целостности» — невалидные
  `sha256`/`ext` считаются битой записью без ФС-операций.
- `app-logging`: новая норма «контент игры и тела LLM-ошибок не печатаются на
  INFO»; файл журнала — `0600`.
- `llm-configuration`: «Глобальный конфиг подключения» — атомарная запись с
  правами `0600` с момента создания файла.
- `llm-remote-provider`: «Политика запросов» — запрет редиректов и env-прокси/netrc;
  «Обработка ошибок генерации» — обрезка сообщения сервера.
- `main-window`: сводка деталей экранирует пользовательский текст перед RichText.

## Impact

- `app/infrastructure/db/game_manager.py` (санитайзер имени/цели), `app/infrastructure/db/migrations.py`
  (эталонный `CREATE`), `app/infrastructure/images/paths.py` + `store.py` (валид формата).
- `app/application/services/table_host_service.py`, `app/infrastructure/table_host/http.py`,
  `app/infrastructure/table_host/lan.py`, `web/app.js` (PIN вне query, лимит попыток,
  Host-allowlist, `access_log=None`).
- `app/application/services/llm_service.py`, `app/infrastructure/llm/errors.py`,
  `app/presentation/views/main_window.py` (уровни логов, chmod, обрезка),
  `app/infrastructure/llm/config.py`, `app/infrastructure/ui_prefs/config.py`,
  `app/infrastructure/paths.py` (атомарная запись, режимы), `app/infrastructure/http/client.py`
  (redirects/trust_env).
- `app/presentation/viewmodels/detail_panel_view_model.py` (`html.escape`),
  `app/presentation/theme/runtime.py` (хранение слушателей),
  `app/presentation/views/sheet_image_provider.py` + `editor_dialog.py`/`fill_dialog.py`
  (release на `None`).
- Тесты: враждебные фиксы (`.nri` с traversal-именем, `game.db` с traversal-sha,
  брутфорс-пин, Host-reject, битое тело LLM), оффскрин-пины каждой правки — гейт
  `run_tests_isolated.py` с 100 % покрытия.
- Схема БД, форматы файлов и протокол join стола (для легитимного клиента — тот же
  запрос) не меняются; перенос PIN из query — внутренняя переукладка того же
  сообщения web-клиентом того же стола.
