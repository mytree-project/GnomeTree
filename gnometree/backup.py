"""Consistent snapshots and validated, staged whole-directory restores."""

import hashlib
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .database import MIGRATIONS, migrate, sync_directory
from .dates import GeneDate
from .i18n import gettext as tr
from .media import MEDIA_DIGESTS, managed_path


def outside(store, location):
    path = Path(location).resolve()
    if path == store.root.parent / (store.root.name + ".lock") or path.is_relative_to(store.root):
        raise ValueError(tr("Wybierz plik poza katalogiem danych aplikacji."))
    return path


def backup(store, destination, *, before_replace=None):
    destination = outside(store, destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        tmp = Path(temp)
        db = sqlite3.connect(tmp / "archive.sqlite")
        try:
            store.db.backup(db)
            hashes = list(db.execute(MEDIA_DIGESTS))
        finally:
            db.close()
        with ZipFile(tmp / "archive.zip", "w", ZIP_DEFLATED) as z:
            z.write(tmp / "archive.sqlite", "archive.sqlite")
            for (digest,) in hashes:
                z.write(managed_path(store.root, digest), f"media/{digest}")
        snapshot = tmp / "archive.zip"
        with snapshot.open("rb") as stream:
            os.fsync(stream.fileno())
        if before_replace is not None:
            before_replace(snapshot)
        os.replace(snapshot, destination)
        sync_directory(destination.parent)


def restore(store, source):
    source = outside(store, source)
    with tempfile.TemporaryDirectory(dir=store.root.parent) as temp:
        stage = Path(temp) / "restored"
        (stage / "media").mkdir(parents=True)
        with ZipFile(source) as z:

            def unpack(member, path):
                with z.open(member) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                    dst.flush()
                    os.fsync(dst.fileno())

            unpack("archive.sqlite", stage / "archive.sqlite")
            check = sqlite3.connect(stage / "archive.sqlite")
            try:
                check.execute("PRAGMA trusted_schema=OFF")
                check.execute("PRAGMA synchronous=EXTRA")
                version = check.execute("PRAGMA user_version").fetchone()[0]
                if not 1 <= version <= len(MIGRATIONS):
                    raise ValueError(tr("Nieobsługiwana wersja kopii zapasowej."))

                def schema(conn):
                    return {
                        tuple(r)
                        for r in conn.execute(
                            "SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                        )
                    }

                expected = sqlite3.connect(":memory:")
                try:
                    migrate(expected, version)
                    if schema(check) != schema(expected):
                        raise ValueError(tr("Schemat kopii nie odpowiada archiwum GnomeTree."))
                finally:
                    expected.close()
                if (
                    check.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or check.execute("PRAGMA foreign_key_check").fetchone()
                ):
                    raise ValueError(tr("Kopia zawiera niespójne dane."))
                check.row_factory = sqlite3.Row
                for row in check.execute("SELECT * FROM genealogical_date"):
                    GeneDate.from_row(row)
                migrate(check)
                for (digest,) in check.execute(MEDIA_DIGESTS):
                    path = managed_path(stage, digest)
                    unpack("media/" + digest, path)
                    with path.open("rb") as f:
                        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                            raise ValueError(tr("Suma kontrolna pliku nie zgadza się z kopią."))
            finally:
                check.close()
        sync_directory(stage / "media")
        sync_directory(stage)
        # The previous directory is also the recovery point if power fails between renames.
        if store.previous.exists():
            shutil.rmtree(store.previous)
        store.db.close()
        try:
            store.root.rename(store.previous)
            sync_directory(store.root.parent)
            stage.rename(store.root)
            sync_directory(store.root.parent)
            sync_directory(stage.parent)
            store.connect()
        except BaseException:
            if store.previous.exists():
                if store.root.exists():
                    store.db.close()
                    store.root.rename(Path(temp) / "rejected")
                store.previous.rename(store.root)
            store.connect()
            raise
        shutil.rmtree(store.previous)
