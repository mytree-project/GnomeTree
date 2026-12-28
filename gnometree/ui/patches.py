"""Desktop selection and review dialogs for exchanging family fragments."""

from contextlib import ExitStack
from pathlib import Path

from ..dates import GeneDate
from ..family import TYPES, name
from ..i18n import gettext as tr
from ..matching import Matching, caption, profiles
from ..patch_plan import Plan
from ..patches import Selection, read_patch
from ..mentions import MENTION, mention_label
from .gtk import Adw, Gtk
from .widgets import Dialog, ERRORS, box, button, choose, choose_file, clear, combo, label, section


def event_text(store, eid, allowed=None):
    event = store.event(eid)
    people = ", ".join(name(store.person(pid)) for pid in store.participants(eid)
                       if allowed is None or pid in allowed)
    return " · ".join(filter(None, (event["title"] or tr(TYPES[event["type"]]), people,
                                    str(GeneDate.from_row(event)), event["place"], f"#{eid}")))


def relation_text(store, r):
    kind = tr("Rodzeństwo") if r["kind"] == "sibling" else tr("Rodzic → dziecko")
    return f'{kind} · {name(store.person(r["a"]))} → {name(store.person(r["b"]))}'


def check(parent, text, selected, key, *, inverse=False, update=None):
    widget = Gtk.CheckButton(active=(key in selected) != inverse)
    widget.set_child(label(text, wrap=True))

    def toggle(w):
        (selected.add if w.get_active() != inverse else selected.discard)(key)
        if update:
            update()

    widget.connect("toggled", toggle)
    parent.append(widget)
    return widget


