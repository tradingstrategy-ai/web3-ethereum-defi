"""Fixes and workaronds for various JSON-RPC service providers.

- Mainly to deal with unstable blockchain chain tip

See also

- :py:mod:`eth_defi.provider.fallback`

- :py:mod:`eth_defi.provider.ankr`

"""

import logging
import time
import weakref
from pprint import pformat

from eth_typing import BlockIdentifier
from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import Web3RPCError

from eth_defi.event_reader.fast_json_rpc import get_last_headers
from eth_defi.provider.ankr import is_ankr
from eth_defi.provider.anvil import is_anvil, is_mainnet_fork
from eth_defi.provider.fallback import ExtraValueError, FallbackProvider
from eth_defi.provider.mev_blocker import MEVBlockerProvider
from eth_defi.provider.rpc_failure import classify_rpc_failure
from eth_defi.utils import get_url_domain

logger = logging.getLogger(__name__)

#: Monad retains historical transaction data but only a provider-dependent
#: recent window of historical contract state. See
#: https://docs.monad.xyz/developer-essentials/historical-data.
MONAD_CHAIN_NAME = "monad"


#: Default delay in blocks for chains whose latest blocks may not be readable yet.
DEFAULT_BLOCK_TIP_LATENCY_BY_CHAIN_ID: dict[int, int] = {
    # Arbitrum One produces blocks quickly, so even the four-block fallback
    # buffer can leave contract reads ahead of the RPC upstream serving them.
    42161: 20,
    # HyperEVM small blocks arrive about once a second, so 20 blocks gives
    # providers about 20 seconds to catch up with the reported head. Keep this
    # well below the roughly 128 recent blocks whose full execution state the
    # nodes retain: older reads through Goldsky's eRPC consensus can fail with
    # "not enough agreement among responses".
    # See docs/README-hyperevm-goldsky-failure.md and issue #1885.
    999: 20,
}


def get_default_block_tip_latency(web3: Web3) -> int:
    """Allow time for the RPC backend serving a read to catch up with the reported head.

    Live chain defaults take precedence over provider defaults. The Anvil probe
    keeps local forks on their provider default when the endpoint identifies
    itself as Anvil. Cache the result for this provider and endpoint so direct
    Web3 connections do not repeat chain detection on every read.

    See :py:func:`get_block_tip_latency`

    :param web3:
        Connection used to identify the chain and provider.
    :return:
        Number of blocks we need to subtract from the latest block
    """

    provider = web3.provider
    identity = (provider, getattr(provider, "endpoint_uri", None))
    cached = getattr(web3, "_eth_defi_default_block_tip_latency", None)
    if cached is not None and cached[0] == identity:
        return cached[1]

    delay = _resolve_default_block_tip_latency(web3)
    web3._eth_defi_default_block_tip_latency = (identity, delay)
    return delay


def _resolve_default_block_tip_latency(web3: Web3) -> int:
    """Apply the chain's buffer before the generic provider rules."""
    chain_delay = DEFAULT_BLOCK_TIP_LATENCY_BY_CHAIN_ID.get(web3.eth.chain_id)
    if chain_delay is not None:
        try:
            if not is_anvil(web3):
                return chain_delay
        except (RequestException, Web3RPCError, ExtraValueError):
            # An optional client-version probe may be blocked by the RPC.
            return chain_delay

    if isinstance(web3.provider, (FallbackProvider, MEVBlockerProvider)):
        # Give another provider time to catch up before a failover.
        return 4
    if is_ankr(web3):
        return 2
    return 0


def get_block_tip_latency(web3: Web3) -> int:
    """How many blocks to subtract from the RPC provider's reported head.

    An explicit ``web3.block_tip_latency`` override takes precedence. Otherwise,
    live chains in :py:data:`DEFAULT_BLOCK_TIP_LATENCY_BY_CHAIN_ID` use their
    chain-specific delay. Anvil forks and other connections use the provider
    defaults from :py:func:`get_default_block_tip_latency`.

    :param web3:
        Connection whose block-tip delay is requested.
    :return:
        Number of blocks to subtract.
    """
    latency_override = getattr(web3, "block_tip_latency", None)
    if latency_override is not None:
        assert type(latency_override) is int, f"Got {latency_override.__class__}"
        return latency_override

    return get_default_block_tip_latency(web3)


