import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from gnometree import container_v2 as v2
from gnometree.family import Family
from gnometree.media import Library


class Container(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = Family(self.root / "work")
        self.addCleanup(self.store.close)
        self.library = Library(self.store)
        self.path = self.root / "tree.gtree"
        self.source = self.root / "scan.pdf"
        self.source.write_bytes(b"%PDF-" + b"x" * v2.CHUNK)
        self.mid = self.library.import_file(self.source)
        self.token = v2.save(self.store, self.path)

    def update(self):
        return v2.save(self.store, self.path, expected=self.token)

    def test_noop_and_metadata_only(self):
        before = self.path.stat().st_mtime_ns
        self.assertEqual(self.update(), self.token)
        self.assertEqual(self.path.stat().st_mtime_ns, before)
        self.store.save_person("Jan", "Testowy")
        with patch.object(v2, "_add", side_effect=AssertionError):
            token = self.update()
        self.assertEqual(token, (self.token[0], 2))
        self.assertEqual(v2.verify(self.path), token)
        with self.assertRaisesRegex(ValueError, "revision"):
            self.update()
        self.assertEqual(v2.verify(self.path), token)
        self.assertEqual(list(self.root.glob("tree.gtree*")), [self.path])

    def test_deduplicate_and_remove(self):
        self.assertEqual(self.library.import_file(self.source), self.mid)
        self.source.write_bytes(b"%PDF-other")
        self.library.import_file(self.source)
        self.token = self.update()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM media_chunks").fetchone(), (3,))
        self.library.remove(self.mid)
        self.assertEqual(self.update(), v2.verify(self.path))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT data FROM media_chunks").fetchall(), [(b"%PDF-other",)])

    def test_bad_import_rolls_back(self):
        self.source.write_bytes(b"%PDF-new")
        mid = self.library.import_file(self.source)
        self.library.path(mid).write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.update()
        self.assertEqual(v2.verify(self.path), self.token)

    def test_exclusive_create(self):
        with self.assertRaises(FileExistsError):
            v2.save(self.store, self.path)
        self.assertEqual(v2.verify(self.path), self.token)

    def test_invalid_containers(self):
        for statement in (
            "DELETE FROM media_chunks",
            "UPDATE media_chunks SET data=zeroblob(length(data))",
            "PRAGMA user_version=9",
            "CREATE TABLE unexpected(x)",
            "UPDATE database_snapshot SET data=x'00'",
        ):
            with self.subTest(statement=statement):
                copy = self.root / "copy.gtree"
                copy.write_bytes(self.path.read_bytes())
                with closing(sqlite3.connect(copy)) as db, db:
                    db.execute(statement)
                with self.assertRaises(ValueError):
                    v2.verify(copy)

    def test_interrupted_writer(self):
        import subprocess
        import sys

        script = """
import os
import sys
from pathlib import Path
from gnometree import container_v2 as v2
from gnometree.family import Family
from gnometree.media import Library

root = Path(sys.argv[1])
store = Family(root / "child")
source = root / "new.pdf"
source.write_bytes(b"%PDF-" + b"z" * (5 * v2.CHUNK))
Library(store).import_file(source)
original = v2._add
def interrupt(db, root, digest):
    original(db, root, digest)
    os._exit(42)
v2._add = interrupt
v2.save(store, root / "tree.gtree", expected=(sys.argv[2], 1))
"""
        result = subprocess.run([sys.executable, "-c", script, str(self.root), self.token[0]])
        self.assertEqual(result.returncode, 42)
        # Reopen read/write so SQLite can replay the hot journal.
        self.assertEqual(self.update(), self.token)
        self.assertEqual(v2.verify(self.path), self.token)

    def test_disk_full_rolls_back(self):
        self.source.write_bytes(b"%PDF-" + b"y" * (3 * v2.CHUNK))
        self.library.import_file(self.source)
        original = v2._add

        def limit_pages(db, root, digest):
            pages, = db.execute("PRAGMA page_count").fetchone()
            db.execute(f"PRAGMA max_page_count={pages}")
            original(db, root, digest)

        with patch.object(v2, "_add", limit_pages), self.assertRaises(sqlite3.OperationalError) as error:
            self.update()
        self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.assertEqual(v2.verify(self.path), self.token)
