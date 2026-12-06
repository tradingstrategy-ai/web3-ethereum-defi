"""Regenerate the supported protocol tables in the README and on the documentation landing page.

The README and the Sphinx landing page (``docs/source/index.rst``) both list
every vault protocol, integration, data source and chain that ``eth_defi``
supports. Keeping several hundred rows in sync by hand across Markdown and
reStructuredText drifted quickly, so both tables are generated from:

- the vault protocol metadata in ``eth_defi/data/vaults/metadata/*.yaml``,
  including its ``trading_strategy`` and ``integration_documentation`` links
  and the formatted logos under ``eth_defi/data/vaults/formatted_logos/``
- ``docs/supported-protocols.yaml`` for integrations, data sources, chains and
  vault protocols that do not have a metadata file yet

The script also renders every logo onto a 64 x 64 rounded tile under
``docs/source/_static/logos/``. Many vault protocol logos are white marks for
the dark Trading Strategy website and disappear on a light background; the
tile gives each icon a background that works in both light and dark themes on
GitHub and in the Furo documentation theme. The README references the tiles
through ``raw.githubusercontent.com`` URLs on ``master``, so new icons appear
in the README once the change is merged.

The generated text replaces the content between these markers:

- ``<!-- supported-protocols-start -->`` and ``<!-- supported-protocols-end -->``
  in ``README.md``
- ``.. supported-protocols-start`` and ``.. supported-protocols-end``
  in ``docs/source/index.rst``

The script reads only local files and does not access the network.

Usage:

.. code-block:: shell

    poetry run python scripts/docs/update-supported-protocols.py

Run it after adding or renaming a vault protocol metadata file, or after
editing ``docs/supported-protocols.yaml``.
"""

import io
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import cairosvg
import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageOps
from slugify import slugify

from eth_defi.chain import CHAIN_NAMES
from eth_defi.vault.protocol_metadata import FORMATTED_LOGOS_DIR, METADATA_DIR, read_protocol_metadata

logger = logging.getLogger(__name__)

#: Repository checkout root
REPO_ROOT = Path(__file__).resolve().parent.parent.parent

#: Hand-maintained data for everything that is not a vault protocol metadata file
DATA_FILE = REPO_ROOT / "docs" / "supported-protocols.yaml"

#: Sphinx source directory
DOCS_SOURCE = REPO_ROOT / "docs" / "source"

#: Generated icon tiles, one subfolder per table group
ICON_DIR = DOCS_SOURCE / "_static" / "logos"

README = REPO_ROOT / "README.md"
INDEX_RST = DOCS_SOURCE / "index.rst"

#: Published documentation site, used for documentation links in the README
DOCS_BASE_URL = "https://web3-ethereum-defi.tradingstrategy.ai/"

#: Older documentation host that still appears in vault protocol metadata links
LEGACY_DOCS_BASE_URLS = ("https://web3-ethereum-defi.readthedocs.io/",)

#: Raw file host for README images; GitHub and PyPI both render absolute URLs
RAW_BASE_URL = "https://raw.githubusercontent.com/tradingstrategy-ai/web3-ethereum-defi/master/"

#: Trading Strategy vault protocol listing
TRADING_STRATEGY_PROTOCOLS_URL = "https://tradingstrategy.ai/vaults/protocols"

#: Trading Strategy vault chain listing
TRADING_STRATEGY_CHAINS_URL = "https://tradingstrategy.ai/vaults/chains"

#: Stored tile size in pixels; three times the displayed size for high-density screens
ICON_SIZE = 64

#: Displayed icon size in pixels
DISPLAY_SIZE = 20

#: Tile background for dark and colourful logos
LIGHT_TILE = (255, 255, 255, 255)

#: Tile background for logos that are mostly white or very light
DARK_TILE = (30, 32, 44, 255)

README_START = "<!-- supported-protocols-start -->"
README_END = "<!-- supported-protocols-end -->"
RST_START = ".. supported-protocols-start"
RST_END = ".. supported-protocols-end"


@dataclass(slots=True)
class Link:
    """A link shown in a table cell."""

    #: Link text
    title: str

    #: Absolute URL, or a page path relative to the documentation site root
    target: str

    def is_docs_page(self) -> bool:
        """Is this a page on our own documentation site."""
        return not self.target.startswith(("http://", "https://"))


