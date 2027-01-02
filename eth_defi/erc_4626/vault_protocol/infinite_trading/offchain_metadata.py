"""Optional Infinite Trading manager copy from the public Chamber Data API.

See https://docs.chamberfi.com/build/data-api. Identity and valuation come
from the contracts. Cache only the descriptive fields of a matched record.
"""

import datetime
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path

import requests
from atomicwrites import atomic_write
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.compat import native_datetime_utc_now
from eth_defi.disk_cache import DEFAULT_CACHE_ROOT
from eth_defi.utils import wait_other_writers
from eth_defi.vault.base import normalise_vault_description, normalise_vault_short_description

logger = logging.getLogger(__name__)

API_URL = "https://api-v2.dhedge.org/graphql"
CACHE_PATH = DEFAULT_CACHE_ROOT / "infinite-trading"
_cache_override: ContextVar[Path | None] = ContextVar("infinite_trading_metadata_cache", default=None)
CACHE_DURATION = datetime.timedelta(days=1)
FAILURE_RETRY_DELAY = datetime.timedelta(hours=1)
MAX_HEADING_LENGTH = 100
CHAIN_CODES = {1: "MAINNET", 10: "OPTIMISM", 137: "POLYGON", 8453: "BASE", 42161: "ARBITRUM"}
FUND_QUERY = """
query InfiniteTradingMetadata($address: String!) {
  fund(address: $address) { address blockchainCode poolDetails }
}
"""


@dataclass(frozen=True, slots=True)
class InfiniteTradingMetadata:
    """Normalised strategy text from one Chamber pool."""

    #: Rich-text strategy copy reduced to plain paragraphs.
    description: str | None
    #: First sentence of the first substantive paragraph.
    short_description: str | None
    #: A successful response, which may come from the last good cache entry.
    available: bool = True


class _PoolDetailsParser(HTMLParser):
    """Keep strategy paragraphs while dropping embedded images and scripts."""

    _block_tags = frozenset({"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6"})
    _heading_tags = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._ignored: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if self._ignored:
            return
        if tag in {"script", "style"}:
            self._ignored = tag
        elif tag in self._block_tags:
            self.parts.append("\n\n")
            if tag in self._heading_tags:
                self.parts.append("#### ")

    def handle_endtag(self, tag: str) -> None:
        if self._ignored == tag:
            self._ignored = None
        elif not self._ignored and tag in self._block_tags:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self.parts.append(data)


def parse_pool_details(html: str) -> InfiniteTradingMetadata:
    """Normalise provider HTML for vault descriptions and summaries.

    :param html: Manager-authored strategy description from Chamber.
    :return: Separate Markdown description and single-sentence plain text.
    """
    parser = _PoolDetailsParser()
    parser.feed(html)
    parser.close()
    paragraphs = [" ".join(part.split()) for part in "".join(parser.parts).split("\n\n")]
    # The editor also wraps entire paragraphs and list items in heading tags.
    paragraphs = [part.removeprefix("#### ") if len(part) > MAX_HEADING_LENGTH or part.startswith("#### - ") else part for part in paragraphs if part and part != "####"]
    # A chart removed with its embedded image leaves an empty section.
    paragraphs = [part for index, part in enumerate(paragraphs) if part != "#### Historical performance" or (index + 1 < len(paragraphs) and not paragraphs[index + 1].startswith("#### "))]
    summaries = (normalise_vault_short_description(part) for part in paragraphs if not part.startswith("#### "))
    summary = next((sentence for sentence in summaries if sentence and sentence.endswith((".", "!", "?"))), None)
    return InfiniteTradingMetadata(
        description=normalise_vault_description("\n\n".join(paragraphs) or None),
        short_description=summary,
    )


@contextmanager
def use_infinite_trading_metadata_cache(path: Path) -> Iterator[None]:
    """Route cache writes to a caller-owned directory during maintenance."""
    token = _cache_override.set(path)
    try:
        yield
    finally:
        _cache_override.reset(token)


def fetch_infinite_trading_metadata(
    chain_id: int,
    address: HexAddress,
    *,
    cache_path: Path | None = None,
) -> InfiniteTradingMetadata:
    """Fetch descriptions for one pool, retaining successful text during outages.

    A per-pool disk cache avoids duplicate fetches across scanner workers.
    A failed or mismatched response retains the earlier copy and is retried
    after a shorter cooldown. A successful empty description can clear old text.

    :param chain_id: Expected vault chain.
    :param address: Vault share token address.
    :param cache_path: Cache directory, overridable for isolated scans.
    :return: Normalised descriptions, possibly empty.
    """
    chain_code = CHAIN_CODES.get(chain_id)
    empty = InfiniteTradingMetadata(None, None, available=False)
    if chain_code is None:
        return empty

    address = Web3.to_checksum_address(address)
    path = (cache_path or _cache_override.get() or CACHE_PATH) / f"{chain_id}-{address.lower()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with wait_other_writers(path):
        now = native_datetime_utc_now()
        previous = empty
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            previous = InfiniteTradingMetadata(**cached["metadata"])
            if now < datetime.datetime.fromisoformat(cached["refresh_after"]):
                return previous

        try:
            response = requests.post(API_URL, json={"query": FUND_QUERY, "variables": {"address": address}}, timeout=15)
            response.raise_for_status()
            payload = response.json()
            if payload.get("errors"):
                message = "Chamber returned GraphQL errors"
                raise ValueError(message)
            fund = payload["data"]["fund"]
            if fund is None or fund["address"].lower() != address.lower() or fund["blockchainCode"].upper() != chain_code:
                message = "Chamber did not identify this chain and pool"
                raise ValueError(message)
            metadata = parse_pool_details(fund["poolDetails"] or "")
            refresh_after = now + CACHE_DURATION
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as error:
            logger.warning("Chamber descriptions unavailable for chain %d pool %s (%s): %s", chain_id, address, type(error).__name__, error)
            metadata = previous
            refresh_after = now + FAILURE_RETRY_DELAY

        with atomic_write(path, overwrite=True, encoding="utf-8") as file:
            json.dump({"metadata": asdict(metadata), "refresh_after": refresh_after.isoformat()}, file)
        return metadata
