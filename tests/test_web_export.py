import base64
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from gnometree.dates import GeneDate, Point
from gnometree.demo import populate
from gnometree.documents import Documents
from gnometree.media import Library
from gnometree.web_export import export_zip

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class ExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.docs = Documents(self.root / "sessions")
        self.doc = self.docs.open()
        self.addCleanup(lambda: self.doc.release())
        self.target = self.root / "Łódź.zip"

    def read(self):
        export_zip(self.doc.store.root, self.target, self.doc.path)
        with ZipFile(self.target) as archive:
            self.assertIn("Łódź/media/", archive.namelist())
            html = archive.read("Łódź/index.html").decode()
            self.assertNotIn("fetch(", html)
            self.assertNotIn("</script><script>", html)
            return json.loads(html.split('id="data">')[1].split("</script>")[0])

    def fixture(self):
        store = self.doc.store
        a = store.save_person("Jan", "Żak", "</script><script>alert(1)</script>", married_surname="Łoś")
        b = store.save_person("Jan", "Żak")
        store.relate(a, "father", b)
        store.set_home(b)
        store.set_vital(a, "birth", GeneDate("about", Point(1951)), "Łódź")
        lib = Library(store)
        path = self.root / "photo.png"
        path.write_bytes(PNG)
        mid = lib.import_file(path)
        lib.portrait(a, mid)
        lib.annotate(mid, a, (.1, .2, .4, .5))
        lib.assign(mid, "event", store.vital(a, "birth")["id"])
        return a, b, mid

    def test_empty_and_demo(self):
        self.assertEqual(self.read()["people"], {})
        populate(self.doc.store)
        self.assertEqual(len(self.read()["people"]), 96)

    def test_open_v2_unsaved_changes_and_safe_content(self):
        a, b, mid = self.fixture()
        path = self.root / "family.gtree"
        old = self.doc.store.save_person("Removed")
        self.doc.save(path)
        before = path.read_bytes()
        self.doc.discard()
        self.doc = self.docs.open(path)
        store = self.doc.store
        store.delete_person(old)
        store.save_person("Ewa")
        lib = Library(store)
        lib.rename(mid, "../../evil.html")
        other = self.root / "photo.png"
        other.write_bytes(PNG + b"other")
        lib.import_file(other)
        data = self.read()
        self.assertEqual(data["home"], b)
        self.assertEqual(len(data["media"]), 2)
        self.assertIn("Ewa", [p["name"] for p in data["people"].values()])
        self.assertEqual(data["media"][str(mid)]["tags"]["0"][0][0], a)
        self.assertIn("1951", data["people"][str(a)]["dates"][0])
        self.assertTrue(self.doc.dirty)
        self.assertEqual(path.read_bytes(), before)
        with ZipFile(self.target) as archive:
            self.assertEqual(len(archive.namelist()), 4)
            self.assertFalse(any(".." in entry for entry in archive.namelist()))

    def test_unsaved_edit_removal_and_shared_file(self):
        a, b, mid = self.fixture()
        lib = Library(self.doc.store)
        path = self.root / "second.png"
        path.write_bytes(PNG + b"removed")
        removed = lib.import_file(path)
        self.doc.save(self.root / "saved.gtree")
        lib.remove(removed)
        edited = PNG + b"edit"
        lib.save_image_edit(mid, edited, (1, 1), (1, 1), lambda *rect: rect)
        lib.annotate(mid, b, (.25, .25, .5, .5))
        path.write_bytes(edited)
        shared = lib.import_file(path)
        data = self.read()
        item = data["media"][str(mid)]
        self.assertEqual(item["file"], data["media"][str(shared)]["file"])
        self.assertEqual({tag[0] for tag in item["tags"]["0"]}, {a, b})
        with ZipFile(self.target) as archive:
            self.assertEqual(archive.read("Łódź/" + item["original"]), PNG)
            self.assertEqual(archive.read("Łódź/" + item["file"]), edited)
            self.assertEqual(len(archive.namelist()), 4)
        self.assertTrue(self.doc.dirty)

    def test_missing_file_and_write_failure_preserve_previous_zip(self):
        _, _, mid = self.fixture()
        self.target.write_bytes(b"previous")
        with patch.object(ZipFile, "write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.read()
        Library(self.doc.store).path(mid).unlink()
        with self.assertRaises(FileNotFoundError):
            self.read()
        self.assertEqual(self.target.read_bytes(), b"previous")
        for filename in ("..zip", "...zip", "bad\\name.zip", "CON.zip", "doc.gtree"):
            with self.assertRaises(ValueError):
                export_zip(self.doc.store.root, self.root / filename)

    def test_pdf_pages(self):
        try:
            import cairo
            from gnometree.ui.gtk import Poppler
        except (ImportError, ValueError):
            self.skipTest("Requires desktop dependencies")
        path = self.root / "pages.pdf"
        with cairo.PDFSurface(str(path), 200, 300) as surface:
            surface.show_page()
            surface.set_size(300, 200)
            surface.show_page()
        lib = Library(self.doc.store)
        mid = lib.import_file(path)
        for page in range(2):
            lib.annotate(mid, self.doc.store.save_person(str(page)), (.1, .1, .2, .2), page=page)
        m = self.read()["media"][str(mid)]
        self.assertEqual([p for p, _ in m["pages"]], [0, 1])
        with ZipFile(self.target) as archive:
            self.assertEqual(archive.read("Łódź/" + m["file"]), path.read_bytes())
            for page, file in m["pages"]:
                png = archive.read("Łódź/" + file)
                self.assertEqual(int.from_bytes(png[16:20], "big"), [1200, 1800][page])

    @unittest.skipUnless(shutil.which("chromium-headless-shell"), "Requires Chromium")
    def test_moved_album_offline(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError:
            self.skipTest("Requires Playwright")
        a, b, mid = self.fixture()
        self.read()
        with ZipFile(self.target) as archive:
            archive.extractall(self.root)
        moved = (self.root / "Łódź").rename(self.root / "moved")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which("chromium-headless-shell"))
            page = browser.new_page(offline=True)
            page.set_default_timeout(3000)
            page.goto((moved / "index.html").as_uri())
            page.locator("input").fill("łoś 1951")
            self.assertEqual(page.locator(".row").count(), 1)
            page.locator(".row").click()
            page.locator(f'main a[href="#p{b}"]').first.click()
            expect(page.locator("h1")).to_contain_text(f"#{b}")
            page.locator('nav a[href="#media"]').click()
            page.locator(".row").click()
            for width in (1200, 360):
                page.set_viewport_size(dict(width=width, height=800))
                image = page.locator("figure img")
                self.assertTrue(image.evaluate("img => img.naturalWidth > 0"))
                self.assertAlmostEqual(page.locator(".tag").bounding_box()["width"],
                                       image.bounding_box()["width"] * .4, delta=1)
            page.locator(".tag").click()
            expect(page.locator("h1")).to_contain_text(f"#{a}")
            browser.close()