def set_block_tip_latency(web3: Web3, block_count: int):
    """Override the default block tip latency settings.

    Useful for unit testing, because unit testing assumes stuff
    has happened in the latest block you want to read.

    See :py:func:`get_block_tip_latency`.
    """
    web3.block_tip_latency = block_count


def get_fork_safe_latest_block(web3: Web3) -> BlockIdentifier:
    """Get the latest block identifier that is safe for Anvil mainnet forks.

    - For Anvil mainnet forks, returns ``web3.eth.block_number`` (an integer)
      instead of ``"latest"`` to prevent the upstream RPC from resolving
      ``"latest"`` to the actual chain tip (which may be beyond the fork block
      or the upstream's available window).

    - For non-fork Anvil (test backend), returns ``"latest"`` as there is no upstream RPC.

    - For non-Anvil providers, returns ``"latest"``.

    This is needed because web3.py v7 forwards ``"latest"`` to the upstream RPC
    when Anvil needs to fetch state not cached at fork time. The upstream then
    resolves ``"latest"`` to its own chain tip, causing ``BlockOutOfRangeError``
    if the upstream has a limited block window.

    See :py:func:`get_safe_cached_latest_block_number` which uses this function.
    """
    if is_anvil(web3) and is_mainnet_fork(web3):
        return web3.eth.block_number
    return "latest"


class BlockNumberOutOfRange(Exception):
    """Raised when the RPC returns a block number that is impossibly far from the last known block.

    This typically happens when a fallback provider switches to a misconfigured
    endpoint or the RPC backend routes the request to the wrong chain after
    a transient error.
    """


#: Maximum allowed block number regression before we raise an error.
#: If the new block number is more than this many blocks behind the
#: previously observed value we assume the RPC is returning data for
#: the wrong chain.
MAX_BLOCK_REGRESSION = 10_000

#: Tracks the last known good block number per Web3 instance.
#: Uses WeakKeyDictionary so entries are automatically removed when the
#: Web3 instance is garbage collected, preventing stale id() reuse.
_last_known_block: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def get_almost_latest_block_number(web3: Web3) -> int:
    """Get the latest block number with workarounds for low quality JSON-RPC service providers.

    Use this method instead of ``web3.eth.block_number``.

    Because low quality providers may lose the block of this block number
    on the subsequent API calls, we add some number of delay
    or confirmations to the chain tip, specified by :py:func:`get_block_tip_latency`.

    Includes a monotonicity safety check: if the block number drops by more
    than :py:data:`MAX_BLOCK_REGRESSION` blocks compared to the last observed
    value, raises :py:class:`BlockNumberOutOfRange`.  This catches scenarios
    where the RPC provider silently starts returning data for the wrong chain
    after a failover.

    Example:

    .. code-block:: python

        from eth_defi.provider.broken_provider import get_almost_latest_block_number

        # We cannot query the chain head on Ankr or LlamaNodes,
        # so get the almost head
        if not block_number:
            block_number = get_almost_latest_block_number(web3)

        timestamp = fetch_block_timestamp(web3, block_number)

        token = fetch_erc20_details(web3, asset.address)
        amount = token.fetch_balance_of(address, block_identifier=block_number)

    :raises BlockNumberOutOfRange:
        If the block number regresses by more than :py:data:`MAX_BLOCK_REGRESSION`.
    """
    block_number = max(1, web3.eth.block_number - get_block_tip_latency(web3))

    last_known = _last_known_block.get(web3)
    if last_known is not None:
        regression = last_known - block_number
        if regression > MAX_BLOCK_REGRESSION:
            raise BlockNumberOutOfRange(f"eth_blockNumber returned {block_number}, but last known block was {last_known} (regression of {regression} blocks, max allowed {MAX_BLOCK_REGRESSION}). The RPC provider may have switched to the wrong chain after a failover.")

    _last_known_block[web3] = block_number
    return block_number


#: Chain id
_latest_delayed_block_number_cache = {}


