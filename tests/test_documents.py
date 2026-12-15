import errno
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import BadZipFile, ZipFile

from gnometree import backup, container_v2
from gnometree.documents import DocumentBusy, Documents
from gnometree.media import Library


class DocumentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.documents = Documents(self.root / "app")
        self.path = self.root / "rodzina.gtree"
        self.media = self.root / "test.pdf"
        self.media.write_bytes(b"%PDF-1.4\nDokument testowy")

    def test_recent_paths_are_limited_ordered_and_persisted(self):
        paths = [self.root / f"rodzina-{i}.gtree" for i in range(6)]
        self.assertEqual(self.documents.recent_paths(), [])
        for path in paths:
            self.documents.remember_path(path)
        self.assertEqual(self.documents.recent_paths(), paths[:0:-1])

        restarted = Documents(self.documents.root)
        restarted.remember_path(paths[2])
        self.assertEqual(
            Documents(self.documents.root).recent_paths(),
            [paths[i] for i in (2, 5, 4, 3, 1)],
        )

    def test_save_reopen_and_save_as_with_media(self):
        doc = self.documents.open()
        self.assertIsNone(doc.path)
        self.assertFalse(doc.dirty)
        with self.assertRaises(ValueError):
            doc.save()
        pid = doc.store.save_person("Jan")
        mid = Library(doc.store).import_file(self.media)
        Library(doc.store).assign(mid, "person", pid)
        self.assertTrue(doc.dirty)
        doc.save(self.path)
        self.assertFalse(doc.dirty)
        doc.store.save_person("Maria")
        doc.save()
        doc.discard()

        original = self.path.read_bytes()
        doc = self.documents.open(self.path)
        self.assertEqual(Library(doc.store).path(mid).read_bytes(), self.media.read_bytes())
        self.assertEqual({person["given"] for person in doc.store.people()}, {"Jan", "Maria"})
        doc.store.save_person("Ewa")
        copy = self.root / "kopia.gtree"
        doc.save(copy)
        self.assertEqual(doc.path, copy)
        self.assertEqual(self.path.read_bytes(), original)
        doc.discard()
        doc = self.documents.open(copy)
        self.assertEqual(len(doc.store.people()), 3)
        doc.discard()
        self.assertEqual(list(self.documents.recoverable()), [])

    def test_media_document_text_survives_incremental_save_and_reopen(self):
        doc = self.documents.open()
        library = Library(doc.store)
        mid = library.import_file(self.media)
        item = library.item(mid)
        self.assertEqual((item["is_document"], item["document_text"], item["type"]), (0, "", "pdf"))
        doc.save(self.path)
        text = "Akt urodzenia\nŁódź, 1885 r."
        library.save_document(mid, True, text)
        self.assertTrue(doc.dirty)
        doc.save()
        doc.discard()

        reopened = self.documents.open(self.path)
        self.addCleanup(reopened.discard)
        library = Library(reopened.store)
        item = library.item(mid)
        self.assertEqual((item["is_document"], item["document_text"], item["type"]), (1, text, "pdf"))
        library.save_document(mid, False, text)
        self.assertFalse(library.item(mid)["is_document"])
        self.assertEqual(library.item(mid)["document_text"], text)
        self.assertEqual(library.path(mid).read_bytes(), self.media.read_bytes())

    def test_failed_save_and_external_modification_preserve_file(self):
        doc = self.documents.open()
        doc.store.save_person("Jan")
        doc.save(self.path)
        previous = self.path.read_bytes()
        doc.store.save_person("Maria")
        with patch("gnometree.container_v2._write", side_effect=OSError("Brak miejsca")):
            with self.assertRaises(OSError):
                doc.save()
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertTrue(doc.dirty)
        replacement = self.root / "replacement.gtree"
        replacement.write_bytes(previous)
        replacement.replace(self.path)
        with self.assertRaisesRegex(ValueError, "poza GnomeTree"):
            doc.save()
        self.assertEqual(self.path.read_bytes(), previous)
        doc.discard()

    def test_invalid_archive_cannot_change_existing_document(self):
        doc = self.documents.open()
        doc.store.save_person("Jan")
        doc.save(self.path)
        previous = self.path.read_bytes()
        corrupt = self.root / "uszkodzony.gtree"
        with ZipFile(corrupt, "w") as archive:
            archive.writestr("archive.sqlite", "invalid db")
        with self.assertRaises(sqlite3.DatabaseError):
            self.documents.open(corrupt)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(list(self.documents.sessions.iterdir()), [doc.folder])
        doc.discard()

    def test_exclusive_open_and_save_as_follows_symlinks(self):
        doc = self.documents.open()
        doc.save(self.path)
        alias = self.root / "alias.gtree"
        alias.symlink_to(self.path)
        other = Documents(self.documents.root)
        with self.assertRaises(DocumentBusy):
            other.open(alias)
        other_doc = other.open()
        with self.assertRaises(DocumentBusy):
            other_doc.save(self.path)
        other_doc.discard()
        doc.discard()
        other_doc = other.open(alias)
        self.assertEqual(other_doc.path, self.path)
        other_doc.discard()

    def test_process_termination_leaves_named_and_unnamed_changes_recoverable(self):
        code = """
import os
import signal
import sys
from pathlib import Path
from gnometree import backup, container_v2
from gnometree.documents import Documents
from gnometree.media import Library

root, media, path = map(Path, sys.argv[1:])
documents = Documents(root)
named = documents.open()
named.store.save_person("Zapisana")
named.save(path)
named.store.save_person("Do odzyskania")
Library(named.store).import_file(media)
unnamed = documents.open()
unnamed.store.save_person("Bez nazwy")
os.kill(os.getpid(), signal.SIGKILL)
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.documents.root), str(self.media), str(self.path)],
            check=False,
        )
        self.assertEqual(result.returncode, -9)
        sessions = {path: folder for folder, path in self.documents.recoverable()}
        self.assertEqual(set(sessions), {None, self.path})
        with self.assertRaises(DocumentBusy):
            self.documents.open(self.path)
        previous = self.path.read_bytes()
        named = self.documents.recover(sessions[self.path])
        self.assertTrue(named.dirty)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(len(named.store.people()), 2)
        self.assertEqual(Library(named.store).path(1).read_bytes(), self.media.read_bytes())
        named.save()
        named.discard()
        self.assertNotEqual(self.path.read_bytes(), previous)
        unnamed = self.documents.recover(sessions[None])
        self.assertTrue(unnamed.dirty)
        self.assertEqual(unnamed.store.people()[0]["given"], "Bez nazwy")
        unnamed.discard()

    def test_unchanged_named_and_unnamed_working_copies_do_not_require_recovery(self):
        named = self.documents.open()
        named.store.save_person("Julia")
        named.save(self.path)
        named.release()
        self.documents.open().release()

        self.assertEqual(list(self.documents.recoverable()), [])
        self.assertEqual(list(self.documents.sessions.iterdir()), [])
        self.assertEqual(container_v2.verify(self.path)[1], 1)
        opened = self.documents.open(self.path)
        self.assertEqual(opened.store.people()[0]["given"], "Julia")
        opened.discard()

    def test_reopening_saved_version_preserves_working_copy_when_source_is_invalid(self):
        doc = self.documents.open()
        doc.save(self.path)
        doc.store.save_person("Do odzyskania")
        doc.release()
        self.path.write_bytes(b"not a .gtree archive")

        with self.assertRaises(BadZipFile):
            self.documents.reopen_saved(doc.folder)
        self.assertEqual(list(self.documents.recoverable()), [(doc.folder, self.path)])
        recovered = self.documents.recover(doc.folder)
        self.assertEqual(recovered.store.people()[0]["given"], "Do odzyskania")
        recovered.discard()

    def test_interrupted_save_detects_whether_the_archive_was_replaced(self):
        doc = self.documents.open()
        doc.store.save_person("Julia")
        doc.save(self.path)
        previous = self.path.read_bytes()
        doc.store.save_person("Ewa")

        with patch.object(doc, "record", side_effect=OSError("Zapis przerwany")):
            with self.assertRaises(OSError):
                doc.save()
        doc.release()
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(list(self.documents.recoverable()), [(doc.folder, self.path)])

        doc = self.documents.recover(doc.folder)
        write_record = doc.record

        def interrupted_record(*args, **kwargs):
            if "pending" not in kwargs:
                raise OSError("Zapis przerwany")
            write_record(*args, **kwargs)

        with patch.object(doc, "record", side_effect=interrupted_record):
            with self.assertRaises(OSError):
                doc.save()
        doc.release()
        self.assertEqual(list(self.documents.recoverable()), [])
        opened = self.documents.open(self.path)
        self.assertEqual({person["given"] for person in opened.store.people()}, {"Julia", "Ewa"})
        opened.discard()

    def test_legacy_save_as_converts_copy_and_discard_keeps_saved_media(self):
        doc = self.documents.open()
        pid = doc.store.save_person("Jan")
        mid = Library(doc.store).import_file(self.media)
        Library(doc.store).assign(mid, "person", pid)
        backup.backup(doc.store, self.path)
        doc.discard()

        legacy = self.documents.open(self.path)
        legacy.store.save_person("Anna")
        legacy.save()
        with ZipFile(self.path) as archive:
            self.assertIn("archive.sqlite", archive.namelist())
        original = self.path.read_bytes()
        copy = self.root / "v2.gtree"
        legacy.save(copy)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(container_v2.verify(copy)[1], 1)
        Library(legacy.store).remove(mid)
        legacy.discard()

        reopened = self.documents.open(copy)
        library = Library(reopened.store)
        self.assertEqual(library.path(mid).read_bytes(), self.media.read_bytes())
        self.assertIsNotNone(reopened.store.one("SELECT 1 FROM person_media WHERE person_id=? AND media_id=?", (pid, mid)))
        self.assertEqual(len(reopened.store.people()), 2)
        reopened.discard()

    def test_noop_checks_external_changes_and_metadata_save_skips_media(self):
        doc = self.documents.open()
        Library(doc.store).import_file(self.media)
        doc.save(self.path)
        with patch("gnometree.container_v2.save", side_effect=AssertionError):
            doc.save()
        doc.store.save_person("Jan")
        with patch("gnometree.container_v2._add", side_effect=AssertionError):
            doc.save()
        self.assertEqual(container_v2.verify(self.path)[1], 2)
        self.path.write_bytes(self.path.read_bytes())
        with self.assertRaisesRegex(ValueError, "poza GnomeTree"):
            doc.save()
        doc.discard()

    def test_demo_export_opens_as_v2_and_respects_lock(self):
        from gnometree.demo import populate

        demo = self.documents.open()
        populate(demo.store)
        self.documents.export_demo(demo.store, self.path)
        self.assertEqual(container_v2.verify(self.path)[1], 1)
        opened = self.documents.open(self.path)
        self.assertEqual(len(opened.store.people()), len(demo.store.people()))
        with self.assertRaises(DocumentBusy):
            self.documents.export_demo(demo.store, self.path)
        opened.discard()
        demo.discard()

    def legacy_document(self):
        doc = self.documents.open()
        Library(doc.store).import_file(self.media)
        backup.backup(doc.store, self.path)
        doc.discard()
        return self.documents.open(self.path)

    def test_migration_without_edits_preserves_existing_backups(self):
        doc = self.legacy_document()
        original = self.path.read_bytes()
        first = doc.migration_backup()
        first.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            doc.save(migration_backup=first)
        second = doc.migration_backup()
        self.assertEqual(second.name, "rodzina-v1-2.gtree")
        doc.save(migration_backup=second)
        self.assertEqual(first.read_bytes(), b"existing")
        self.assertEqual(second.read_bytes(), original)
        self.assertIsNone(doc.migration_backup())
        doc.store.save_person("Anna")
        doc.save()
        self.assertEqual(container_v2.verify(self.path)[1], 2)
        doc.discard()

    def test_migration_copy_failure_keeps_original_and_dirty_session(self):
        doc = self.legacy_document()
        original = self.path.read_bytes()
        copy = doc.migration_backup()
        doc.store.save_person("Anna")
        with patch("gnometree.documents.shutil.copyfileobj", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                doc.save(migration_backup=copy)
        self.assertFalse(copy.exists())
        self.assertEqual(self.path.read_bytes(), original)
        self.assertTrue(doc.dirty)
        doc.save(migration_backup=copy)
        self.assertEqual(copy.read_bytes(), original)
        doc.discard()

    def test_io_error_after_writing_v2_changes_rolls_back(self):
        doc = self.documents.open()
        doc.store.save_person("Jan")
        doc.save(self.path)
        token = container_v2.verify(self.path)
        Library(doc.store).import_file(self.media)
        doc.store.save_person("Anna")
        original_write = container_v2._write

        def fail_after_write(*args):
            original_write(*args)
            raise OSError(errno.EIO, "write failed")

        with patch.object(container_v2, "_write", side_effect=fail_after_write):
            with self.assertRaises(OSError) as error:
                doc.save()
        self.assertEqual(error.exception.errno, errno.EIO)
        self.assertEqual(container_v2.verify(self.path), token)
        doc.release()

        recovered = self.documents.recover(doc.folder)
        self.assertTrue(recovered.dirty)
        self.assertEqual(Library(recovered.store).path(1).read_bytes(), self.media.read_bytes())
        recovered.save()
        self.assertEqual(container_v2.verify(self.path)[1], 2)
        recovered.discard()

    def test_migration_replace_io_error_keeps_v1_and_backup(self):
        doc = self.legacy_document()
        original = self.path.read_bytes()
        copy = doc.migration_backup()
        doc.store.save_person("Anna")
        replace = os.replace

        def fail_at_publish(source, destination):
            if destination == self.path:
                raise OSError(errno.EIO, "publish failed")
            return replace(source, destination)

        with patch("gnometree.container_v2.os.replace", side_effect=fail_at_publish):
            with self.assertRaises(OSError):
                doc.save(migration_backup=copy)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(copy.read_bytes(), original)
        doc.release()

        recovered = self.documents.recover(doc.folder)
        self.assertTrue(recovered.dirty)
        self.assertEqual(recovered.store.people()[0]["given"], "Anna")
        recovered.discard()

    def test_v2_open_does_not_read_media_and_checks_digest_on_demand(self):
        doc = self.documents.open()
        mid = Library(doc.store).import_file(self.media)
        doc.save(self.path)
        doc.discard()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE media_chunks SET data=zeroblob(length(data))")

        doc = self.documents.open(self.path)
        self.assertFalse(list((doc.store.root / "media").iterdir()))
        with self.assertRaisesRegex(ValueError, "checksum"):
            Library(doc.store).path(mid)
        self.assertFalse(list((doc.folder / "cache" / "media").iterdir()))
        with self.assertRaises(ValueError):
            container_v2.verify(self.path)
        doc.discard()

    def test_recover_lazy_session_and_save_as_with_unread_original(self):
        doc = self.documents.open()
        original_id = Library(doc.store).import_file(self.media)
        doc.save(self.path)
        doc.discard()

        doc = self.documents.open(self.path)
        self.assertFalse((doc.folder / "cache").exists())
        self.media.write_bytes(b"%PDF-1.4\nNew media")
        new_id = Library(doc.store).import_file(self.media)
        doc.release()

        recovered = self.documents.recover(doc.folder)
        copy = self.root / "copy.gtree"
        recovered.save(copy)
        recovered.discard()

        doc = self.documents.open(copy)
        self.assertFalse((doc.folder / "cache").exists())
        library = Library(doc.store)
        first = library.path(original_id)
        self.assertIn(b"Dokument testowy", first.read_bytes())
        self.assertEqual(list(first.parent.iterdir()), [first])
        self.assertEqual(library.path(new_id).read_bytes(), self.media.read_bytes())
        doc.discard()

    def test_media_cache_evicts_old_originals_and_keeps_active_jobs(self):
        from gnometree.media import media_in_use

        doc = self.documents.open()
        first_id = Library(doc.store).import_file(self.media)
        self.media.write_bytes(b"%PDF-1.4\nSecond")
        second_id = Library(doc.store).import_file(self.media)
        doc.save(self.path)
        doc.discard()
        doc = self.documents.open(self.path)
        library = Library(doc.store)
        with patch("gnometree.documents.MEDIA_CACHE_BYTES", 1):
            first = library.path(first_id)
            with patch.dict(media_in_use, {first: 1}):
                second = library.path(second_id)
                self.assertTrue(first.exists())
            self.assertEqual(library.path(second_id), second)
            self.assertFalse(first.exists())
            self.assertIn(b"Dokument testowy", library.path(first_id).read_bytes())
            self.assertFalse(second.exists())
        doc.discard()

    def test_maintenance_compacts_and_preserves_revision(self):
        doc = self.documents.open()
        self.media.write_bytes(b"%PDF-1.4\n" + b"x" * (2 * 1024**2))
        mid = Library(doc.store).import_file(self.media)
        doc.store.save_person("Jan")
        doc.save(self.path)
        with self.assertRaises(DocumentBusy):
            self.documents.maintain_archive(self.path, "optimize")
        Library(doc.store).remove(mid)
        doc.save()
        doc.discard()

        before = self.documents.maintain_archive(self.path, "info")
        self.assertGreater(before["free_page_bytes"], 1024**2)
        with patch("gnometree.container_v2.verify", side_effect=ValueError("validation failed")):
            with self.assertRaisesRegex(ValueError, "validation failed"):
                self.documents.maintain_archive(self.path, "optimize")
        self.assertEqual(self.documents.maintain_archive(self.path, "info"), before)
        report = self.documents.maintain_archive(self.path, "optimize")
        self.assertLess(report["after"]["archive_bytes"], before["archive_bytes"])
        self.assertEqual(report["after"]["revision"], before["revision"])
        self.assertEqual(self.documents.maintain_archive(self.path, "verify")["integrity"], "ok")
        doc = self.documents.open(self.path)
        self.assertEqual(doc.store.people()[0]["given"], "Jan")
        doc.discard()
