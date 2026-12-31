# Аудит безопасности и утечек — 2026-12-29

Статический аудит четырьмя параллельными сессиями (секреты/конфиги, сеть/LLM,
инъекции/парсинг, ресурсы/use-after-free). Каждое утверждение проверено
основной сессией по коду на указанных строках. Правок в код не вносилось.

Угрозовая модель desktop-приложения: локальный пользователь и его файлы —
не атакующий; основные векторы — **присланный `.nri`/`.xlsx`** и **LAN-стол**.

## Статус закрытия (2026-12-31)

Закрыто change `nri-0030-security-audit-remediation` (порядок починки п.1–4):
**H1, H2, H3, M1, M2, M3, M5, M6.2, M6.3, L2, L3, L4** и функциональная
weakref-ловушка. Остальное остаётся в этом реестре как follow-up (п.5
рекомендации, отдельный change): **M4, M6.1, M6.4, M6.5, M7, L1, L5–L10** —
плюс TLS/длина PIN стола, вынесенные из change как продуктовые решения.

## Критично / высоко

### H1. Импорт `.nri`: запись каталога игры в произвольное место (`meta.json`)

`app/infrastructure/db/game_manager.py:229-231,254` — `game_name` читается из
архива без санитизации: `games_dir / game_name`, затем `tmp_dir.rename(target)`.
`"game_name": "../../..` или абсолютный путь уносят распакованный каталог
(БД + изображения атакующего) за пределы `games/`. `zf.extract` санитизирует
записи zip, но не цель `rename`.

**Фикс:** `Path(game_name).name == game_name and game_name not in ("", ".", "..")`
+ `target.resolve().is_relative_to(games_dir.resolve())` перед `rename`.
Тот же хелпер закрыть создание игры (`game_manager.py:95-102`, низкий риск self-inflicted)
и `delete_game` (`:129-137`, `rmtree`).

**Статус:** закрыто change `nri-0030-security-audit-remediation` (task 1.1,
`validate_game_dir_name` в `game_manager.py`, импорт/создание/удаление;
пин `tests/test_game_name_sanitizers.py`).

### H2. Image GC: path traversal из колонок `images.sha256`/`ext` → удаление/запись произвольных файлов

`app/infrastructure/images/paths.py:19-31` собирают путь из полей БД без
проверки формата; `store.py:200-201,233-255` делают `_safe_unlink` и
`_atomic_write` по этому пути. `sha256 = "../../../../Users/victim/.ssh/id_ed25519"`
из свёрстанной `game.db` внутри `.nri` → при первом открытии игры
(`main.py:277 startup_gc`) файл удаляется; регенерация превью — запись
управляемого содержимого по traversal-пути.

**Фикс:** `re.fullmatch(r"[0-9a-f]{64}", sha)` и `[a-z0-9]{1,8}` для ext на входе
`original_path`/`preview_path`; невалидная строка — битая запись без ФС-операций.

**Статус:** закрыто change `nri-0030-security-audit-remediation` (task 1.2,
валид формата в `images/paths.py`, `ValueError` читается битой записью в
startup-GC и пересоздании preview; пин `tests/test_image_path_validation.py`).

### H3. LAN-стол: 6-значный PIN без лимита попыток, `0.0.0.0`, plaintext, без проверки Host

- `table_host_service.py:171`, `http.py:287` — bind зашит на `0.0.0.0`, опции localhost нет;
- `table_host_service.py:192-194,232` — `pin != self._pin`, счётчика неудач нет:
  10^6 вариантов перебираются за минуты;
- после подбора: имена всех листов, чтение/запись чужих полей, kick игрока
  (`join` с занятым именем эвиктит легитимного, `:201-208`);
- aiohttp `TCPSite` Host не валидирует, Origin на `/ws` в aiohttp 3.14.3
  не проверяется вовсе → DNS-rebinding даёт браузеру атакующего same-origin
  доступ к подбору и чтению;
- TLS нет, PIN/токены открытым текстом; CSP нет;
- `http.py:59-63` + `web/app.js:54,237,316,337,357,448` — PIN и токены в
  query-строках → оседают в aiohttp access-логе (root `basicConfig(INFO)`
  печатает его в консоль всегда) и в файле лога.

**Фикс (минимум):** бан адреса после 3-5 неверных PIN до конца стола;
`secrets.compare_digest`; middleware Host-allowlist из адресов `lan.py`;
`AppRunner(access_log=None)`; PIN из query убрать. TLS и удлинение PIN —
отдельное продуктовое решение.

