"""Review differences before changing the open document."""

from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from threading import Thread

from ..comparison import Comparison, FIELDS, KINDS, NEW, PARTIAL, SAME, Tree, read_tree
from ..family import SEX
from ..i18n import gettext as tr
from ..mentions import MENTION, mention_label
from ..merge import BOTH, CLEAR, EMPTY, KEEP, TAKE, Merge
from .gtk import Adw, GLib, Gtk, Pango
from .widgets import Dialog, ERRORS, box, button, choose_file, clear, combo, confirm, label, section


def compare_file(win):
    if win.document_dialog_pending or win.get_visible_dialog() is not None:
        return

    def finished():
        win.choosing_open_path = False

    win.choosing_open_path = True
    choose_file(win, tr("Nałóż zmiany z pliku…"), lambda path: start(win, path),
                patterns=("*.gtree",), finished=finished)


def start(win, path):
    local = Tree(win.store)
    current = win.document.path
    progress = Adw.AlertDialog(heading=tr("Porównywanie drzew…"), can_close=False)
    progress.set_extra_child(Gtk.Spinner(spinning=True))
    win.save_prompt = progress
    progress.present(win)
    resources = ExitStack()

    def finish(comparison=None, error=None):
        win.save_prompt = None
        progress.force_close()
        with resources:
            if error:
                win.toasts.add_toast(Adw.Toast.new(str(error)))
                return
            review = Review(win, comparison, Path(path).name)
            review.open()
            files = resources.pop_all()
            review.dialog.connect("closed", lambda *_: files.close())

    def work():
        try:
            source = resources.enter_context(read_tree(path, current))
            comparison = Comparison(local, source)
        except Exception as error:
            GLib.idle_add(finish, None, error)
        else:
            GLib.idle_add(finish, comparison)

    Thread(target=work, name="compare-trees").start()


def summary(results):
    counts = Counter(r.item.kind for r in results)
    return "  ·  ".join(f"{tr(title)} {counts[k]}" for k, title in KINDS.items()
                        if counts[k] or k in ("person", "event", "place", "media"))


class DifferenceGrid(Gtk.Grid):
    """One record, with fixed-width controls between three equally sized columns."""

    def __init__(self, review, result):
        super().__init__(column_spacing=8, row_spacing=6, hexpand=True)
        self.review = review
        self.result = result
        self.outputs = {}
        self.columns = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        titles = (tr("Moje drzewo"), tr("Wynik"), tr("Drugie drzewo"))
        for column, title in zip((0, 2, 4), titles):
            self.cell(column, 0, title, heading=True)

        row = 1
        for field, (old, new) in result.differences.items():
            caption = tr(FIELDS[field])
            actions = box(False)
            field_label = label(caption, "caption-heading", True)
            field_label.set_hexpand(True)
            actions.append(field_label)
            if (field in EMPTY and old != EMPTY[field] and new != EMPTY[field]
                    and not (field == "description" and result.item.extra.get("type") == "custom")):
                actions.append(self.control(field, CLEAR, tr("Usuń wartość"), "edit-clear-symbolic"))
            if field == "region":
                actions.append(self.control(field, BOTH, tr("Zachowaj oba zestawy"), "list-add-symbolic"))
            self.attach(actions, 0, row, 5, 1)
            row += 1
            if field == "edited_digest":
                self.attach(label(tr("Zmiana wersji obrazu zastąpi także jego oznaczenia."),
                                  "warning", True), 0, row, 5, 1)
                row += 1
            self.cell(0, row, review.describe(field, old, False))
            self.attach(self.control(field, KEEP, tr("Kopiuj z mojego drzewa"), "go-next-symbolic"),
                        1, row, 1, 1)
            self.outputs[field] = self.cell(2, row, "")
            self.attach(self.control(field, TAKE, tr("Kopiuj z drugiego drzewa"), "go-previous-symbolic"),
                        3, row, 1, 1)
            self.cell(4, row, review.describe(field, new, True))
            row += 1

        actions = box(False)
        restore = button(tr("Przywróć moje"), lambda: self.copy_all(KEEP), "flat")
        restore.set_hexpand(True)
        restore.set_halign(Gtk.Align.START)
        actions.append(restore)
        actions.append(button(tr("Kopiuj wszystko z pliku"), lambda: self.copy_all(TAKE)))
        self.attach(actions, 0, row, 5, 1)
        self.refresh()

    def cell(self, column, row, text, *, heading=False):
        widget = label(text, "heading" if heading else "compare-cell", True)
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        widget.set_max_width_chars(1)
        widget.set_hexpand(True)
        widget.set_selectable(not heading)
        if column == 2:
            widget.add_css_class("accent" if heading else "compare-result")
        self.columns.add_widget(widget)
        self.attach(widget, column, row, 1, 1)
        return widget

    def control(self, field, choice, action, icon):
        title = action + " · " + tr(FIELDS[field])
        widget = button(title, lambda: self.copy(field, choice), icon=icon)
        widget.update_property([Gtk.AccessibleProperty.LABEL], [title])
        widget.set_valign(Gtk.Align.CENTER)
        return widget

    def copy(self, field, choice):
        self.review.merge.choose(self.result, field, choice)
        self.refresh()
        self.review.update()

    def copy_all(self, choice):
        for field in self.outputs:
            self.review.merge.choose(self.result, field, choice)
        self.refresh()
        self.review.update()

    def refresh(self):
        merge = self.review.merge
        for field, output in self.outputs.items():
            choice = merge.choice(self.result, field)
            value = merge.value(self.result, field)
            output.set_text(self.review.describe(field, value, choice == TAKE))
            if choice == KEEP:
                output.remove_css_class("changed")
            else:
                output.add_css_class("changed")