class ExportDialog(Dialog):
    def __init__(self, win):
        super().__init__(win, tr("Utwórz patch…"))
        self.store = win.store
        self.people = set()
        self.events = set()
        self.media = set()
        self.anchors = set()
        self.profiles = profiles(self.store)
        self.back = button(tr("Wstecz"), lambda: self.page(self.index - 1))
        self.next = button(tr("Dalej"), lambda: self.win.guarded(self.advance), "suggested-action")
        self.header.pack_start(self.back)
        self.header.pack_end(self.next)
        self.page(0)

    def selection(self):
        return Selection(self.store, self.people, self.anchors, self.events, self.media)

    def advance(self):
        if self.index < 3:
            self.page(self.index + 1)
        else:
            choose_file(self.win, tr("Utwórz patch…"), self.write, True, ("*.gtree",),
                        initial_name="Patch.gtree")

    def write(self, filename):
        self.preview.save(self.win.document.documents, filename)
        self.close()
        self.win.toasts.add_toast(Adw.Toast.new(tr("Zapisano patch")))

    def page(self, index):
        self.index = index
        self.back.set_visible(index > 0)
        self.next.set_label(tr("Zapisz jako…") if index == 3 else tr("Dalej"))
        clear(self.body)
        self.next.set_sensitive(True)
        if index == 0:
            section(self.body, tr("Wybierz osoby z kartoteki"))
            search = Gtk.SearchEntry(placeholder_text=tr("Szukaj…"))
            self.body.append(search)
            result = box()
            self.body.append(result)

            def refresh(*_, limit=100):
                clear(result)
                found = self.store.people(search.get_text())
                for p in found[:limit]:
                    check(result, caption(self.profiles[p["id"]]), self.people, p["id"],
                          update=lambda: self.next.set_sensitive(bool(self.people)))
                if len(found) > limit:
                    result.append(button(tr("Pokaż więcej"), lambda: refresh(limit=limit + 100)))

            search.connect("search-changed", refresh)
            refresh()
            self.next.set_sensitive(bool(self.people))
            return
        s = self.selection()
        if index == 1:
            self.events.intersection_update(s.optional)
            section(self.body, tr("Wymagane wydarzenia"))
            for eid in sorted(s.required):
                self.body.append(label(event_text(self.store, eid), wrap=True))
            section(self.body, tr("Dodatkowe wydarzenia"))
            for eid in sorted(s.optional):
                check(self.body, event_text(self.store, eid), self.events, eid)
            section(self.body, tr("Media"))
            linked = {m for p, m in self.store.rows("SELECT * FROM person_media") if p in self.people}
            for mid, title in self.store.rows("SELECT id,name FROM media ORDER BY name"):
                check(self.body, ("★ " if mid in linked else "") + f"{title} · #{mid}", self.media, mid)
            self.body.append(label(tr("★ Powiązane z wybranymi osobami"), "dim-label"))
        elif index == 2:
            self.anchors.intersection_update(s.candidates)
            section(self.body, tr("Kotwice"))
            self.body.append(label(tr("Zaznacz osoby do połączenia. Kotwica zawiera UUID, imiona, nazwiska, "
                                      "płeć i daty urodzenia oraz śmierci. Pominięcie kotwicy wykluczy "
                                      "jej powiązania i wydarzenia, które jej wymagają."), wrap=True))
            for pid in sorted(s.candidates):
                check(self.body, caption(self.profiles[pid]), self.anchors, pid)
                for r in s.relations:
                    if pid in (r["a"], r["b"]):
                        self.body.append(label(relation_text(self.store, r), "dim-label", True))
                for eid in sorted(s.events | set(s.omitted)):
                    if pid in s.participants[eid]:
                        self.body.append(label(event_text(self.store, eid), "dim-label", True))
                for p, mid in s.links:
                    if p == pid:
                        self.body.append(label(self.win.lib.item(mid)["name"], "dim-label", True))
            if not s.candidates:
                self.body.append(label(tr("Brak dodatkowych powiązań.")))
        else:
            self.preview = s
            self.body.append(label(tr("Sprawdź zakres. Profile zawierają notatki. Treść wpisów i oryginały "
                                      "plików mogą ujawniać dane osób spoza wyboru."), "warning", True))
            for title, ids in ((tr("Osoby"), s.full), (tr("Kotwice"), s.anchors)):
                section(self.body, title)
                for pid in sorted(ids):
                    p = self.profiles[pid]
                    if pid in s.anchors:
                        p = dict(p, dates={kind: (date, "") for kind, (date, _) in p["dates"].items()})
                    self.body.append(label(caption(p), wrap=True))
                    if pid in s.full and p["notes"]:
                        self.body.append(label(MENTION.sub(mention_label, p["notes"]), "dim-label", True))
                    if pid in s.full and p["portrait"] in s.media:
                        self.body.append(label(tr("Zdjęcie profilowe") + " · " +
                                               self.win.lib.item(p["portrait"])["name"], wrap=True))
            section(self.body, tr("Rodzina"))
            for r in s.relations:
                if {r["a"], r["b"]} <= s.people:
                    self.body.append(label(relation_text(self.store, r), wrap=True))
            section(self.body, tr("Wydarzenia"))
            for eid in sorted(s.events):
                e = self.store.event(eid)
                description = MENTION.sub(mention_label, e["description"])
                self.body.append(label(event_text(self.store, eid, s.people) + "\n" + description, wrap=True))
            section(self.body, tr("Media"))
            for mid in sorted(s.media):
                m = self.win.lib.item(mid)
                people = [name(self.profiles[p]) for p, i in s.links if i == mid and p in s.people]
                events = [f"#{e}" for e, i in s.event_links if i == mid]
                self.body.append(label(" · ".join([m["name"], *people, *events]), wrap=True))
                if m["document_text"]:
                    self.body.append(label(MENTION.sub(mention_label, m["document_text"]), "dim-label", True))
                for tag in self.store.rows("SELECT * FROM annotation WHERE media_id=?", (mid,)):
                    if tag["person_id"] in s.people:
                        person = name(self.profiles[tag["person_id"]])
                        self.body.append(label(f'{tr("Strona")} {tag["page"]+1} · {person}', "dim-label", True))
            section(self.body, tr("Pominięto"))
            for pid in sorted(s.candidates - s.anchors):
                self.body.append(label(caption(self.profiles[pid]), wrap=True))
            for eid in sorted(s.optional - s.events):
                self.body.append(label(event_text(self.store, eid), wrap=True))


