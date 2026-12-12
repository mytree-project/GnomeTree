import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path


@unittest.skipUnless(
    sys.platform.startswith("linux") and all(shutil.which(tool) for tool in (
        "gio", "update-mime-database", "update-desktop-database",
    )),
    "Wymaga narzędzi MIME i GIO na Linuksie",
)
class FileAssociation(unittest.TestCase):
    def test_install_registers_and_opens_gtree_and_uninstall_preserves_data(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            config = root / "config"
            bin_dir = root / "bin $ lokalny"
            received = root / "received"
            env = dict(os.environ, XDG_DATA_HOME=str(data), XDG_CONFIG_HOME=str(config),
                       XDG_DATA_DIRS="/usr/local/share:/usr/share", BINDIR=str(bin_dir),
                       LC_ALL="C", GNOMETREE_TEST_ARGUMENTS=str(received))

            def run(*args):
                return subprocess.run(args, cwd=repo, env=env, check=True, timeout=10,
                                      capture_output=True, text=True).stdout

            document = root / "Drzewo rodzinne Ż.gtree"
            with zipfile.ZipFile(document, "w") as archive:
                archive.writestr("archive.sqlite", "test MIME")
            from gnometree.documents import Documents
            tree = root / "Nowy.gtree"
            doc = Documents(root / "app").open()
            doc.save(tree)
            doc.discard()
            other_zip = root / "Archiwum.zip"
            shutil.copyfile(document, other_zip)
            working_copy = data / "gnometree-documents" / "sessions" / "odzyskiwanie"
            working_copy.mkdir(parents=True)
            # Installation should leave application preferences alone, including after an update.
            config.mkdir()
            preferences = config / "mimeapps.list"
            preferences.write_text("[Default Applications]\ntext/plain=example.desktop;\n")
            saved_preferences = preferences.read_bytes()

            run("./scripts/install-user")
            run("./scripts/install-user")
            self.assertIn("standard::content-type: application/x-gnometree",
                          run("gio", "info", "-a", "standard::content-type", str(document)))
            self.assertIn("standard::content-type: application/x-gnometree",
                          run("gio", "info", "-a", "standard::content-type", str(tree)))
            self.assertIn("standard::content-type: application/zip",
                          run("gio", "info", "-a", "standard::content-type", str(other_zip)))
            self.assertIn("application-x-gnometree",
                          run("gio", "info", "-a", "standard::icon", str(document)))
            icon = data / "icons/hicolor/scalable/mimetypes/application-x-gnometree.svg"
            self.assertTrue(icon.is_file())
            desktop_id = "io.github.saulgajda.GnomeTree.desktop"
            self.assertTrue(run("gio", "mime", "application/x-gnometree").splitlines()[0].endswith(desktop_id))

            # Capture the desktop-launched arguments without needing a display server.
            launcher = bin_dir / "gnometree"
            launcher.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$GNOMETREE_TEST_ARGUMENTS"\n')
            run("gio", "open", str(document))
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and (not received.exists() or not received.stat().st_size):
                time.sleep(0.02)
            self.assertEqual(received.read_text().splitlines(), [str(document)])

            run("./scripts/uninstall-user")
            self.assertNotIn(desktop_id, run("gio", "mime", "application/x-gnometree"))
            self.assertFalse(icon.exists())
            self.assertFalse(launcher.exists())
            self.assertTrue(document.is_file())
            self.assertTrue(working_copy.is_dir())
            self.assertEqual(preferences.read_bytes(), saved_preferences)