class Review(Dialog):
    def __init__(self, win, comparison, filename):
        super().__init__(win, tr("Porównanie drzew"), width=960, height=800)
        self.body.append(label(filename, "title-3", True))
        self.body.append(label(tr("Wynik zaczyna się od danych z Twojego drzewa. Strzałkami wybierz wartości. "
                                  "Nowe rekordy zostaną dodane po zatwierdzeniu."), wrap=True))
        self.groups = box(spacing=16)
        self.body.append(self.groups)
        self.apply_button = button(tr("Zastosuj zmiany"), self.submit, "suggested-action")
        self.header.pack_end(self.apply_button)
        self.render(comparison)

    def render(self, comparison):
        previous = getattr(self, "merge", None)
        self.comparison = comparison
        self.merge = Merge(comparison)
        if previous:
            for (kind, key, field), value in previous.decisions.items():
                result = comparison.lookup.get((kind, key))
                if result and result == previous.comparison.lookup.get((kind, key)):
                    self.merge.choose(result, field, value)
        clear(self.groups)
        self.expanders = []
        for status, title in ((SAME, tr("Zgodność 100%")), (PARTIAL, tr("Zgodność częściowa")),
                              (NEW, tr("Zupełnie nowe"))):
            results = [r for r in comparison.results if r.status == status]
            expander = Gtk.Expander(expanded=status == PARTIAL)
            heading = box(spacing=4)
            heading.append(label(title, "title-3"))
            heading.append(label(summary(results), "dim-label", True))
            expander.set_label_widget(heading)
            self.expanders.append(expander)
            self.groups.append(expander)
            content = box(margin=10)
            expander.set_child(content)
            if status == PARTIAL:
                self.partial(content, results)
            else:
                for kind, caption in KINDS.items():
                    names = [r.item.title for r in results if r.item.kind == kind]
                    if names:
                        section(content, tr(caption))
                        content.append(label("\n".join(names), wrap=True))
            if not results:
                content.append(label(tr("Brak wyników"), "dim-label"))
        self.update()

    def partial(self, content, results):
        for result in results:
            if not result.incoming:
                continue
            item = result.item
            section(content, tr(KINDS[item.kind]) + " · " + item.title)
            if result.blocked:
                content.append(label(tr("Pominięto relację. Powstałby cykl lub trzeci rodzic."), "warning", True))
                continue
            if result.follows_edit:
                content.append(label(tr("Oznaczenia zależą od wybranej wersji obrazu."), wrap=True))
                continue
            if result.match:
                self.match_row(content, result.match)
            if result.differences:
                content.append(DifferenceGrid(self, result))
        local = [r for r in results if not r.incoming]
        if local:
            expander = Gtk.Expander(label=tr("Tylko w otwartym drzewie") + f" ({len(local)})")
            content.append(expander)
            rows = box(margin=8)
            expander.set_child(rows)
            rows.append(label(tr("Domyślnie zachowujemy te dane. Zaznacz tylko rekordy do usunięcia "
                                 "wraz z ich powiązaniami."), "warning", True))
            for r in local:
                if r.follows_edit:
                    rows.append(label(r.item.title + " · " + tr("Oznaczenia zależą od wybranej wersji obrazu."), wrap=True))
                    continue
                check = Gtk.CheckButton(active=self.merge.choice(r, "delete") == CLEAR)
                check.set_child(label(tr("Usuń") + " · " + tr(KINDS[r.item.kind]) + " · " + r.item.title,
                                      wrap=True))
                check.connect("toggled", lambda w, result=r:
                              self.choose(result, "delete", CLEAR if w.get_active() else KEEP))
                rows.append(check)

    def match_row(self, content, key):
        comp = self.comparison
        kind, sid = key
        values = [None, 0, *comp.options[key]]
        labels = [tr("Wybierz dopasowanie"), tr("Dodaj osobno")]
        for candidate in comp.options[key]:
            if kind == "person":
                text = comp.local.caption(candidate)
            elif kind == "event":
                e = comp.local.events[candidate]
                text = " · ".join(filter(None, (e["title"], str(e["date"]), e["place"], e["description"])))
            else:
                p = comp.local.places[candidate]
                text = f'{p["name"]} · {p["latitude"]}, {p["longitude"]}'
            labels.append(text if kind == "person" else f"#{candidate} · {text}")
        current = None if key in comp.unresolved else comp.assignments.get(key, comp.ids[kind][sid])
        dropdown = combo(labels, values.index(current) if current in values else 0)

        def changed(widget, *_):
            selected = values[widget.get_selected()]
            if selected is None:
                widget.set_selected(values.index(current))
                return
            assignments = dict(comp.assignments)
            if kind == "person":
                assignments = {k: v for k, v in assignments.items() if k[0] != "event"}
            assignments[key] = selected
            self.render(Comparison(comp.local, comp.source, assignments))

        dropdown.connect("notify::selected", changed)
        content.append(dropdown)

    def describe(self, field, value, incoming):
        def title(kind, key):
            result = self.comparison.lookup[kind, key]
            return ((result.incoming if incoming else result.old) or result.item).title

        if value is None or value == "" or value == (None, None):
            return "—"
        if field == "place_id":
            return title("place", value)
        if field == "portrait":
            return title("media", value[0]) + " · " + ", ".join(map(str, value[1:]))
        if field == "members":
            roles = {"subject": tr("Osoba główna"), "participant": tr("Uczestnik"), "spouse": tr("Małżonek")}
            return ", ".join(title("person", pid) + " · " + roles[role] for pid, role in value)
        if field == "role":
            return {"father": tr("Ojciec"), "mother": tr("Matka"), "son": tr("Syn"),
                    "daughter": tr("Córka")}.get(value, value)
        if field == "a":
            return title("person", value[0])
        if field == "sex":
            return tr(SEX[value])
        if field == "edited_digest":
            return value[:12]
        if field == "region":
            return "\n".join(f'{tr("Strona")} {page+1} · ' + ", ".join(f"{v:.1%}" for v in rect)
                             for page, *rect in value)
        if field in ("show_on_timeline", "is_document"):
            return tr("Tak") if value else tr("Nie")
        return MENTION.sub(mention_label, str(value)) or "—"

    def choose(self, result, field, choice):
        self.merge.choose(result, field, choice)
        self.update()

    def update(self):
        blocked = bool(self.comparison.unresolved)
        self.error.set_label(tr("Rozstrzygnij niejednoznaczne dopasowania.") if blocked else "")
        self.error.set_visible(blocked)
        self.apply_button.set_sensitive(not blocked and any(self.merge.changes()))

    def submit(self):
        def apply():
            try:
                count = self.merge.apply(self.win.store)
            except ERRORS as error:
                self.error.set_label(str(error))
                self.error.set_visible(True)
                return
            self.close()
            if self.win.nav.detail and not self.win.store.person(self.win.nav.detail):
                self.win.inspect(None)
            self.win.changed()
            self.win.toasts.add_toast(Adw.Toast.new(tr("Zmieniono rekordy: {count}").format(count=count)))

        if any(result.old for result, values in self.merge.changes()):
            confirm(self.win, tr("Zastosować zmiany?"),
                    tr("Wybrane wartości i rekordy mogą zostać zastąpione lub usunięte wraz z powiązaniami."),
                    tr("Zastosuj zmiany"), apply)
        else:
            apply()
