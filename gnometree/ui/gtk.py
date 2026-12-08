"""Versioned PyGObject imports shared by all native views."""

import os
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
gi.require_version("Poppler", "0.18")
gi.require_foreign("cairo")
from gi.repository import (
    Adw,
    Gdk,
    GdkPixbuf,
    Gio,
    GLib,
    Gtk,
    Pango,
    PangoCairo,
    Poppler,
)

__all__ = ["Adw", "Gdk", "GdkPixbuf", "Gio", "GLib", "Gtk", "Pango", "PangoCairo", "Poppler"]


def open_pdf(path):
    path = Path(path).absolute()
    if os.name == "nt":
        # Poppler can retain a file mapping while a preview lives. On Windows this
        # can block media deletion and whole-directory restore; own the bytes instead.
        return Poppler.Document.new_from_bytes(GLib.Bytes.new(path.read_bytes()), None)
    return Poppler.Document.new_from_file(path.as_uri(), None)
