from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

import cairo

from ..family import name
from ..media import release_media_job, submit_media_job
from ..i18n import gettext as tr
from .gtk import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, Poppler
from .mentions import MentionTextView, show_mentions
from .widgets import (
    Dialog,
    ERRORS,
    box,
    button,
    single_use_button,
    choose,
    choose_file,
    choose_person,
    clear,
    combo,
    contents,
    confirm,
    entry,
    label,
    scroll,
    section,
)


thumbnail_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="gnometree-thumbnail")
image_edit_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gnometree-image-edit")


def render_pdf_thumbnail(path, resolution):
    """Render the first page to PNG for the thumbnail worker and its cache."""
    document = Poppler.Document.new_from_file(path.as_uri(), None)
    page = document.get_page(0) if document.get_n_pages() else None
    return render_pdf_page(page, resolution)


def render_pdf_page(page, resolution):
    if page is None:
        return None
    width, height = page.get_size()
    if not all(isfinite(size) and size > 0 for size in (width, height)):
        return None
    scale = min(resolution[0] / width, resolution[1] / height)
    if not isfinite(scale) or scale <= 0:
        return None
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    with cairo.ImageSurface(cairo.FORMAT_RGB24, w, h) as surface:
        cr = cairo.Context(surface)
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        cr.scale(scale, scale)
        page.render(cr)
        png = BytesIO()
        surface.write_to_png(png)
        return png.getvalue()


def load_thumbnail(path, kind, resolution):
    cache = path.parent / ".thumbnails" / path.name / f"{resolution[0]}x{resolution[1]}.png"
    try:
        if not path.is_file():
            return None
        return GdkPixbuf.Pixbuf.new_from_file(str(cache))
    except (OSError, GLib.Error):
        pass
    png = None
    try:
        if kind == "pdf":
            png = render_pdf_thumbnail(path, resolution)
            if png is None:
                return None
            stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(png))
            pix = GdkPixbuf.Pixbuf.new_from_stream(stream, None)
        else:
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), *resolution, True)
    except (OSError, GLib.Error, cairo.Error):
        return None
    if pix is None:
        return None
    try:
        # Edits and deletions can invalidate a pending request.
        if path.is_file():
            cache.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=cache.parent, delete=False) as temp:
                staged = Path(temp.name)
            try:
                if png is not None:
                    staged.write_bytes(png)
                else:
                    pix.savev(str(staged), "png", ["compression"], ["1"])
                if path.is_file():
                    # Atomically publish the finished PNG, replacing an unreadable cache entry.
                    staged.replace(cache)
                    if not path.is_file():
                        cache.unlink(missing_ok=True)
            finally:
                staged.unlink(missing_ok=True)
    except (OSError, GLib.Error):
        pass
    return pix


class Thumbnail(Gtk.Overlay):
    def __init__(self, path, kind):
        super().__init__()
        self.path = path
        self.kind = kind
        self.resolution = None
        self.pix = None
        self.pending = None
        self.surface = Gtk.DrawingArea()
        self.surface.set_draw_func(self.draw)
        self.set_child(self.surface)
        self.placeholder = Gtk.Image(
            icon_name="image-missing-symbolic", pixel_size=42, visible=False,
            halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, can_target=False,
        )
        self.add_overlay(self.placeholder)
        self.connect("unmap", self.cancel_load)

    def cancel_load(self, *_):
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None
            self.resolution = None

    def thumbnail_loaded(self, request, path):
        release_media_job(path)
        if request is self.pending:
            self.pending = None
            self.pix = request.result()
            self.placeholder.set_visible(self.pix is None)
            self.surface.queue_draw()
        return GLib.SOURCE_REMOVE

    def draw(self, _area, cr, width, height):
        factor = self.get_scale_factor()
        resolution = width * factor, height * factor
        if min(resolution) < 1:
            return
        if resolution != self.resolution:
            self.cancel_load()
            self.resolution = resolution
            try:
                path = self.path() if callable(self.path) else self.path
            except ERRORS:
                self.pix = None
                self.placeholder.set_visible(True)
            else:
                self.pending = submit_media_job(thumbnail_workers, load_thumbnail, path, self.kind, resolution)
                self.pending.add_done_callback(
                    lambda request: GLib.idle_add(self.thumbnail_loaded, request, path)
                )
        if self.pix:
            w, h = self.pix.get_width(), self.pix.get_height()
            cr.translate((width - w / factor) / 2, (height - h / factor) / 2)
            cr.scale(1 / factor, 1 / factor)
            Gdk.cairo_set_source_pixbuf(cr, self.pix, 0, 0)
            cr.paint()


