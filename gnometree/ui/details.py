from math import tau

import cairo

from ..dates import GeneDate
from ..family import SEX, TYPES, name, person_initials
from ..i18n import gettext as tr
from .forms import EventForm
from .gtk import Adw, Gdk, GLib, Gtk, Pango
from .library import media_tile
from .mentions import mention_text
from .portrait import PortraitCrop, choose_image, portrait_pixbuf
from .widgets import ERRORS, Dialog, box, button, choose, choose_file, choose_person, clear, confirm, label, scroll, section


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
    link.set_tooltip_text(tr("Pokaż miejsce na mapie"))
    return link


def date_and_place(win, event):
    row = box(False, 4)
    row.add_css_class("profile-date-place")
    date = label(str(GeneDate.from_row(event)) or tr("Data nieznana"), "caption-heading", True)
    row.append(date)
    if event["place"]:
        place = place_link(win, event)
        text = place.get_child() if isinstance(place, Gtk.Button) else place
        text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        place.set_hexpand(True)
        row.append(place)
    return row


def timeline_marker(date_row, first, last, birth_known, death_known, dot):
    marker = Gtk.DrawingArea(width_request=14)
    marker.add_css_class("timeline-marker")

    def draw(area, cr, width, height):
        x, y = width / 2, date_row.get_height() / 2
        color = area.get_parent().get_color()
        rgb = (color.red, color.green, color.blue)
        line = cairo.LinearGradient(0, 0, 0, height)
        line.add_color_stop_rgba(0, *rgb, 0 if first and not birth_known else 0.4)
        line.add_color_stop_rgba(y / height, *rgb, 0.4)
        line.add_color_stop_rgba(1, *rgb, 0 if last and not death_known else 0.4)
        cr.set_source(line)
        cr.set_line_width(2)
        cr.move_to(x, y if first and birth_known else 0)
        cr.line_to(x, y if last and death_known else height)
        cr.stroke()
        if dot:
            Gdk.cairo_set_source_rgba(cr, area.get_color())
            cr.arc(x, y, 3.5, 0, tau)
            cr.fill()

    marker.set_draw_func(draw)
    return marker


def timeline_event(win, pid, event, child, open_person=None):
    kind = event["type"]
    title = tr("Narodziny dziecka") if child else tr(TYPES[kind])
    if kind == "custom" and event["title"]:
        title = event["title"]
    row = box(spacing=2)
    link = button(title, lambda: win.event_detail(event["id"]), "flat")
    link.get_child().set_wrap(True)
    link.get_child().set_xalign(0)
    link.set_valign(Gtk.Align.START)
    row.append(link)
    if kind == "custom":
        return row

    role = "spouse" if kind == "marriage" else "subject"
    for participant, event_role in win.store.participants(event["id"]).items():
        if event_role != role or (participant == pid and kind != "baptism"):
            continue
        if participant == pid:
            person = label(name(win.store.person(participant)), wrap=True)
            person.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        else:
            person = person_link(win, participant, open_person)
            person.get_child().set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        row.append(person)
    return row


def draw_focus_icon(area, cr, width, height):
    Gdk.cairo_set_source_rgba(cr, area.get_color())
    cr.translate(width / 2, height / 2)
    cr.set_line_width(1.6)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for x, y in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        cr.move_to(6 * x, 2.5 * y)
        cr.line_to(2.5 * x, 2.5 * y)
        cr.line_to(2.5 * x, 6 * y)
    cr.stroke()


class Details(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, width_request=282)
        self.add_css_class("details")
        self.profile = PersonProfile(win)
        self.scroller = scroll(None)
        self.append(self.scroller)

    def render(self, pid):
        body = box(margin=16)
        self.profile.render(body, pid)
        self.scroller.set_child(body)
        self.scroller.get_vadjustment().set_value(0)


