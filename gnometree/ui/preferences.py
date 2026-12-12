from ..preferences import TREE_OPTIONS, validated
from .gtk import Adw, Gtk
from .widgets import button


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, window):
        super().__init__(title="Ustawienia", search_enabled=False)
        self.window = window
        self.rows = {}
        page = Adw.PreferencesPage(title="Drzewo")
        self.add(page)
        colors = Adw.PreferencesGroup(title="Kolory drzewa")
        page.add(colors)
        self.add_option(colors, "color_by_sex", "Wyróżniaj płeć kolorem")
        self.add_option(
            colors, "shade_deceased", "Wyszarzaj osoby z potwierdzonym zgonem",
            "Brak zarejestrowanego zgonu nie przesądza, czy osoba żyje.",
        )
        depths = Adw.PreferencesGroup(
            title="Początkowa głębokość",
            description="Dotyczy nowo otwartego drzewa lub zmiany osoby w centrum.",
        )
        page.add(depths)
        self.add_option(depths, "vertical_depth", "Drzewo pionowe",
                        "Pokolenia w każdym kierunku. Wolne rzędy może wykorzystać drugi kierunek.")
        self.add_option(depths, "hourglass_ancestors", "Pozioma klepsydra · pokolenia przodków")
        self.add_option(depths, "hourglass_descendants", "Pozioma klepsydra · pokolenia potomków")
        self.add_option(depths, "ancestor_rings", "Rozeta przodków · liczba pierścieni")
        self.add_option(depths, "descendant_rings", "Rozeta potomków · liczba pierścieni")
        reset = Adw.PreferencesGroup()
        reset.add(button("Przywróć ustawienia domyślne", lambda: self.save(validated({}))))
        page.add(reset)
        self.sync()

    def add_option(self, group, key, title, subtitle=""):
        _, maximum = TREE_OPTIONS[key]
        if maximum is None:
            row = Adw.SwitchRow(title=title, subtitle=subtitle)
            prop = "active"
        else:
            row = Adw.SpinRow.new_with_range(0, maximum, 1)
            row.set_title(title)
            row.set_subtitle(subtitle)
            row.set_numeric(True)
            row.set_snap_to_ticks(True)
            row.set_update_policy(Gtk.SpinButtonUpdatePolicy.IF_VALID)
            prop = "value"
        self.rows[key] = row, prop
        group.add(row)
        row.connect(f"notify::{prop}", self.option_changed, key)

    def sync(self):
        for key, (row, prop) in self.rows.items():
            row.set_property(prop, self.window.preferences.values[key])

    def option_changed(self, row, _property, key):
        _, prop = self.rows[key]
        value = row.get_property(prop)
        if prop == "value":
            value = int(value)
        preferences = self.window.preferences.values
        if preferences[key] != value:
            self.save({**preferences, key: value})

    def save(self, values):
        try:
            self.window.preferences.save(values)
        except OSError as error:
            self.add_toast(Adw.Toast(title=f"Nie można zapisać ustawień. {error.strerror or error}"))
        for window in self.window.get_application().get_windows():
            if getattr(window, "preferences", None) is self.window.preferences:
                window.canvas.queue_draw()
                if window.preferences_dialog is not None:
                    window.preferences_dialog.sync()
