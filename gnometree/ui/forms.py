from ..i18n import gettext as tr

from ..dates import GeneDate
from ..family import ACTIONS, SEX, TYPES, name
from .gtk import Gtk
from .mentions import MentionTextView
from .place_input import PlaceInput
from .portrait import PortraitCrop, choose_image
from .widgets import (
    DateInput,
    Dialog,
    box,
    button,
    choose_file,
    choose_person,
    clear,
    combo,
    confirm,
    contents,
    entry,
    label,
    section,
)


def mention_field(parent, win, caption, text):
    section(parent, caption)
    field = MentionTextView(win, caption, text)
    field.set_size_request(-1, 74)
    parent.append(field)
    return field


class WeddingFields(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.date = DateInput(self, tr("Data ślubu"), GeneDate())
        self.place = PlaceInput(self, win, tr("Miejsce ślubu"))

    def values(self):
        return {"wedding_date": self.date.value(), "wedding_place": self.place.value()}


class PersonForm(Dialog):
    def __init__(self, win, pid=None, relation=None):
        super().__init__(
            win,
            tr("Edytuj osobę") if pid else tr(ACTIONS[relation[1]]) if relation else tr("Dodaj osobę"),
            height=1400,
        )
        self.pid, self.relation = pid, relation
        self.s = win.store
        p = self.s.person(pid) if pid else {}
        self.share_parents = None
        self.wedding = None
        self.pending_weddings = {}
        if relation:
            anchor, action = relation
            if action in ("brother", "sister") and self.s.parent_roles(anchor):
                self.share_parents = Gtk.CheckButton(label=tr("Przypisz wspólnych rodziców"), active=True)
                self.body.append(self.share_parents)
            if action == "spouse":
                self.wedding = WeddingFields(self.win)
                self.body.append(self.wedding)
            else:
                self.body.append(button(tr("Wybierz istniejącą osobę"), self.existing))
        self.given = entry(self.body, tr("Imię lub imiona"), p["given"] if pid else "")
        self.surname = entry(self.body, tr("Nazwisko"), p["surname"] if pid else "")
        self.married_surname = entry(
            self.body, tr("Nazwisko po ślubie"), p["married_surname"] if pid else ""
        )
        if self.wedding is not None:
            self.body.append(button(tr("Wybierz istniejącą osobę"), self.existing))
        self.relative_sex = self.s.relative_sex(*relation) if relation else None
        default_sex = self.relative_sex or "unknown"
        self.body.append(label(tr("Płeć"), "caption-heading"))
        self.sex = combo(map(tr, SEX.values()), list(SEX).index(p["sex"] if pid else default_sex))
        self.sex.set_sensitive(self.relative_sex is None)
        self.body.append(self.sex)
        self.dates, self.places = {}, {}
        for kind, title in (("birth", tr("Narodziny")), ("death", tr("Śmierć"))):
            section(self.body, title)
            row = self.s.vital(pid, kind)
            fields = self.body
            if kind == "death":
                self.deceased = Gtk.CheckButton(label=tr("Osoba zmarła"), active=row is not None)
                self.body.append(self.deceased)
                self.death_fields = box()
                self.body.append(self.death_fields)
                fields = self.death_fields
                fields.set_visible(self.deceased.get_active())
                self.deceased.connect(
                    "toggled", lambda check: self.death_fields.set_visible(check.get_active())
                )
            self.dates[kind] = DateInput(
                fields, tr("Data"), GeneDate.from_row(row) if row else GeneDate()
            )
            self.places[kind] = PlaceInput(fields, win, tr("Miejsce"), row)
        self.notes = mention_field(self.body, win, tr("Notatki"), p["notes"] if pid else "")
        section(self.body, tr("Zdjęcie profilowe"))
        self.portrait = p["portrait"] if pid else None
        self.portrait_label = label("", wrap=True)
        self.body.append(self.portrait_label)
        controls = box(False)
        controls.append(button(tr("Z biblioteki"), lambda: choose_image(win, self.set_image)))
        controls.append(button(tr("Z pliku"), lambda: choose_file(win, tr("Wybierz zdjęcie"), self.set_image)))
        controls.append(button(tr("Odłącz"), lambda: self.set_image(None)))
        self.body.append(controls)
        self.crop = PortraitCrop()
        self.body.append(self.crop)
        self.set_image(self.portrait, (p["crop_x"], p["crop_y"], p["crop_zoom"]) if pid else (0.5, 0.5, 1))
        section(self.body, tr("Relacje rodzinne"))
        self.relations = []
        self.removed = []
        self.parent_roles = self.s.parent_roles(pid) if pid else {}
        if pid:
            for group, ids in self.s.editable_relations(pid).items():
                self.relations.extend((group, i, False) for i in ids)
        self.related = box()
        self.body.append(self.related)
        row = box(False)
        self.action = combo(())
        self.available_actions = []
        row.append(self.action)
        row.append(button(tr("Wybierz osobę"), self.add_relative))
        self.body.append(row)
        self.show_relations()
        self.save(self.submit)
        if pid is not None:
            delete = button(tr("Usuń osobę"), self.confirm_delete, "flat", "edit-delete-symbolic")
            delete.update_property([Gtk.AccessibleProperty.LABEL], [delete.get_tooltip_text()])
            self.header.pack_end(delete)

    def confirm_delete(self):
        pid = self.pid
        person = self.s.person(pid)
        participants = self.s.one("SELECT count(*) FROM event_participant WHERE person_id=?", (pid,))[0]

        def delete():
            self.win.delete_person(pid)
            self.close()

        confirm(
            self.win,
            tr("Usunąć osobę?"),
            tr("{person} · liczba powiązanych wydarzeń: {count}. "
              "Usunięte zostaną jej relacje, oznaczenia i wydarzenia, w których była jedynym uczestnikiem. "
              "Wspólne wydarzenia i pliki pozostaną w archiwum.").format(person=name(person), count=participants),
            tr("Usuń"),
            delete,
        )

    def set_image(self, value, crop=(0.5, 0.5, 1)):
        self.portrait = value
        caption = self.win.lib.item(value)["name"] if isinstance(value, int) else value
        self.crop.load(self.win.lib.path(value) if isinstance(value, int) else value, crop)
        self.portrait_label.set_label(str(caption or tr("Brak zdjęcia")))

    def existing(self):
        anchor, action = self.relation
        birth = self.s.vital(anchor, "birth") if action in ("father", "mother") else None

        def select(pid):
            with self.s.atomic():
                self.link_to_anchor(pid)
                surname = self.married_surname.get_text().strip()
                if self.wedding is not None and surname:
                    self.s.db.execute("UPDATE person SET married_surname=? WHERE id=?", (surname, pid))
            self.close()
            self.win.changed(pid)

        choose_person(
            self.win, lambda pid: self.win.guarded(lambda: select(pid)), [anchor],
            sex=self.relative_sex, child_birth=GeneDate.from_row(birth) if birth else None,
        )

    def link_to_anchor(self, pid):
        anchor, action = self.relation
        self.s.relate(
            anchor, action, pid, spouse_sex=self.relative_sex,
            share_parents=self.share_parents is None or self.share_parents.get_active(),
            **(self.wedding.values() if self.wedding is not None else {}),
        )

    def add_relative(self):
        action = self.available_actions[self.action.get_selected()]
        child_birth = None
        if action in ("father", "mother"):
            try:
                child_birth = self.dates["birth"].value()
            except ValueError as exc:
                self.error.set_label(str(exc))
                self.error.set_visible(True)
                return
            self.error.set_visible(False)

        def add(pid):
            value = (action, pid, True)
            if value not in self.relations:
                self.relations.append(value)
                if action == "spouse":
                    self.pending_weddings[pid] = WeddingFields(self.win)
            self.show_relations()

        choose_person(self.win, add, [self.pid], child_birth=child_birth)

    def show_relations(self):
        clear(self.related)
        occupied = {
            group if new else self.parent_roles.get(pid)
            for group, pid, new in self.relations
            if group in ("father", "mother", "Rodzice")
        }
        available = [action for action in ACTIONS if action not in occupied]
        if available != self.available_actions:
            selected = self.action.get_selected()
            previous = self.available_actions[selected] if selected < len(self.available_actions) else None
            labels = [tr(ACTIONS[action]) for action in available]
            model = self.action.get_model()
            model.splice(0, model.get_n_items(), labels)
            self.action.set_selected(available.index(previous) if previous in available else 0)
            self.available_actions = available

        def remove(item):
            self.relations.remove(item)
            if item[0] == "spouse":
                self.pending_weddings.pop(item[1], None)
            if not item[2]:
                self.removed.append(item)
            self.show_relations()

        for item in self.relations:
            group, pid, _new = item
            row = box(False)
            text = label(f"{tr(ACTIONS.get(group, group))} · {name(self.s.person(pid))}", wrap=True)
            text.set_hexpand(True)
            row.append(text)
            row.append(
                button(tr("Odłącz relację"), lambda i=item: remove(i), "flat", "list-remove-symbolic")
            )
            self.related.append(row)
            if group == "spouse":
                self.related.append(self.pending_weddings[pid])

    def submit(self):
        deceased = self.deceased.get_active()
        dates = {
            kind: w.value() if kind != "death" or deceased else GeneDate()
            for kind, w in self.dates.items()
        }
        with self.s.atomic():
            pid = self.s.save_person(
                self.given.get_text(),
                self.surname.get_text(),
                contents(self.notes),
                self.pid,
                self.relative_sex or list(SEX)[self.sex.get_selected()],
                married_surname=self.married_surname.get_text(),
            )
            for kind, date in dates.items():
                self.s.set_vital(
                    pid, kind, date, self.places[kind].value() if kind != "death" or deceased else "",
                    deceased=deceased if kind == "death" else None,
                )
            if self.relation and self.relation[1] not in ("brother", "sister"):
                self.link_to_anchor(pid)
            for group, other, _new in self.removed:
                self.s.unlink(pid, group, other)
            for action, other, new in self.relations:
                if new and action not in ("brother", "sister"):
                    wedding = self.pending_weddings[other].values() if action == "spouse" else {}
                    self.s.relate(pid, action, other, **wedding)
            if self.relation and self.relation[1] in ("brother", "sister"):
                self.link_to_anchor(pid)
            for action, other, new in self.relations:
                if new and action in ("brother", "sister"):
                    self.s.relate(pid, action, other)
            mid = self.portrait
            if isinstance(mid, str):
                mid = self.win.import_validated(mid, "image")
            self.win.lib.portrait(pid, mid, self.crop.value())
        self.win.changed(pid)


class EventForm(Dialog):
    def __init__(self, win, pid, eid=None):
        super().__init__(win, tr("Edytuj wydarzenie") if eid else tr("Dodaj wydarzenie"))
        self.pid, self.eid = pid, eid
        self.s = win.store
        e = self.s.event(eid) if eid else None
        kind = e["type"] if e else "custom"
        self.kind = combo(map(tr, TYPES.values()), list(TYPES).index(kind))
        self.kind.set_sensitive(eid is None)
        self.body.append(label(tr("Rodzaj wydarzenia"), "caption-heading"))
        self.body.append(self.kind)
        self.title = entry(self.body, tr("Nazwa wydarzenia"), e["title"] if e else "")
        self.date = DateInput(self.body, tr("Data"), GeneDate.from_row(e) if e else GeneDate())
        self.place = PlaceInput(self.body, win, tr("Miejsce"), e)
        self.description = mention_field(self.body, win, tr("Opis"), e["description"] if e else "")
        self.show_on_timeline = Gtk.CheckButton(
            label=tr("Pokaż na linii życia"), active=bool(e["show_on_timeline"]) if e else kind != "custom",
        )
        self.body.append(self.show_on_timeline)
        self.timeline_hint = label(
            tr("Narodziny i śmierć wyznaczają granice linii życia osoby głównej."), "dim-label", True,
        )
        self.timeline_hint.set_visible(kind in ("birth", "death"))
        self.body.append(self.timeline_hint)
        section(self.body, tr("Uczestnicy"))
        self.people = self.s.participants(eid) if e else {pid: "participant"}
        self.members = box()
        self.body.append(self.members)
        self.body.append(button(tr("Dodaj uczestnika"), lambda: choose_person(win, self.add, self.people)))
        self.kind.connect("notify::selected", self.reset_roles)
        self.render()
        self.save(self.submit)

    def type(self):
        return list(TYPES)[self.kind.get_selected()]

    def reset_roles(self, *args):
        kind = self.type()
        self.show_on_timeline.set_active(kind != "custom")
        self.timeline_hint.set_visible(kind in ("birth", "death"))
        self.people = {p: "participant" for p in self.people}
        if kind != "custom":
            self.people[self.pid] = "spouse" if kind == "marriage" else "subject"
        self.render()

    def add(self, pid):
        spouse = self.type() == "marriage" and list(self.people.values()).count("spouse") < 2
        self.people[pid] = "spouse" if spouse else "participant"
        self.render()

    def render(self):
        clear(self.members)
        roles = {"participant": tr("Uczestnik")}
        if self.type() == "marriage":
            roles["spouse"] = tr("Małżonek")
        elif self.type() != "custom":
            roles["subject"] = tr("Osoba główna")

        def remove(pid):
            del self.people[pid]
            self.render()

        for pid, current in self.people.items():
            row = box(False)
            w = label(name(self.s.person(pid)), wrap=True)
            w.set_hexpand(True)
            row.append(w)
            selector = combo(roles.values(), list(roles).index(current))
            selector.connect(
                "notify::selected",
                lambda c, _p, k=pid: self.people.update({k: list(roles)[c.get_selected()]}),
            )
            row.append(selector)
            row.append(
                button(tr("Odłącz uczestnika"), lambda k=pid: remove(k), "flat", "list-remove-symbolic")
            )
            self.members.append(row)

    def submit(self):
        kind = self.type()
        if (
            not self.eid
            and kind in ("birth", "death", "baptism")
            and "subject" not in self.people.values()
        ):
            raise ValueError(tr("Wskaż osobę główną wydarzenia."))
        if not self.eid and kind == "marriage" and list(self.people.values()).count("spouse") != 2:
            raise ValueError(tr("Wybierz dwoje małżonków."))
        self.s.save_event(
            kind,
            self.people,
            self.date.value(),
            self.place.value(),
            self.title.get_text(),
            contents(self.description),
            self.eid,
            show_on_timeline=self.show_on_timeline.get_active(),
        )
        self.win.changed()
