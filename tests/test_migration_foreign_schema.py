"""nri-0030 М5 (Д1): the end_date-nullable rebuild uses the in-code эталон.

The migration must never execute the CREATE text stored in an untrusted
``sqlite_master``: the target table is built from ``Base.metadata`` and the
live table is consulted only for its column set — a column-set mismatch is a
``ValueError`` refusal («импорт отклонён»), not a repair.
"""
from __future__ import annotations

import re
import sqlite3

import pytest
from sqlalchemy.dialects import sqlite
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.schema import CreateTable

from app.infrastructure.db.migrations import _migrate_nullable_end_dates
from app.infrastructure.db.models import Base


def _etalon_ddl(table: str) -> str:
    return str(
        CreateTable(Base.metadata.tables[table]).compile(dialect=sqlite.dialect())
    ).lstrip()


def _legacy_not_null_ddl(table: str, extra: str = "") -> str:
    """Эталон DDL with end_date forced NOT NULL (the pre-migration shape)."""
    ddl = _etalon_ddl(table)
    m = re.search(r"end_date\s+\w+(?:\(\d+\))?", ddl)
    assert m, f"end_date not found in etalon DDL for {table}"
    return ddl[: m.end()] + f" NOT NULL{extra}" + ddl[m.end():]


def _end_date_notnull(db: str, table: str) -> bool:
    con = sqlite3.connect(db)
    try:
        for row in con.execute(f"PRAGMA table_info({table})"):
            if row[1] == "end_date":
                return bool(row[3])
    finally:
        con.close()
    raise AssertionError(f"no end_date column on {table}")


@pytest.mark.asyncio
async def test_legitimate_migration_rebuilds_from_etalon(tmp_path):
    """NOT NULL end_date with a matching column set migrates; the rebuild
    comes from the эталон, so a CHECK baked into the stored CREATE text is
    gone afterwards (foreign DDL was never executed)."""
    db = tmp_path / "game.db"
    con = sqlite3.connect(db)
    con.execute(_legacy_not_null_ddl("items", " CHECK(end_date <> '9999-12-31')"))
    con.commit()
    con.close()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db}")
    async with engine.connect() as conn:
        await _migrate_nullable_end_dates(conn)
        await conn.commit()
    await engine.dispose()

    assert _end_date_notnull(str(db), "items") is False
    # The CHECK existed only in the stored text; the эталон table has none.
    con = sqlite3.connect(db)
    try:
        con.execute(
            "INSERT INTO items (id, name, start_date, end_date) "
            "VALUES (4242, 'x', '1000-01-01', '9999-12-31')"
        )
    finally:
        con.close()


@pytest.mark.asyncio
async def test_foreign_sqlite_master_text_is_never_executed(tmp_path):
    """The stored CREATE text is foreign (different types, a DEFAULT the
    эталон never has): the rebuilt table comes from Base.metadata, so the
    foreign semantics are gone afterwards."""
    db = tmp_path / "game.db"
    con = sqlite3.connect(db)
    con.execute(_legacy_not_null_ddl("items"))
    con.commit()
    # Replace the stored schema text with foreign — but parseable — DDL:
    # same column set (the migration's only permitted read of it), yet
    # end_date carries a DEFAULT that exists nowhere in the эталон.
    cols = [row[1] for row in con.execute("PRAGMA table_info(items)")]
    body = ", ".join(
        "end_date TEXT NOT NULL DEFAULT '1200-01-01'"
        if c == "end_date"
        else f"{c} TEXT"
        for c in cols
    )
    con.execute("PRAGMA writable_schema=ON")
    cur = con.execute(
        "UPDATE sqlite_master SET sql = ? WHERE type='table' AND name='items'",
        (f"CREATE TABLE items ({body})",),
    )
    if cur.rowcount != 1:  # pragma: no cover - writable_schema refusal guard
        pytest.skip("writable_schema update not honoured by this SQLite build")
    con.commit()
    con.close()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db}")
    async with engine.connect() as conn:
        await _migrate_nullable_end_dates(conn)
        await conn.commit()
    await engine.dispose()

    con = sqlite3.connect(db)
    try:
        row = next(r for r in con.execute("PRAGMA table_info(items)") if r[1] == "end_date")
        assert row[3] == 0, "end_date stayed NOT NULL: stored text was used"
        assert row[4] is None, "the foreign DEFAULT survived: stored text was used"
        evil = list(con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'evil%'"))
        assert not evil
    finally:
        con.close()


@pytest.mark.asyncio
async def test_column_set_mismatch_is_refused(tmp_path):
    """A legacy table whose columns do not match the эталон is a штатный
    refusal — the table is left untouched, never rebuilt or dropped."""
    db = tmp_path / "game.db"
    ddl = _legacy_not_null_ddl("items")
    # Add an extra column: same shape plus a foreign field.
    ddl = ddl.replace("end_date TEXT NOT NULL", "end_date TEXT NOT NULL, evil_col TEXT", 1)
    if "evil_col" not in ddl:  # pragma: no cover - etalon DDL drift guard
        ddl = re.sub(r"(end_date\s+\w+(?:\(\d+\))? NOT NULL)", r"\1, evil_col TEXT", ddl, count=1)
    con = sqlite3.connect(db)
    con.execute(ddl)
    con.commit()
    con.close()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db}")
    async with engine.connect() as conn:
        with pytest.raises(ValueError, match="импорт отклонён"):
            await _migrate_nullable_end_dates(conn)
        await conn.rollback()
    await engine.dispose()

    # Table survives untouched, evil column still there.
    assert _end_date_notnull(str(db), "items") is True
    con = sqlite3.connect(db)
    try:
        cols = [row[1] for row in con.execute("PRAGMA table_info(items)")]
        assert "evil_col" in cols
    finally:
        con.close()