@dataclass(slots=True)
class Row:
    """One table row: an icon, a name and further columns."""

    #: Display name in the first column
    name: str

    #: Generated icon tile, relative to the repository root
    icon: Path

    #: Remaining columns; each column is plain text or a list of links
    columns: list[str | list[Link]] = field(default_factory=list)


@dataclass(slots=True)
class Table:
    """A titled table in the generated section."""

    title: str
    intro: str | None
    headers: list[str]
    rows: list[Row]

    #: Relative column widths for the Sphinx list table
    widths: tuple[int, int, int] = (40, 30, 30)


def load_image(source: Path) -> Image.Image:
    """Load a raster or SVG logo as an RGBA image.

    :param source:
        Logo file in SVG, PNG, JPEG or WebP format.
    """
    if source.suffix.lower() == ".svg":
        png = cairosvg.svg2png(url=str(source), output_width=256, output_height=256)
        return Image.open(io.BytesIO(png)).convert("RGBA")
    return Image.open(source).convert("RGBA")


def is_light_logo(image: Image.Image) -> bool:
    """Would the logo be hard to see on a white tile.

    Counts the share of visible pixels that are nearly white. White wordmarks
    and brandmarks prepared for dark websites score high and get a dark tile.
    """
    pixels = np.asarray(image.resize((64, 64)), dtype=float)
    visible = pixels[pixels[:, :, 3] >= 128]
    if len(visible) == 0:
        return False
    luminance = 0.2126 * visible[:, 0] + 0.7152 * visible[:, 1] + 0.0722 * visible[:, 2]
    return (luminance > 215).mean() > 0.6


