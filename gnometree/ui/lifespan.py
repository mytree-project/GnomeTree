"""Drawing and hit testing for the horizontal lifespan view."""

from math import ceil, floor

import cairo

from ..i18n import gettext as tr
from ..lifespan import BAR_HEIGHT, LABEL_WIDTH, MORE_WIDTH, ROW_HEIGHT
from .gtk import Pango, PangoCairo


AXIS_HEIGHT = 36
UNDATED_LEFT = 18
UNDATED_WIDTH = 228


def tick_years(left, right, year_width):
    step = next((unit for unit in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)
                 if unit * year_width >= 66), 10000)
    first = max(step, ceil(left / step) * step)
    return range(first, min(9999, floor(right)) + 1, step)


def draw_timeline(canvas, cr, width, bottom, fg, line, dark, accent):
    # Imported here to share the tree's font, color and icon drawing without a module cycle.
    from .canvas import card_label, centered_text, icon_button, ink, rounded

    chart = canvas.lifespan_layout
    offset, scroll = canvas.lifespan_offset
    year_width = canvas.lifespan_year_width
    tools_bottom = max(AXIS_HEIGHT, bottom)
    ticks = tick_years(-offset / year_width, (width - offset) / year_width, year_width) if chart.years else ()
    cr.save()
    cr.rectangle(0, AXIS_HEIGHT, width, tools_bottom - AXIS_HEIGHT)
    cr.clip()
    ink(cr, line)
    cr.set_line_width(1)
    grid_bottom = min(tools_bottom, AXIS_HEIGHT + chart.row_count * ROW_HEIGHT - scroll)
    if grid_bottom > AXIS_HEIGHT:
        for year in ticks:
            x = offset + year * year_width
            cr.move_to(x, AXIS_HEIGHT)
            cr.line_to(x, grid_bottom)
        cr.stroke()

    def row_y(row):
        return AXIS_HEIGHT + (row + 0.5) * ROW_HEIGHT - scroll

    def visible(y):
        return AXIS_HEIGHT - ROW_HEIGHT <= y <= tools_bottom + ROW_HEIGHT

    def label(person, left, y, label_width, more_x):
        pid = person.person
        mark = person.death_mark
        name = canvas.person_labels[pid][0]
        if mark:
            name = f"{mark}  {name}"
        caption = card_label(cr, name, 13, bold=pid == canvas.win.nav.center, width=label_width)
        caption.set_alignment(Pango.Alignment.CENTER)
        ink(cr, fg)
        cr.move_to(left, y - caption.get_pixel_size()[1] / 2)
        PangoCairo.show_layout(cr, caption)
        if more_x is not None:
            icon_button(cr, more_x, y, 10, "…", canvas.person_fill(pid, dark), accent)

    for bar in chart.bars:
        y = row_y(bar.row)
        if not visible(y) or bar.hit_right + offset < 0 or bar.hit_left + offset > width:
            continue
        pid = bar.person.person
        x = offset + bar.left
        end = offset + bar.right
        color = canvas.person_fill(pid, dark)
        rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))
        # A life with the same exact birth and death date is a hairline at that date.
        draw_end = end if end > x else x + 1
        gradient = cairo.LinearGradient(x, 0, draw_end, 0)
        border = cairo.LinearGradient(x, 0, draw_end, 0)
        highlighted = pid in (canvas.win.nav.center, canvas.win.nav.detail, canvas.hovered)
        edge_color = accent if highlighted else line
        edge = tuple(int(edge_color[i:i + 2], 16) / 255 for i in (0, 2, 4))
        for stop, alpha in bar.opacity_stops():
            gradient.add_color_stop_rgba(stop, *rgb, alpha)
            border.add_color_stop_rgba(stop, *edge, alpha)
        rounded(cr, x, y - BAR_HEIGHT / 2, draw_end - x, BAR_HEIGHT, min(4, (draw_end - x) / 2))
        cr.set_source(gradient)
        cr.fill_preserve()
        cr.set_source(border)
        cr.set_line_width(2 if highlighted else 1)
        cr.stroke()
        more_x = offset + bar.more_start + MORE_WIDTH / 2 if bar.more else None
        label(bar.person, offset + bar.label_left, y, LABEL_WIDTH, more_x)

    if chart.undated:
        heading_y = row_y(chart.row_count)
        if visible(heading_y):
            title = card_label(cr, tr("Osoby poza osią czasu"), 14, bold=True, width=256)
            ink(cr, fg)
            cr.move_to(UNDATED_LEFT, heading_y - title.get_pixel_size()[1] / 2)
            PangoCairo.show_layout(cr, title)
        for index, person in enumerate(chart.undated, chart.row_count + 1):
            y = row_y(index)
            if not visible(y):
                continue
            rounded(cr, UNDATED_LEFT, y - BAR_HEIGHT / 2, UNDATED_WIDTH, BAR_HEIGHT, 4)
            ink(cr, canvas.person_fill(person.person, dark))
            cr.fill_preserve()
            ink(cr, accent if person.person in (canvas.win.nav.center, canvas.win.nav.detail, canvas.hovered) else line)
            cr.set_line_width(1.3)
            cr.stroke()
            more = person.person in canvas.lifespan_family.hidden
            label(person, UNDATED_LEFT, y, UNDATED_WIDTH,
                  UNDATED_LEFT + UNDATED_WIDTH + MORE_WIDTH / 2 if more else None)
    cr.restore()

    ink(cr, line)
    cr.set_line_width(1)
    cr.move_to(0, AXIS_HEIGHT)
    cr.line_to(width, AXIS_HEIGHT)
    cr.stroke()
    ink(cr, fg)
    for year in ticks:
        x = offset + year * year_width
        # The layout menu occupies the upper-right corner of the canvas.
        if 19 <= x <= width - 68:
            centered_text(cr, str(year), x, AXIS_HEIGHT / 2, "Cantarell Bold", 12)


def timeline_target(chart, hidden, offset, scroll, x, y):
    if y < AXIS_HEIGHT:
        return None, None
    row, row_y = divmod(y - AXIS_HEIGHT + scroll, ROW_HEIGHT)
    if abs(row_y - ROW_HEIGHT / 2) > BAR_HEIGHT / 2:
        return None, None
    row = int(row)
    if row < chart.row_count:
        x -= offset
        for bar in chart.bars:
            if bar.row == row and bar.hit_left <= x <= bar.hit_right:
                kind = "lifespan-more" if bar.more and x >= bar.more_start else "card"
                return bar.person.person, kind
    elif chart.row_count < row <= chart.row_count + len(chart.undated):
        person = chart.undated[row - chart.row_count - 1].person
        if UNDATED_LEFT <= x <= UNDATED_LEFT + UNDATED_WIDTH:
            return person, "card"
        if person in hidden and UNDATED_LEFT + UNDATED_WIDTH < x <= UNDATED_LEFT + UNDATED_WIDTH + MORE_WIDTH:
            return person, "lifespan-more"
    return None, None