**Статус:** минимум закрыт change `nri-0030-security-audit-remediation`
(tasks 2.1–2.3): бан адреса после 5 подряд неверных PIN до `stop()`
(новый `start()` — чистый бан-лист), сверка `secrets.compare_digest`,
Host-allowlist middleware в `table_host/http.py`, `access_log=None`,
PIN переехал из query-строки в JSON-тело join (`web/app.js` синхронно).
Пины `tests/application/test_table_host_service.py`,
`tests/infrastructure/test_table_host_http.py`. TLS и длина PIN — вне change
(продуктовое решение, остаются follow-up).

**Доделка H3 (задача 7):** токены сессии убраны из query-строк — `POST
/api/join` выдаёт cookie `table_session` (`HttpOnly`, `SameSite=Strict`,
`Path=/`), `<img>`, `WebSocket` и `sendBeacon("/api/leave")` едут по cookie,
fetch-каналы держат Bearer-заголовок; `_token_of` query не читает никогда.
Cookie гасится middleware-проверкой `Origin` (чужой/нечитаемый/`null`-хост —
только Bearer), рядом с Host-allowlist. `web/app.js` синхронно: image/WS/leave
без `?token=`. Пины `tests/infrastructure/test_table_host_http.py`
(`test_join_sets_httponly_strict_session_cookie`,
`test_cookie_ignored_for_foreign_origin`) и access-log-тест с живым
cookie-каналом.

## Средне

### M1. Контент игры оседает в логах

- `llm_service.py:183-184` — полный system/user prompt (`world_prompt` +
  текст поля) на **INFO**; корень поднят в INFO безусловно (`main.py:9`),
  значит в stderr всегда, в `~/.nri_manager/nri_manager.log` — при включённом
  логировании. Мелкие фрагменты: `ai_generation_controller.py:246`,
  `llm_viewmodel.py:157-160`, `main.py:1006-1008`.
- `main_window.py:450-455` — лог-файл создаётся без `chmod 0600` (0644 под umask).
- Сообщение сервера LLM показывается и пишется целиком: `errors.py:46-47,71`
  (`parse_error_message` возвращает сырое тело при не-JSON) — враждебный
  endpoint контролирует текст в UI и затирает лог.

**Фикс:** промпты → `DEBUG` или убрать; `chmod 0600` на лог; обрезка
`server_message` (~200 симв.).

**Статус:** закрыто change `nri-0030-security-audit-remediation` (tasks 3.1–3.3):
промпты генерации — на `DEBUG`; файл журнала создаётся `0600` (открытие до
`RotatingFileHandler` в `MainWindow._on_log_toggle`); `parse_error_message`
обрезает `server_message` до ~200 символов с `…` на границе парсинга.
Пины `tests/application/test_llm_service_prompt_logging.py`,
`tests/presentation/test_log_file_mode.py`,
`tests/infrastructure/test_llm_error_truncation.py`.

### M2. `llm_config.json`: ключ доступен сторонним процессам в окне записи

`llm/config.py:76-77` — `write_text` (umask → 0644) и только потом `chmod 0600`;
запись неатомарна; `write_text` идёт по symlink. Тот же паттерн в `ui_prefs/config.py:95-99` (без секретов).
Каталог `~/.nri_manager` на машине `drwxr-xr-x` (проверено `ls -ld`) — имена файлов видны всем.

**Фикс:** `os.open(tmp, O_WRONLY|O_CREAT, 0o600)` + `os.replace`; `mkdir(mode=0o700)`.

**Статус:** закрыто change `nri-0030-security-audit-remediation` (tasks 3.4–3.5):
общие `atomic_write_0600`/`ensure_config_dir` в `infrastructure/paths.py`
(`mkstemp` в том же каталоге → `os.replace`; существующий каталог не чмодится),
применены в `llm/config.py` и `ui_prefs/config.py`; `LlmConfig.api_key` —
`field(repr=False)` (L4). Пины `tests/infrastructure/test_config_atomic_write.py`,
`tests/infrastructure/test_llm_config_repr.py`.

### M3. HTML-инъекция в сводку DetailPanel

`detail_panel_view_model.py:81-117` — `characteristics`/`backstory`/`personality`
вставляются в f-строки без `html.escape`, синк `DetailPanelRoot.qml:168-170` —
`Text.RichText`. Текст приходит из `.xlsx`/`.nri`/LLM. `<a>` инертен (нет
`onLinkActivated`), но разметка подменяется, удалённый `<img>` возможен.
Для сравнения: `mention_html.py` экранирует корректно — фикс по его образцу.

**Статус:** закрыто change `nri-0030-security-audit-remediation` (task 5.1,
`html.escape(..., quote=False)` трёх полей в `detail_panel_view_model.py` до
сборки разметки; QML не тронут; пин `tests/presentation/test_detail_panel_derived.py`).

