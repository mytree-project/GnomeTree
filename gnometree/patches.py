"""A patch is a freshly built GTREE snapshot containing only approved data."""

import re
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

from . import container_v2
from .dates import GeneDate
from .family import Family
from .i18n import gettext as tr
from .media import file_type, resolve_media
from .mentions import MENTION, mention_label


def references(text, keys):
    def replace(match):
        key = keys.get((match[1], match[3]))
        return match[0].replace(match[3] + ")", key + ")") if key else mention_label(match)
    return MENTION.sub(replace, text)


def insert(db, table, values):
    columns = ",".join(values)
    marks = ",".join("?" for _ in values)
    db.execute(f"INSERT INTO {table}({columns}) VALUES({marks})", tuple(values.values()))


class Selection:
    """One hop only. Adding an anchor never expands the selection."""

    def __init__(self, store, people, anchors=(), events=(), media=()):
        if not people:
            raise ValueError(tr("Wybierz przynajmniej jedną osobę."))
        self.store = store
        self.revision = store.revision
        self.full = set(people)
        self.media = set(media)
        self.candidates = set()
        self.required = set()
        self.optional = set()
        self.relations = []
        self.omitted = []
        for r in store.rows("SELECT * FROM relationship"):
            pair = {r["a"], r["b"]}
            if pair & self.full:
                self.candidates.update(pair - self.full)
                self.relations.append(r)
        self.participants = {}
        for eid, pid, role in store.rows("SELECT event_id,person_id,role FROM event_participant"):
            self.participants.setdefault(eid, {})[pid] = role
        for eid, kind in store.rows("SELECT id,type FROM event"):
            roles = self.participants.get(eid, {})
            if not self.full.intersection(roles):
                continue
            if (kind in ("birth", "death") and any(
                role == "subject" and pid in self.full for pid, role in roles.items()
            )) or (kind == "marriage" and sum(
                role == "spouse" and pid in self.full for pid, role in roles.items()
            ) == 2):
                self.required.add(eid)
            else:
                self.optional.add(eid)
        self.events = self.required | (self.optional & set(events))
        for eid in self.events:
            self.candidates.update(self.participants[eid].keys() - self.full)
        self.links = [(p, m) for p, m in store.rows("SELECT * FROM person_media") if m in self.media]
        self.candidates.update(p for p, _ in self.links if p not in self.full)
        requested = set(anchors) & self.candidates
        for eid in list(self.events):
            # Never turn an event about an omitted person into someone else's event.
            if any(p not in self.full and p not in requested and role != "participant"
                   for p, role in self.participants[eid].items()):
                self.events.remove(eid)
                self.omitted.append(eid)
        connected = {pid for r in self.relations for pid in (r["a"], r["b"])}
        connected.update(pid for pid, _ in self.links)
        connected.update(pid for eid in self.events for pid in self.participants[eid])
        self.anchors = requested & connected
        self.people = self.full | self.anchors
        self.places = {store.event(e)["place_id"] for e in self.events} - {None}
        self.event_links = [(e, m) for e, m in store.rows("SELECT * FROM event_media")
                            if e in self.events and m in self.media]

    def build(self, target):
        s = self.store
        if s.revision != self.revision:
            raise ValueError(tr("Dane zmieniły się. Przygotuj podgląd ponownie."))
        db = target.db
        db.execute("INSERT INTO patch_info VALUES('patch',1)")
        keys = {}
        for loc in sorted(self.places):
            row = dict(s.one("SELECT * FROM place WHERE id=?", (loc,)))
            keys["^", row["mention_key"]] = row["mention_key"]
            insert(db, "place", row)
        for pid in self.people:
            key = s.person(pid)["mention_key"]
            keys["@", key] = key
        for mid in sorted(self.media):
            row = dict(s.one("SELECT * FROM media WHERE id=?", (mid,)))
            row["document_text"] = references(row["document_text"], keys)
            insert(db, "media", row)
        for pid in sorted(self.people):
            p = dict(s.person(pid))
            anchor = pid in self.anchors
            p["notes"] = "" if anchor else references(p["notes"], keys)
            if anchor or p["portrait"] not in self.media:
                p.update(portrait=None, crop_x=.5, crop_y=.5, crop_zoom=1)
            insert(db, "person", p)
            db.execute("INSERT INTO patch_person VALUES(?,?)", (pid, "anchor" if anchor else "full"))
        for r in self.relations:
            if {r["a"], r["b"]} <= self.people:
                insert(db, "relationship", dict(r))
        for eid in sorted(self.events):
            event = dict(s.one("SELECT * FROM event WHERE id=?", (eid,)))
            event["description"] = references(event["description"], keys)
            insert(db, "event", event)
            db.execute("INSERT INTO genealogical_date VALUES(?,?,?,?,?,?,?,?)",
                       (eid, *GeneDate.from_row(s.event(eid)).fields()))
            for pid, role in self.participants[eid].items():
                if pid in self.people:
                    db.execute("INSERT INTO event_participant VALUES(?,?,?)", (eid, pid, role))
        for pid in self.anchors:
            # Dates are matching hints only. No places, free text or other participants.
            for v in s.rows("SELECT * FROM vitals WHERE person_id=?", (pid,)):
                if v["id"] not in self.events and v["year"] is not None:
                    db.execute("INSERT INTO event(id,type) VALUES(?,?)", (v["id"], v["type"]))
                    db.execute("INSERT INTO event_participant VALUES(?,?,'subject')", (v["id"], pid))
                    db.execute("INSERT INTO genealogical_date VALUES(?,?,?,?,?,?,?,?)",
                               (v["id"], *GeneDate.from_row(v).fields()))
        db.executemany("INSERT INTO person_media VALUES(?,?)",
                       ((p, m) for p, m in self.links if p in self.people))
        db.executemany("INSERT INTO event_media VALUES(?,?)", self.event_links)
        for tag in s.rows("SELECT * FROM annotation"):
            if tag["media_id"] in self.media and tag["person_id"] in self.people:
                insert(db, "annotation", dict(tag))
        target.materialize_media = lambda digest: resolve_media(s, digest)

    def save(self, documents, filename):
        with tempfile.TemporaryDirectory() as folder, closing(Family(Path(folder) / "patch")) as target:
            with target.atomic():
                self.build(target)
            validate(target)
            documents.export_snapshot(target, filename)