def get_safe_cached_latest_block_number(
    web3: Web3,
    chain_id: int,
    blocks=1000,
    cache_duration: int = 3600,
) -> BlockIdentifier:
    """Reuse a delayed numeric head within the configured cache lifetime.

    Vault metadata and reader preparation use this helper to avoid repeating
    eth_blockNumber while staying behind a provider's not-yet-queryable head.
    Cache hits avoid that head request; a miss fetches it, and node-kind
    detection may also make a request. Anvil forks bypass the shared head cache
    so a mainnet observation cannot move a test beyond its fixed fork block.

    Work around an observed upstream block-availability error:

    .. code-block:: none

        {'message': 'upstream does not have the requested block yet', 'code': -32603}

    Some upstreams reject current-head contract calls while accepting a nearby
    numeric block. HyperEVM uses a connection-local cache capped at five seconds
    and a delay capped at ten blocks because HyperCore execution has a short
    current-state window. Other chains retain the configured cache and delay.

    :param web3:
        Connection used for node detection and head requests.

    :param chain_id:
        Chain id to use as part of the cache key

    :param blocks:
        Number of blocks to subtract from the latest block

    :param cache_duration:
        Number of seconds to cache the result

    :return:
        Latest block number minus `blocks`.

        May return "latest" for special configs like unit tests.

    """
    assert isinstance(chain_id, int), f"Expected int chain_id, got {type(chain_id)}"

    # Always check Anvil first - Anvil forks must never use cached block numbers
    # from previous non-Anvil tests running in the same pytest session,
    # as the cache is keyed by chain_id and a prior mainnet test could have
    # cached a block number that's beyond the Anvil fork point
    if is_anvil(web3):
        return get_fork_safe_latest_block(web3)

    now = time.time()

    # HyperCore-dependent reads have a short execution window. The generic
    # one-hour/1,000-block delay is unsuitable for chain 999 metadata.
    if chain_id == 999:
        blocks = min(blocks, 10)
        cache_duration = min(cache_duration, 5)

    if chain_id == 999:
        observation = getattr(web3, "_eth_defi_safe_head_cache", None)
        cached = observation[2:] if observation is not None and observation[:2] == (web3.provider, blocks) else None
    else:
        cached = _latest_delayed_block_number_cache.get(chain_id)
    if cached is not None:
        cached_block, cached_time = cached
        if now - cached_time < cache_duration:
            return cached_block

    latest_block = web3.eth.block_number
    safe_block = max(1, latest_block - blocks)

    if chain_id == 999:
        web3._eth_defi_safe_head_cache = (web3.provider, blocks, safe_block, now)
    else:
        _latest_delayed_block_number_cache[chain_id] = (safe_block, now)

    return safe_block


