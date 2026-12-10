import tempfile
from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile

from ..demo import populate
from ..documents import Documents
from ..family import Family
from .gtk import Adw, Gdk, Gio, Gtk
from .widgets import Dialog, ERRORS, box, button, confirm, label
from .window import Window


class Application(Adw.Application):
    def __init__(self, demo=False):
        super().__init__(
            application_id="io.github.saulgajda.GnomeTree" + (".Demo" if demo else ""),
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self.demo = demo
        self.documents = None
        self.demo_store = None
        self.demo_dir = None

    @property
    def has_legacy_archive(self):
        root = self.documents.root
        return any((folder / "archive.sqlite").is_file() for folder in (
            root, root.with_name(root.name + ".restore-old")
        ))

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        close = Gio.SimpleAction.new("quit", None)
        def close_active(*_args):
            window = self.get_active_window()
            if window is not None:
                window.close()

        close.connect("activate", close_active)
        self.add_action(close)
        self.set_accels_for_action("app.quit", ["<Primary>q", "<Primary>w"])
        for action, keys in (
            ("save", "<Primary>s"), ("save-as", "<Primary><Shift>s"), ("open", "<Primary>o"),
            ("new", "<Primary>n"),
        ):
            self.set_accels_for_action("win." + action, [keys])

    def do_activate(self):
        if self.get_active_window() is not None:
            self.get_active_window().present()
        elif self.demo:
            self.demo_dir = tempfile.TemporaryDirectory(prefix="gnometree-demo-")
            self.demo_store = Family(Path(self.demo_dir.name) / "archive")
            populate(self.demo_store)
            Window(self, self.demo_store, demo=True).present()
        else:
            window = self.open_document()
            if window is not None and next(self.documents.recoverable(), None) is not None:
                self.show_recovery(window)

    def do_open(self, files, _count, _hint):
        if self.demo:
            self.activate()
            return
        for file in files:
            try:
                path = file.get_path()
                if path is None:
                    raise ValueError("Wybierz lokalny plik .gtree.")
                self.open_document(path)
            except ERRORS as exc:
                self.show_error(exc)

    def do_shutdown(self):
        if self.demo_store is not None:
            self.demo_store.close()
            self.demo_dir.cleanup()
        Adw.Application.do_shutdown(self)

    def open_document(self, filename=None):
        try:
            if self.documents is None:
                self.documents = Documents()
            try:
                document = self.documents.open(filename)
            except (BadZipFile, KeyError) as exc:
                if filename is None:
                    raise
                raise ValueError(f"Plik „{Path(filename).name}” nie zawiera poprawnego archiwum GnomeTree.") from exc
            return self.present_document(document)
        except ERRORS as exc:
            self.show_error(exc, create_window=filename is not None)
            return None

    def present_document(self, document):
        try:
            window = Window(self, document.store, document=document)
            window.present()
        except BaseException:
            document.release()
            raise
        return window

    def show_error(self, error, *, create_window=True):
        window = self.get_active_window()
        if window is None and create_window and self.documents is not None:
            try:
                window = self.present_document(self.documents.open())
            except ERRORS:
                pass
        alert = Adw.AlertDialog(heading="Nie można otworzyć dokumentu", body=str(error))
        alert.add_response("close", "Zamknij")
        alert.set_close_response("close")
        if window is None:
            window = Adw.ApplicationWindow(application=self, title="GnomeTree")
            window.present()
        alert.present(window)

    def open_legacy(self):
        self.get_active_window().guarded(lambda: self.present_document(self.documents.import_legacy()))

    def show_recovery(self, window):
        picker = Dialog(window, "Odzyskaj dokument", 540, 350, "Zamknij")

        def recover(folder):
            self.present_document(self.documents.recover(folder))
            picker.close()

        def discard(folder, row):
            self.documents.discard(folder)
            picker.body.remove(row)

        sessions = list(self.documents.recoverable())
        if not sessions:
            picker.body.append(label("Brak dokumentów do odzyskania."))
        for folder, source in sessions:
            row = box(False)
            title = str(source) if source else "Nowy dokument bez nazwy"
            try:
                updated = datetime.fromtimestamp((folder / "archive" / "archive.sqlite").stat().st_mtime)
            except FileNotFoundError:
                updated = None
            if updated is not None:
                title += f"\n{updated:%Y-%m-%d %H:%M:%S}"
            caption = label(title, wrap=True)
            caption.set_hexpand(True)
            row.append(caption)
            row.append(button("Odzyskaj", lambda f=folder: window.guarded(lambda: recover(f))))
            row.append(button("Odrzuć…", lambda f=folder, r=row: confirm(
                window, "Odrzucić kopię roboczą?", "Niezapisane zmiany zostaną usunięte.",
                "Odrzuć", lambda: discard(f, r),
            )))
            picker.body.append(row)
        picker.open()
