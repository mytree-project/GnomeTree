"""GTREE v2 reader and incremental writer. Callers must hold the document lock."""

import hashlib
import os
import sqlite3
import tempfile
import uuid
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from .backup import outside, validate_snapshot
from .database import sync_directory
from .media import MEDIA_DIGESTS, managed_path, resolve_media
from .i18n import gettext as tr

APPLICATION_ID = int.from_bytes(b"GTRE", "big")
CHUNK = 1024 * 1024
SCHEMA = (
    """CREATE TABLE manifest (
        id INTEGER PRIMARY KEY CHECK(id=1), document TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision>0), created TEXT NOT NULL,
        saved TEXT NOT NULL, snapshot_hash TEXT NOT NULL)""",
    """CREATE TABLE database_snapshot (
        id INTEGER PRIMARY KEY CHECK(id=1), data BLOB NOT NULL)""",
    """CREATE TABLE media_objects (
        digest TEXT PRIMARY KEY NOT NULL, size INTEGER NOT NULL CHECK(size>=0))""",
    """CREATE TABLE media_chunks (
        digest TEXT NOT NULL REFERENCES media_objects ON DELETE CASCADE,
        part INTEGER NOT NULL, data BLOB NOT NULL,
        PRIMARY KEY(digest, part))""",
)


def _identity(db):
    if db.execute("PRAGMA application_id").fetchone() != (APPLICATION_ID,):
        raise ValueError("Invalid GTREE application ID")
    if db.execute("PRAGMA user_version").fetchone() != (2,):
        raise ValueError("Unsupported GTREE version")
    definitions = db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")
    if {sql for sql, in definitions} != set(SCHEMA):
        raise ValueError("Invalid GTREE schema")
    rows = db.execute("SELECT document, revision, snapshot_hash FROM manifest").fetchall()
    if len(rows) != 1:
        raise ValueError("Invalid GTREE manifest")
    document, revision, checksum = rows[0]
    if (not isinstance(document, str) or str(uuid.UUID(document)) != document
            or type(revision) is not int or revision < 1
            or not isinstance(checksum, str) or len(checksum) != 64):
        raise ValueError("Invalid GTREE manifest")
    return rows[0]


def _add(db, store, digest):
    checksum = hashlib.sha256()
    with resolve_media(store, digest).open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        db.execute("INSERT INTO media_objects VALUES (?, ?)", (digest, size))
        for index, block in enumerate(iter(lambda: stream.read(CHUNK), b"")):
            checksum.update(block)
            db.execute("INSERT INTO media_chunks VALUES (?, ?, ?)", (digest, index, block))
        if stream.tell() != size or checksum.hexdigest() != digest:
            raise ValueError("Media checksum mismatch")


def _write(db, store, snapshot, required, expected):
    if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
        raise ValueError("Expected rollback journal")
    now = datetime.now(timezone.utc).isoformat()
    with snapshot.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    if expected is None:
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.execute("PRAGMA user_version=2")
        for statement in SCHEMA:
            db.execute(statement)
        document, revision = str(uuid.uuid4()), 1
        db.execute("INSERT INTO manifest VALUES (1,?,?,?,?,?)",
                   (document, revision, now, now, checksum))
        existing = set()
    else:
        document, revision, previous = _identity(db)
        if (document, revision) != expected:
            raise ValueError("GTREE revision changed")
        existing = {key for key, in db.execute("SELECT digest FROM media_objects")}
        if previous == checksum and existing == required:
            return expected
        revision += 1
        db.execute("UPDATE manifest SET revision=?, saved=?, snapshot_hash=?",
                   (revision, now, checksum))

    for digest in sorted(required - existing):
        _add(db, store, digest)
    db.executemany("DELETE FROM media_objects WHERE digest=?",
                   ((key,) for key in existing - required))
    size = snapshot.stat().st_size
    if size > db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH) - 128:
        raise ValueError("Genealogy snapshot exceeds SQLite BLOB limit")
    db.execute("INSERT OR REPLACE INTO database_snapshot VALUES (1, zeroblob(?))", (size,))
    with db.blobopen("database_snapshot", "data", 1) as blob, snapshot.open("rb") as src:
        while block := src.read(CHUNK):
            blob.write(block)
    return document, revision


def is_sqlite(path):
    with path.open("rb") as stream:
        return stream.read(16) == b"SQLite format 3\0"


def identity(path, *, recover=False):
    mode = "rw" if recover else "ro"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        return _identity(db)


