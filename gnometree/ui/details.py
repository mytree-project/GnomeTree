from ..dates import GeneDate
from ..family import TYPES, name, person_initials
from .forms import EventForm
from .gtk import Adw, Gdk, GLib, Gtk
from .portrait import portrait_pixbuf
from .widgets import Dialog, box, button, choose, confirm, label, scroll, section


def person_link(win, pid, on_click=None):
    text = name(win.store.person(pid))
    w = button(text, lambda: (on_click or win.inspect)(pid), "flat")
    w.get_child().set_xalign(0)
    w.get_child().set_wrap(True)
    w.add_css_class("person-link")
    return w


def place_link(win, event, on_click=None):
    if event["latitude"] is None:
        return label(event["place"], "dim-label", True)

    def locate():
        if on_click:
            on_click()
        win.show_place(event)

    link = button(event["place"], locate, "flat")
    link.add_css_class("person-link")
    link.get_child().set_xalign(0)
    link.get_child().set_wrap(True)
    link.set_tooltip_text("Pokaż miejsce na mapie")
    return link


def media_links(win, parent, entity, target, open_medium=None):
    for mid, title in win.store.rows(
        f"SELECT m.id,m.name FROM media m JOIN {entity}_media l "
        f"ON l.media_id=m.id WHERE l.{entity}_id=? ORDER BY m.name",
        (target,),
    ):
        w = button(title, lambda k=mid: (open_medium or win.medium)(k), "flat")
        w.get_child().set_wrap(True)
        parent.append(w)


class Details(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, width_request=282)
        self.win = win
        self.add_css_class("details")
        self.scroller = scroll(None)
        self.append(self.scroller)

    def render(self, pid):
        win = self.win
        s = win.store
        p = s.person(pid)
        body = box(margin=16)
        self.scroller.set_child(body)
        self.scroller.get_vadjustment().set_value(0)
        bar = box(False)
        header = label("Profil osoby", "heading")
        header.set_hexpand(True)
        bar.append(header)
        bar.append(button("Zamknij profil", lambda: win.inspect(None), "flat", "window-close-symbolic"))
        body.append(bar)
        avatar = Adw.Avatar.new(68, " ".join(person_initials(p)), True)
        avatar.set_halign(Gtk.Align.CENTER)
        if p["portrait"]:
            try:
                pix = portrait_pixbuf(win.lib.path(p["portrait"]), p, 140)
                avatar.set_custom_image(Gdk.Texture.new_for_pixbuf(pix))
            except GLib.Error:
                pass
        body.append(avatar)
        heading = label(name(p), "title-2", True)
        heading.set_halign(Gtk.Align.CENTER)
        body.append(heading)
        if p["married_surname"]:
            body.append(label("Nazwisko po ślubie · " + p["married_surname"], wrap=True))
        body.append(button("Edytuj", lambda: win.person_form(pid), "pill"))
        if win.nav.center != pid or win.view != "tree":
            body.append(button("Pokaż na drzewie", lambda: win.focus_person(pid)))
        if s.home != pid:
            body.append(button("Ustaw jako osobę wyróżnioną", lambda: win.set_home(pid), "flat"))
        for key, title in (("birth", "Narodziny"), ("death", "Śmierć")):
            v = s.vital(pid, key)
            if v:
                section(body, title)
                body.append(label(str(GeneDate.from_row(v)) or "Data nieznana", wrap=True))
                if v["place"]:
                    body.append(place_link(win, v))
        section(body, "Relacje rodzinne")
        groups = s.relatives(pid)
        if not any(groups.values()):
            body.append(label("Brak powiązań", "dim-label"))
        for group, ids in groups.items():
            if ids:
                body.append(label(group, "caption-heading"))
                for other in ids:
                    body.append(person_link(win, other))
        if p["notes"]:
            section(body, "Notatki")
            body.append(label(p["notes"], wrap=True))
        section(body, "Fotografie i dokumenty")
        media_links(win, body, "person", pid)

        def assign(mid):
            win.lib.assign(mid, "person", pid)
            win.changed()

        body.append(
            button(
                "Powiąż medium",
                lambda: choose(
                    win,
                    "Wybierz medium",
                    lambda q: [(r["id"], r["name"]) for r in win.lib.items(q)],
                    assign,
                ),
                "flat",
            )
        )
        section(body, "Linia życia")
        for event, child in s.timeline(pid):
            card = box(spacing=3, margin=4)
            card.append(label(str(GeneDate.from_row(event)) or "Data nieznana", "caption-heading"))
            text = "Narodziny dziecka" if child else event["title"] or TYPES[event["type"]]
            w = button(text, lambda k=event["id"]: win.event_detail(k), "flat")
            w.get_child().set_wrap(True)
            w.get_child().set_xalign(0)
            card.append(w)
            if child:
                card.append(person_link(win, child))
            if event["place"]:
                card.append(place_link(win, event))
            body.append(card)
        body.append(button("Dodaj wydarzenie", lambda: EventForm(win, pid).open()))

        def delete():
            participants = s.one("SELECT count(*) FROM event_participant WHERE person_id=?", (pid,))[0]
            confirm(
                win,
                "Usunąć osobę?",
                f"{name(p)} · liczba powiązanych wydarzeń: {participants}. "
                "Usunięte zostaną jej relacje, oznaczenia i wydarzenia, w których była jedynym uczestnikiem. "
                "Wspólne wydarzenia i pliki pozostaną w archiwum.",
                "Usuń",
                lambda: win.delete_person(pid),
            )

        body.append(button("Usuń osobę", delete, "flat"))


class EventDetails(Dialog):
    def __init__(self, win, eid):
        s = win.store
        e = s.event(eid)
        super().__init__(win, e["title"] or TYPES[e["type"]], dismiss="Zamknij")
        self.body.append(label(str(GeneDate.from_row(e)) or "Data nieznana", "title-3", True))
        if e["place"]:
            self.body.append(place_link(win, e, self.close))
        if e["description"]:
            self.body.append(label(e["description"], wrap=True))
        section(self.body, "Uczestnicy")
        people = s.participants(eid)

        def member(pid):
            self.close()
            win.open_profile(pid)

        for pid, role in people.items():
            self.body.append(person_link(win, pid, member))
            if role in ("subject", "spouse"):
                self.body.append(label("Małżonek" if role == "spouse" else "Osoba główna", "dim-label"))
        section(self.body, "Fotografie i dokumenty")

        def medium(mid):
            self.close()
            win.medium(mid)

        media_links(win, self.body, "event", eid, medium)

        def add(mid):
            win.lib.assign(mid, "event", eid)
            self.close()
            win.changed()
            win.event_detail(eid)

        self.body.append(
            button(
                "Powiąż medium",
                lambda: choose(
                    win,
                    "Wybierz medium",
                    lambda q: [(r["id"], r["name"]) for r in win.lib.items(q, event_id=eid)],
                    lambda mid: win.guarded(lambda: add(mid)),
                ),
            )
        )

        def edit():
            self.close()
            EventForm(win, next(iter(people)), eid).open()

        self.body.append(button("Edytuj wydarzenie", edit))

        def delete():
            s.db.execute("DELETE FROM event WHERE id=?", (eid,))
            self.close()
            win.changed()

        self.body.append(
            button(
                "Usuń wydarzenie",
                lambda: confirm(
                    win,
                    "Usunąć wydarzenie?",
                    f"Wpis zniknie z linii życia uczestników ({len(people)}) i utraci powiązania z mediami. "
                    "Usunięcie małżeństwa usuwa również wynikającą z niego relację.",
                    "Usuń",
                    delete,
                ),
                "destructive-action",
            )
        )
