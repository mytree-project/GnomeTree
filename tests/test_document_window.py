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

    def test_compare_documents_preview_cancel_and_apply(self):
        from gnometree.ui.gtk import Gtk
        from tests.test_desktop import descendants

        self.app.activate()
        pump()
        window = self.app.get_active_window()
        window.store.save_person("Jan")
        window.store.save_person("Anna")
        window.document.save(self.path)
        before = self.path.read_bytes()
        other = self.path.with_name("other.gtree")
        donor = self.app.documents.open()
        try:
            donor.store.save_person("Jan", notes="Gdańsk")
            donor.store.save_person("Anna")
            donor.store.save_person("Borys")
            donor.save(other)
        finally:
            donor.discard()

        def compare():
            with patch("gnometree.ui.compare.choose_file") as chooser:
                window.lookup_action("compare").activate(None)
                chooser.call_args.kwargs["finished"]()
                chooser.call_args.args[2](str(other))
            for _ in range(60):
                pump()
                if not window.document_dialog_pending:
                    break
            dialog = window.get_visible_dialog()
            self.assertEqual(dialog.get_title(), "Porównanie drzew")
            groups = [w for w in descendants(dialog) if isinstance(w, Gtk.Expander)]
            self.assertEqual([w.get_expanded() for w in groups], [False, True, False])
            labels = [w.get_label() for w in descendants(dialog) if isinstance(w, Gtk.Label)]
            self.assertTrue(any("Gdańsk" in text for text in labels))
            return dialog

        compare().close()
        pump()
        self.assertFalse(window.document.dirty)
        self.assertEqual(len(window.store.people()), 2)
        dialog = compare()
        click(dialog, "Kopiuj z drugiego drzewa · Notatki")
        click(dialog, "Zastosuj zmiany")
        window.pending_confirmation.emit("response", "ok")
        pump()
        self.assertEqual(window.store.person(1)["notes"], "Gdańsk")
        self.assertEqual(len(window.store.people()), 3)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(window.document.dirty)

    def test_comparison_resolve_ambiguous_match_and_keep_local_only(self):
        from gnometree.comparison import Comparison, Tree
        from gnometree.ui.compare import Review
        from gnometree.ui.gtk import Gtk
        from tests.test_desktop import descendants

        self.app.activate()
        pump()
        window = self.app.get_active_window()
        jan = window.store.save_person("Jan")
        second = window.store.save_person("Jan")
        donor = self.app.documents.open()
        try:
            donor.store.save_person("Jan", "Żak")
            review = Review(window, Comparison(Tree(window.store), Tree(donor.store)), "other.gtree")
            review.open()
            pump()
            self.assertFalse(review.apply_button.get_sensitive())
            choice = next(w for w in descendants(review.dialog) if isinstance(w, Gtk.DropDown))
            choice.set_selected(3)
            pump()
            self.assertFalse(review.apply_button.get_sensitive())
            click(review.dialog, "Kopiuj z drugiego drzewa · Nazwisko")
            self.assertTrue(review.apply_button.get_sensitive())
            review.submit()
            window.pending_confirmation.emit("response", "ok")
            pump()
            self.assertEqual(window.store.person(second)["surname"], "Żak")
            self.assertEqual(window.store.person(jan)["surname"], "")
        finally:
            donor.discard()

    def test_comparison_arrows_and_copy_all_are_scoped_to_one_record(self):
        from gnometree.comparison import Comparison, Tree
        from gnometree.dates import GeneDate, Point
        from gnometree.ui.compare import DifferenceGrid, Review
        from tests.test_desktop import descendants

        self.app.activate()
        pump()
        window = self.app.get_active_window()
        pid = window.store.save_person("Jan", "Żak", "Moja notatka", married_surname="Nowak")
        window.document.save(self.path)
        donor = self.app.documents.open()
        try:
            other = donor.store.save_person("Jan", "Żak", "Ich notatka")
            donor.store.set_vital(other, "birth", GeneDate("about", Point(1951)), "")
            review = Review(window, Comparison(Tree(window.store), Tree(donor.store)), "other.gtree")
            review.open()
            pump()
            grids = {g.result.item.kind: g for g in descendants(review.dialog)
                     if isinstance(g, DifferenceGrid)}
            person, event = grids["person"], grids["event"]
            notes = person.outputs["notes"]
            surname = person.outputs["married_surname"]
            date = event.outputs["date"]
            self.assertEqual((surname.get_text(), notes.get_text(), date.get_text()),
                             ("Nowak", "Moja notatka", "—"))
            self.assertFalse(review.apply_button.get_sensitive())
            click(person, "Kopiuj wszystko z pliku")
            self.assertEqual((surname.get_text(), notes.get_text(), date.get_text()),
                             ("—", "Ich notatka", "—"))
            self.assertTrue(notes.has_css_class("changed"))
            click(person, "Kopiuj z mojego drzewa · Notatki")
            self.assertEqual((surname.get_text(), notes.get_text()), ("—", "Moja notatka"))
            self.assertFalse(notes.has_css_class("changed"))
            click(person, "Przywróć moje")
            self.assertFalse(review.apply_button.get_sensitive())
            click(event, "Kopiuj wszystko z pliku")
            click(person, "Usuń wartość · Notatki")
            self.assertEqual(notes.get_text(), "—")
            click(person, "Kopiuj z drugiego drzewa · Notatki")
            self.assertEqual((surname.get_text(), notes.get_text(), date.get_text()),
                             ("Nowak", "Ich notatka", "około 1951"))
            self.assertEqual(window.store.person(pid)["notes"], "Moja notatka")
            self.assertFalse(window.document.dirty)
            self.assertEqual(donor.store.person(other)["married_surname"], "")
            review.submit()
            window.pending_confirmation.emit("response", "ok")
            pump()
            self.assertEqual(window.store.person(pid)["married_surname"], "Nowak")
            self.assertEqual(window.store.person(pid)["notes"], "Ich notatka")
            self.assertEqual(window.store.vital(pid, "birth")["year"], 1951)
            self.assertTrue(window.document.dirty)
        finally:
            donor.discard()

    def test_download_zip_cancel_and_export(self):
        self.app.activate()
        pump()
        window = self.app.get_active_window()
        window.store.save_person("Jan")
        target = self.path.with_suffix(".zip")
        with patch("gnometree.ui.window.choose_file") as chooser:
            window.lookup_action("download-zip").activate(None)
            window.save_prompt.emit("response", "cancel")
            chooser.assert_not_called()
            window.lookup_action("download-zip").activate(None)
            window.save_prompt.emit("response", "export")
            chooser.call_args.kwargs["finished"]()
            chooser.call_args.args[2](str(target))
            for _ in range(50):
                pump()
                if not window.document_dialog_pending:
                    break
        self.assertFalse(window.document_dialog_pending)
        self.assertTrue(window.document.dirty)
        with ZipFile(target) as archive:
            self.assertIn(b"Jan", archive.read("rodzina/index.html"))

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
        self.assertIsNotNone(window.save_prompt)
        click(window.save_prompt, "Anuluj")
        pump()
        self.assertTrue(window.document.dirty)
        self.assertTrue(window.get_visible())
        window.close()
        pump()
        click(window.save_prompt, "Zapisz")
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
        click(window.save_prompt, "Odrzuć zmiany")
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
        self.assertEqual(self.app.documents.recent_paths(), [])

    def test_closing_unnamed_document_offers_save_as(self):
        self.app.activate()
        pump()
        window = self.app.get_active_window()
        window.store.save_person("Jan")
        window.changed()
        window.close()
        pump()

        with patch("gnometree.ui.window.choose_file") as chooser:
            click(window.save_prompt, "Zapisz")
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

    def start_window(self):
        self.app.activate()
        pump()
        return self.app.get_active_window()

    def create_archive(self):
        document = Documents().open()
        document.store.save_person("Anna")
        document.save(self.path)
        document.discard()

    def select_open_path(self, chooser, path):
        _window, title, selected = chooser.call_args.args
        self.assertEqual(title, "Otwórz dokument")
        chooser.call_args.kwargs["finished"]()
        if path is not None:
            selected(path)
        pump()

    def test_open_action_replaces_document_and_resets_the_view(self):
        self.create_archive()
        window = self.start_window()
        previous = window.document
        window.stack.set_visible_child_name("people")
        window.query.set_text("Stare wyszukiwanie")

        with patch("gnometree.ui.window.choose_file") as chooser:
            window.lookup_action("open").activate(None)
            chooser.assert_called_once()
            self.select_open_path(chooser, self.path)

        self.assertEqual(self.app.get_accels_for_action("win.open"), ["<Control>o"])
        self.assertEqual(self.app.get_windows(), [window])
        self.assertEqual(window.document.path, self.path)
        self.assertEqual(window.get_title(), "rodzina.gtree · GnomeTree")
        self.assertEqual(window.store.people()[0]["given"], "Anna")
        self.assertEqual(window.view, "tree")
        self.assertEqual(window.query.get_text(), "")
        self.assertFalse(window.details.get_visible())
        self.assertFalse(previous.folder.exists())
        self.assertTrue(previous.session_lock.closed)

    def test_open_keeps_previous_document_if_its_session_cannot_be_removed(self):
        self.create_archive()
        window = self.start_window()
        previous = window.document
        with patch("gnometree.ui.window.choose_file") as chooser:
            window.open_document()
            with patch.object(previous, "discard", side_effect=OSError("Błąd usuwania kopii.")):
                self.select_open_path(chooser, self.path)

        self.assertIs(window.document, previous)
        self.assertIs(window.store, previous.store)
        self.assertEqual(window.store.people(), [])
        self.assertTrue(previous.folder.exists())
        self.assertIn("Błąd usuwania kopii.", window.get_visible_dialog().get_body())
        self.app.documents.open(self.path).discard()

    def test_open_dirty_document_can_cancel_or_discard(self):
        self.create_archive()
        window = self.start_window()
        previous = window.document
        window.store.save_person("Jan")
        window.changed()

        with patch("gnometree.ui.window.choose_file") as chooser:
            window.open_document()
            pump()
            chooser.assert_not_called()
            click(window.save_prompt, "Anuluj")
            pump()
            chooser.assert_not_called()
            self.assertTrue(previous.dirty)
            self.assertIs(window.document, previous)

            window.open_document()
            pump()
            click(window.save_prompt, "Odrzuć zmiany")
            pump()
            chooser.assert_called_once()
            self.assertTrue(previous.folder.exists())
            self.select_open_path(chooser, None)
            self.assertIs(window.document, previous)
            self.assertTrue(previous.dirty)

            invalid = self.path.with_name("niepoprawny.gtree")
            invalid.write_text("Nie jest archiwum.")
            window.open_document()
            pump()
            click(window.save_prompt, "Odrzuć zmiany")
            pump()
            self.select_open_path(chooser, invalid)
            self.assertIn(invalid.name, window.get_visible_dialog().get_body())
            self.assertIs(window.document, previous)
            self.assertEqual(window.store.people()[0]["given"], "Jan")
            click(window.get_visible_dialog(), "Zamknij")
            pump()

            window.open_document()
            pump()
            click(window.save_prompt, "Odrzuć zmiany")
            pump()
            self.select_open_path(chooser, self.path)

        self.assertEqual(self.app.get_windows(), [window])
        self.assertEqual(window.store.people()[0]["given"], "Anna")
        self.assertFalse(previous.folder.exists())

    def test_open_dirty_unnamed_document_waits_for_successful_save_as(self):
        self.create_archive()
        window = self.start_window()
        previous = window.document
        window.store.save_person("Jan")
        window.changed()

        with patch("gnometree.ui.window.choose_file") as chooser:
            window.open_document()
            pump()
            chooser.assert_not_called()
            click(window.save_prompt, "Zapisz")
            pump()
            chooser.assert_called_once()
            self.assertEqual(chooser.call_args.args[1], "Zapisz jako…")
            chooser.call_args.kwargs["finished"]()
            self.assertIs(window.document, previous)
            self.assertTrue(previous.dirty)

            window.open_document()
            pump()
            click(window.save_prompt, "Zapisz")
            pump()
            chooser.call_args.kwargs["finished"]()
            with self.assertRaises(ValueError):
                chooser.call_args.args[2](self.path.with_suffix(".txt"))
            self.assertEqual(chooser.call_count, 2)
            self.assertTrue(previous.dirty)

            window.open_document()
            pump()
            click(window.save_prompt, "Zapisz")
            pump()
            saved = self.path.with_name("jan.gtree")
            chooser.call_args.kwargs["finished"]()
            chooser.call_args.args[2](saved)
            self.assertEqual(chooser.call_count, 4)
            self.assertFalse(previous.dirty)
            self.select_open_path(chooser, self.path)

        reopened = self.app.documents.open(saved)
        try:
            self.assertEqual(reopened.store.people()[0]["given"], "Jan")
        finally:
            reopened.discard()
        self.assertEqual(self.app.get_windows(), [window])
        self.assertEqual(window.document.path, self.path)

    def test_open_saves_changes_to_the_named_document_before_choosing(self):
        self.create_archive()
        window = self.start_window()
        saved = self.path.with_name("jan.gtree")
        window.store.save_person("Jan")
        window.document.save(saved)
        previous = window.document
        window.store.save_person("Maria")
        window.changed()

        with patch("gnometree.ui.window.choose_file") as chooser:
            window.open_document()
            pump()
            chooser.assert_not_called()
            click(window.save_prompt, "Zapisz")
            pump()
            chooser.assert_called_once()
            self.assertFalse(previous.dirty)
            self.select_open_path(chooser, self.path)

        self.assertTrue(previous.file_lock.closed)
        reopened = self.app.documents.open(saved)
        try:
            self.assertCountEqual([p["given"] for p in reopened.store.people()], ["Jan", "Maria"])
        finally:
            reopened.discard()
        self.assertEqual(self.app.get_windows(), [window])
        self.assertEqual(window.document.path, self.path)

    def test_open_from_window_can_restore_recovery_into_the_same_window(self):
        documents, saved = self.interrupted_document()
        window = self.app.open_document()
        pump()
        previous = window.document
        with patch("gnometree.ui.window.choose_file") as chooser:
            window.open_document()
            self.select_open_path(chooser, self.path)
        self.assertIs(window.document, previous)
        self.assertEqual(self.path.read_bytes(), saved)
        click(window.get_visible_dialog(), "Odzyskaj i zapisz")
        pump()
        self.assertEqual(self.app.get_windows(), [window])
        self.assertEqual(len(window.store.people()), 2)
        self.assertFalse(window.document.dirty)
        self.assertFalse(previous.folder.exists())
        self.assertEqual(list(documents.recoverable()), [])

    def recent_entries(self, window):
        from gnometree.ui.gtk import Gio

        menu = window.document_menu
        recent = menu.get_item_link(menu.get_n_items() - 1, Gio.MENU_LINK_SUBMENU)
        return [
            (
                recent.get_item_attribute_value(i, Gio.MENU_ATTRIBUTE_LABEL).get_string(),
                recent.get_item_attribute_value(i, Gio.MENU_ATTRIBUTE_TARGET),
            )
            for i in range(recent.get_n_items())
        ]

    def test_recent_menu_distinguishes_duplicate_names_and_uses_window_open_flow(self):
        self.create_archive()
        other = self.path.parent / "kopie_rodziny" / self.path.name
        other.parent.mkdir()
        document = Documents().open()
        document.store.save_person("Jan")
        document.save(other)
        document.discard()
        documents = Documents()
        documents.remember_path(other)
        documents.remember_path(self.path)
        window = self.start_window()
        previous = window.document
        previous.store.save_person("Maria")
        window.changed()

        entries = self.recent_entries(window)
        self.assertEqual(
            [label for label, _target in entries],
            [f"{self.path.name} · {path.parent}".replace("_", "__") for path in (self.path, other)],
        )
        _label, target = entries[1]
        window.activate_action("win.open-recent", target)
        pump()
        click(window.save_prompt, "Anuluj")
        pump()
        self.assertIs(window.document, previous)
        self.assertTrue(previous.dirty)
        self.assertEqual(documents.recent_paths(), [self.path, other])

        window.activate_action("win.open-recent", target)
        pump()
        click(window.save_prompt, "Odrzuć zmiany")
        pump()
        self.assertEqual(self.app.get_windows(), [window])
        self.assertEqual(window.document.path, other)
        self.assertEqual(window.store.people()[0]["given"], "Jan")
        self.assertEqual(documents.recent_paths(), [other, self.path])

    def test_recent_menu_handles_missing_archive_and_preserves_current_changes(self):
        documents = Documents()
        documents.remember_path(self.path)
        window = self.start_window()
        previous = window.document
        previous.store.save_person("Maria")
        window.changed()

        _label, target = self.recent_entries(window)[0]
        window.activate_action("win.open-recent", target)
        pump()
        click(window.save_prompt, "Odrzuć zmiany")
        pump()
        self.assertIn(f"Nie znaleziono pliku „{self.path}”", window.get_visible_dialog().get_body())
        self.assertIs(window.document, previous)
        self.assertTrue(previous.dirty)
        self.assertEqual(self.app.get_windows(), [window])
        self.assertEqual(documents.recent_paths(), [self.path])

    def test_recent_history_tracks_system_open_first_save_and_save_as(self):
        from gnometree.ui.gtk import Gio

        self.create_archive()
        self.app.open([Gio.File.new_for_path(str(self.path))], "")
        pump()
        first = self.app.get_active_window()
        self.assertEqual(self.app.documents.recent_paths(), [self.path])
        second = self.app.open_document()
        second.store.save_person("Maria")
        second.changed()

        def save_to(action, path):
            with patch("gnometree.ui.window.choose_file") as chooser:
                second.lookup_action(action).activate(None)
                chooser.call_args.kwargs["finished"]()
                chooser.call_args.args[2](path)

        saved = self.path.with_name("maria.gtree")
        save_to("save", saved)
        self.assertEqual(self.app.documents.recent_paths(), [saved, self.path])
        copy = self.path.with_name("maria-kopia.gtree")
        save_to("save-as", copy)
        self.assertEqual(self.app.documents.recent_paths(), [copy, saved, self.path])
        self.assertEqual([label for label, _target in self.recent_entries(first)],
                         [copy.name, saved.name, self.path.name])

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

    def test_legacy_save_offers_conversion_cancel_and_keep_v1(self):
        from gnometree import backup, container_v2
        from gnometree.ui.gtk import Gio

        doc = Documents().open()
        doc.store.save_person("Jan")
        backup.backup(doc.store, self.path)
        doc.discard()
        original = self.path.read_bytes()
        self.app.open([Gio.File.new_for_path(str(self.path))], "")
        pump()
        window = self.app.get_active_window()
        window.store.save_person("Maria")
        window.changed()
        window.save_document()
        pump()
        self.assertIn("rodzina-v1.gtree", window.save_prompt.get_body())
        click(window.save_prompt, "Anuluj")
        self.assertTrue(window.document.dirty)
        self.assertEqual(self.path.read_bytes(), original)
        window.save_document()
        pump()
        click(window.save_prompt, "Zapisz w v1")
        self.assertFalse(window.document.dirty)
        saved = self.path.read_bytes()
        self.assertNotEqual(saved, original)
        with ZipFile(self.path) as archive:
            self.assertIn("archive.sqlite", archive.namelist())
        copy = self.path.with_name("rodzina-v1.gtree")
        self.assertFalse(copy.exists())
        window.store.save_person("Anna")
        window.changed()
        window.close()
        pump()
        click(window.save_prompt, "Zapisz")
        click(window.save_prompt, "Utwórz kopię i przejdź na v2")
        self.assertFalse(self.app.get_windows())
        self.assertEqual(copy.read_bytes(), saved)
        self.assertEqual(container_v2.verify(self.path)[1], 1)
        opened = self.app.documents.open(self.path)
        self.assertEqual(len(opened.store.people()), 3)
        opened.discard()
