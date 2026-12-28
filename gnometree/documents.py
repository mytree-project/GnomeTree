"""Private working copies of .gtree files and recovery after an interrupted session."""

import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from . import backup, container_v2 as v2
from .database import data_root, sync_directory
from .family import Family
from .i18n import gettext as tr
from .media import managed_path, media_in_use

MEDIA_CACHE_BYTES = 256 * 1024**2


class PatchFile(ValueError):
    """Route marked snapshots to review without opening a working session."""


class DocumentBusy(ValueError):
    pass


class RecoveryRequired(DocumentBusy):
    def __init__(self, folder, path):
        super().__init__(tr("Istnieje kopia robocza z niezapisanymi zmianami tego dokumentu."))
        self.folder, self.path = folder, path


def lock(path):
    stream = path.open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        stream.close()
        if isinstance(exc, BlockingIOError):
            raise DocumentBusy(tr("Dokument jest otwarty w innej sesji GnomeTree.")) from None
        raise
    return stream


def file_version(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def archive_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_destination(path, expected):
    if file_version(path) != expected:
        raise ValueError(
            tr("Plik zmienił się poza GnomeTree. Użyj Zapisz jako…, aby zachować zmiany w innym pliku.")
        )
    if any(Path(str(path) + suffix).exists() for suffix in ("-journal", "-wal", "-shm")):
        raise ValueError(tr("Przy pliku znajduje się dziennik SQLite. Wybierz inną nazwę."))


class Documents:
    def __init__(self, root=None):
        self.root = Path(root or data_root()).resolve()
        self.state = self.root.with_name(self.root.name + "-documents")
        self.sessions = self.state / "sessions"
        self.locks = self.state / "locks"
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in (self.sessions, self.locks):
            folder.mkdir(mode=0o700, exist_ok=True)
        sync_directory(self.state)
        sync_directory(self.state.parent)

    def recent_paths(self):
        history = self.state / "recent.sqlite"
        if not history.exists():
            return []
        with closing(sqlite3.connect(history)) as db:
            rows = db.execute("SELECT path FROM recent ORDER BY position DESC LIMIT 5")
            return [Path(os.fsdecode(path)) for path, in rows]

    def remember_path(self, path):
        with closing(sqlite3.connect(self.state / "recent.sqlite")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS recent (
                    position INTEGER PRIMARY KEY,
                    path BLOB NOT NULL UNIQUE
                )
            """)
            db.execute("INSERT OR REPLACE INTO recent (path) VALUES (?)", (os.fsencode(path),))
            db.execute("""
                DELETE FROM recent WHERE position NOT IN (
                    SELECT position FROM recent ORDER BY position DESC LIMIT 5
                )
            """)

    def path(self, filename):
        path = Path(filename).absolute()
        if path.suffix.lower() != ".gtree":
            raise ValueError(tr("Wybierz nazwę pliku z rozszerzeniem .gtree."))
        path = path.resolve()
        if any(path.is_relative_to(directory) for directory in (self.root, self.state)) or (
            path == self.root.with_name(self.root.name + ".lock")
        ):
            raise ValueError(tr("Wybierz plik poza katalogiem danych aplikacji."))
        return path

    def lock_file(self, path):
        key = hashlib.sha256(os.fsencode(path)).hexdigest()
        file_lock = lock(self.locks / key)
        try:
            for folder, source in self.recoverable(path):
                raise RecoveryRequired(folder, source)
        except BaseException:
            file_lock.close()
            raise
        return file_lock

    def export_demo(self, store, filename):
        self.export_snapshot(store, filename)

    def export_snapshot(self, store, filename):
        path = self.path(filename)
        with self.lock_file(path):
            expected = file_version(path)
            check_destination(path, expected)
            v2.save(store, path, before_replace=lambda snapshot: check_destination(path, expected))

    def maintain_archive(self, filename, operation):
        path = self.path(filename)
        with self.lock_file(path):
            version = file_version(path)
            if version is None:
                raise FileNotFoundError(path)
            check_destination(path, version)
            if operation == "verify":
                document, revision = v2.verify(path)
                check_destination(path, version)
                return {"document": document, "revision": revision, "integrity": "ok"}
            before = v2.archive_stats(path)
            if operation == "info":
                check_destination(path, version)
                return before
            if operation != "optimize":
                raise ValueError(f"Unknown archive maintenance operation: {operation}")
            with tempfile.TemporaryDirectory(dir=path.parent) as temp:
                target = Path(temp) / "optimized.gtree"
                v2.vacuum_into(path, target)
                after = v2.archive_stats(target)
                check_destination(path, version)
                os.replace(target, path)
                sync_directory(path.parent)
                return {"before": before, "after": after}

    def open(self, filename=None):
        path = self.path(filename) if filename is not None else None
        file_lock = self.lock_file(path) if path is not None else None
        return self.open_locked(path, file_lock)

    def open_locked(self, path, file_lock):
        folder = None
        session_lock = None
        store = None
        try:
            version = file_version(path) if path is not None else None
            folder = Path(tempfile.mkdtemp(prefix="document-", dir=self.sessions))
            session_lock = lock(folder / "session.lock")
            store = Family(folder / "archive")
            if path is not None:
                if v2.is_sqlite(path):
                    if Path(str(path) + "-journal").exists():
                        v2.identity(path, recover=True)
                        version = file_version(path)
                    backup.restore(store, path, v2.unpack_snapshot)
                else:
                    backup.restore(store, path)
                if file_version(path) != version:
                    raise ValueError(tr("Plik zmienił się podczas otwierania. Otwórz go ponownie."))
            if store.one("SELECT 1 FROM patch_info"):
                raise PatchFile(tr("Ten plik zawiera patch."))
            doc = Document(self, folder, store, session_lock, path, version, file_lock)
            doc.record(path, version, archive_digest(store.root / "archive.sqlite"))
            sync_directory(self.sessions)
            return doc
        except BaseException:
            if store is not None:
                store.close()
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
            if session_lock is not None:
                session_lock.close()
            if file_lock is not None:
                file_lock.close()
            raise

    def recoverable(self, source=None):
        for folder in sorted(self.sessions.glob("document-*")):
            try:
                with lock(folder / "session.lock"):
                    path, _, saved = self.read_session(folder)
                    if source is not None and path != source:
                        continue
                    if saved is not None and self.is_saved(folder, saved):
                        self.remove_session(folder)
                        continue
            except (DocumentBusy, FileNotFoundError, json.JSONDecodeError, KeyError):
                continue
            yield folder, path

    @staticmethod
    def read_session(folder):
        record = json.loads((folder / "session.json").read_text())
        pending = record.get("pending")
        if pending is not None:
            target = Path(pending["source"])
            try:
                version = file_version(target)
            except OSError:
                version = None
            # A rename changes ctime. The other fields identify the staged archive.
            if version is not None and "manifest" in pending:
                try:
                    if (version[:2] == pending["inode"]
                            and list(v2.identity(target)) == pending["manifest"]
                            and file_version(target) == version):
                        return target, version, pending["saved_archive"]
                except (OSError, sqlite3.Error, ValueError):
                    pass
            elif version is not None and version[:-1] == pending["snapshot"]:
                return target, version, pending["saved_archive"]
        path = Path(record["source"]) if record["source"] is not None else None
        return path, record["version"], record.get("saved_archive")

    @staticmethod
    def is_saved(folder, saved):
        path = folder / "archive" / "archive.sqlite"
        try:
            # Opening the database rolls back an interrupted SQLite transaction first.
            with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db:
                db.execute("PRAGMA user_version").fetchone()
            return archive_digest(path) == saved
        except (sqlite3.Error, OSError):
            return False

    def recover(self, folder):
        session_lock = lock(folder / "session.lock")
        file_lock = None
        store = None
        try:
            path, version, _ = self.read_session(folder)
            if path is not None:
                file_lock = self.lock_file(path)
            root = folder / "archive"
            candidate = root if root.exists() else root.with_name("archive.restore-old")
            if not (candidate / "archive.sqlite").is_file():
                raise ValueError(tr("W kopii roboczej brakuje bazy danych."))
            store = Family(root)
            doc = Document(self, folder, store, session_lock, path, version, file_lock)
            doc.saved = None
            return doc
        except BaseException:
            if store is not None:
                store.close()
            if file_lock is not None:
                file_lock.close()
            session_lock.close()
            raise

    def reopen_saved(self, folder):
        with lock(folder / "session.lock"):
            path, _, _ = self.read_session(folder)
            if path is None:
                self.remove_session(folder)
                return None
            # Preserve the old working copy until the selected file has passed validation.
            doc = self.open_locked(path, self.lock_file(path))
            try:
                self.remove_session(folder)
            except BaseException:
                doc.discard()
                raise
            return doc

    def remove_session(self, folder):
        (folder / "session.json").unlink(missing_ok=True)
        sync_directory(folder)
        shutil.rmtree(folder, ignore_errors=True)
        sync_directory(self.sessions)


class Document:
    def __init__(self, documents, folder, store, session_lock, path, version, file_lock):
        self.documents = documents
        self.folder = folder
        self.store = store
        self.session_lock = session_lock
        self.path = path
        self.version = version
        self.file_lock = file_lock
        self.saved = self.revision
        if path is not None and path.is_file() and v2.is_sqlite(path):
            self.store.materialize_media = self.materialize_media

    def materialize_media(self, digest):
        path = managed_path(self.folder / "cache", digest)
        if path.is_file():
            os.utime(path, None)
            self.prune_media_cache(path)
            return path
        if self.path is None or file_version(self.path) != self.version:
            raise ValueError(tr("Plik źródłowy mediów zmienił się poza GnomeTree."))
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            try:
                v2.extract_media(self.path, digest, output)
                if file_version(self.path) != self.version:
                    raise ValueError(tr("Plik źródłowy mediów zmienił się poza GnomeTree."))
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
        self.prune_media_cache(path)
        return path

    def prune_media_cache(self, current):
        entries = [
            (entry.stat(), entry) for entry in current.parent.iterdir()
            if entry.is_file()
        ]
        total = sum(info.st_size for info, _ in entries)
        for info, entry in sorted(entries, key=lambda pair: pair[0].st_mtime_ns):
            if total <= MEDIA_CACHE_BYTES:
                break
            if entry != current and entry not in media_in_use:
                entry.unlink()
                shutil.rmtree(entry.parent / ".thumbnails" / entry.name, ignore_errors=True)
                total -= info.st_size

    @property
    def revision(self):
        return self.store.revision

    @property
    def dirty(self):
        return self.revision != self.saved

    def record(self, path, version, digest, *, pending=None):
        record = {
            "source": str(path) if path is not None else None,
            "version": version,
            "saved_archive": digest,
        }
        if pending is not None:
            record["pending"] = pending
        fd, filename = tempfile.mkstemp(dir=self.folder)
        temp = Path(filename)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(record, stream)
                stream.flush()
                os.fsync(stream.fileno())
            temp.replace(self.folder / "session.json")
            sync_directory(self.folder)
        finally:
            temp.unlink(missing_ok=True)

    def migration_backup(self):
        """Suggest an unused sibling name. Creation is exclusive even after the dialog."""
        if self.path is None:
            return None
        check_destination(self.path, self.version)
        if v2.is_sqlite(self.path):
            return None
        index = 1
        while True:
            suffix = "" if index == 1 else f"-{index}"
            candidate = self.path.with_name(f"{self.path.stem}-v1{suffix}.gtree")
            if not os.path.lexists(candidate):
                return candidate
            index += 1

    def _preserve_original(self, destination):
        with self.documents.lock_file(destination):
            check_destination(destination, None)
            with self.path.open("rb") as source, destination.open("xb") as copy:
                try:
                    shutil.copyfileobj(source, copy, length=1024 * 1024)
                    copy.flush()
                    os.fsync(copy.fileno())
                except BaseException:
                    destination.unlink(missing_ok=True)
                    raise
            sync_directory(destination.parent)

    def save(self, filename=None, *, migration_backup=None):
        path = self.documents.path(filename) if filename is not None else self.path
        if path is None:
            raise ValueError(tr("Wybierz plik dla nowego dokumentu."))
        switching = path != self.path
        migrating = migration_backup is not None
        if migrating and (switching or migration_backup != self.migration_backup()):
            raise ValueError(tr("Nie można utworzyć wskazanej kopii. Ponów zapis."))
        file_lock = self.documents.lock_file(path) if switching else None
        try:
            expected = file_version(path) if switching else self.version

            def check_file():
                if switching or migrating:
                    check_destination(path, expected)
                elif file_version(path) != expected:
                    raise ValueError(
                        tr("Plik zmienił się poza GnomeTree. Użyj Zapisz jako…, aby zachować zmiany w innym pliku.")
                    )

            check_file()
            if not switching and not migrating and not self.dirty:
                return
            digest = archive_digest(self.store.root / "archive.sqlite")

            def prepare_replace(snapshot):
                if migrating:
                    check_file()
                    self._preserve_original(migration_backup)
                source, saved_version, saved_digest = self.documents.read_session(self.folder)
                self.record(source, saved_version, saved_digest, pending={
                    "source": str(path),
                    "snapshot": file_version(snapshot)[:-1],
                    "saved_archive": digest,
                })
                check_file()

            def prepare_commit(manifest):
                source, saved_version, saved_digest = self.documents.read_session(self.folder)
                self.record(source, saved_version, saved_digest, pending={
                    "source": str(path),
                    "inode": expected[:2],
                    "manifest": manifest,
                    "saved_archive": digest,
                })
                if (file_version(path) or [])[:2] != expected[:2]:
                    raise ValueError(tr("Plik zmienił się podczas otwierania. Otwórz go ponownie."))

            if switching or migrating:
                v2.save(self.store, path, before_replace=prepare_replace)
            elif v2.is_sqlite(path):
                token = v2.identity(path)[:2]
                v2.save(self.store, path, expected=token, check_file=check_file,
                        before_commit=prepare_commit)
            else:
                backup.backup(self.store, path, before_replace=prepare_replace)
            version = file_version(path)
            if switching:
                if self.file_lock is not None:
                    self.file_lock.close()
                self.file_lock, file_lock = file_lock, None
            self.path, self.version, self.saved = path, version, self.revision
            if switching or migrating:
                self.store.materialize_media = self.materialize_media
            self.record(path, version, digest)
        finally:
            if file_lock is not None:
                file_lock.close()

    def discard(self):
        self.documents.remove_session(self.folder)
        self.release()

    def release(self):
        """Close handles while leaving the working directory available for recovery."""
        self.store.close()
        if self.file_lock is not None:
            self.file_lock.close()
        self.session_lock.close()
