"""Copies the state of the freezers and their new readings from the store API into the database."""
from datetime import UTC, datetime

from storecloud.db import Database
from storecloud.storeapi import StoreApi


def sync_freezers(api: StoreApi, db: Database) -> int:
    """One pass over all freezers. Returns the number of freezers read."""
    freezers = api.freezers()
    latest = db.latest_reading_times()
    readings = {}
    for state in freezers:
        newest = latest.get(state.id)
        since = datetime.fromtimestamp(newest, UTC) if newest is not None else None
        batch = api.readings(state.id, since=since, limit=1000)
        readings[state.id] = [row for row in batch if newest is None or row.ts.timestamp() > newest]
    db.save_snapshot(freezers, readings)
    return len(freezers)