### M4. Импорт `.xlsx`: DoS без лимитов + синхронно на петле событий

`xlsx_analyze.py:449,488` — `list(iter_rows())` материализует весь лист,
лимита размера/строк нет (`xlsx_import_service.py:87-111`) → zip-bomb = OOM и
заморозка UI (синхронный вызов на qasync). Формулы безопасны (`data_only=True`).
**Не проверено до конца:** openpyxl 3.1.5 парсит XML stdlib `xml.etree`
(`defusedxml` в lock нет) — защита от DTD-экспансии не подтверждена, нужен
живой тест-фикс.
**Фикс:** лимит файла/строк, анализ вне петли, пин на враждебный архив.

### M5. Миграция исполняет DDL из чужой БД

`migrations.py:45-71` — `CREATE` читается из `sqlite_master` импортированной
базы и исполняется с текстовой подменой имени. Внутри модели «открыл чужой
`.nri`» (см. H1) это исполнение attacker-supplied DDL при первом открытии.
**Фикс:** собирать целевой `CREATE` из эталона в коде.

**Статус:** закрыто change `nri-0030-security-audit-remediation` (task 1.3):
целевой `CREATE` собирается из эталона в коде мигратора, из `sqlite_master`
чужой базы берётся только факт соответствия набора колонок, при расхождении —
штатный отказ импорта; пин `tests/test_migration_foreign_schema.py`.

### M6. Утечки ресурсов (долгая игра / смена игры)

1. `_release_sheet` (`wiring.py:1432-1468`) — листы не удаляются (`deleteLater`
   нет), копят до смены игры; `findChildren` в `refresh_character_cards`
   сканирует растущую кучу.
2. `bind_sheet_image_store` (`sheet_image_provider.py:341`) вызывается только
   с реальным store (`editor_dialog.py:174`, `fill_dialog.py:153`) и никогда с
   `None` → ImageStore/сессия/движок закрытой игры живут до конца процесса.
3. `MainWindow.shutdown()/closeEvent` (`main_window.py:403-438`) не снимают
   `_file_handler` с root logger → fd течёт через смену игры, включение лога
   во втором окне даёт двойную запись.
4. `AiGenerationController.wire` (`ai_generation_controller.py:233,315,319`) —
   коннекты к `llm_vm` на lambda с кнопками диалога, `disconnect` нет — цепочка
   держит закрытый диалог до смены игры (усилитель п.1).
5. `geometry_memory.py:156,200,220` — `_trackers` append-only: трекер + QTimer
   на каждое открытие чар-лист-окна.

**Статус:** M6.2 и M6.3 закрыты change `nri-0030-security-audit-remediation`
(task 5.3): `bind_sheet_image_store(None)` в release-путях закрытия
`editor_dialog`/`fill_dialog`; `MainWindow.shutdown()` снимает `_file_handler`
с root logger. Пины — оффскрин-тесты закрытия листа и счётчика handlers.
M6.1, M6.4, M6.5 остаются follow-up.

### M7. Use-after-free класс PR-037

- `table_host/panel.py:342,555` — fire-and-forget `ensure_future(kick_selected/drop_seat)`
  без `_root_alive`: continuation на удалённый виджет после закрытия стола/смены игры.
- `main.py:635` — вся цепочка смены игры в unobserved `ensure_future`:
  исключение между `shutdown()` и `_build_main_window` глотается, приложение
  остаётся без окна.
- `main.py:686-701` — смена игры не дренирует in-flight `run_locked`-задачи.
- `DetailPanel.select_entity` — публичный вход острова без `_root_alive` —
  прямое нарушение нормы AGENTS.md.

## Низко / info

| # | Находка | Место |
|---|---------|-------|
| L1 | `http://` base_url принимается без предупреждения — Bearer+промпты открытым текстом | `llm/config.py:29-32`, `llm_setup_dialog.py:134-139` |
| L2 | `follow_redirects=True`: тело промпта переотправляется на чужой хост при 307/308 (Authorization httpx 0.28.1 срывает при смене origin — проверено по исходникам) | `http/client.py:15` |
| L3 | `trust_env=True` по умолчанию: прокси из env, креды из `~/.netrc` доедут до endpoint | `http/client.py:15` |
| L4 | `LlmConfig.api_key` в dataclass `repr` — минa на будущий `log.debug("%r", cfg)` | `llm/config.py:17-27` |
| L5 | `music_url` открывается `QDesktopServices.openUrl` без фильтра схем (`file://`, кастомные) | `entity_card_dialog.py:473-474` |
| L6 | xlsx-колонка «Изображение» читает любой абсолютный путь (тормозится только фильтром расширений + декодируемостью) | `xlsx_apply.py:385-388` |
| L7 | LIKE-wildcards `%`/`_` из поискового запроса не экранируются (сверхширокий поиск, не выход за запрос) | `base_repository.py:79-83` |
| L8 | В рабочем дереве `local.model.lm+2-key.pem` — приватный TLS-ключ (git-игнор подтверждён, в истории git нет) | корень репо |
| L9 | `app/dd/` — скомпилированные `.pyc` чужого проекта в дереве приложения (секретов в строках нет) | `app/dd/` |
| L10 | БД игр 0644, `.bak`-копии от миграций остаются навсегда; шифрования нет (осознанная модель) | `game_manager.py:104-106`, `migrations.py:154-156` |

