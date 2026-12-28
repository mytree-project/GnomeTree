import logging
import os
import sqlite3
import tempfile
from collections import Counter
from functools import partial
from pathlib import Path
from zipfile import BadZipFile

from ..demo import populate
from ..documents import Documents, PatchFile, RecoveryRequired
from ..family import Family
from ..i18n import gettext as tr, set_language
from ..preferences import Preferences
from .gtk import Adw, Gdk, Gio, GLib, Gtk
from .patches import select_target, show_patch
from .widgets import ERRORS
from .window import Window


class Application(Adw.Application):
    def __init__(self, demo=False, *, preferences=None):
        super().__init__(
            application_id="io.github.saulgajda.GnomeTree" + (".Demo" if demo else ""),
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self.demo = demo
        self.preferences = preferences if preferences is not None else Preferences()
        set_language(self.preferences.values["language"])
        self.documents = None
        self.recent_menu = Gio.Menu()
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
                    raise ValueError(tr("Wybierz lokalny plik .gtree."))
                self.open_document(path)
            except ERRORS as exc:
                self.show_error(exc)

    def do_shutdown(self):
        if self.demo_store is not None:
            self.demo_store.close()
            self.demo_dir.cleanup()
        Adw.Application.do_shutdown(self)

    def open_document(self, filename=None, *, window=None):
        present = partial(self.present_document, window=window)
        try:
            if self.documents is None:
                self.documents = Documents()
                self.refresh_recent_menu()
            try:
                document = self.documents.open(filename)
            except PatchFile:
                target = window or self.get_active_window()
                if not isinstance(target, Window):
                    target = self.present_document(self.documents.open())
                    select_target(target, filename)
                elif target.document.path is None and not target.document.dirty:
                    select_target(target, filename)
                else:
                    show_patch(target, filename)
                return None
            except FileNotFoundError as exc:
                if filename is None:
                    raise
                raise ValueError(tr("Nie znaleziono pliku „{file}”.").format(file=filename)) from exc
            except (BadZipFile, KeyError) as exc:
                if filename is None:
                    raise
                raise ValueError(tr("Plik „{file}” nie zawiera poprawnego archiwum GnomeTree.").format(file=Path(filename).name)) from exc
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

    def remember_document(self, path):
        if path is None:
            return
        try:
            self.documents.remember_path(path)
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).exception(tr("Nie można zapisać historii dokumentów"))
            return
        self.refresh_recent_menu()

    def refresh_recent_menu(self):
        try:
            paths = self.documents.recent_paths()
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).exception(tr("Nie można odczytać historii dokumentów"))
            paths = []

        self.recent_menu.remove_all()
        if not paths:
            self.recent_menu.append(tr("Brak ostatnich dokumentów"), None)
        names = Counter(path.name for path in paths)
        for path in paths:
            label = path.name
            if names[path.name] > 1:
                label += f" · {path.parent}"
            label = os.fsencode(label).decode("utf-8", errors="replace").replace("_", "__")
            item = Gio.MenuItem.new(label, None)
            item.set_action_and_target_value("win.open-recent", GLib.Variant("ay", os.fsencode(path)))
            self.recent_menu.append_item(item)

    def present_document(self, document, *, window=None):
        if window is None:
            try:
                window = Window(self, document.store, document=document)
                window.present()
            except BaseException:
                document.release()
                raise
        else:
            window.replace_document(document)
        self.remember_document(document.path)
        return window

    def show_error(self, error, *, create_window=True, window=None):
        if window is None:
            window = self.get_active_window()
        if window is None and create_window and self.documents is not None:
            try:
                window = self.present_document(self.documents.open())
            except ERRORS:
                pass
        alert = Adw.AlertDialog(heading=tr("Nie można otworzyć dokumentu"), body=str(error))
        alert.add_response("close", tr("Zamknij"))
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
        title = str(source) if source else tr("Nowy dokument bez nazwy")
        body = (
            tr("Odzyskanie zapisze zmiany do tego pliku. Odrzucenie otworzy ostatnią zapisaną wersję.")
            if source else tr("Odzyskanie otworzy niezapisany dokument. Odrzucenie usunie jego kopię roboczą.")
        )
        prompt = Adw.AlertDialog(heading=tr("Odzyskać niezapisane zmiany?"), body=f"{title}\n\n{body}")
        prompt.add_response("later", tr("Później"))
        prompt.add_response("discard", tr("Odrzuć zmiany"))
        prompt.add_response("recover", tr("Odzyskaj i zapisz") if source else tr("Odzyskaj"))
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
