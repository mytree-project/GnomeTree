import argparse
import gettext
import os
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="GnomeTree — lokalne archiwum rodzinne")
    parser.add_argument(
        "--demo", action="store_true", help="otwórz tymczasowe archiwum fikcyjnej rodziny"
    )
    parser.add_argument("plik", nargs="?", type=Path, help="dokument .gtree do otwarcia")
    args = parser.parse_args()
    if args.demo and args.plik is not None:
        parser.error("--demo nie przyjmuje ścieżki dokumentu")
    gettext.textdomain("gnometree")
    os.umask(0o077)
    try:
        from .ui.application import Application
        from .ui.gtk import Adw
    except (ImportError, ValueError) as exc:
        parser.exit(1, f"Zainstaluj zależności GTK według README.md. {exc}\n")
    if Adw.get_major_version() == 1 and Adw.get_minor_version() < 5:
        parser.exit(1, "GnomeTree wymaga libadwaita w wersji co najmniej 1.5.\n")

    app = Application(args.demo)
    files = [str(args.plik.absolute())] if args.plik is not None else []
    return app.run([sys.argv[0], *files])


if __name__ == "__main__":
    sys.exit(main())
