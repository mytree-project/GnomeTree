"""Consistent snapshots and validated, staged whole-directory restores."""

import hashlib
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .database import MIGRATIONS, migrate
from .dates import GeneDate
from .media import managed_path


def outside(store, location):
    path = Path(location).resolve()
    root = store.root.resolve()
    lock = (store.root.parent / (store.root.name + ".lock")).resolve()
    if path == lock or path.is_relative_to(root):
        raise ValueError("Wybierz plik poza katalogiem danych aplikacji.")
    return path


def backup(store, destination):
    destination = outside(store, destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        tmp = Path(temp)
        db = sqlite3.connect(tmp / "archive.sqlite")
        try:
            store.db.backup(db)
            hashes = list(db.execute("SELECT digest FROM media"))
        finally:
            db.close()
        with ZipFile(tmp / "archive.zip", "w", ZIP_DEFLATED) as z:
            z.write(tmp / "archive.sqlite", "archive.sqlite")
            for (digest,) in hashes:
                z.write(managed_path(store.root, digest), f"media/{digest}")
        os.replace(tmp / "archive.zip", destination)


def restore(store, source):
    source = outside(store, source)
    with tempfile.TemporaryDirectory(dir=store.root.parent) as temp:
        stage = Path(temp) / "restored"
        (stage / "media").mkdir(parents=True)
        with ZipFile(source) as z:

            def unpack(member, path):
                with z.open(member) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)

            unpack("archive.sqlite", stage / "archive.sqlite")
            check = sqlite3.connect(stage / "archive.sqlite")
            try:
                check.execute("PRAGMA trusted_schema=OFF")
                version = check.execute("PRAGMA user_version").fetchone()[0]
                if not 1 <= version <= len(MIGRATIONS):
                    raise ValueError("Nieobsługiwana wersja kopii zapasowej.")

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
                        raise ValueError("Schemat kopii nie odpowiada archiwum GnomeTree.")
                finally:
                    expected.close()
                if (
                    check.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or check.execute("PRAGMA foreign_key_check").fetchone()
                ):
                    raise ValueError("Kopia zawiera niespójne dane.")
                check.row_factory = sqlite3.Row
                for row in check.execute("SELECT * FROM genealogical_date"):
                    GeneDate.from_row(row)
                migrate(check)
                for (digest,) in check.execute("SELECT digest FROM media"):
                    path = managed_path(stage, digest)
                    unpack("media/" + digest, path)
                    with path.open("rb") as f:
                        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                            raise ValueError("Suma kontrolna pliku nie zgadza się z kopią.")
            finally:
                check.close()
        # The previous directory is also the recovery point if power fails between renames.
        if store.previous.exists():
            shutil.rmtree(store.previous)
        store.db.close()
        try:
            store.root.rename(store.previous)
            stage.rename(store.root)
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
