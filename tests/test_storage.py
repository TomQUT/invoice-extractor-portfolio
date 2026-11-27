"""CSV history store: tokens, history order and pruning (SQLite locally, PostgreSQL in CI)."""

from __future__ import annotations

from web.database import conversions
from web.storage import CsvStore


def add(store: CsvStore, filename: str, content: bytes = b"a,b\r\n") -> str:
    return store.add(filename, content, supplier="Fake Supplier", source_name=f"{filename}.pdf")


def test_round_trip_and_unknown_token(engine) -> None:
    store = CsvStore(engine)
    token = add(store, "1.csv", b"x,y\r\n")
    assert store.get(token) == ("1.csv", b"x,y\r\n")
    assert store.get("nope") is None


def test_data_survives_a_new_store_on_the_same_database(engine) -> None:
    token = add(CsvStore(engine), "1.csv")
    assert CsvStore(engine).get(token) == ("1.csv", b"a,b\r\n")


def test_recent_is_newest_first_and_limited(engine) -> None:
    store = CsvStore(engine)
    for number in range(5):
        add(store, f"{number}.csv")
    recent = store.recent(3)
    assert [item.filename for item in recent] == ["4.csv", "3.csv", "2.csv"]


def test_prune_removes_only_old_rows(engine) -> None:
    store = CsvStore(engine)
    old = add(store, "old.csv")
    new = add(store, "new.csv")
    with engine.begin() as connection:
        connection.execute(
            conversions.update()
            .where(conversions.c.token == old)
            .values(created_at="2000-01-01T00:00:00+00:00")
        )
    assert store.prune(keep_days=30) == 1
    assert store.get(old) is None
    assert store.get(new) is not None