def render_icon(source: Path, target: Path) -> None:
    """Render a logo onto a rounded square icon tile.

    Logos that already fill a square, such as GitHub avatars, keep their own
    background and get rounded corners. Logos with a transparent background
    are centred with padding on a white tile, or on a dark tile if the logo
    itself is mostly white.

    :param source:
        Original logo file.

    :param target:
        PNG file to write. Parent folders are created.
    """
    image = load_image(source)

    # Trim fully transparent margins so all logos fill their tile equally
    bbox = image.getchannel("A").getbbox()
    if bbox:
        image = image.crop(bbox)

    width, height = image.size
    corners = [(0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)]
    full_bleed = all(image.getpixel(corner)[3] == 255 for corner in corners)

    # A square logo can still have transparent cut-outs, such as a white
    # square with the mark punched out, so it gets a background tile too
    background = DARK_TILE if is_light_logo(image) else LIGHT_TILE
    canvas = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), background)
    if full_bleed:
        canvas.alpha_composite(ImageOps.fit(image, (ICON_SIZE, ICON_SIZE), Image.Resampling.LANCZOS))
    else:
        inner = round(ICON_SIZE * 0.75)
        logo = ImageOps.contain(image, (inner, inner), Image.Resampling.LANCZOS)
        canvas.alpha_composite(logo, ((ICON_SIZE - logo.width) // 2, (ICON_SIZE - logo.height) // 2))

    mask = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, ICON_SIZE - 1, ICON_SIZE - 1), radius=ICON_SIZE // 5, fill=255)
    tile = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    tile.paste(canvas, (0, 0), mask)

    target.parent.mkdir(parents=True, exist_ok=True)
    tile.save(target, optimize=True)


def make_icon(source: Path, group: str, name: str) -> Path:
    """Render an icon tile and return its repository-relative path."""
    assert source.exists(), f"Logo file missing for {name}: {source}"
    target = ICON_DIR / group / f"{slugify(name)}.png"
    assert not target.exists(), f"Two {group} entries render to the same icon file: {target}"
    render_icon(source, target)
    return target.relative_to(REPO_ROOT)


def check_docs_page(path: str) -> None:
    """Fail if a documentation link points to a page that has no source file.

    Pages generated by autosummary have no source file in the repository and
    are not checked.
    """
    page = path.split("#")[0].removesuffix(".html")
    if "_autosummary" in page:
        return
    candidates = [DOCS_SOURCE / f"{page}.rst", DOCS_SOURCE / f"{page}.ipynb"]
    assert any(c.exists() for c in candidates), f"Documentation link {path} has no source file in {DOCS_SOURCE}"


def to_docs_path(url: str) -> str:
    """Turn a published documentation URL from metadata into a site-relative page path."""
    for base in (DOCS_BASE_URL, *LEGACY_DOCS_BASE_URLS):
        if url.startswith(base):
            return url.removeprefix(base)
    return url


def pick_vault_logo(slug: str) -> Path:
    """Pick the formatted vault protocol logo, preferring the generic variant."""
    for variant in ("generic", "light", "dark"):
        candidate = FORMATTED_LOGOS_DIR / slug / f"{variant}.png"
        if candidate.exists():
            return candidate
    raise AssertionError(f"Vault protocol {slug} has no formatted logo in {FORMATTED_LOGOS_DIR / slug}")


def build_vault_table(data: dict) -> Table:
    """Build the vault protocol table from metadata files and extra entries.

    Some protocols have alias metadata files that share a display name, for
    example ``frax`` and ``frax-finance``. Only the file whose slug matches the
    slugified name is listed, so each protocol appears once.
    """
    by_name: dict[str, list[dict]] = {}
    for yaml_path in sorted(METADATA_DIR.glob("*.yaml")):
        metadata = read_protocol_metadata(yaml_path)
        metadata["slug"] = metadata.get("slug") or yaml_path.stem
        by_name.setdefault(metadata["name"], []).append(metadata)

    entries = []
    for name, candidates in by_name.items():
        canonical = [m for m in candidates if m["slug"] == slugify(name)]
        metadata = canonical[0] if canonical else candidates[0]
        links = metadata.get("links") or {}
        entries.append(
            {
                "name": name,
                "logo": pick_vault_logo(metadata["slug"]),
                "trading_strategy": (links.get("trading_strategy") or "").strip() or None,
                "docs": (links.get("integration_documentation") or "").strip() or None,
            }
        )

    for extra in data["vault_protocols_without_metadata"]:
        assert extra["name"] not in by_name, f"{extra['name']} has a metadata file; remove it from {DATA_FILE.name}"
        entries.append(
            {
                "name": extra["name"],
                "logo": REPO_ROOT / extra["logo"],
                "trading_strategy": extra.get("trading_strategy"),
                "docs": None,
            }
        )

    rows = []
    for entry in sorted(entries, key=lambda e: e["name"].casefold()):
        listing = [Link("Vaults", entry["trading_strategy"])] if entry["trading_strategy"] else []
        docs = []
        if entry["docs"]:
            docs_path = to_docs_path(entry["docs"])
            docs.append(Link("Docs", docs_path))
        rows.append(Row(entry["name"], make_icon(entry["logo"], "vaults", entry["name"]), [listing, docs]))

    intro = f"Read data from {len(rows)} vault protocols, and deposit to and redeem from many of them. The vault listing links go to each protocol's page in the [Trading Strategy vaults section]({TRADING_STRATEGY_PROTOCOLS_URL})."
    return Table("Vault protocols", intro, ["Protocol", "Vault listing", "Documentation"], rows)


def build_integration_tables(data: dict) -> list[Table]:
    """Build one table per integration section in the data file."""
    tables = []
    for section in data["sections"]:
        rows = []
        for entry in section["entries"]:
            links = [Link(title, target) for title, target in entry["links"].items()]
            icon = make_icon(REPO_ROOT / entry["logo"], "integrations", entry["name"])
            rows.append(Row(entry["name"], icon, [entry["description"], links]))
        tables.append(Table(section["title"], None, ["Integration", "Use", "Documentation"], rows, widths=(25, 50, 25)))
    return tables


def build_chain_table(data: dict) -> Table:
    """Build the chain table; chain IDs must be known to :py:data:`eth_defi.chain.CHAIN_NAMES`."""
    rows = []
    for chain in data["chains"]:
        chain_id = chain["chain_id"]
        assert chain_id in CHAIN_NAMES, f"Chain {chain['name']} has unknown chain id {chain_id}"
        listing = [Link("Vaults", chain["trading_strategy"])] if chain.get("trading_strategy") else []
        icon = make_icon(REPO_ROOT / chain["logo"], "chains", chain["name"])
        rows.append(Row(chain["name"], icon, [str(chain_id), listing]))
    intro = f"Vault listing links go to each chain's page in the [Trading Strategy vaults section]({TRADING_STRATEGY_CHAINS_URL}). Solana uses an internal identifier because it is not an EVM chain."
    return Table("Chains", intro, ["Chain", "Chain ID", "Vault listing"], rows)


def markdown_link(link: Link) -> str:
    target = DOCS_BASE_URL + link.target if link.is_docs_page() else link.target
    return f"[{link.title}]({target})"


def render_markdown(tables: list[Table]) -> str:
    """Render the tables as GitHub-flavoured Markdown for the README."""
    lines = []
    for table in tables:
        lines += [f"### {table.title}", ""]
        if table.intro:
            lines += [table.intro, ""]
        lines.append("| " + " | ".join(table.headers) + " |")
        lines.append("|" + " --- |" * len(table.headers))
        for row in table.rows:
            icon = f'<img src="{RAW_BASE_URL}{row.icon.as_posix()}" width="{DISPLAY_SIZE}" height="{DISPLAY_SIZE}" alt="">'
            cells = [f"{icon} {row.name}"]
            for column in row.columns:
                if isinstance(column, str):
                    cells.append(column)
                else:
                    cells.append(", ".join(markdown_link(link) for link in column))
            lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |")
        lines.append("")
    return "\n".join(lines)


def markdown_to_rst(text: str) -> str:
    """Convert the inline Markdown links used in table intros to reStructuredText."""
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"`\1 <\2>`__", text)


