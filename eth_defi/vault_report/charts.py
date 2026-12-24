"""Static charts for the monthly vault report.

Charts are Plotly figures rendered to PNG by
`Kaleido <https://github.com/plotly/Kaleido>`__ with headless Chrome, then framed
by :py:mod:`eth_defi.vault_report.branding`. Styling follows
:py:mod:`eth_defi.vault_report.theme`:

- At most eight categorical series, in the theme's fixed colour order
- Legends with protocol logos instead of plain colour boxes
- Benchmarks matching the vaults' activity: the US Treasury bill for calm
  yield vaults, BTC and ETH for trading and volatile vaults, see
  :py:mod:`eth_defi.vault_report.benchmarks`
- Performance as equity curves in percent of all compared vaults in one chart
  with a shared axis, yields as dots on a rate scale, and dollar TVL changes as
  diverging bars
- Glowing lines for charts with few series, like the website's hero charts

:py:func:`eth_defi.vault_report.panels.render_report_charts` builds every
chart of the post with the ``create_*_figure`` functions, renders it with
:py:func:`render_figure_png` inside one :py:func:`chart_renderer` session and
frames it with :py:func:`eth_defi.vault_report.branding.compose_chart_panel`.

Units and coordinates:

- Sizes are *design pixels*. Figures are laid out at
  :py:data:`IMAGE_WIDTH`, the panel width, and Kaleido exports them at
  :py:data:`eth_defi.vault_report.branding.CHART_SCALE` for high-density
  screens, so a layout never needs to know the export resolution.
- Logos, legends and labels outside the plot area are positioned in Plotly
  *paper coordinates*: 0-1 spans the plot area, not the figure, so negative x
  reaches into the left margin and x above 1 into the right margin. Pixel
  offsets are converted by dividing by the plot area's width or height in
  pixels, the figure size minus its margins. See the
  `Plotly layout reference <https://plotly.com/python/reference/layout/>`__.
- Plotly cannot measure text before rendering, and its legends cannot show
  images, so custom legends and label columns are laid out in Python. Text
  widths are measured with Pillow from the same Inter font files that Chrome
  draws with, see :py:func:`_measure_text`, so the computed layout matches
  the rendered image.
"""

import base64
import contextlib
import datetime
import html
import io
import logging
import os
import re
import tempfile
import textwrap
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import kaleido
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from PIL import Image, ImageFont
from plotly.graph_objects import Figure

from eth_defi.types import Percent
from eth_defi.vault_report.benchmarks import BTC, ETH, TREASURY_BILL
from eth_defi.vault_report.logos import to_data_uri
from eth_defi.vault_report.sections import CAPPED_ANNUALISED_RETURN, CAPPED_RETURN_LABEL, PERP_DEX, ReportCriteria, ReportingPeriod, format_return
from eth_defi.vault_report.theme import ASSETS_DIR, FONT_REGULAR, FONT_SEMIBOLD, ChartTheme, apply_theme

logger = logging.getLogger(__name__)

#: Chart width in design pixels, the same as :py:data:`eth_defi.vault_report.branding.PANEL_WIDTH`.
#: The blog shows images at about 720 px width, so charts are designed at roughly 2× and their font
#: sizes are about twice the displayed size.
IMAGE_WIDTH = 1400

#: Chart height in design pixels; the minimum height of the charts with one row per group, which grow with their rows
IMAGE_HEIGHT = 800

#: Chrome downloaded by ``plotly_get_chrome`` / ``kaleido_get_chrome`` on Linux, used when ``BROWSER_PATH`` is not set
CHOREOGRAPHER_CHROME_PATH = Path("~/.local/share/choreographer/deps/chrome-linux64/chrome").expanduser()

#: Width of charts with a logo legend. The legend margin shrinks to the measured legend, so these
#: charts are drawn narrower to give content about as wide as the panel's inner width, and every
#: chart is shown at the same scale, see :py:func:`eth_defi.vault_report.branding.compose_chart_panel`.
LEGEND_CHART_WIDTH = IMAGE_WIDTH - 70

#: Right margin, in design pixels, reserved for a logo legend before it is measured. Wide enough for
#: a 34-character vault name; :py:func:`add_logo_legend` shrinks the margin to the measured legend.
LEGEND_MARGIN = 480

#: Characters per line of a legend label with a detail or properties; longer vault names wrap. Other
#: labels, such as protocol names, wrap at 24 characters, so short legends stay narrow.
LEGEND_LABEL_CHARACTERS = 34


#: Font size of the curator, protocol and chain row under a vault name, in design pixels
PROPERTY_FONT_SIZE = 14

#: Height of a property icon, in design pixels; a little taller than the 14 px text, so small marks stay legible
PROPERTY_ICON_SIZE = 17

#: Height of one property row, in design pixels
PROPERTY_ROW_HEIGHT = 21

#: Gap between a property icon and its text, in design pixels
PROPERTY_ICON_GAP = 6

#: Gap between two properties on the same row, in design pixels
PROPERTY_GAP = 16

#: Widest property icon as a multiple of its height; wider logos are scaled down to fit
PROPERTY_MAX_ICON_ASPECT = 2.0


@dataclass(slots=True, frozen=True)
class VaultProperty:
    """A vault property shown under the vault name: its curator, protocol or chain.

    Properties are drawn in the order curator, protocol, chain, each with its
    own icon, see :py:func:`add_property_rows`. They are made by
    :py:func:`eth_defi.vault_report.panels.make_vault_properties`, which leaves
    out a curator or chain that repeats the protocol, and their logos are then
    replaced with trimmed ones by :py:func:`trim_logos`. Used in the
    performance chart legends, the inflows and outflows chart and, rasterised,
    the hero image.
    """

    #: Label text, e.g. ``Steakhouse Financial``, ``Morpho`` or ``Base``
    text: str

    #: Logo data URI, see :py:mod:`eth_defi.vault_report.logos`, or ``None`` to draw the text only
    logo_uri: str | None = None

    #: Logo width divided by its height, after :py:func:`trim_logos` removes its margins
    logo_aspect: float = 1.0

    @property
    def icon_size(self) -> tuple[float, float]:
        """Drawn icon width and height in pixels.

        Icons are :py:data:`PROPERTY_ICON_SIZE` tall; wide logos are
        scaled down to at most :py:data:`PROPERTY_MAX_ICON_ASPECT` times that width.
        Sizing the box to the trimmed logo's own shape, rather than drawing
        every logo in a square, puts every icon the same distance from its
        text. Wordmark-like logos are capped, so they do not dominate the row.
        """
        # Guard against a degenerate, hair-thin logo whose height would explode
        aspect = max(self.logo_aspect, 0.1)
        width = min(PROPERTY_ICON_SIZE * aspect, PROPERTY_ICON_SIZE * PROPERTY_MAX_ICON_ASPECT)
        return width, width / aspect


@dataclass(slots=True, frozen=True)
class LegendEntry:
    """One entry of a custom chart legend, see :py:func:`add_logo_legend`.

    The order of the content follows the report's legend rule: the vault name
    in bold, then its return, then the curator, protocol and chain with icons.
    """

    #: Label text as plain text; it is escaped and drawn in bold
    label: str

    #: Series colour of the swatch, any CSS colour Plotly accepts
    colour: str

    #: Protocol, chain or benchmark logo data URI drawn next to the swatch, or ``None``
    logo_uri: str | None = None

    #: Plotly line dash style of the swatch, so dashed benchmark lines are recognisable
    dash: str = "solid"

    #: Muted line under the label, e.g. the final return. Plotly HTML that is drawn as is, so a
    #: number can be highlighted with :py:func:`highlight_number`; escape any external text in it
    detail: str | None = None

    #: Curator, protocol and chain drawn with their icons under the label
    properties: tuple[VaultProperty, ...] = ()

    #: Draw the entry on one row: its logo, label and detail, e.g. for benchmarks, see :py:func:`add_logo_legend`
    inline: bool = False


