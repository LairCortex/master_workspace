# Tasks

## 1. Санитайзеры имени игры и формата изображений (H1 + H2 + M5)

- [x] 1.1 В `infrastructure/db/game_manager.py` добавить `validate_game_dir_name(name)` (Д1: `Path(name).name == name`, не `""`/`.`/`..`, RU-текст `ValueError`) и применить в импорте `.nri`, `create_game`, `delete_game`; перед `rename`/`rmtree` — `target.resolve().is_relative_to(games_dir.resolve())`. Проверить тестом: импорт фикс-архива с `meta.json` вида `../../evil` и абсолютным путём отклонён с причиной, в `games/` и вне его ни одного файла не появилось, tmp удалён; штатный импорт/создание/удаление проходят как прежде
- [x] 1.2 В `infrastructure/images/paths.py` валидировать аргументы `original_path`/`preview_path` (`re.fullmatch`: sha — 64 hex, ext — `[a-z0-9]{1,8}`, иначе `ValueError`); в `store.py` startup-GC и пересоздании preview трактовать `ValueError` как битую запись по штатному пути (Д2). Проверить тестом на свёрстанной `game.db` с traversal-`sha256` и невалидным `ext`: запись удалена/обнулена, контрольный файл вне дерева изображений не удалён и не создан; корректные записи затронуты не были
- [x] 1.3 В `infrastructure/db/migrations.py` собрать целевой `CREATE` из эталона в коде, из `sqlite_master` импортированной базы брать только факт соответствия набора колонок, при расхождении — штатный отказ (М5, Д1). Проверить тестом: миграция легитимной базы проходит как прежде; база с чужеродным `CREATE` (дополнительные таблицы/триггеры в тексте) не исполняется, импорт отклонён

## 2. LAN-стол против подбора и секретов в логах (H3)

- [x] 2.1 В `table_host_service.py` (Д3): счётчик неверных PIN keyed по `request.remote`, бан адреса после 5 подряд ошибок до `stop()`, новый `start()` — чистый бан-лист; сверка через `secrets.compare_digest`. Проверить оффскрин-тестом на `127.0.0.1`: пятая ошибка банит адрес (шестая попытка с верным PIN отвергнута), вход с «другого адреса» (отдельный транспортный слой теста) работает, верный PIN до лимита работает
- [x] 2.2 В `infrastructure/table_host/http.py` middleware Host-allowlist (Д3): множество адресов хоста из `gethostbyname_ex` + `socket.gethostname()`/FQDN + `localhost`/`127.0.0.1`/`[::1]`, порт срезать, IPv6-скобки снять; проверка до маршрутов. Проверить тестом: запрос с чужим Host отвергнут и состояние стола не изменилось, запросы по IP хоста и localhost обработаны как прежде
- [x] 2.3 PIN из query-строки переезжает в JSON-тело join (`table_host_service.py` + `web/app.js` синхронно, Д3), у `AppRunner` — `access_log=None`. Проверить тестом: join штатного клиента работает (POST с PIN в теле), запрос с PIN в query больше не принимается; в captured-выводе aiohttp нет ни PIN, ни токенов

## 3. Журнал и конфиги (M1 + M2 + L4)

- [x] 3.1 В `llm_service.py` (`:183-184`) логирование промптов перевести с `info` на `debug`; мелкие фрагменты контента (`ai_generation_controller.py:246`, `llm_viewmodel.py:157-160`) — проверить и при необходимости понизить/срезать (Д4). Проверить тестом с `caplog`: при уровне INFO в записях нет мирового промпта и полного текста поля, при DEBUG детали есть
- [x] 3.2 Файл журнала в `MainWindow._on_log_toggle` создаётся с правами 0600 (файл открывается до `RotatingFileHandler`, Д4). Проверить оффскрин-тестом: после первого включения `stat().st_mode & 0o777 == 0o600`
- [x] 3.3 `parse_error_message` в `infrastructure/llm/errors.py` обрезает `server_message` до ~200 символов с `…` на границе парсинга (Д4). Проверить тестом через `httpx.MockTransport`: враждебное не-JSON тело на десятки килобайт даёт в `LlmHttpError` (и значит в UI и журнале) не более ~200 символов
- [x] 3.4 В `infrastructure/paths.py` общий хелпер `atomic_write_0600` (`tempfile.mkstemp` в том же каталоге → запись → `os.replace`) и `ensure_config_dir()` (`mkdir(mode=0o700)`, существующий каталог не чмодится, Д5); применить в `llm/config.py` и `ui_prefs/config.py`. Проверить тестом: после записи `llm_config.json` имеет 0600, symlink на месте конфига заменяется, а не перезаписывается по ссылке; сохранённые настройки читаются обратно
- [x] 3.5 В `llm/config.py` `LlmConfig.api_key` скрыть из `repr` (`field(repr=False)`, L4). Проверить тестом: `repr(config)` не содержит значения ключа

