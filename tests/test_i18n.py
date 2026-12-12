import unittest
from datetime import date
from string import Formatter

from gnometree.dates import GeneDate, Point, format_numeric_date, parse_numeric_date
from gnometree.i18n import catalog, get_language, gettext, ngettext, set_language


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, get_language())

    def test_english_dates_and_plurals(self):
        set_language("en")
        self.assertEqual(str(GeneDate("about", Point(1850, 5, 12))), "about May 12, 1850")
        self.assertEqual(str(GeneDate("between", Point(1850, 5), Point(1860))), "between May 1850 and 1860")
        self.assertEqual(str(GeneDate("after", Point(1900, 2))), "after February 1900")
        self.assertEqual(format_numeric_date(date(1, 2, 3)), "02/03/0001")
        self.assertEqual(parse_numeric_date("12/31/1850"), date(1850, 12, 31))
        key = " · Liczba wydarzeń: {count}"
        self.assertEqual(ngettext(key, 1).format(count=1), " · 1 event")
        self.assertEqual(ngettext(key, 2).format(count=2), " · 2 events")

    def test_default_language_preserves_polish_date_format(self):
        set_language("unsupported")
        self.assertEqual(gettext("Ustawienia"), "Ustawienia")
        self.assertEqual(str(GeneDate("before", Point(1850, 5))), "przed majem 1850")
        self.assertEqual(format_numeric_date(date(1, 2, 3)), "03.02.0001")
        self.assertEqual(parse_numeric_date("31.12.1850"), date(1850, 12, 31))

    def test_catalog_preserves_named_parameters(self):
        def fields(message):
            return {field for _, field, _, _ in Formatter().parse(message) if field}

        for message, translations in catalog("en").items():
            for translation in translations if isinstance(translations, list) else [translations]:
                with self.subTest(message=message):
                    self.assertEqual(fields(message), fields(translation))