def to_rgba(colour: str, alpha: float) -> str:
    """Convert ``#rrggbb`` to a CSS ``rgba()`` colour.

    Plotly takes ``rgba()`` strings for translucent lines, fills and markers,
    such as the glow under a line, the stacked TVL areas and the bubbles of the
    risk and return chart, while the themes define opaque hex colours.

    :param colour:
        Hex colour.

    :param alpha:
        Opacity, 0-1.

    :return:
        ``rgba(r,g,b,a)`` string.
    """
    colour = colour.lstrip("#")
    red, green, blue = (int(colour[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({red},{green},{blue},{alpha})"


def plain_text(text: str) -> str:
    """Escape external text, such as vault names, for Plotly text.

    Plotly reads ``<b>``, ``<br>`` and other tags in text as markup, and
    decodes HTML entities, so an escaped name is shown exactly as written.

    :param text:
        Text from the vault data, e.g. a vault name set by its deployer.

    :return:
        Text with ``&``, ``<`` and ``>`` escaped.
    """
    return html.escape(text, quote=False)


def shorten_text(text: str, max_length: int) -> str:
    """Shorten a one-line label with an ellipsis, for labels that must not wrap.

    Used for the vault names in the right-hand column of the per-chain chart,
    where each row has room for exactly two one-line names. Prefer
    :py:func:`wrap_label` elsewhere, because the report shows names in full.

    :param text:
        Label.

    :param max_length:
        Maximum length including the ellipsis.

    :return:
        Label of at most ``max_length`` characters.
    """
    return text if len(text) <= max_length else text[: max_length - 1].rstrip() + "…"


def wrap_label(text: str, width: int) -> str:
    """Word-wrap a chart label to Plotly ``<br>`` lines without truncating it.

    Plotly annotations do not wrap text by themselves. Used for the chain and
    protocol names in the left margin of the dot plots. Each line is escaped,
    see :py:func:`plain_text`.

    :param text:
        Label.

    :param width:
        Maximum characters per line.

    :return:
        Label with ``<br>`` line breaks.
    """
    return "<br>".join(plain_text(line) for line in textwrap.wrap(text, width=width)) or plain_text(text)


def highlight_number(text: str, theme: ChartTheme, value: float | None = None) -> str:
    """Wrap a number in a legend label in bold and an accent colour, so it stands out from the text.

    Chrome draws the ``<b>`` text in the bundled semibold weight. Used for the
    returns, Sharpe ratios and TVL amounts in legends and label columns.

    :param text:
        Formatted number, e.g. ``+22.6%`` or ``$5.5B``.

    :param theme:
        Chart theme.

    :param value:
        Signed value for returns: negative values are red, others green. ``None`` for amounts, which are green.

    :return:
        Plotly HTML.
    """
    colour = theme.negative if value is not None and value < 0 else theme.positive
    return f"<span style='color:{colour}'><b>{text}</b></span>"


def _measure_text(text: str, size: int = PROPERTY_FONT_SIZE, bold: bool = False) -> float:
    """Measure text width in pixels with the bundled chart font.

    Plotly reports no text extents before rendering, yet the custom legends
    must know how wide their labels are to size the right margin and to flow
    the property rows. Pillow measures with the same Inter files that Chrome
    draws with, so the measured widths match the rendered text closely.

    :param text:
        Plain text, without Plotly HTML tags: callers strip tags before measuring.

    :param size:
        Font size in pixels.

    :param bold:
        Measure the semibold weight, which Chrome uses for ``<b>`` text.

    :return:
        Width in pixels.
    """
    return ImageFont.truetype(str(FONT_SEMIBOLD if bold else FONT_REGULAR), size).getlength(text)


def layout_properties(properties: tuple[VaultProperty, ...], width: float) -> list[list[tuple[VaultProperty, float]]]:
    """Flow vault properties into rows that fit a width.

    A greedy line break: each property, icon plus text, goes on the current
    row if it fits, otherwise it starts a new row. A row always takes its
    first property, even if it is wider than ``width``. Callers use the row
    count to size the label block before drawing it, and
    :py:func:`add_property_rows` draws the same rows.

    :param properties:
        Properties in drawing order.

    :param width:
        Available width in pixels.

    :return:
        Rows of ``(property, x offset in pixels)``.
    """
    rows: list[list[tuple[VaultProperty, float]]] = []
    cursor = 0.0
    for prop in properties:
        item_width = (prop.icon_size[0] + PROPERTY_ICON_GAP if prop.logo_uri else 0) + _measure_text(prop.text)
        if not rows or (cursor > 0 and cursor + item_width > width):
            rows.append([])
            cursor = 0.0
        rows[-1].append((prop, cursor))
        cursor += item_width + PROPERTY_GAP
    return rows


def add_property_rows(
    fig: Figure,
    properties: tuple[VaultProperty, ...],
    theme: ChartTheme,
    x: float,
    y: float,
    yref: str,
    width: float,
    x_pixels: float,
    y_pixels: float,
) -> int:
    """Draw a vault's curator, protocol and chain under its name, each with its icon.

    Each property is a layout image and an annotation, placed from the pixel
    offsets of :py:func:`layout_properties`. The layout is in pixels but
    Plotly places elements in axis or paper units, so the caller passes the
    pixels per unit of each axis. Used in two coordinate systems: the legends
    of :py:func:`add_logo_legend` use paper y, where one unit is the plot
    height, and the inflows and outflows chart uses data y, where one unit is
    one bar row, see :py:func:`create_tvl_change_figure`.

    :param fig:
        Figure to modify.

    :param properties:
        Properties in drawing order.

    :param theme:
        Chart theme.

    :param x:
        Paper x coordinate of the row start.

    :param y:
        Centre of the first row, in ``yref`` units. Further rows go down by
        :py:data:`PROPERTY_ROW_HEIGHT` each.

    :param yref:
        ``paper`` or ``y``.

    :param width:
        Available width in pixels; properties flow to more rows when needed.

    :param x_pixels:
        Pixels per paper x unit, the plot width.

    :param y_pixels:
        Pixels per ``yref`` unit.

    :return:
        Number of rows drawn.
    """
    rows = layout_properties(properties, width)
    for i, row in enumerate(rows):
        centre = y - i * PROPERTY_ROW_HEIGHT / y_pixels
        for prop, offset in row:
            item_x = x + offset / x_pixels
            if prop.logo_uri:
                icon_width, icon_height = prop.icon_size
                fig.add_layout_image(source=prop.logo_uri, xref="paper", yref=yref, x=item_x, y=centre, sizex=icon_width / x_pixels, sizey=icon_height / y_pixels, xanchor="left", yanchor="middle")
                item_x += (icon_width + PROPERTY_ICON_GAP) / x_pixels
            fig.add_annotation(text=plain_text(prop.text), xref="paper", yref=yref, x=item_x, y=centre, xanchor="left", yanchor="middle", showarrow=False, font={"size": PROPERTY_FONT_SIZE, "color": theme.muted_text})
    return len(rows)


def add_logo_legend(fig: Figure, entries: list[LegendEntry], theme: ChartTheme, top: float = 1.0, row_height: float = 0.088, split: bool = False) -> None:
    """Draw a legend with logos in the right margin.

    Plotly legends cannot show images, so the legend is drawn with shapes,
    layout images and annotations. Set the figure size and margins before
    calling this: the right margin, e.g. :py:data:`LEGEND_MARGIN`, is the
    room the legend may use, and the plot height is the height it is spread
    over. Used by the performance charts and the stacked TVL charts.

    Labels are drawn in bold and word-wrapped to full length. An entry's
    detail line, e.g. its return, follows the label, and its curator, protocol
    and chain come last with their icons, see :py:func:`add_property_rows`. Entries are spaced
    at least ``row_height`` apart, and further when they need more room; the
    figure grows taller rather than letting entries overlap. Inline entries,
    the benchmarks, take one row: logo, name and value.

    The layout is computed in pixels in three steps, because Plotly positions
    the elements in paper coordinates of a plot area whose size depends on
    the legend:

    1. Measure: wrap every label, measure its lines, detail and property rows
       with the bundled font, and collect each entry's height and the widest
       line.
    2. Fit: shrink the right margin to the widest line, so the plot widens
       into the unused margin and the cropped chart content spans the panel
       width like every other chart; then spread the entries over the plot
       height, growing the figure when they do not fit.
    3. Draw: convert the pixel positions to paper coordinates, where x = 1 is
       the right edge of the plot area and the legend lies beyond it.

    Columns, in pixels from the plot's right edge: the swatch line from 26 to
    64, an optional 30 px logo at 76, and the text at 112, or at 76 when no
    multi-row entry has a logo.

    :param fig:
        Figure to modify.

    :param entries:
        Legend entries from top to bottom.

    :param theme:
        Chart theme.

    :param top:
        Paper y coordinate of the first entry's first line. All callers use the default, the top of the plot.

    :param row_height:
        Minimum paper height of one entry. A legend taller than the plot makes the figure taller.

    :param split:
        Lay each entry out in two columns under its label: the detail on the
        left, and the curator, protocol and chain stacked one per row on the
        right. Entries become shorter when they have several properties.
    """
    fig.update_layout(showlegend=False)
    # Lay the legend out in pixels right of the plot: swatch, optional logo, then the text.
    # Labels are 17 px on a 22 px line pitch, and entries are at least 18 px apart.
    line_pixels, gap_pixels = 22, 18
    swatch_pixels = (26, 64)
    logo_pixels = 76
    # One-row entries draw their logo in the text column, so only the others need a logo column
    text_pixels = 112 if any(entry.logo_uri for entry in entries if not entry.inline) else 76
    inline_icon = PROPERTY_ICON_SIZE + 1
    # Property rows flow within the margin as it is before shrinking; the shrunk margin is then at least
    # as wide as the widest measured row, so no row overflows the figure
    text_width = fig.layout.margin.r - text_pixels - 20
    layouts = []
    widest = 0.0
    # In the split layout the properties column starts after the widest detail, so the columns line up across entries
    split_entries = [entry for entry in entries if split and not entry.inline]
    detail_column = max((_measure_text(re.sub("<[^>]+>", "", entry.detail), 17) for entry in split_entries if entry.detail), default=0.0) + 24
    # Stacked properties share one icon slot, as wide as the widest icon, so their texts line up
    icon_slot = max((prop.icon_size[0] for entry in split_entries for prop in entry.properties if prop.logo_uri), default=0.0)
    # Pass 1: measure. layouts holds (entry, label lines, pitch in pixels), widest the widest line in pixels
    for entry in entries:
        lines = textwrap.wrap(entry.label, width=LEGEND_LABEL_CHARACTERS if entry.detail or entry.properties else 24) or [entry.label]
        if entry.inline:
            detail_width = _measure_text(re.sub("<[^>]+>", "", entry.detail), 17) if entry.detail else 0.0
            widest = max(widest, inline_icon + PROPERTY_ICON_GAP + _measure_text(entry.label, 17, bold=True) + 12 + detail_width)
            layouts.append((entry, [entry.label], line_pixels + gap_pixels))
            continue
        widths = [_measure_text(line, 17, bold=True) for line in lines]
        if split:
            # Under the label, the detail and the stacked properties sit side by side, so the taller column counts
            height = len(lines) * line_pixels + max(line_pixels if entry.detail else 0, len(entry.properties) * PROPERTY_ROW_HEIGHT)
            widths += [detail_column + icon_slot + PROPERTY_ICON_GAP + _measure_text(prop.text) for prop in entry.properties]
        else:
            property_rows = layout_properties(entry.properties, text_width) if entry.properties else []
            height = len(lines) * line_pixels + len(property_rows) * PROPERTY_ROW_HEIGHT + (line_pixels if entry.detail else 0)
            # A row's width is its last property's offset plus that property's own width
            widths += [offset + (prop.icon_size[0] + PROPERTY_ICON_GAP if prop.logo_uri else 0) + _measure_text(prop.text) for row in property_rows for prop, offset in row[-1:]]
        widths += [_measure_text(re.sub("<[^>]+>", "", entry.detail), 17)] if entry.detail else []
        widest = max(widest, *widths)
        layouts.append((entry, lines, height + gap_pixels))

    # Pass 2: fit. Shrink the right margin to the legend's measured width, so the plot fills the rest and
    # every chart's content spans the same width in the panel
    fig.update_layout(margin={"r": min(fig.layout.margin.r, round(text_pixels + widest + 12))})
    plot_width = fig.layout.width - fig.layout.margin.l - fig.layout.margin.r
    plot_height = fig.layout.height - fig.layout.margin.t - fig.layout.margin.b
    if split:
        # Spread the spare height evenly between entries, so short and tall entries have equal gaps
        # and the last entry ends at the bottom of the plot
        spare = max(0.0, top * plot_height - sum(pitch for _, _, pitch in layouts) + gap_pixels)
        extra = spare / max(len(layouts) - 1, 1)
        layouts = [(entry, lines, pitch + (extra if i < len(layouts) - 1 else 0)) for i, (entry, lines, pitch) in enumerate(layouts)]
    else:
        # A minimum pitch keeps short legends evenly spread instead of bunched at the top
        layouts = [(entry, lines, max(row_height * plot_height, pitch)) for entry, lines, pitch in layouts]
    # Grow the figure, and with it the plot, when the entries do not fit; with the default top=1 this
    # happens when the summed pitches exceed the plot height
    needed = sum(pitch for _, _, pitch in layouts) - (1 - top) * plot_height
    if needed > plot_height:
        fig.update_layout(height=fig.layout.height + needed - plot_height)
        plot_height = needed

    def paper_x(pixels: float) -> float:
        # Pixels right of the plot area -> paper x, where 1 is the plot's right edge
        return 1 + pixels / plot_width

    # Pass 3: draw. y is the paper y of the current entry's top, moving down by each entry's pitch
    text_x = paper_x(text_pixels)
    # Entries hang from the top of their first line, so wrapped labels grow downwards
    y = top + line_pixels / 2 / plot_height
    for entry, lines, pitch in layouts:
        # The swatch and the logo sit next to the first line
        first_line = y - line_pixels / 2 / plot_height
        fig.add_shape(type="line", xref="paper", yref="paper", x0=paper_x(swatch_pixels[0]), x1=paper_x(swatch_pixels[1]), y0=first_line, y1=first_line, line={"color": entry.colour, "width": 6, "dash": entry.dash})
        if entry.inline:
            # [logo] [label] [detail] on the swatch's row
            label_x = text_x
            if entry.logo_uri:
                fig.add_layout_image(source=entry.logo_uri, xref="paper", yref="paper", x=text_x, y=first_line, sizex=inline_icon / plot_width, sizey=inline_icon / plot_height, xanchor="left", yanchor="middle")
                label_x += (inline_icon + PROPERTY_ICON_GAP) / plot_width
            fig.add_annotation(text=f"<b>{plain_text(entry.label)}</b>", xref="paper", yref="paper", x=label_x, y=first_line, xanchor="left", yanchor="middle", showarrow=False, font={"size": 17, "color": theme.text})
            if entry.detail:
                detail_x = label_x + (_measure_text(entry.label, 17, bold=True) + 12) / plot_width
                fig.add_annotation(text=entry.detail, xref="paper", yref="paper", x=detail_x, y=first_line, xanchor="left", yanchor="middle", showarrow=False, font={"size": 17, "color": theme.muted_text})
            y -= pitch / plot_height
            continue
        if entry.logo_uri:
            fig.add_layout_image(source=entry.logo_uri, xref="paper", yref="paper", x=paper_x(logo_pixels), y=first_line, sizex=30 / plot_width, sizey=30 / plot_height, xanchor="left", yanchor="middle")
        label = "<br>".join(f"<b>{plain_text(line)}</b>" for line in lines)
        fig.add_annotation(text=label, xref="paper", yref="paper", x=text_x, y=y, xanchor="left", yanchor="top", align="left", showarrow=False, font={"size": 17, "color": theme.text})
        cursor = y - len(lines) * line_pixels / plot_height
        if entry.detail:
            fig.add_annotation(text=entry.detail, xref="paper", yref="paper", x=text_x, y=cursor, xanchor="left", yanchor="top", align="left", showarrow=False, font={"size": 17, "color": theme.muted_text})
            if not split:
                cursor -= line_pixels / plot_height
        if entry.properties and split:
            # Properties stack one per row right of the detail column, icons centred in a shared slot
            properties_x = text_x + detail_column / plot_width
            for i, prop in enumerate(entry.properties):
                centre = cursor - (i + 0.5) * PROPERTY_ROW_HEIGHT / plot_height
                if prop.logo_uri:
                    icon_width, icon_height = prop.icon_size
                    fig.add_layout_image(source=prop.logo_uri, xref="paper", yref="paper", x=properties_x + (icon_slot - icon_width) / 2 / plot_width, y=centre, sizex=icon_width / plot_width, sizey=icon_height / plot_height, xanchor="left", yanchor="middle")
                fig.add_annotation(text=plain_text(prop.text), xref="paper", yref="paper", x=properties_x + (icon_slot + PROPERTY_ICON_GAP) / plot_width, y=centre, xanchor="left", yanchor="middle", showarrow=False, font={"size": PROPERTY_FONT_SIZE, "color": theme.muted_text})
        elif entry.properties:
            add_property_rows(fig, entry.properties, theme, text_x, cursor - PROPERTY_ROW_HEIGHT / plot_height / 2, "paper", text_width, plot_width, plot_height)
        y -= pitch / plot_height


def add_glow_line(fig: Figure, x: pd.Index, y: np.ndarray, colour: str, name: str) -> None:
    """Draw a line with a soft glow underneath, like the website's hero charts.

    Use only for charts with one to three lines; glow adds clutter to busy charts.
    The glow is a second, 14 px wide trace at 18% opacity under the 4 px line,
    which reads as a halo without Plotly support for blur. Used for the total
    line over the stacked TVL charts, see :py:func:`create_protocol_tvl_figure`.

    :param fig:
        Figure to modify.

    :param x:
        X values.

    :param y:
        Y values.

    :param colour:
        Line colour.

    :param name:
        Series name.
    """
    fig.add_trace(go.Scatter(x=x, y=y, mode="lines", line={"color": to_rgba(colour, 0.18), "width": 14}, hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=x, y=y, mode="lines", line={"color": colour, "width": 4}, name=name))


@dataclass(slots=True, frozen=True)
class PerformanceSeries:
    """One vault in a performance comparison chart.

    Built by :py:func:`eth_defi.vault_report.panels.render_report_charts`
    from the vaults chosen for a best-performing section or for the new vaults
    chart.
    """

    #: Vault id, a column of the daily prices
    vault_id: str

    #: Vault name, or its address when it has none
    name: str

    #: Curator, protocol and chain shown under the name in the legend, with trimmed logos
    properties: tuple[VaultProperty, ...]

    #: Benchmark names the vault is compared with, see :py:func:`eth_defi.vault_report.benchmarks.select_benchmarks`
    benchmarks: tuple[str, ...]

    #: Rank shown in the legend and the line end badge. Defaults to the position in the chart.
    rank: int | None = None

    #: Annual edition's ranking CAGR, as a fraction. The curve shows cumulative growth.
    ranking_cagr: Percent | None = None


#: Benchmark line dash styles. Benchmarks share one neutral colour, so they do not compete with the vault colours,
#: and the dash tells them apart. The order is also the order of the benchmark rows in the legend.
BENCHMARK_DASHES = {TREASURY_BILL: "dash", BTC: "dot", ETH: "dashdot"}

#: Equity index value at the window start. Lines are plotted as an index, so a log axis works, and labelled in equity %.
#: The index is the value of 100 invested at the window start, so +100% is 200 and -50% is 50, and a log axis
#: shows equal ratios, such as doubling and halving, as equal distances; percentages around 0 have no logarithm.
EQUITY_CURVE_BASE = 100

#: Candidate y axis ticks of a log-scale equity chart, as equity index values; the ticks inside the axis range
#: are used and labelled as returns, e.g. 80 as -20% and 500 as +400%. Plotly's own log ticks would label
#: the index values, or leave the 2 and 5 minor ticks unlabelled.
LOG_SCALE_TICKS = (10, 20, 50, 80, 100, 120, 150, 200, 300, 400, 500, 1_000, 2_000, 5_000, 10_000, 20_000, 50_000)

#: Candidate tick steps of a linear equity or Sharpe chart, in percentage points or Sharpe units; the smallest
#: step giving at most seven intervals is used
LINEAR_TICK_STEPS = (0.2, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500)


def calculate_period_performance(series: pd.Series, start_at: pd.Timestamp) -> pd.Series:
    """Calculate cumulative performance since a start date.

    A vault that launched after ``start_at`` starts from its first data point,
    so every equity curve starts at 0% wherever it starts in time.

    :param series:
        Daily share prices from :py:func:`eth_defi.vault_report.data.calculate_daily_share_prices`,
        or benchmark values reindexed to the same days.

    :param start_at:
        Start of the period.

    :return:
        Cumulative return in percent, starting at 0.
    """
    values = series.loc[series.index >= start_at].dropna()
    if values.empty:
        return values
    return (values / values.iloc[0] - 1) * 100


def calculate_rolling_sharpe(prices: pd.Series, window: datetime.timedelta = datetime.timedelta(days=90), min_periods: int = 30) -> pd.Series:
    """Calculate a rolling annualised Sharpe ratio from daily prices.

    Uses the same method as the exported three-month Sharpe ratio, see
    :py:func:`eth_defi.research.vault_metrics.calculate_sharpe_ratio_from_returns`:
    daily percentage returns, mean over standard deviation, annualised with
    365 days and a zero risk-free rate. The input must be forward filled, not
    interpolated, like the exporter's daily prices, so the values match the
    tables' "3M Sharpe" column.

    :param prices:
        Forward-filled daily share prices or benchmark values.

    :param window:
        Rolling window.

    :param min_periods:
        Minimum number of daily returns before a value is drawn.

    :return:
        Rolling Sharpe ratio, without undefined values.
    """
    returns = prices.dropna().pct_change()
    rolling = returns.rolling(window.days, min_periods=min_periods)
    sharpe = rolling.mean() / rolling.std() * np.sqrt(365)
    return sharpe.replace([np.inf, -np.inf], np.nan).dropna()


def create_performance_figure(
    series: list[PerformanceSeries],
    daily_prices: pd.DataFrame,
    benchmark_indices: dict[str, pd.Series],
    theme: ChartTheme,
    window: datetime.timedelta = datetime.timedelta(days=90),
    log_threshold: float = 100.0,
    outlier_ratio: float = 3.0,
    benchmark_logos: dict[str, str | None] | None = None,
    measure: Literal["equity", "sharpe"] = "equity",
    sharpe_window: datetime.timedelta = datetime.timedelta(days=90),
    split_legend: bool = False,
    *,
    sharpe_min_periods: int = 30,
    show_negative_sharpe: bool = False,
    annualise_returns: bool = True,
    data_end_at: pd.Timestamp | None = None,
) -> Figure:
    """Draw the equity curves of vaults and their benchmarks in one chart.

    Each line shows the equity change in percent since the start of the window.
    All vaults share the time axis and the equity axis, so their equity curves
    can be compared directly. Vault colours
    follow the ranking order, and the legend numbers are the ranks. The
    legend and line end labels show annualised returns over each line's span, as
    bare percentages; the chart subtitle says they are annualised. A vault
    younger than the window starts from 0% at its first data point.

    Benchmarks used by at least half of the vaults, see
    :py:func:`eth_defi.vault_report.benchmarks.select_benchmarks`, are drawn
    once in a neutral colour and rebased to the window start. A single volatile
    vault among calm ones therefore does not pull BTC and ETH into a T-bill chart.

    A vault whose peak return exceeds ``outlier_ratio`` times the median vault
    peak, the benchmark peaks and 10% is drawn off scale: the axis fits the other lines, and
    the outlier leaves the top edge with a marker, repeated as ▲ in the legend.
    Otherwise one anomalous vault would flatten all others.

    When the remaining lines return more than ``log_threshold`` percent, the y
    axis switches to a log scale.

    Use cases: :py:func:`eth_defi.vault_report.panels.render_report_charts`
    draws one chart per best-performing section of the post, over the 90-day
    performance window, and the new vaults chart, whose window is the new
    vault age limit. The perp DEX Sharpe ratio section uses ``measure="sharpe"``
    with the split legend.

    Layout, in design pixels: the figure is :py:data:`LEGEND_CHART_WIDTH`
    wide, with the y axis title and ticks in a 110 px left margin and the
    logo legend in the right margin, see :py:func:`add_logo_legend`. The x
    axis runs 16% of the window past the data date, so the direct labels at
    the line ends fit inside the plot. Each vault line ends in a dot and a
    rank badge in its colour, matching the legend numbers; each benchmark line
    ends in its logo and value. The labels are pushed apart vertically so they
    never overlap, keeping their order.
    :param series:
        Vaults in table order, at most as many as the theme has series colours.

    :param daily_prices:
        Output of :py:func:`eth_defi.vault_report.data.calculate_daily_share_prices`:
        a daily ``DatetimeIndex`` and one share price column per vault id. Its
        last day is the end of the chart.

    :param benchmark_indices:
        Output of :py:func:`eth_defi.vault_report.benchmarks.fetch_benchmark_indices`:
        benchmark name -> daily value series.

    :param theme:
        Chart theme.

    :param window:
        Performance period.

    :param log_threshold:
        Cumulative return in percent above which the y axis is logarithmic.

    :param outlier_ratio:
        Peak return multiple of the median vault peak above which a vault is drawn off scale.

    :param benchmark_logos:
        Benchmark name -> logo data URI, see :py:func:`eth_defi.vault_report.logos.load_benchmark_logo_uri`.
        Drawn in the legend and at the benchmark line ends.

    :param measure:
        ``equity`` draws equity curves. ``sharpe`` draws the rolling Sharpe ratio
        over ``sharpe_window`` instead, see :py:func:`calculate_rolling_sharpe`;
        ``daily_prices`` must then be forward filled and cover the window before
        the chart start. The legend shows the latest value, and the US Treasury
        bill, which has no volatility, is left out.

    :param sharpe_window:
        Rolling window of the Sharpe ratio.

    :param data_end_at:
        Report date for a common window. When omitted, use the last price day.

    :param annualise_returns:
        Annualise the equity returns in the legend. When false, label the
        cumulative return of the plotted series.

    :param sharpe_min_periods:
        Minimum daily returns required for each rolling Sharpe value.

    :param show_negative_sharpe:
        Extend the Sharpe chart axis below zero when the data includes losses
        on a risk-adjusted basis.

    :param split_legend:
        Use the two-column legend entries, see :py:func:`add_logo_legend`.

    :return:
        Plotly figure.
    """
    assert len(series) <= len(theme.series_colours), f"At most {len(theme.series_colours)} vaults fit one chart, got {len(series)}"
    end_at = data_end_at.normalize() if data_end_at is not None else daily_prices.index.max()
    start_at = end_at - pd.Timedelta(window)

    sharpe = measure == "sharpe"

    def measure_line(values: pd.Series) -> pd.Series:
        # Equity change in percent, or the rolling Sharpe ratio, within the chart window
        if sharpe:
            return calculate_rolling_sharpe(values, sharpe_window, min_periods=sharpe_min_periods).loc[start_at:end_at]
        return calculate_period_performance(values.loc[:end_at], start_at)

    # Vault id -> line values, in percent or Sharpe units, for the vaults with data in the window
    vaults = {}
    for item in series:
        if item.vault_id not in daily_prices.columns:
            logger.warning("No price data for vault %s, left out of the performance chart", item.vault_id)
            continue
        line = measure_line(daily_prices[item.vault_id])
        if len(line):
            vaults[item.vault_id] = line

    # A benchmark is drawn once if at least half of the vaults are compared with it, so a single volatile vault
    # among calm ones does not add BTC and ETH. The T-bill has no volatility, so it has no Sharpe ratio.
    # Equity benchmarks are aligned to the vaults' days; Sharpe ones keep their history before the window
    # for the rolling calculation.
    wanted = [name for name in BENCHMARK_DASHES if name in benchmark_indices and 2 * sum(name in item.benchmarks for item in series) >= len(series) and not (sharpe and name == TREASURY_BILL)]
    # The annual benchmark has the full calendar even if every vault began later.
    benchmark_days = pd.date_range(start_at, end_at) if data_end_at is not None else daily_prices.index
    benchmarks = {name: measure_line(benchmark_indices[name] if sharpe else benchmark_indices[name].reindex(benchmark_days, method="ffill")) for name in wanted}
    benchmarks = {name: line for name, line in benchmarks.items() if len(line)}

    # Off-scale outliers: the reference is the median vault peak, but at least 10% (Sharpe 3) and the highest
    # benchmark peak, so a calm chart does not flag a modestly better vault. A median of two vaults says
    # nothing, so outliers need at least three.
    peaks = pd.Series({vault_id: line.max() for vault_id, line in vaults.items()}, dtype=float)
    reference = max([peaks.median(), 3.0 if sharpe else 10.0, *(line.max() for line in benchmarks.values())])
    off_scale = set(peaks.index[peaks > outlier_ratio * reference]) if len(peaks) > 2 else set()
    # The axis fits the on-scale vaults and the benchmarks
    lines = [*(line for vault_id, line in vaults.items() if vault_id not in off_scale), *benchmarks.values()]
    low, high = (min(line.min() for line in lines), max(line.max() for line in lines)) if lines else (0.0, 0.0)
    # An off-scale line is drawn until it leaves the top, so the bottom of the axis must fit its dips before that
    for vault_id in off_scale:
        line = vaults[vault_id]
        low = min(low, line.loc[: line.index[line > high][0]].min())
    log_scale = not sharpe and high > log_threshold

    def to_axis(values: pd.Series | float) -> pd.Series | float:
        # Equity change in percent -> equity index, so a log axis works; Sharpe ratios as is
        return values if sharpe else EQUITY_CURVE_BASE * (1 + values / 100)

    def scale(values: pd.Series) -> np.ndarray:
        return to_axis(values).to_numpy()

    # The 0% equity line, or zero Sharpe, drawn as a reference line and always a tick
    baseline = 0.0 if sharpe else EQUITY_CURVE_BASE
    # Signed Sharpe charts include zero and retain the full range of the plotted lines.
    if sharpe:
        bottom = min(0.0, low) if show_negative_sharpe else 0.0
        top = max(0.0, high)
    else:
        bottom, top = to_axis(low), to_axis(high)
    # 6% headroom, plus a minimum, so near-flat lending curves get a usable range instead of a zero span
    padding = (top - bottom) * 0.06 + 0.2
    if log_scale:
        # Plotly takes log axis ranges as log10 values. The bottom padding is at most 10% of the lowest
        # value, and a wiped-out vault reaches 0, which has no logarithm: floor the axis at a 99% loss
        y_range = (np.log10(max(bottom - padding, bottom * 0.9, 1.0)), np.log10(top + padding))
    else:
        y_range = (bottom if sharpe and bottom == 0.0 else bottom - padding, top + padding)

    def position(value: float) -> float:
        # Paper y coordinate of a line end, for the end labels: the plot spans the whole y range, so paper y
        # is the value's linear position in the range, in log10 units on a log axis
        axis_value = np.log10(to_axis(value)) if log_scale else to_axis(value)
        return (axis_value - y_range[0]) / (y_range[1] - y_range[0])

    def describe(performance: pd.Series) -> str:
        # Latest Sharpe ratio, or the annualised return over the line's own span, capped like the tables
        if sharpe:
            return f"{performance.iloc[-1]:,.2f}"
        if not annualise_returns:
            return f"{performance.iloc[-1]:+,.1f}%"
        # Compound the line's cumulative return to a year, so vaults younger than the window compare fairly
        days = (performance.index[-1] - performance.index[0]) / pd.Timedelta(days=1)
        if days < 1:
            return "---"
        annualised = ((1 + performance.iloc[-1] / 100) ** (365 / days) - 1) * 100
        return CAPPED_RETURN_LABEL if annualised >= CAPPED_ANNUALISED_RETURN * 100 else f"{annualised:+,.1f}%"

    fig = go.Figure()
    entries = []
    labels = []
    for i, item in enumerate(series):
        performance = vaults.get(item.vault_id)
        if performance is None:
            continue
        # Colours follow the table order, the order checked for colour vision deficiency
        colour = theme.series_colours[i]
        rank = item.rank or i + 1
        if item.vault_id in off_scale:
            # Draw an off-scale line only until it leaves the top of the chart, where a marker continues it
            exit_at = performance.index[performance > high][0]
            performance = performance.loc[:exit_at]
        # A surface-coloured casing under each line keeps crossing lines apart
        fig.add_trace(go.Scatter(x=performance.index, y=scale(performance), mode="lines", line={"color": theme.surface, "width": 8}, showlegend=False, hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=performance.index, y=scale(performance), mode="lines", name=item.name, line={"color": colour, "width": 3.5}))
        note = " ▲" if item.vault_id in off_scale else ""
        value = vaults[item.vault_id].iloc[-1]
        detail = describe(vaults[item.vault_id])
        if not sharpe and item.ranking_cagr is not None:
            value = item.ranking_cagr
            detail = CAPPED_RETURN_LABEL if value >= CAPPED_ANNUALISED_RETURN else f"{value:+.1%}"
        entries.append(LegendEntry(f"{rank}. {item.name}", colour, detail=f"{highlight_number(detail, theme, value)}{note}", properties=item.properties))
        # The rank badge: the rank number in the surface colour on the series colour
        badge = {"font": {"size": 15, "color": theme.surface, "weight": 700}, "bgcolor": colour, "borderpad": 3}
        if item.vault_id in off_scale:
            # The badge sits at the top edge where the line leaves the chart
            fig.add_annotation(text=f"▲ {rank}", x=exit_at, y=1, xref="x", yref="paper", yanchor="top", showarrow=False, **badge)
        else:
            fig.add_trace(go.Scatter(x=performance.index[-1:], y=scale(performance)[-1:], mode="markers", marker={"size": 11, "color": colour, "line": {"color": theme.surface, "width": 2}}, showlegend=False, hoverinfo="skip"))
            labels.append((position(performance.iloc[-1]), f"{rank}", badge, None))

    for name, performance in benchmarks.items():
        fig.add_trace(go.Scatter(x=performance.index, y=scale(performance), mode="lines", name=name, line={"color": to_rgba(theme.muted_text, 0.75), "width": 2, "dash": BENCHMARK_DASHES[name]}, hoverinfo="skip"))
        logo = (benchmark_logos or {}).get(name)
        # Benchmarks are one row: logo, name and value
        entries.append(LegendEntry(name, to_rgba(theme.muted_text, 0.75), logo_uri=logo, dash=BENCHMARK_DASHES[name], detail=highlight_number(describe(performance), theme, performance.iloc[-1]), inline=True))
        # The line end shows the benchmark logo and value; the name is only needed without a logo
        text = describe(performance) if logo else f"{name.removeprefix('US 3M ')} {describe(performance)}"
        labels.append((position(performance.iloc[-1]), text, {"font": {"size": 15, "color": theme.muted_text}}, logo))

    # Direct labels right of the line ends, pushed apart so they do not overlap. labels holds
    # (paper y of the line end, text, annotation style, logo URI or None). min_gap, 0.042 of the plot height, is
    # about one badge height with a small gap. Labels are sorted top to bottom and clamped inside the plot.
    min_gap = 0.042
    ordered = sorted(labels, key=lambda label: -label[0])
    positions = [min(max(label[0], 0.02), 0.98) for label in ordered]
    # Push down from the top, then back up from the bottom, keeping the order: two passes of a 1D
    # collision resolution that moves each label as little as needed and keeps the stack inside the plot
    for i in range(1, len(positions)):
        positions[i] = min(positions[i], positions[i - 1] - min_gap)
    if positions:
        positions[-1] = max(positions[-1], 0.02)
    for i in range(len(positions) - 2, -1, -1):
        positions[i] = max(positions[i], positions[i + 1] + min_gap)
    # Labels start 1.5 days right of the data date; the x axis extends 16% of the window to make room for them
    label_at = end_at + pd.Timedelta(days=1.5)
    x_end = end_at + pd.Timedelta(window) * 0.16
    for y, (_, text, style, logo) in zip(positions, ordered, strict=True):
        if logo:
            # Layout images need paper x here, so the label date is converted to its fraction of the x range;
            # the text after the logo is shifted 30 px right of it
            fig.add_layout_image(source=logo, xref="paper", yref="paper", x=(label_at - start_at) / (x_end - start_at), y=y, sizex=0.032, sizey=0.032, xanchor="left", yanchor="middle")
        fig.add_annotation(text=text, x=label_at, xshift=30 if logo else 0, y=y, xref="x", yref="paper", xanchor="left", yanchor="middle", showarrow=False, **style)

    # 100 px taller than the default, for the legend of up to eight vaults with their properties
    apply_theme(fig, theme, LEGEND_CHART_WIDTH, IMAGE_HEIGHT + 100)
    fig.update_layout(margin={"l": 110, "r": LEGEND_MARGIN, "t": 30, "b": 70})
    # The range leaves room for the end labels; fortnightly ticks counted back from the data date, so the
    # last tick is the data date
    tick_spacing = pd.Timedelta(days=window.days // 6 if window.days > 90 else 14)
    ticks = pd.date_range(end=end_at, periods=7, freq=tick_spacing)
    fig.update_xaxes(range=[start_at, x_end], tickvals=ticks[ticks >= start_at], tickformat="%b %Y" if window.days > 90 else "%b %d", showgrid=False)
    return_axis = "Cumulative return" if data_end_at is not None else "Returns"
    if log_scale:
        ticks = [tick for tick in LOG_SCALE_TICKS if 10 ** y_range[0] <= tick <= 10 ** y_range[1]]
        fig.update_yaxes(type="log", title=f"{return_axis} (log scale)")
    else:
        # Ticks at multiples of the step from the baseline, so 0% or zero Sharpe is always a tick
        step = next((step for step in LINEAR_TICK_STEPS if (y_range[1] - y_range[0]) / step <= 7), LINEAR_TICK_STEPS[-1])
        ticks = list(np.arange(np.ceil((y_range[0] - baseline) / step) * step, y_range[1] - baseline, step) + baseline)
        fig.update_yaxes(title=f"Sharpe ratio, {sharpe_window.days}-day rolling" if sharpe else return_axis)
    # Equity index ticks are labelled as returns: index 120 is +20%, and the base is a plain 0%
    ticktext = [f"{tick:,.4g}" for tick in ticks] if sharpe else [f"{tick - EQUITY_CURVE_BASE:+,.4g}%" if round(tick, 6) != EQUITY_CURVE_BASE else "0%" for tick in ticks]
    fig.update_yaxes(range=list(y_range), tickvals=ticks, ticktext=ticktext)
    fig.update_yaxes(side="left", zeroline=False)
    fig.add_hline(y=baseline, line={"color": theme.axis, "width": 1.5}, layer="below")
    add_logo_legend(fig, entries, theme, row_height=min(0.1, 0.98 / max(len(entries), 1)), split=split_legend)
    return fig


def _format_usd_short(value: float) -> str:
    """Format a dollar amount compactly for chart labels.

    The same ``k``, ``M`` and ``B`` style as the report tables, which never
    show full digits.

    :param value:
        Amount in USD, may be negative.

    :return:
        E.g. ``$23.7B``, ``$540M`` or ``-$1.2M``.
    """
    sign = "-" if value < 0 else ""
    value = abs(value)
    if value >= 1e9:
        return f"{sign}${value / 1e9:.1f}B"
    if value >= 1e6:
        return f"{sign}${value / 1e6:.1f}M"
    return f"{sign}${value / 1e3:.0f}k"


def comparison_period_label(criteria: ReportCriteria) -> str:
    """Name the return and volatility lookback for chart axes.

    :param criteria: Report lookback and thresholds.
    :return: Hyphenated lookback in English.
    """
    return "1-year" if criteria.reporting_period == ReportingPeriod.yearly else "3-month"


def treasury_reference_label(criteria: ReportCriteria, reference: float) -> str:
    """Label the Treasury benchmark with the period of the return.

    :param criteria: Report lookback and thresholds.
    :param reference: Latest quoted yield or the one-year cumulative return.
    :return: Benchmark annotation.
    """
    if criteria.reporting_period == ReportingPeriod.yearly:
        return f"US 3M T-bills, 1Y return {reference:.1%}"
    return f"US 3M T-bill {reference:.1%}"


def create_average_yield_figure(
    yields: pd.DataFrame,
    vault_returns: pd.DataFrame,
    group_column: str,
    theme: ChartTheme,
    logos: dict[str, str | None] | None = None,
    benchmark_yield: float | None = None,
    max_return: float = 0.4,
    *,
    criteria: ReportCriteria | None = None,
) -> Figure:
    """Draw a dot plot of vault yields per chain or protocol against the Treasury bill.

    A yield is a position on a rate scale, not a quantity, so each group is a
    row of dots rather than a bar: small dots for individual vaults, showing the
    spread, and a large dot for the TVL-weighted average. The right-hand column
    gives the average and the group's TVL.

    Beating the risk-free rate is the point of a stablecoin vault, so an
    average dot is green when it is at or above the Treasury bill yield and
    grey below it, and the bill is drawn as an amber reference line. The
    vault dots are translucent grey, so dense clusters show as darker areas.

    The x axis fits the averages and most vault dots, so a few outlier vaults
    do not squeeze the scale. It reaches up to the 90th percentile vault, but
    at most twice the highest average, and always includes 1.25 times the
    highest average, 1.5 times the Treasury bill yield and 2%, never beyond
    ``max_return``. It reaches down to the 5th percentile vault, but no lower
    than -5%, and always includes 0% and the lowest average. Vault dots
    outside the axis are left out of the chart but still counted in the
    averages.

    Use cases: the *Yield by chain and protocol* section of the post, with
    the largest blockchains, the largest protocols and the highest-yielding
    protocols, see :py:func:`eth_defi.vault_report.panels.render_report_charts`.

    Layout, in design pixels: groups are rows, the highest average at the
    top, 58 px apart, and the figure grows beyond :py:data:`IMAGE_HEIGHT` for
    more rows. The 254 px left margin holds each group's logo and wrapped
    name; the 200 px right margin holds the value column. Both are placed in
    paper x, negative into the left margin and above 1 into the right one.

    :param yields:
        Output of :py:func:`eth_defi.vault_report.sections.calculate_chain_yields`,
        :py:func:`~eth_defi.vault_report.sections.calculate_protocol_yields`
        or :py:func:`~eth_defi.vault_report.sections.calculate_high_yield_protocols`:
        indexed by group name, with ``tvl`` in USD and ``avg_return`` as a
        fraction.

    :param vault_returns:
        Vaults counted in the averages, indexed by vault id, with the
        ``group_column`` and ``three_months_cagr_best`` columns, see
        :py:func:`eth_defi.vault_report.sections.select_average_yield_vaults`.

    :param group_column:
        ``chain`` or ``protocol``.

    :param theme:
        Chart theme.

    :param logos:
        Group name -> logo data URI.

    :param benchmark_yield:
        Latest US Treasury bill yield as a fraction.

    :param max_return:
        Upper limit of the x axis as an annualised return.

    :return:
        Plotly figure.
    """
    criteria = criteria or ReportCriteria()

    logos = logos or {}
    # Plotly's y axis grows upwards, so sorting ascending puts the highest average at the top.
    # Row positions are integer y data coordinates.
    df = yields.sort_values("avg_return")
    positions = {group: position for position, group in enumerate(df.index)}
    points = vault_returns.loc[vault_returns[group_column].isin(positions)].copy()
    points["x"] = points[criteria.chart_return] * 100
    points = points.loc[points["x"].notna()]

    # Fit the axis to the averages, the T-bill and most vaults, see the docstring; strip outlier dots beyond it
    averages = df["avg_return"] * 100
    # The axis reaches the 90th percentile vault, but at most twice the highest average, so the averages stay readable
    highest = float(averages.max())
    spread = min(float(np.percentile(points["x"], 90)) if len(points) else 0.0, highest * 2)
    upper = min(max(spread, highest * 1.25, (benchmark_yield or 0) * 100 * 1.5, 2.0), max_return * 100)
    lower = min(max(float(np.percentile(points["x"], 5)) if len(points) else 0.0, -5.0), float(averages.min()), 0.0)
    points = points.loc[(points["x"] >= lower) & (points["x"] <= upper)]
    span = upper - lower
    # Deterministic vertical jitter, up to ±0.22 rows, so dots of one group do not sit on top of each other.
    # A hash of the vault id rather than random numbers keeps the chart identical between runs.
    points["y"] = [positions[group] + ((zlib.crc32(vault_id.encode()) % 1000) / 1000 - 0.5) * 0.44 for vault_id, group in zip(points.index, points[group_column], strict=True)]

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=points["x"], y=points["y"], mode="markers", marker={"size": 7, "color": to_rgba(theme.muted_text, 0.35)}, hoverinfo="skip", showlegend=False))

    above = [benchmark_yield is None or value >= benchmark_yield for value in df["avg_return"]]
    fig.add_trace(
        go.Scatter(
            x=df["avg_return"] * 100,
            y=list(range(len(df))),
            mode="markers",
            marker={"size": 22, "color": [theme.positive if is_above else theme.muted_text for is_above in above], "line": {"color": theme.surface, "width": 3}},
            showlegend=False,
        )
    )

    height = max(IMAGE_HEIGHT, 140 + 58 * len(df))
    apply_theme(fig, theme, IMAGE_WIDTH, height)
    # Margins sized so the labels, the plot and the right column fill the panel width; the y range leaves
    # 0.7 rows of room below the first row and 0.3 above the last
    yield_label = "CAGR" if criteria.reporting_period == ReportingPeriod.yearly else f"{comparison_period_label(criteria)} yield, annualised"
    fig.update_layout(xaxis_title=yield_label, margin={"l": 254, "r": 200, "t": 50, "b": 90})
    fig.update_xaxes(showgrid=True, gridcolor=theme.grid, range=[lower - span * 0.04, upper + span * 0.04], ticksuffix="%", zeroline=True, zerolinecolor=theme.axis, zerolinewidth=1)
    fig.update_yaxes(showgrid=False, showticklabels=False, showline=False, zeroline=False, range=[-0.7, len(df) - 0.3])

    for position, (group, row) in enumerate(df.iterrows()):
        fig.add_shape(type="line", xref="paper", yref="y", x0=0, x1=1, y0=position, y1=position, line={"color": theme.grid, "width": 1}, layer="below")
        logo = logos.get(group)
        if logo:
            # Paper x in the left margin; the image keeps its aspect ratio within 3% of the plot width and 0.6 rows
            fig.add_layout_image(source=logo, xref="paper", yref="y", x=-0.235, y=position, sizex=0.03, sizey=0.6, xanchor="left", yanchor="middle")
        fig.add_annotation(text=wrap_label(group, 16), xref="paper", yref="y", x=-0.19, y=position, xanchor="left", align="left", showarrow=False, font={"size": 20, "color": theme.text})
        average_colour = theme.positive if benchmark_yield is None or row["avg_return"] >= benchmark_yield else theme.text
        fig.add_annotation(
            text=f"<span style='color:{average_colour}'><b>{row['avg_return']:.1%}</b></span><span style='color:{theme.muted_text}'> · {_format_usd_short(row['tvl'])}</span>",
            xref="paper",
            yref="y",
            x=1.02,
            y=position,
            xanchor="left",
            showarrow=False,
            font={"size": 18, "color": theme.text},
        )

    if benchmark_yield is not None:
        fig.add_vline(x=benchmark_yield * 100, line={"color": theme.benchmark, "width": 3, "dash": "dash"})
        fig.add_annotation(text=treasury_reference_label(criteria, benchmark_yield), x=benchmark_yield * 100, xref="x", y=1.0, yref="paper", yanchor="bottom", showarrow=False, font={"size": 18, "color": theme.benchmark})
    return fig


def create_protocol_yield_history_figure(
    yields: pd.DataFrame,
    theme: ChartTheme,
    logos: dict[str, str | None],
    criteria: ReportCriteria,
    start_at: pd.Timestamp,
    end_at: pd.Timestamp,
    treasury_yield: pd.Series,
) -> Figure:
    """Plot trailing TVL-weighted yields over the edition's chart window.

    :param yields: Annualised yield fractions by week end and protocol, in
        the report-date ranking order.
    :param theme: Report colours and fonts.
    :param logos: Protocol name to logo data URI.
    :param criteria: Report lookback and thresholds used for axis labels.
    :param start_at: First date displayed, naive UTC.
    :param end_at: Last date displayed, naive UTC.
    :param treasury_yield: Annualised Treasury bill returns as fractions, with
        the same week ends as the protocol chart. May be empty.
    :return: A comparison chart with a shared yield axis.
    """
    # Keep unusually high peaks from flattening other protocols' lines.
    # An arrow labels the actual peak when the line moves above the plot.
    peaks = yields.max().dropna()
    ceiling = float("inf")
    if len(peaks) >= 3:
        reference = max(float(peaks.median()), 0.10)
        ordinary_peaks = peaks.loc[peaks <= 3 * reference]
        if len(ordinary_peaks) < len(peaks):
            ceiling = 1.12 * max(float(ordinary_peaks.max()), reference)

    fig = go.Figure()
    entries = []
    for position, (protocol, series) in enumerate(yields.items()):
        observed = series.dropna()
        if observed.empty:
            continue
        colour = theme.series_colours[position % len(theme.series_colours)]
        dash = ("solid", "dash", "dot")[position // len(theme.series_colours) % 3]
        fig.add_trace(go.Scatter(x=series.index, y=series.where(series.le(ceiling)) * 100, mode="lines", name=protocol, line={"color": colour, "width": 4, "dash": dash}))
        latest = float(observed.iloc[-1])
        if latest <= ceiling:
            fig.add_trace(go.Scatter(x=observed.index[-1:], y=[latest * 100], mode="markers", marker={"size": 10, "color": colour}, showlegend=False))
        peak = float(observed.max())
        if peak > ceiling:
            fig.add_trace(
                go.Scatter(
                    x=[observed.idxmax()],
                    y=[ceiling * 100],
                    text=[f"{peak:.0%}"],
                    textposition="top center",
                    textfont={"size": 17, "color": colour},
                    mode="markers+text",
                    marker={"symbol": "triangle-up", "size": 14, "color": colour},
                    showlegend=False,
                )
            )
        detail = f"{latest:.2%} · {observed.index[-1]:%d %b}"
        entries.append(LegendEntry(f"{position + 1}. {protocol}", colour, logos.get(protocol), dash=dash, detail=detail))

    observed_bills = treasury_yield.dropna()
    if not observed_bills.empty:
        colour = theme.benchmark
        dash = BENCHMARK_DASHES[TREASURY_BILL]
        fig.add_trace(go.Scatter(x=treasury_yield.index, y=treasury_yield * 100, mode="lines", name=TREASURY_BILL, line={"color": colour, "width": 2, "dash": dash}))
        entries.append(LegendEntry(TREASURY_BILL, colour, dash=dash, detail=f"{observed_bills.iloc[-1]:.2%}", inline=True))

    apply_theme(fig, theme, LEGEND_CHART_WIDTH, IMAGE_HEIGHT)
    fig.update_layout(margin={"l": 110, "r": LEGEND_MARGIN, "t": 28, "b": 70})
    fig.update_xaxes(range=[start_at, end_at], tickformat="%b %Y" if criteria.reporting_period == ReportingPeriod.yearly else "%b %d")
    yield_label = "TVL-weighted CAGR" if criteria.reporting_period == ReportingPeriod.yearly else f"Trailing {comparison_period_label(criteria)} yield, annualised"
    fig.update_yaxes(title=yield_label, side="left", ticksuffix="%", showgrid=True)
    add_logo_legend(fig, entries, theme, row_height=min(0.09, 0.96 / max(len(entries), 1)))
    return fig


def create_chain_best_figure(
    chain_vaults: pd.DataFrame,
    theme: ChartTheme,
    logos: dict[str, str | None] | None = None,
    benchmark_yield: float | None = None,
    *,
    criteria: ReportCriteria | None = None,
) -> Figure:
    """Draw the best vaults on each chain as a dot plot on a log return scale.

    Each chain is a row, sorted by its best vault's return. The two best vaults
    are large green dots, the runners-up small grey dots, and the right-hand
    column names the two best vaults and their returns. The best vaults range from money
    market yields to capped trading returns, so the return axis is logarithmic.

    A log axis cannot show zero or negative returns, so returns below 0.1%
    are drawn at that floor, on the left edge. The axis reaches 1.6 times the
    best return, at least 20%, with decade ticks labelled in percent.

    Used for the *Vaults on each chain* subsection, which names the two best
    vaults on each chain. The 200 px left margin holds the chain logos and
    names, and the 390 px right margin the two vault names per row, each
    shortened to one line so a row's two lines fit its 64 px height.

    :param chain_vaults:
        Output of :py:func:`eth_defi.vault_report.sections.select_chain_chart_vaults`,
        with ``chain``, ``name`` and ``three_months_cagr_best`` columns, best first within each chain.

    :param theme:
        Chart theme.

    :param logos:
        Chain name -> logo data URI.

    :param benchmark_yield:
        Latest US Treasury bill yield as a fraction, drawn as a reference line.

    :return:
        Plotly figure.
    """
    criteria = criteria or ReportCriteria()

    logos = logos or {}
    # Input is ranked within each chain: the first row is the leader, the second the runner-up shown by name,
    # the rest are grey dots. Ascending sort puts the chain with the best vault at the top.
    best = chain_vaults.groupby("chain", sort=False).head(1).sort_values(criteria.chart_return)
    second = chain_vaults.groupby("chain", sort=False).nth(1)
    positions = {chain: position for position, chain in enumerate(best["chain"])}
    floor = 0.1
    points = chain_vaults.assign(x=(chain_vaults[criteria.chart_return] * 100).clip(lower=floor), y=chain_vaults["chain"].map(positions))
    runners_up = points.loc[~points.index.isin(best.index) & ~points.index.isin(second.index)]
    leaders = points.loc[best.index]
    seconds = points.loc[second.index]

    fig = go.Figure()
    for position in positions.values():
        fig.add_shape(type="line", xref="paper", yref="y", x0=0, x1=1, y0=position, y1=position, line={"color": theme.grid, "width": 1}, layer="below")
    # Drawn from the least to the most important, so the leaders' dots are on top
    fig.add_trace(go.Scatter(x=runners_up["x"], y=runners_up["y"], mode="markers", marker={"size": 11, "color": to_rgba(theme.muted_text, 0.5), "line": {"color": theme.surface, "width": 2}}, hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=seconds["x"], y=seconds["y"], mode="markers", marker={"size": 16, "color": to_rgba(theme.positive, 0.55), "line": {"color": theme.surface, "width": 3}}, hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=leaders["x"], y=leaders["y"], mode="markers", marker={"size": 20, "color": theme.positive, "line": {"color": theme.surface, "width": 3}}, hoverinfo="skip", showlegend=False))

    # Two named vaults per row need more height than one
    height = max(IMAGE_HEIGHT, 140 + 64 * len(positions))
    apply_theme(fig, theme, IMAGE_WIDTH, height)
    return_label = "CAGR" if criteria.reporting_period == ReportingPeriod.yearly else f"{comparison_period_label(criteria)} return, annualised"
    fig.update_layout(xaxis_title=f"{return_label} (log scale)", margin={"l": 200, "r": 390, "t": 50, "b": 90})
    top = max(float(points["x"].max()) * 1.6, 20.0)
    x_ticks = [tick for tick in (0.1, 1, 10, 100, 1_000, 10_000) if floor <= tick <= top]
    fig.update_xaxes(type="log", range=[np.log10(floor) - 0.1, np.log10(top)], tickvals=x_ticks, ticktext=[f"{tick:,g}%" for tick in x_ticks], showgrid=True, gridcolor=theme.grid)
    fig.update_yaxes(showgrid=False, showticklabels=False, showline=False, zeroline=False, range=[-0.7, len(positions) - 0.3])

    for chain, position in positions.items():
        logo = logos.get(chain)
        if logo:
            fig.add_layout_image(source=logo, xref="paper", yref="y", x=-0.22, y=position, sizex=0.03, sizey=0.6, xanchor="left", yanchor="middle")
        fig.add_annotation(text=wrap_label(chain, 14), xref="paper", yref="y", x=-0.175, y=position, xanchor="left", align="left", showarrow=False, font={"size": 19, "color": theme.text})
        # The two best vaults, the best first
        lines = []
        for vault in (*leaders.loc[leaders["chain"] == chain].itertuples(), *seconds.loc[seconds["chain"] == chain].itertuples()):
            value = getattr(vault, criteria.chart_return)
            text = format_return(value, None)
            lines.append(f"{highlight_number(text, theme, value)}  {plain_text(shorten_text(vault.name or vault.address, 28))}")
        fig.add_annotation(
            text="<br>".join(lines),
            align="left",
            xref="paper",
            yref="y",
            x=1.02,
            y=position,
            xanchor="left",
            showarrow=False,
            font={"size": 17, "color": theme.text},
        )

    if benchmark_yield is not None:
        # On a log axis, add_vline takes the data value but an annotation takes its log10
        fig.add_vline(x=benchmark_yield * 100, line={"color": theme.benchmark, "width": 3, "dash": "dash"})
        fig.add_annotation(text=treasury_reference_label(criteria, benchmark_yield), x=np.log10(benchmark_yield * 100), xref="x", y=1.0, yref="paper", yanchor="bottom", showarrow=False, font={"size": 18, "color": theme.benchmark})
    return fig


#: A TVL change this many times larger than the next largest one is drawn off scale, see :py:func:`create_tvl_change_figure`.
#: For example, one fund share class minting billions would otherwise flatten every other bar.
TVL_CHANGE_OUTLIER_RATIO = 3


def create_tvl_change_figure(changes: pd.DataFrame, theme: ChartTheme, properties: dict[str, tuple[VaultProperty, ...]] | None = None, logos: dict[str, str | None] | None = None, *, criteria: ReportCriteria | None = None) -> Figure:
    """Draw the largest TVL increases and decreases as diverging bars.

    Dollar amounts are quantities, so bars are the right form here: increases
    extend right in green, decreases left in red, with the amount labelled.

    TVL changes include returns as well as deposits and redemptions, because
    the export's net flow estimates cover too few vaults, see
    ``README-blog-post-outline.md``. The x axis is symmetric around $0 and
    fits the largest change, or the second largest when the largest is
    :py:data:`TVL_CHANGE_OUTLIER_RATIO` times bigger. An off-scale bar is cut
    just inside the axis edge, and its label gets a ◀ or ▶ arrow.

    Used for the two charts of the *Inflows and outflows* section: by vault,
    with each vault's curator, protocol and chain under its name, and by
    blockchain, with a chain logo before each name.

    Layout, in design pixels: one row per vault, 72 px apart, largest increase
    at the top, the figure growing beyond :py:data:`IMAGE_HEIGHT` for more
    rows. The 470 px left margin holds the label blocks: a single line for
    the full name, then the property rows, centred vertically
    on the bar. Label blocks are placed in data y, where one unit is one row,
    so pixel heights are divided by the pixels per row.

    :param changes:
        Output of :py:func:`eth_defi.vault_report.sections.calculate_tvl_changes`
        or :py:func:`~eth_defi.vault_report.sections.calculate_chain_tvl_changes`,
        largest increase first, with ``tvl_change`` in USD. Vault rows also
        need ``name`` and ``address``; chain rows are indexed by chain name.

    :param theme:
        Chart theme.

    :param properties:
        Vault id -> curator, protocol and chain, drawn with their icons under the vault name.

    :param logos:
        Row index -> logo data URI drawn before the name, e.g. chain logos when the rows are blockchains.

    :return:
        Plotly figure.
    """
    criteria = criteria or ReportCriteria()

    properties = properties or {}
    logos = logos or {}
    # Plotly's y axis grows upwards, so reverse the rows to put the largest increase at the top. Values in $M.
    df = changes.iloc[::-1]
    values = df["tvl_change"] / 1e6
    # A single change far larger than the rest would flatten every other bar: draw it off scale,
    # cut at the axis edge with an arrow, like the outliers of the other charts
    magnitudes = values.abs().sort_values(ascending=False)
    off_scale = len(magnitudes) > 1 and magnitudes.iloc[0] > TVL_CHANGE_OUTLIER_RATIO * magnitudes.iloc[1]
    # Half the axis width: 25% room beyond the largest on-scale bar for its outside label; an off-scale bar ends
    # at 97% of it, so the cut is visible inside the plot
    span = float(magnitudes.iloc[1 if off_scale else 0]) * 1.25 if len(magnitudes) else 1.0
    drawn = values.clip(lower=-span * 0.97, upper=span * 0.97) if off_scale else values
    labels = [("+" if value >= 0 else "") + _format_usd_short(change) for value, change in zip(values, df["tvl_change"], strict=True)]
    if off_scale:
        labels = [(f"◀ {label}" if value < 0 else f"{label} ▶") if abs(value) > span * 0.97 else label for value, label in zip(values, labels, strict=True)]
    fig = go.Figure(
        go.Bar(
            x=drawn,
            y=list(range(len(df))),
            orientation="h",
            marker={"color": [theme.positive if value >= 0 else theme.negative for value in values], "cornerradius": 5},
            text=labels,
            textposition="outside",
            textfont={"color": theme.text, "size": 17},
            # Let the amount labels of the longest bars extend past the plot area
            cliponaxis=False,
        )
    )
    height = max(IMAGE_HEIGHT, 120 + 72 * len(df))
    apply_theme(fig, theme, IMAGE_WIDTH, height)
    # Dollar ticks, e.g. -$200M and +$200M, so the axis title needs no unit. The smallest step giving at most
    # four ticks per side, symmetric around $0; ".0" is dropped from round tick values.
    step = next((step for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1_000, 2_000, 5_000) if span / step <= 4), 10_000)
    ticks = np.arange(-(span // step) * step, span + step / 2, step)
    ticktext = [f"{'-' if tick < 0 else '+' if tick > 0 else ''}{_format_usd_short(abs(tick) * 1e6).replace('.0B', 'B').replace('.0M', 'M')}" if tick else "$0" for tick in ticks]
    change_label = "TVL change over up to 365 days" if criteria.reporting_period == ReportingPeriod.yearly else "TVL change in 30 days"
    fig.update_layout(xaxis_title=change_label, bargap=0.3, margin={"l": 470, "r": 60, "t": 30, "b": 90})
    fig.update_xaxes(showgrid=True, gridcolor=theme.grid, range=[-span, span], tickvals=ticks, ticktext=ticktext, zeroline=True, zerolinecolor=theme.muted_text, zerolinewidth=2)
    fig.update_yaxes(showgrid=False, showticklabels=False, showline=False, zeroline=False, range=[-0.7, len(df) - 0.3])
    # Labels in the left margin: the vault name, then its curator, protocol and chain with their icons.
    # unit_pixels is the height of one row in pixels; the label column starts 0.515 plot widths left of the
    # plot, about 22 px from the figure edge, and ends 20 px before the plot
    plot_width = IMAGE_WIDTH - fig.layout.margin.l - fig.layout.margin.r
    unit_pixels = (height - fig.layout.margin.t - fig.layout.margin.b) / max(len(df), 1)
    label_x, label_width = -0.515, 0.515 * plot_width - 20
    for position, (vault_id, vault) in enumerate(df.iterrows()):
        name = " ".join((vault["name"] or vault["address"]).split())
        vault_properties = properties.get(vault_id, ())
        property_rows = len(layout_properties(vault_properties, label_width)) if vault_properties else 0
        name_x = label_x
        if logos.get(vault_id):
            # A 26 px logo before the name, which moves 36 px right
            fig.add_layout_image(source=logos[vault_id], xref="paper", yref="y", x=label_x, y=position, sizex=26 / plot_width, sizey=26 / unit_pixels, xanchor="left", yanchor="middle")
            name_x += 36 / plot_width
        # Measure the actual glyphs, allowing for the chain logo and a gap before
        # the bars. Only long names need a smaller font to stay on one line.
        available = -name_x * plot_width - 20
        name_width = _measure_text(name, 17)
        name_size = 17 if name_width <= available else max(1, int(17 * available / name_width))
        name_height = name_size + 4
        # Centre the name and its property rows together on the bar.
        top = position + (name_height + property_rows * PROPERTY_ROW_HEIGHT) / 2 / unit_pixels
        fig.add_annotation(text=plain_text(name), xref="paper", yref="y", x=name_x, y=top, xanchor="left", yanchor="top", align="left", showarrow=False, font={"size": name_size, "color": theme.text})
        if vault_properties:
            add_property_rows(fig, vault_properties, theme, label_x, top - (name_height + PROPERTY_ROW_HEIGHT / 2) / unit_pixels, "y", label_width, plot_width, unit_pixels)
    return fig


#: Annualised volatility, as a fraction, below which a vault with a return under 0.1% counts as dormant:
#: its share price has not moved, see :py:func:`select_moving_vaults`
DORMANT_VOLATILITY = 1e-5


def select_moving_vaults(vaults_df: pd.DataFrame, *, criteria: ReportCriteria | None = None) -> pd.DataFrame:
    """Leave out dormant vaults whose share price has not moved over three months.

    Vaults with practically zero volatility and zero return, e.g. idle or
    wound-down vaults, would pile up as a vertical stripe on the left edge of
    a log-scale risk and return chart.

    :param vaults_df:
        Vaults with ``three_months_volatility`` and ``three_months_cagr_best``.

    :return:
        Vaults with a moving share price.
    """
    criteria = criteria or ReportCriteria()

    dormant = (vaults_df[criteria.chart_volatility].fillna(0) < DORMANT_VOLATILITY) & (vaults_df[criteria.chart_return].fillna(0).abs() < 0.001)
    return vaults_df.loc[~dormant]


def create_risk_return_figure(
    vaults_df: pd.DataFrame,
    category_labels: dict[str, str],
    theme: ChartTheme,
    max_return: float,
    benchmark_yield: float | None = None,
    *,
    criteria: ReportCriteria | None = None,
) -> Figure:
    """Draw a risk/return bubble scatter of vaults.

    Uses annualised three-month volatility rather than Sharpe, because
    near-zero-volatility lending vaults have Sharpe ratios in the millions.

    The axes are fitted to the bulk of the vaults, so the dense middle of the
    market is readable. The logarithmic x axis runs from 0.01% volatility to
    twice the 98th percentile volatility, at least 1% and at most 100%. The y
    axis runs from the 1st percentile return, no higher than 0% and with 2
    percentage points of room, floored at -15%, to 1.1 times the 99th
    percentile return, at least three times the T-bill yield and 10%, and at
    most ``max_return``. Vaults outside the axes are left out of the chart. Large bubbles are drawn first and are translucent, so small vaults
    on top of them stay visible. Unclassified vaults are drawn in a neutral
    colour, so classified strategies stand out. Vaults are not labelled: the
    chart shows strategy categories, not individual vaults.

    :param vaults_df:
        Vaults with ``three_months_volatility``, ``three_months_cagr_best``,
        ``current_nav`` and ``strategy_tags`` columns, see :py:func:`select_moving_vaults`.

    :param category_labels:
        Strategy tag -> human-readable category label.

    :param theme:
        Chart theme.

    :param max_return:
        Upper limit of the return axis, as a fraction.

    :param benchmark_yield:
        Latest US Treasury bill yield as a fraction, drawn as a reference line.

    :return:
        Plotly figure.
    """
    criteria = criteria or ReportCriteria()

    df = vaults_df.dropna(subset=[criteria.chart_volatility, criteria.chart_return, "current_nav"]).copy()
    volatility = df[criteria.chart_volatility].clip(lower=1e-4) * 100
    returns = df[criteria.chart_return] * 100

    # Axes fitted to the bulk of the vaults, with room for the T-bill line
    tbill = (benchmark_yield or 0) * 100
    y_low = max(min(float(np.percentile(returns, 1)), 0.0) - 2, -15.0)
    y_high = min(max(float(np.percentile(returns, 99)) * 1.1, tbill * 3, 10.0), max_return * 100)
    x_low = 0.01
    x_high = min(max(float(np.percentile(volatility, 98)) * 2, 1.0), 100.0)
    x_range = (np.log10(x_low) - 0.08, np.log10(x_high) + 0.08)
    y_margin = (y_high - y_low) * 0.03
    y_range = (y_low - y_margin, y_high + y_margin)

    df["x"] = volatility
    df["y"] = returns
    # Bubble area grows with the square root of TVL, capped, so the few multi-billion vaults do not cover the chart
    df["size"] = np.sqrt(df["current_nav"].clip(upper=1e9))
    df["category"] = df["strategy_tags"].apply(lambda tags: category_labels.get(tags[0], tags[0]) if isinstance(tags, list) and tags else "Unclassified")
    # Perp DEX vaults are one category whatever their trading style
    if "group" in df:
        df.loc[df["group"] == PERP_DEX, "category"] = category_labels.get("perpetual_futures", "Perpetual futures")
    classified = df.loc[df["category"] != "Unclassified", "category"].value_counts().index[: len(theme.series_colours) - 1].tolist()
    df["category"] = df["category"].where(df["category"].isin(classified) | (df["category"] == "Unclassified"), "Other")
    # Outliers beyond the fitted axes are not drawn
    on_scale = df.loc[returns.between(y_low, y_high) & (volatility <= x_high)].sort_values("size", ascending=False)

    fig = go.Figure()
    size_ref = 2.0 * df["size"].max() / (34**2)
    colours = dict(zip(classified, theme.series_colours, strict=False)) | {"Other": theme.neutral, "Unclassified": theme.muted_text}
    for category in ["Unclassified", *classified, "Other"]:
        group = on_scale.loc[on_scale["category"] == category]
        if group.empty:
            continue
        opacity = 0.28 if category == "Unclassified" else 0.62
        fig.add_trace(
            go.Scatter(
                x=group["x"],
                y=group["y"],
                mode="markers",
                name=f"{category} ({len(group)})",
                marker={"size": group["size"], "sizemode": "area", "sizeref": size_ref, "sizemin": 5, "color": to_rgba(colours[category], opacity), "line": {"color": to_rgba(colours[category], 0.9), "width": 1}},
            )
        )

    if benchmark_yield is not None:
        fig.add_hline(y=tbill, line={"color": theme.benchmark, "width": 3, "dash": "dash"})
        fig.add_annotation(text=treasury_reference_label(criteria, benchmark_yield), xref="paper", x=0.94, y=tbill, yanchor="bottom", xanchor="right", yshift=4, showarrow=False, font={"size": 17, "color": theme.benchmark})

    apply_theme(fig, theme, IMAGE_WIDTH, 900)
    margin = {"l": 90, "r": 330, "t": 40, "b": 80}
    fig.update_layout(
        xaxis_title=f"{comparison_period_label(criteria)} volatility, annualised (log scale)",
        yaxis_title="CAGR" if criteria.reporting_period == ReportingPeriod.yearly else f"{comparison_period_label(criteria)} return, annualised",
        margin=margin,
        legend={"font": {"size": 17, "color": theme.text}, "x": 1.02, "y": 1, "xanchor": "left", "itemsizing": "constant", "title": {"text": "Strategy", "font": {"color": theme.text}}},
    )

    # Decade ticks with a percent sign, instead of Plotly's unlabelled 2 and 5 minor ticks
    x_ticks = [10.0**power for power in range(int(np.floor(x_range[0])), int(np.ceil(x_range[1])) + 1) if x_range[0] <= power <= x_range[1]]
    fig.update_xaxes(type="log", showgrid=True, gridcolor=theme.grid, range=list(x_range), tickvals=x_ticks, ticktext=[f"{tick:g}%" for tick in x_ticks])
    fig.update_yaxes(side="left", range=list(y_range), ticksuffix="%", zeroline=True, zerolinecolor=theme.axis)
    return fig


def create_protocol_tvl_figure(
    tvl_by_protocol: pd.DataFrame,
    theme: ChartTheme,
    logos: dict[str, str | None] | None = None,
    value_label: str = "TVL",
) -> Figure:
    """Draw stacked TVL by protocol or fund with a glowing total line.

    :param tvl_by_protocol:
        Periodic TVL in USD, one column per protocol or fund in stacking order
        (largest first), with at most seven groups and ``Other``.

    :param theme:
        Chart theme.

    :param logos:
        Protocol or fund name -> logo data URI.

    :param value_label:
        Name of the value on the y axis, e.g. ``TVL`` or ``NAV``.

    :return:
        Plotly figure.
    """
    logos = logos or {}
    fig = go.Figure()
    entries = []
    colours = [*theme.series_colours[: len(tvl_by_protocol.columns) - 1], theme.neutral] if "Other" in tvl_by_protocol.columns else list(theme.series_colours)
    for colour, protocol in zip(colours, tvl_by_protocol.columns, strict=False):
        series = tvl_by_protocol[protocol] / 1e9
        fig.add_trace(go.Scatter(x=series.index, y=series.to_numpy(), mode="lines", stackgroup="tvl", name=protocol, line={"width": 0, "color": colour}, fillcolor=to_rgba(colour, 0.56)))
        entries.append(LegendEntry(protocol, colour, logos.get(protocol), detail=highlight_number(_format_usd_short(series.iloc[-1] * 1e9), theme)))

    total = tvl_by_protocol.sum(axis=1) / 1e9
    add_glow_line(fig, total.index, total.to_numpy(), theme.positive, "Total")
    entries.insert(0, LegendEntry("Total", theme.positive, detail=highlight_number(_format_usd_short(total.iloc[-1] * 1e9), theme)))

    apply_theme(fig, theme, LEGEND_CHART_WIDTH, IMAGE_HEIGHT)
    # The protocol legend is short, so it needs less room than LEGEND_MARGIN and the plot fills the panel width
    fig.update_layout(margin={"l": 90, "r": 360, "t": 30, "b": 70}, yaxis_title=value_label)
    # Dollar ticks in billions, with a plain $0 at the baseline
    top = float(tvl_by_protocol.sum(axis=1).max()) / 1e9
    step = next((step for step in (0.5, 1, 2, 5, 10, 20, 50) if top / step <= 8), 100)
    ticks = np.arange(0, top * 1.05 + step, step)
    fig.update_yaxes(side="left", rangemode="tozero", tickvals=ticks, ticktext=[f"${tick:g}B" if tick else "$0" for tick in ticks])
    add_logo_legend(fig, entries, theme, row_height=0.1)
    return fig


def rasterise_logos(logo_uris: set[str], size: int = 96, columns: int = 16) -> dict[str, Image.Image]:
    """Convert logo data URIs to Pillow images for the Pillow-drawn hero image.

    PNG logos are decoded directly. SVG logos, such as the website's chain
    logos, are rendered by Kaleido in one pass: Pillow cannot draw SVG.

    :param logo_uris:
        PNG or SVG data URIs.

    :param size:
        Rendered size of an SVG logo in pixels.

    :param columns:
        SVG logos per row of the render sheet, which keeps the sheet within browser canvas limits.

    :return:
        Data URI -> RGBA image.
    """
    images = {}
    svgs = sorted(uri for uri in logo_uris if uri.startswith("data:image/svg+xml"))
    for uri in logo_uris - set(svgs):
        images[uri] = Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("RGBA")
    if svgs:
        grid_columns = min(columns, len(svgs))
        grid_rows = -(-len(svgs) // grid_columns)
        fig = go.Figure()
        fig.update_layout(width=size * grid_columns, height=size * grid_rows, margin={"l": 0, "r": 0, "t": 0, "b": 0}, xaxis_visible=False, yaxis_visible=False)
        for i, uri in enumerate(svgs):
            row, column = divmod(i, grid_columns)
            fig.add_layout_image(source=uri, xref="paper", yref="paper", x=column / grid_columns, y=1 - row / grid_rows, sizex=1 / grid_columns, sizey=1 / grid_rows, xanchor="left", yanchor="top")
        with tempfile.TemporaryDirectory() as tmp:
            sheet = Image.open(render_figure_png(fig, Path(tmp) / "logos.png")).convert("RGBA")
            sheet.load()
        for i, uri in enumerate(svgs):
            row, column = divmod(i, grid_columns)
            images[uri] = sheet.crop((column * size, row * size, (column + 1) * size, (row + 1) * size))
    return images


def trim_logos(logo_uris: set[str], size: int = 96) -> dict[str, tuple[str, float]]:
    """Remove the transparent margins around logos.

    Logo files come with different amounts of empty space around the mark, so
    icons drawn in same-sized boxes look unevenly spaced from their text. The
    logos are rasterised, cropped to their visible pixels and re-encoded as
    PNG, and their aspect ratio sizes each icon box to the mark itself.

    :param logo_uris:
        PNG or SVG data URIs.

    :param size:
        Raster size of SVG logos in pixels, a few times the drawn icon size.

    :return:
        Original data URI -> (trimmed PNG data URI, width divided by height).
        Logos without visible pixels are left out.
    """
    trimmed = {}
    for uri, image in rasterise_logos(logo_uris, size).items():
        bbox = image.getchannel("A").point(lambda alpha: 255 if alpha > 16 else 0).getbbox()
        if bbox is None:
            continue
        cropped = image.crop(bbox)
        buffer = io.BytesIO()
        cropped.save(buffer, format="PNG")
        trimmed[uri] = (to_data_uri(buffer.getvalue(), "image/png"), cropped.width / cropped.height)
    return trimmed


def _configure_browser() -> None:
    """Point Kaleido to Chrome and the bundled fonts, and quieten its logging."""
    if not os.environ.get("BROWSER_PATH") and CHOREOGRAPHER_CHROME_PATH.exists():
        os.environ["BROWSER_PATH"] = str(CHOREOGRAPHER_CHROME_PATH)
    _configure_fonts()
    # Kaleido and its browser driver log every tab and temporary directory operation at INFO level
    for noisy_logger in ("kaleido", "choreographer"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)


@contextlib.contextmanager
def chart_renderer() -> Iterator[None]:
    """Keep one headless Chrome running for a batch of chart renders.

    Without it, Kaleido starts a new browser for every image, which took
    about 1 second per chart in September 2026 against 0.4 seconds with a
    shared browser. See the `Kaleido documentation <https://github.com/plotly/Kaleido>`__.
    """
    _configure_browser()
    kaleido.start_sync_server(silence_warnings=True)
    try:
        yield
    finally:
        kaleido.stop_sync_server(silence_warnings=True)


def _configure_fonts() -> None:
    """Make the bundled Inter font available to Kaleido's Chrome.

    The website sets its charts in Inter. Kaleido renders Plotly figures in
    headless Chrome, which silently falls back to whatever sans-serif font the
    machine has when Inter is missing. Charts would then look different from
    the website and from one machine to the next, and the legend layout, which
    measures text with the same Inter files through Pillow (see
    :py:func:`_measure_text`), would no longer match what Chrome draws.

    Chrome on Linux finds fonts through fontconfig. A private configuration
    that includes the system configuration and the bundled font directory is
    written to a temporary directory and selected with ``FONTCONFIG_FILE``,
    so nothing is installed system-wide and no root access is needed on the
    production host. An existing ``FONTCONFIG_FILE`` is respected, so an
    operator can point Chrome at another configuration. Must run before
    Kaleido starts Chrome, because Chrome reads the variable at start-up.
    """
    if os.environ.get("FONTCONFIG_FILE"):
        return
    # The private cache directory keeps fontconfig from writing to the user's cache
    config_dir = Path(tempfile.mkdtemp(prefix="eth-defi-vault-report-fonts-"))
    (config_dir / "fonts.conf").write_text(
        f"""<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>
  <dir>{ASSETS_DIR / "fonts"}</dir>
  <cachedir>{config_dir / "cache"}</cachedir>
</fontconfig>
"""
    )
    os.environ["FONTCONFIG_FILE"] = str(config_dir / "fonts.conf")


def render_figure_png(fig: Figure, path: Path, scale: float = 1.0) -> Path:
    """Render a figure as a PNG image.

    Kaleido 1.x renders images with a headless Chrome. If ``BROWSER_PATH``
    is not set and Chrome has been downloaded with ``plotly_get_chrome``
    to the default choreographer location, that Chrome is used. The bundled
    :py:data:`~eth_defi.vault_report.theme.FONT_FAMILY` font is made available
    to Chrome, see :py:func:`_configure_fonts`.

    The chart is rendered on a transparent background, so the panel surface
    and its corner glow show through evenly when
    :py:func:`eth_defi.vault_report.branding.compose_chart_panel` frames it.

    :param fig:
        Plotly figure with width and height set in its layout.

    :param path:
        Output file.

    :param scale:
        Resolution multiplier; the layout keeps its size in design pixels.

    :return:
        The output path.
    """
    _configure_browser()
    path.parent.mkdir(parents=True, exist_ok=True)
    transparent = go.Figure(fig).update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    try:
        transparent.write_image(path, format="png", scale=scale)
    except RuntimeError as e:
        raise RuntimeError("Could not render chart PNG. Kaleido needs Chrome: run `poetry run plotly_get_chrome` or set BROWSER_PATH to a Chrome binary.") from e
    logger.info("Rendered chart %s", path)
    return path
