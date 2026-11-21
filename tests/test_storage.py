"""SQLite CSV store: tokens, history order and pruning."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from web.storage import CsvStore


def add(store: CsvStore, filename: str, content: bytes = b"a,b\r\n") -> str:
    return store.add(filename, content, supplier="Fake Supplier", source_name=f"{filename}.pdf")


def test_round_trip_and_unknown_token(tmp_path: Path) -> None:
    store = CsvStore(tmp_path / "nested" / "invoices.db")
    token = add(store, "1.csv", b"x,y\r\n")
    assert store.get(token) == ("1.csv", b"x,y\r\n")
    assert store.get("nope") is None


def test_data_survives_a_new_store_on_the_same_file(tmp_path: Path) -> None:
    path = tmp_path / "invoices.db"
    token = add(CsvStore(path), "1.csv")
    assert CsvStore(path).get(token) == ("1.csv", b"a,b\r\n")


def test_recent_is_newest_first_and_limited(tmp_path: Path) -> None:
    store = CsvStore(tmp_path / "invoices.db")
    for number in range(5):
        add(store, f"{number}.csv")
    recent = store.recent(3)
    assert [item.filename for item in recent] == ["4.csv", "3.csv", "2.csv"]


def test_prune_removes_only_old_rows(tmp_path: Path) -> None:
    path = tmp_path / "invoices.db"
    store = CsvStore(path)
    old = add(store, "old.csv")
    new = add(store, "new.csv")
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "UPDATE conversions SET created_at = '2000-01-01T00:00:00+00:00' WHERE token = ?",
            (old,),
        )
    assert store.prune(keep_days=30) == 1
    assert store.get(old) is None
    assert store.get(new) is not None
