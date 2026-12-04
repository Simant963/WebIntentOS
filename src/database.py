import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import sleep

from flask import current_app, g

from .schema import MIGRATIONS


class WriteBusy(Exception):
    pass


def connect(path, timeout=5):
    db = sqlite3.connect(path, isolation_level=None, timeout=timeout)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        if db.in_transaction:
            db.rollback()
        raise


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = connect(path)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        with transaction(db):
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise RuntimeError(f"Unsupported database schema version {version}.")
            for migration in MIGRATIONS[version:]:
                pending = ""
                for line in migration.splitlines():
                    pending += line + "\n"
                    if sqlite3.complete_statement(pending):
                        db.execute(pending)
                        pending = ""
                if pending.strip():
                    raise RuntimeError("Incomplete database migration.")
            if version != len(MIGRATIONS):
                db.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
    finally:
        db.close()


@contextmanager
def request_transaction(db):
    gate = current_app.extensions["write_gate"]
    if not gate.acquire(timeout=0.006):
        raise WriteBusy()
    try:
        with transaction(db):
            yield
    finally:
        gate.release()


def is_busy_error(error):
    if isinstance(error, WriteBusy):
        return True
    code = getattr(error, "sqlite_errorcode", 0) or 0
    return (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def database():
    if "database" not in g:
        g.database = connect(current_app.config["DATABASE"], timeout=0)
    return g.database


def close_database(_error=None):
    db = g.pop("database", None)
    if db is not None:
        db.close()


def one(db, sql, parameters=()):
    for attempt in range(3):
        try:
            row = db.execute(sql, parameters).fetchone()
            return dict(row) if row is not None else None
        except sqlite3.OperationalError as error:
            # A second connection can briefly encounter WAL recovery on its first read.
            if getattr(error, "sqlite_errorcode", 0) != sqlite3.SQLITE_BUSY_RECOVERY or attempt == 2:
                raise
            sleep(0.001)


def many(db, sql, parameters=()):
    return [dict(row) for row in db.execute(sql, parameters)]
