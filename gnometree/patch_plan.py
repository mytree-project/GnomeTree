"""Compile a reviewed set of parameterized writes against a disposable copy."""

import hashlib
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from uuid import uuid4

from .database import sync_directory
from .dates import GeneDate
from .family import TYPES, name
from .i18n import gettext as tr
from .matching import normalized
from .media import managed_path
from .patches import references


class Plan:
    def __init__(self, source, target, choices, omit=(), separate=()):
        self.source = source
        self.target = target
        self.revision = target.revision
        self.omit = set(omit)
        self.separate = set(separate)
        self.steps = []
        self.files = set()
        self.people = {}
        self.keys = {}
        self.events = {}
        self.places = {}
        self.changes = []
        self.warnings = []
        self.ambiguous = set()
        self.errors = []
        with closing(sqlite3.connect(":memory:")) as db:
            target.db.backup(db)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.create_function("casefold", 1, normalized)
            self.db = db
            self.map_people(choices)
            self.map_places()
            self.import_events()
            # A skipped event must not leave a link to a place that was never inserted.
            unused = {place[1] for place in self.places.values() if place and place[0] is None}
            self.keys = {k: v for k, v in self.keys.items() if v not in unused}
            self.details()
            self.relations()
            self.import_media()
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError(tr("Patch zawiera niespójne dane."))

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def write(self, sql, *args):
        result = self.db.execute(sql, args)
        self.steps.append((sql, args, result.lastrowid if sql.startswith("INSERT") else None))
        return result.lastrowid

    def map_people(self, choices):
        used = set()
        for pid, role in self.source.roles.items():
            p = self.source.person(pid)
            dest = choices.get(pid)
            if dest is None or dest == -1 and role == "anchor":
                self.errors.append(tr("Sprawdź dopasowanie") + " · " + name(p))
                continue
            if dest == 0:
                continue
            owner = self.one("SELECT id FROM person WHERE uuid=? UNION SELECT person_id FROM person_alias "
                             "WHERE uuid=?", p["uuid"], p["uuid"])
            if dest == -1:
                if owner:
                    self.errors.append(tr("UUID jest już przypisany") + " · " + name(p))
                    continue
                dest = self.write("INSERT INTO person(given,surname,sex,married_surname,uuid,mention_key) "
                                  "VALUES(?,?,?,?,?,?)", p["given"], p["surname"], p["sex"],
                                  p["married_surname"], p["uuid"], uuid4().hex)
                self.changes.append("+ " + name(p))
            elif dest in used or not self.target.person(dest):
                self.errors.append(tr("Wybierz inną osobę") + " · " + name(p))
                continue
            elif not owner:
                self.write("INSERT INTO person_alias VALUES(?,?)", p["uuid"], dest)
                self.changes.append(tr("Zapamiętaj dopasowanie") + " · " + name(p))
            elif owner[0] != dest:
                self.warnings.append(tr("UUID jest już przypisany") + " · " + name(p))
            used.add(dest)
            self.people[pid] = dest
            self.keys["@", p["mention_key"]] = self.one("SELECT mention_key FROM person WHERE id=?", dest)[0]

    def map_places(self):
        for e in self.source.rows("SELECT * FROM event_details ORDER BY id"):
            eid = e["id"]
            parts = self.source.participants(eid)
            if ("event", eid) in self.omit:
                continue
            if not any(self.source.roles[p] == "full" and p in self.people for p in parts):
                continue
            if any(p not in self.people for p in parts):
                self.warnings.append(tr("Pominięto wydarzenie bez uczestnika") + f" #{eid}")
                continue
            self.events[eid] = None
            loc = e["place_id"]
            if loc is None or loc in self.places:
                continue
            matches = list(self.db.execute("SELECT * FROM place WHERE casefold(name)=?",
                                           (normalized(e["place"]),)))
            exact = [r for r in matches if (r["latitude"], r["longitude"]) == (e["latitude"], e["longitude"])]
            compatible = [r for r in matches if e["latitude"] is None or r["latitude"] is None]
            pool = exact or compatible
            if len(pool) > 1:
                self.warnings.append(tr("Niejednoznaczne miejsce") + " · " + e["place"])
                self.places[loc] = None
                continue
            if pool:
                row = pool[0]
                dest, key = row["id"], row["mention_key"]
            else:
                # Allocate lazily when the event itself is accepted.
                dest, key = None, uuid4().hex
            self.places[loc] = (dest, key)
            old = self.source.one("SELECT mention_key FROM place WHERE id=?", (loc,))[0]
            self.keys["^", old] = key

    def place(self, e):
        loc = e["place_id"]
        if loc is None:
            return None
        dest, key = self.places[loc]
        if dest is None:
            # Several source records may describe the same location.
            shared = self.one("SELECT id,mention_key FROM place WHERE casefold(name)=? AND latitude IS ? AND longitude IS ?",
                              normalized(e["place"]), e["latitude"], e["longitude"])
            if shared:
                self.places[loc] = tuple(shared)
                self.keys["^", self.source.one("SELECT mention_key FROM place WHERE id=?", (loc,))[0]] = shared[1]
                return shared[0]
            dest = self.write("INSERT INTO place(name,latitude,longitude,mention_key) VALUES(?,?,?,?)",
                              e["place"], e["latitude"], e["longitude"], key)
            self.places[loc] = dest, key
            self.changes.append("+ " + e["place"])
        return dest

    def details(self):
        for pid, dest in self.people.items():
            if self.source.roles[pid] == "anchor" or ("details", pid) in self.omit:
                continue
            p = self.source.person(pid)
            local = self.one("SELECT * FROM person WHERE id=?", dest)
            for field, label in (("given", "Imiona"), ("surname", "Nazwisko"),
                                 ("married_surname", "Nazwisko po ślubie"), ("sex", "Płeć"), ("notes", "Notatki")):
                value = references(p[field], self.keys) if field == "notes" else p[field]
                empty = "unknown" if field == "sex" else ""
                if value == empty or normalized(value) == normalized(local[field]):
                    continue
                caption = f'{name(p)} · {tr(label)}'
                if local[field] == empty:
                    self.write(f"UPDATE person SET {field}=? WHERE id=?", value, dest)
                    self.changes.append(f"{caption} + {value}")
                else:
                    self.warnings.append(f"{caption} · {local[field]} / {value}")

    def relations(self):
        for kind, x, y, role in self.source.rows("SELECT * FROM relationship"):
            if ("relation", x, y, kind) in self.omit:
                continue
            a, b = self.people.get(x), self.people.get(y)
            text = f'{name(self.source.person(x))} → {name(self.source.person(y))}'
            if not a or not b:
                self.warnings.append(text)
                continue
            if kind == "sibling":
                a, b = sorted((a, b))
            if self.one("SELECT 1 FROM relationship WHERE kind=? AND a=? AND b=?", kind, a, b):
                continue
            if kind == "parent":
                parents = list(self.db.execute(
                    "SELECT p.*,r.role FROM relationship r JOIN person p ON p.id=r.a "
                    "WHERE b=? AND kind='parent'", (b,)))
                def parent_role(r, sex):
                    return r if r in ("father", "mother") else {"male": "father", "female": "mother"}.get(sex)
                incoming = parent_role(role, self.one("SELECT sex FROM person WHERE id=?", a)[0])
                if len(parents) >= 2 or incoming and any(parent_role(p["role"], p["sex"]) == incoming for p in parents):
                    self.warnings.append(tr("Rodzice") + " · " + ", ".join(map(name, parents)) + " / " + text)
                    continue
            try:
                self.write("INSERT INTO relationship VALUES(?,?,?,?)", kind, a, b, role)
            except sqlite3.IntegrityError:
                self.warnings.append(tr("Relacja utworzyłaby cykl przodek–potomek.") + " " + text)
            else:
                self.changes.append("+ " + text)

    def import_events(self):
        for eid in list(self.events):
            e = self.source.event(eid)
            if e["place_id"] is not None and self.places[e["place_id"]] is None:
                continue
            parts = {self.people[p]: role for p, role in self.source.participants(eid).items()}
            actors = {p for p, r in parts.items() if r != "participant"}
            fixed = (e["type"] in ("birth", "death") and bool(actors) or
                     e["type"] == "marriage" and len(actors) == 2)
            date = GeneDate.from_row(e)
            description = references(e["description"], self.keys)
            title = e["title"] or tr(TYPES[e["type"]])
            title += " · " + ", ".join(name(self.source.person(p)) for p in self.source.participants(eid))
            text = f'{title} #{eid} · {date} {e["place"]} · {description}'
            similar = []
            for local in self.db.execute(
                "SELECT e.* FROM event_details e JOIN event_participant p ON p.event_id=e.id "
                "WHERE e.type=? AND p.person_id=?", (e["type"], next(iter(actors or parts)))):
                roles = dict(self.db.execute("SELECT person_id,role FROM event_participant WHERE event_id=?",
                                             (local["id"],)))
                if roles == parts or fixed and all(roles.get(i) == parts[i] for i in actors):
                    similar.append(local)
            location = self.places[e["place_id"]][0] if e["place_id"] else None
            exact = [r for r in similar if GeneDate.from_row(r) == date and r["title"] == e["title"]
                     and r["description"] == description and r["place_id"] == location
                     and normalized(r["place"]) == normalized(e["place"])]
            if len(exact) > 1:
                self.warnings.append(tr("Niejednoznaczne wydarzenie") + " · " + text)
                continue
            if exact:
                self.events[eid] = exact[0]["id"]
            if self.events[eid] is None:
                if fixed and similar:
                    local = similar[0]
                    self.events[eid] = local["id"]
                    previous = GeneDate.from_row(local)
                    if date.start and not previous.start:
                        self.write("UPDATE genealogical_date SET kind=?,year=?,month=?,day=?,end_year=?,"
                                   "end_month=?,end_day=? WHERE event_id=?", *date.fields(), local["id"])
                        self.changes.append("+ " + str(date) + " · " + title)
                    elif date.start and date != previous:
                        self.warnings.append(f"{title} · {previous} / {date}")
                    if e["place_id"] and not local["place_id"]:
                        self.write("UPDATE event SET place_id=? WHERE id=?", self.place(e), local["id"])
                        self.changes.append("+ " + e["place"])
                    elif e["place_id"] and self.places[e["place_id"]][0] != local["place_id"]:
                        self.warnings.append(f'{title} · {local["place"]} / {e["place"]}')
                    for field, value in (("title", e["title"]), ("description", description)):
                        if value and not local[field]:
                            self.write(f"UPDATE event SET {field}=? WHERE id=?", value, local["id"])
                            self.changes.append("+ " + value)
                        elif value and value != local[field]:
                            self.warnings.append(f"{title} · {local[field]} / {value}")
                elif similar and eid not in self.separate:
                    self.ambiguous.add(eid)
                    self.warnings.append(tr("Podobne wydarzenie") + " · " + text)
                    continue
                else:
                    dest = self.write("INSERT INTO event(type,title,place_id,description,show_on_timeline) "
                                      "VALUES(?,?,?,?,?)", e["type"], e["title"], self.place(e),
                                      description, e["show_on_timeline"])
                    self.write("INSERT INTO genealogical_date VALUES(?,?,?,?,?,?,?,?)", dest, *date.fields())
                    self.events[eid] = dest
                    self.changes.append("+ " + text)
            dest = self.events[eid]
            for person, role in parts.items():
                old = self.one("SELECT role FROM event_participant WHERE event_id=? AND person_id=?", dest, person)
                if not old:
                    self.write("INSERT INTO event_participant VALUES(?,?,?)", dest, person, role)
                    self.changes.append(f'+ {title} → #{person}')
                elif old[0] != role:
                    self.warnings.append(f"{title} · {old[0]} / {role}")

    def import_media(self):
        for m in self.source.rows("SELECT * FROM media ORDER BY id"):
            mid = m["id"]
            if ("media", mid) in self.omit:
                continue
            local = self.one("SELECT * FROM media WHERE digest=?", m["digest"])
            text = references(m["document_text"], self.keys)
            if local:
                dest = local["id"]
                if m["is_document"] and not local["is_document"]:
                    self.write("UPDATE media SET is_document=1 WHERE id=?", dest)
                    self.changes.append("+ " + tr("Dokument") + " · " + m["name"])
                if text and not local["document_text"]:
                    self.write("UPDATE media SET document_text=? WHERE id=?", text, dest)
                    self.changes.append("+ " + text)
                elif text and text != local["document_text"]:
                    self.warnings.append(f'{m["name"]} · {local["document_text"]} / {text}')
            else:
                dest = self.write("INSERT INTO media(digest,name,type,edited_digest,is_document,document_text) "
                                  "VALUES(?,?,?,?,?,?)", m["digest"], m["name"], m["type"],
                                  m["edited_digest"], m["is_document"], text)
                self.files.update(filter(None, (m["digest"], m["edited_digest"])))
                self.changes.append("+ " + m["name"])
            for table, field, mapping in (("person_media", "person_id", self.people),
                                          ("event_media", "event_id", self.events)):
                for (other,) in self.source.rows(f"SELECT {field} FROM {table} WHERE media_id=?", (mid,)):
                    mapped = mapping.get(other)
                    if mapped and not self.one(f"SELECT 1 FROM {table} WHERE {field}=? AND media_id=?", mapped, dest):
                        self.write(f"INSERT INTO {table} VALUES(?,?)", mapped, dest)
                        label = tr("Osoby") if field == "person_id" else tr("Wydarzenia")
                        self.changes.append(f'+ {m["name"]} → {label} #{mapped}')
            if local and local["edited_digest"] != m["edited_digest"]:
                self.warnings.append(tr("Inna wersja obrazu. Pominięto kadr i oznaczenia.") + " " + m["name"])
                continue
            for tag in self.source.rows("SELECT * FROM annotation WHERE media_id=?", (mid,)):
                pid = self.people.get(tag["person_id"])
                values = (pid, dest, tag["x"], tag["y"], tag["w"], tag["h"], tag["page"])
                if pid and not self.one("SELECT 1 FROM annotation WHERE person_id=? AND media_id=? "
                                        "AND x=? AND y=? AND w=? AND h=? AND page=?", *values):
                    self.write("INSERT INTO annotation(person_id,media_id,x,y,w,h,page) VALUES(?,?,?,?,?,?,?)",
                               *values)
                    self.changes.append(f'+ {m["name"]} · {tr("Strona")} {tag["page"]+1} → #{pid}')
            for p in self.source.rows("SELECT * FROM person WHERE portrait=?", (mid,)):
                pid = self.people.get(p["id"])
                if not pid or ("details", p["id"]) in self.omit:
                    continue
                old = self.one("SELECT portrait FROM person WHERE id=?", pid)[0]
                if old is None:
                    self.write("UPDATE person SET portrait=?,crop_x=?,crop_y=?,crop_zoom=? WHERE id=?",
                               dest, p["crop_x"], p["crop_y"], p["crop_zoom"], pid)
                    self.changes.append(f'+ {tr("Zdjęcie profilowe")} · {name(p)}')
                elif old != dest:
                    self.warnings.append(f'{tr("Zdjęcie profilowe")} · {name(p)}')

    def install(self, digest):
        path = managed_path(self.target.root, digest)
        if path.exists():
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError(tr("Uszkodzony plik multimedialny."))
            return
        with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
            with managed_path(self.source.root, digest).open("rb") as src:
                shutil.copyfileobj(src, tmp)
            tmp.flush()
            tmp.seek(0)
            if hashlib.file_digest(tmp, "sha256").hexdigest() != digest:
                raise ValueError(tr("Uszkodzony plik multimedialny."))
            os.fsync(tmp.fileno())
            os.link(tmp.name, path)
            self.target.on_rollback(lambda: path.unlink(missing_ok=True))

    def apply(self):
        if self.errors:
            raise ValueError("\n".join(self.errors))
        if self.revision != self.target.revision:
            raise ValueError(tr("Dane zmieniły się. Przygotuj podgląd ponownie."))
        with self.target.atomic():
            for digest in sorted(self.files):
                self.install(digest)
            if self.files:
                sync_directory(self.target.root / "media")
            for sql, args, expected_id in self.steps:
                cursor = self.target.db.execute(sql, args)
                if expected_id is not None and cursor.lastrowid != expected_id:
                    raise ValueError(tr("Dane zmieniły się. Przygotuj podgląd ponownie."))
        return bool(self.steps)
