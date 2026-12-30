"""Compare ordinary documents in the namespace of the open working copy."""

from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import backup, container_v2
from .dates import GeneDate
from .family import Family, TYPES, name
from .i18n import gettext as tr
from .media import file_type, managed_path, MEDIA_DIGESTS
from .mentions import MENTION
from .places import validate_coordinates


KINDS = {
    "person": "Osoby", "event": "Wydarzenia", "place": "Miejsca", "media": "Media",
    "relationship": "Relacje", "person_media": "Media osób", "event_media": "Media wydarzeń",
    "annotation": "Oznaczenia",
}
FIELDS = {
    "given": "Imiona", "surname": "Nazwisko", "married_surname": "Nazwisko po ślubie",
    "notes": "Notatki", "sex": "Płeć", "portrait": "Zdjęcie profilowe",
    "name": "Nazwa", "coordinates": "Współrzędne", "date": "Data", "place_id": "Miejsce",
    "description": "Opis", "title": "Tytuł", "members": "Uczestnicy",
    "show_on_timeline": "Pokaż na osi czasu", "is_document": "Dokument",
    "document_text": "Treść dokumentu", "edited_digest": "Edycja obrazu",
    "role": "Rola", "a": "Rodzic", "region": "Obszar i strona",
}
SAME, PARTIAL, NEW = range(3)


@contextmanager
def read_tree(filename, current=None):
    """Fully validate and detach the source. Never create an editable session."""
    path = Path(filename).resolve()
    if current and path.samefile(current):
        raise ValueError(tr("Wybierz inny dokument."))
    if path.suffix.lower() != ".gtree":
        raise ValueError(tr("Wybierz plik .gtree."))
    with TemporaryDirectory() as folder:
        root = Path(folder) / "tree"
        (root / "media").mkdir(parents=True)
        if container_v2.is_sqlite(path):
            container_v2.verify(path, root)
        else:
            backup.unpack_zip(path, root)
        with closing(Family(root)) as source:
            for digest, in source.rows(MEDIA_DIGESTS):
                with managed_path(root, digest).open("rb") as stream:
                    file_type(stream.read(16))
            tree = Tree(source)
        yield tree


def norm(text):
    return " ".join(text.casefold().split())


class Tree:
    def __init__(self, store):
        self.root = store.root
        self.revision = store.revision
        self.home = store.home
        self.people = self.rows(store, "person")
        self.places = self.rows(store, "place")
        self.media = self.rows(store, "media")
        self.events = self.rows(store, "event_details")
        self.relations = [dict(r) for r in store.rows("SELECT * FROM relationship")]
        self.links = {k: [tuple(r) for r in store.rows(f"SELECT * FROM {k}")]
                      for k in ("person_media", "event_media")}
        self.tags = [tuple(r) for r in store.rows(
            "SELECT person_id,media_id,page,x,y,w,h FROM annotation ORDER BY page,x,y,w,h")]
        self.vitals = defaultdict(dict)
        for loc in self.places.values():
            validate_coordinates(loc["latitude"], loc["longitude"])
        for e in self.events.values():
            e["members"] = {}
            e["date"] = GeneDate.from_row(e)
        if len(self.events) != store.one("SELECT count(*) FROM event")[0]:
            raise ValueError(tr("Brak daty wydarzenia."))
        for eid, pid, role in store.rows("SELECT event_id,person_id,role FROM event_participant"):
            e = self.events[eid]
            e["members"][pid] = role
            if role == "subject" and e["type"] in ("birth", "death"):
                self.vitals[pid][e["type"]] = e
        if any(not e["members"] for e in self.events.values()):
            raise ValueError(tr("Brak uczestników wydarzenia."))
        self.family = defaultdict(set)
        for a, b in store.rows("SELECT a,b FROM relationship UNION SELECT a,b FROM spouses"):
            for pid, other in ((a, b), (b, a)):
                relative = self.people[other]
                if relative["given"] or relative["surname"]:
                    self.family[pid].add(norm(name(relative)))

    @staticmethod
    def rows(store, table):
        return {r["id"]: dict(r) for r in store.rows(f"SELECT * FROM {table} ORDER BY id")}

    def caption(self, pid):
        p = self.people[pid]
        parts = [name(p), p["married_surname"]]
        for kind in ("birth", "death"):
            e = self.vitals[pid].get(kind)
            if e and (e["date"].start or e["place"]):
                parts.append(f'{tr(TYPES[kind])} {e["date"]} {e["place"]}'.strip())
        return " · ".join(filter(None, parts)) + f"  #{pid}"