def media_tile(path, kind, title, size, open_medium, *, show_kind=False):
    body = box(spacing=6, margin=8)
    image = Thumbnail(path, kind)
    image.set_size_request(*size)
    body.append(image)
    caption = label(title, "heading")
    caption.set_max_width_chars(20)
    caption.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    body.append(caption)
    if show_kind:
        body.append(label(tr("Dokument PDF") if kind == "pdf" else tr("Obraz"), "dim-label"))
    tile = Gtk.Button(child=body, tooltip_text=title)
    tile.add_css_class("card")
    tile.connect("clicked", lambda _button: open_medium())
    return tile


class MediaPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.win = win
        self.displayed_items = None
        bar = box(False, 8, 14)
        self.query = Gtk.SearchEntry(placeholder_text=tr("Szukaj w bibliotece…"), hexpand=True)
        self.kind = combo([tr("Wszystkie"), tr("Dokumenty"), tr("Pozostałe")])
        self.unused = Gtk.ToggleButton(label=tr("Nieprzypisane"))
        for w in (
            self.query,
            self.kind,
            self.unused,
            button(tr("Importuj"), self.import_file, "suggested-action"),
        ):
            bar.append(w)
        self.append(bar)
        self.cards = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            valign=Gtk.Align.START,
            min_children_per_line=1,
            max_children_per_line=6,
        )
        self.cards.set_margin_start(14)
        self.cards.set_margin_end(14)
        self.empty = label(tr("Brak mediów"), "title-3")
        self.empty.set_halign(Gtk.Align.CENTER)
        self.append(self.empty)
        self.append(scroll(self.cards))
        self.query.connect("search-changed", self.refresh)
        self.kind.connect("notify::selected", self.refresh)
        self.unused.connect("toggled", self.refresh)

    def import_file(self):
        def imported(path):
            mid = self.win.import_validated(path)
            self.win.changed()
            self.win.medium(mid, editing=True)

        choose_file(self.win, tr("Importuj obraz lub PDF"), imported)

    def refresh(self, *args):
        items = self.win.lib.items(
            self.query.get_text(),
            is_document=[None, True, False][self.kind.get_selected()],
            unassigned=self.unused.get_active(),
        )
        self.unused.set_label(tr("Nieprzypisane ({count})").format(count=len(self.win.lib.items(unassigned=True))))
        # A digest change invalidates the corresponding thumbnail.
        if items == self.displayed_items:
            return
        self.displayed_items = items
        while self.cards.get_first_child():
            self.cards.remove(self.cards.get_first_child())
        self.empty.set_visible(not items)
        for item in items:
            mid = item["id"]
            tile = media_tile(
                lambda k=mid: self.win.lib.path(k), item["type"], item["name"], (174, 136),
                lambda k=mid: self.win.medium(k), show_kind=True,
            )
            self.cards.insert(tile, -1)