class ImportDialog(Dialog):
    def __init__(self, win, source):
        super().__init__(win, tr("Aplikuj patch…"), width=820)
        self.source = source
        self.match = Matching(source, win.store)
        self.choices = {pid: suggestion.choice for pid, suggestion in self.match.suggestions.items()}
        self.omit = set()
        self.separate = set()
        self.apply_button = self.save(self.apply, tr("Zastosuj"))
        self.body.append(label(tr("Sprawdź dopasowania i plan poniżej. Pola z różnymi wartościami "
                                  "zachowają lokalną treść. Kotwice służą wyłącznie do połączenia danych."),
                               wrap=True))
        for pid, suggestion in self.match.suggestions.items():
            person = self.match.incoming[pid]
            full = source.roles[pid] == "full"
            section(self.body, caption(person) + ("" if full else " · " + tr("Kotwica")))
            self.body.append(label(suggestion.reason, "dim-label", True))
            self.person_choice(pid, full, suggestion)
            if full:
                check(self.body, tr("Uzupełnij puste pola i zdjęcie profilowe"), self.omit,
                      ("details", pid), inverse=True, update=self.refresh)
        section(self.body, tr("Powiązania i dane do dołączenia"))
        for r in source.rows("SELECT * FROM relationship"):
            check(self.body, relation_text(source, r), self.omit,
                  ("relation", r["a"], r["b"], r["kind"]), inverse=True, update=self.refresh)
        for (eid,) in source.rows("SELECT id FROM event"):
            if any(source.roles[p] == "full" for p in source.participants(eid)):
                check(self.body, event_text(source, eid), self.omit, ("event", eid),
                      inverse=True, update=self.refresh)
        for mid, title in source.rows("SELECT id,name FROM media"):
            check(self.body, f"{title} · #{mid}", self.omit, ("media", mid), inverse=True, update=self.refresh)
        self.review = box()
        self.body.append(self.review)
        self.refresh()

    def person_choice(self, pid, full, suggestion):
        row = box(False)
        self.body.append(row)
        values = [None, 0]
        labels = [tr("Wybierz dopasowanie"), tr("Pomiń")]
        if full and self.match.incoming[pid]["uuid"] not in self.match.owners:
            values.append(-1)
            labels.append(tr("Dodaj jako nową osobę"))
        for candidate in suggestion.candidates:
            values.append(candidate)
            labels.append(caption(self.match.local[candidate]))
        dropdown = combo(labels, values.index(self.choices[pid]))
        dropdown.set_hexpand(True)
        row.append(dropdown)

        def changed(*_):
            self.choices[pid] = values[dropdown.get_selected()]
            self.refresh()

        def picked(person):
            if person not in values:
                values.append(person)
                dropdown.get_model().append(caption(self.match.local[person]))
            dropdown.set_selected(values.index(person))

        def search(query):
            return [(p["id"], caption(self.match.local[p["id"]])) for p in self.win.store.people(query)]

        dropdown.connect("notify::selected", changed)
        row.append(button(tr("Wskaż ręcznie"), lambda: choose(self.win, tr("Osoby"), search, picked),
                          icon="system-search-symbolic"))

    def refresh(self):
        self.apply_button.set_sensitive(False)
        clear(self.review)
        self.error.set_visible(False)
        try:
            self.plan = Plan(self.source, self.win.store, self.choices, self.omit, self.separate)
        except ERRORS as error:
            self.error.set_label(str(error))
            self.error.set_visible(True)
            return
        for eid in sorted(self.plan.ambiguous | self.separate):
            check(self.review, tr("Dodaj jako osobne wydarzenie") + " · " + event_text(self.source, eid),
                  self.separate, eid, update=self.refresh)
        for title, lines in ((tr("Sprawdź dopasowanie"), self.plan.errors),
                             (tr("Pominięto lub zachowano lokalne dane"), self.plan.warnings),
                             (tr("Plan zmian"), self.plan.changes)):
            if lines:
                section(self.review, title)
                self.review.append(label("\n".join(lines), wrap=True))
        if not self.plan.steps and not self.plan.errors:
            self.review.append(label(tr("Brak nowych danych.")))
        self.apply_button.set_sensitive(bool(self.plan.steps) and not self.plan.errors)

    def apply(self):
        self.plan.apply()
        self.win.changed()
        self.win.toasts.add_toast(Adw.Toast.new(
            tr("Zastosowano patch. Liczba zmian: {count}").format(count=len(self.plan.changes))))


def show_patch(win, filename):
    with ExitStack() as stack:
        source = stack.enter_context(read_patch(filename))
        dialog = ImportDialog(win, source)
        dialog.open()
        resources = stack.pop_all()
        dialog.dialog.connect("closed", lambda *_: resources.close())
        return dialog


def select_target(win, filename):
    def open_target(path):
        if Path(path).resolve() == Path(filename).resolve():
            raise ValueError(tr("Wybierz dokument docelowy."))
        target = win.get_application().open_document(path, window=win)
        if target is not None and target.document.path == Path(path).resolve():
            show_patch(target, filename)

    choose_file(win, tr("Wybierz dokument docelowy."), open_target, patterns=("*.gtree",))
