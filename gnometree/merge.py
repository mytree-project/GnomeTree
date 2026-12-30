"""Apply the chosen comparison results atomically to the current session."""

import hashlib
import os
import shutil
import tempfile

from .comparison import SAME
from .database import sync_directory
from .dates import GeneDate
from .i18n import gettext as tr
from .media import managed_path

KEEP, TAKE, CLEAR, BOTH = range(4)
EMPTY = {
    "given": "", "surname": "", "married_surname": "", "notes": "", "sex": "unknown",
    "coordinates": (None, None), "portrait": None, "date": GeneDate(), "place_id": None,
    "title": "", "description": "", "document_text": "", "region": (),
}


def default_choice(field, old, new):
    return TAKE if field in EMPTY and old == EMPTY[field] else KEEP


def install(target, source, digest):
    dest = managed_path(target.root, digest)
    if dest.exists():
        with dest.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(tr("Uszkodzony plik multimedialny."))
        return
    with tempfile.NamedTemporaryFile(dir=dest.parent) as tmp:
        with managed_path(source.root, digest).open("rb") as src:
            shutil.copyfileobj(src, tmp)
        tmp.flush()
        tmp.seek(0)
        if hashlib.file_digest(tmp, "sha256").hexdigest() != digest:
            raise ValueError(tr("Uszkodzony plik multimedialny."))
        os.fsync(tmp.fileno())
        os.link(tmp.name, dest)
        target.on_rollback(lambda: dest.unlink(missing_ok=True))
    sync_directory(dest.parent)


def delete(store, item):
    key, kind = item.key, item.kind
    if kind == "person":
        store.delete_person(key)
    elif kind == "relationship":
        store.db.execute("DELETE FROM relationship WHERE kind=? AND a=? AND b=?", key)
    elif kind in ("person_media", "annotation", "event_media"):
        owner = "event_id" if kind == "event_media" else "person_id"
        store.db.execute(f"DELETE FROM {kind} WHERE {owner}=? AND media_id=?", key)
    elif kind == "place":
        store.db.execute("UPDATE event SET place_id=NULL WHERE place_id=?", (key,))
        store.db.execute("DELETE FROM place WHERE id=?", (key,))
    else:
        store.db.execute(f"DELETE FROM {kind} WHERE id=?", (key,))


def save(db, item, values, creating):
    kind, key = item.kind, item.key
    if kind == "relationship":
        db.execute("INSERT INTO relationship VALUES(?,?,?,?)", (*key, values["role"]))
        return
    if kind in ("person_media", "event_media"):
        db.execute(f"INSERT INTO {kind} VALUES(?,?)", key)
        return
    if kind == "annotation":
        db.execute("DELETE FROM annotation WHERE person_id=? AND media_id=?", key)
        db.executemany("INSERT INTO annotation(person_id,media_id,page,x,y,w,h) VALUES(?,?,?,?,?,?,?)",
                       ((*key, *region) for region in values["region"]))
        return
    if kind == "person":
        mid, x, y, zoom = values.pop("portrait") or (None, .5, .5, 1)
        values.update(portrait=mid, crop_x=x, crop_y=y, crop_zoom=zoom)
    if kind == "place":
        values["latitude"], values["longitude"] = values.pop("coordinates")
    if kind == "event":
        date = values.pop("date")
        members = values.pop("members")
        if item.extra["type"] == "custom" and not values["description"].strip():
            raise ValueError(tr("Wpisz opis wydarzenia własnego."))
    if creating:
        values.update(item.extra, id=key)
        columns = ",".join(values)
        marks = ",".join("?" for _ in values)
        db.execute(f"INSERT INTO {kind}({columns}) VALUES({marks})", tuple(values.values()))
    else:
        fields = ",".join(f"{k}=?" for k in values)
        db.execute(f"UPDATE {kind} SET {fields} WHERE id=?", (*values.values(), key))
    if kind == "event":
        db.execute("INSERT OR REPLACE INTO genealogical_date VALUES(?,?,?,?,?,?,?,?)", (key, *date.fields()))
        db.execute("DELETE FROM event_participant WHERE event_id=?", (key,))
        db.executemany("INSERT INTO event_participant VALUES(?,?,?)", ((key, *m) for m in members))