class Preview(Gtk.DrawingArea):
    ZOOM_STEP = 1.25

    def __init__(self, dialog, item, path):
        super().__init__(height_request=295, hexpand=True, vexpand=True)
        self.d = dialog
        self.pic = self.pdf = None
        self.page = 0
        if item["type"] == "image":
            self.load_image(path)
        else:
            self.pdf = Poppler.Document.new_from_file(path.as_uri(), None)
        self.zoom = 1.0
        self.pan = (0, 0)
        self.show_annotations = True
        self.highlighted_person = None
        self.mode = False
        self.tag_person = None
        self.edit_id = None
        self.edit_id = None
        self.draft = None
        self.started = False
        self.dragged = False
        self.bounds = (0, 0, 1, 1)
        self.set_draw_func(self.draw)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self.annotation_tooltip)
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self.begin)
        drag.connect("drag-update", self.update)
        drag.connect("drag-end", self.end)
        self.add_controller(drag)
        pan = Gtk.GestureDrag(button=Gdk.BUTTON_MIDDLE)
        pan.connect("drag-begin", self.start_pan)
        pan.connect("drag-update", self.pan_by)
        self.add_controller(pan)
        click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        click.connect("released", self.hit)
        self.add_controller(click)
        wheel = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
        )
        wheel.connect("scroll", self.scroll)
        self.add_controller(wheel)

    def load_image(self, path):
        image_path = str(path)
        _, width, height = GdkPixbuf.Pixbuf.get_file_info(image_path)
        self.image_size = width, height
        self.pic = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            image_path, *self.preview_size(width, height), True
        )

    def media_size(self):
        if self.pdf:
            return self.pdf.get_page(self.page).get_size()
        return self.image_size

    @staticmethod
    def preview_size(width, height):
        scale = min(1, 4096 / max(width, height, 1))
        return max(1, round(width * scale)), max(1, round(height * scale))

    def fit(self):
        self.zoom = 1.0
        self.pan = (0, 0)
        self.queue_draw()

    def scale_by(self, factor):
        zoom = min(6, max(0.5, self.zoom * factor))
        ratio = zoom / self.zoom
        self.pan = (self.pan[0] * ratio, self.pan[1] * ratio)
        self.zoom = zoom
        self.queue_draw()

    def scroll(self, controller, _dx, dy):
        if not dy or not controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            return False
        self.scale_by(self.ZOOM_STEP if dy < 0 else 1 / self.ZOOM_STEP)
        return True

    def start_pan(self, *_):
        self.pan_origin = self.pan
        self.dragged = False

    def pan_by(self, _gesture, dx, dy):
        if not self.dragged and abs(dx) + abs(dy) <= 4:
            return
        self.dragged = True
        self.pan = (self.pan_origin[0] + dx, self.pan_origin[1] + dy)
        self.queue_draw()

    def draw(self, _w, cr, w, h):
        cr.set_source_rgb(0.19, 0.21, 0.20)
        cr.paint()
        page = self.pdf.get_page(self.page) if self.pdf else None
        iw, ih = page.get_size() if page else (self.pic.get_width(), self.pic.get_height())
        scale = self.zoom * min(w / iw, h / ih)
        ww, hh = iw * scale, ih * scale
        margin_x, margin_y = (w - ww) / 2, (h - hh) / 2
        limit_x, limit_y = max(0, -margin_x), max(0, -margin_y)
        dx, dy = self.pan
        self.pan = (max(-limit_x, min(limit_x, dx)), max(-limit_y, min(limit_y, dy)))
        x, y = margin_x + self.pan[0], margin_y + self.pan[1]
        bounds = x, y, ww, hh
        if bounds != self.bounds:
            self.bounds = bounds
            self.trigger_tooltip_query()
        cr.save()
        cr.translate(x, y)
        cr.scale(scale, scale)
        if page:
            cr.set_source_rgb(1, 1, 1)
            cr.rectangle(0, 0, iw, ih)
            cr.fill()
            page.render(cr)
        else:
            Gdk.cairo_set_source_pixbuf(cr, self.pic, 0, 0)
            cr.paint()
        cr.restore()
        if self.mode == "crop":
            if self.draft:
                left, top, rw, rh = self.draft
                cr.rectangle(x, y, ww, hh)
                cr.rectangle(x + left * ww, y + top * hh, rw * ww, rh * hh)
                # The even-odd rule leaves the selected rectangle undimmed.
                cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
                cr.set_source_rgba(0, 0, 0, 0.55)
                cr.fill()
                cr.rectangle(x + left * ww, y + top * hh, rw * ww, rh * hh)
                cr.set_source_rgb(1, 1, 1)
                cr.set_line_width(2)
                cr.stroke()
            return
        annotations = self.page_annotations() if self.show_annotations else ()
        rectangles = [
            (tuple(a[k] for k in ("x", "y", "w", "h")), a["person_id"] == self.highlighted_person)
            for a in annotations
        ]
        rectangles.sort(key=lambda item: item[1])
        if self.draft:
            rectangles.append((self.draft, False))
        for rect, highlighted in rectangles:
            left, t, rw, rh = rect
            cr.rectangle(x + left * ww, y + t * hh, rw * ww, rh * hh)
            fill = (1, 0.67, 0.10, 0.28) if highlighted else (0.15, 0.80, 0.52, 0.16)
            cr.set_source_rgba(*fill)
            cr.fill_preserve()
            if highlighted:
                cr.set_source_rgb(0.22, 0.14, 0.04)
                cr.set_line_width(5)
                cr.stroke_preserve()
            cr.set_source_rgb(*((1, 0.76, 0.23) if highlighted else (0.42, 1, 0.65)))
            cr.set_line_width(2)
            cr.stroke()

    def normalized(self, px, py):
        x, y, w, h = self.bounds
        return (px - x) / w, (py - y) / h

    def begin(self, _g, x, y):
        self.start_pan()
        self.origin = (x, y)
        nx, ny = self.normalized(x, y)
        self.started = self.mode and 0 <= nx <= 1 and 0 <= ny <= 1
        if self.started and self.mode == "crop":
            self.d.apply_crop.set_sensitive(False)

    def update(self, _g, dx, dy):
        if not self.mode:
            self.pan_by(_g, dx, dy)
            return
        if not self.started:
            return
        x, y = self.origin
        ax, ay = self.normalized(x, y)
        bx, by = self.normalized(x + dx, y + dy)
        bx, by = max(0, min(1, bx)), max(0, min(1, by))
        self.draft = min(ax, bx), min(ay, by), abs(ax - bx), abs(ay - by)
        self.queue_draw()

    def end(self, g, dx, dy):
        if not self.started:
            return
        self.update(g, dx, dy)
        self.started = False
        rect, aid = self.draft, self.edit_id
        if self.mode == "crop":
            valid = rect and rect[2] * self.bounds[2] > 3 and rect[3] * self.bounds[3] > 3
            self.draft = rect if valid else None
            self.d.apply_crop.set_sensitive(bool(self.draft))
            self.queue_draw()
            return
        self.draft = None
        if rect and abs(dx) > 3 and abs(dy) > 3:
            self.dragged = True

            pid = self.tag_person
            self.d.mode(False)

            def save():
                self.d.win.lib.annotate(self.d.mid, pid, rect, aid, page=self.page)
                self.d.refresh()
                self.d.win.changed()

            self.d.win.guarded(save)
        self.queue_draw()

    def page_annotations(self):
        return (a for a in self.d.annotations if a["page"] == self.page)

    def annotation_at(self, x, y):
        if not self.show_annotations or self.mode:
            return None
        nx, ny = self.normalized(x, y)
        for a in self.page_annotations():
            if a["x"] <= nx <= a["x"] + a["w"] and a["y"] <= ny <= a["y"] + a["h"]:
                return a
        return None

    def annotation_tooltip(self, _widget, x, y, keyboard, tooltip):
        annotation = None if keyboard else self.annotation_at(x, y)
        if annotation is None:
            return False
        tooltip.set_text(name(self.d.s.person(annotation["person_id"])))
        return True

    def highlight_person(self, pid):
        if pid != self.highlighted_person:
            self.highlighted_person = pid
            self.queue_draw()

    def hit(self, _g, _n, x, y):
        if not self.started and not self.dragged:
            annotation = self.annotation_at(x, y)
            if annotation is not None:
                self.d.profile(annotation["person_id"])


