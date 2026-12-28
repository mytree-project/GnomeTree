import fcntl
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .i18n import gettext as tr


def data_root():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "gnometree"


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


MIGRATIONS = (
    "schema.sql", "002-person-sex.sql", "003-person-portrait.sql", "004-places.sql",
    "005-media-edit.sql", "006-event-timeline.sql", "007-media-document.sql",
    "008-annotation-page.sql", "009-mention-keys.sql", "010-patches.sql",
)


def migrate(connection, target=len(MIGRATIONS)):
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= target <= len(MIGRATIONS):
        raise ValueError(tr("Archiwum wymaga nowszej wersji GnomeTree."))
    for number, name in enumerate(MIGRATIONS[version:target], version + 1):
        script = Path(__file__).with_name(name).read_text()
        rebuilds_person = name == "003-person-portrait.sql"
        restore_foreign_keys = rebuilds_person and connection.execute("PRAGMA foreign_keys").fetchone()[0]
        if restore_foreign_keys:
            connection.commit()
            connection.execute("PRAGMA foreign_keys=OFF")
        try:
            connection.executescript(f"BEGIN IMMEDIATE;\n{script}\nPRAGMA user_version={number}; COMMIT;")
        except sqlite3.Error:
            connection.rollback()
            raise
        finally:
            if restore_foreign_keys:
                connection.execute("PRAGMA foreign_keys=ON")


class Database:
    """One writer process per archive. Nested actions share a single transaction."""

    def __init__(self, root=None):
        self.root = Path(root or data_root()).absolute()
        self.root.parent.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root.parent / (self.root.name + ".lock")).open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise ValueError(tr("To archiwum jest otwarte w innej instancji aplikacji.")) from None
        self.materialize_media = None
        self.rollback_actions = []
        self.commit_actions = []
        self.previous = self.root.with_name(self.root.name + ".restore-old")
        if self.previous.exists() and not self.root.exists():
            self.previous.rename(self.root)
        self.root.mkdir(mode=0o700, exist_ok=True)
        (self.root / "media").mkdir(mode=0o700, exist_ok=True)
        try:
            self.connect()
        except BaseException:
            self.close()
            raise

    def connect(self):
        self.db = sqlite3.connect(self.root / "archive.sqlite", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("casefold", 1, str.casefold, deterministic=True)
        self.db.execute("PRAGMA synchronous=EXTRA")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA trusted_schema=OFF")
        migrate(self.db)
        self.rolled_back = 0

    @property
    def revision(self):
        # SQLite counts all successful statements, even inside a rolled-back savepoint.
        return self.db, self.db.total_changes - self.rolled_back

    def close(self):
        if hasattr(self, "db"):
            self.db.close()
        self.lock.close()

    @contextmanager
    def atomic(self):
        before = self.revision[1]
        savepoint = f"op{len(self.rollback_actions)}"
        self.db.execute(f"SAVEPOINT {savepoint}")
        actions = []
        self.rollback_actions.append(actions)
        committed = []
        self.commit_actions.append(committed)
        try:
            yield
            self.db.execute(f"RELEASE {savepoint}")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute(f"ROLLBACK TO {savepoint}")
                self.db.execute(f"RELEASE {savepoint}")
            self.rolled_back = self.db.total_changes - before
            for undo in reversed(actions):
                undo()
            raise
        else:
            if len(self.rollback_actions) > 1:
                self.rollback_actions[-2].extend(actions)
                self.commit_actions[-2].extend(committed)
            else:
                for action in committed:
                    action()
        finally:
            self.rollback_actions.pop()
            self.commit_actions.pop()

    def after_commit(self, fn):
        self.commit_actions[-1].append(fn)

    def on_rollback(self, fn):
        """Undo an accompanying filesystem change if the encompassing edit fails."""
        self.rollback_actions[-1].append(fn)

    def rows(self, sql, args=()):
        return list(self.db.execute(sql, args))

    def one(self, sql, args=()):
        return self.db.execute(sql, args).fetchone()
