"""Back up the local SQLite database or prepare a separate restored copy."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import delete, update
from sqlalchemy.engine import URL

from .run_store import RunStore, checkpoints, runs
from .store import DataStore


def _copy(source: Path, destination: Path):
    source = source.resolve(strict=True)
    if not source.is_file():
        raise ValueError("SQLite database must be an existing file")
    with (
        closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as live,
        closing(sqlite3.connect(str(destination))) as replica,
    ):
        live.backup(replica)
        if replica.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite backup failed integrity check")


def backup(source: Path, destination: Path):
    destination = destination.absolute()
    with TemporaryDirectory(prefix="reading-copy-", dir=destination.parent) as work:
        replica = Path(work) / "db.sqlite"
        _copy(source, replica)
        destination.hardlink_to(replica)


def restore(source: Path, destination: Path, privacy_db: Path):
    """Copy an older snapshot and merge deletion markers from the latest available DB."""
    source = source.resolve(strict=True)
    privacy_db = privacy_db.resolve(strict=True)
    destination = destination.absolute()
    if source.samefile(privacy_db):
        raise ValueError("Use the latest database separately as the source for deletion markers")
    with closing(sqlite3.connect(f"{privacy_db.as_uri()}?mode=ro", uri=True)) as current:
        markers_by_owner = {}
        for owner, provider, kind, source_id in current.execute(
            "SELECT owner_id, provider, kind, source_id FROM source_tombstones",
        ):
            markers_by_owner.setdefault(owner, []).append((provider, kind, source_id))

    with TemporaryDirectory(prefix="reading-restore-", dir=destination.parent) as work:
        replica = Path(work) / "db.sqlite"
        _copy(source, replica)
        store = DataStore(URL.create("sqlite", database=str(replica)).render_as_string())
        try:
            store.initialize()
            runtime = RunStore(store.engine)
            runtime.initialize()
            store.on_annotation_change = runtime.invalidate
            store.on_topic_delete = runtime.delete_topic_history
            with store.engine.begin() as conn:
                conn.execute(delete(checkpoints))
                conn.execute(update(runs).where(runs.c.status.in_({"running", "queued", "waiting_user"})).values(
                    status="cancelled", active_key=None, lease_token=None, lease_until=None,
                    revision=runs.c.revision + 1,
                ))
            for owner, markers in markers_by_owner.items():
                store.apply_tombstones(owner, markers)
        finally:
            store.close()
        destination.hardlink_to(replica)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--privacy-db", type=Path, help="Prepare a restored copy with the latest deletion markers from this database.")
    options = parser.parse_args()
    if options.privacy_db:
        restore(options.source, options.destination, options.privacy_db)
    else:
        backup(options.source, options.destination)
