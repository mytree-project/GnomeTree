import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from gnometree import backup
from gnometree.comparison import Comparison, NEW, PARTIAL, SAME, Tree, read_tree
from gnometree.dates import GeneDate, Point
from gnometree.demo import populate
from gnometree.documents import Documents
from gnometree.media import Library
from gnometree.merge import BOTH, CLEAR, KEEP, TAKE, Merge
from gnometree.places import Place
from tests.test_web_export import PNG


class TreeComparison(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.docs = Documents(self.root / "app")
        self.target = self.docs.open()
        self.source = self.docs.open()
        self.addCleanup(lambda: self.source.discard())
        self.addCleanup(lambda: self.target.discard())
        self.a, self.b = self.target.store, self.source.store
        self.path = self.root / "a.gtree"
        self.other = self.root / "b.gtree"

    def compare(self, choices=None):
        return Comparison(Tree(self.a), Tree(self.b), choices)

    def test_demo_exact_new_and_repeated_merge(self):
        populate(self.b)
        self.source.save(self.other)
        before = self.other.read_bytes()
        with read_tree(self.other) as tree:
            first = Comparison(Tree(self.a), tree)
            self.assertEqual(len(first.ids["person"]), 96)
            self.assertEqual({r.status for r in first.results}, {NEW})
            Merge(first).apply(self.a)
            self.assertEqual(self.a.home, self.b.home)
            self.target.save(self.path)
            self.target.discard()
            self.target = self.docs.open(self.path)
            self.a = self.target.store
            second = Comparison(Tree(self.a), tree)
            self.assertEqual({r.status for r in second.results}, {SAME})
            self.assertEqual(Merge(second).apply(self.a), 0)
            self.assertFalse(self.target.dirty)
        self.assertEqual(before, self.other.read_bytes())

    def test_mixed_results_independent_ids_and_explicit_choices(self):
        local = self.a.save_person("Jan", "Żak", "Old")
        other = self.a.save_person("Anna")
        self.target.save(self.path)
        before = self.path.read_bytes()
        self.a.save_person("Unsaved")
        self.b.save_person("Anna")
        incoming = self.b.save_person("Jan", "Żak", "New", married_surname="Nowak")
        self.b.set_vital(incoming, "birth", GeneDate("about", Point(1951)), Place("Łódź", (51., 19.)))
        self.b.relate(incoming, "father", self.b.save_person("Adam"))
        comp = self.compare()
        self.assertEqual(comp.lookup["person", local].status, PARTIAL)
        self.assertEqual(comp.lookup["person", other].status, SAME)
        self.assertEqual(comp.lookup["person", comp.ids["person"][3]].status, NEW)
        self.assertNotEqual(self.a.person(local)["mention_key"], self.b.person(incoming)["mention_key"])
        merge = Merge(comp)
        row = comp.lookup["person", local]
        self.assertEqual(merge.choice(row, "notes"), KEEP)
        self.assertEqual(merge.choice(row, "married_surname"), KEEP)
        self.assertEqual(merge.value(row, "married_surname"), "")
        merge.choose(row, "married_surname", TAKE)
        merge.choose(row, "notes", TAKE)
        merge.choose(comp.lookup["event", 1], "place_id", TAKE)
        merge.choose(comp.lookup["event", 1], "date", TAKE)
        merge.apply(self.a)
        self.assertEqual(self.a.person(local)["notes"], "New")
        self.assertEqual(self.a.person(local)["married_surname"], "Nowak")
        self.assertEqual(len(self.a.people()), 4)
        self.assertEqual(len(self.a.parent_roles(local)), 1)
        self.assertEqual(self.a.vital(local, "birth")["place"], "Łódź")
        self.assertEqual(self.a.vital(local, "birth")["kind"], "about")
        self.assertEqual(before, self.path.read_bytes())
        self.assertTrue(self.target.dirty)
        self.assertEqual(Merge(self.compare()).apply(self.a), 0)

    def test_copied_profile_rename_clear_and_delete_only_when_selected(self):
        jan = self.a.save_person("Jan", notes="private")
        old = self.a.save_person("Other")
        self.target.save(self.path)
        backup.backup(self.a, self.other)
        self.source.discard()
        self.source = self.docs.open(self.other)
        self.b = self.source.store
        self.b.delete_person(old)
        self.b.save_person("Janusz", notes="source", pid=jan)
        comp = self.compare()
        self.assertFalse(Merge(comp).apply(self.a))
        self.assertFalse(self.target.dirty)
        merge = Merge(comp)
        merge.choose(comp.lookup["person", jan], "given", TAKE)
        merge.choose(comp.lookup["person", jan], "notes", CLEAR)
        merge.choose(comp.lookup["person", old], "delete", CLEAR)
        merge.apply(self.a)
        self.assertEqual(self.a.person(jan)["given"], "Janusz")
        self.assertFalse(self.a.person(jan)["notes"])
        self.assertIsNone(self.a.person(old))
        self.assertEqual(self.a.one("SELECT count(*) FROM event")[0], 1)

    def test_conflicting_parents_and_dates(self):
        for store, year, father in ((self.a, 1960, "Karol"), (self.b, 1961, "Piotr")):
            child = store.save_person("Jan")
            store.set_vital(child, "birth", GeneDate("exact", Point(year)), "")
            store.relate(child, "father", store.save_person(father))
        comp = self.compare({("person", 1): 1})
        merge = Merge(comp)
        relation = next(r for r in comp.results if r.item.kind == "relationship")
        self.assertEqual(relation.status, PARTIAL)
        merge.choose(relation, "a", TAKE)
        merge.choose(comp.lookup["event", 1], "date", TAKE)
        merge.apply(self.a)
        self.assertEqual(self.a.parent_roles(1), {3: "father"})
        self.assertEqual(self.a.vital(1, "birth")["year"], 1961)
        self.assertEqual(Merge(self.compare()).apply(self.a), 0)

    def test_namesakes_block_until_manual_match(self):
        first = self.a.save_person("Jan")
        second = self.a.save_person("Jan")
        pid = self.b.save_person("Jan", notes="Found")
        comp = self.compare()
        self.assertIn(("person", pid), comp.unresolved)
        with self.assertRaises(ValueError):
            Merge(comp).apply(self.a)
        comp = self.compare({("person", pid): second})
        merge = Merge(comp)
        self.assertFalse(merge.apply(self.a))
        merge.choose(comp.lookup["person", second], "notes", TAKE)
        merge.apply(self.a)
        self.assertEqual(self.a.person(second)["notes"], "Found")
        self.assertFalse(self.a.person(first)["notes"])

    def test_shared_event_mentions_media_and_tags_from_v1_and_v2(self):
        a = self.b.save_person("Ewa")
        b = self.b.save_person("Jan")
        jan = self.a.save_person("Jan")
        eid = self.b.save_event("custom", {a: "participant", b: "participant"}, place="Kraków",
                                description=f'@[Jan](gnometree:{self.b.person(b)["mention_key"]})')
        lib = Library(self.b)
        file = self.root / "photo.png"
        file.write_bytes(PNG)
        mid = lib.import_file(file)
        lib.save_image_edit(mid, PNG + b"edited", (4, 4), (4, 4), lambda *r: r)
        lib.portrait(a, mid, (.1, .2, 2.))
        lib.annotate(mid, b, (.2, .4, .1, .1))
        lib.assign(mid, "event", eid)
        file.write_bytes(b"%PDF-1.6\n")
        pdf = lib.import_file(file)
        lib.annotate(pdf, b, (.1, .2, .3, .4), page=3)
        lib.save_document(pdf, True, "text")
        backup.backup(self.b, self.other)
        with read_tree(self.other) as tree:
            Merge(Comparison(Tree(self.a), tree)).apply(self.a)
        self.assertEqual(self.a.one("SELECT count(*) FROM media")[0], 2)
        self.assertEqual(self.a.one("SELECT count(*) FROM event_media")[0], 1)
        self.assertEqual(self.a.one("SELECT person_id FROM annotation WHERE page=3")[0], jan)
        self.assertEqual(self.a.person(2)["crop_zoom"], 2.)
        self.assertIn(self.a.person(jan)["mention_key"], self.a.one(
            "SELECT description FROM event WHERE type='custom'")[0])
        self.assertEqual(Library(self.a).path(mid).read_bytes(), PNG + b"edited")
        self.source.save(self.root / "v2.gtree")
        with read_tree(self.source.path) as tree:
            self.assertFalse(Merge(Comparison(Tree(self.a), tree)).apply(self.a))
        lib.annotate(mid, b, (.1, .2, .1, .1))
        comp = self.compare()
        merge = Merge(comp)
        merge.choose(comp.lookup["annotation", (jan, mid)], "region", BOTH)
        merge.apply(self.a)
        self.assertEqual(self.a.one("SELECT count(*) FROM annotation")[0], 3)

    def test_select_different_image_version_with_its_tags(self):
        path = self.root / "image.png"
        path.write_bytes(PNG)
        for store, x in ((self.a, .1), (self.b, .3)):
            pid = store.save_person("Jan")
            lib = Library(store)
            mid = lib.import_file(path)
            lib.annotate(mid, pid, (x, .1, .2, .2))
        lib.save_image_edit(mid, PNG + b"edited", (4, 4), (4, 4), lambda *r: r)
        comp = self.compare()
        merge = Merge(comp)
        self.assertFalse(merge.apply(self.a))
        self.assertEqual(Library(self.a).path(mid).read_bytes(), PNG)
        self.assertEqual(self.a.one("SELECT x FROM annotation")[0], .1)
        merge.choose(comp.lookup["media", mid], "edited_digest", TAKE)
        merge.apply(self.a)
        self.assertEqual(Library(self.a).path(mid).read_bytes(), PNG + b"edited")
        self.assertEqual(self.a.one("SELECT x FROM annotation")[0], .3)
        self.assertFalse(Merge(self.compare()).apply(self.a))

    def test_shared_event_resolve_or_add_separately(self):
        for store, description in ((self.a, "Old"), (self.b, "New")):
            pid = store.save_person("Jan")
            eid = store.save_event("custom", {pid: "participant"}, title="Trip", description=description)
        self.assertIn(("event", eid), self.compare().unresolved)
        comp = self.compare({("event", eid): eid})
        merge = Merge(comp)
        merge.choose(comp.lookup["event", eid], "description", TAKE)
        merge.apply(self.a)
        self.assertEqual(self.a.event(eid)["description"], "New")
        self.b.db.execute("UPDATE event SET description='Other' WHERE id=?", (eid,))
        Merge(self.compare({("event", eid): 0})).apply(self.a)
        self.assertEqual(self.a.one("SELECT count(*) FROM event WHERE type='custom'")[0], 2)
        self.assertFalse(Merge(self.compare()).apply(self.a))

    def test_cycle_rolls_back_new_media_and_changes(self):
        x = self.a.save_person("A")
        y = self.a.save_person("B")
        self.a.relate(x, "father", y)
        self.target.save(self.path)
        a = self.b.save_person("A", notes="test")
        b = self.b.save_person("B")
        self.b.relate(b, "father", a)
        path = self.root / "file.png"
        path.write_bytes(PNG)
        Library(self.b).import_file(path)
        comp = self.compare()
        self.assertTrue(any(r.blocked for r in comp.results))
        merge = Merge(comp)
        merge.choose(comp.lookup["person", x], "notes", TAKE)
        with patch("gnometree.merge.validate_result", side_effect=ValueError("validation failed")):
            with self.assertRaises(ValueError):
                merge.apply(self.a)
        self.assertFalse(self.target.dirty)
        self.assertFalse(self.a.person(x)["notes"])
        self.assertFalse(list((self.a.root / "media").iterdir()))
        merge.apply(self.a)
        self.assertFalse(self.a.parent_roles(y))
        self.assertEqual(self.a.person(x)["notes"], "test")

    def test_invalid_source_stale_comparison_and_failure(self):
        self.target.save(self.path)
        with self.assertRaises(ValueError):
            with read_tree(self.path, self.path):
                self.fail()
        path = self.root / "file.png"
        path.write_bytes(PNG)
        Library(self.b).import_file(path)
        self.source.save(self.other)
        with closing(sqlite3.connect(self.other)) as db, db:
            db.execute("UPDATE media_chunks SET data=zeroblob(length(data))")
        with self.assertRaises(ValueError):
            with read_tree(self.other):
                self.fail()
        merge = Merge(self.compare())
        with patch("gnometree.merge.shutil.copyfileobj", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                merge.apply(self.a)
        self.assertFalse(self.target.dirty)
        self.a.save_person("Local edit")
        with self.assertRaises(ValueError):
            merge.apply(self.a)