## 4. Жёсткий HTTP-клиент LLM (L2 + L3)

- [x] 4.1 В `infrastructure/http/client.py` установить `follow_redirects=False`, `trust_env=False` (Д7). Проверить тестом через `httpx.MockTransport`: ответ 302 на чужой хост даёт штатную ошибку без второго запроса (транспорт это фиксирует), при выставленных переменных прокси в окружении запрос идёт напрямую

## 5. Экранирование, тема, точечные утечки (M3 + Д8 + M6.2/M6.3)

- [x] 5.1 В `detail_panel_view_model.py` пропускать `characteristics`/`backstory`/`personality` через `html.escape(..., quote=False)` до вставки в f-строку сводки (Д6, QML не трогать). Проверить оффскрин-тестом: `<b>`/`<img>` в предыстории доходит до текста сводки буквально, обычный текст не изменён
- [x] 5.2 В `theme/runtime.py` `add_listener` хранит bound-методы как `WeakMethod`, остальные коллбэки — сильной ссылкой в record handle, `remove_listener` снимает обе категории (Д8). Проверить оффскрин-тестом: лямбда-слушатель вызывается при смене темы и молчит после отписки по handle, bound-метод мёртвого окна не вызывается и не держит окно
- [x] 5.3 `bind_sheet_image_store(None)` в существующих release-путях закрытия `editor_dialog`/`fill_dialog`; `MainWindow.shutdown()` снимает `_file_handler` (`root.removeHandler` + `close()`, Д9). Проверить оффскрин-тестами: после закрытия листа провайдер не держит store, количество handler'ов root-логгера после `shutdown()` равно количеству до включения журнала

## 6. Интеграционная проверка

- [x] 6.1 Прогнать оба гейта: `ruff check app/ tests/` и `QT_QPA_PLATFORM=offscreen python run_tests_isolated.py` (100 % покрытие), оба зелёные
- [x] 6.2 Обновить документацию change: запись в `docs/CHANGELOG.md`, в `docs/qa/2026-12-29-security-audit.md` — отметки закрытых находок (H1–H3, M1–M3, M5, M6.2/M6.3, L2–L4, weakref-ловушка) со ссылкой на change; сверить, что Non-Goals (M4, M6.1/M6.4/M6.5, M7, L1, L5–L10) остались в реестре отчёта как follow-up. Проверить чтением обновлённых файлов

## 7. Cookie-канал сессии стола (доделка H3: image/WS/beacon)

- [x] 7.1 При вступлении (`POST /api/join`) выдавать cookie сессии (`Set-Cookie: <token>`, `HttpOnly`, `SameSite=Strict`, `Path=/`); `_token_of` читает токен из cookie, затем Bearer-заголовок, query больше не читается нигде; для запросов с `Origin`, не равным происхождению стола, cookie-креденшел не принимается (проверка `Origin` в middleware рядом с Host-allowlist). В `web/app.js`: `img.src` без `?token=`, `WebSocket(proto + "//" + host + "/ws")` без query, уход через `fetch("/api/leave", {method:"POST", keepalive:true})` без токена в URL (Bearer-заголовок как второй канал остаётся). Проверить тестами: image/WS/leave проходят по cookie; запрос с токеном только в query отвергнут; join ставит cookie с `HttpOnly` и `SameSite=Strict`; запрос с чужим `Origin` и без Bearer отвергнут; в captured-логе нет токенов.
- [x] 7.2 Перепрогнать оба гейта (`ruff check app/ tests/`, `QT_QPA_PLATFORM=offscreen python run_tests_isolated.py`), оба зелёные; в запись CHANGELOG и в реестр аудита (строка H3) добавить упоминание cookie-канала.

## Workflow follow-up

- Реализовать задачи через apply-шаг OpenSpec (реализация вне этого planning-change).
- Архивировать change после зелёного гейта и ревью.