def verify_rpc_provider_capabilities(rpc_url: str, chain_name: str) -> tuple[str, int]:
    """Verify configured RPC providers and filter out broken ones.

    Parses the space-separated multi-RPC configuration line and tests each
    endpoint individually. On archive-capable chains, checks that each provider
    can serve a balance lookup at both block 1 and the latest block. This is a
    preflight check, not proof that every historical contract call is supported.
    Monad has no archive-complete historical state, so it checks only current-state
    availability and leaves the retained historical-state boundary to the vault
    price scanner. Broken providers are logged at ERROR level and filtered out;
    the scan continues with working providers only.

    :param rpc_url: RPC URL configuration line (may contain space-separated fallbacks, ``mev+`` prefixed endpoints are skipped)
    :param chain_name: Chain name for logging and Monad-specific verification
    :return: Tuple of (filtered RPC URL with only working providers, latest block number)
    :raises RuntimeError: If all providers fail verification
    """
    # Local import to avoid circular dependency (multi_provider imports from broken_provider)
    from eth_defi.provider.multi_provider import create_multi_provider_web3

    zero_address = "0x0000000000000000000000000000000000000000"
    is_monad = chain_name.casefold() == MONAD_CHAIN_NAME
    verification_label = "current-state RPC" if is_monad else "archive node"

    # Preserve mev+ transact-only endpoints as-is
    all_parts = [url.strip() for url in rpc_url.split() if url.strip()]
    mev_endpoints = [url for url in all_parts if url.startswith("mev+")]
    endpoints = [url for url in all_parts if not url.startswith("mev+")]

    if not endpoints:
        raise RuntimeError(f"{chain_name}: No call endpoints found in RPC configuration")

    working = []  # (endpoint_url, domain, latest_block)
    # Store only the redacted provider domain and a bounded failure category.
    # The same values are later included in the raised all-providers-failed
    # error, so retaining ``str(exception)`` here would leak it even if the
    # immediate log statement were redacted.
    faulty = []  # (domain, failure_mode, response_headers, latest_block)
    first_latest_block = None

    for endpoint in endpoints:
        domain = get_url_domain(endpoint)
        step = "connecting"
        latest_block = None
        try:
            web3 = create_multi_provider_web3(endpoint, retries=2)

            # Check latest block
            step = "eth_blockNumber()"
            latest_block = web3.eth.block_number
            if first_latest_block is None:
                first_latest_block = latest_block

            if not is_monad:
                # Check block 1 (archive node test).
                step = f"eth_getBalance({zero_address}, block=1)"
                web3.eth.get_balance(zero_address, block_identifier=1)

            # Check latest block is queryable
            step = f"eth_getBalance({zero_address}, block={latest_block:,})"
            web3.eth.get_balance(zero_address, block_identifier=latest_block)

            working.append((endpoint, domain, latest_block))
            logger.info(
                "%s: Provider %s passed %s check (latest block %s)",
                chain_name,
                domain,
                verification_label,
                f"{latest_block:,}",
            )
        except Exception as e:
            headers = get_last_headers()

            # Never log or retain the raw provider exception here. Requests,
            # Web3 and provider-specific errors commonly include the complete
            # request URL. Private RPC services often put API credentials in a
            # path segment or query parameter; the Arc Goldsky URL derived by
            # ``scan-arc-vaults.py`` is one concrete example. This preflight
            # writes to both the console and persistent scanner logs, so a
            # transient connection or HTTP failure could otherwise persist the
            # credential long after the failed run.
            #
            # Keep the operationally useful, non-secret parts instead: the
            # redacted domain, failed JSON-RPC step, last observed block and a
            # normalised failure category. The category is also stored in
            # ``faulty`` below so the final ``RuntimeError`` remains safe for
            # callers that log or serialise its message.
            failure_mode = classify_rpc_failure(e).value
            faulty.append((domain, failure_mode, headers, latest_block))
            logger.error(
                "%s: Provider %s failed %s check at step %s (block number %s): failure_mode=%s\nHTTP response headers: %s",
                chain_name,
                domain,
                verification_label,
                step,
                f"{latest_block:,}" if latest_block is not None else "unknown",
                failure_mode,
                pformat(headers),
            )

    if not working:
        faulty_str = ", ".join(f"{d} (block {b:,}, failure_mode={err})" if b is not None else f"{d} (failure_mode={err})" for d, err, _h, b in faulty)
        raise RuntimeError(f"{chain_name}: All {len(endpoints)} RPC providers failed {verification_label} verification. Faulty: [{faulty_str}].")

    if faulty:
        faulty_domains = ", ".join(d for d, _, _, _ in faulty)
        working_domains = ", ".join(d for _, d, _ in working)
        logger.error(
            "%s: %d/%d RPC providers failed verification and were filtered out. Faulty: [%s]. Continuing with: [%s]",
            chain_name,
            len(faulty),
            len(endpoints),
            faulty_domains,
            working_domains,
        )
    else:
        logger.info(
            "%s: All %d RPC providers passed %s verification",
            chain_name,
            len(working),
            verification_label,
        )

    # Reconstruct the RPC URL with only working call endpoints + preserved mev+ endpoints
    filtered_parts = [url for url, _, _ in working] + mev_endpoints
    filtered_rpc_url = " ".join(filtered_parts)

    return filtered_rpc_url, first_latest_block


#: Compatibility alias. Capability checks are chain-specific and do not imply
#: archive-complete Monad state or arbitrary historical contract-read support.
verify_archive_node = verify_rpc_provider_capabilities
