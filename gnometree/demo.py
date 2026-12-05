"""An explicitly requested fictional archive, generated only in a fresh database."""
from .dates import GeneDate, Point


def populate(s):
    if s.home is not None:
        raise ValueError("Dane demonstracyjne wymagają pustego archiwum.")
    names = ("Anna", "Jan", "Helena", "Leon", "Julia", "Michał", "Irena", "Antoni")
    surnames = ("Leszczyńska", "Wierzbicki", "Brzozowska", "Lipowski")
    with s.atomic():
        def person(i,year):
            pid = s.save_person(names[i%len(names)],surnames[i%len(surnames)],"Postać fikcyjna z archiwum demonstracyjnego.")
            s.set_vital(pid,"birth",GeneDate("about",Point(year)),"Poznań")
            return pid

        root = person(0,1900)
        frontier = [root]
        serial = 1
        for depth in range(1,6):
            parents = []
            for child in frontier:
                pair = [person(serial+j,1900-depth*27+j) for j in range(2)]
                serial += 2
                s.relate(child,"mother",pair[0])
                s.relate(child,"father",pair[1])
                s.relate(pair[0],"spouse",pair[1])
                parents.extend(pair)
            frontier = parents
        partner = person(serial,1898)
        s.save_event("marriage",{root:"spouse",partner:"spouse"},GeneDate("exact",Point(1922,5)),"Gniezno")
        children = []
        for i in range(8):
            child = person(serial+i+1,1923+i*2)
            s.relate(root,"daughter",child)
            s.relate(partner,"daughter",child)
            children.append(child)
            for j in range(3):
                s.relate(child,"son",person(serial+10+i*3+j,1948+i*2+j))
        s.save_event("custom",{pid:"participant" for pid in (root,partner,*children[:2])},
                     GeneDate("between",Point(1925),Point(1927,5)),"Poznań","Przeprowadzka rodziny",
                     "Wspólny wpis demonstracyjny na liniach życia czterech osób.")
        s.set_vital(root,"death",GeneDate("after",Point(1970,6,15)),"")