class PersonProfile:
    def __init__(self, win, *, expanded=False):
        self.win = win
        self.expanded = expanded
        self.open_person = win.open_profile if expanded else None

    def render(self, body, pid):
        win = self.win
        s = win.store
        p = s.person(pid)
        clear(body)
        avatar = self.avatar(p)
        if self.expanded:
            avatar.set_halign(Gtk.Align.CENTER)
            body.append(avatar)
        else:
            portrait = Gtk.Overlay(child=self.portrait_menu(pid, p, avatar))
            close = button(tr("Zamknij profil"), lambda: win.inspect(None), "flat", "window-close-symbolic")
            close.set_halign(Gtk.Align.END)
            close.set_valign(Gtk.Align.START)
            portrait.add_overlay(close)
            body.append(portrait)
        heading = label(name(p), "title-2", True)
        heading.set_halign(Gtk.Align.CENTER)
        heading.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        body.append(heading)
        actions = box(False, 4)
        actions.set_halign(Gtk.Align.CENTER)
        actions.set_homogeneous(True)
        if not self.expanded:
            more = button(tr("Pokaż więcej"), lambda: win.person_detail(pid), "flat", "system-search-symbolic")
            edit = button(tr("Edytuj osobę"), lambda: win.person_form(pid), "flat", "document-edit-symbolic")
            for action in (more, edit):
                action.update_property([Gtk.AccessibleProperty.LABEL], [action.get_tooltip_text()])
                actions.append(action)
        focus = button(tr("Pokaż na drzewie"), lambda: win.focus_person(pid), "flat")
        focus.set_tooltip_text(focus.get_label())
        focus.add_css_class("image-button")
        target = Gtk.DrawingArea(content_width=16, content_height=16)
        target.set_draw_func(draw_focus_icon)
        focus.set_child(target)
        home = button(tr("Ustaw jako osobę wyróżnioną"), lambda: win.set_home(pid), "flat", "user-home-symbolic")
        home.set_sensitive(s.home != pid)
        for action in (focus, home):
            action.update_property([Gtk.AccessibleProperty.LABEL], [action.get_tooltip_text()])
            actions.append(action)
        body.append(actions)
        if self.expanded:
            body.append(label(tr("Płeć · ") + tr(SEX[p["sex"]]), wrap=True))
        if p["married_surname"]:
            body.append(label(tr("Nazwisko po ślubie · ") + p["married_surname"], wrap=True))
        birth, death = (s.vital(pid, kind) for kind in ("birth", "death"))
        for v, title in ((birth, tr("Narodziny")), (death, tr("Śmierć"))):
            if v:
                section(body, title)
                body.append(date_and_place(win, v))
        groups = s.relatives(pid, include_inferred_siblings=self.expanded)
        if not self.expanded:
            groups.pop("Rodzeństwo", None)
        if any(groups.values()):
            section(body, tr("Relacje rodzinne"))
        for group, ids in groups.items():
            if ids:
                body.append(label(tr(group), "caption-heading"))
                for other in ids:
                    body.append(person_link(win, other, self.open_person))
        if p["notes"]:
            section(body, tr("Notatki"))
            body.append(mention_text(p["notes"], win, open_person=self.open_person or win.inspect))
        if self.expanded:
            section(body, tr("Fotografie i dokumenty"), action=link_media_button(win, pid=pid))
            linked_media = s.rows(
                "SELECT m.id,m.name,m.type FROM person_media l JOIN media m ON m.id=l.media_id "
                "WHERE l.person_id=? ORDER BY m.name,m.id",
                (pid,),
            )
            body.append(media_gallery(win, linked_media, win.medium))
        add_event = button(tr("Dodaj wydarzenie"), lambda: EventForm(win, pid).open(), "flat", "list-add-symbolic")
        add_event.update_property([Gtk.AccessibleProperty.LABEL], [add_event.get_tooltip_text()])
        section(body, tr("Linia życia"), end_action=add_event)
        body.append(self.timeline(pid, birth, death))
        hidden = s.timeline(pid, hidden=True)
        if hidden:
            section(body, tr("Wydarzenia poza linią życia"))
            for event, child in hidden:
                entry = box(spacing=2)
                entry.append(date_and_place(win, event))
                entry.append(timeline_event(win, pid, event, child, self.open_person))
                body.append(entry)

    def avatar(self, person):
        win = self.win
        avatar = Adw.Avatar.new(68, " ".join(person_initials(person)), True)
        if person["portrait"]:
            try:
                pix = portrait_pixbuf(win.lib.path(person["portrait"]), person, 140)
                avatar.set_custom_image(Gdk.Texture.new_for_pixbuf(pix))
            except ERRORS:
                pass
        return avatar

    def portrait_menu(self, pid, person, avatar):
        win = self.win
        menu = Gtk.MenuButton(
            child=avatar, has_frame=False, halign=Gtk.Align.CENTER, tooltip_text=tr("Zdjęcie profilowe")
        )
        menu.add_css_class("circular")
        menu.update_property([Gtk.AccessibleProperty.LABEL], [tr("Zdjęcie profilowe")])
        actions = box(spacing=2, margin=6)
        popover = Gtk.Popover(child=actions, position=Gtk.PositionType.BOTTOM)
        menu.set_popover(popover)

        def picked(value):
            win.guarded(lambda: self.crop_portrait(pid, person, value))

        def from_library():
            popover.popdown()
            choose_image(win, picked)

        def from_file():
            popover.popdown()
            choose_file(win, tr("Wybierz zdjęcie"), picked)

        def detach():
            popover.popdown()
            win.lib.portrait(pid, None)
            win.changed(pid)

        actions.append(button(tr("Z biblioteki"), from_library, "flat"))
        actions.append(button(tr("Z pliku"), from_file, "flat"))
        if person["portrait"]:
            actions.append(button(tr("Odłącz"), lambda: win.guarded(detach), "flat"))
        return menu

    def crop_portrait(self, pid, person, value):
        win = self.win
        path = win.lib.path(value) if isinstance(value, int) else value
        existing = (person["crop_x"], person["crop_y"], person["crop_zoom"])
        crop = PortraitCrop()
        crop.load(path, existing if value == person["portrait"] else (0.5, 0.5, 1))
        if crop.pix is None:
            raise ValueError(tr("Nie udało się otworzyć zdjęcia."))
        editor = Dialog(win, tr("Zdjęcie profilowe"), 560, 350)
        editor.body.append(crop)

        def save():
            with win.store.atomic():
                mid = win.import_validated(value, "image") if isinstance(value, str) else value
                win.lib.portrait(pid, mid, crop.value())
            win.changed(pid)

        editor.save(save)
        editor.open()

    def timeline(self, pid, birth, death):
        win = self.win
        timeline = box(spacing=0)
        bounds = {vital["id"] for vital in (birth, death) if vital}
        events = [(event, child) for event, child in win.store.timeline(pid) if event["id"] not in bounds]
        if birth:
            events.insert(0, (birth, None))
        if death:
            events.append((death, None))
        birth_known = birth is not None and birth["year"] is not None
        death_known = death is not None
        for i, (event, child) in enumerate(events):
            row = box(False, 4)
            dot = event["id"] not in bounds or event["year"] is not None or (
                death is not None and event["id"] == death["id"]
            )
            date_row = date_and_place(win, event)
            row.append(timeline_marker(date_row, i == 0, i == len(events) - 1, birth_known, death_known, dot))
            card = box(spacing=2)
            card.add_css_class("timeline-entry")
            card.set_hexpand(True)
            card.set_margin_bottom(6)
            card.append(date_row)
            card.append(timeline_event(win, pid, event, child, self.open_person))
            row.append(card)
            timeline.append(row)
        return timeline