def person_index(people):
    index = defaultdict(set)
    for pid, p in people.items():
        for surname in (p["surname"], p["married_surname"]):
            if surname or p["given"]:
                index[norm(p["given"]), norm(surname or p["surname"])].add(pid)
    return index


def person_score(left, right, a, b):
    score = int(bool(left.family[a] & right.family[b]))
    for kind in left.vitals[a].keys() & right.vitals[b].keys():
        x, y = left.vitals[a][kind], right.vitals[b][kind]
        if x["date"].start and y["date"].start:
            if x["date"] == y["date"]:
                score += 2
            elif x["year"] != y["year"]:
                score -= 3
        if x["place"] and norm(x["place"]) == norm(y["place"]):
            score += 1
    return score


@dataclass
class Item:
    kind: str
    key: object
    title: str
    values: dict
    extra: dict = field(default_factory=dict)


@dataclass
class Result:
    old: Item | None
    incoming: Item | None
    match: tuple | None = None
    blocked: bool = False
    follows_edit: bool = False

    @property
    def item(self):
        return self.incoming or self.old

    @property
    def status(self):
        if not self.incoming or self.match or self.blocked or self.follows_edit:
            return PARTIAL
        if not self.old:
            return NEW
        return SAME if self.old.values == self.incoming.values else PARTIAL

    @property
    def differences(self):
        if not self.old or not self.incoming:
            return {}
        return {k: (self.old.values[k], v) for k, v in self.incoming.values.items()
                if self.old.values[k] != v}


