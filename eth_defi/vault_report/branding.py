"""Branded frames and the social hero image for report charts.

Plotly cannot draw rounded panels, glows or brand footers, so charts are
rendered by Kaleido first and composited with Pillow afterwards:

- :py:func:`compose_chart_panel` puts a chart PNG in a rounded panel with a
  title header, a green corner glow and a brand footer carrying the data
  date and a link to the live chart, so a screenshotted chart still credits us.
- :py:func:`render_hero_image` draws the social image of the month's top
  vaults: 1200×630 as the social image for link previews and a ready-made
  feature image the editor can pick, and a square version for posting on X.

The look follows the website's chart panels, e.g. ``HistoricalTvlGroupChart.svelte``
in the frontend: radius 1.5rem, a faint top-left radial glow in the bullish
colour, and a 1 px highlight border.

Units: chart panel measures are *design pixels*, laid out for a
:py:data:`PANEL_WIDTH` wide panel, the same width as the Plotly layouts in
:py:mod:`eth_defi.vault_report.charts`. :py:func:`compose_chart_panel`
multiplies them by :py:data:`CHART_SCALE`, the factor Kaleido rendered the
chart at, so the frame and the chart stay in proportion. The hero images are
drawn directly in output pixels at their fixed social image sizes.

Pillow's :py:class:`PIL.ImageDraw.ImageDraw` overwrites the pixels of an RGBA
image instead of blending translucent colours into them, see the
`Pillow ImageDraw documentation <https://pillow.readthedocs.io/en/stable/reference/ImageDraw.html>`__.
Translucent elements, such as the glow, the hero card, rank badges and
separators, are therefore drawn on a transparent layer of their own and
alpha-composited onto the image.
"""

import datetime
import logging
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from eth_defi.vault_report.sections import ReportingPeriod, format_return
from eth_defi.vault_report.theme import ASSETS_DIR, FONT_REGULAR, FONT_SEMIBOLD, ChartTheme

logger = logging.getLogger(__name__)

#: Social image size used by LinkedIn, Telegram and Facebook link previews; also a ready-made feature image the editor can pick
HERO_SIZE = (1200, 630)

#: Square social image for X, which shows link previews of the blog as square ``summary`` cards
SQUARE_HERO_SIZE = (1080, 1080)

#: Panel corner radius in design pixels, echoing the website panels' 1.5rem radius
PANEL_RADIUS = 36

#: Padding between the panel border and its content in design pixels: left and right of the header
#: text, the chart content and the footer, and below the footer logo, see :py:func:`compose_chart_panel`
PANEL_PADDING = 44

#: Gap between the subtitle and the chart content, and between the chart content and the footer rule, in design pixels
PANEL_CONTENT_GAP = 28

#: Width of every chart panel in design pixels, so charts show at the same scale in the post.
#: Equal to :py:data:`eth_defi.vault_report.charts.IMAGE_WIDTH`: the Plotly layouts are tuned so
#: their cropped content is about the inner width, ``PANEL_WIDTH - 2 * PANEL_PADDING``.
PANEL_WIDTH = 1400

#: Resolution multiplier of the chart panels.
#:
#: Layouts, fonts and margins are designed in :py:data:`PANEL_WIDTH` pixels;
#: Kaleido and the panel frame render them at this scale for sharper images
#: on high-density screens, e.g. 1400 px designs export 1867 px wide.
CHART_SCALE = 4 / 3