def prepare_image_edit(path, clockwise, crop):
    pix = GdkPixbuf.Pixbuf.new_from_file(str(path))
    width, height = pix.get_width(), pix.get_height()
    if clockwise is None:
        x, y, w, h = crop
        left, top = min(width - 1, round(x * width)), min(height - 1, round(y * height))
        right = min(width, max(left + 1, round((x + w) * width)))
        bottom = min(height, max(top + 1, round((y + h) * height)))
        edited = pix.new_subpixbuf(left, top, right - left, bottom - top)

        def transform(x1, y1, x2, y2):
            return x1 - left, y1 - top, x2 - left, y2 - top
    else:
        rotation = (
            GdkPixbuf.PixbufRotation.CLOCKWISE if clockwise
            else GdkPixbuf.PixbufRotation.COUNTERCLOCKWISE
        )
        edited = pix.rotate_simple(rotation)

        def transform(x1, y1, x2, y2):
            if clockwise:
                return height - y2, x1, height - y1, x2
            return y1, width - x2, y2, width - x1

    size = edited.get_width(), edited.get_height()
    preview_size = Preview.preview_size(*size)
    preview = edited if preview_size == size else edited.scale_simple(
        *preview_size, GdkPixbuf.InterpType.BILINEAR
    )
    _, png = edited.save_to_bufferv("png", ["compression"], ["1"])
    return png, (width, height), size, transform, preview


