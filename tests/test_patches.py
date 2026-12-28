import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from gnometree.database import migrate
from gnometree.dates import GeneDate, Point
from gnometree.documents import Documents, PatchFile
from gnometree.family import Family
from gnometree.matching import Matching
from gnometree.media import Library
from gnometree.patch_plan import Plan
from gnometree.patches import Selection, read_patch
from gnometree.places import Place
from tests.test_web_export import PNG


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.docs = Documents(self.root / "app")
        self.sender = self.docs.open()
        self.addCleanup(self.sender.discard)
        self.receiver = self.docs.open()
        self.addCleanup(lambda: self.receiver.discard())
        self.s = self.sender.store
        self.t = self.receiver.store
        self.path = self.root / "patch.gtree"
        self.save_path = self.root / "tree.gtree"

    def export(self, *args, **kwargs):
        Selection(self.s, *args, **kwargs).save(self.docs, self.path)
        self.source = self.stack.enter_context(read_patch(self.path))
        return self.source

    def plan(self, override=None, **options):
        matches = Matching(self.source, self.t)
        choices = {p: m.choice for p, m in matches.suggestions.items()}
        choices.update(override or {})
        return Plan(self.source, self.t, choices, **options)

    def reopen(self):
        self.receiver.save(self.save_path)
        self.receiver.discard()
        self.receiver = self.docs.open(self.save_path)
        self.t = self.receiver.store

    def test_jan_two_parents_different_uuids_reopen_and_repeat(self):
        jan = self.s.save_person("Jan", "Żak", "not for export")
        mother = self.s.save_person("Anna", "Żak")
        father = self.s.save_person("Piotr", "Żak")
        self.s.relate(jan, "father", father)
        self.s.relate(jan, "mother", mother)
        self.s.relate(father, "spouse", mother)
        self.s.set_vital(jan, "birth", GeneDate("about", Point(1950)), "Hidden")
        self.s.relate(jan, "son", self.s.save_person("Hidden"))
        self.sender.save(self.root / "sender.gtree")
        self.s.save_person("Piotr", "Żak", "note", pid=father)
        revision = self.sender.revision
        home = self.t.save_person("Home")
        existing = self.t.save_person("Jan", "Żak", "local")
        self.receiver.save(self.save_path)
        self.t.save_person("Local edit")
        original = self.save_path.read_bytes()
        local_uuid = self.t.person(existing)["uuid"]
        src = self.export([mother, father], [jan])
        self.assertEqual(self.sender.revision, revision)
        self.assertTrue(self.sender.dirty)
        self.assertEqual(len(src.people()), 3)
        self.assertEqual(src.person(jan)["notes"], "")
        self.assertEqual(src.vital(jan, "birth")["place"], "")
        self.assertFalse(src.rows("SELECT * FROM place"))
        with self.assertRaises(PatchFile):
            self.docs.open(self.path)
        self.assertNotEqual(local_uuid, src.person(jan)["uuid"])
        plan = self.plan()
        self.assertEqual(plan.people[jan], existing)
        self.assertFalse(plan.warnings)
        self.assertFalse(self.t.parent_roles(existing))
        self.assertTrue(plan.apply())
        self.assertEqual(self.t.home, home)
        self.assertEqual(self.t.person(existing)["uuid"], local_uuid)
        self.assertEqual(self.t.person(existing)["notes"], "local")
        self.assertIsNone(self.t.vital(existing, "birth")["year"])
        self.assertEqual(self.save_path.read_bytes(), original)
        self.reopen()
        self.assertEqual(set(self.t.parent_roles(existing).values()), {"father", "mother"})
        self.assertEqual(len(self.t.spouse_pairs()), 1)
        self.assertEqual(len(self.t.people()), 5)
        self.assertEqual(self.t.person(plan.people[father])["notes"], "note")
        self.assertEqual(self.t.person(plan.people[father])["uuid"], src.person(father)["uuid"])
        self.assertFalse(self.plan().apply())
        self.assertFalse(self.receiver.dirty)

    def test_missing_ambiguous_and_manual_anchor(self):
        child = self.s.save_person("Jan")
        father = self.s.save_person("Piotr")
        self.s.relate(child, "father", father)
        self.export([father], [child])
        self.assertTrue(self.plan().errors)
        with self.assertRaises(ValueError):
            self.plan({child: -1}).apply()
        self.plan({child: 0}).apply()
        self.assertEqual(len(self.t.people()), 1)
        first = self.t.save_person("Jan")
        second = self.t.save_person("Jan")
        self.assertTrue(self.plan().errors)
        self.plan({child: second}).apply()
        self.assertFalse(self.t.parent_roles(first))
        self.assertTrue(self.t.parent_roles(second))
        self.assertFalse(self.plan().apply())

    def test_same_uuid_different_data_and_parent_collision(self):
        child = self.s.save_person("Jan")
        father = self.s.save_person("Karol")
        self.s.relate(child, "father", father)
        self.s.set_vital(child, "birth", GeneDate("exact", Point(1980)), "")
        self.export([child, father])
        local = self.t.save_person("Jan")
        self.t.db.execute("UPDATE person SET uuid=? WHERE id=?", (self.s.person(child)["uuid"], local))
        self.t.set_vital(local, "birth", GeneDate("exact", Point(1960)), "")
        previous = self.t.save_person("Adam")
        self.t.relate(local, "father", previous)
        self.assertTrue(self.plan().errors)
        plan = self.plan({child: local})
        self.assertTrue(any("1980" in w and "1960" in w for w in plan.warnings))
        plan.apply()
        self.assertEqual(self.t.parent_roles(local), {previous: "father"})
        self.assertEqual(self.t.vital(local, "birth")["year"], 1960)

    def test_cycle_is_skipped_independent_change_survives(self):
        a = self.s.save_person("A", notes="new")
        b = self.s.save_person("B")
        self.s.relate(a, "father", b)
        self.export([a, b])
        x = self.t.save_person("A")
        y = self.t.save_person("B")
        self.t.relate(y, "father", x)
        plan = self.plan({a: x, b: y})
        self.assertTrue(plan.warnings)
        plan.apply()
        self.assertFalse(self.t.parent_roles(x))
        self.assertEqual(self.t.person(x)["notes"], "new")

    def test_shared_event_places_mentions_media_tags_partial_and_repeat(self):
        a = self.s.save_person("Adam")
        b = self.s.save_person("Jan")
        c = self.s.save_person("Marta")
        note = f'@[Jan](gnometree:{self.s.person(b)["mention_key"]}) @[Marta](gnometree:{self.s.person(c)["mention_key"]})'
        self.s.save_person("Adam", notes=note, pid=a)
        eid = self.s.save_event("custom", {a: "participant", b: "participant"},
                                GeneDate("between", Point(1940), Point(1942)),
                                Place("Łódź", (51., 19.)), "Visit", "Trip")
        place = self.s.one("SELECT mention_key FROM place")[0]
        lib = Library(self.s)
        path = self.root / "file.png"
        path.write_bytes(PNG)
        photo = lib.import_file(path)
        lib.save_image_edit(photo, PNG + b"edit", (4, 4), (4, 4), lambda *r: r)
        lib.portrait(a, photo, (.1, .2, 2.))
        lib.annotate(photo, b, (.2, .4, .1, .1))
        lib.assign(photo, "event", eid)
        path.write_bytes(b"%PDF-1.6\n")
        pdf = lib.import_file(path)
        lib.annotate(pdf, b, (.1, .2, .3, .4), page=3)
        lib.save_document(pdf, True, f"^[Łódź](gnometree:{place})")
        self.sender.save(self.root / "source.gtree")
        src = self.export([a])
        self.assertEqual(src.person(a)["notes"], "@Jan @Marta")
        self.assertFalse(src.rows("SELECT * FROM media"))
        self.assertFalse(src.event(eid))
        local = self.t.save_person("Jan")
        src = self.export([a], [b], [eid], [photo, pdf])
        self.assertNotIn(self.s.person(c)["mention_key"], src.person(a)["notes"])
        self.assertEqual(src.roles[b], "anchor")
        first = self.plan(omit={("media", photo), ("event", eid), ("media", pdf)})
        first.apply()
        self.assertFalse(self.t.rows("SELECT * FROM media"))
        self.assertIn(self.t.person(local)["mention_key"], self.t.person(first.people[a])["notes"])
        self.plan().apply()
        self.reopen()
        self.assertEqual(len(self.t.rows("SELECT * FROM media")), 2)
        self.assertEqual(len(self.t.rows("SELECT * FROM event_media")), 1)
        self.assertEqual(len(self.t.rows("SELECT * FROM place")), 1)
        self.assertEqual(len(self.t.rows("SELECT * FROM annotation")), 2)
        self.assertEqual(self.t.one("SELECT person_id FROM annotation WHERE page=3")[0], local)
        self.assertEqual(self.t.person(first.people[a])["crop_zoom"], 2.)
        key = self.t.one("SELECT mention_key FROM place")[0]
        self.assertIn(key, self.t.one("SELECT document_text FROM media WHERE type='pdf'")[0])
        self.assertFalse(self.plan().apply())

    def test_failed_media_copy_rolls_back_and_stale_plan_is_rejected(self):
        library = Library(self.s)
        path = self.root / "photo.png"
        media = []
        for n in range(2):
            path.write_bytes(PNG + bytes([n]))
            media.append(library.import_file(path))
        self.export([self.s.save_person("Adam")], media=media)
        plan = self.plan()
        install = plan.install
        def fail_second(digest):
            if digest == sorted(plan.files)[-1]:
                raise OSError("disk full")
            install(digest)
        with patch.object(plan, "install", fail_second), self.assertRaises(OSError):
            plan.apply()
        self.assertFalse(self.receiver.dirty)
        self.assertFalse(self.t.people())
        self.assertFalse(list((self.t.root / "media").iterdir()))
        self.t.save_person("New")
        with self.assertRaises(ValueError):
            plan.apply()
        self.assertTrue(self.receiver.dirty)

    def test_reject_ordinary_invalid_version_missing_role_and_corrupt_file(self):
        self.sender.save(self.path)
        with self.assertRaises(ValueError):
            self.stack.enter_context(read_patch(self.path))
        self.path = self.root / "invalid.gtree"
        tmp = self.stack.enter_context(closing(Family(self.root / "tmp")))
        Selection(self.s, [self.s.save_person("Jan")]).build(tmp)
        for sql in ("UPDATE patch_info SET version=2", "UPDATE patch_info SET version=1", "DELETE FROM patch_person"):
            tmp.db.execute(sql)
            if sql.endswith("=1"):
                continue
            self.docs.export_demo(tmp, self.path)
            with self.assertRaises(ValueError):
                self.stack.enter_context(read_patch(self.path))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE manifest SET snapshot_hash=?", ("0"*64,))
        with self.assertRaises(ValueError):
            self.stack.enter_context(read_patch(self.path))
        self.assertFalse(self.receiver.dirty)

    def test_multiple_anchors_and_optional_marriage(self):
        mother = self.s.save_person("Maria")
        child = self.s.save_person("Jan")
        spouse = self.s.save_person("Karol")
        self.s.relate(child, "mother", mother)
        self.s.relate(mother, "spouse", spouse)
        wedding = self.s.one("SELECT event_id FROM spouses")[0]
        self.assertIn(wedding, Selection(self.s, [mother]).optional)
        partial = self.export([mother], [child], [wedding])
        self.assertIsNone(partial.event(wedding))
        self.assertIsNone(partial.person(spouse))
        src = self.export([mother], [child, spouse], [wedding])
        self.assertEqual(list(src.roles.values()).count("anchor"), 2)
        husband = self.t.save_person("Karol")
        son = self.t.save_person("Jan")
        plan = self.plan()
        plan.apply()
        self.assertEqual(self.t.parent_roles(son), {plan.people[mother]: "mother"})
        self.assertIn(husband, self.t.relatives(plan.people[mother])["Małżonkowie"])
        self.assertFalse(self.plan().apply())

    def test_same_participants_different_event_requires_decision(self):
        p = self.s.save_person("Jan")
        eid = self.s.save_event("custom", {p: "participant"}, title="Visit", description="Later")
        self.export([p], events=[eid])
        local = self.t.save_person("Jan")
        self.t.save_event("custom", {local: "participant"}, title="Visit", description="Earlier")
        plan = self.plan()
        self.assertEqual(plan.ambiguous, {eid})
        plan.apply()
        self.assertEqual(self.t.one("SELECT count(*) FROM event WHERE type='custom'")[0], 1)
        self.plan(separate={eid}).apply()
        self.assertEqual(self.t.one("SELECT count(*) FROM event WHERE type='custom'")[0], 2)
        self.assertFalse(self.plan().apply())

    def test_database_failure_after_media_install_restores_clean_state(self):
        path = self.root / "file.png"
        path.write_bytes(PNG)
        mid = Library(self.s).import_file(path)
        self.export([self.s.save_person("Ewa")], media=[mid])
        plan = self.plan()
        before = self.receiver.revision

        def authorize(action, table, *_):
            if action == sqlite3.SQLITE_INSERT and table == "event":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.t.db.set_authorizer(authorize)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                plan.apply()
        finally:
            self.t.db.set_authorizer(None)
        self.assertEqual(before, self.receiver.revision)
        self.assertFalse(self.receiver.dirty)
        self.assertFalse(self.t.people())
        self.assertFalse(list((self.t.root / "media").iterdir()))
        self.assertTrue(plan.apply())

    def test_corrupt_media_and_existing_file_on_failed_export(self):
        path = self.root / "file.png"
        path.write_bytes(PNG)
        mid = Library(self.s).import_file(path)
        pid = self.s.save_person("Adam")
        self.export([pid], media=[mid])
        before = self.path.read_bytes()
        Library(self.s).path(mid).write_bytes(PNG + b"bad")
        with self.assertRaises(ValueError):
            Selection(self.s, [pid], media=[mid]).save(self.docs, self.path)
        self.assertEqual(self.path.read_bytes(), before)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE media_chunks SET data=zeroblob(length(data))")
        with self.assertRaises(ValueError):
            self.stack.enter_context(read_patch(self.path))

    def test_independent_migrations_preserve_mentions_and_uuid(self):
        with closing(sqlite3.connect(":memory:")) as first, closing(sqlite3.connect(":memory:")) as second:
            migrate(first, 9)
            first.execute("INSERT INTO person(given) VALUES('Jan')")
            first.commit()
            first.backup(second)
            key = first.execute("SELECT mention_key FROM person").fetchone()[0]
            migrate(first)
            migrate(second)
            self.assertEqual(first.execute("SELECT mention_key FROM person").fetchone()[0], key)
            uid = first.execute("SELECT uuid FROM person").fetchone()[0]
            self.assertEqual(UUID(uid).version, 4)
            self.assertEqual(second.execute("SELECT uuid FROM person").fetchone()[0], uid)
