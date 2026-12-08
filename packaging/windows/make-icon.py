"""Convert the existing SVG into a single 256px PNG-backed Windows ICO."""
import struct
import sys
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(sys.argv[1], 256, 256, False)
ok, png = pixbuf.save_to_bufferv("png", [], [])
if not ok:
    raise RuntimeError("Unable to create icon")
header = struct.pack("<HHHBBBBHHII", 0, 1, 1, 0, 0, 0, 0, 1, 32, len(png), 22)
Path(sys.argv[2]).write_bytes(header + png)
