import base64
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from gnometree.backup import backup, restore
from gnometree.database import MIGRATIONS, migrate
from gnometree.dates import GeneDate, Point
from gnometree.demo import populate
from gnometree.family import Family
from gnometree.media import Library
from gnometree.places import Place
from gnometree.tree import Navigation, layout

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
)


class Dates(unittest.TestCase):
    def test_precision_and_grammar(self):
        for kind, expected in (
            ("exact", "maj 1850"),
            ("before", "przed majem 1850"),
            ("after", "po maju 1850"),
            ("about", "około maja 1850"),
        ):
            self.assertEqual(str(GeneDate(kind, Point(1850, 5))), expected)
        self.assertEqual(str(GeneDate()), "")
        self.assertEqual(str(GeneDate("exact", Point(1850))), "1850")
        self.assertEqual(str(GeneDate("after", Point(1887, 6, 15))), "po 15 czerwca 1887")
        self.assertEqual(
            str(GeneDate("between", Point(1850, 5, 12), Point(1860))), "między 12 maja 1850 a 1860"
        )

    def test_invalid_calendar_and_interval(self):
        Point(2000, 2, 29)
        for args in ((1900, 2, 29), (1850, 4, 31), (2001, None, 4), (1980, 0, None), (2001, 1, 0)):
            with self.assertRaises(ValueError):
                Point(*args)
        with self.assertRaises(ValueError):
            GeneDate("between", Point(1900), Point(1899))
        with self.assertRaises(ValueError):
            GeneDate("between", Point(1900))

    def test_predictable_order(self):
        keys = ["after", "exact", "before", "about"]
        ordered = sorted([GeneDate(), *[GeneDate(k, Point(1890)) for k in keys]], key=GeneDate.sort_key)
        self.assertEqual([x.kind for x in ordered], ["before", "about", "exact", "after", "unknown"])


