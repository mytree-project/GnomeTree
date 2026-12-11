from calendar import Calendar
from collections import defaultdict
from datetime import date

from ..family import TYPES
from .gtk import Adw, GLib, Gtk, Pango
from .widgets import box, button, clear, label, scroll

MONTHS = (
    "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
    "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień",
)
WEEKDAYS = ("Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd")
VIEWS = {"day": "Dzień", "week": "Tydzień", "month": "Miesiąc", "year": "Rok"}
PREVIEW_LIMIT = 2


def month_days(year, month):
    return [date(year, month, day) if day else None for day in Calendar().itermonthdays(year, month)]


def week_days(selected):
    monday = selected.toordinal() - selected.weekday()
    return [date.fromordinal(n) if 1 <= n <= date.max.toordinal() else None for n in range(monday, monday + 7)]


def shift_period(selected, view, step):
    if view in ("day", "week"):
        ordinal = selected.toordinal() + step * (7 if view == "week" else 1)
        return date.fromordinal(min(date.max.toordinal(), max(1, ordinal)))
    if view == "year":
        return date(min(9999, max(1, selected.year + step)), 1, 1)
    month = 12 * (selected.year - 1) + selected.month - 1 + step
    year, month = divmod(min(9999 * 12 - 1, max(0, month)), 12)
    return date(year + 1, month + 1, 1)


class CalendarPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.selected = date.today()
        self.mode = "month"
        self.events = defaultdict(list)

        header = box(spacing=10, margin=16)
        titlebar = box(False, 8)
        self.heading = label("Zdarzyło się tego dnia", "title-2")
        self.heading.set_ellipsize(Pango.EllipsizeMode.END)
        self.heading.set_hexpand(True)
        titlebar.append(self.heading)
        kinds = box(False, 0)
        kinds.add_css_class("linked")
        anniversary = Gtk.ToggleButton(label="Rocznice", active=True)
        self.historical = Gtk.ToggleButton(label="Historia")
        self.historical.set_group(anniversary)
        self.historical.connect("toggled", lambda *_: self.render())
        kinds.append(anniversary)
        kinds.append(self.historical)
        titlebar.append(kinds)
        header.append(titlebar)
        toolbar = box(False, 6)
        navigation = box(False, 0)
        navigation.add_css_class("linked")
        for title, direction, icon in (
            ("Poprzedni okres", -1, "go-previous-symbolic"),
            ("Następny okres", 1, "go-next-symbolic"),
        ):
            arrow = button(title, lambda step=direction: self.step(step), "flat", icon)
            arrow.update_property([Gtk.AccessibleProperty.LABEL], [title])
            navigation.append(arrow)
        toolbar.append(navigation)
        self.period = label("", "title-3")
        self.period.set_hexpand(True)
        self.period.set_ellipsize(Pango.EllipsizeMode.END)
        self.period.set_width_chars(1)
        toolbar.append(self.period)
        toolbar.append(button("Dziś", lambda: self.select(date.today())))
        self.picker_button = Gtk.MenuButton(icon_name="x-office-calendar-symbolic", tooltip_text="Wybierz datę")
        self.picker_button.update_property([Gtk.AccessibleProperty.LABEL], ["Wybierz datę"])
        self.picker = Gtk.Calendar()
        picker_body = box(spacing=6, margin=8)
        picker_body.append(self.picker)
        self.date_entry = Gtk.Entry(placeholder_text="DD.MM.RRRR", max_length=10)
        self.date_entry.update_property([Gtk.AccessibleProperty.LABEL], ["Data (DD.MM.RRRR)"])
        self.date_entry.connect("activate", lambda *_: self.jump())
        self.picker.connect("day-selected", self.sync_date_entry)
        picker_body.append(self.date_entry)
        self.date_error = label("Wpisz poprawną datę w formacie DD.MM.RRRR.", "error", True)
        self.date_error.set_visible(False)
        picker_body.append(self.date_error)
        picker_body.append(button("Przejdź do daty", self.jump, "suggested-action"))
        self.picker_button.set_popover(Gtk.Popover(child=picker_body))
        toolbar.append(self.picker_button)
        header.append(toolbar)

        modes = box(False, 0)
        modes.set_halign(Gtk.Align.CENTER)
        modes.add_css_class("linked")
        self.mode_buttons = {}
        for mode, title in VIEWS.items():
            toggle = Gtk.ToggleButton(label=title, active=mode == self.mode)
            if self.mode_buttons:
                toggle.set_group(next(iter(self.mode_buttons.values())))
            self.mode_buttons[mode] = toggle
            toggle.connect("toggled", self.toggle_mode, mode)
            modes.append(toggle)
        header.append(modes)
        self.append(header)

        self.body = box(spacing=10, margin=16)
        self.body.set_margin_top(0)
        self.append(scroll(self.body))

    def refresh(self):
        self.events.clear()
        for event in self.win.store.calendar_events():
            self.events[event["month"], event["day"]].append(event)
        self.render()

    def events_for(self, day):
        events = self.events.get((day.month, day.day), ())
        if self.historical.get_active():
            return [event for event in events if event["year"] == day.year]
        return events

    def toggle_mode(self, toggle, mode):
        if toggle.get_active():
            self.mode = mode
            self.render()

    def select(self, selected, *, day_view=False):
        self.selected = selected
        if day_view and self.mode != "day":
            self.mode_buttons["day"].set_active(True)
        else:
            self.render()

    def step(self, direction):
        self.select(shift_period(self.selected, self.mode, direction))

    def sync_date_entry(self, *_):
        selected = self.picker.get_date()
        self.date_entry.set_text(
            f"{selected.get_day_of_month():02}.{selected.get_month():02}.{selected.get_year():04}"
        )
        self.date_error.set_visible(False)

    def jump(self):
        try:
            day, month, year = map(int, self.date_entry.get_text().strip().split("."))
            selected = date(year, month, day)
        except ValueError:
            self.date_error.set_visible(True)
            return
        self.picker_button.popdown()
        self.select(selected)

    def render(self):
        clear(self.body)
        self.heading.set_label("Kalendarz historyczny" if self.historical.get_active() else "Zdarzyło się tego dnia")
        self.today = date.today()
        current = self.selected
        self.picker.select_day(GLib.DateTime.new_utc(current.year, current.month, current.day, 12, 0, 0))
        self.sync_date_entry()
        if self.mode == "day":
            self.period.set_label(f"{current:%d.%m.%Y}")
            self.body.append(self.day_list(current))
        elif self.mode == "week":
            days = week_days(current)
            first, last = next(day for day in days if day), next(day for day in reversed(days) if day)
            self.period.set_label(f"{first:%d.%m.%Y} – {last:%d.%m.%Y}")
            self.body.append(self.grid(days, weekly=True))
        elif self.mode == "month":
            self.period.set_label(f"{MONTHS[current.month - 1]} {current.year}")
            self.body.append(self.grid(month_days(current.year, current.month)))
        else:
            self.period.set_label(str(current.year))
            months = Gtk.FlowBox(
                selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                min_children_per_line=1, max_children_per_line=3, row_spacing=12, column_spacing=12,
            )
            for month, title in enumerate(MONTHS, 1):
                card = box(spacing=6)
                card.add_css_class("calendar-month")
                card.append(label(title, "heading"))
                card.append(self.grid(month_days(current.year, month), compact=True))
                months.append(card)
            self.body.append(months)

    def grid(self, days, *, compact=False, weekly=False):
        grid = Gtk.Grid(column_homogeneous=True, hexpand=True, column_spacing=2 if compact else 6,
                        row_spacing=2 if compact else 6)
        for column, title in enumerate(WEEKDAYS):
            weekday = label(title, "dim-label")
            weekday.set_xalign(0.5)
            grid.attach(weekday, column, 0, 1, 1)
        for index, day in enumerate(days):
            if day is not None:
                grid.attach(self.day_cell(day, compact, weekly), index % 7, index // 7 + 1, 1, 1)
        return grid

    def day_cell(self, day, compact, weekly):
        events = self.events_for(day)
        day_label = f"{day:%d.%m.%Y}"
        if events:
            day_label += f" · Liczba wydarzeń: {len(events)}"
        date_button = button(str(day.day), lambda: self.select(day, day_view=True), "flat")
        date_button.set_tooltip_text(day_label)
        date_button.update_property([Gtk.AccessibleProperty.LABEL], [day_label])
        date_button.add_css_class("calendar-date")
        if day == self.today:
            date_button.add_css_class("calendar-today")
        elif day == self.selected:
            date_button.add_css_class("calendar-selected")
        if compact:
            if events:
                date_button.add_css_class("calendar-anniversary")
            return date_button

        cell = box(spacing=2)
        cell.add_css_class("calendar-cell")
        cell.set_size_request(-1, 160 if weekly else 88)
        date_button.set_halign(Gtk.Align.START)
        cell.append(date_button)
        previews = events if weekly else events[:PREVIEW_LIMIT]
        for event in previews:
            title = event["title"] or TYPES[event["type"]]
            caption = f'{event["year"]} · {title}'
            preview = button(caption, lambda eid=event["id"]: self.win.event_detail(eid), "flat")
            preview.add_css_class("calendar-event")
            preview.set_tooltip_text(caption)
            text = preview.get_child()
            text.set_xalign(0)
            text.set_ellipsize(Pango.EllipsizeMode.END)
            text.set_width_chars(1)
            cell.append(preview)
        if len(events) > len(previews):
            extra = button(f"+{len(events) - len(previews)}", lambda: self.select(day, day_view=True), "flat")
            extra.add_css_class("calendar-event")
            extra.set_tooltip_text("Pokaż wszystkie wydarzenia")
            extra.update_property([Gtk.AccessibleProperty.LABEL], ["Pokaż wszystkie wydarzenia"])
            cell.append(extra)
        return cell

    def day_list(self, day):
        events = self.events_for(day)
        if not events:
            return Adw.StatusPage(icon_name="x-office-calendar-symbolic", title="Brak wydarzeń tego dnia")
        result = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        result.add_css_class("boxed-list")
        for event in events:
            when = date(event["year"], event["month"], event["day"])
            subtitle = f"{when:%d.%m.%Y}"
            if event["place"]:
                subtitle += f' · {event["place"]}'
            row = Adw.ActionRow(title=event["title"] or TYPES[event["type"]], subtitle=subtitle,
                                use_markup=False, activatable=True)
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            row.connect("activated", lambda _row, eid=event["id"]: self.win.event_detail(eid))
            result.append(row)
        return result
