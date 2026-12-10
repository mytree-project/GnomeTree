import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import BadZipFile, ZipFile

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

    def test_failed_save_and_external_modification_preserve_file(self):
        doc = self.documents.open()
        doc.store.save_person("Jan")
        doc.save(self.path)
        previous = self.path.read_bytes()
        doc.store.save_person("Maria")
        with patch("gnometree.backup.ZipFile", side_effect=OSError("Brak miejsca")):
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
        with ZipFile(self.path) as archive:
            self.assertNotIn("session.json", archive.namelist())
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

        with patch("gnometree.backup.os", wraps=os) as backup_os:
            backup_os.replace.side_effect = OSError("Zapis przerwany")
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