def choose_media_people(win, participants, picked):
    dialog = Dialog(win, tr("Powiązane osoby"), 560, 480)
    dialog.body.append(label(tr("Zaznacz co najmniej jednego uczestnika wydarzenia."), "dim-label", True))
    rows = box()
    dialog.body.append(rows)
    checks = {}

    def proceed():
        selected = [pid for pid, check in checks.items() if check.get_active()]
        dialog.close()
        picked(selected)

    browse = button(tr("Wybierz plik"), proceed, "suggested-action")
    dialog.header.pack_end(browse)

    def update(*_args):
        browse.set_sensitive(any(checks[pid].get_active() for pid in participants))

    def add(pid):
        check = Gtk.CheckButton(label=win.person_caption(win.store.person(pid)), active=True)
        checks[pid] = check
        rows.append(check)
        check.connect("toggled", update)

    for pid in participants:
        add(pid)
    update()
    dialog.body.append(button(tr("Dodaj osobę"), lambda: choose_person(win, add, exclude=checks)))
    dialog.open()


def link_media_button(win, *, pid=None, eid=None, refresh=None):
    def changed():
        win.changed()
        if refresh:
            refresh()

    def link_existing(mid):
        if eid is None:
            win.lib.assign(mid, "person", pid)
        else:
            win.lib.assign(mid, "event", eid)
        changed()

    def browse(person_ids):
        def imported(path):
            with win.store.atomic():
                mid = win.import_validated(path)
                for person_id in person_ids:
                    win.lib.assign(mid, "person", person_id)
                if eid is not None:
                    win.lib.assign(mid, "event", eid)
            changed()
            win.medium(mid, editing=True)

        choose_file(win, tr("Importuj obraz lub PDF"), imported)

    def from_file():
        if eid is None:
            browse([pid])
            return
        # Event links require a person link to one of the participants.
        people = win.store.participants(eid)
        if len(people) == 1:
            browse(list(people))
        else:
            choose_media_people(win, people, browse)

    def select():
        choose(
            win,
            tr("Wybierz medium"),
            lambda q: [(r["id"], r["name"]) for r in win.lib.items(q, event_id=eid)],
            lambda mid: win.guarded(lambda: link_existing(mid)),
            from_file=from_file,
        )

    return button(tr("Powiąż medium"), select, "flat", "list-add-symbolic")


