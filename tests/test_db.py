"""Exercise the file-backed database shared by the worker and HTTP requests."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event

from storecloud.db import Database
from storecloud.storeapi import StoreApiError
from storecloud.sync import sync_freezers


def test_file_database_settings_on_separate_connections(tmp_path):
    db = Database(f"sqlite:///{tmp_path}/store.db")
    with db.engine.connect() as first, db.engine.connect() as second:
        for conn in (first, second):
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 30_000


def test_sync_commits_while_reader_holds_snapshot(tmp_path, api):
    db = Database(f"sqlite:///{tmp_path}/store.db")
    with ThreadPoolExecutor(max_workers=1) as pool, db.engine.connect() as reader:
        # Explicit BEGIN: sqlite3 does not always start a transaction for a SELECT.
        reader.exec_driver_sql("BEGIN")
        query = "SELECT count(*) FROM freezers"
        assert reader.exec_driver_sql(query).scalar_one() == 0
        assert pool.submit(sync_freezers, api, db).result(timeout=5) == 10
        assert reader.exec_driver_sql(query).scalar_one() == 0
        reader.rollback()
        assert reader.exec_driver_sql(query).scalar_one() == 10


def test_one_commit_per_sync_and_no_duplicate_readings(tmp_path, api, clock):
    url = f"sqlite:///{tmp_path}/store.db"
    db = Database(url)
    commits = []
    event.listen(db.engine, "commit", lambda conn: commits.append(1))
    assert sync_freezers(api, db) == 10
    assert len(commits) == 1
    clock.advance(10)
    sync_freezers(api, db)
    assert len(commits) == 2
    db.engine.dispose()
    reopened = Database(url)
    sync_freezers(api, reopened)
    assert all(len(reopened.readings(f.id, 10)) == 3 for f in reopened.freezers())


def test_failed_fetch_keeps_previous_snapshot(tmp_path, api, clock, monkeypatch):
    db = Database(f"sqlite:///{tmp_path}/store.db")
    sync_freezers(api, db)
    clock.advance(10)
    fetch = api.readings

    def fail_second(freezer_id, **kwargs):
        if freezer_id == "frys-02":
            raise StoreApiError(503, "store_down", "unavailable")
        return fetch(freezer_id, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(api, "readings", fail_second)
        with pytest.raises(StoreApiError, match="unavailable"):
            sync_freezers(api, db)
    assert len(db.readings("frys-01", 10)) == 1
    sync_freezers(api, db)
    assert len(db.readings("frys-01", 10)) == 3
