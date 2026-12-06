"""Versioned PyGObject imports shared by all native views."""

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
