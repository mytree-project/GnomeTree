import re
from collections import defaultdict
from datetime import date

from .database import Database
from .dates import GeneDate, format_numeric_date
from .i18n import gettext as tr
from .places import Place, validate_coordinates

TYPES = {
    "birth": "Narodziny",
    "baptism": "Chrzest",
    "marriage": "Zawarcie małżeństwa",
    "death": "Śmierć",
    "custom": "Wydarzenie własne",
}
ACTIONS = {
    "father": "Dodaj ojca",
    "mother": "Dodaj matkę",
    "brother": "Dodaj brata",
    "sister": "Dodaj siostrę",
    "son": "Dodaj syna",
    "daughter": "Dodaj córkę",
    "spouse": "Dodaj małżonka",
}


SEX = {"unknown": "Nieokreślona", "female": "Kobieta", "male": "Mężczyzna"}
RELATIVE_SEX = {
    "father": "male",
    "mother": "female",
    "brother": "male",
    "sister": "female",
    "son": "male",
    "daughter": "female",
}


def name(person):
    return " ".join(filter(None, (person["given"], person["surname"]))) or tr("Osoba {id}").format(id=person["id"])


def person_initials(person):
    given = person["given"].split()
    surname = re.split(r"[\s\-‐‑‒–—]+", person["surname"].strip())
    return (given[0][0].upper() if given else "") + next(
        (part[0].upper() for part in reversed(surname) if part), ""
    )


