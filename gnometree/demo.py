"""Generate 96 fictional people only when the caller provides an empty archive."""

from .dates import GeneDate, Point
from .i18n import gettext as tr
from .places import Place

FEMALE = (
    "Anna",
    "Helena",
    "Julia",
    "Irena",
    "Jadwiga",
    "Maria",
    "Lucyna",
    "Zofia",
    "Ewa",
    "Janina",
    "Eliza",
)
MALE = (
    "Jan",
    "Leon",
    "Michał",
    "Antoni",
    "Tadeusz",
    "Wiktor",
    "Józef",
    "Adam",
    "Jerzy",
    "Aleksander",
    "Roman",
)
SURNAMES = (
    ("Leszczyńska", "Leszczyński"),
    ("Wierzbicka", "Wierzbicki"),
    ("Brzozowska", "Brzozowski"),
    ("Lipowska", "Lipowski"),
    ("Nowak", "Nowak"),
    ("Maj", "Maj"),
    ("Bukowska", "Bukowski"),
)


def populate(s):
    if s.home is not None:
        raise ValueError(tr("Dane demonstracyjne wymagają pustego archiwum."))
    serial = 0

    def person(year, female, family):
        nonlocal serial
        names = FEMALE if female else MALE
        pid = s.save_person(
            names[serial % len(names)],
            SURNAMES[family][0 if female else 1],
            "Postać fikcyjna z archiwum demonstracyjnego.",
            sex="female" if female else "male",
        )
        s.set_vital(pid, "birth", GeneDate("about", Point(year)), Place("Poznań", (52.408, 16.934)))
        serial += 1
        return pid

    with s.atomic():
        root = person(1900, True, 0)
        frontier = [(root, 0)]
        for depth in range(1, 6):
            parents = []
            for child, family in frontier:
                maternal = (family + depth + 1) % len(SURNAMES)
                mother = person(1900 - depth * 27 + 1, True, maternal)
                father = person(1900 - depth * 27, False, family)
                s.relate(child, "mother", mother)
                s.relate(child, "father", father)
                s.relate(mother, "spouse", father)
                parents.extend(((mother, maternal), (father, family)))
            frontier = parents
        partner = person(1898, False, 4)
        s.save_event(
            "marriage",
            {root: "spouse", partner: "spouse"},
            GeneDate("exact", Point(1922, 5)),
            Place("Gniezno", (52.535, 17.595)),
        )
        children = []
        for i in range(8):
            female = i % 2 == 0
            child = person(1923 + i * 2, female, 4)
            for parent in (root, partner):
                s.relate(parent, "daughter" if female else "son", child)
            children.append(child)
            for j in range(3):
                grandchild = person(1948 + i * 2 + j, j % 2 == 0, 4)
                s.relate(child, "daughter" if j % 2 == 0 else "son", grandchild)
        s.save_event(
            "custom",
            {pid: "participant" for pid in (root, partner, *children[:2])},
            GeneDate("between", Point(1925), Point(1927, 5)),
            Place("Poznań", (52.408, 16.934)),
            "Przeprowadzka rodziny",
            "Wspólny wpis demonstracyjny na liniach życia czterech osób.",
        )
        s.set_vital(root, "death", GeneDate("after", Point(1970, 6, 15)), "")
