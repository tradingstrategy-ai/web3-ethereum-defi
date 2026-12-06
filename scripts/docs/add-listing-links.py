"""Link each vault protocol documentation page to its Trading Strategy vault listing.

Every vault protocol metadata file in ``eth_defi/data/vaults/metadata/`` names
its documentation page (``links.integration_documentation``) and its page in
the Trading Strategy vaults section (``links.trading_strategy``). This script
uses that pair to make sure each documentation page links to the listing:

- A page with a ``Links`` section gets a ``Listing`` item at the top of the list,
  matching the existing protocol pages.
- A page without a ``Links`` section gets a sentence after its title.
- A listing URL that no metadata file uses any more, for example after a
  protocol slug was renamed, is replaced with the current URL.

Protocols without a ``trading_strategy`` link, because the website has no page
for them, are skipped. Several metadata files can share a page, such as Gains
and Ostium, and a page then links to each listing.

The script is idempotent and reads only local files.

Usage:

.. code-block:: shell

    poetry run python scripts/docs/add-listing-links.py

Run it after adding a vault protocol or changing its metadata links, together
with ``scripts/docs/update-supported-protocols.py``.
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from eth_defi.vault.protocol_metadata import METADATA_DIR, read_protocol_metadata

logger = logging.getLogger(__name__)

#: Repository checkout root
REPO_ROOT = Path(__file__).resolve().parent.parent.parent

#: Sphinx source directory
DOCS_SOURCE = REPO_ROOT / "docs" / "source"

#: Hosts used for documentation links in the metadata
DOCS_BASE_URLS = ("https://web3-ethereum-defi.tradingstrategy.ai/", "https://web3-ethereum-defi.readthedocs.io/")

#: Trading Strategy protocol listing URLs in page text
LISTING_URL_PATTERN = re.compile(r"https://tradingstrategy\.ai/vaults/protocols/[a-z0-9\-]+")

#: An RST section underline
UNDERLINE_PATTERN = re.compile(r"^([=\-~^\"'`#*+])\1{2,}\s*$")


@dataclass(slots=True, frozen=True)
class Listing:
    """A Trading Strategy listing a documentation page should link to."""

    #: Protocol display name
    name: str

    #: Trading Strategy vault protocol page
    url: str


def load_page_listings() -> tuple[dict[Path, list[Listing]], set[str]]:
    """Map documentation source files to the listings they should link to.

    :return:
        Tuple of (page source file -> listings, every listing URL used in metadata).
        The URL set lets the caller recognise stale listing links.
    """
    pages: dict[Path, list[Listing]] = {}
    known_urls = set()
    for yaml_path in sorted(METADATA_DIR.glob("*.yaml")):
        metadata = read_protocol_metadata(yaml_path)
        links = metadata.get("links") or {}
        url = (links.get("trading_strategy") or "").strip()
        docs = (links.get("integration_documentation") or "").strip()
        if not url:
            logger.info("%s has no Trading Strategy listing, skipping", yaml_path.stem)
            continue
        known_urls.add(url)
        if not docs:
            continue
        page = docs
        for base in DOCS_BASE_URLS:
            page = page.removeprefix(base)
        assert not page.startswith("http"), f"{yaml_path.name} documentation link {docs} is not on our documentation site"
        source = DOCS_SOURCE / (page.removesuffix(".html") + ".rst")
        assert source.exists(), f"{yaml_path.name} documentation link {docs} has no source file {source}"
        listings = pages.setdefault(source, [])
        if all(listing.url != url for listing in listings):
            listings.append(Listing(metadata["name"], url))
    return pages, known_urls


def fix_stale_urls(text: str, listings: list[Listing], known_urls: set[str], source: Path) -> str:
    """Replace a listing URL that no metadata file uses with the page's current listing URL."""
    present = set(LISTING_URL_PATTERN.findall(text))
    stale = sorted(present - known_urls)
    if not stale:
        return text
    missing = [listing.url for listing in listings if listing.url not in present]
    assert len(stale) == 1 and len(missing) == 1, f"{source}: cannot match stale listing links {stale} to missing listings {missing}; fix by hand"
    logger.info("%s: replacing stale %s with %s", source.relative_to(REPO_ROOT), stale[0], missing[0])
    return re.sub(re.escape(stale[0]) + r"(?![a-z0-9\-])", missing[0], text)


def find_links_section(lines: list[str]) -> int | None:
    """Return the index of the first line after a ``Links`` heading and its blank line."""
    for i, line in enumerate(lines[:-1]):
        if line.strip() == "Links" and UNDERLINE_PATTERN.match(lines[i + 1]):
            index = i + 2
            while index < len(lines) and not lines[index].strip():
                index += 1
            return index
    return None


def find_after_title(lines: list[str]) -> int:
    """Return the index of the first line after the page title and its blank line."""
    for i, line in enumerate(lines[:-1]):
        if line.strip() and not line.startswith(("..", " ")) and UNDERLINE_PATTERN.match(lines[i + 1]):
            return i + 3 if i + 2 < len(lines) and not lines[i + 2].strip() else i + 2
    raise AssertionError("Page has no title")


def add_listings(source: Path, listings: list[Listing], known_urls: set[str]) -> bool:
    """Add missing listing links to one page.

    :return:
        ``True`` if the file was changed.
    """
    original = source.read_text()
    text = fix_stale_urls(original, listings, known_urls, source)
    # Compare whole URLs: /protocols/frax is a prefix of /protocols/frax-finance
    present = set(LISTING_URL_PATTERN.findall(text))
    missing = [listing for listing in listings if listing.url not in present]

    if missing:
        lines = text.split("\n")
        links_index = find_links_section(lines)
        if links_index is not None:
            # Match the existing "- `Listing <url>`__" first item on protocol pages
            several = len(listings) > 1
            items = [f"- `{listing.name + ' listing' if several else 'Listing'} <{listing.url}>`__" for listing in missing]
            lines[links_index:links_index] = items
        else:
            links = " and ".join(f"`{listing.name} vaults on Trading Strategy <{listing.url}>`__" for listing in missing)
            index = find_after_title(lines)
            lines[index:index] = [f"See {links} for the vault listing and performance data.", ""]
        text = "\n".join(lines)

    if text == original:
        return False
    source.write_text(text)
    logger.info("Updated %s", source.relative_to(REPO_ROOT))
    return True


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    pages, known_urls = load_page_listings()
    updated = sum(add_listings(source, listings, known_urls) for source, listings in sorted(pages.items()))
    logger.info("Checked %d documentation pages, updated %d", len(pages), updated)


if __name__ == "__main__":
    main()
