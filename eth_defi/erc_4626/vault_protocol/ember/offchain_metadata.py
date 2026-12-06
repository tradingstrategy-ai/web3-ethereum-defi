"""Ember vault offchain metadata.

- Ember stores vault descriptions, fees, and manager info in their web app, not on-chain
- `Official API spec <https://app.swaggerhub.com/apis/emberprotocol/vaults/1.0.5>`__
- `Open-source contracts <https://github.com/ember-protocol/Ember-Vaults-EVM>`__
- The vault listing endpoint ``/api/v2/vaults?chain=ethereum`` returns Ethereum
  products. Query the corresponding chain for other deployments.
- We fetch and cache this data locally to avoid repeated API calls
- Two-level caching: disk (2-day TTL) + in-process dictionary

API base: ``https://vaults.api.sui-prod.bluefin.io``

Numeric encoding convention:

- ``E9`` suffix: value multiplied by 10^9
- ``E18`` suffix: value multiplied by 10^18
- ``weeklyPerformanceFeeBpsE9``: bps value in E9 format
"""

import datetime
import json
import logging
from json import JSONDecodeError
from pathlib import Path
from typing import TypedDict
from urllib.parse import quote

import requests
from atomicwrites import atomic_write
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.compat import native_datetime_utc_fromtimestamp, native_datetime_utc_now
from eth_defi.disk_cache import DEFAULT_CACHE_ROOT
from eth_defi.utils import wait_other_writers

#: Where we cache fetched Ember metadata files
DEFAULT_CACHE_PATH = DEFAULT_CACHE_ROOT / "ember"

#: Ember catalogue API. The Ember-branded vaults.api.prod.ember.so host serves
#: the same chain-filtered catalogue.
DEFAULT_API_BASE_URL = "https://vaults.api.sui-prod.bluefin.io/api/v2"

#: Ember API identifiers for EVM chains in the published vault catalogue.
EMBER_CHAIN_NAMES = {
    1: "ethereum",
    56: "bsc",
    143: "monad",
    1672: "pharos",
    8453: "base",
    42161: "arbitrum",
}

logger = logging.getLogger(__name__)


class EmberRewardToken(TypedDict):
    """A reward token distributed by an Ember vault."""

    #: Token symbol, e.g. ``BLUE``
    symbol: str

    #: Token name, e.g. ``Bluefin Token``
    name: str

    #: Token contract address
    address: str

    #: Token logo URL
    logo_url: str | None


class EmberVaultMetadata(TypedDict):
    """Metadata about an Ember vault from offchain source.

    Fetched from the Bluefin vaults API at ``vaults.api.sui-prod.bluefin.io``.
    Official API spec at `SwaggerHub <https://app.swaggerhub.com/apis/emberprotocol/vaults/1.0.5>`__.

    - Listing endpoint: ``GET /api/v2/vaults?chain=ethereum``
    """

    #: Vault name, e.g. ``Crosschain USD Vault``
    name: str

    #: Full vault name from API ``longName`` field
    long_name: str | None

    #: Full vault strategy description
    description: str | None

    #: Strategy type, e.g. ``Stablecoin Strategy``
    strategy: str | None

    #: Vault status: ``active``, ``paused``, ``deprecated``, ``beta``
    status: str | None

    #: Public classification, e.g. ``Defi Yield``
    public_type: str | None

    #: Vault logo URL
    logo_url: str | None

    #: Annual management fee as fraction (e.g. 0.02 = 2%)
    management_fee: float | None

    #: Weekly performance fee as fraction (e.g. 0.0001 = 0.01% per week)
    weekly_performance_fee: float | None

    #: Withdrawal lock period in days
    withdrawal_period_days: int | None

    #: Current reported APY as fraction (e.g. 0.08 = 8%)
    reported_apy: float | None

    #: Target APY as fraction, from ``reportedApy.targetApyE9``
    target_apy: float | None

    #: Lending APY component as fraction, from ``reportedApy.lendingApyE9``
    lending_apy: float | None

    #: Reward APY component as fraction, from ``reportedApy.rewardApyE9``
    reward_apy: float | None

    #: Total vault TVL in USD
    tvl_usd: float | None

    #: Curator/manager name, e.g. ``Third Eye``
    manager_name: str | None

    #: Curator/manager website URL
    manager_url: str | None

    #: Curator/manager logo URL
    manager_logo_url: str | None

    #: Category tag names
    tags: list[str]

    #: Total number of depositors (all-time)
    total_depositors_count: int | None

    #: Currently active depositor count
    active_depositors_count: int | None

    #: Vault creation timestamp (Unix seconds)
    created_at: int | None

    #: Reward tokens distributed by the vault
    rewards: list[EmberRewardToken]

    #: Deposit asset symbols from chain-specific details
    supported_coins: list[str]