def validate(store):
    invalid = tr("Patch zawiera niespójne dane.")
    if not store.one("SELECT 1 FROM patch_info"):
        raise ValueError(tr("Wybierz patch zamiast zwykłego dokumentu."))
    if not store.one("SELECT 1 FROM patch_info WHERE kind='patch' AND version=1"):
        raise ValueError(tr("Nieobsługiwana wersja patcha."))
    roles = dict(store.rows("SELECT person_id,role FROM patch_person"))
    if "full" not in roles.values() or store.one("SELECT 1 FROM person_alias"):
        raise ValueError(invalid)
    # SQLite affinity alone permits blobs in text columns. Reject malformed
    # values here, before any of these fields reach GTK or the merge planner.
    for table in ("person", "place", "media", "event", "relationship", "annotation"):
        for column in store.rows(f"PRAGMA table_info({table})"):
            field, kind = column["name"], column["type"].lower()
            if store.one(f"SELECT 1 FROM {table} WHERE {field} IS NOT NULL AND typeof({field})<>?", (kind,)):
                raise ValueError(invalid)
            if kind == "text" and store.one(f"SELECT 1 FROM {table} WHERE instr({field},char(0))"):
                raise ValueError(invalid)
    if store.one("SELECT 1 FROM place WHERE id<=0 OR length(mention_key)<>32 OR mention_key GLOB '*[^0-9a-f]*'"):
        raise ValueError(invalid)
    if store.one("SELECT 1 FROM relationship r JOIN patch_person x ON x.person_id=r.a "
                 "JOIN patch_person y ON y.person_id=r.b WHERE x.role='anchor' AND y.role='anchor'"):
        raise ValueError(invalid)
    for p in store.rows("SELECT * FROM person"):
        if (p["id"] <= 0 or p["id"] not in roles or not re.fullmatch("[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", p["uuid"])
                or not re.fullmatch("[0-9a-f]{32}", p["mention_key"])
                or roles[p["id"]] == "anchor" and (p["notes"] or p["portrait"] is not None)):
            raise ValueError(invalid)
        if p["portrait"] is not None and not store.one(
            "SELECT 1 FROM person_media pm JOIN media m ON m.id=pm.media_id "
            "WHERE person_id=? AND media_id=? AND type='image'", (p["id"], p["portrait"])
        ):
            raise ValueError(invalid)
    for eid, kind in store.rows("SELECT id,type FROM event"):
        members = store.participants(eid)
        participants = list(members.values())
        row = store.event(eid)
        if row and not any(roles[p] == "full" for p in members):
            if (kind not in ("birth", "death") or participants != ["subject"]
                    or row["title"] or row["description"] or row["place_id"] is not None):
                raise ValueError(invalid)
        if (eid <= 0 or not row or not participants
                or kind in ("birth", "death", "baptism") and participants.count("subject") > 1
                or participants.count("spouse") > (2 if kind == "marriage" else 0)
                or GeneDate.from_row(row).fields() != tuple(store.one(
                    "SELECT kind,year,month,day,end_year,end_month,end_day FROM genealogical_date WHERE event_id=?",
                    (eid,)))):
            raise ValueError(invalid)
    if store.one("SELECT 1 FROM spouses GROUP BY a,b HAVING count(*)>1"):
        raise ValueError(invalid)
    if store.one("SELECT 1 FROM vitals GROUP BY person_id,type HAVING count(*)>1"):
        raise ValueError(invalid)
    for m in store.rows("SELECT * FROM media"):
        if m["id"] <= 0 or not m["digest"] or m["edited_digest"] == "":
            raise ValueError(invalid)
        for digest in filter(None, (m["digest"], m["edited_digest"])):
            with resolve_media(store, digest).open("rb") as stream:
                if file_type(stream.read(16)) != m["type"]:
                    raise ValueError(invalid)
    if store.one("SELECT 1 FROM annotation a JOIN media m ON m.id=a.media_id WHERE page>0 AND type='image'"):
        raise ValueError(invalid)
    return roles


@contextmanager
def read_patch(filename):
    path = Path(filename).resolve()
    if path.suffix.lower() != ".gtree" or not container_v2.is_sqlite(path):
        raise ValueError(tr("Wybierz patch w formacie GTREE v2."))
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "patch"
        (root / "media").mkdir(parents=True)
        try:
            container_v2.verify(path, root)
        except (TypeError, OverflowError, AttributeError) as error:
            raise ValueError(tr("Patch zawiera niespójne dane.")) from error
        with closing(Family(root)) as source:
            try:
                source.roles = validate(source)
            except (TypeError, OverflowError, AttributeError) as error:
                raise ValueError(tr("Patch zawiera niespójne dane.")) from error
            yield source
