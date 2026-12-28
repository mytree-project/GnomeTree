"""Suggestions only. Local row ids never cross the document boundary."""

from collections import defaultdict
from dataclasses import dataclass

from .dates import GeneDate
from .family import name
from .i18n import gettext as tr


def normalized(value):
    return " ".join(value.casefold().split())


def profiles(store):
    result = {p["id"]: dict(p, dates={}, family=set())
              for p in store.rows("SELECT * FROM person ORDER BY surname,given,id")}
    for v in store.rows("SELECT * FROM vitals"):
        result[v["person_id"]]["dates"][v["type"]] = (GeneDate.from_row(v), v["place"])
    for kind, a, b in store.rows("SELECT kind,a,b FROM relationship UNION ALL SELECT 'spouse',a,b FROM spouses"):
        for pid, relative, role in ((a, b, kind), (b, a, "child" if kind == "parent" else kind)):
            other = result[relative]
            if other["given"] or other["surname"]:
                result[pid]["family"].add((role, normalized(name(other))))
    return result


def caption(p):
    parts = [name(p), p["married_surname"]]
    for kind, title in (("birth", tr("ur.")), ("death", tr("zm."))):
        if kind in p["dates"]:
            date, place = p["dates"][kind]
            if date.start or place:
                parts.append(f"{title} {date} {place}".strip())
    return " · ".join(filter(None, parts)) + f'  #{p["id"]}'


@dataclass
class Suggestion:
    candidates: list
    choice: int | None  # None requires review, 0 skips, -1 creates a person
    reason: str


def compare(source, target, known):
    good, review = [], []
    for field in ("given", "surname", "married_surname", "sex"):
        a, b = normalized(source[field]), normalized(target[field])
        if a and b and not (field == "sex" and "unknown" in (a, b)):
            if a != b:
                review.append(f"{source[field]} / {target[field]}")
            elif field != "sex":
                good.append(source[field])
    for kind in source["dates"].keys() & target["dates"].keys():
        a, x = source["dates"][kind]
        b, y = target["dates"][kind]
        if a.start and b.start:
            if a == b:
                good.append(str(a))
            else:
                review.append(f"{a} / {b}")
        if x and y:
            if normalized(x) == normalized(y):
                good.append(x)
            else:
                review.append(f"{x} / {y}")
    if source["family"] & target["family"]:
        good.append(tr("Rodzina"))
    if known:
        good.insert(0, "UUID")
    return good, review


class Matching:
    def __init__(self, source, target):
        self.incoming = profiles(source)
        self.local = profiles(target)
        self.owners = {p["uuid"]: pid for pid, p in self.local.items()}
        self.owners.update(target.rows("SELECT uuid,person_id FROM person_alias"))
        index = defaultdict(set)
        for pid, p in self.local.items():
            for field in ("given", "surname", "married_surname"):
                if p[field]:
                    index[normalized(p[field])].add(pid)
        self.suggestions = {}
        for pid, p in self.incoming.items():
            owner = self.owners.get(p["uuid"])
            pool = {owner} if owner else set()
            for field in ("given", "surname", "married_surname"):
                pool.update(index.get(normalized(p[field]), ()))
            scores = {}
            for candidate in pool:
                good, review = compare(p, self.local[candidate], candidate == owner)
                # A shared surname alone with different given names is common in families.
                local = self.local[candidate]
                given = normalized(p["given"])
                same_given = given and given == normalized(local["given"])
                if candidate == owner or len(good) >= 2 or same_given or (good and not review):
                    scores[candidate] = good, review
            candidates = sorted(scores, key=lambda i: (i != owner, -len(scores[i][0]), i))
            if not candidates:
                choice = -1 if source.roles[pid] == "full" else None
                reason = tr("Brak dopasowania")
            else:
                first = candidates[0]
                good, review = scores[first]
                reason = ", ".join(good + review)
                # A confirmed alias or UUID disambiguates namesakes unless contradictory.
                stronger = any(not scores[i][1] and len(scores[i][0]) > len(good) - 1
                               for i in candidates[1:])
                if review or (len(candidates) > 1 and not owner) or stronger:
                    choice = None
                    reason = tr("Sprawdź dopasowanie") + " · " + reason
                else:
                    choice = first
            self.suggestions[pid] = Suggestion(candidates, choice, reason)