class MediaDialog(Dialog):
    SIDE_PANEL_WIDTH = 320

    def __init__(self, win, mid, *, editing=False):
        self.mid = mid
        item = win.lib.item(mid)
        super().__init__(win, item["name"], 1040, 1000, tr("Zamknij"))
        self.edit_button = Gtk.ToggleButton(
            icon_name="document-edit-symbolic", tooltip_text=tr("Edytuj medium")
        )
        self.edit_button.add_css_class("flat")
        self.edit_button.update_property([Gtk.AccessibleProperty.LABEL], [tr("Edytuj medium")])
        self.header.pack_end(self.edit_button)
        delete_title = tr("Usuń medium")
        self.delete_button = button(delete_title, self.delete, "flat", "user-trash-symbolic")
        self.delete_button.update_property([Gtk.AccessibleProperty.LABEL], [delete_title])
        self.delete_button.set_visible(False)
        self.header.pack_end(self.delete_button)
        self.rename_button = button(tr("Zmień nazwę"), self.rename, "flat")
        self.rename_button.set_visible(False)
        self.header.pack_end(self.rename_button)
        self.s = win.store
        self.annotations = []
        self.preview = Preview(self, item, win.lib.path(mid))
        surface = Gtk.Overlay(child=self.preview, vexpand=True)
        zoom = box(False, 2, 12)
        zoom.set_halign(Gtk.Align.END)
        zoom.set_valign(Gtk.Align.END)
        zoom.add_css_class("overlay-tools")
        for caption, icon, action in (
            (tr("Przybliż"), "zoom-in-symbolic", lambda: self.preview.scale_by(Preview.ZOOM_STEP)),
            (tr("Oddal"), "zoom-out-symbolic", lambda: self.preview.scale_by(1 / Preview.ZOOM_STEP)),
            (tr("Dopasuj"), "zoom-fit-best-symbolic", self.preview.fit),
        ):
            control = button(caption, action, "flat", icon)
            control.update_property([Gtk.AccessibleProperty.LABEL], [control.get_tooltip_text()])
            zoom.append(control)
        surface.add_overlay(zoom)
        self.body.append(surface)
        details = box()
        self.details_scroll = scroll(details)
        self.details_scroll.set_hexpand(False)
        self.details_scroll.set_vexpand(False)
        self.body.append(self.details_scroll)
        bar = box(False)
        details.append(bar)
        self.crop_btn = None
        self.image_tools = None
        if self.preview.pdf:
            self.page_label = label("")
            bar.append(
                button(tr("Poprzednia strona"), lambda: self.turn(-1), "flat", "go-previous-symbolic")
            )
            bar.append(self.page_label)
            bar.append(button(tr("Następna strona"), lambda: self.turn(1), "flat", "go-next-symbolic"))
        else:
            self.image_tools = box(False)
            for caption, icon, clockwise in (
                (tr("Obróć o 90° w lewo"), "object-rotate-left-symbolic", False),
                (tr("Obróć o 90° w prawo"), "object-rotate-right-symbolic", True),
            ):
                control = button(
                    caption, lambda cw=clockwise: self.edit_image(clockwise=cw), "flat", icon
                )
                control.update_property([Gtk.AccessibleProperty.LABEL], [caption])
                self.image_tools.append(control)
            self.crop_btn = button(tr("Kadruj"), self.toggle_crop)
            self.image_tools.append(self.crop_btn)
            self.apply_crop = button(tr("Zastosuj kadr"), self.edit_image, "suggested-action")
            self.apply_crop.set_visible(False)
            self.apply_crop.set_halign(Gtk.Align.START)
            details.append(self.image_tools)
            details.append(self.apply_crop)
            self.crop_hint = label(tr("Przeciągnij po obrazie, aby wybrać kadr."), "dim-label", True)
            self.crop_hint.set_visible(False)
            details.append(self.crop_hint)
        annotation_label = tr("Pokaż oznaczenia") if self.preview.pdf else tr("Pokaż oznaczenia na zdjęciu")
        show_annotations = Gtk.CheckButton(label=annotation_label, active=True)
        show_annotations.connect("toggled", self.toggle_annotations)
        details.insert_child_after(show_annotations, bar)
        self.cancel_tag = button(tr("Przeciągnij prostokąt · Anuluj oznaczanie"), lambda: self.mode(False))
        self.cancel_tag.set_visible(False)
        details.insert_child_after(self.cancel_tag, bar)
        self.links = box()
        details.append(self.links)
        self.document_mark = Gtk.CheckButton(label=tr("Oznacz jako dokument"))
        details.append(self.document_mark)
        self.document_section = box()
        details.append(self.document_section)
        title = tr("Źródło")
        section(self.document_section, title)
        self.document_field = MentionTextView(win, title)
        self.document_preview = label("", wrap=True)
        self.document_preview.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.document_preview.set_valign(Gtk.Align.START)
        self.document_preview.set_selectable(True)
        for side in ("top", "bottom", "start", "end"):
            getattr(self.document_preview, "set_margin_" + side)(8)
        self.document_link_handler = None
        editor_scroll = scroll(self.document_field)
        editor_scroll.set_vexpand(False)
        editor_scroll.set_min_content_height(150)
        editor_scroll.add_css_class("frame")
        preview_scroll = scroll(self.document_preview)
        preview_scroll.set_vexpand(False)
        preview_scroll.set_min_content_height(150)
        preview_scroll.add_css_class("frame")
        self.document_views = Gtk.Stack()
        self.document_views.add_named(editor_scroll, "edit")
        self.document_views.add_named(preview_scroll, "preview")
        self.document_section.append(self.document_views)
        self.document_actions = box(False)
        details.append(self.document_actions)
        self.document_save = button(tr("Zapisz"), self.save_document, "suggested-action")
        self.document_actions.append(self.document_save)
        self.document_actions.append(button(tr("Anuluj"), self.load_document))
        self.document_mark.connect("toggled", self.document_changed)
        self.document_field.get_buffer().connect("changed", lambda *_: self.document_actions.set_sensitive(True))
        self.load_document(item=item)
        self.dialog.set_size_request(360, 360)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760sp"))
        self.dialog.add_breakpoint(narrow)
        self.dialog.connect("notify::current-breakpoint", self.update_layout)
        if self.preview.pdf:
            self.turn(0)
        else:
            self.update_layout()
        self.edit_button.connect("toggled", self.toggle_editing)
        if self.image_tools is not None:
            self.image_tools.set_visible(False)
        if editing:
            self.edit_button.set_active(True)
        else:
            self.refresh()

    def update_layout(self, *_):
        width, height = self.preview.media_size()
        wide = self.dialog.get_current_breakpoint() is None
        beside = wide and (height > width or self.document_section.get_visible())
        self.preview.set_size_request(-1, 180 if not wide and self.document_section.get_visible() else 295)
        self.body.set_orientation(Gtk.Orientation.HORIZONTAL if beside else Gtk.Orientation.VERTICAL)
        self.details_scroll.set_size_request(self.SIDE_PANEL_WIDTH if beside else -1, -1)
        self.details_scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC if beside else Gtk.PolicyType.NEVER
        )
        self.details_scroll.set_propagate_natural_height(not beside)

    def toggle_editing(self, toggle):
        editing = toggle.get_active()
        caption = tr("Zakończ edycję") if editing else tr("Edytuj medium")
        toggle.set_tooltip_text(caption)
        toggle.update_property([Gtk.AccessibleProperty.LABEL], [caption])
        self.delete_button.set_visible(editing)
        self.rename_button.set_visible(editing)
        self.load_document()
        if self.image_tools is not None:
            self.image_tools.set_visible(editing)
        if not editing:
            self.mode(False)
        self.refresh()

    def toggle_crop(self):
        cropping = self.preview.mode != "crop"
        self.mode("crop" if cropping else False)
        if cropping:
            self.preview.fit()

    def edit_image(self, *, clockwise=None):
        crop = self.preview.draft
        if clockwise is None and (self.preview.mode != "crop" or crop is None):
            return
        path = self.win.lib.path(self.mid)
        self.dialog.set_can_close(False)
        self.header.set_sensitive(False)
        self.body.set_sensitive(False)
        self.error.remove_css_class("error")
        self.error.set_label(tr("Zapisywanie obrazu…"))
        self.error.set_visible(True)
        request = submit_media_job(image_edit_worker, prepare_image_edit, path, clockwise, crop)
        request.add_done_callback(lambda result: GLib.idle_add(self.finish_image_edit, result, path))

    def finish_image_edit(self, request, path):
        release_media_job(path)
        self.dialog.set_can_close(True)
        self.header.set_sensitive(True)
        self.body.set_sensitive(True)
        try:
            png, size_before, size_after, transform, preview = request.result()
            self.win.lib.save_image_edit(self.mid, png, size_before, size_after, transform)
        except ERRORS as exc:
            self.error.add_css_class("error")
            self.error.set_label(str(exc))
            return GLib.SOURCE_REMOVE
        self.preview.pic = preview
        self.preview.image_size = size_after
        self.update_layout()
        self.error.set_visible(False)
        self.mode(False)
        self.preview.fit()
        self.refresh()
        self.win.changed()
        return GLib.SOURCE_REMOVE

    def toggle_annotations(self, toggle):
        self.preview.show_annotations = toggle.get_active()
        self.preview.trigger_tooltip_query()
        self.preview.queue_draw()

    def rename(self):
        editor = Dialog(self.win, tr("Zmień nazwę medium"), 460, 180)
        field = entry(editor.body, tr("Nazwa w bibliotece"), self.dialog.get_title())

        def save():
            new_name = self.win.lib.rename(self.mid, field.get_text())
            self.dialog.set_title(new_name)
            self.win.changed()

        save_button = editor.save(save)
        field.connect("activate", lambda *_: save_button.emit("clicked"))
        editor.open()
        field.grab_focus()

    def load_document(self, *, item=None):
        if item is None:
            item = self.win.lib.item(self.mid)
        editing = self.edit_button.get_active()
        self.document_mark.set_active(bool(item["is_document"]))
        self.document_mark.set_visible(editing)
        self.document_field.load(item["document_text"])
        self.document_field.set_editable(editing)
        if not editing:
            if self.document_link_handler is not None:
                self.document_preview.disconnect(self.document_link_handler)
            self.document_link_handler = show_mentions(
                self.document_preview, item["document_text"], self.win, dismiss=self.close
            )
        self.document_views.set_visible_child_name("edit" if editing else "preview")
        self.document_section.set_visible(self.document_mark.get_active())
        self.document_actions.set_visible(editing)
        self.document_actions.set_sensitive(False)
        self.update_layout()

    def document_changed(self, *_):
        self.document_section.set_visible(self.document_mark.get_active())
        self.document_actions.set_sensitive(True)
        self.update_layout()

    def save_document(self):
        try:
            self.win.lib.save_document(self.mid, self.document_mark.get_active(), contents(self.document_field))
        except ERRORS as exc:
            self.error.set_label(str(exc))
            self.error.set_visible(True)
            return
        self.error.set_visible(False)
        self.document_actions.set_sensitive(False)
        self.win.changed()

    def turn(self, delta):
        n = self.preview.pdf.get_n_pages()
        page = max(0, min(n - 1, self.preview.page + delta))
        if page != self.preview.page:
            self.mode(False)
            self.preview.page = page
            self.preview.pan = (0, 0)
            self.preview.trigger_tooltip_query()
        self.page_label.set_label(f"{page + 1} / {n}")
        self.update_layout()
        self.preview.queue_draw()

    def mode(self, on, *, pid=None, aid=None):
        self.preview.mode = on
        self.preview.tag_person = pid
        self.cancel_tag.set_visible(on is True)
        self.preview.trigger_tooltip_query()
        self.preview.edit_id = aid
        self.preview.started = False
        self.preview.draft = None
        self.preview.queue_draw()
        self.preview.set_cursor_from_name("crosshair" if on else "default")
        if self.crop_btn is not None:
            cropping = on == "crop"
            self.crop_btn.set_label(tr("Anuluj kadrowanie") if cropping else tr("Kadruj"))
            if cropping:
                hint = tr("Przeciągnij po obrazie, aby wybrać kadr.")
                if self.annotations:
                    hint += tr(" Oznaczenia całkowicie poza kadrem zostaną usunięte.")
                self.crop_hint.set_label(hint)
            self.crop_hint.set_visible(cropping)
            self.apply_crop.set_visible(cropping)
            self.apply_crop.set_sensitive(False)
        if on:
            self.preview.grab_focus()
            ancestor = self.preview.get_ancestor(Gtk.ScrolledWindow)
            if ancestor:
                ancestor.get_vadjustment().set_value(0)

    def profile(self, pid):
        self.close()
        self.win.open_profile(pid)

    def refresh(self):
        clear(self.links)
        self.preview.highlight_person(None)
        editing = self.edit_button.get_active()
        self.annotations = self.s.rows(
            "SELECT * FROM annotation WHERE media_id=? ORDER BY id DESC", (self.mid,)
        )
        self.preview.trigger_tooltip_query()
        self.preview.queue_draw()
        linked_people = self.s.rows("SELECT person_id FROM person_media WHERE media_id=?", (self.mid,))
        linked_events = self.s.rows("SELECT event_id FROM event_media WHERE media_id=?", (self.mid,))
        tags_by_person = {}
        for annotation in reversed(self.annotations):
            tags_by_person.setdefault(annotation["person_id"], []).append(annotation)
        for entity, title, add_title in (
            ("person", tr("Powiązane osoby"), tr("Przypisz do osoby")),
            ("event", tr("Powiązane wydarzenia"), tr("Przypisz do wydarzenia")),
        ):
            linked = linked_people if entity == "person" else linked_events
            if not editing and not linked:
                continue
            section(self.links, title)
            for (target,) in linked:
                row = box(False)
                caption = (
                    name(self.s.person(target))
                    if entity == "person"
                    else self.win.event_caption(target)
                )

                def view(k=target, t=entity):
                    if t == "person":
                        self.profile(k)
                    else:
                        self.close()
                        self.win.event_detail(k)

                link = button(caption, view, "flat")
                link.get_child().set_ellipsize(Pango.EllipsizeMode.END)
                row.append(link)
                if entity == "person":
                    hover = Gtk.EventControllerMotion()
                    hover.connect("enter", lambda _motion, _x, _y, pid=target: self.preview.highlight_person(pid))
                    hover.connect("leave", lambda _motion: self.preview.highlight_person(None))
                    link.add_controller(hover)
                    if editing:
                        tag = tr("Dodaj oznaczenie")
                        add_tag = button(
                            tag, lambda pid=target: self.mode(True, pid=pid), "flat", "mark-location-symbolic"
                        )
                        add_tag.update_property([Gtk.AccessibleProperty.LABEL], [tag])
                        row.append(add_tag)
                if editing:
                    row.append(
                        button(
                            tr("Odłącz powiązanie"),
                            lambda t=entity, k=target: self.detach(t, k),
                            "flat",
                            "list-remove-symbolic",
                        )
                    )
                self.links.append(row)
                if editing and entity == "person":
                    self.append_tag_actions(tags_by_person.get(target, ()))
            if editing:
                add = button(add_title, lambda e=entity: self.add_link(e))
                if entity == "event" and not linked_people:
                    add.set_sensitive(False)
                    self.links.append(label(tr("Najpierw przypisz medium do osoby."), "dim-label", True))
                self.links.append(add)

    def append_tag_actions(self, annotations):
        for number, annotation in enumerate(annotations, 1):
            aid, pid, page = annotation["id"], annotation["person_id"], annotation["page"]
            row = box(False)
            row.set_margin_start(18)
            caption = tr("Oznaczenie {number}").format(number=number)
            if self.preview.pdf:
                caption = tr("Oznaczenie {number} · strona {page}").format(number=number, page=page + 1)
            text = label(caption, "dim-label", True)
            text.set_hexpand(True)
            row.append(text)

            def edit(person=pid, tag=aid, target_page=page):
                if self.preview.pdf:
                    self.turn(target_page - self.preview.page)
                self.mode(True, pid=person, aid=tag)

            row.append(button(tr("Zmień oznaczenie"), edit, "flat", "document-edit-symbolic"))
            row.append(single_use_button(
                tr("Usuń oznaczenie"), lambda tag=aid: self.remove_tag(tag), "flat", "edit-delete-symbolic"
            ))
            self.links.append(row)

    def remove_tag(self, aid):
        if self.preview.edit_id == aid:
            self.mode(False)
        self.s.db.execute("DELETE FROM annotation WHERE id=? AND media_id=?", (aid, self.mid))
        self.refresh()
        self.win.changed()

    def add_link(self, entity):
        def picked(k):
            self.win.lib.assign(self.mid, entity, k)
            self.refresh()
            self.win.changed()

        if entity == "person":
            choose_person(self.win, picked)
        else:
            choose(
                self.win,
                tr("Wybierz wydarzenie"),
                lambda q: self.win.find_events(q, media_id=self.mid),
                lambda k: self.win.guarded(lambda: picked(k)),
            )

    def detach(self, entity, target):
        def apply():
            if entity == "person" and self.preview.tag_person == target:
                self.mode(False)
            self.win.lib.assign(self.mid, entity, target, False)
            self.refresh()
            self.win.changed()

        if entity == "person":
            confirm(
                self.win,
                tr("Odłączyć osobę?"),
                tr("Odłączenie usuwa również jej oznaczenia i użycie tego zdjęcia jako profilowego."),
                tr("Odłącz"),
                apply,
            )
        else:
            apply()

    def delete(self):
        counts = [
            self.s.one(f"SELECT count(*) FROM {table} WHERE media_id=?", (self.mid,))[0]
            for table in ("person_media", "event_media", "annotation")
        ]

        def apply():
            self.win.lib.remove(self.mid)
            self.close()
            self.win.changed()

        confirm(
            self.win,
            tr("Usunąć medium z archiwum?"),
            tr("Osoby: {people}. Wydarzenia: {events}. Oznaczenia: {tags}. "
              "Usunięte zostaną te powiązania i kopia pliku w bibliotece.").format(
                  people=counts[0], events=counts[1], tags=counts[2],
              ),
            tr("Usuń"),
            apply,
        )
