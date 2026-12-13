import argparse
import json
import sqlite3
import os
import sys
from pathlib import Path

from .i18n import gettext as tr, set_language
from .preferences import Preferences


def main():
    preferences = Preferences()
    language = preferences.values["language"]
    set_language(language)
    # GTK and libadwaita use their own catalogs for toolkit-provided controls.
    os.environ["LANGUAGE"] = language
    parser = argparse.ArgumentParser(description=tr("GnomeTree — lokalne archiwum rodzinne"))
    parser.add_argument(
        "--demo", action="store_true", help=tr("otwórz tymczasowe archiwum fikcyjnej rodziny")
    )
    parser.add_argument("file", metavar=tr("plik"), nargs="?", type=Path, help=tr("dokument .gtree do otwarcia"))
    maintenance = parser.add_mutually_exclusive_group()
    for flag, operation, description in (
        ("--archive-info", "info", "pokaż statystyki miejsca GTREE v2"),
        ("--verify-archive", "verify", "sprawdź pełną integralność GTREE v2"),
        ("--optimize-archive", "optimize", "odzyskaj wolne miejsce w zamkniętym dokumencie GTREE v2"),
    ):
        maintenance.add_argument(flag, dest="maintenance", action="store_const",
                                 const=operation, help=tr(description))
    args = parser.parse_args()
    if args.demo and args.file is not None:
        parser.error(tr("--demo nie przyjmuje ścieżki dokumentu"))
    os.umask(0o077)
    if args.maintenance:
        if args.file is None:
            parser.error(tr("Podaj ścieżkę dokumentu .gtree."))
        from .documents import Documents
        try:
            print(json.dumps(Documents().maintain_archive(args.file, args.maintenance),
                             indent=2, ensure_ascii=False))
        except (OSError, sqlite3.Error, ValueError) as exc:
            parser.exit(1, f"{exc}\n")
        return 0
    try:
        from .ui.application import Application
        from .ui.gtk import Adw
    except (ImportError, ValueError) as exc:
        parser.exit(1, tr("Zainstaluj zależności GTK według README.md. {error}").format(error=exc) + "\n")
    if Adw.get_major_version() == 1 and Adw.get_minor_version() < 5:
        parser.exit(1, tr("GnomeTree wymaga libadwaita w wersji co najmniej 1.5.") + "\n")

    app = Application(args.demo, preferences=preferences)
    files = [str(args.file.absolute())] if args.file is not None else []
    return app.run([sys.argv[0], *files])


if __name__ == "__main__":
    sys.exit(main())
