"""Back up, check and restore the NetWatch database.

    python -m backend.tools.database backup [--to FOLDER] [--keep N]
    python -m backend.tools.database verify FILE
    python -m backend.tools.database restore FILE

``backup`` is safe while NetWatch runs. ``restore`` needs NetWatch stopped, and
first saves the current database next to it, so a restore can itself be undone.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy.engine import make_url

from backend.core.config import settings
from backend.core.instance_lock import AlreadyRunningError, InstanceLock
from backend.database.migrations import SCHEMA_VERSION

# Only files with this exact name are ever pruned.
_BACKUP_NAME = re.compile(r"netwatch-\d{8}-\d{6}\.db")
_REQUIRED_TABLES = {"system_metrics", "network_metrics", "latency_metrics", "alerts", "devices"}
# SQLite keeps recent writes in these files beside the database.
_SIDE_FILES = ("", "-wal", "-shm")


class BackupError(RuntimeError):
    """Something the operator has to act on."""


def database_file() -> Path:
    url = make_url(settings.DATABASE_URL)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise BackupError("This tool handles SQLite files only. Use your database's own backup tool.")
    return Path(url.database)


def _open_read_only(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri()
    if not uri.startswith("file:///"):
        # A network share gives file://server/share, but SQLite reads the first part
        # as a host name and refuses it. The server belongs to the path.
        uri = uri.replace("file://", "file:////", 1)
    return sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=10.0)


def _copy(source: Path, target: Path) -> None:
    """Consistent copy, also of a database in use. ``target`` appears only when complete."""
    partial = target.with_name(f"{target.name}.partial")
    partial.unlink(missing_ok=True)
    try:
        with closing(_open_read_only(source)) as src, closing(sqlite3.connect(partial)) as dst:
            src.backup(dst)
            # A plain file: no -wal or -shm beside it to lose when it is moved.
            dst.execute("PRAGMA journal_mode = DELETE")
        verify(partial)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def verify(path: Path) -> dict[str, int]:
    """Check that ``path`` is an intact NetWatch database. Returns rows per table."""
    if not path.is_file():
        raise BackupError(f"No such file: {path}")
    try:
        with closing(_open_read_only(path)) as conn:
            problem = conn.execute("PRAGMA integrity_check(1)").fetchone()[0]
            if problem != "ok":
                raise BackupError(f"{path} is damaged: {problem}")
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            missing = _REQUIRED_TABLES - tables
            if missing:
                raise BackupError(f"{path} is not a NetWatch database. Missing: {', '.join(sorted(missing))}")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise BackupError(f"{path} was written by a newer NetWatch. Update NetWatch first.")
            return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in sorted(_REQUIRED_TABLES)}
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"{path} cannot be read: {exc}") from exc


def backup(folder: Optional[Path] = None, keep: Optional[int] = None) -> Path:
    """Write a checked backup, then remove the oldest ones beyond ``keep``."""
    source = database_file()
    if not source.is_file():
        raise BackupError(f"There is no database at {source} yet.")
    if keep is not None and keep < 1:
        raise BackupError("--keep must be at least 1.")
    folder = folder or source.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    needed = sum(f.stat().st_size for f in (source, Path(f"{source}-wal")) if f.exists())
    if shutil.disk_usage(folder).free < needed * 1.1:
        raise BackupError(f"Not enough free space in {folder} for {needed / 1e6:.0f} MB.")

    target = folder / f"netwatch-{datetime.now():%Y%m%d-%H%M%S}.db"
    if target.exists():
        raise BackupError(f"{target} already exists.")
    _copy(source, target)
    if keep is not None:
        # The timestamp in the name sorts by age.
        ours = sorted(f for f in folder.iterdir() if f.is_file() and _BACKUP_NAME.fullmatch(f.name))
        for old in ours[:-keep]:
            old.unlink()
    return target


def restore(path: Path) -> Optional[Path]:
    """Replace the database with ``path``. Returns where the previous one was saved."""
    target = database_file()
    if path.resolve() == target.resolve():
        raise BackupError("That file is the current database.")
    verify(path)
    try:
        with InstanceLock():
            return _replace(target, path)
    except AlreadyRunningError as exc:
        raise BackupError(f"{exc} Restoring under a running NetWatch would corrupt the database.") from exc


def _exists(database: Path) -> bool:
    """Also true when only a log is left, which SQLite would apply to the next file here."""
    return any(os.path.exists(f"{database}{suffix}") for suffix in _SIDE_FILES)


def _unused_name(target: Path) -> Path:
    """Where to keep the replaced database. Never the name of an earlier one."""
    stem = f"netwatch-before-restore-{datetime.now():%Y%m%d-%H%M%S}"
    candidate, number = target.with_name(f"{stem}.db"), 1
    while _exists(candidate):
        number += 1
        candidate = target.with_name(f"{stem}-{number}.db")
    return candidate


def _move_with_side_files(source: Path, target: Path) -> None:
    for suffix in _SIDE_FILES:
        if os.path.exists(f"{source}{suffix}"):
            os.replace(f"{source}{suffix}", f"{target}{suffix}")


def _replace(target: Path, path: Path) -> Optional[Path]:
    incoming = target.with_name(f"{target.name}.incoming")
    incoming.unlink(missing_ok=True)
    _copy(path, incoming)

    saved: Optional[Path] = None
    if _exists(target):
        saved = _unused_name(target)
    try:
        if saved:
            # Moved, not copied through SQLite: a damaged database is kept too, and its
            # log belongs to it. Left behind, that log would corrupt the restored file.
            _move_with_side_files(target, saved)
        os.replace(incoming, target)
    except OSError:
        if saved:
            _move_with_side_files(saved, target)
        incoming.unlink(missing_ok=True)
        raise
    return saved


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.tools.database", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("backup", help="save a copy; safe while NetWatch runs")
    cmd.add_argument("--to", type=Path, help="folder for backups (default: 'backups' beside the database)")
    cmd.add_argument("--keep", type=int, help="keep only this many of the newest backups")
    commands.add_parser("verify", help="check a backup").add_argument("file", type=Path)
    commands.add_parser("restore", help="replace the database; stop NetWatch first").add_argument("file", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "backup":
            target = backup(args.to, args.keep)
            print(f"Backup saved and checked: {target} ({target.stat().st_size / 1e6:.1f} MB)")
        elif args.command == "verify":
            rows = verify(args.file)
            print(f"{args.file} is intact. Rows: " + ", ".join(f"{t} {n}" for t, n in rows.items()))
        else:
            saved = restore(args.file)
            print(f"Restored {args.file}.")
            if saved and not saved.exists():
                print(f"There was no database, only a leftover log. It was moved to {saved}-wal.")
            elif saved:
                print(f"The previous database was kept as {saved}. Delete it once everything works.")
    except (BackupError, OSError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
