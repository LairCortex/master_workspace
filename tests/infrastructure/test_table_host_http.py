"""Tests for the table-host HTTP skeleton (tasks 1.2 / 1.3).

In-process aiohttp TestClient / TestServer — no external network.
"""
from __future__ import annotations

from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from app.infrastructure.table_host.http import (
    SESSION_COOKIE,
    TableHostHttp,
    create_table_host_app,
    web_static_dir,
)


def _jar_token(client: TestClient, token: str) -> None:
    """Cookie-канал как после /api/join: TestClient отдаёт cookie сам."""
    client.session.cookie_jar.update_cookies_from_headers(
        [f"{SESSION_COOKIE}={token}; Path=/"], client.make_url("/")
    )

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SPEC_PATH = REPO_ROOT / "nri_manager.spec"
WEB_SRC = "app/presentation/views/table_host/web"


async def test_get_root_returns_html():
    app = create_table_host_app()
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/")
        assert resp.status == 200
        ctype = resp.headers.get("Content-Type", "")
        text = await resp.text()
        assert "html" in ctype.lower() or "<html" in text.lower()
        assert "PIN" in text or "пин" in text.lower() or "Пин" in text or "код" in text.lower()


async def test_runner_start_and_stop():
    http = TableHostHttp()
    await http.start(host="127.0.0.1", port=0)
    try:
        assert http.runner is not None
    finally:
        await http.stop()
    assert http.runner is None


def test_spec_datas_contains_web_static():
    text = SPEC_PATH.read_text(encoding="utf-8")
    datas = text.split("datas=[", 1)[1].rsplit("]", 1)[0]
    assert WEB_SRC in datas
    assert (REPO_ROOT / WEB_SRC / "index.html").is_file()
    assert web_static_dir().is_dir()