class Archive(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.s = Family(self.base / "data")
        self.lib = Library(self.s)

    def tearDown(self):
        self.s.close()
        self.temp.cleanup()

    def person(self, first="Anna"):
        return self.s.save_person(first, "Testowa")

    def image(self):
        path = self.base / "fikcyjny.png"
        path.write_bytes(PNG)
        return path, self.lib.import_file(path)

    def test_populated_v2_archive_migrates_with_foreign_keys(self):
        root = self.base / "old-data"
        root.mkdir()
        with closing(sqlite3.connect(root / "archive.sqlite")) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            migrate(db, 2)
            db.execute("INSERT INTO person(id,given,sex) VALUES(3,'Anna','female'),(8,'Jan','male')")
            db.execute("UPDATE settings SET home=3")
            db.execute("INSERT INTO relationship VALUES('parent',3,8,'mother')")
            db.execute("INSERT INTO event(id,type,place) VALUES(6,'birth','Łódź')")
            db.execute("INSERT INTO event_participant VALUES(6,8,'subject')")
            db.execute("INSERT INTO genealogical_date(event_id,kind) VALUES(6,'unknown')")
            db.execute("INSERT INTO media VALUES(7,'test','Zdjęcie','image')")
            db.execute("INSERT INTO person_media VALUES(3,7)")
            db.execute("INSERT INTO annotation(person_id,media_id,x,y,w,h) VALUES(3,7,0,0,0.5,0.5)")
            db.execute("UPDATE person SET portrait=7 WHERE id=3")

        old = Family(root)
        try:
            self.assertEqual(old.home, 3)
            profile = old.person(3)
            self.assertEqual((profile["sex"], profile["portrait"], profile["crop_x"], profile["crop_y"]),
                             ("female", 7, 0.5, 0.5))
            self.assertEqual(old.relatives(8)["Rodzice"], [3])
            self.assertEqual(old.vital(8, "birth")["place"], "Łódź")
            media = Library(old).item(7)
            self.assertEqual((media["is_document"], media["document_text"]), (0, ""))
            self.assertEqual(old.one("SELECT page FROM annotation")[0], 0)
            self.assertEqual(old.one("PRAGMA foreign_keys")[0], 1)
            self.assertEqual(old.rows("PRAGMA foreign_key_check"), [])
            old.db.execute("DELETE FROM person_media WHERE person_id=3 AND media_id=7")
            self.assertIsNone(old.person(3)["portrait"])
        finally:
            old.close()

    def test_place_migration_from_named_events(self):
        with closing(sqlite3.connect(":memory:")) as db, db:
            migrate(db, 3)
            for place in ("Toruń", "Toruń", ""):
                db.execute("INSERT INTO event(type,place) VALUES('baptism',?)", (place,))
            migrate(db)
            self.assertEqual(list(db.execute("SELECT name,latitude,longitude FROM place")),
                             [("Toruń", None, None)])
            self.assertEqual(list(db.execute("SELECT place_id FROM event ORDER BY id")),
                             [(1,), (1,), (None,)])

    def test_shared_coordinates_ambiguous_names_and_atomic_edits(self):
        pid = self.person()
        people = {pid: "subject"}
        event = self.s.save_event("baptism", people, place="Łąki")
        place_id = self.s.event(event)["place_id"]
        self.s.set_vital(pid, "birth", GeneDate(), "łąki")
        self.s.save_event("baptism", people, place=Place("Łąki", (0, 0), place_id), eid=event)
        self.assertEqual(len(self.s.mapped_events()), 2)
        self.assertEqual(self.s.vital(pid, "birth")["latitude"], 0)
        for coords in ((20, None), (91, 0), (0, -181), (float("nan"), 0)):
            with self.assertRaises(ValueError):
                self.s.save_event("baptism", people, place=Place("Łąki", coords, place_id), eid=event)
        self.assertEqual(self.s.event(event)["longitude"], 0)
        self.s.set_vital(pid, "death", GeneDate(), "Łąki")
        self.assertIsNone(self.s.vital(pid, "death")["latitude"])
        self.assertEqual(len(self.s.suggest_places("ŁĄ")), 2)
        copy = self.base / "places.gtree"
        backup(self.s, copy)
        self.s.save_event("baptism", people, place=Place("Łąki", (None, None), place_id), eid=event)
        self.assertEqual(self.s.mapped_events(), [])
        restore(self.s, copy)
        self.assertEqual(len(self.s.mapped_events()), 2)

    def test_empty_first_home_reopen(self):
        self.assertIsNone(self.s.home)
        self.assertEqual(self.s.people(), [])
        a, b = self.person(), self.person("Jan")
        self.assertEqual(self.s.home, a)
        self.s.set_home(b)
        self.s.close()
        self.s = Family(self.base / "data")
        self.assertEqual(self.s.home, b)
        self.assertEqual(len(self.s.people()), 2)
        self.assertEqual(self.s.one("PRAGMA foreign_keys")[0], 1)

    def test_family_graph_panel_and_reuse(self):
        a, dad, mom, sib, partner, child = (self.person() for _ in range(6))
        for op, other in (
            ("father", dad),
            ("mother", mom),
            ("sister", sib),
            ("spouse", partner),
            ("son", child),
        ):
            self.s.relate(a, op, other)
            self.s.relate(a, op, other)
        self.assertCountEqual(self.s.relatives(a)["Rodzice"], [dad, mom])
        self.assertEqual(self.s.relatives(a)["Dzieci"], [child])
        self.assertEqual(self.s.relatives(a)["Małżonkowie"], [partner])
        self.assertEqual(self.s.relatives(a)["Rodzeństwo"], [sib])
        self.assertCountEqual(self.s.relatives(sib)["Rodzice"], [dad, mom])
        self.assertNotIn((sib, 0), self.s.graph()[a])
        self.assertEqual(self.s.person(sib)["sex"], "female")
        self.assertEqual(len(self.s.people()), 6)
        self.assertEqual(len(self.s.rows("SELECT id FROM event WHERE type='marriage'")), 1)

    def test_cycle_and_atomic_person_form(self):
        a, b, c = (self.person() for _ in range(3))
        self.s.relate(a, "son", b)
        self.s.relate(b, "daughter", c)
        with self.assertRaises(sqlite3.IntegrityError), self.s.atomic():
            self.person("Cofnięta")
            self.s.relate(c, "son", a)
        self.assertEqual(len(self.s.people()), 3)
        with self.assertRaises(ValueError):
            self.s.relate(a, "mother", a)

    def test_death_without_date_round_trip_and_correction(self):
        pid = self.person()
        self.assertIsNone(self.s.vital(pid, "death"))
        self.s.set_vital(pid, "death", GeneDate(), "")
        self.assertIsNone(self.s.vital(pid, "death"))
        self.s.set_vital(pid, "death", GeneDate(), "", deceased=True)
        eid = self.s.vital(pid, "death")["id"]
        self.assertEqual(GeneDate.from_row(self.s.vital(pid, "death")), GeneDate())
        self.s.close()
        self.s = Family(self.base / "data")
        self.assertEqual(self.s.vital(pid, "death")["id"], eid)
        self.assertIn(eid, [e["id"] for e, _ in self.s.timeline(pid)])
        date = GeneDate("about", Point(1900))
        self.s.set_vital(pid, "death", date, "Kraków", deceased=True)
        self.assertEqual(self.s.vital(pid, "death")["id"], eid)
        self.assertEqual(GeneDate.from_row(self.s.vital(pid, "death")), date)
        self.assertEqual(self.s.vital(pid, "death")["place"], "Kraków")
        self.s.set_vital(pid, "death", GeneDate(), "", deceased=True)
        self.assertEqual(self.s.vital(pid, "death")["id"], eid)
        self.s.set_vital(pid, "death", GeneDate(), "", deceased=False)
        self.assertIsNone(self.s.vital(pid, "death"))
        self.assertNotIn(eid, [e["id"] for e, _ in self.s.timeline(pid)])
        self.assertIsNotNone(self.s.vital(pid, "birth"))

    def test_death_correction_preserves_linked_information(self):
        pid = self.person()
        other = self.person("Ewa")
        eid = self.s.save_event("death", {pid: "subject", other: "participant"})
        with self.assertRaises(ValueError):
            self.s.set_vital(pid, "death", GeneDate(), "", deceased=False)
        self.assertEqual(self.s.vital(pid, "death")["id"], eid)
        self.assertEqual(self.s.participants(eid), {pid: "subject", other: "participant"})

    def test_dates_round_trip_and_search(self):
        a = self.person("Żaneta")
        for dt in (
            GeneDate(),
            GeneDate("exact", Point(1800)),
            GeneDate("after", Point(1800, 5)),
            GeneDate("before", Point(1800, 2, 1)),
            GeneDate("about", Point(1800)),
            GeneDate("between", Point(1800, 1), Point(1810)),
        ):
            self.s.set_vital(a, "birth", dt, "Kraków")
            self.assertEqual(GeneDate.from_row(self.s.vital(a, "birth")), dt)
        self.s.set_vital(a, "death", GeneDate("after", Point(1887, 6, 15)), "")
        self.assertEqual([p["id"] for p in self.s.people("żaneta 1887")], [a])
        self.assertEqual(len(self.s.people("1810")), 1)
        self.assertEqual(len(self.s.people("15 czerwca 1887")), 1)
        self.assertEqual(len(self.s.people("15.06.1887")), 1)
        self.assertEqual(len(self.s.people("1887-06-15")), 1)

    def test_anniversaries_include_only_full_exact_dates_once_per_event(self):
        a, b = self.person(), self.person("Jan")
        participants = {a: "participant", b: "participant"}
        self.assertEqual(self.s.calendar_events(), [])
        expected = []
        for point in (Point(1850, 12, 10), Point(1920, 12, 10), Point(2020, 2, 29)):
            expected.append(self.s.save_event(
                "custom", participants, GeneDate("exact", point), description="Wyjazd",
            ))
        for value in (
            GeneDate(), GeneDate("exact", Point(1900)), GeneDate("exact", Point(1900, 12)),
            GeneDate("about", Point(1900, 12, 10)), GeneDate("before", Point(1900, 12, 10)),
            GeneDate("after", Point(1900, 12, 10)),
            GeneDate("between", Point(1900, 12, 10), Point(1900, 12, 20)),
        ):
            self.s.save_event("custom", participants, value, description="Wyjazd")
        self.assertEqual([event["id"] for event in self.s.calendar_events()], expected)

    def test_shared_events_and_child_birth(self):
        a, b, c, d, e = [self.person() for _ in range(5)]
        self.s.relate(a, "son", c)
        self.s.relate(b, "son", c)
        self.s.set_vital(c, "birth", GeneDate("about", Point(1920)), "Poznań")
        eid = self.s.save_event(
            "custom",
            dict.fromkeys((a, b, c, d, e), "participant"),
            title="Przeprowadzka",
            description="Wspólny wyjazd.",
            show_on_timeline=True,
        )
        for p in (a, b):
            self.assertIn(
                (self.s.vital(c, "birth")["id"], c), [(x["id"], ch) for x, ch in self.s.timeline(p)]
            )
        people = self.s.participants(eid)
        del people[c]
        self.s.save_event(
            "custom",
            people,
            GeneDate("exact", Point(1925)),
            title="Emigracja",
            description="Wyjazd rodziny.",
            eid=eid,
        )
        for p in people:
            self.assertEqual(
                [x["title"] for x, _ in self.s.timeline(p) if x["id"] == eid], ["Emigracja"]
            )
        self.assertNotIn(eid, [x["id"] for x, _ in self.s.timeline(c)])
        self.s.relate(a, "spouse", b)
        marriage = self.s.one("SELECT event_id FROM spouses WHERE a=?", (a,))[0]
        self.s.save_event("marriage", self.s.participants(marriage), place="Gdynia", eid=marriage)
        for p in (a, b):
            self.assertEqual(
                [x["place"] for x, _ in self.s.timeline(p) if x["type"] == "marriage"], ["Gdynia"]
            )

    def test_timeline_visibility_preserves_events_and_relationships_after_reopen(self):
        from gnometree.documents import Documents

        documents = Documents(self.base / "profile")
        doc = documents.open()
        try:
            s = doc.store
            a, b, child = (s.save_person(name) for name in ("Anna", "Jan", "Ewa"))
            s.relate(a, "daughter", child)
            s.relate(b, "daughter", child)
            custom = s.save_event("custom", {a: "participant", b: "participant"}, description="Wyjazd")
            marriage_roles = {a: "spouse", b: "spouse"}
            marriage = s.save_event("marriage", marriage_roles)
            self.assertIn(marriage, [e["id"] for e, _ in s.timeline(a)])
            self.assertIn(custom, [e["id"] for e, _ in s.timeline(a, hidden=True)])
            self.assertNotIn(custom, [e["id"] for e, _ in s.timeline(b)])

            photo = self.base / "album.png"
            photo.write_bytes(PNG)
            library = Library(s)
            medium = library.import_file(photo)
            library.assign(medium, "person", a)
            library.assign(medium, "event", marriage)
            date = GeneDate("exact", Point(1958))
            s.save_event("marriage", marriage_roles, date, "Kraków", eid=marriage, show_on_timeline=False)
            s.save_event("marriage", marriage_roles, date, "Kraków", eid=marriage)
            birth = s.vital(child, "birth")["id"]
            s.save_event(
                "birth", {child: "subject", b: "participant"}, eid=birth, show_on_timeline=False,
            )
            death = s.save_event("death", {child: "subject", a: "participant"}, show_on_timeline=False)
            path = self.base / "rodzina.gtree"
            doc.save(path)
        finally:
            doc.discard()

        doc = documents.open(path)
        try:
            s = doc.store
            for pid in (a, b):
                visible = {event["id"] for event, _ in s.timeline(pid)}
                hidden = {event["id"]: related for event, related in s.timeline(pid, hidden=True)}
                self.assertTrue({custom, marriage, birth}.isdisjoint(visible))
                self.assertEqual(hidden[birth], child)
                self.assertIn(marriage, hidden)
            self.assertIn(death, {e["id"] for e, _ in s.timeline(a, hidden=True)})
            self.assertEqual({e["id"] for e, _ in s.timeline(child)}, {birth, death})
            self.assertEqual(s.vital(child, "death")["id"], death)
            self.assertEqual(s.relatives(a)["Małżonkowie"], [b])
            self.assertEqual(s.participants(marriage), marriage_roles)
            self.assertEqual(s.event(marriage)["year"], 1958)
            self.assertEqual(s.event(marriage)["place"], "Kraków")
            self.assertIsNotNone(s.one(
                "SELECT 1 FROM event_media WHERE event_id=? AND media_id=?", (marriage, medium),
            ))
        finally:
            doc.discard()

    def test_single_marker_per_owner_and_refocus(self):
        populate(self.s)
        graph, home = self.s.graph(), self.s.home
        nav = Navigation(home)
        view = layout(graph, home, 650, 480)
        self.assertLess(len(view.nodes), len(self.s.people()))
        self.assertEqual(
            view.hidden | view.hidden_children.keys(),
            {k for k in view.nodes if any(p not in view.nodes for p, _ in graph[k])},
        )
        owner = next(pid for pid in view.hidden if pid != home)
        nav.inspect(owner)
        self.assertEqual(nav.center, home)
        nav.focus(owner, True, view.nodes)
        renewed = layout(graph, nav.center, 650, 480, nav.page, nav.earlier)
        self.assertTrue(set(renewed.nodes) - set(view.nodes))
        self.assertEqual(self.s.home, home)
        self.assertEqual(layout({1: {(2, 1)}, 2: {(1, -1)}}, 1, 500, 350).hidden, set())

    def test_marker_on_high_degree_center_pages(self):
        graph = {0: {(i, 1) for i in range(1, 70)}}
        for n in range(1, 70):
            graph[n] = {(0, -1)}
        nav = Navigation(0)
        seen = set()
        for _ in range(69):
            v = layout(graph, 0, 600, 400, nav.page)
            self.assertEqual(v.hidden_children[0], set(graph) - set(v.nodes))
            seen.update(v.nodes)
            nav.focus(0, True)
        self.assertEqual(seen, set(graph))

    def test_document_filter_uses_mark_instead_of_file_type(self):
        _, image = self.image()
        doc = self.base / "akt.pdf"
        doc.write_bytes(b"%PDF-1.4\nfixture")
        pdf = self.lib.import_file(doc)
        self.lib.save_document(image, True, "Archiwum")
        self.assertEqual({r["id"] for r in self.lib.items()}, {image, pdf})
        self.assertEqual([r["id"] for r in self.lib.items(is_document=True)], [image])
        self.assertEqual([r["id"] for r in self.lib.items(is_document=False)], [pdf])
        self.lib.save_document(image, False, "Archiwum")
        self.assertEqual(self.lib.items(is_document=True), [])

    def test_media_import_annotations_unlink_and_delete(self):
        a, b = self.person(), self.person()
        source, mid = self.image()
        self.assertEqual(self.lib.import_file(source), mid)
        self.assertEqual(len(self.lib.items(unassigned=True)), 1)
        self.lib.assign(mid, "person", a)
        self.lib.portrait(a, mid)
        aid = self.lib.annotate(mid, b, (0.1, 0.2, 0.3, 0.4))
        self.lib.annotate(mid, b, (0.2, 0.2, 0.3, 0.4), aid)
        self.assertEqual(self.s.one("SELECT x FROM annotation")[0], 0.2)
        source.unlink()
        self.assertEqual(self.lib.path(mid).read_bytes(), PNG)
        self.assertEqual(self.lib.items(unassigned=True), [])
        self.lib.assign(mid, "person", a, False)
        self.assertIsNone(self.s.person(a)["portrait"])
        self.assertEqual(len(self.s.rows("SELECT * FROM annotation")), 1)
        self.lib.assign(mid, "person", b, False)
        self.assertEqual(len(self.lib.items(unassigned=True)), 1)
        self.assertEqual(len(self.s.rows("SELECT * FROM annotation")), 0)
        self.lib.remove(mid)
        self.assertFalse(any((self.s.root / "media").iterdir()))

    def test_shared_document_and_removal_consequences(self):
        a, b = self.person(), self.person()
        doc = self.base / "akt.pdf"
        doc.write_bytes(b"%PDF-1.4\nfixture")
        mid = self.lib.import_file(doc)
        e = self.s.save_event("marriage", {a: "spouse", b: "spouse"})
        f = self.s.save_event("baptism", {b: "subject"})
        self.assertEqual(self.lib.items(event_id=e), [])
        with self.assertRaisesRegex(ValueError, "powiąż medium z uczestnikiem"):
            self.lib.assign(mid, "event", e)
        self.lib.assign(mid, "person", a)
        self.assertEqual([item["id"] for item in self.lib.items(event_id=e)], [mid])
        self.assertEqual(self.lib.items(event_id=f), [])
        with self.assertRaises(ValueError):
            self.lib.assign(mid, "event", f)
        self.lib.assign(mid, "person", b)
        self.assertEqual(self.lib.eligible_events(mid).count(e), 1)
        for event in (e, f):
            self.lib.assign(mid, "event", event)
        self.lib.assign(mid, "person", b, False)
        self.s.delete_person(a)
        self.assertEqual(self.s.participants(e), {b: "spouse"})
        self.assertEqual(len(self.lib.items(unassigned=True)), 0)
        self.s.db.execute("DELETE FROM event WHERE id=?", (e,))
        self.assertEqual(self.s.rows("SELECT event_id FROM event_media")[0][0], f)
        self.lib.remove(mid)
        self.assertTrue(doc.exists())
        self.assertEqual(self.s.one("PRAGMA foreign_key_check"), None)

    def test_pdf_annotations_keep_pages_after_restore(self):
        person = self.person()
        source = self.base / "akt.pdf"
        source.write_bytes(b"%PDF-1.4\nfixture")
        mid = self.lib.import_file(source)
        first = self.lib.annotate(mid, person, (0.1, 0.1, 0.2, 0.2), page=0)
        second = self.lib.annotate(mid, person, (0.4, 0.4, 0.2, 0.2), page=1)
        self.lib.annotate(mid, person, (0.5, 0.5, 0.2, 0.2), second, page=1)
        snapshot = self.base / "annotations.gtree"
        backup(self.s, snapshot)
        self.lib.assign(mid, "person", person, False)
        self.assertEqual(self.s.rows("SELECT id FROM annotation"), [])
        restore(self.s, snapshot)
        self.assertEqual(
            [tuple(row) for row in self.s.rows("SELECT id, person_id, page, x FROM annotation ORDER BY id")],
            [(first, person, 0, 0.1), (second, person, 1, 0.5)],
        )

    def test_backup_restore_and_rejected_backup(self):
        a, b = self.person(), self.person("Jan")
        source, mid = self.image()
        self.lib.annotate(mid, a, (0, 0, 0.4, 0.4))
        self.s.set_home(b)
        archive = self.base / "backup.gtree"
        backup(self.s, archive)
        self.s.delete_person(b)
        self.lib.remove(mid)
        restore(self.s, archive)
        self.assertEqual(self.s.home, b)
        self.assertEqual(self.lib.path(mid).read_bytes(), source.read_bytes())
        self.assertEqual(self.s.one("SELECT person_id FROM annotation")[0], a)
        corrupt = self.base / "corrupt.gtree"
        with ZipFile(archive) as src, ZipFile(corrupt, "w") as dst:
            for n in src.namelist():
                dst.writestr(n, b"uszkodzone" if n.startswith("media/") else src.read(n))
        with self.assertRaises(ValueError):
            restore(self.s, corrupt)
        self.assertEqual(self.lib.path(mid).read_bytes(), PNG)
        with self.assertRaises(ValueError):
            backup(self.s, self.s.root / "archive.sqlite")

    def test_lock_migration_and_interrupted_restore(self):
        self.person()
        with self.assertRaises(ValueError):
            Family(self.s.root)
        self.s.close()
        root = self.base / "data"
        root.rename(self.base / "data.restore-old")
        self.s = Family(root)
        self.assertEqual(len(self.s.people()), 1)
        self.assertEqual(self.s.one("PRAGMA user_version")[0], len(MIGRATIONS))

    def test_restore_earlier_schema(self):
        old = self.base / "old.sqlite"
        connection = sqlite3.connect(old)
        migrate(connection, 1)
        connection.execute("INSERT INTO person(given) VALUES('Barbara')")
        connection.execute("UPDATE settings SET home=1")
        connection.commit()
        connection.close()
        archive = self.base / "previous.gtree"
        with ZipFile(archive, "w") as z:
            z.write(old, "archive.sqlite")
        restore(self.s, archive)
        self.assertEqual(self.s.person(self.s.home)["given"], "Barbara")
        self.assertEqual(self.s.person(self.s.home)["sex"], "unknown")
        self.assertEqual(self.s.one("PRAGMA user_version")[0], len(MIGRATIONS))

    def test_restore_keeps_existing_custom_events_visible(self):
        old = self.base / "old.sqlite"
        with closing(sqlite3.connect(old)) as db, db:
            migrate(db, 5)
            db.execute("INSERT INTO person(id,given) VALUES(1,'Barbara')")
            db.execute("INSERT INTO event(id,type,description) VALUES(1,'custom','Wyjazd')")
            db.execute("INSERT INTO genealogical_date(event_id,kind) VALUES(1,'unknown')")
            db.execute("INSERT INTO event_participant VALUES(1,1,'participant')")
        archive = self.base / "previous.gtree"
        with ZipFile(archive, "w") as z:
            z.write(old, "archive.sqlite")
        restore(self.s, archive)
        self.assertEqual([event["id"] for event, _ in self.s.timeline(1)], [1])
        self.assertEqual(self.s.timeline(1, hidden=True), [])

    def test_image_creation_rolls_back_with_outer_edit(self):
        with self.assertRaises(ValueError), self.s.atomic():
            self.image()
            raise ValueError("Anuluj")
        self.assertFalse(self.lib.items())
        self.assertFalse(any((self.s.root / "media").iterdir()))
        self.assertTrue((self.base / "fikcyjny.png").exists())

    def test_removing_and_reimporting_shared_file_in_transaction(self):
        source, mid = self.image()
        with self.assertRaises(ValueError), self.s.atomic():
            self.lib.remove(mid)
            raise ValueError("Anuluj")
        self.assertEqual(self.lib.path(mid).read_bytes(), source.read_bytes())
        with self.s.atomic():
            self.lib.remove(mid)
            new = self.lib.import_file(source)
        self.assertEqual(self.lib.path(new).read_bytes(), source.read_bytes())

    def test_edit_explicit_sibling_without_parent(self):
        a, b = self.person(), self.person()
        self.s.relate(a, "brother", b)
        self.assertEqual(self.s.editable_relations(b)["Rodzeństwo"], [a])
        self.assertEqual(self.s.relatives(b)["Rodzeństwo"], [a])
        self.s.unlink(b, "Rodzeństwo", a)
        self.assertFalse(self.s.graph().get(a))

    def test_shared_parent_identifies_siblings_with_or_without_explicit_relation(self):
        a, b, father, mother = (self.person() for _ in range(4))
        self.s.relate(a, "father", father)
        self.s.relate(b, "father", father)
        self.s.relate(a, "mother", mother)
        self.assertEqual(self.s.relatives(a)["Rodzeństwo"], [b])
        self.assertNotIn("Rodzeństwo", self.s.editable_relations(a))
        self.s.relate(a, "brother", b)
        self.assertCountEqual(self.s.relatives(b)["Rodzice"], [father, mother])
        self.assertEqual(self.s.relatives(a)["Rodzeństwo"], [b])
        self.assertNotIn("Rodzeństwo", self.s.editable_relations(a))

    def test_sibling_parent_defaults_preserve_existing_roles_and_can_be_disabled(self):
        a, b, c, father, mother, other_father = (self.person() for _ in range(6))
        self.s.relate(a, "father", father)
        self.s.relate(a, "mother", mother)
        self.s.relate(b, "father", other_father)
        self.s.relate(a, "brother", b)
        self.assertEqual(self.s.parent_roles(b), {other_father: "father", mother: "mother"})
        self.s.relate(a, "sister", c, share_parents=False)
        self.assertFalse(self.s.parent_roles(c))
        self.assertEqual(self.s.editable_relations(a)["Rodzeństwo"], [c])

    def test_repeated_marriage_uses_existing_event(self):
        a, b = self.person(), self.person()
        self.s.relate(a, "spouse", b)
        with self.assertRaises(ValueError):
            self.s.save_event("marriage", {a: "spouse", b: "spouse"}, place="Poznań")
        self.assertEqual(len(self.s.rows("SELECT id FROM event WHERE type='marriage'")), 1)

    def test_edit_marriage_rejects_an_existing_pair_without_changing_either_event(self):
        a, b, c = self.person(), self.person(), self.person()
        ab = {a: "spouse", b: "spouse"}
        ac = {a: "spouse", c: "spouse"}
        first = self.s.save_event("marriage", ab)
        second = self.s.save_event("marriage", ac)
        self.s.save_event("marriage", ab, place="Poznań", eid=first)
        with self.assertRaises(ValueError):
            self.s.save_event("marriage", {b: "spouse", a: "spouse"}, eid=second)
        self.assertEqual(self.s.participants(first), ab)
        self.assertEqual(self.s.participants(second), ac)

    def test_demo_requires_empty_data(self):
        self.person()
        with self.assertRaises(ValueError):
            populate(self.s)
        self.assertEqual(len(self.s.people()), 1)