def rst_link(link: Link) -> str:
    # Documentation pages are linked relative to index.html at the site root
    return f"`{link.title} <{link.target}>`__"


def render_rst(tables: list[Table]) -> str:
    """Render the tables as Sphinx list tables with icon substitutions."""
    lines = []
    substitutions = []
    for table in tables:
        lines += [table.title, "-" * len(table.title), ""]
        if table.intro:
            lines += [markdown_to_rst(table.intro), ""]
        lines += [".. list-table::", "   :header-rows: 1", "   :widths: " + " ".join(str(w) for w in table.widths), ""]
        lines.append(f"   * - {table.headers[0]}")
        lines += [f"     - {header}" for header in table.headers[1:]]
        for row in table.rows:
            substitution = f"icon-{row.icon.parent.name}-{row.icon.stem}"
            image_path = row.icon.relative_to(DOCS_SOURCE.relative_to(REPO_ROOT)).as_posix()
            substitutions += [
                f".. |{substitution}| image:: {image_path}",
                f"   :width: {DISPLAY_SIZE}px",
                f"   :height: {DISPLAY_SIZE}px",
                f"   :alt: {row.name}",
                "",
            ]
            lines.append(f"   * - |{substitution}| {row.name}")
            for column in row.columns:
                if isinstance(column, str):
                    lines.append(f"     - {column}" if column else "     -")
                else:
                    text = ", ".join(rst_link(link) for link in column)
                    lines.append(f"     - {text}" if text else "     -")
        lines.append("")
    return "\n".join(lines + substitutions)


def replace_between(text: str, start: str, end: str, content: str, source: Path) -> str:
    """Replace the text between two marker lines, keeping the markers."""
    assert text.count(start) == 1 and text.count(end) == 1, f"{source} must contain the markers {start!r} and {end!r} exactly once"
    head, rest = text.split(start)
    _, tail = rest.split(end)
    return f"{head}{start}\n\n{content.strip()}\n\n{end}{tail}"


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(levelname)s %(message)s")

    data = yaml.safe_load(DATA_FILE.read_text())

    # The script owns the generated icon folders; rebuild them so removed entries leave no orphans
    for group in ("vaults", "integrations", "chains"):
        shutil.rmtree(ICON_DIR / group, ignore_errors=True)

    vault_table = build_vault_table(data)
    integration_tables = build_integration_tables(data)
    chain_table = build_chain_table(data)
    tables = [vault_table, *integration_tables, chain_table]

    for table in tables:
        for row in table.rows:
            for column in row.columns:
                if isinstance(column, list):
                    for link in column:
                        if link.is_docs_page():
                            check_docs_page(link.target)

    README.write_text(replace_between(README.read_text(), README_START, README_END, render_markdown(tables), README))
    INDEX_RST.write_text(replace_between(INDEX_RST.read_text(), RST_START, RST_END, render_rst(tables), INDEX_RST))

    icon_count = sum(len(table.rows) for table in tables)
    logger.info("Wrote %d table rows and icons: %d vault protocols, %d integrations, %d chains", icon_count, len(vault_table.rows), sum(len(t.rows) for t in integration_tables), len(chain_table.rows))


if __name__ == "__main__":
    main()