async def test_post_image_multipart_returns_image_id(async_session, tmp_path, qapp):
    import json

    from aiohttp import FormData
    from aiohttp.test_utils import TestClient, TestServer

    from app.application.services.character_sheet_instance_service import (
        CharacterSheetInstanceService,
    )
    from app.application.services.character_sheet_service import CharacterSheetService
    from app.application.services.table_host_service import TableHostService
    from app.domain.enums.field_type import FieldType
    from app.infrastructure.images.store import ImageStore
    from app.infrastructure.repositories.character_sheet_instance_repository import (
        CharacterSheetInstanceRepository,
    )
    from app.infrastructure.repositories.character_sheet_repository import (
        CharacterSheetRepository,
    )
    from tests.application.test_table_host_service import _PNG_1PX as PNG

    sheet_repo = CharacterSheetRepository(async_session)
    inst_repo = CharacterSheetInstanceRepository(async_session)
    sheet_svc = CharacterSheetService(sheet_repo, instance_repo=inst_repo)
    store = ImageStore(async_session, tmp_path / "images")
    inst_svc = CharacterSheetInstanceService(inst_repo, sheet_svc, image_store=store)
    host = TableHostService(inst_svc, sheet_svc, image_store=store)
    row = await sheet_svc.create("Шаблон")
    template = await sheet_svc.load(row.id)
    img = template.add_field(FieldType.IMAGE, (10.0, 10.0))
    await sheet_svc.update_pages(row.id, template)
    inst = await inst_svc.create("Лист", row.id)
    host.seat(inst.id)
    await host.start()
    token = await host.join(host.pin, "Вася", inst.id)
    app = create_table_host_app(host)
    async with TestClient(TestServer(app)) as client:
        form = FormData()
        form.add_field("field_id", img.id)
        form.add_field("file", PNG, filename="p.png", content_type="image/png")
        resp = await client.post(
            "/api/image", data=form, headers={"Authorization": f"Bearer {token}"}
        )
        assert resp.status == 200
        body = await resp.json()
        assert "image_id" in body
        stored = json.loads((await inst_svc.get(inst.id)).values)
        assert stored[img.id] == body["image_id"]
        preview = await client.get(
            f"/api/image/{body['image_id']}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert preview.status == 200
        static = await client.get("/static/app.js")
        assert static.status == 200


async def test_ws_value_kicked_stopped(async_session):
    from aiohttp.test_utils import TestClient, TestServer

    from app.application.services.character_sheet_instance_service import (
        CharacterSheetInstanceService,
    )
    from app.application.services.character_sheet_service import CharacterSheetService
    from app.application.services.table_host_service import TableHostService
    from app.domain.enums.field_type import FieldType
    from app.infrastructure.repositories.character_sheet_instance_repository import (
        CharacterSheetInstanceRepository,
    )
    from app.infrastructure.repositories.character_sheet_repository import (
        CharacterSheetRepository,
    )

    sheet_repo = CharacterSheetRepository(async_session)
    inst_repo = CharacterSheetInstanceRepository(async_session)
    sheet_svc = CharacterSheetService(sheet_repo, instance_repo=inst_repo)
    inst_svc = CharacterSheetInstanceService(inst_repo, sheet_svc)
    host = TableHostService(inst_svc, sheet_svc)
    row = await sheet_svc.create("Шаблон")
    template = await sheet_svc.load(row.id)
    text_f = template.add_field(FieldType.TEXT, (10.0, 10.0))
    await sheet_svc.update_pages(row.id, template)
    inst = await inst_svc.create("Лист", row.id)
    host.seat(inst.id)
    await host.start()
    token = await host.join(host.pin, "Вася", inst.id)
    app = create_table_host_app(host)
    async with TestClient(TestServer(app)) as client:
        _jar_token(client, token)
        ws = await client.ws_connect("/ws")
        await ws.send_str("ping")
        await host.commit_field(token, text_f.id, "с сокета")
        msg = await ws.receive_json()
        assert msg["type"] == "value"
        assert msg["value"] == "с сокета"
        token2 = await host.join(host.pin, "Вася", inst.id)
        kicked = await ws.receive_json()
        assert kicked["type"] == "kicked"
        await ws.close()
        _jar_token(client, token2)
        ws2 = await client.ws_connect("/ws")
        await host.stop()
        stopped = await ws2.receive_json()
        assert stopped["type"] == "stopped"
        await ws2.close()


async def test_ws_layout_via_test_client(async_session):
    from aiohttp.test_utils import TestClient, TestServer

    from app.application.services.character_sheet_instance_service import (
        CharacterSheetInstanceService,
    )
    from app.application.services.character_sheet_service import CharacterSheetService
    from app.application.services.table_host_service import TableHostService
    from app.domain.enums.field_type import FieldType
    from app.infrastructure.repositories.character_sheet_instance_repository import (
        CharacterSheetInstanceRepository,
    )
    from app.infrastructure.repositories.character_sheet_repository import (
        CharacterSheetRepository,
    )

    sheet_repo = CharacterSheetRepository(async_session)
    inst_repo = CharacterSheetInstanceRepository(async_session)
    sheet_svc = CharacterSheetService(sheet_repo, instance_repo=inst_repo)
    inst_svc = CharacterSheetInstanceService(inst_repo, sheet_svc)
    host = TableHostService(inst_svc, sheet_svc)
    row = await sheet_svc.create("Шаблон")
    template = await sheet_svc.load(row.id)
    template.add_field(FieldType.TEXT, (10.0, 10.0))
    await sheet_svc.update_pages(row.id, template)
    inst = await inst_svc.create("Лист", row.id)
    host.seat(inst.id)
    await host.start()
    token = await host.join(host.pin, "Вася", inst.id)
    app = create_table_host_app(host)
    async with TestClient(TestServer(app)) as client:
        _jar_token(client, token)
        ws = await client.ws_connect("/ws")
        await host.broadcast_layout(row.id)
        msg = await ws.receive_json()
        assert msg["type"] == "layout"
        await ws.close()


async def test_leave_endpoint_frees_seat(async_session):
    from aiohttp.test_utils import TestClient, TestServer

    from app.application.services.character_sheet_instance_service import (
        CharacterSheetInstanceService,
    )
    from app.application.services.character_sheet_service import CharacterSheetService
    from app.application.services.table_host_service import TableHostService
    from app.domain.enums.field_type import FieldType
    from app.infrastructure.repositories.character_sheet_instance_repository import (
        CharacterSheetInstanceRepository,
    )
    from app.infrastructure.repositories.character_sheet_repository import (
        CharacterSheetRepository,
    )

    sheet_repo = CharacterSheetRepository(async_session)
    inst_repo = CharacterSheetInstanceRepository(async_session)
    sheet_svc = CharacterSheetService(sheet_repo, instance_repo=inst_repo)
    inst_svc = CharacterSheetInstanceService(inst_repo, sheet_svc)
    host = TableHostService(inst_svc, sheet_svc)
    row = await sheet_svc.create("Шаблон")
    template = await sheet_svc.load(row.id)
    template.add_field(FieldType.TEXT, (10.0, 10.0))
    await sheet_svc.update_pages(row.id, template)
    inst = await inst_svc.create("Лист", row.id)
    host.seat(inst.id)
    await host.start()
    token = await host.join(host.pin, "Вася", inst.id)
    app = create_table_host_app(host)
    async with TestClient(TestServer(app)) as client:
        resp = await client.post(
            "/api/leave", headers={"Authorization": f"Bearer {token}"}
        )
        assert resp.status == 200
        assert host.occupancy == {}
        # Место свободно — вход заново, уже через HTTP: cookie ставит сервер.
        join = await client.post(
            "/api/join", json=_join_body(host.pin, "Вася", inst.id)
        )
        assert join.status == 200
        token2 = (await join.json())["token"]
        # Query-токен не читается никогда: неверный query поверх валидного
        # cookie не ломает запрос (list_seats с чужим токеном дал бы 409).
        sheet_q = await client.get(f"/api/sheet?token=not-{token2}")
        assert sheet_q.status == 200
        # Повторный leave по cookie идемпотентен.
        _jar_token(client, token2)
        again = await client.post("/api/leave")
        assert again.status == 200
        assert host.occupancy == {}


async def test_post_image_over_1mb_reaches_store(async_session, tmp_path, qapp):
    from aiohttp import FormData
    from aiohttp.test_utils import TestClient, TestServer

    from app.application.services.character_sheet_instance_service import (
        CharacterSheetInstanceService,
    )
    from app.application.services.character_sheet_service import CharacterSheetService
    from app.application.services.table_host_service import TableHostService
    from app.domain.enums.field_type import FieldType
    from app.infrastructure.images.store import ImageStore
    from app.infrastructure.repositories.character_sheet_instance_repository import (
        CharacterSheetInstanceRepository,
    )
    from app.infrastructure.repositories.character_sheet_repository import (
        CharacterSheetRepository,
    )
    from tests.application.test_table_host_service import _PNG_1PX as PNG

    sheet_repo = CharacterSheetRepository(async_session)
    inst_repo = CharacterSheetInstanceRepository(async_session)
    sheet_svc = CharacterSheetService(sheet_repo, instance_repo=inst_repo)
    store = ImageStore(async_session, tmp_path / "images")
    inst_svc = CharacterSheetInstanceService(inst_repo, sheet_svc, image_store=store)
    host = TableHostService(inst_svc, sheet_svc, image_store=store)
    row = await sheet_svc.create("Шаблон")
    template = await sheet_svc.load(row.id)
    img = template.add_field(FieldType.IMAGE, (10.0, 10.0))
    await sheet_svc.update_pages(row.id, template)
    inst = await inst_svc.create("Лист", row.id)
    host.seat(inst.id)
    await host.start()
    token = await host.join(host.pin, "Вася", inst.id)
    app = create_table_host_app(host)
    async with TestClient(TestServer(app)) as client:
        form = FormData()
        form.add_field("field_id", img.id)
        form.add_field(
            "file",
            PNG + b"\x00" * (2 * 1024 * 1024),
            filename="big.png",
            content_type="image/png",
        )
        resp = await client.post(
            "/api/image", data=form, headers={"Authorization": f"Bearer {token}"}
        )
        body = await resp.json()
        assert body.get("error") != "Нет файла"
        assert resp.status in (200, 400)


async def test_max_size_middleware_returns_json():
    from aiohttp.web_exceptions import HTTPRequestEntityTooLarge

    from app.infrastructure.table_host.http import _max_size_middleware

    async def boom(_request):
        raise HTTPRequestEntityTooLarge(max_size=10, actual_size=99)

    resp = await _max_size_middleware(None, boom)
    assert resp.status == 413
    import json as _json
    body = _json.loads(resp.body.decode())
    assert "больш" in body["error"].lower()


async def test_handler_too_large_is_not_missing_file(monkeypatch, async_session):
    from aiohttp import FormData
    from aiohttp.test_utils import TestClient, TestServer

    from app.application.services.character_sheet_instance_service import (
        CharacterSheetInstanceService,
    )
    from app.application.services.character_sheet_service import CharacterSheetService
    from app.application.services.table_host_service import TableHostService
    from app.domain.enums.field_type import FieldType
    from app.infrastructure.repositories.character_sheet_instance_repository import (
        CharacterSheetInstanceRepository,
    )
    from app.infrastructure.repositories.character_sheet_repository import (
        CharacterSheetRepository,
    )
    from app.infrastructure.table_host.http import create_table_host_app as _create

    sheet_repo = CharacterSheetRepository(async_session)
    inst_repo = CharacterSheetInstanceRepository(async_session)
    sheet_svc = CharacterSheetService(sheet_repo, instance_repo=inst_repo)
    inst_svc = CharacterSheetInstanceService(inst_repo, sheet_svc)
    host = TableHostService(inst_svc, sheet_svc)
    row = await sheet_svc.create("Шаблон")
    template = await sheet_svc.load(row.id)
    img = template.add_field(FieldType.IMAGE, (10.0, 10.0))
    await sheet_svc.update_pages(row.id, template)
    inst = await inst_svc.create("Лист", row.id)
    host.seat(inst.id)
    await host.start()
    token = await host.join(host.pin, "Вася", inst.id)
    app = _create(host, client_max_size=1024)
    async with TestClient(TestServer(app)) as client:
        form = FormData()
        form.add_field("field_id", img.id)
        form.add_field(
            "file", b"x" * 4096, filename="big.bin", content_type="application/octet-stream"
        )
        resp = await client.post(
            "/api/image", data=form, headers={"Authorization": f"Bearer {token}"}
        )
        body = await resp.json()
        assert resp.status == 413
        assert "больш" in body.get("error", "").lower() or "файл" in body.get("error", "").lower()


def test_web_client_has_leave_clear_pinch_and_seat_poll():
    js = (web_static_dir() / "app.js").read_text(encoding="utf-8")
    html = (web_static_dir() / "index.html").read_text(encoding="utf-8")
    assert "Выйти" in html or "leave" in js
    assert "/api/leave" in js
    assert "Убрать" in js
    assert "touchstart" in js and "touchmove" in js
    assert "setInterval" in js
    assert "captureDrafts" in js or "draft" in js.lower()


def test_web_client_inherits_defaults_and_keeps_orphan_option():
    """The web Fill joins values the same way the master's Fill does: a missing
    key inherits the template default (image included) and an option dropped
    from the template stays visible."""
    js = (web_static_dir() / "app.js").read_text(encoding="utf-8")
    assert "hasOwnProperty" in js               # missing key ≠ null value
    assert "field.image_id" in js               # image default comes from layout
    assert "disabled = true" in js              # the orphan option is not pickable
    assert "indexOf(stored) === -1" in js




# ── theme: dynamic /app.css from the master's tokens (W1 D6) ───────────────


def _theme_runtime(tmp_path):
    from app.infrastructure.ui_prefs.config import UiPrefsManager
    from app.presentation.theme import ThemeRuntime
    from app.presentation.theme.compiler import tokens_file_path

    return ThemeRuntime(
        prefs=UiPrefsManager(tmp_path / "ui.json"),
        tokens_path=tokens_file_path(),
    )


def _token_canvas(theme_name):
    from app.presentation.theme.compiler import load_tokens, tokens_file_path

    tokens = load_tokens(tokens_file_path())
    return tokens["color.bg.canvas"][theme_name]


async def test_index_links_dynamic_app_css():
    app = create_table_host_app()
    async with TestClient(TestServer(app)) as client:
        text = await (await client.get("/")).text()
        assert 'href="/app.css"' in text
        assert "/static/app.css" not in text


async def test_app_css_has_root_of_current_theme_and_vars(tmp_path):
    runtime = _theme_runtime(tmp_path)
    app = create_table_host_app(theme=runtime)
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/app.css")
        assert resp.status == 200
        assert "css" in resp.headers.get("Content-Type", "").lower()
        text = await resp.text()
        assert ":root" in text
        assert "--color-bg-canvas" in text
        assert _token_canvas("dark") in text  # default preference: dark
        assert "var(--" in text


async def test_app_css_chrome_rules_use_vars(tmp_path):
    runtime = _theme_runtime(tmp_path)
    app = create_table_host_app(theme=runtime)
    async with TestClient(TestServer(app)) as client:
        text = await (await client.get("/app.css")).text()
    for selector in ("#landing", "#toolbar", "#status.error"):
        block = text.split(selector, 1)[1].split("}", 1)[0]
        assert "var(--" in block, selector


async def test_app_css_page_paper_has_no_theme_vars(tmp_path):
    runtime = _theme_runtime(tmp_path)
    app = create_table_host_app(theme=runtime)
    async with TestClient(TestServer(app)) as client:
        text = await (await client.get("/app.css")).text()
    page_block = text.split(".page {", 1)[1].split("}", 1)[0]
    assert "var(" not in page_block
    assert "#fff" in page_block


async def test_app_css_follows_theme_switch_without_ws(tmp_path):
    runtime = _theme_runtime(tmp_path)
    app = create_table_host_app(theme=runtime)
    async with TestClient(TestServer(app)) as client:
        first = await (await client.get("/app.css")).text()
        assert runtime.toggle() is True  # dark -> light, writes tmp prefs
        second = await (await client.get("/app.css")).text()
    assert _token_canvas("dark") in first
    assert _token_canvas("dark") not in second
    assert _token_canvas("light") in second


async def test_app_css_is_empty_when_tokens_are_invalid(tmp_path):
    # D7 web side: never serve a body of unresolved var() references.
    from app.infrastructure.ui_prefs.config import UiPrefsManager
    from app.presentation.theme import ThemeRuntime

    broken_tokens = tmp_path / "tokens.json"
    broken_tokens.write_bytes(b"\xff\xfe\x00{\x01\x80")
    runtime = ThemeRuntime(
        prefs=UiPrefsManager(tmp_path / "ui.json"),
        tokens_path=broken_tokens,
    )
    app = create_table_host_app(theme=runtime)
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/app.css")
        assert resp.status == 200
        assert (await resp.text()) == ""


async def test_legacy_static_css_url_serves_compiled_theme(tmp_path):
    # The repo app.css is a var() source body: serving it raw would hand out
    # a stylesheet with unresolved custom properties (a second, dead source).
    runtime = _theme_runtime(tmp_path)
    app = create_table_host_app(theme=runtime)
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/static/app.css")
        assert resp.status == 200
        text = await resp.text()
    assert ":root" in text
    assert _token_canvas("dark") in text


async def test_app_css_without_injected_runtime_is_server_error():
    # No implicit singleton here: it would read the real developer prefs.
    app = create_table_host_app()
    async with TestClient(TestServer(app)) as client:
        for path in ("/app.css", "/static/app.css"):
            resp = await client.get(path)
            assert resp.status == 500


async def test_static_still_serves_the_table_script():
    app = create_table_host_app()
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/static/app.js")
        assert resp.status == 200


# -- H3 (Д3): бан адреса за перебор PIN ---------------------------------------


async def _host_with_one_seat(async_session):
    from app.application.services.character_sheet_instance_service import (
        CharacterSheetInstanceService,
    )
    from app.application.services.character_sheet_service import CharacterSheetService
    from app.application.services.table_host_service import TableHostService
    from app.infrastructure.repositories.character_sheet_instance_repository import (
        CharacterSheetInstanceRepository,
    )
    from app.infrastructure.repositories.character_sheet_repository import (
        CharacterSheetRepository,
    )

    sheet_repo = CharacterSheetRepository(async_session)
    inst_repo = CharacterSheetInstanceRepository(async_session)
    sheet_svc = CharacterSheetService(sheet_repo, instance_repo=inst_repo)
    inst_svc = CharacterSheetInstanceService(inst_repo, sheet_svc)
    # Имя уникально: several hosts in one module can share the pooled
    # in-memory engine, and sheet names are unique per game.
    import uuid

    tag = uuid.uuid4().hex[:8]
    row = await sheet_svc.create(f"Шаблон-{tag}")
    inst = await inst_svc.create(f"Лист-{tag}", row.id)
    host = TableHostService(inst_svc, sheet_svc)
    host.seat(inst.id)
    await host.start()
    return host, inst.id


def _join_body(pin: str, name: str, instance_id: int) -> dict:
    return {"pin": pin, "name": name, "instance_id": instance_id}


class _PeerTransport:
    """Fake transport whose peer address is the given IP (request.remote)."""

    def __init__(self, ip: str) -> None:
        self._ip = ip

    def get_extra_info(self, name, default=None):
        if name == "peername":
            return (self._ip, 43210)
        if name == "sockname":
            return ("127.0.0.1", 8080)
        return default


async def _join_from(app, pin: str, name: str, instance_id: int, peer_ip: str):
    """POST /api/join through the real handler with request.remote == peer_ip."""
    import json as _json
    from unittest import mock

    from aiohttp.streams import StreamReader
    from aiohttp.test_utils import make_mocked_request

    from app.infrastructure.table_host.http import handle_join

    payload = StreamReader(mock.Mock(), 2**16)
    payload.feed_data(
        _json.dumps(_join_body(pin, name, instance_id)).encode("utf-8")
    )
    payload.feed_eof()
    req = make_mocked_request(
        "POST",
        "/api/join",
        app=app,
        payload=payload,
        transport=_PeerTransport(peer_ip),
    )
    assert req.remote == peer_ip  # the transport layer really carries the peer
    return await handle_join(req)


async def test_correct_pin_works_below_the_limit_over_transport(async_session):
    """Четыре ошибки подряд, потом верный PIN — вход есть (счётчик «подряд»)."""
    host, inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    wrong = "000000" if host.pin != "000000" else "111111"
    async with TestClient(TestServer(app)) as client:
        for _ in range(4):
            resp = await client.post("/api/join", json=_join_body(wrong, "Вася", inst_id))
            assert resp.status == 403
        resp = await client.post(
            "/api/join", json=_join_body(host.pin, "Вася", inst_id)
        )
        assert resp.status == 200
        body = await resp.json()
        assert body.get("token")


async def test_fifth_wrong_pin_bans_the_address_over_transport(async_session):
    """Пятая ошибка банит адрес: шестая попытка с верным PIN отвергнута."""
    host, inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    wrong = "000000" if host.pin != "000000" else "111111"
    async with TestClient(TestServer(app)) as client:
        for _ in range(5):
            resp = await client.post("/api/join", json=_join_body(wrong, "Вася", inst_id))
            assert resp.status == 403
        resp = await client.post(
            "/api/join", json=_join_body(host.pin, "Вася", inst_id)
        )
        assert resp.status == 403
        # Бан живёт до stop(): после перезапуска стола адрес снова чист.
        await host.stop()
        await host.start()
        resp = await client.post(
            "/api/join", json=_join_body(host.pin, "Вася", inst_id)
        )
        assert resp.status == 200


async def test_banned_address_does_not_lock_out_others(async_session):
    """Забаненный 127.0.0.1 не мешает вход с другого адреса и верному PIN."""
    host, inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    wrong = "000000" if host.pin != "000000" else "111111"
    async with TestClient(TestServer(app)) as client:
        for _ in range(5):
            resp = await client.post("/api/join", json=_join_body(wrong, "Вася", inst_id))
            assert resp.status == 403
        resp = await client.post(
            "/api/join", json=_join_body(host.pin, "Вася", inst_id)
        )
        assert resp.status == 403  # адрес под баном
    # «Другой адрес» — отдельный транспортный слой: тот же хендлер,
    # request.remote из фейкового транспорта.
    resp = await _join_from(app, host.pin, "Петя", inst_id, "10.0.0.5")
    assert resp.status == 200
    import json as _json

    assert _json.loads(resp.body)["token"]


# -- H3 (Д3): Host-allowlist middleware ---------------------------------------


async def test_foreign_host_rejected_and_table_state_untouched(async_session):
    """Запрос с чужим Host отвергнут до маршрутов, состояние стола не изменилось."""
    host, inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    async with TestClient(TestServer(app)) as client:
        resp = await client.post(
            "/api/join",
            json=_join_body(host.pin, "Вася", inst_id),
            headers={"Host": "evil.example.com"},
        )
        assert resp.status == 403
        assert host.players() == []
        seats = await client.post("/api/seats", json={"pin": host.pin})
        assert seats.status == 200
        assert all(s["occupied_by"] is None for s in (await seats.json())["seats"])
        # И статика не отдаётся чужому Host.
        assert (await client.get("/app.css", headers={"Host": "evil"})).status == 403


async def test_host_allowlist_serves_hostname_localhost_and_loopback(
    async_session,
):
    """Хост по IP машины, localhost (с портом и без) и [::1]:port — как прежде."""
    import socket

    host, _inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    try:
        machine = socket.gethostbyname_ex(socket.gethostname())
    except OSError:
        import pytest

        pytest.skip("hostname does not resolve on this machine")
    candidates = [
        "localhost",
        "localhost:7845",
        "127.0.0.1:7845",
        "[::1]",
        "[::1]:7845",
        socket.gethostname(),
        machine[0],
        machine[2][0],
    ]
    async with TestClient(TestServer(app)) as client:
        for value in candidates:
            resp = await client.post(
                "/api/seats", json={"pin": host.pin}, headers={"Host": value}
            )
            assert resp.status == 200, value
        # Регистр и trailing-порт не ломают сверку.
        resp = await client.post(
            "/api/seats",
            json={"pin": host.pin},
            headers={"Host": f"LOCALHOST:{'7845'}"},
        )
        assert resp.status == 200


async def test_join_pin_from_body_accepted_and_query_pin_ignored(async_session):
    """Задача 2.3 (Д3): штатный клиент шлёт PIN в JSON-теле POST; PIN в query больше не принимается."""
    host, inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    try:
        async with TestClient(TestServer(app)) as client:
            # Штатный клиент: PIN в теле POST — вход проходит.
            resp = await client.post(
                "/api/join", json=_join_body(host.pin, "Вася", inst_id)
            )
            assert resp.status == 200
            assert (await resp.json()).get("token")

            # Валидный PIN только в query, тело без PIN — запрос не принимается.
            resp = await client.post(
                "/api/join",
                params={"pin": host.pin},
                json=_join_body("", "Петя", inst_id),
            )
            assert resp.status == 403
            assert not (await resp.json()).get("token")

            # Тот же порядок и для списка мест (spec «Секреты стола не едут в
            # query»): GET с PIN в query больше не маршрутизируется, POST без
            # PIN в теле — отказ, штатный POST с PIN в теле — список мест.
            assert (await client.get("/api/seats", params={"pin": host.pin})).status == 405
            no_pin = await client.post("/api/seats", json={})
            assert no_pin.status == 403
            ok_seats = await client.post("/api/seats", json={"pin": host.pin})
            assert ok_seats.status == 200
    finally:
        await host.stop()


# -- H3 (задача 7.1): токен-сессия живёт в HttpOnly-cookie ---------------------


async def test_join_sets_httponly_strict_session_cookie(async_session):
    """POST /api/join ставит table_session: HttpOnly, SameSite=Strict, Path=/."""
    host, inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    try:
        async with TestClient(TestServer(app)) as client:
            join = await client.post(
                "/api/join", json=_join_body(host.pin, "Вася", inst_id)
            )
            assert join.status == 200
            raw = join.headers["Set-Cookie"]
            assert raw.startswith(f"{SESSION_COOKIE}=")
            assert "HttpOnly" in raw
            assert "samesite=strict" in raw.lower()
            assert "Path=/" in raw
            # Токен из cookie работает на листе без заголовка и без query.
            assert (await client.get("/api/sheet")).status == 200
            # Без cookie и без Bearer секрета нет.
            client.session.cookie_jar.clear()
            assert (await client.get("/api/sheet")).status == 409
    finally:
        await host.stop()


async def test_cookie_ignored_for_foreign_origin(async_session):
    """Origin с чужим хостом гасит cookie-канал (CSRF/DNS-rebinding); Bearer жив."""
    host, inst_id = await _host_with_one_seat(async_session)
    app = create_table_host_app(host)
    try:
        async with TestClient(TestServer(app)) as client:
            join = await client.post(
                "/api/join", json=_join_body(host.pin, "Вася", inst_id)
            )
            token = (await join.json())["token"]
            evil = await client.get(
                "/api/sheet", headers={"Origin": "http://evil.example.com"}
            )
            assert evil.status == 409
            own = await client.get(
                "/api/sheet", headers={"Origin": "http://localhost:7845"}
            )
            assert own.status == 200
            # null-Origin (sandboxed iframe) cookie не принимает…
            assert (
                await client.get("/api/sheet", headers={"Origin": "null"})
            ).status == 409
            # …битый Origin (yarl не может разобрать хост) не роняет сервер:
            # cookie гасится.
            broken = await client.get(
                "/api/sheet", headers={"Origin": "http://[bad]"}
            )
            assert broken.status == 409
            # …а Bearer работает при любом Origin.
            bearer = await client.get(
                "/api/sheet",
                headers={
                    "Origin": "http://evil.example.com",
                    "Authorization": f"Bearer {token}",
                },
            )
            assert bearer.status == 200
    finally:
        await host.stop()


async def test_aiohttp_access_log_carries_no_pin_or_token(async_session, caplog):
    """Задача 2.3 (Д3): AppRunner(access_log=None) — в выводе aiohttp нет ни PIN, ни токенов.

    Токен штатно живёт в HttpOnly-cookie; если access-лог снова включат,
    заголовок Cookie с токеном попадёт в вывод и этот тест станет красным.
    """
    import logging

    import aiohttp

    host, inst_id = await _host_with_one_seat(async_session)
    http = TableHostHttp(create_table_host_app(host))
    await http.start(host="127.0.0.1", port=0)
    try:
        port = http.runner.addresses[0][1]
        base = f"http://127.0.0.1:{port}"
        with caplog.at_level(logging.INFO, logger="aiohttp.access"):
            # unsafe-jar: штатный jar aiohttp не берёт cookies с IP-хостов,
            # а тест обязан гонять живой cookie-канал с токеном в заголовке.
            jar = aiohttp.CookieJar(unsafe=True)
            async with aiohttp.ClientSession(cookie_jar=jar) as session:
                async with session.post(
                    base + "/api/join", json=_join_body(host.pin, "Вася", inst_id)
                ) as resp:
                    token = (await resp.json())["token"]
                async with session.get(base + "/api/sheet") as sheet:
                    assert sheet.status == 200
        assert host.pin not in caplog.text
        assert token not in caplog.text
    finally:
        await http.stop()


def test_host_allowlist_survives_socket_lookup_failures(monkeypatch):
    """Д3: машина без резолвера не ломает allowlist — петлевая база остаётся."""
    import socket as _socket

    from app.infrastructure.table_host.http import _host_allowlist

    def _boom(*args, **kwargs):
        raise OSError("no resolver")

    monkeypatch.setattr(_socket, "gethostbyname_ex", _boom)
    monkeypatch.setattr(_socket, "getfqdn", _boom)
    allowed = _host_allowlist()
    assert {"localhost", "127.0.0.1", "::1"} <= allowed