class Merge:
    def __init__(self, comparison):
        self.comparison = comparison
        self.decisions = {}

    def choose(self, result, field, choice):
        self.decisions[result.item.kind, result.item.key, field] = choice

    def choice(self, result, field):
        default = KEEP if field == "delete" else default_choice(field, *result.differences[field])
        return self.decisions.get((result.item.kind, result.item.key, field), default)

    def changes(self):
        for result in self.comparison.results:
            if result.status == SAME or result.blocked:
                continue
            if not result.incoming:
                if result.follows_edit:
                    media = self.comparison.lookup["media", result.item.key[1]]
                    if self.choice(media, "edited_digest") == TAKE:
                        yield result, None
                    continue
                if self.choice(result, "delete") == CLEAR:
                    yield result, None
                continue
            if result.follows_edit:
                # The rectangles are meaningful only on the matching edit.
                media = self.comparison.lookup["media", result.item.key[1]]
                if self.choice(media, "edited_digest") == TAKE:
                    yield result, result.item.values.copy()
                continue
            if result.old is None:
                yield result, result.item.values.copy()
                continue
            values = result.old.values.copy()
            for field, (old, new) in result.differences.items():
                choice = self.choice(result, field)
                if choice == TAKE:
                    values[field] = new
                elif choice == CLEAR:
                    values[field] = EMPTY[field]
                elif choice == BOTH:
                    values[field] = tuple(sorted(set(old) | set(new)))
            if values != result.old.values:
                yield result, values

    def apply(self, target):
        comp = self.comparison
        if comp.unresolved:
            raise ValueError(tr("Rozstrzygnij niejednoznaczne dopasowania."))
        if comp.local.revision != target.revision:
            raise ValueError(tr("Dane zmieniły się. Porównaj drzewa ponownie."))
        changes = list(self.changes())
        if not changes:
            return 0
        with target.atomic():
            for result, values in changes:
                # Free parent slots before adding replacements. Delete other
                # records last so cascading removals also affect edited rows.
                if result.old and result.item.kind == "relationship":
                    delete(target, result.old)
            for kind in ("place", "media", "person", "event", "relationship", "person_media",
                         "event_media", "annotation"):
                for result, values in changes:
                    if values is None or result.item.kind != kind:
                        continue
                    if kind == "media":
                        if not result.old:
                            install(target, comp.source, result.item.extra["digest"])
                        edited = values["edited_digest"]
                        if edited and (not result.old or edited != result.old.values["edited_digest"]):
                            install(target, comp.source, edited)
                    if kind == "relationship" and "a" in values:
                        values = dict(role=values["a"][1])
                    if kind == "person" and values["portrait"]:
                        mid = values["portrait"][0]
                        if mid in comp.edits:
                            media = comp.lookup["media", mid]
                            using_incoming = self.choice(media, "edited_digest") == TAKE
                            incoming_crop = not result.old or result.old.values["portrait"] != values["portrait"]
                            if using_incoming != incoming_crop:
                                values["portrait"] = (mid, .5, .5, 1)
                    save(target.db, result.item, values, result.old is None)
            for result, values in changes:
                if values is None and result.item.kind != "relationship":
                    delete(target, result.old)
            if target.home is None and not comp.local.people:
                target.set_home(comp.ids["person"].get(comp.source.home))
            validate_result(target)
        return len(changes)


def validate_result(store):
    if (store.one("SELECT 1 FROM vitals GROUP BY person_id,type HAVING count(*)>1")
            or store.one("SELECT 1 FROM spouses GROUP BY a,b HAVING count(*)>1")
            or store.one("SELECT 1 FROM relationship WHERE kind='parent' GROUP BY b HAVING count(*)>2")
            or store.one("SELECT 1 FROM relationship WHERE kind='parent' AND role IN ('father','mother') "
                         "GROUP BY b,role HAVING count(*)>1")):
        raise ValueError(tr("Sprzeczne relacje lub powtórzone wydarzenia. Sprawdź dopasowania."))
    if store.one("PRAGMA foreign_key_check"):
        raise ValueError(tr("Brak powiązanego rekordu."))
