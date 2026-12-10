import tempfile
from pathlib import Path
from zipfile import BadZipFile

from ..demo import populate
from ..documents import Documents, RecoveryRequired
from ..family import Family
from .gtk import Adw, Gdk, Gio, Gtk
from .widgets import ERRORS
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
            if window is not None:
                self.offer_recovery(iter(self.documents.recoverable()), window)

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

    def open_document(self, filename=None, *, window=None):
        present = self.present_document if window is None else window.replace_document
        try:
            if self.documents is None:
                self.documents = Documents()
            try:
                document = self.documents.open(filename)
            except (BadZipFile, KeyError) as exc:
                if filename is None:
                    raise
                raise ValueError(f"Plik „{Path(filename).name}” nie zawiera poprawnego archiwum GnomeTree.") from exc
            return present(document)
        except RecoveryRequired as recovery:
            parent = window if window is not None else self.get_active_window()
            temporary = not isinstance(parent, Window)
            if temporary:
                parent = Adw.ApplicationWindow(
                    application=self, title="GnomeTree", default_width=560, default_height=320,
                )
                parent.present()
            self.offer_recovery(
                iter([(recovery.folder, recovery.path)]), parent, temporary=temporary, present=present,
            )
            return None
        except ERRORS as exc:
            self.show_error(exc, create_window=filename is not None, window=window)
            return None

    def present_document(self, document):
        try:
            window = Window(self, document.store, document=document)
            window.present()
        except BaseException:
            document.release()
            raise
        return window

    def show_error(self, error, *, create_window=True, window=None):
        if window is None:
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

    def offer_recovery(self, sessions, parent, *, temporary=False, present=None):
        if present is None:
            present = self.present_document
        candidate = next(sessions, None)
        if candidate is None:
            if temporary:
                parent.destroy()
            return
        folder, source = candidate
        title = str(source) if source else "Nowy dokument bez nazwy"
        body = (
            "Odzyskanie zapisze zmiany do tego pliku. Odrzucenie otworzy ostatnią zapisaną wersję."
            if source else "Odzyskanie otworzy niezapisany dokument. Odrzucenie usunie jego kopię roboczą."
        )
        prompt = Adw.AlertDialog(heading="Odzyskać niezapisane zmiany?", body=f"{title}\n\n{body}")
        prompt.add_response("later", "Później")
        prompt.add_response("discard", "Odrzuć zmiany")
        prompt.add_response("recover", "Odzyskaj i zapisz" if source else "Odzyskaj")
        prompt.set_default_response("later")
        prompt.set_close_response("later")
        prompt.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        prompt.set_response_appearance("recover", Adw.ResponseAppearance.SUGGESTED)

        def respond(_dialog, response):
            window = parent
            try:
                if response == "recover":
                    window = present(self.documents.recover(folder))
                    if source is not None:
                        window.save_document()
                elif response == "discard":
                    document = self.documents.reopen_saved(folder)
                    if document is not None:
                        window = present(document)
            except ERRORS as exc:
                self.show_error(exc, create_window=False, window=window)
                return
            if temporary and window is not parent:
                parent.destroy()
            self.offer_recovery(
                sessions, window, temporary=temporary and window is parent, present=present,
            )

        prompt.connect("response", respond)
        prompt.present(parent)
