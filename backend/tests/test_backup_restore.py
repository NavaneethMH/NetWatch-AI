"""Backup and restore, always on temporary databases."""
import os
import sqlite3
import threading
from pathlib import Path

import pytest

from backend.core.config import settings
from backend.core.instance_lock import InstanceLock
from backend.database import migrations
from backend.database.session import Base
from backend.tools import database as tool
from sqlalchemy import create_engine


def _write(path, message):
    conn = sqlite3.connect(path)
    with conn:
        conn.execute(
            "INSERT INTO devices (ip_address, interface_name, first_seen, first_seen_utc, last_seen, "
            "last_seen_utc, status, missed_scan_count) VALUES (?, 'x', 1, 'x', 1, 'x', 'ONLINE', 0)", (message,))
    conn.close()


def _read(path):
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute("SELECT ip_address FROM devices ORDER BY id")]
    finally:
        conn.close()


@pytest.fixture
def live(tmp_path, monkeypatch):
    """The configured database, in WAL mode with one row."""
    path = tmp_path / "data" / "netwatch.db"
    path.parent.mkdir()
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.close()
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{path.as_posix()}")
    _write(path, "first")
    return path


def test_round_trip(live):
    saved = tool.backup()
    assert saved.parent == live.parent / "backups"
    _write(live, "after the backup")
    previous = tool.restore(saved)
    assert _read(live) == ["first"]
    assert _read(previous) == ["first", "after the backup"], "the replaced database is kept"
    tool.restore(previous)
    assert _read(live) == ["first", "after the backup"], "and can be put back"


def test_backup_includes_writes_still_in_the_log(live):
    """Copying the file alone would lose these."""
    conn = sqlite3.connect(live)
    conn.execute("SELECT * FROM devices").fetchall()  # an open reader keeps the log in place
    _write(live, "only in the log")
    saved = tool.backup()
    assert _read(saved) == ["first", "only in the log"]
    conn.close()


def test_backup_while_being_written_is_consistent(live):
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            _write(live, "busy")

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        saved = tool.backup()
    finally:
        stop.set()
        thread.join()
    tool.verify(saved)
    assert _read(saved)[0] == "first"


def test_restore_is_refused_while_netwatch_runs(live, capsys):
    saved = tool.backup()
    with InstanceLock():
        assert tool.main(["restore", str(saved)]) == 1
    assert "Stop it first" in capsys.readouterr().err
    assert _read(live) == ["first"]


def test_old_log_is_not_applied_to_the_restored_file(live):
    saved = tool.backup()
    holder = sqlite3.connect(live)
    _write(live, "later")
    holder.close()
    for suffix in ("-wal", "-shm"):
        (live.parent / f"{live.name}{suffix}").write_bytes(b"left over from a crash")
    tool.restore(saved)
    assert not (live.parent / f"{live.name}-wal").exists()
    assert _read(live) == ["first"]


def test_log_left_without_its_database_is_moved_aside(live, capsys):
    """Someone deletes the damaged file but not its log, then restores."""
    saved = tool.backup()
    holder = sqlite3.connect(live)
    holder.execute("SELECT * FROM devices").fetchall()  # an open reader keeps the log in place
    for i in range(50):
        _write(live, f"must not come back {i}")
    log = (live.parent / f"{live.name}-wal").read_bytes()
    holder.close()
    for suffix in ("", "-wal", "-shm"):
        (live.parent / f"{live.name}{suffix}").unlink(missing_ok=True)
    (live.parent / f"{live.name}-wal").write_bytes(log)
    assert tool.main(["restore", str(saved)]) == 0
    assert "only a leftover log" in capsys.readouterr().out
    assert _read(live) == ["first"]
    tool.verify(live)


def test_every_replaced_database_is_kept(live, monkeypatch):
    class Frozen(tool.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1)

    saved = tool.backup()
    _write(live, "original")
    monkeypatch.setattr(tool, "datetime", Frozen)
    first = tool.restore(saved)
    second = tool.restore(saved)
    assert first != second
    assert _read(first) == ["first", "original"]
    assert _read(second) == ["first"]


@pytest.mark.skipif(os.name != "nt", reason="Windows share names")
def test_network_share(live):
    drive, rest = os.path.splitdrive(str(live.parent))
    share = Path(rf"\\localhost\{drive[0]}$") / rest.lstrip("\\")
    if not os.access(share, os.W_OK):
        pytest.skip("this account cannot use the administrative share")
    saved = tool.backup(share / "on a share")
    assert tool.verify(saved)["devices"] == 1
    _write(live, "later")
    tool.restore(saved)
    assert _read(live) == ["first"]