**Статус (низко):** L2, L3 закрыты change `nri-0030-security-audit-remediation`
(task 4.1: `follow_redirects=False`, `trust_env=False` в
`infrastructure/http/client.py`; пин `tests/infrastructure/test_http_client.py`);
L4 закрыта там же (task 3.5, `api_key` скрыт из `repr`; пин
`tests/infrastructure/test_llm_config_repr.py`). L1, L5–L10 остаются follow-up.

## Функциональный баг, найденный попутно

`ThemeRuntime.add_listener` (`runtime.py:205`) хранит не-методы только как
`weakref.ref(callback)` — лямбда-слушатели умирают в момент регистрации:
`main_window.py:329-331`, `game_launcher_dialog.py:268-270`, `sheet_frame.py:159`.
Синхронизация appearance нативного title-bar (D3) с этими слушателями молча не
работает. Не утечка, но «явная отписка по handle» (D1) для них — no-op.

**Статус:** закрыто change `nri-0030-security-audit-remediation` (task 5.2,
design Д8): `ThemeRuntime.add_listener` хранит bound-методы как `WeakMethod`,
прочие коллбэки — сильной ссылкой в record handle; `remove_listener` снимает
обе категории. Пины `tests/presentation/test_theme_apply.py`,
`tests/presentation/test_window_appearance.py`.

## Проверено, чисто

- **SQL-инъекций нет**: ни одного `text()`/`exec_driver_sql` с пользовательским
  вводом; `lower()` — детерминированная Python-функция (`database.py:15`);
  `order_by` статические; ATTACH нет; PRAGMA-константы.
- **eval/exec/pickle/yaml/subprocess/shell=True** в `app/` нет.
- **JWT/пароли/захардкоженные ключи/env-dotenv** — нет; ключ только в
  `llm_config.json` (0600), ввод маскируется (`LlmSetupRoot.qml:106`).
- **XSS веб-клиента стола**: `app.js` — только `textContent`, `innerHTML` на
  очистку; `img.src` из серверных int-id.
- **Mention-RichText**: `mention_html.py` экранирует, href grammar `(\w+):(\d+)`,
  `javascript:` не проходит; doc-viewer — `setMarkdown`.
- **Скоуп данных стола**: токен даёт только свой лист (`table_host_service.py:218-229`);
  токены `secrets.token_urlsafe(32)`, в памяти, отзываются; upload 16 MiB.
- **Наружу уходит** только world prompt + текст одного поля, не база.
- **Ретраи LLM** — только на исходный URL; TLS-верификация не отключена;
  `file://`-схема блокируется httpx.
- **JSON**: везде `json.loads` + ручная валидация типов, битый читается пустым.
- **БД/движок/httpx/aiohttp生命周期**: dispose/close на всех путях, включая
  смену игры (`main.py:698-700,1187-1201`).
- **PDF** — `tempfile.mkstemp`; атомарная запись изображений.
- **Clipboard** — только явные кнопки, PIN в QR-адрес не входит.

## Чего аудит не покрыл

- Поведение openpyxl 3.1.5 на DTD-экспансию (M4) — нужен живой тест-фикс.
- Реальный MITM/брутфорс против запущенного стола (выводы по коду и
  исходникам pinned httpx 0.28.1 / aiohttp 3.14.3).
- `world_snapshot_widget`/`doc_viewer`/`event_types_dialog` — поверхностно.
- Deep-циклы Python↔Qt ссылок (PySide 6.10 SIGSEGV-класс) — не разбирался.

## Порядок починки (рекомендация)

1. H1 + H2 (один пул: санитайзеры импорта `.nri`) — закрывают и M5-вектор.
2. H3 (стол: лимит PIN + Host-allowlist + `access_log=None`).
3. M1 (логи) + M2 (атомарная запись конфига) — дешёвые, снимают утечку контента.
4. M3, M6.2, M6.3, weakref-ловушка — точечные.
5. M4, M6 остальное, M7 — по плану отдельного change (норма: покрыть тестами
   до правки, гейт `run_tests_isolated.py`).
