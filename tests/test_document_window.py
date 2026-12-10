import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from gnometree.documents import Documents
from tests.test_desktop import DISPLAY, click, pump


@unittest.skipUnless(DISPLAY, "Wymaga GTK 4, libadwaita, Popplera i wyświetlacza")
class DocumentWindowTests(unittest.TestCase):
    def setUp(self):
        from gnometree.ui.application import Application
        from gnometree.ui.gtk import Gio, Gtk

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        environment = patch.dict(os.environ, {"XDG_DATA_HOME": str(root)})
        environment.start()
        self.addCleanup(environment.stop)
        Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
        self.app = Application()
        self.app.set_application_id("io.github.saulgajda.GnomeTree.Test." + self._testMethodName)
        self.app.set_flags(self.app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.path = root / "rodzina.gtree"

    def tearDown(self):
        for window in self.app.get_windows():
            if getattr(window, "document", None) is not None:
                window.document.release()
            window.destroy()
        pump()

    def test_save_action_and_close_with_cancel_then_save(self):
        self.app.activate()
        pump()
        window = self.app.get_active_window()
        window.store.save_person("Jan")
        window.changed()
        self.assertIn("●", window.get_title())
        self.assertEqual(self.app.get_accels_for_action("win.save"), ["<Control>s"])

        def select(_window, _title, callback, save, *, finished):
            self.assertTrue(save)
            finished()
            callback(self.path)

        with patch("gnometree.ui.window.choose_file", side_effect=select):
            window.lookup_action("save").activate(None)
        self.assertTrue(self.path.is_file())
        self.assertNotIn("●", window.get_title())
        window.store.save_person("Maria")
        window.changed()
        window.close()
        pump()
        self.assertIsNotNone(window.close_prompt)
        click(window.close_prompt, "Anuluj")
        pump()
        self.assertTrue(window.document.dirty)
        self.assertTrue(window.get_visible())
        window.close()
        pump()
        click(window.close_prompt, "Zapisz")
        pump()
        self.assertFalse(window.get_visible())
        doc = self.app.documents.open(self.path)
        self.assertEqual(len(doc.store.people()), 2)
        doc.discard()

    def test_open_document_and_discard_changes(self):
        from gnometree.ui.gtk import Gio

        documents = Documents()
        doc = documents.open()
        doc.store.save_person("Jan")
        doc.save(self.path)
        doc.discard()
        saved = self.path.read_bytes()

        self.app.open([Gio.File.new_for_path(str(self.path))], "")
        pump()
        window = self.app.get_active_window()
        self.assertIn(self.path.name, window.get_title())
        window.store.save_person("Maria")
        window.changed()
        window.close()
        pump()
        click(window.close_prompt, "Odrzuć zmiany")
        pump()
        self.assertFalse(window.get_visible())
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(list(documents.recoverable()), [])

    def test_open_incomplete_gtree_explains_the_error_and_keeps_the_current_document(self):
        from gnometree.ui.gtk import Gio

        self.app.activate()
        pump()
        window = self.app.get_active_window()
        document = window.document
        with ZipFile(self.path, "w") as archive:
            archive.writestr("test.txt", "Brak bazy archiwum.")
        self.app.open([Gio.File.new_for_path(str(self.path))], "")
        pump()

        error = window.get_visible_dialog()
        self.assertEqual(error.get_heading(), "Nie można otworzyć dokumentu")
        self.assertIn(self.path.name, error.get_body())
        self.assertIn("nie zawiera poprawnego archiwum GnomeTree", error.get_body())
        self.assertIs(window.document, document)

    def test_closing_unnamed_document_offers_save_as(self):
        self.app.activate()
        pump()
        window = self.app.get_active_window()
        window.store.save_person("Jan")
        window.changed()
        window.close()
        pump()

        with patch("gnometree.ui.window.choose_file") as chooser:
            click(window.close_prompt, "Zapisz")
            pump()
            chooser.assert_called_once()
            _window, title, save, _saving = chooser.call_args.args
            self.assertEqual(title, "Zapisz jako…")
            chooser.call_args.kwargs["finished"]()
            self.assertTrue(window.get_visible())
            self.assertTrue(window.document.dirty)
            save(self.path)
            pump()

        self.assertFalse(window.get_visible())
        self.assertTrue(self.path.is_file())

    def interrupted_document(self):
        documents = Documents()
        doc = documents.open()
        doc.store.save_person("Jan")
        doc.save(self.path)
        saved = self.path.read_bytes()
        doc.store.save_person("Maria")
        doc.release()
        return documents, saved

    def test_startup_offers_recovery_and_saves_the_named_document_after_consent(self):
        documents, saved = self.interrupted_document()

        self.app.activate()
        pump()
        blank = self.app.get_active_window()
        prompt = blank.get_visible_dialog()
        self.assertIn(str(self.path), prompt.get_body())
        self.assertEqual(self.path.read_bytes(), saved)
        click(prompt, "Odzyskaj i zapisz")
        recovered = next(w for w in self.app.get_windows() if w is not blank)
        self.assertFalse(recovered.document.dirty)
        self.assertEqual(len(recovered.store.people()), 2)
        self.assertNotEqual(self.path.read_bytes(), saved)
        recovered.close()
        blank.close()
        pump()
        self.assertEqual(list(documents.recoverable()), [])
        doc = documents.open(self.path)
        self.assertEqual(len(doc.store.people()), 2)
        doc.discard()

    def test_open_named_document_can_defer_and_then_discard_recovery(self):
        from gnometree.ui.gtk import Gio

        documents, saved = self.interrupted_document()
        file = Gio.File.new_for_path(str(self.path))
        self.app.open([file], "")
        pump()
        host = self.app.get_active_window()
        self.assertIn(str(self.path), host.get_visible_dialog().get_body())
        click(host.get_visible_dialog(), "Później")
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(len(list(documents.recoverable())), 1)

        self.app.open([file], "")
        pump()
        host = self.app.get_active_window()
        click(host.get_visible_dialog(), "Odrzuć zmiany")
        opened = self.app.get_active_window()
        self.assertEqual(opened.document.path, self.path)
        self.assertEqual([p["given"] for p in opened.store.people()], ["Jan"])
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(list(documents.recoverable()), [])

    def test_startup_recovers_an_unnamed_document_without_writing_a_file(self):
        interrupted = Documents().open()
        interrupted.store.save_person("Anna")
        interrupted.release()
        self.app.activate()
        pump()
        blank = self.app.get_active_window()
        click(blank.get_visible_dialog(), "Odzyskaj")
        recovered = next(w for w in self.app.get_windows() if w is not blank)
        self.assertIsNone(recovered.document.path)
        self.assertTrue(recovered.document.dirty)
        self.assertEqual(recovered.store.people()[0]["given"], "Anna")
