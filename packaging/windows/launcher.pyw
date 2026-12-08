"""Initialize a relocated Windows runtime before importing GI."""
import ctypes
import io
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path


def launch():
    root = Path(__file__).resolve().parent
    bin_dir = root / "bin"
    # Restrict the search path to the shipped runtime and Windows.
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    os.environ["PATH"] = os.pathsep.join(map(str, (bin_dir, system / "System32", system)))
    os.environ["GI_TYPELIB_PATH"] = str(root / "lib" / "girepository-1.0")
    os.environ["GIO_MODULE_DIR"] = str(root / "lib" / "gio" / "modules")
    os.environ["XDG_DATA_DIRS"] = str(root / "share")
    os.environ["GSETTINGS_SCHEMA_DIR"] = str(root / "share" / "glib-2.0" / "schemas")
    os.environ["GTK_DATA_PREFIX"] = str(root)
    os.environ["FONTCONFIG_PATH"] = str(root / "etc" / "fonts")
    cert = root / "etc" / "ssl" / "certs" / "ca-bundle.crt"
    if cert.exists():
        os.environ["SSL_CERT_FILE"] = str(cert)
    sys.path.insert(0, str(root))
    with os.add_dll_directory(str(bin_dir)), tempfile.TemporaryDirectory(prefix="gnometree-runtime-") as temp:
        cache = Path(temp) / "loaders.cache"
        loaders = sorted((root / "lib" / "gdk-pixbuf-2.0").glob("*/loaders/*.dll"))
        if loaders:
            with cache.open("wb") as stream:
                subprocess.run(
                    [str(bin_dir / "gdk-pixbuf-query-loaders.exe"), *map(str, loaders)],
                    stdout=stream, stderr=subprocess.PIPE, check=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            os.environ["GDK_PIXBUF_MODULE_FILE"] = str(cache)
        if sys.argv[1:] == ["--smoke-test"]:
            from gnometree.ui.gtk import Adw, Gdk, GdkPixbuf, Gio
            from gnometree.ui.window import Window
            from gnometree.family import Family
            from gnometree.demo import populate
            Adw.init()
            if Gdk.Display.get_default() is None:
                raise RuntimeError("GTK cannot open a Windows display")
            formats = {fmt.get_name() for fmt in GdkPixbuf.Pixbuf.get_formats()}
            if not {"png", "jpeg"}.issubset(formats):
                raise RuntimeError("Missing image loaders: " + repr(formats))
            app = Adw.Application(application_id="io.github.saulgajda.GnomeTree.Smoke",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
            app.register(None)
            store = Family(Path(temp) / "archive")
            try:
                populate(store)
                window = Window(app, store, True)
                window.present()
                window.destroy()
            finally:
                store.close()
            return 0
        from gnometree.__main__ import main
        return main()


if __name__ == "__main__":
    graphical = sys.stderr is None
    if graphical:
        sys.stderr = io.StringIO()
    try:
        result = launch()
    except Exception:
        traceback.print_exc(file=sys.stderr)
        result = 1
    if result and graphical:
        ctypes.windll.user32.MessageBoxW(None, sys.stderr.getvalue() or "Nie można uruchomić GnomeTree.", "GnomeTree", 0x10)
    sys.exit(result)
