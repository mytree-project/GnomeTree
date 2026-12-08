import argparse
import gettext
import sys
import tempfile
from pathlib import Path

from .demo import populate
from .family import Family
from .platform_support import private_defaults


def main():
    parser = argparse.ArgumentParser(description="GnomeTree — lokalne archiwum rodzinne")
    parser.add_argument(
        "--demo", action="store_true", help="otwórz tymczasowe archiwum fikcyjnej rodziny"
    )
    args = parser.parse_args()
    gettext.textdomain("gnometree")
    private_defaults()
    try:
        from .ui.gtk import Adw, Gdk, Gio, Gtk
        from .ui.window import Window
    except (ImportError, ValueError) as exc:
        parser.exit(1, f"Zainstaluj zależności GTK według README.md. {exc}\n")
    if Adw.get_major_version() == 1 and Adw.get_minor_version() < 5:
        parser.exit(1, "GnomeTree wymaga libadwaita w wersji co najmniej 1.5.\n")
    tmp = tempfile.TemporaryDirectory(prefix="gnometree-demo-") if args.demo else None
    store = None
    app = Adw.Application(
        application_id="io.github.saulgajda.GnomeTree" + (".Demo" if args.demo else "")
    )
    quit_action = Gio.SimpleAction.new("quit", None)
    quit_action.connect("activate", lambda *_: app.quit())
    app.add_action(quit_action)
    app.set_accels_for_action("app.quit", ["<Primary>q"])
    failed = False

    def activate(application):
        nonlocal store, failed
        if application.get_active_window():
            application.get_active_window().present()
            return
        try:
            store = Family(Path(tmp.name) / "archive" if tmp else None)
            if args.demo:
                populate(store)
            css = Gtk.CssProvider()
            css.load_from_path(str(Path(__file__).with_name("ui") / "style.css"))
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            window = Window(application, store, args.demo)
            window.present()
        except Exception as exc:
            print(f"Nie można otworzyć archiwum GnomeTree: {exc}", file=sys.stderr)
            failed = True
            application.quit()

    app.connect("activate", activate)
    try:
        result = app.run([sys.argv[0]])
        return 1 if failed else result
    finally:
        if store:
            store.close()
        if tmp:
            tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