class Family(Database):
    @property
    def home(self):
        return self.one("SELECT home FROM settings")[0]

    def set_home(self, pid):
        self.db.execute("UPDATE settings SET home=?", (pid,))

    def person(self, pid):
        return self.one("SELECT * FROM person WHERE id=?", (pid,))

    def people(self, query=""):
        dates = defaultdict(list)
        for row in self.rows("SELECT * FROM vitals"):
            dt = GeneDate.from_row(row)
            values = dates[row["person_id"]]
            values.append(str(dt))
            for point in (dt.start, dt.end):
                if point:
                    parts = [str(point.year)]
                    if point.month:
                        parts.append(f"{point.month:02}")
                    if point.day:
                        parts.append(f"{point.day:02}")
                        values.append(format_numeric_date(date(point.year, point.month, point.day)))
                    values.extend(("-".join(parts), ".".join(reversed(parts))))
        words = query.casefold().split()
        result = []
        for p in self.rows("SELECT * FROM person ORDER BY surname,given,id"):
            fields = " ".join([name(p), p["married_surname"], *dates[p["id"]]]).casefold()
            if all(word in fields for word in words):
                result.append(p)
        return result

    def save_person(self, given="", surname="", notes="", pid=None, sex=None, married_surname=None):
        with self.atomic():
            if pid is None:
                pid = self.db.execute("INSERT INTO person DEFAULT VALUES").lastrowid
                self.save_event("birth", {pid: "subject"})
            self.db.execute(
                "UPDATE person SET given=?,surname=?,notes=? WHERE id=?",
                (given.strip(), surname.strip(), notes, pid),
            )
            if married_surname is not None:
                self.db.execute("UPDATE person SET married_surname=? WHERE id=?", (married_surname.strip(), pid))
            if sex is not None:
                self.db.execute("UPDATE person SET sex=? WHERE id=?", (sex, pid))
            if self.home is None:
                self.set_home(pid)
        return pid

    def delete_person(self, pid):
        with self.atomic():
            self.db.execute("DELETE FROM person WHERE id=?", (pid,))
            self.db.execute(
                "DELETE FROM event WHERE NOT EXISTS "
                "(SELECT 1 FROM event_participant WHERE event_id=event.id)"
            )
            if self.home is None:
                self.set_home(self.one("SELECT min(id) FROM person")[0])

    def relative_sex(self, anchor, action):
        if action == "spouse":
            return {"male": "female", "female": "male"}.get(self.person(anchor)["sex"])
        return RELATIVE_SEX.get(action)

    def parent_roles(self, pid):
        by_sex = {"male": "father", "female": "mother"}
        return {
            row["id"]: row["role"] if row["role"] in ("father", "mother") else by_sex.get(row["sex"])
            for row in self.rows(
                "SELECT p.id, r.role, p.sex FROM relationship r JOIN person p ON p.id=r.a "
                "WHERE r.kind='parent' AND r.b=?", (pid,),
            )
        }

    def relate(self, anchor, action, other, *, spouse_sex=None, share_parents=True, wedding_date=GeneDate(), wedding_place=""):
        if anchor == other or action not in ACTIONS:
            raise ValueError(tr("Wybierz dwie różne osoby i prawidłowy rodzaj relacji."))
        with self.atomic():
            sex = spouse_sex if action == "spouse" else RELATIVE_SEX.get(action)
            if sex:
                current = self.person(other)
                if current is None:
                    raise ValueError(tr("Wybrana osoba nie istnieje."))
                if current["sex"] not in (sex, "unknown"):
                    raise ValueError(tr("Wybrana relacja nie zgadza się z płcią zapisaną w profilu."))
                self.db.execute("UPDATE person SET sex=? WHERE id=?", (sex, other))
            if action == "spouse":
                if isinstance(wedding_place, str):
                    wedding_place = Place(wedding_place)
                if not self.one("SELECT 1 FROM spouses WHERE a=? AND b=?", (anchor, other)):
                    self.save_event("marriage", {anchor: "spouse", other: "spouse"}, wedding_date, wedding_place)
                elif wedding_date.start or wedding_place:
                    raise ValueError(tr("To małżeństwo jest już zapisane. Datę i miejsce można zmienić w wydarzeniu ślubu."))
            elif action in ("brother", "sister"):
                self._link_sibling(anchor, other, share_parents)
            else:
                parent, child = (other, anchor) if action in ("father", "mother") else (anchor, other)
                self.db.execute(
                    "INSERT INTO relationship VALUES('parent',?,?,?) ON CONFLICT(kind,a,b) DO NOTHING",
                    (parent, child, action),
                )

    def _link_sibling(self, anchor, other, share_parents):
        source = self.parent_roles(anchor)
        target = self.parent_roles(other)
        if share_parents:
            occupied = {role for role in target.values() if role}
            for parent, role in source.items():
                if parent not in target and role not in occupied:
                    self.db.execute(
                        "INSERT INTO relationship VALUES('parent',?,?,?)",
                        (parent, other, role or ""),
                    )
                    target[parent] = role
        if source.keys().isdisjoint(target):
            a, b = sorted((anchor, other))
            self.db.execute("INSERT OR IGNORE INTO relationship VALUES('sibling',?,?, '')", (a, b))

    def relatives(self, pid, *, include_inferred_siblings=True):
        parents = self.rows(
            "SELECT p.id FROM relationship r JOIN person p ON p.id=r.a "
            "WHERE r.kind='parent' AND r.b=? "
            "ORDER BY CASE "
            "WHEN r.role='father' THEN 0 WHEN r.role='mother' THEN 1 "
            "WHEN p.sex='male' THEN 0 WHEN p.sex='female' THEN 1 ELSE 2 END, p.id",
            (pid,),
        )
        spouses = self.rows(
            "SELECT s.b AS person_id, d.* FROM spouses s "
            "LEFT JOIN genealogical_date d ON d.event_id=s.event_id WHERE s.a=?",
            (pid,),
        )
        children = self.rows(
            "SELECT r.b AS person_id, v.kind, v.year, v.month, v.day, "
            "v.end_year, v.end_month, v.end_day FROM relationship r "
            "LEFT JOIN vitals v ON v.person_id=r.b AND v.type='birth' "
            "WHERE r.kind='parent' AND r.a=?",
            (pid,),
        )

        def date_key(row):
            when = GeneDate.from_row(row) if row["kind"] is not None else GeneDate()
            return when.sort_key(), row["person_id"]

        groups = {
            "Rodzice": [row["id"] for row in parents],
            "Małżonkowie": list(dict.fromkeys(row["person_id"] for row in sorted(spouses, key=date_key))),
            "Dzieci": [row["person_id"] for row in sorted(children, key=date_key)],
        }
        siblings = {
            b if a == pid else a
            for a, b in self.rows(
                "SELECT a,b FROM relationship WHERE kind='sibling' AND (a=? OR b=?)", (pid, pid)
            )
        }
        if include_inferred_siblings:
            siblings.update(
                row["b"] for row in self.rows(
                    "SELECT sibling.b FROM relationship own "
                    "JOIN relationship sibling ON sibling.kind='parent' AND sibling.a=own.a "
                    "WHERE own.kind='parent' AND own.b=? AND sibling.b<>own.b", (pid,),
                )
            )
        if siblings:
            groups["Rodzeństwo"] = sorted(siblings)
        return groups

    def editable_relations(self, pid):
        return self.relatives(pid, include_inferred_siblings=False)

    def unlink(self, pid, group, other):
        with self.atomic():
            if group == "Rodzeństwo":
                self.db.execute(
                    "DELETE FROM relationship WHERE kind='sibling' AND a=? AND b=?",
                    sorted((pid, other)),
                )
            elif group == "Małżonkowie":
                self.db.execute(
                    "DELETE FROM event_participant WHERE person_id=? AND event_id IN "
                    "(SELECT event_id FROM spouses WHERE a=? AND b=?)",
                    (pid, pid, other),
                )
            else:
                a, b = (other, pid) if group == "Rodzice" else (pid, other)
                self.db.execute("DELETE FROM relationship WHERE kind='parent' AND a=? AND b=?", (a, b))

    def spouse_pairs(self):
        return set(map(tuple, self.rows("SELECT DISTINCT a,b FROM spouses WHERE a<b")))

    def graph(self, spouses=None):
        graph = defaultdict(set)
        for r in self.rows("SELECT * FROM relationship"):
            a, b = r["a"], r["b"]
            step = 1 if r["kind"] == "parent" else 0
            graph[a].add((b, step))
            graph[b].add((a, -step))
        for a, b in self.spouse_pairs() if spouses is None else spouses:
            graph[a].add((b, 0))
            graph[b].add((a, 0))
        # Siblings with known parents can be reached through their parent.
        # Avoid materializing all pairs of children of a prolific parent.
        return graph

    def participants(self, eid):
        return dict(self.rows("SELECT person_id,role FROM event_participant WHERE event_id=?", (eid,)))

    def event(self, eid):
        return self.one("SELECT * FROM event_details WHERE id=?", (eid,))

    def calendar_events(self):
        return self.rows(
            "SELECT id,type,title,place,year,month,day, "
            "(SELECT group_concat(person_id) FROM ("
            "SELECT person_id FROM event_participant WHERE event_id=e.id ORDER BY person_id"
            ")) AS participant_ids FROM event_details e "
            "WHERE kind='exact' AND year IS NOT NULL AND month IS NOT NULL AND day IS NOT NULL "
            "ORDER BY year,id"
        )

    def mapped_events(self):
        return self.rows("SELECT * FROM event_details WHERE latitude IS NOT NULL ORDER BY id")

    def mapped_places_without_events(self):
        return self.rows(
            "SELECT id AS place_id, name AS place, latitude, longitude, NULL AS type FROM place p "
            "WHERE latitude IS NOT NULL AND NOT EXISTS (SELECT 1 FROM event WHERE place_id=p.id) "
            "ORDER BY p.id"
        )

    def set_place_coordinates(self, place_id, coordinates):
        validate_coordinates(*coordinates)
        updated = self.db.execute(
            "UPDATE place SET latitude=?, longitude=? WHERE id=?", (*coordinates, place_id)
        )
        if not updated.rowcount:
            raise ValueError(tr("Wybrane miejsce już nie istnieje."))

    def suggest_places(self, text, *, mapped_only=False):
        return self.rows(
            "SELECT * FROM place WHERE instr(casefold(name), ?) > 0 "
            "AND (NOT ? OR latitude IS NOT NULL) ORDER BY name,id LIMIT 12",
            (text.strip().casefold(), mapped_only),
        )

    def save_event(
        self, kind, people, when=GeneDate(), place="", title="", description="", eid=None,
        *, show_on_timeline=None,
    ):
        if kind not in TYPES or not people:
            raise ValueError(tr("Wydarzenie wymaga co najmniej jednego uczestnika."))
        roles = list(people.values())
        if kind in ("birth", "death", "baptism") and roles.count("subject") > 1:
            raise ValueError(tr("Wskaż jedną osobę, której dotyczy wydarzenie."))
        if "spouse" in roles and (kind != "marriage" or roles.count("spouse") > 2):
            raise ValueError(tr("W małżeństwie można wskazać najwyżej dwoje małżonków."))
        if kind == "custom" and not description.strip():
            raise ValueError(tr("Wpisz opis wydarzenia własnego."))
        with self.atomic():
            if kind == "marriage" and roles.count("spouse") == 2:
                pair = [p for p, role in people.items() if role == "spouse"]
                previous = self.one(
                    "SELECT event_id FROM spouses WHERE a=? AND b=? AND event_id IS NOT ?",
                    (*pair, eid),
                )
                if previous:
                    raise ValueError(
                        tr("To małżeństwo jest już zapisane. Otwórz je i wybierz „Edytuj wydarzenie”.")
                    )
            if kind in ("birth", "death"):
                for pid, role in people.items():
                    if role == "subject" and self.one(
                        "SELECT 1 FROM vitals WHERE person_id=? AND type=? AND id<>?",
                        (pid, kind, eid or -1),
                    ):
                        raise ValueError(tr("Osoba ma już takie wydarzenie. Edytuj istniejący wpis."))
            if eid is None:
                if show_on_timeline is None:
                    show_on_timeline = kind != "custom"
                eid = self.db.execute("INSERT INTO event(type) VALUES(?)", (kind,)).lastrowid
            location = Place(place) if isinstance(place, str) else place
            self.db.execute(
                "UPDATE event SET type=?,title=?,place_id=?,description=?,"
                "show_on_timeline=coalesce(?,show_on_timeline) WHERE id=?",
                (kind, title.strip(), location.resolve(self), description.strip(), show_on_timeline, eid),
            )
            self.db.execute(
                "INSERT OR REPLACE INTO genealogical_date VALUES(?,?,?,?,?,?,?,?)",
                (eid, *when.fields()),
            )
            self.db.execute("DELETE FROM event_participant WHERE event_id=?", (eid,))
            self.db.executemany(
                "INSERT INTO event_participant VALUES(?,?,?)",
                [(eid, pid, role) for pid, role in people.items()],
            )
        return eid

    def vital(self, pid, kind):
        return self.one("SELECT * FROM vitals WHERE person_id=? AND type=?", (pid, kind))

    def set_vital(self, pid, kind, when, place, *, deceased=None):
        """A death event may exist without a date or place."""
        if isinstance(place, str):
            place = Place(place)
        with self.atomic():
            row = self.vital(pid, kind)
            if kind == "death" and deceased is False and not when.start and not place:
                if row:
                    eid = row["id"]
                    if (
                        row["title"] or row["description"]
                        or len(self.participants(eid)) > 1
                        or self.one("SELECT 1 FROM event_media WHERE event_id=?", (eid,))
                    ):
                        raise ValueError(
                            tr("Zgon zawiera dodatkowe dane lub powiązania. "
                            "Aby go usunąć, użyj szczegółów wydarzenia.")
                        )
                    self.db.execute("DELETE FROM event WHERE id=?", (eid,))
                return
            if row or when.start or place or (kind == "death" and deceased is True):
                eid = row["id"] if row else None
                self.save_event(
                    kind,
                    self.participants(eid) if row else {pid: "subject"},
                    when,
                    place,
                    row["title"] if row else "",
                    row["description"] if row else "",
                    eid,
                )


    def lifespan_evidence(self):
        """Fully dated events that establish when a person was alive."""
        return self.rows(
            "SELECT p.person_id, d.year, d.month, d.day "
            "FROM event_participant p JOIN event e ON e.id=p.event_id "
            "JOIN genealogical_date d ON d.event_id=e.id "
            "WHERE e.type NOT IN ('birth', 'death') AND d.kind='exact' AND d.day IS NOT NULL "
            "UNION "
            "SELECT r.a, v.year, v.month, v.day FROM relationship r "
            "JOIN vitals v ON v.person_id=r.b "
            "WHERE r.kind='parent' AND v.type='birth' AND v.kind='exact' AND v.day IS NOT NULL"
        )

    def timeline(self, pid, *, hidden=False):
        """Return the visible or hidden events for a person, including their children's births."""
        direct = dict(self.rows("SELECT event_id,role FROM event_participant WHERE person_id=?", (pid,)))
        child = dict(
            self.rows(
                "SELECT v.id,v.person_id FROM vitals v JOIN relationship r "
                "ON v.person_id=r.b WHERE r.kind='parent' AND r.a=? AND v.type='birth'",
                (pid,),
            )
        )
        items = []
        for eid in direct.keys() | child.keys():
            event = self.event(eid)
            boundary = direct.get(eid) == "subject" and event["type"] in ("birth", "death")
            visible = bool(event["show_on_timeline"]) or boundary
            if visible != hidden:
                items.append((event, child.get(eid)))
        return sorted(items, key=lambda pair: (GeneDate.from_row(pair[0]).sort_key(), pair[0]["id"]))
