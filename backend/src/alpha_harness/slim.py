"""Keeping a small server volume from filling, before the app opens anything on it.

A full volume stops every save. Nearly all of it is the DuckDB catalog, which is a copy of
what BRAIN holds, so when space runs low it is rewritten smaller at startup: every Alpha and
every data field stays, and what can be fetched again goes (daily returns, BRAIN's own copy
of each Alpha's figures, and the search index, which startup rebuilds).

SQLite, with the sign-in, the tasks and their results, is never rewritten.
"""

import contextlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import duckdb
import structlog

from .config import Settings

log = structlog.get_logger(__name__)

#: The catalog is slimmed at startup once less than this share of the volume is free.
FREE_SHARE = 0.35
MEMORY = "400MB"
KEPT = ("alpha", "data_field", "data_set")


def storage(settings: Settings) -> dict[str, int]:
    """The volume's size and free space, and each file on it, in bytes."""
    disk = shutil.disk_usage(settings.data_dir)
    files = {
        str(p.relative_to(settings.data_dir)): p.stat().st_size
        for p in settings.data_dir.rglob("*")
        if p.is_file()
    }
    return {"total": disk.total, "free": disk.free, **files}


def start() -> None:
    """:func:`slim` in a process of its own: one that runs out of memory or time costs the room it
    would have made, not the app."""
    try:
        subprocess.run([sys.executable, "-m", "alpha_harness.slim"], check=False, timeout=240)
    except subprocess.TimeoutExpired:
        log.warning("storage.slim_timed_out")


def slim(settings: Settings) -> None:
    """Make room if the volume is short of it. Never stops the app from starting."""
    log.info("storage.before", **storage(settings))
    disk = shutil.disk_usage(settings.data_dir)
    path = settings.duckdb_path
    if disk.free < disk.total * FREE_SHARE and path.exists():
        try:
            with tempfile.TemporaryDirectory() as folder:
                _replace(path, _smaller(path, Path(folder)))
        except Exception:
            log.exception("storage.slim_failed")
    with contextlib.suppress(sqlite3.Error):
        _empty_wal(settings.sqlite_path)
    log.info("storage.after", **storage(settings))


def _smaller(path: Path, folder: Path) -> Path:
    """A smaller catalog, built in ``folder`` from a copy; the original is only read."""
    copy, made = folder / path.name, folder / "slim.duckdb"
    shutil.copyfile(path, copy)
    wal = path.with_name(f"{path.name}.wal")
    if wal.exists():
        shutil.copyfile(wal, folder / wal.name)
    with duckdb.connect(str(copy)) as conn:
        before = _counts(conn)
    with duckdb.connect() as conn:
        conn.execute(f"SET memory_limit = '{MEMORY}'")
        conn.execute(f"SET temp_directory = '{folder / 'spill'}'")
        conn.execute("SET threads = 2")
        conn.execute(f"ATTACH '{copy}' AS held")
        conn.execute("USE held")
        conn.execute("DROP SCHEMA IF EXISTS fts_main_field_search CASCADE")
        conn.execute("DROP TABLE IF EXISTS field_search")
        conn.execute("DELETE FROM alpha_pnl")
        # Both versions say a series is stored, so without this it would never be refetched.
        conn.execute("UPDATE alpha SET series_version = NULL, pnl_version = NULL, brain = NULL")
        # The same field in every market side by side compresses to a fraction.
        conn.execute(
            "CREATE TABLE sorted AS SELECT * FROM data_field "
            "ORDER BY field_id, region, delay, universe"
        )
        conn.execute("DROP TABLE data_field")
        conn.execute("ALTER TABLE sorted RENAME TO data_field")
        for column in ("field_id", "instrument_type", "region", "delay", "universe"):
            conn.execute(f"ALTER TABLE data_field ALTER COLUMN {column} SET NOT NULL")
        conn.execute("USE memory")
        conn.execute(f"ATTACH '{made}' AS made")
        conn.execute("COPY FROM DATABASE held TO made")
        conn.execute("CHECKPOINT made")
    with duckdb.connect(str(made), read_only=True) as conn:
        if _counts(conn) != before:
            raise RuntimeError("The smaller catalog does not hold the same rows; kept the old one.")
    if made.stat().st_size >= path.stat().st_size:
        raise RuntimeError("The catalog is already as small as it gets.")
    return made


def _counts(conn: duckdb.DuckDBPyConnection) -> list[int]:
    found = [conn.execute(f"SELECT count(*) FROM {t}").fetchone() for t in KEPT]  # noqa: S608
    return [int(row[0]) for row in found if row]


def _replace(path: Path, made: Path) -> None:
    """Put ``made`` in ``path``'s place: written beside it first when there is room."""
    wal = path.with_name(f"{path.name}.wal")
    beside = path.with_name(f"{path.name}.new")
    beside.unlink(missing_ok=True)
    roomy = shutil.disk_usage(path.parent).free > made.stat().st_size * 1.1
    if not roomy:
        wal.unlink(missing_ok=True)
        path.unlink()
    shutil.copyfile(made, beside)
    wal.unlink(missing_ok=True)
    beside.replace(path)


def _empty_wal(path: Path) -> None:
    """Fold SQLite's log into its file and give the log's space back."""
    if path.exists():
        with contextlib.closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


if __name__ == "__main__":
    slim(Settings())