#: Alpha, 0-255, of a transparent chart render, or summed RGB distance from the surface of an
#: opaque one, above which a pixel counts as content. Low enough to keep the faint grid lines and
#: antialiased text edges, high enough to ignore near-invisible antialiasing haze, which would
#: otherwise widen the crop by a few pixels, see :py:func:`crop_to_content`.
CONTENT_THRESHOLD = 6


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Load the bundled Inter font.

    The same files that Chrome uses for the Plotly text, so the frame and the
    chart match, see :py:mod:`eth_defi.vault_report.theme`.

    :param size:
        Font size in pixels.

    :param bold:
        Use the semibold weight.

    :return:
        Pillow font.
    """
    return ImageFont.truetype(str(FONT_SEMIBOLD if bold else FONT_REGULAR), size)


def _hex_to_rgba(colour: str, alpha: int = 255) -> tuple[int, int, int, int]:
    """Convert ``#rrggbb`` to an RGBA tuple.

    :param colour:
        Hex colour.

    :param alpha:
        Alpha, 0-255.

    :return:
        RGBA tuple.
    """
    colour = colour.lstrip("#")
    return int(colour[0:2], 16), int(colour[2:4], 16), int(colour[4:6], 16), alpha


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: float) -> str:
    """Truncate text with an ellipsis to fit a width.

    Used where text cannot wrap: the fixed-size hero images, which have room
    for one line per vault name and property. Chart panels wrap instead, see
    :py:func:`_wrap_text`. Characters are removed one at a time, which is fast
    enough for the short names involved.

    :param draw:
        Drawing context.

    :param text:
        Text.

    :param font:
        Font used to measure the text.

    :param max_width:
        Maximum width in pixels.

    :return:
        Text that fits.
    """
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text.rstrip() + "…"


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: float) -> list[str]:
    """Word-wrap text to lines that fit a width.

    A greedy wrap measured with the actual font, for the panel titles and
    subtitles, so they are shown in full rather than truncated. A single word
    wider than ``max_width`` is kept on its own line and overflows.

    :param draw:
        Drawing context.

    :param text:
        Text.

    :param font:
        Font used to measure the text.

    :param max_width:
        Maximum line width in pixels.

    :return:
        Lines, at least one.
    """
    lines: list[str] = []
    for word in text.split():
        candidate = f"{lines[-1]} {word}" if lines else word
        if lines and draw.textlength(candidate, font=font) <= max_width:
            lines[-1] = candidate
        else:
            lines.append(word)
    return lines or [""]


def draw_brand_logo(image: Image.Image, x: int, y: int, height: int, theme: ChartTheme) -> int:
    """Draw the TradingStrategy.ai logo: the candle mark and the wordmark with the ``.ai`` suffix.

    Uses the PNG renders of ``logo-horizontal-ai.svg`` made by
    ``scripts/erc-4626/render-vault-report-logo.py``, because Pillow cannot draw SVG.
    The render for a theme is named after it, ``logo-horizontal-ai-{theme}.png``,
    and is about 240 px tall, so it is only ever scaled down. Drawn in the
    panel footers and the hero image headers.

    :param image:
        RGBA image to draw on in place.

    :param x:
        Left edge.

    :param y:
        Top edge.

    :param height:
        Logo height in pixels; the candle mark fills it.

    :param theme:
        Chart theme; dark themes use the light wordmark.

    :return:
        Drawn logo width in pixels.
    """
    logo = Image.open(ASSETS_DIR / f"logo-horizontal-ai-{theme.name}.png").convert("RGBA")
    logo = logo.resize((round(logo.width * height / logo.height), height), Image.Resampling.LANCZOS)
    image.alpha_composite(logo, (x, y))
    return logo.width


def _draw_glow(image: Image.Image, theme: ChartTheme, radius: int) -> None:
    """Draw the soft top-left corner glow.

    Imitates the website's top-left CSS radial gradient: a disc of the glow
    colour centred on the image's top-left corner, so only its lower-right
    quarter is inside the image, blurred with half its radius into a smooth
    falloff. The glow colour's low alpha keeps it a hint.

    :param image:
        RGBA image to draw on in place.

    :param theme:
        Chart theme with the glow colour.

    :param radius:
        Glow radius in pixels.
    """
    glow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((-radius, -radius, radius, radius), fill=theme.glow)
    glow = glow.filter(ImageFilter.GaussianBlur(radius // 2))
    image.alpha_composite(glow)


def _round_corners(image: Image.Image, theme: ChartTheme, scale: float = 1.0) -> Image.Image:
    """Clip an image to a rounded panel with a highlight border.

    The border is drawn into the image without blending, so its pixels become
    translucent white on the dark theme and translucent black on the light
    one, and the page colour behind the image shows through them. The result
    reads as the website panels' faint 1 px highlight on either theme; it is
    2 design pixels wide because the design is about twice the display size.

    The clipping mask has hard edges, so the corners are not antialiased.

    :param image:
        Panel image. The border is drawn on it in place.

    :param theme:
        Chart theme.

    :param scale:
        Resolution multiplier for the corner radius and border width.

    :return:
        RGBA image with transparent corners.
    """
    mask = Image.new("L", image.size, 0)
    radius = round(PANEL_RADIUS * scale)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, image.width - 1, image.height - 1), radius=radius, fill=255)
    border_colour = (255, 255, 255, 30) if theme.name == "dark" else (0, 0, 0, 26)
    ImageDraw.Draw(image).rounded_rectangle((0, 0, image.width - 1, image.height - 1), radius=radius, outline=border_colour, width=round(2 * scale))
    result = Image.new("RGBA", image.size, (0, 0, 0, 0))
    result.paste(image, (0, 0), mask)
    return result


def crop_to_content(image: Image.Image, background: str, threshold: int = CONTENT_THRESHOLD) -> Image.Image:
    """Crop a chart render to its drawn pixels.

    Plotly margins leave uneven empty space around axis titles, labels and
    legends. Cropping to the drawn content lets the panel apply the same
    padding on every side of every chart. Used by :py:func:`compose_chart_panel`
    and by ``scripts/erc-4626/render-vault-report-logo.py``.

    Report charts are rendered transparent, see
    :py:func:`eth_defi.vault_report.charts.render_figure_png`, so the alpha
    channel decides. An image without any transparent pixel is treated as an
    opaque render, and its pixels are compared with the background colour.

    :param image:
        Chart render on a transparent or uniform background.

    :param background:
        Background colour, ``#rrggbb``, for renders without transparency.

    :param threshold:
        Alpha, or summed RGB distance from the background, above which a pixel is content.

    :return:
        Cropped image, or the original image if it has no content.
    """
    pixels = np.asarray(image.convert("RGBA")).astype(int)
    if pixels[:, :, 3].min() < 255:
        # Transparent render: content is whatever is drawn
        content = pixels[:, :, 3] > threshold
    else:
        content = np.abs(pixels[:, :, :3] - np.array(_hex_to_rgba(background)[:3])).sum(axis=2) > threshold
    rows, columns = np.nonzero(content)
    if not len(rows):
        return image
    return image.crop((columns.min(), rows.min(), columns.max() + 1, rows.max() + 1))


def compose_chart_panel(chart_png: Path, theme: ChartTheme, title: str, subtitle: str, footer_note: str, link: str, output_path: Path, scale: float = CHART_SCALE, title_logo: Path | None = None) -> Path:
    """Frame a chart image in a branded panel.

    The chart is cropped to its content, resized to the inner width of a
    :py:data:`PANEL_WIDTH` panel and padded by :py:data:`PANEL_PADDING` on the
    left and right, and by :py:data:`PANEL_CONTENT_GAP` above and below, so
    every panel has the same size, scale and margins regardless of its Plotly layout.

    The panel is stacked from the top, in design pixels multiplied by ``scale``:

    - Header: the title, 40 px semibold on a 50 px line pitch from 36 px, then
      the subtitle, 24 px on a 32 px pitch. Both wrap, and the header grows by
      a line pitch per extra line.
    - Chart: the cropped content between two :py:data:`PANEL_CONTENT_GAP` gaps.
    - Footer, 107 px: a hairline rule, the TradingStrategy.ai logo and the
      ``footer_note`` on the left, and the ``link`` right-aligned. The logo is
      41 px tall and ends :py:data:`PANEL_PADDING` above the bottom edge, so
      the bottom margin matches the side margins.

    Only the height varies between panels: it follows the chart height and the
    number of header lines. The glow is drawn before the chart, so it shows
    through the chart's transparent background.

    :py:func:`eth_defi.vault_report.panels.render_report_charts` calls this
    for every chart with the panel texts of the post, writing over the raw
    Kaleido render.

    :param chart_png:
        Chart image rendered with the same theme surface colour.

    :param theme:
        Chart theme.

    :param title:
        Panel title, heading case.

    :param subtitle:
        Description of what the chart shows. Long titles and subtitles are word-wrapped.

    :param footer_note:
        Short footer text, e.g. ``Data 2026-09-30``.

    :param link:
        Live chart URL shown in the footer, without ``https://``.

    :param output_path:
        Where to write the PNG. May be the same as ``chart_png``.

    :param scale:
        Resolution multiplier: the chart must be rendered at the same scale,
        see :py:func:`eth_defi.vault_report.charts.render_figure_png`.

    :param title_logo:
        Logo PNG drawn 46 px tall to the left of the title, for charts about one
        project. See :py:func:`eth_defi.vault_report.logos.load_protocol_logo_path`.

    :return:
        ``output_path``.
    """

    def px(value: float) -> int:
        """Scale a design pixel measure to the output resolution."""
        return round(value * scale)

    # The chart content gets the same padding on every side. Content is resized to the panel's inner width,
    # a few percent at most, because the Plotly layouts are tuned to fill it. A larger resize would make
    # this chart's text visibly larger or smaller than the other panels', hence the warning; the README
    # asks to keep new layouts within 5% of the inner width.
    content = crop_to_content(Image.open(chart_png).convert("RGBA"), theme.surface)
    pad, gap = px(PANEL_PADDING), px(PANEL_CONTENT_GAP)
    width = px(PANEL_WIDTH)
    inner_width = width - 2 * pad
    if content.width != inner_width:
        resize_ratio = inner_width / content.width
        if abs(resize_ratio - 1) > 0.05:
            logger.warning("Chart %s content is %d px wide, resized by %.0f%% to fit the panel", chart_png, content.width, (resize_ratio - 1) * 100)
        content = content.resize((inner_width, round(content.height * resize_ratio)), Image.Resampling.LANCZOS)
    # Footer: rule at +4, logo from +22 to +63, leaving PANEL_PADDING (44 px) to the bottom edge
    footer_height = px(107)
    title_font, subtitle_font = _font(px(40), bold=True), _font(px(24))
    # Long titles and subtitles wrap to more lines, and the header grows to fit them.
    # Any drawing context can measure text; the content image's is at hand.
    measure = ImageDraw.Draw(content)
    title_left = pad
    if title_logo is not None:
        logo = Image.open(title_logo).convert("RGBA")
        # Trim transparent margins so logos from different sources look the same size
        logo = logo.crop(logo.getbbox())
        logo = logo.resize((round(logo.width * px(46) / logo.height), px(46)), Image.Resampling.LANCZOS)
        title_left += logo.width + px(16)
    title_lines = _wrap_text(measure, title, title_font, width - pad - title_left)
    subtitle_lines = _wrap_text(measure, subtitle, subtitle_font, width - 2 * pad)
    subtitle_top = px(36 + 50 * len(title_lines) + 2)
    header_height = subtitle_top + px(32) * len(subtitle_lines)
    chart_height = gap + content.height + gap
    panel = Image.new("RGBA", (width, header_height + chart_height + footer_height), _hex_to_rgba(theme.surface))
    _draw_glow(panel, theme, radius=int(width * 0.35))
    panel.alpha_composite(content, (pad, header_height + gap))

    draw = ImageDraw.Draw(panel)
    for i, line in enumerate(title_lines):
        draw.text((title_left, px(36 + 50 * i)), line, font=title_font, fill=theme.text)
    if title_logo is not None:
        # Centre the logo on the capital letters of the first title line
        _, top, _, bottom = draw.textbbox((title_left, px(36)), "H", font=title_font)
        panel.alpha_composite(logo, (pad, round((top + bottom - logo.height) / 2)))
    for i, line in enumerate(subtitle_lines):
        draw.text((pad, subtitle_top + px(32) * i), line, font=subtitle_font, fill=theme.muted_text)

    footer_top = header_height + chart_height
    # Footer rule in the axis colour at about 35% alpha: a hairline that separates without competing with the chart
    draw.line((pad, footer_top + px(4), width - pad, footer_top + px(4)), fill=_hex_to_rgba(theme.axis, 90), width=px(1))
    # The 22 px footer text top at +31 centres it roughly on the 41 px logo
    text_y = footer_top + px(31)
    logo_width = draw_brand_logo(panel, pad, footer_top + px(22), px(41), theme)
    footer_font = _font(px(22))
    draw.text((pad + logo_width + px(22), text_y), footer_note, font=footer_font, fill=theme.muted_text)
    draw.text((width - pad - draw.textlength(link, font=footer_font), text_y), link, font=footer_font, fill=theme.muted_text)

    _round_corners(panel, theme, scale).save(output_path, format="PNG", optimize=True)
    return output_path


def render_logo_tile(logo_path: Path, theme: ChartTheme, output_path: Path, size: int = 96) -> Path:
    """Draw a logo centred on a rounded tile of the panel surface colour.

    Protocol logos are made for either dark or light backgrounds, and many are
    white. On a tile of the chart panel colour a logo reads the same on the
    dark blog page and in light newsletter emails.

    Used for the guest logos of the *Latest podcasts* section, see
    :py:func:`eth_defi.vault_report.report.prepare_podcast_images`. The logo
    fills at most 70% of the tile, keeping its aspect ratio, and the corner
    radius is a fifth of the tile, like an app icon.

    :param logo_path:
        Logo PNG for the theme's surface, see :py:func:`eth_defi.vault_report.logos.load_protocol_logo_path`.

    :param theme:
        Chart theme with the surface colour.

    :param output_path:
        Where to write the PNG.

    :param size:
        Tile width and height in pixels; shown at half size for high-density screens.

    :return:
        ``output_path``.
    """
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=_hex_to_rgba(theme.surface))
    logo = Image.open(logo_path).convert("RGBA")
    logo.thumbnail((round(size * 0.7), round(size * 0.7)), Image.Resampling.LANCZOS)
    tile.alpha_composite(logo, ((size - logo.width) // 2, (size - logo.height) // 2))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tile.save(output_path, format="PNG", optimize=True)
    return output_path


def _draw_sparkline(image: Image.Image, values: pd.Series, box: tuple[int, int, int, int], colour: str) -> None:
    """Draw a small price line with a faint fill underneath.

    The prices are scaled to fill the box from their minimum to their maximum,
    so the line shows the shape of the price history, not its size: a lending
    vault's 2% rise fills the box like a trading vault's 30%. The return next
    to the sparkline gives the size. Points are spaced evenly, which equals
    time spacing for daily prices. Used by :py:func:`render_hero_image`.

    :param image:
        RGBA image to draw on.

    :param values:
        Daily prices in time order. Missing values are dropped; fewer than two
        points draw nothing, and constant prices draw a line along the bottom.

    :param box:
        (left, top, right, bottom) pixel box.

    :param colour:
        Line colour.
    """
    values = values.dropna()
    if len(values) < 2:
        return
    left, top, right, bottom = box
    low, high = float(values.min()), float(values.max())
    span = high - low or 1.0
    points = [(left + (right - left) * i / (len(values) - 1), bottom - (bottom - top) * (float(v) - low) / span) for i, v in enumerate(values)]
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.polygon([*points, (right, bottom), (left, bottom)], fill=_hex_to_rgba(colour, 40))
    draw.line(points, fill=_hex_to_rgba(colour), width=3, joint="curve")
    image.alpha_composite(layer)


def render_table_sparkline(values: pd.Series, end_at: pd.Timestamp, window: datetime.timedelta, colour: str, output_path: Path) -> bool:
    """Render a 4:1 price sparkline on the report's shared time window.

    :param values: Daily share prices with a naive UTC date index.
    :param end_at: Date of the last day in the reporting window.
    :param window: Duration shown on the horizontal axis.
    :param colour: Hex colour of the line.
    :param output_path: Destination PNG. The parent directory must exist.
    :return: Whether there are enough observations to write an image.
    """
    start_at = end_at - window
    prices = values.loc[start_at:end_at].dropna()
    if len(prices) < 2:
        return False

    width, height = 300, 75
    padding = 3
    plot_width = width - 2 * padding
    # Keep the area before the first observation empty for a young vault.
    left = padding + round(plot_width * (prices.index[0] - start_at) / window)
    right = padding + round(plot_width * (prices.index[-1] - start_at) / window)
    image = Image.new("RGBA", (width, height))
    _draw_sparkline(image, prices, (left, padding, right, height - padding), colour)
    image.save(output_path)
    return True


def render_hero_image(
    vaults_df: pd.DataFrame,
    sparklines: dict[str, pd.Series],
    month_label: str,
    subtitle: str,
    theme: ChartTheme,
    output_path: Path,
    size: tuple[int, int] = HERO_SIZE,
    properties: dict[str, list[tuple[str, Image.Image | None]]] | None = None,
    *,
    reporting_period: ReportingPeriod = ReportingPeriod.monthly,
) -> Path:
    """Draw the social image of the month's top vaults.

    Each vault is a row with its name, its curator, protocol and chain with
    their icons under the name, a price sparkline and its return as a
    large number. Returns are shown as numbers rather than bars, because a
    yield is a rate, not a quantity.

    The image is drawn in output pixels, not scaled design pixels, because
    the social networks expect these exact sizes. From the top: a header with
    the brand logo on the left and the month and ``subtitle`` right-aligned,
    the title, and a rounded card holding the ranking. The card is the panel
    surface at about 92% opacity, so the page glow tints it slightly. Inside
    the card, a column header row is followed by up to five equal-height
    rows; each row has a rank badge, the name with its properties, the
    sparkline column starting at a fixed fraction of the width, and the
    right-aligned return. The square version, more than 0.8 times as tall as
    wide, has room for a taller header and larger fonts.

    Names and properties are truncated to one line rather than wrapped,
    because the image cannot grow. A row's properties stop when the next icon
    or text would not fit before the sparkline column.

    The return is the net annualised return over the comparison window when fee data exists
    and the gross one otherwise, without a marker, like the tables, see
    :py:func:`eth_defi.vault_report.sections.format_return`.

    :param vaults_df:
        Top vaults in rank order, at most five are drawn, see
        :py:func:`eth_defi.vault_report.rankings.select_hero_vaults`. Needs the
        ``name``, ``address``, ``protocol_label``, ``chain``,
        net and gross annualised return columns for the period, indexed by vault ID.

    :param sparklines:
        Vault id -> daily share prices over the comparison window.
        Vaults without prices are drawn without a sparkline.

    :param month_label:
        E.g. ``September 2026``.

    :param subtitle:
        Minimum TVL and data date, shown under the month label in the header.
        The column header names the return, so the subtitle does not.

    :param theme:
        Chart theme.

    :param output_path:
        Where to write the PNG.

    :param size:
        :py:data:`HERO_SIZE` or :py:data:`SQUARE_HERO_SIZE`.

    :param properties:
        Vault id -> ``(text, icon)`` pairs in the order curator, protocol, chain,
        see :py:func:`eth_defi.vault_report.panels.make_vault_properties`. The
        icons are Pillow images, rasterised from the chart logo URIs by
        :py:func:`eth_defi.vault_report.charts.rasterise_logos`, or ``None``.
        Vaults without an entry show their protocol and chain as text.

    :param reporting_period:
        The edition lookback. The monthly edition compares 90 days of returns.

    :return:
        ``output_path``.
    """
    properties = properties or {}
    width, height = size
    square = height > width * 0.8
    image = Image.new("RGBA", size, _hex_to_rgba(theme.page_background))
    _draw_glow(image, theme, radius=int(width * 0.6))
    draw = ImageDraw.Draw(image)
    pad = 56

    # Header: logo left, edition and selection criteria right
    draw_brand_logo(image, pad, 40, 40, theme)
    edition_font, criteria_font = _font(22, bold=True), _font(16)
    draw.text((width - pad - draw.textlength(month_label, font=edition_font), 40), month_label, font=edition_font, fill=theme.positive)
    draw.text((width - pad - draw.textlength(subtitle, font=criteria_font), 70), subtitle, font=criteria_font, fill=theme.muted_text)

    title_top = 150 if square else 104
    title_font = _font(56 if square else 46, bold=True)
    draw.text((pad, title_top), "Best-performing stablecoin vaults", font=title_font, fill=theme.text)

    # The ranking sits on a rounded card with column headers and hairline row separators.
    # The card fills the rest of the height, so the five rows share whatever the title leaves.
    card_top = title_top + (110 if square else 78)
    card_bottom = height - (56 if square else 30)
    card = (pad - 20, card_top, width - pad + 20, card_bottom)
    card_layer = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(card_layer).rounded_rectangle(card, radius=22, fill=_hex_to_rgba(theme.surface, 235), outline=(255, 255, 255, 22) if theme.name == "dark" else (0, 0, 0, 20), width=1)
    image.alpha_composite(card_layer)
    draw = ImageDraw.Draw(image)

    header_height = 44 if square else 38
    rows = vaults_df.head(5)
    # Rows split the card below the column headers evenly, keeping 8 px of padding at the bottom
    row_height = (card_bottom - card_top - header_height - 8) / max(len(rows), 1)
    # The sparkline column starts at a fixed fraction of the width; names and properties are truncated before it
    spark_left = int(width * (0.54 if square else 0.575))
    spark_right = spark_left + (190 if square else 220)
    header_font = _font(14)
    header_y = card_top + header_height / 2
    # "VAULT" lines up with the names after the rank badge; the return header is right-aligned with the returns
    annual = reporting_period == ReportingPeriod.yearly
    price_heading = "365-DAY PRICE" if annual else "90-DAY PRICE"
    return_heading = "1Y RETURN, ANNUALISED" if annual else "3M RETURN, ANNUALISED"
    return_prefix = "one_year_cagr" if annual else "three_months_cagr"
    for text, x, anchor in (("VAULT", pad + 52, "lm"), (price_heading, spark_left, "lm"), (return_heading, width - pad, "rm")):
        draw.text((x, header_y), text, font=header_font, fill=theme.muted_text, anchor=anchor)
    # Neutral hairlines: white on the dark theme, black on the light one
    separator = (255, 255, 255, 28) if theme.name == "dark" else (0, 0, 0, 24)
    # Separators go on a layer: ImageDraw does not blend translucent colours into an RGBA image
    lines_layer = Image.new("RGBA", size, (0, 0, 0, 0))
    lines_draw = ImageDraw.Draw(lines_layer)
    lines_draw.line((pad, card_top + header_height, width - pad, card_top + header_height), fill=separator, width=1)

    # Top three ranks get gold, silver and bronze rings with a faint fill of the same colour;
    # lower ranks get an unfilled ring in the muted text colour
    medals = {1: "#d4af37", 2: "#c0c4cc", 3: "#c8804a"}
    name_font, property_font = _font(28 if square else 25, bold=True), _font(18 if square else 17)
    value_font = _font(40 if square else 34, bold=True)
    for rank, (vault_id, vault) in enumerate(rows.iterrows(), start=1):
        top = card_top + header_height + (rank - 1) * row_height
        middle = top + row_height / 2
        if rank > 1:
            lines_draw.line((pad, top, width - pad, top), fill=separator, width=1)

        # Rank badge: a translucent tinted disc with a ring, drawn on its own layer so the tint blends
        radius = 17 if square else 15
        ring = medals.get(rank, theme.muted_text)
        badge = Image.new("RGBA", size, (0, 0, 0, 0))
        ImageDraw.Draw(badge).ellipse((pad, middle - radius, pad + 2 * radius, middle + radius), outline=_hex_to_rgba(ring, 255 if rank in medals else 110), width=2, fill=_hex_to_rgba(ring, 34 if rank in medals else 0))
        image.alpha_composite(badge)
        draw = ImageDraw.Draw(image)
        draw.text((pad + radius, middle), str(rank), font=_font(17 if square else 16, bold=True), fill=ring, anchor="mm")

        name_x = pad + 2 * radius + 20
        text_right = spark_left - 28
        name_y = middle - (21 if square else 18)
        draw.text((name_x, name_y), _fit_text(draw, vault["name"] or vault["address"], name_font, text_right - name_x), font=name_font, fill=theme.text, anchor="lm")
        # Curator, protocol and chain under the name, each with its own icon. Icons fit a 38×19 box,
        # at most twice as wide as tall like the chart property icons. The remaining properties are left
        # out once an icon (22 px) or at least 40 px of text no longer fits before the sparkline column.
        property_y = middle + (17 if square else 15)
        x = name_x
        for text, icon in properties.get(vault_id, [(vault["protocol_label"], None), (vault["chain"], None)]):
            if icon is not None:
                if x + 22 > text_right:
                    break
                icon = icon.copy()
                icon.thumbnail((38, 19))
                image.alpha_composite(icon, (x, int(property_y - icon.height / 2)))
                x += icon.width + 6
            if text_right - x < 40:
                break
            fitted = _fit_text(draw, text, property_font, text_right - x)
            draw.text((x, property_y), fitted, font=property_font, fill=theme.muted_text, anchor="lm")
            x += int(draw.textlength(fitted, font=property_font)) + 16
        if vault_id in sparklines:
            # The sparkline is up to 40 px tall, 48 px on the square image, and shorter when the rows are
            spark_half = min(24 if square else 20, row_height * 0.32)
            _draw_sparkline(image, sparklines[vault_id], (spark_left, int(middle - spark_half), spark_right, int(middle + spark_half)), theme.positive)
            draw = ImageDraw.Draw(image)
        value = format_return(vault[f"{return_prefix}_net"], vault[return_prefix])
        draw.text((width - pad, middle), value, font=value_font, fill=theme.positive, anchor="rm")
    image.alpha_composite(lines_layer)

    # Social networks do not need transparency, and the page background fills every pixel
    image.convert("RGB").save(output_path, format="PNG", optimize=True)
    return output_path