def archive_stats(path):
    uri = path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        document, revision, _ = _identity(db)
        page_size, = db.execute("PRAGMA page_size").fetchone()
        pages, = db.execute("PRAGMA page_count").fetchone()
        free, = db.execute("PRAGMA freelist_count").fetchone()
        count, size = db.execute("SELECT count(*), coalesce(sum(size), 0) FROM media_objects").fetchone()
        return {
            "document": document, "revision": revision, "archive_bytes": pages * page_size,
            "free_page_bytes": free * page_size, "media_count": count, "media_bytes": size,
        }


def vacuum_into(path, target):
    uri = path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _identity(db)
        db.execute("VACUUM INTO ?", (str(target),))
    target.chmod(0o600)
    verify(target)
    with target.open("rb") as stream:
        os.fsync(stream.fileno())



def verify(path, stage=None, *, deferred_media=False):
    """Validate the snapshot and media index, and check media bytes unless deferred."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        document, revision, checksum = _identity(db)
        if ((not deferred_media and db.execute("PRAGMA integrity_check").fetchone() != ("ok",))
                or db.execute("PRAGMA foreign_key_check").fetchone()):
            raise ValueError("Inconsistent GTREE container")
        with (tempfile.TemporaryDirectory() if stage is None else nullcontext(stage)) as temp:
            path = Path(temp) / "archive.sqlite"
            with db.blobopen("database_snapshot", "data", 1, readonly=True) as blob, path.open("xb") as dst:
                digest = hashlib.sha256()
                while block := blob.read(CHUNK):
                    digest.update(block)
                    dst.write(block)
                if digest.hexdigest() != checksum:
                    raise ValueError("Snapshot checksum mismatch")
                dst.flush()
                os.fsync(dst.fileno())
            with closing(sqlite3.connect(path)) as inner:
                validate_snapshot(inner)
                required = {key for key, in inner.execute(MEDIA_DIGESTS)}
        for key, size in db.execute("SELECT digest, size FROM media_objects"):
            if key not in required or type(size) is not int:
                raise ValueError("Unexpected media object")
            required.remove(key)
            if deferred_media:
                continue
            output = managed_path(stage, key).open("xb") if stage is not None else nullcontext()
            with output as dst:
                _read_media(db, key, size, dst)
        if required:
            raise ValueError("Missing media object")
        return document, revision


def unpack_snapshot(path, stage):
    verify(path, stage, deferred_media=True)


def extract_media(path, digest, output):
    uri = path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _identity(db)
        row = db.execute("SELECT size FROM media_objects WHERE digest=?", (digest,)).fetchone()
        if row is None or type(row[0]) is not int:
            raise ValueError(tr("Brak medium w zapisanym dokumencie."))
        _read_media(db, digest, row[0], output)


def _read_media(db, key, size, dst):
    digest = hashlib.sha256()
    parts = db.execute(
        "SELECT rowid, part, length(data), typeof(data) FROM media_chunks "
        "WHERE digest=? ORDER BY part", (key,)
    )
    for index, (rowid, part, length, kind) in enumerate(parts):
        if index != part or kind != "blob" or not size or length != min(size, CHUNK):
            raise ValueError("Invalid media chunk")
        with db.blobopen("media_chunks", "data", rowid, readonly=True) as blob:
            data = blob.read()
        digest.update(data)
        size -= length
        if dst is not None:
            dst.write(data)
    if size or digest.hexdigest() != key:
        raise ValueError("Media checksum mismatch")
    if dst is not None:
        dst.flush()
        os.fsync(dst.fileno())


def save(store, destination, *, expected=None, check_file=None, before_commit=None, before_replace=None):
    """Create exclusively or update using the token from a previous save."""
    destination = outside(store, destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        snapshot = Path(temp) / "archive.sqlite"
        with closing(sqlite3.connect(snapshot)) as inner:
            store.db.backup(inner)
            required = {key for key, in inner.execute(MEDIA_DIGESTS)}
        target = Path(temp) / "new.gtree" if expected is None else destination
        mode = "rwc" if expected is None else "rw"
        with closing(sqlite3.connect(target.as_uri() + "?mode=" + mode, uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=EXTRA")
            db.execute("BEGIN IMMEDIATE")
            if expected and check_file:
                check_file()
            token = _write(db, store, snapshot, required, expected)
            if expected and before_commit:
                before_commit(_identity(db))
        if expected is None:
            verify(target)
            if before_replace:
                before_replace(target)
                os.replace(target, destination)
            else:
                os.link(target, destination)
            sync_directory(destination.parent)
        return token
