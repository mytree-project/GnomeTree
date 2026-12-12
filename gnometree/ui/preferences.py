from ..i18n import LANGUAGES, gettext as tr
from ..preferences import TREE_OPTIONS, validated
from .gtk import Adw, Gtk
from .widgets import button


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, window):
        super().__init__(title=tr("Ustawienia"), search_enabled=False)
        self.window = window
        self.rows = {}
        page = Adw.PreferencesPage(title=tr("Drzewo"))
        self.add(page)
        language = Adw.PreferencesGroup(title=tr("Język"))
        self.language = Adw.ComboRow(
            title=tr("Język interfejsu"),
            subtitle=tr("Zmiana języka zacznie obowiązywać po ponownym uruchomieniu GnomeTree."),
            model=Gtk.StringList.new(list(LANGUAGES.values())),
        )
        self.language.connect("notify::selected", self.language_changed)
        language.add(self.language)
        page.add(language)
        colors = Adw.PreferencesGroup(title=tr("Kolory drzewa"))
        page.add(colors)
        self.add_option(colors, "color_by_sex", tr("Wyróżniaj płeć kolorem"))
        self.add_option(
            colors, "shade_deceased", tr("Wyszarzaj osoby z potwierdzonym zgonem"),
            tr("Brak zarejestrowanego zgonu nie przesądza, czy osoba żyje."),
        )
        depths = Adw.PreferencesGroup(
            title=tr("Początkowa głębokość"),
            description=tr("Dotyczy nowo otwartego drzewa lub zmiany osoby w centrum."),
        )
        page.add(depths)
        self.add_option(depths, "vertical_depth", tr("Drzewo pionowe"),
                        tr("Pokolenia w każdym kierunku. Wolne rzędy może wykorzystać drugi kierunek."))
        self.add_option(depths, "hourglass_ancestors", tr("Pozioma klepsydra · pokolenia przodków"))
        self.add_option(depths, "hourglass_descendants", tr("Pozioma klepsydra · pokolenia potomków"))
        self.add_option(depths, "ancestor_rings", tr("Rozeta przodków · liczba pierścieni"))
        self.add_option(depths, "descendant_rings", tr("Rozeta potomków · liczba pierścieni"))
        reset = Adw.PreferencesGroup()
        reset.add(button(tr("Przywróć ustawienia domyślne"), lambda: self.save(validated({}))))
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
        self.language.set_selected(list(LANGUAGES).index(self.window.preferences.values["language"]))
        for key, (row, prop) in self.rows.items():
            row.set_property(prop, self.window.preferences.values[key])

    def language_changed(self, row, _property):
        language = list(LANGUAGES)[row.get_selected()]
        preferences = self.window.preferences.values
        if preferences["language"] != language:
            self.save({**preferences, "language": language})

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
            message = tr("Nie można zapisać ustawień. {error}").format(error=error.strerror or error)
            self.add_toast(Adw.Toast(title=message))
        for window in self.window.get_application().get_windows():
            if getattr(window, "preferences", None) is self.window.preferences:
                window.canvas.queue_draw()
                if window.preferences_dialog is not None:
                    window.preferences_dialog.sync()
