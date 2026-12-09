"""Private working copies of .gtree files and recovery after an interrupted session."""

import fcntl
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from . import backup
from .database import data_root, sync_directory
from .family import Family


class DocumentBusy(ValueError):
    pass


def lock(path):
    stream = path.open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        stream.close()
        if isinstance(exc, BlockingIOError):
            raise DocumentBusy("Dokument jest otwarty w innej sesji GnomeTree.") from None
        raise
    return stream


def file_version(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


class Documents:
    def __init__(self, root=None):
        self.root = Path(root or data_root()).resolve()
        # Legacy restore can replace its whole archive directory.
        self.state = self.root.with_name(self.root.name + "-documents")
        self.sessions = self.state / "sessions"
        self.locks = self.state / "locks"
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in (self.sessions, self.locks):
            folder.mkdir(mode=0o700, exist_ok=True)
        sync_directory(self.state)
        sync_directory(self.state.parent)

    def path(self, filename, *, document=True):
        path = Path(filename).absolute()
        if document and path.suffix.lower() != ".gtree":
            raise ValueError("Wybierz nazwę pliku z rozszerzeniem .gtree.")
        path = path.resolve()
        if any(path.is_relative_to(directory) for directory in (self.root, self.state)) or (
            path == self.root.with_name(self.root.name + ".lock")
        ):
            raise ValueError("Wybierz plik poza katalogiem danych aplikacji.")
        return path

    def lock_file(self, path):
        key = hashlib.sha256(os.fsencode(path)).hexdigest()
        file_lock = lock(self.locks / key)
        try:
            for _folder, source in self.recoverable():
                if source == path:
                    raise DocumentBusy("Istnieje kopia robocza tego dokumentu. Wybierz Odzyskaj dokument…")
        except BaseException:
            file_lock.close()
            raise
        return file_lock

    def open(self, filename=None):
        path = self.path(filename) if filename is not None else None
        file_lock = self.lock_file(path) if path is not None else None
        folder = None
        session_lock = None
        store = None
        try:
            version = file_version(path) if path is not None else None
            folder = Path(tempfile.mkdtemp(prefix="document-", dir=self.sessions))
            session_lock = lock(folder / "session.lock")
            store = Family(folder / "archive")
            if path is not None:
                backup.restore(store, path)
                if file_version(path) != version:
                    raise ValueError("Plik zmienił się podczas otwierania. Otwórz go ponownie.")
            doc = Document(self, folder, store, session_lock, path, version, file_lock)
            doc.record(path, version)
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

    def recoverable(self):
        for folder in sorted(self.sessions.glob("document-*")):
            try:
                with lock(folder / "session.lock"):
                    path, _version = self.read_session(folder)
            except (DocumentBusy, FileNotFoundError, json.JSONDecodeError, KeyError):
                continue
            yield folder, path

    @staticmethod
    def read_session(folder):
        record = json.loads((folder / "session.json").read_text())
        return Path(record["source"]) if record["source"] is not None else None, record["version"]

    def recover(self, folder):
        session_lock = lock(folder / "session.lock")
        file_lock = None
        store = None
        try:
            path, version = self.read_session(folder)
            if path is not None:
                file_lock = self.lock_file(path)
            root = folder / "archive"
            candidate = root if root.exists() else root.with_name("archive.restore-old")
            if not (candidate / "archive.sqlite").is_file():
                raise ValueError("W kopii roboczej brakuje bazy danych.")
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

    def discard(self, folder):
        with lock(folder / "session.lock"):
            self.remove_session(folder)

    def remove_session(self, folder):
        (folder / "session.json").unlink(missing_ok=True)
        sync_directory(folder)
        shutil.rmtree(folder, ignore_errors=True)
        sync_directory(self.sessions)

    def import_legacy(self):
        with tempfile.TemporaryDirectory(dir=self.state) as temp:
            snapshot = Path(temp) / "legacy.gtree"
            legacy = Family(self.root)
            try:
                backup.backup(legacy, snapshot)
            finally:
                legacy.close()
            doc = self.open()
            try:
                backup.restore(doc.store, snapshot)
            except BaseException:
                doc.discard()
                raise
            return doc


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

    @property
    def revision(self):
        return self.store.db, self.store.db.total_changes

    @property
    def dirty(self):
        return self.revision != self.saved

    def record(self, path, version):
        record = {"source": str(path) if path is not None else None, "version": version}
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

    def save(self, filename=None):
        path = self.documents.path(filename) if filename is not None else self.path
        if path is None:
            raise ValueError("Wybierz plik dla nowego dokumentu.")
        switching = path != self.path
        file_lock = self.documents.lock_file(path) if switching else None
        try:
            expected = file_version(path) if switching else self.version

            def check_file():
                if file_version(path) != expected:
                    raise ValueError(
                        "Plik zmienił się poza GnomeTree. Użyj Zapisz jako…, aby zachować zmiany w innym pliku."
                    )

            check_file()
            backup.backup(self.store, path, before_replace=check_file)
            version = file_version(path)
            self.record(path, version)
            if switching:
                if self.file_lock is not None:
                    self.file_lock.close()
                self.file_lock, file_lock = file_lock, None
            self.path, self.version, self.saved = path, version, self.revision
        finally:
            if file_lock is not None:
                file_lock.close()

    def backup(self, filename):
        path = self.documents.path(filename, document=False)
        with self.documents.lock_file(path):
            backup.backup(self.store, path)

    def discard(self):
        self.documents.remove_session(self.folder)
        self.release()

    def release(self):
        """Close handles while leaving the working directory available for recovery."""
        self.store.close()
        if self.file_lock is not None:
            self.file_lock.close()
        self.session_lock.close()
