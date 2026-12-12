"""Experimental GTREE v2 writer. Callers must hold the document lock."""

import hashlib
import os
import sqlite3
import tempfile
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .backup import outside, validate_snapshot
from .database import sync_directory
from .media import MEDIA_DIGESTS, managed_path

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
    return rows[0]


def _add(db, root, digest):
    checksum = hashlib.sha256()
    with managed_path(root, digest).open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        db.execute("INSERT INTO media_objects VALUES (?, ?)", (digest, size))
        for index, block in enumerate(iter(lambda: stream.read(CHUNK), b"")):
            checksum.update(block)
            db.execute("INSERT INTO media_chunks VALUES (?, ?, ?)", (digest, index, block))
        if stream.tell() != size or checksum.hexdigest() != digest:
            raise ValueError("Media checksum mismatch")


def _write(db, store, snapshot, required, expected):
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=EXTRA")
    db.execute("BEGIN IMMEDIATE")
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
        _add(db, store.root, digest)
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


def verify(path):
    """Check container integrity and content hashes, returning its revision token."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        document, revision, checksum = _identity(db)
        if (db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
                or db.execute("PRAGMA foreign_key_check").fetchone()):
            raise ValueError("Inconsistent GTREE container")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "archive.sqlite"
            with db.blobopen("database_snapshot", "data", 1, readonly=True) as blob, path.open("xb") as dst:
                digest = hashlib.sha256()
                while block := blob.read(CHUNK):
                    digest.update(block)
                    dst.write(block)
                if digest.hexdigest() != checksum:
                    raise ValueError("Snapshot checksum mismatch")
            with closing(sqlite3.connect(path)) as inner:
                validate_snapshot(inner)
                required = {key for key, in inner.execute(MEDIA_DIGESTS)}
        for key, size in db.execute("SELECT digest, size FROM media_objects"):
            if key not in required:
                raise ValueError("Unexpected media object")
            required.remove(key)
            digest = hashlib.sha256()
            parts = db.execute("SELECT part, data FROM media_chunks WHERE digest=? ORDER BY part", (key,))
            for index, (part, data) in enumerate(parts):
                if index != part or len(data) != min(size, CHUNK):
                    raise ValueError("Invalid media chunk")
                digest.update(data)
                size -= len(data)
            if size or digest.hexdigest() != key:
                raise ValueError("Media checksum mismatch")
        if required:
            raise ValueError("Missing media object")
        return document, revision


def save(store, destination, *, expected=None):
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
            token = _write(db, store, snapshot, required, expected)
        if expected is None:
            verify(target)
            # Publish atomically without replacing an existing document.
            os.link(target, destination)
            sync_directory(destination.parent)
        return token