def media_gallery(win, linked_media, open_medium):
    if not linked_media:
        return label(tr("Brak powiązanych mediów"), "dim-label")
    cards = Gtk.FlowBox(
        selection_mode=Gtk.SelectionMode.NONE,
        homogeneous=True,
        min_children_per_line=1,
        max_children_per_line=5,
        row_spacing=6,
        column_spacing=6,
    )
    for mid, title, kind in linked_media:
        cards.insert(
            media_tile(lambda k=mid: win.lib.path(k), kind, title, (112, 80), lambda k=mid: open_medium(k)),
            -1,
        )
    return cards


class PersonDetails(Dialog):
    def __init__(self, win, pid):
        super().__init__(win, "", dismiss=tr("Zamknij"))
        self.pid = pid
        self.profile = PersonProfile(win, expanded=True)
        edit = button(tr("Edytuj osobę"), lambda: win.person_form(self.pid), "flat", "document-edit-symbolic")
        edit.update_property([Gtk.AccessibleProperty.LABEL], [edit.get_tooltip_text()])
        self.header.pack_end(edit)
        self.refresh()

    def show_person(self, pid):
        if pid != self.pid:
            self.pid = pid
            self.refresh()
            scroller = self.body.get_ancestor(Gtk.ScrolledWindow)
            scroller.get_vadjustment().set_value(0)

    def refresh(self):
        person = self.win.store.person(self.pid)
        if person is None:
            self.close()
            return
        self.dialog.set_title(name(person))
        self.profile.render(self.body, self.pid)


class EventDetails(Dialog):
    def __init__(self, win, eid):
        s = win.store
        e = s.event(eid)
        super().__init__(win, e["title"] or tr(TYPES[e["type"]]), dismiss=tr("Zamknij"))
        self.body.append(label(str(GeneDate.from_row(e)) or tr("Data nieznana"), "title-3", True))
        if e["place"]:
            self.body.append(place_link(win, e, self.close))
        if e["description"]:
            self.body.append(mention_text(e["description"], win, dismiss=self.close))
        section(self.body, tr("Uczestnicy"))
        people = s.participants(eid)

        def member(pid):
            self.close()
            win.open_profile(pid)

        for pid, role in people.items():
            self.body.append(person_link(win, pid, member))
            if role in ("subject", "spouse"):
                self.body.append(label(tr("Małżonek") if role == "spouse" else tr("Osoba główna"), "dim-label"))

        def refresh_event():
            self.close()
            win.event_detail(eid)

        add_button = link_media_button(win, eid=eid, refresh=refresh_event)
        section(self.body, tr("Fotografie i dokumenty"), action=add_button)

        def medium(mid):
            self.close()
            win.medium(mid)

        linked_media = s.rows(
            "SELECT m.id,m.name,m.type FROM media m JOIN event_media l ON l.media_id=m.id "
            "WHERE l.event_id=? ORDER BY m.name,m.id",
            (eid,),
        )
        self.body.append(media_gallery(win, linked_media, medium))

        def edit():
            self.close()
            EventForm(win, next(iter(people)), eid).open()

        def delete():
            s.db.execute("DELETE FROM event WHERE id=?", (eid,))
            self.close()
            win.changed()

        def confirm_delete():
            confirm(
                win,
                tr("Usunąć wydarzenie?"),
                tr("Wpis zniknie z linii życia uczestników ({count}) i utraci powiązania z mediami. "
                  "Usunięcie małżeństwa usuwa również wynikającą z niego relację.").format(count=len(people)),
                tr("Usuń"),
                delete,
            )

        delete_button = button(tr("Usuń wydarzenie"), confirm_delete, "flat", "edit-delete-symbolic")
        edit_button = button(tr("Edytuj wydarzenie"), edit, "flat", "document-edit-symbolic")
        self.header.pack_end(delete_button)
        self.header.pack_end(edit_button)
        for action in (add_button, edit_button, delete_button):
            action.update_property([Gtk.AccessibleProperty.LABEL], [action.get_tooltip_text()])
