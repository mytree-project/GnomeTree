"""Small OS boundary for local archive storage and exclusive process locks."""

import errno
import os
from pathlib import Path


def data_root():
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        return Path(local or Path.home() / "AppData" / "Local") / "gnometree"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "gnometree"


def private_defaults():
    if os.name != "nt":
        os.umask(0o077)


class ArchiveLock:
    """Hold an exclusive non-blocking lock until close; never unlink the lock file."""

    def __init__(self, path):
        self.file = Path(path).open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                # Windows permits locking a byte beyond EOF. All processes lock byte 0.
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or getattr(exc, "winerror", None) == 33:
                raise ValueError("To archiwum jest otwarte w innej instancji aplikacji.") from None
            raise
        except BaseException:
            self.file.close()
            raise

    def close(self):
        self.file.close()