@pytest.mark.parametrize("content, message", [
    (b"this is not a database, only text" * 40, "cannot be read"),
    (b"", "not a NetWatch database"),
])
def test_unusable_files_are_never_restored(live, tmp_path, capsys, content, message):
    bad = tmp_path / "bad.db"
    bad.write_bytes(content)
    assert tool.main(["restore", str(bad)]) == 1
    assert message in capsys.readouterr().err
    assert _read(live) == ["first"]


def test_damaged_backup_is_detected(live):
    for i in range(400):
        _write(live, f"row {i} " + "x" * 200)
    saved = tool.backup()
    data = bytearray(saved.read_bytes())
    middle = len(data) // 2
    data[middle:middle + 8192] = b"\xff" * 8192
    saved.write_bytes(data)
    with pytest.raises(tool.BackupError):
        tool.verify(saved)


def test_backup_from_a_newer_version_is_refused(live):
    saved = tool.backup()
    conn = sqlite3.connect(saved)
    conn.execute(f"PRAGMA user_version = {migrations.SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(tool.BackupError, match="newer NetWatch"):
        tool.restore(saved)


def test_failed_swap_puts_the_old_database_back(live, monkeypatch):
    saved = tool.backup()
    real = tool.os.replace

    def replace(source, target):
        if str(source).endswith(".incoming") and str(target) == str(live):
            raise PermissionError("in use")
        real(source, target)

    monkeypatch.setattr(tool.os, "replace", replace)
    with pytest.raises(PermissionError):
        tool.restore(saved)
    assert _read(live) == ["first"]
    assert not list(live.parent.glob("*.incoming"))


def test_pruning_touches_only_its_own_files(live):
    folder = live.parent / "backups"
    folder.mkdir()
    foreign = ["netwatch-backup-20261216.db", "netwatch-20260101-000000.db.old", "notes.txt", "netwatch.db"]
    old = [f"netwatch-2026010{i}-000000.db" for i in range(1, 5)]
    for name in foreign + old:
        (folder / name).write_text("x")
    newest = tool.backup(keep=2)
    assert {f.name for f in folder.iterdir()} == {*foreign, old[-1], newest.name}


def test_mistakes_are_explained(live, capsys, monkeypatch):
    assert tool.main(["verify", str(live.parent / "missing.db")]) == 1
    assert tool.main(["restore", str(live)]) == 1
    assert tool.main(["backup", "--keep", "0"]) == 1
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://db/netwatch")
    assert tool.main(["backup"]) == 1
    errors = capsys.readouterr().err
    for text in ("No such file", "is the current database", "at least 1", "SQLite files only"):
        assert text in errors
    assert "Traceback" not in errors


# ─── An explicitly named database ──────────────────────────────────────────────

def _second_database(tmp_path, message):
    path = tmp_path / "other" / "netwatch.db"
    path.parent.mkdir()
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()
    _write(path, message)
    return path


def test_a_named_database_is_backed_up_instead_of_the_configured_one(live, tmp_path, capsys):
    other = _second_database(tmp_path, "other")
    assert tool.main(["--database", str(other), "backup", "--to", str(tmp_path / "saved")]) == 0
    printed = capsys.readouterr().out
    assert f"Database: {other} (named with --database)" in printed
    saved = next((tmp_path / "saved").glob("netwatch-*.db"))
    assert _read(saved) == ["other"]


def test_a_named_database_is_the_only_one_a_restore_replaces(live, tmp_path):
    other = _second_database(tmp_path, "other")
    saved = tool.backup()  # holds "first", from the configured database
    tool.restore(saved, database=other)
    assert _read(other) == ["first"], "the named database was replaced"
    assert _read(live) == ["first"], "the configured database was not touched"


def test_a_restore_of_a_named_database_respects_the_lock_on_that_database(live, tmp_path, capsys):
    other = _second_database(tmp_path, "other")
    saved = tool.backup()
    with InstanceLock(f"{other}.lock"):
        assert tool.main(["--database", str(other), "restore", str(saved)]) == 1
    assert "Stop it first" in capsys.readouterr().err
    assert _read(other) == ["other"]


def test_the_tool_prints_the_database_before_a_backup(live, tmp_path, capsys):
    assert tool.main(["backup", "--to", str(tmp_path / "saved")]) == 0
    first_line = capsys.readouterr().out.splitlines()[0]
    assert first_line.startswith("Database: ") and first_line.endswith(f"({settings.DATABASE_ROLE} database)")