class Comparison:
    """Map all foreign keys before classifying individual records."""

    def __init__(self, local, source, assignments=None):
        self.local, self.source = local, source
        self.assignments = assignments or {}
        self.options = {}
        self.alternatives = {}
        self.unresolved = set()
        self.keys = {}
        self.ids = {}
        self._map_entities()
        old = self._items(local, False)
        incoming = self._items(source, True)
        self._pair_parents(old, incoming)
        self.results = []
        matches = {(kind, self.ids[kind][sid]): (kind, sid) for kind, sid in self.options}
        self.edits = {key for (kind, key), item in incoming.items()
                      if kind == "media" and (kind, key) in old
                      and old[kind, key].values["edited_digest"] != item.values["edited_digest"]}
        for key, item in incoming.items():
            self.results.append(Result(old.pop(key, None), item, matches.get(key)))
        # A proposed merge of non-identical profiles can also be declined.
        by_target = {(r.item.kind, r.item.key): r for r in self.results}
        for key, candidates in self.alternatives.items():
            kind, sid = key
            result = by_target[kind, self.ids[kind][sid]]
            if result.status == PARTIAL and result.old and result.incoming:
                self.options[key] = candidates
                result.match = key
        self.results.extend(Result(item, None) for item in old.values())
        self.lookup = {(r.item.kind, r.item.key): r for r in self.results}
        for result in self.results:
            if result.item.kind == "annotation" and result.item.key[1] in self.edits:
                result.follows_edit = result.status != SAME
        self._check_parents()

    def _check_parents(self):
        # A parent edge can be legal in either file but cyclic in their union.
        parents = defaultdict(set)
        for r in self.local.relations:
            if r["kind"] == "parent":
                parents[r["b"]].add(r["a"])
        for result in self.results:
            if result.item.kind != "relationship" or result.status != NEW:
                continue
            kind, parent, child = result.item.key
            if kind != "parent":
                continue
            pending, ancestors = [parent], set()
            while pending:
                node = pending.pop()
                if node not in ancestors:
                    ancestors.add(node)
                    pending.extend(parents[node])
            if child in ancestors or len(parents[child]) >= 2:
                result.blocked = True
            else:
                parents[child].add(parent)

    def _map(self, kind, src, dst, candidates):
        mapped = self.ids[kind] = {}
        used = set()
        next_id = max(dst, default=0) + 1
        for sid, row in src.items():
            choices, certain = candidates(sid, row)
            key = kind, sid
            chosen = self.assignments.get(key)
            if chosen is None and certain:
                chosen = choices[0]
            if choices and kind in ("person", "place"):
                self.alternatives[key] = choices
            if choices and (not certain or key in self.assignments):
                self.options[key] = choices
                if chosen is None:
                    self.unresolved.add(key)
            if chosen and (chosen not in dst or chosen in used):
                self.options[key] = choices
                self.unresolved.add(key)
                chosen = None
            if not chosen:
                chosen = next_id
                next_id += 1
            mapped[sid] = chosen
            used.add(chosen)
            if "mention_key" in row:
                prefix = "@" if kind == "person" else "^"
                original = row["mention_key"]
                if chosen in dst:
                    value = dst[chosen]["mention_key"]
                else:
                    occupied = any(dst[i]["mention_key"] == original for i in choices)
                    value = uuid4().hex if occupied else original
                self.keys[prefix, original] = value

    def _map_entities(self):
        a, b = self.source, self.local
        people = person_index(b.people)
        person_keys = {p["mention_key"]: i for i, p in b.people.items()}
        given_names = defaultdict(set)
        for i, p in b.people.items():
            if p["given"]:
                given_names[norm(p["given"])].add(i)

        def match_person(pid, p):
            if p["mention_key"] in person_keys:
                return [person_keys[p["mention_key"]]], True
            ids = set()
            for surname in (p["surname"], p["married_surname"]):
                ids.update(people[norm(p["given"]), norm(surname or p["surname"])])
            if not ids:
                # A missing surname can be the very information being added.
                partial = [i for i in given_names[norm(p["given"])]
                           if not (p["surname"] and b.people[i]["surname"])]
                return sorted(partial), False
            scores = {i: person_score(a, b, pid, i) for i in ids}
            choices = sorted(ids, key=lambda i: (-scores[i], i))
            return choices, len(ids) == 1 and scores[choices[0]] >= 0

        places = defaultdict(list)
        place_keys = {}
        for i, p in b.places.items():
            places[norm(p["name"])].append(i)
            place_keys[p["mention_key"]] = i

        def match_place(pid, p):
            if p["mention_key"] in place_keys:
                return [place_keys[p["mention_key"]]], True
            ids = places[norm(p["name"])]
            exact = [i for i in ids if all(b.places[i][k] == p[k] for k in ("latitude", "longitude"))]
            return exact or ids, len(exact or ids) == 1 and (bool(exact) or p["latitude"] is None
                                                           or b.places[ids[0]]["latitude"] is None)

        self._map("person", a.people, b.people, match_person)
        self._map("place", a.places, b.places, match_place)
        media = {m["digest"]: i for i, m in b.media.items()}
        self._map("media", a.media, b.media,
                  lambda i, m: ([media[m["digest"]]], True) if m["digest"] in media else ([], False))
        by_person = defaultdict(set)
        for i, e in b.events.items():
            for pid in e["members"]:
                by_person[e["type"], pid].add(i)

        def match_event(eid, e):
            members = {self.ids["person"][p]: role for p, role in e["members"].items()}
            actors = {p for p, role in members.items() if role != "participant"}
            fixed = (e["type"] in ("birth", "death") and bool(actors)
                     or e["type"] == "marriage" and len(actors) == 2)
            pool = set()
            for p in members:
                pool.update(by_person[e["type"], p])
            choices, exact = [], []
            fields = self._event_values(e, True)
            for i in sorted(pool):
                other = b.events[i]
                if fixed and not all(other["members"].get(p) == members[p] for p in actors):
                    continue
                if not fixed and other["members"] != members and not (e["title"] and e["title"] == other["title"]):
                    continue
                choices.append(i)
                if fields == self._event_values(other, False):
                    exact.append(i)
            return exact or choices, len(exact) == 1 or fixed and len(choices) == 1

        self._map("event", a.events, b.events, match_event)

    def _text(self, text):
        def replace(m):
            key = self.keys.get((m[1], m[3]))
            return m[0][:m.start(3)-m.start()] + key + ")" if key else m[0]
        return MENTION.sub(replace, text)

    def _id(self, kind, key, foreign):
        return self.ids[kind][key] if foreign and key is not None else key

    def _event_values(self, e, foreign):
        return dict(date=e["date"], title=e["title"], place_id=self._id("place", e["place_id"], foreign),
                    description=self._text(e["description"]) if foreign else e["description"],
                    show_on_timeline=e["show_on_timeline"],
                    members=tuple(sorted((self._id("person", p, foreign), r) for p, r in e["members"].items())))

    def _items(self, tree, foreign):
        items = {}

        def add(kind, key, title, values, **extra):
            items[kind, key] = Item(kind, key, title, values, extra)

        def mapped(kind, key):
            return self._id(kind, key, foreign)

        for pid, p in tree.people.items():
            values = {k: p[k] for k in ("given", "surname", "married_surname", "sex", "notes")}
            if foreign:
                values["notes"] = self._text(p["notes"])
            values["portrait"] = (mapped("media", p["portrait"]), p["crop_x"], p["crop_y"],
                                  p["crop_zoom"]) if p["portrait"] else None
            key = self.keys["@", p["mention_key"]] if foreign else p["mention_key"]
            add("person", mapped("person", pid), tree.caption(pid), values, mention_key=key)
        for pid, p in tree.places.items():
            key = self.keys["^", p["mention_key"]] if foreign else p["mention_key"]
            add("place", mapped("place", pid), p["name"],
                dict(name=p["name"], coordinates=(p["latitude"], p["longitude"])), mention_key=key)
        for mid, m in tree.media.items():
            values = {k: m[k] for k in ("name", "edited_digest", "is_document", "document_text")}
            if foreign:
                values["document_text"] = self._text(m["document_text"])
            add("media", mapped("media", mid), m["name"], values, digest=m["digest"], type=m["type"])
        for eid, e in tree.events.items():
            title = " · ".join(filter(None, (e["title"] or tr(TYPES[e["type"]]), str(e["date"]), e["place"],
                                               ", ".join(name(tree.people[p]) for p in e["members"]))))
            add("event", mapped("event", eid), title, self._event_values(e, foreign), type=e["type"])
        for r in tree.relations:
            a, b = mapped("person", r["a"]), mapped("person", r["b"])
            if r["kind"] == "sibling":
                a, b = sorted((a, b))
            kind = tr("Rodzeństwo") if r["kind"] == "sibling" else tr("Rodzic → dziecko")
            title = f'{kind} · {name(tree.people[r["a"]])} → {name(tree.people[r["b"]])}'
            add("relationship", (r["kind"], a, b), title, dict(role=r["role"]))
        for kind, links in tree.links.items():
            table = kind.split("_")[0]
            for owner, mid in links:
                key = mapped(table, owner), mapped("media", mid)
                title = items[table, key[0]].title + " · " + tree.media[mid]["name"]
                add(kind, key, title, {})
        tags = defaultdict(list)
        for pid, mid, *rect in tree.tags:
            tags[mapped("person", pid), mapped("media", mid)].append(tuple(rect))
        for key, regions in tags.items():
            add("annotation", key, items["person_media", key].title, dict(region=tuple(regions)))
        return items

    def _pair_parents(self, old, incoming):
        """Treat competing parents as a single choice, never append a third parent."""
        def slot(item):
            _, parent, child = item.key
            role = item.values["role"]
            if role not in ("father", "mother"):
                sex = (incoming.get(("person", parent)) or old["person", parent]).values["sex"]
                role = {"male": "father", "female": "mother"}.get(sex)
            return child, role

        remaining = defaultdict(list)
        existing = defaultdict(int)
        for key, item in old.items():
            if item.kind == "relationship" and item.key[0] == "parent":
                existing[item.key[2]] += 1
                if key not in incoming:
                    remaining[slot(item)].append(key)
        for key, item in incoming.items():
            if item.kind != "relationship" or item.key[0] != "parent" or key in old:
                continue
            child, role = slot(item)
            choices = remaining[child, role]
            if choices and (role or existing[child] >= 2):
                previous = old.pop(choices.pop(0))
                old[key] = previous
                previous.values = {"a": (previous.key[1], previous.values["role"])}
                item.values = {"a": (item.key[1], item.values["role"])}
