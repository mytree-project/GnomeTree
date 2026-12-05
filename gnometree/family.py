from collections import defaultdict

from .database import Database
from .dates import GeneDate

TYPES = {"birth": "Narodziny", "baptism": "Chrzest", "marriage": "Zawarcie małżeństwa",
         "death": "Śmierć", "custom": "Wydarzenie własne"}
ACTIONS = {"father": "Dodaj ojca", "mother": "Dodaj matkę", "brother": "Dodaj brata",
           "sister": "Dodaj siostrę", "son": "Dodaj syna", "daughter": "Dodaj córkę",
           "spouse": "Dodaj małżonka"}


def name(person):
    return " ".join(filter(None, (person["given"], person["surname"]))) or f"Osoba {person['id']}"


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
            dates[row["person_id"]].append(str(GeneDate.from_row(row)))
        words = query.casefold().split()
        result = []
        for p in self.rows("SELECT * FROM person ORDER BY surname,given,id"):
            fields = " ".join([name(p), *dates[p["id"]]]).casefold()
            if all(word in fields for word in words):
                result.append(p)
        return result

    def save_person(self, given="", surname="", notes="", pid=None):
        with self.atomic():
            if pid is None:
                pid = self.db.execute("INSERT INTO person DEFAULT VALUES").lastrowid
            self.db.execute("UPDATE person SET given=?,surname=?,notes=? WHERE id=?",
                            (given.strip(), surname.strip(), notes, pid))
            if self.home is None:
                self.set_home(pid)
        return pid

    def delete_person(self, pid):
        with self.atomic():
            self.db.execute("DELETE FROM person WHERE id=?", (pid,))
            self.db.execute("DELETE FROM event WHERE NOT EXISTS "
                            "(SELECT 1 FROM event_participant WHERE event_id=event.id)")
            if self.home is None:
                self.set_home(self.one("SELECT min(id) FROM person")[0])

    def relate(self, anchor, action, other):
        if anchor == other or action not in ACTIONS:
            raise ValueError("Wybierz dwie różne osoby i prawidłowy rodzaj relacji.")
        with self.atomic():
            if action == "spouse":
                if not self.one("SELECT 1 FROM spouses WHERE a=? AND b=?", (anchor, other)):
                    self.save_event("marriage", {anchor: "spouse", other: "spouse"})
            elif action in ("brother", "sister"):
                a, b = sorted((anchor, other))
                self.db.execute("INSERT OR IGNORE INTO relationship VALUES('sibling',?,?, '')", (a,b))
            else:
                parent, child = (other, anchor) if action in ("father", "mother") else (anchor, other)
                self.db.execute("INSERT INTO relationship VALUES('parent',?,?,?) "
                                "ON CONFLICT(kind,a,b) DO NOTHING", (parent, child, action))

    def relatives(self, pid):
        return {
            "Rodzice": [r[0] for r in self.rows("SELECT a FROM relationship WHERE kind='parent' AND b=?", (pid,))],
            "Małżonkowie": [r[0] for r in self.rows("SELECT DISTINCT b FROM spouses WHERE a=?", (pid,))],
            "Dzieci": [r[0] for r in self.rows("SELECT b FROM relationship WHERE kind='parent' AND a=?", (pid,))],
        }

    def unlink(self, pid, group, other):
        with self.atomic():
            if group == "Małżonkowie":
                self.db.execute("DELETE FROM event_participant WHERE person_id=? AND event_id IN "
                                "(SELECT event_id FROM spouses WHERE a=? AND b=?)", (pid,pid,other))
            else:
                a, b = (other,pid) if group == "Rodzice" else (pid,other)
                self.db.execute("DELETE FROM relationship WHERE kind='parent' AND a=? AND b=?", (a,b))

    def graph(self):
        graph = defaultdict(set)
        children = defaultdict(set)
        for r in self.rows("SELECT * FROM relationship"):
            a, b = r["a"], r["b"]
            step = 1 if r["kind"] == "parent" else 0
            graph[a].add((b,step))
            graph[b].add((a,-step))
            if step:
                children[a].add(b)
        for a,b in self.rows("SELECT a,b FROM spouses"):
            graph[a].add((b,0))
        # Siblings with known parents can be reached through their parent.
        # Avoid materializing all pairs of children of a prolific parent.
        return graph

    def participants(self, eid):
        return dict(self.rows("SELECT person_id,role FROM event_participant WHERE event_id=?", (eid,)))

    def event(self, eid):
        return self.one("SELECT e.*,d.* FROM event e JOIN genealogical_date d ON d.event_id=e.id "
                        "WHERE e.id=?", (eid,))

    def save_event(self, kind, people, when=GeneDate(), place="", title="", description="", eid=None):
        if kind not in TYPES or not people:
            raise ValueError("Wydarzenie wymaga co najmniej jednego uczestnika.")
        roles = list(people.values())
        if kind in ("birth","death","baptism") and roles.count("subject") > 1:
            raise ValueError("Wskaż jedną osobę, której dotyczy wydarzenie.")
        if "spouse" in roles and (kind != "marriage" or roles.count("spouse") > 2):
            raise ValueError("W małżeństwie można wskazać najwyżej dwoje małżonków.")
        if kind == "custom" and not (title.strip() or description.strip()):
            raise ValueError("Wpisz nazwę lub opis wydarzenia.")
        with self.atomic():
            if kind in ("birth","death"):
                for pid, role in people.items():
                    if role == "subject" and self.one("SELECT 1 FROM vitals WHERE person_id=? AND type=? AND id<>?",
                                                     (pid,kind,eid or -1)):
                        raise ValueError("Osoba ma już takie wydarzenie. Edytuj istniejący wpis.")
            if eid is None:
                eid = self.db.execute("INSERT INTO event(type) VALUES(?)", (kind,)).lastrowid
            self.db.execute("UPDATE event SET type=?,title=?,place=?,description=? WHERE id=?",
                            (kind,title.strip(),place.strip(),description.strip(),eid))
            self.db.execute("INSERT OR REPLACE INTO genealogical_date VALUES(?,?,?,?,?,?,?,?)", (eid,*when.fields()))
            self.db.execute("DELETE FROM event_participant WHERE event_id=?", (eid,))
            self.db.executemany("INSERT INTO event_participant VALUES(?,?,?)",
                                [(eid,pid,role) for pid,role in people.items()])
        return eid

    def vital(self, pid, kind):
        return self.one("SELECT * FROM vitals WHERE person_id=? AND type=?", (pid,kind))

    def set_vital(self, pid, kind, when, place):
        row = self.vital(pid, kind)
        if row or when.start or place.strip():
            eid = row["id"] if row else None
            self.save_event(kind, self.participants(eid) if row else {pid:"subject"}, when, place,
                            row["title"] if row else "", row["description"] if row else "", eid)

    def timeline(self, pid):
        direct = {r[0] for r in self.rows("SELECT event_id FROM event_participant WHERE person_id=?", (pid,))}
        child = dict(self.rows("SELECT v.id,v.person_id FROM vitals v JOIN relationship r "
                               "ON v.person_id=r.b WHERE r.kind='parent' AND r.a=? AND v.type='birth'", (pid,)))
        items = [(self.event(e),child.get(e)) for e in direct | child.keys()]
        return sorted(items,key=lambda pair:(GeneDate.from_row(pair[0]).sort_key(),pair[0]["id"]))