def _fetch_ember_vaults(
    api_base_url: str = DEFAULT_API_BASE_URL,
    chain: str = "ethereum",
) -> list[dict]:
    """Fetch vaults from the Ember API for a given chain.

    Single GET request for the requested chain, without pagination.

    :param api_base_url:
        API base URL

    :param chain:
        Chain name as used by the Ember API (e.g. ``"ethereum"``)

    :return:
        List of raw vault dicts from the API
    """
    url = f"{api_base_url}/vaults"
    logger.debug("Fetching Ember vault listing for %s from %s", chain, url)
    try:
        resp = requests.get(url, params={"chain": chain}, timeout=30, headers={"Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()
    except (requests.RequestException, JSONDecodeError) as e:
        logger.warning("Failed to fetch Ember vault listing from %s: %s", url, e)
        return []


def _parse_e_value(value: str | int | float | None, divisor: float) -> float | None:
    """Convert a scaled Ember API value to floating-point metadata.

    Used by :func:`_parse_vault_metadata` for fees, APY and TVL. The API's
    E9/E18 suffix specifies scaling, not an integer-only representation:
    reported APY can contain decimal strings such as ``"57888888.89"``.
    Empty strings and null represent missing data; numeric zero is valid.

    :param value:
        Raw numeric value or numeric string from the Ember API.

    :param divisor:
        Divisor to convert to human-readable value (e.g. ``1e9``)

    :return:
        Unscaled floating-point value, or ``None`` for missing data.
    """
    if value is None or value == "":
        return None
    return float(value) / divisor


def _parse_int_or_none(value: str | int | None) -> int | None:
    """Parse an integer from a string or int value.

    The API returns some counts as strings.
    """
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _parse_vault_metadata(item: dict, chain_details: dict | None = None) -> EmberVaultMetadata:
    """Parse vault metadata from API response.

    Numeric encoding:

    - ``managementFeePercentE18``: string, divide by 1e18 for fraction
    - ``weeklyPerformanceFeeBpsE9``: string, bps in E9 format.
      Divide by 1e9 for bps, then by 10000 for fraction.
    - ``reportedApyE9``: nested in reportedApy, divide by 1e9 for fraction
    - ``totalDepositsInUsdE9``: string, divide by 1e9 for USD

    :param item:
        Raw dict from the API listing endpoint

    :param chain_details:
        Chain-specific ``detailsByChain[chain]`` dict for extracting supported coins
    """
    # Management fee
    management_fee = _parse_e_value(item.get("managementFeePercentE18"), 1e18)

    # Weekly performance fee (bps in E9 format)
    raw_perf = _parse_e_value(item.get("weeklyPerformanceFeeBpsE9"), 1e9)
    weekly_performance_fee = raw_perf / 10000 if raw_perf is not None else None

    # Withdrawal period
    withdrawal_period_days = item.get("withdrawalPeriodDays")

    # Reported APY (with breakdown)
    reported_apy_obj = item.get("reportedApy", {}) or {}
    reported_apy = _parse_e_value(reported_apy_obj.get("reportedApyE9"), 1e9)
    target_apy = _parse_e_value(reported_apy_obj.get("targetApyE9"), 1e9)
    lending_apy = _parse_e_value(reported_apy_obj.get("lendingApyE9"), 1e9)
    reward_apy = _parse_e_value(reported_apy_obj.get("rewardApyE9"), 1e9)

    # TVL in USD
    tvl_usd = _parse_e_value(item.get("totalDepositsInUsdE9"), 1e9)

    # Manager info
    managers = item.get("managers", []) or []
    manager_name = managers[0].get("name") if managers else None
    manager_url = managers[0].get("websiteUrl") if managers else None
    manager_logo_url = managers[0].get("logoUrl") if managers else None

    # Tags (simplified to list of names)
    tags = [t.get("name", "") for t in (item.get("tags") or []) if t.get("name")]

    # Reward tokens
    rewards = []
    for r in item.get("rewards") or []:
        rewards.append(
            EmberRewardToken(
                symbol=r.get("symbol", ""),
                name=r.get("name", ""),
                address=r.get("address", ""),
                logo_url=r.get("imgUrl"),
            )
        )

    # Supported deposit coins from chain-specific details
    supported_coins = []
    if chain_details:
        for coin in chain_details.get("supportedCoins") or []:
            symbol = coin.get("symbol") if isinstance(coin, dict) else str(coin)
            if symbol:
                supported_coins.append(symbol)

    return EmberVaultMetadata(
        name=item.get("name", ""),
        long_name=item.get("longName"),
        description=item.get("description"),
        strategy=item.get("strategy"),
        status=item.get("status"),
        public_type=item.get("publicType"),
        logo_url=item.get("logoUrl"),
        management_fee=management_fee,
        weekly_performance_fee=weekly_performance_fee,
        withdrawal_period_days=withdrawal_period_days,
        reported_apy=reported_apy,
        target_apy=target_apy,
        lending_apy=lending_apy,
        reward_apy=reward_apy,
        tvl_usd=tvl_usd,
        manager_name=manager_name,
        manager_url=manager_url,
        manager_logo_url=manager_logo_url,
        tags=tags,
        total_depositors_count=_parse_int_or_none(item.get("totalDepositorsCount")),
        active_depositors_count=_parse_int_or_none(item.get("activeDepositorsCount")),
        created_at=_parse_int_or_none(item.get("createdAt")),
        rewards=rewards,
        supported_coins=supported_coins,
    )


def fetch_ember_vaults(
    cache_path: Path = DEFAULT_CACHE_PATH,
    api_base_url: str = DEFAULT_API_BASE_URL,
    chain: str = "ethereum",
    now_: datetime.datetime | None = None,
    max_cache_duration: datetime.timedelta = datetime.timedelta(days=2),
) -> dict[str, EmberVaultMetadata]:
    """Fetch and cache all Ember offchain vault metadata.

    - Fetches vaults for the given chain from a single API call
    - Separate JSON cache file for each chain
    - Multiprocess safe via file lock

    :param cache_path:
        Directory for cache files (default ``~/.tradingstrategy/cache/ember/``)

    :param api_base_url:
        Ember API base URL

    :param chain:
        Chain name as used by the Ember API (e.g. ``"ethereum"``)

    :param now_:
        Override current time (for testing)

    :param max_cache_duration:
        How long before refreshing cache (default 2 days)

    :return:
        Dict mapping checksummed vault address to :py:class:`EmberVaultMetadata`
    """

    assert isinstance(cache_path, Path), "cache_path must be Path instance"

    cache_path.mkdir(parents=True, exist_ok=True)
    filename = "ember_vaults.json" if chain == "ethereum" else f"ember_vaults_{quote(chain, safe='')}.json"
    file = (cache_path / filename).resolve()

    if not now_:
        now_ = native_datetime_utc_now()

    with wait_other_writers(file):
        file_size = file.stat().st_size if file.exists() else 0
        if not file.exists() or (now_ - native_datetime_utc_fromtimestamp(file.stat().st_mtime)) > max_cache_duration or file_size == 0:
            logger.info("Re-fetching Ember vaults metadata from %s", api_base_url)

            items = _fetch_ember_vaults(api_base_url=api_base_url, chain=chain)

            logger.info("Found %d Ember vaults for chain %s", len(items), chain)

            result: dict[str, EmberVaultMetadata] = {}
            for item in items:
                # Extract vault address from detailsByChain
                details_by_chain = item.get("detailsByChain", {}) or {}
                chain_details = details_by_chain.get(chain, {}) or {}
                address = chain_details.get("address")
                if not address:
                    continue

                checksummed = Web3.to_checksum_address(address)
                result[checksummed] = _parse_vault_metadata(item, chain_details=chain_details)

            logger.info("Fetched metadata for %d Ember EVM vaults", len(result))

            if not result:
                logger.warning("Ember API returned 0 EVM vaults, skipping cache write to avoid poisoning the cache")
                return {}

            with atomic_write(str(file), mode="w", overwrite=True, encoding="utf-8") as f:
                json.dump(result, f, indent=2)

            logger.info("Wrote Ember cache %s", file)

            assert file.stat().st_size > 0, f"File {file} is empty after writing"
            return result

        else:
            timestamp = native_datetime_utc_fromtimestamp(file.stat().st_mtime)
            ago = now_ - timestamp
            logger.info("Using cached Ember vaults file from %s, last fetched at %s, ago %s", file, timestamp.isoformat(), ago)

            content = file.read_text(encoding="utf-8")
            try:
                return json.loads(content)
            except JSONDecodeError as e:
                raise RuntimeError(f"Could not parse Ember vaults file at {file}, length {len(content)} content starts with {content[:100]!r}") from e


def fetch_ember_vault_metadata(web3: Web3, vault_address: HexAddress) -> EmberVaultMetadata | None:
    """Fetch vault metadata from Ember's offchain API.

    Look up the address in the catalogue for the vault's own chain. Unlisted
    chains retain onchain detection and have no offchain metadata.

    :param web3:
        Web3 instance connected to the vault's chain.

    :param vault_address:
        Vault contract address

    :return:
        Metadata dict or None if the vault is not in Ember's database
    """
    chain = EMBER_CHAIN_NAMES.get(web3.eth.chain_id)
    if chain is None:
        return None

    vaults = _cached_vaults.get(chain)
    if vaults is None:
        vaults = fetch_ember_vaults(chain=chain)
        # A failed request should not hold up every vault on this chain.
        _cached_vaults[chain] = vaults

    return vaults.get(Web3.to_checksum_address(vault_address))


#: In-process caches partitioned by Ember's chain identifier.
_cached_vaults: dict[str, dict[str, EmberVaultMetadata]] = {}
