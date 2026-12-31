"""Onchain catalogue for GMX V2 GM and GLV share tokens.

GMX market tokens and GLV tokens are ERC-20 shares, but not ERC-4626 vaults.
They must therefore be enumerated from GMX's Reader contracts rather than the
generic Deposit-event discovery path.  This module is deliberately limited to
current catalogue facts; historical first-usable-block evidence and historical
valuation are separate stages.

The contract interfaces follow GMX's canonical `Reader.sol
<https://github.com/gmx-io/gmx-synthetics/blob/main/contracts/reader/Reader.sol>`__
and `GlvReader.sol
<https://github.com/gmx-io/gmx-synthetics/blob/main/contracts/reader/GlvReader.sol>`__
implementations.
"""

import logging
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import batched

from eth_abi.exceptions import DecodingError
from eth_typing import BlockIdentifier, HexAddress
from eth_utils import to_checksum_address
from web3 import Web3
from web3.contract.contract import Contract, ContractFunction

from eth_defi.abi import decode_function_output
from eth_defi.event_reader.multicall_batcher import MULTICALL_DEPLOY_ADDRESS, EncodedCall, MulticallStateProblem, get_multicall_batch_size_from_env, get_multicall_block_number, get_multicall_contract
from eth_defi.gmx.contracts import get_contract_addresses, get_datastore_contract, get_glv_reader_contract, get_reader_contract
from eth_defi.gmx.core.abi_named import reader_named_output
from eth_defi.gmx.keys import is_glv_market_disabled_key, is_market_disabled_key
from eth_defi.token import fetch_erc20_details

logger = logging.getLogger(__name__)

#: Arbitrum One is the reviewed deployment for catalogue Multicall.
GMX_CATALOGUE_MULTICALL_CHAIN_ID = 42161

#: Byte length of a single ABI-encoded boolean or uint256.
CATALOGUE_ABI_WORD_SIZE = 32


#: Supported GMX V2 vault-catalogue deployments by EVM chain ID.
GMX_CHAIN_NAMES_BY_ID: dict[int, str] = {
    42161: "arbitrum",
    43114: "avalanche",
}


@dataclass(slots=True, frozen=True)
class GMXVaultProduct:
    """Current onchain identity and composition of one GMX V2 share token.

    The catalogue synchroniser converts this protocol-native description into
    a common vault metadata row without losing GM/GLV composition details.
    """

    #: EVM chain where the product is deployed.
    chain_id: int

    #: GM market-token or GLV share-token address.
    token_address: HexAddress

    #: ``"gm"`` for a market token or ``"glv"`` for a multi-market share.
    product_type: str

    #: ERC-20 share-token symbol.
    symbol: str

    #: ERC-20 share-token name.
    name: str

    #: ERC-20 share-token decimals.
    decimals: int

    #: GM market, index, long and short addresses, or GLV share, long, short
    #: and supported GM market addresses.
    component_addresses: tuple[HexAddress, ...]

    #: GMX long and short token addresses accepted for this product.
    accepted_deposit_tokens: tuple[HexAddress, ...]

    #: Current GMX DataStore status. Disabled products remain present so later
    #: metadata synchronisation does not orphan historical rows.
    is_enabled: bool


def can_batch_gmx_catalogue_reads(chain_id: int, block_identifier: BlockIdentifier) -> bool:
    """Check that the GMX catalogue can use Multicall at the requested block.

    :param chain_id: Chain ID of the catalogue connection.
    :param block_identifier: Requested catalogue block number, hash or tag.
    :return: Whether this is a fixed Arbitrum block with Multicall deployed.
    """
    if chain_id != GMX_CATALOGUE_MULTICALL_CHAIN_ID or type(block_identifier) is not int:
        return False
    deployed_at = get_multicall_block_number(chain_id)
    return deployed_at is not None and block_identifier >= deployed_at


def fetch_gmx_catalogue_multicall(web3: Web3, calls: Sequence[ContractFunction], block_number: int) -> list[bool | int | None]:
    """Read fixed-width catalogue inputs through bounded Multicall requests.

    Only used on Arbitrum at a numeric block where Multicall is deployed.
    The RPC block selects the Arbitrum L2 state; the block number in the
    aggregate response is the L1 block and cannot validate that selection.

    :param web3: Same connection used for the pinned catalogue reads.
    :param calls: ABI-backed functions returning a single boolean or uint256.
    :param block_number: Numeric Arbitrum L2 source block.
    :return: Ordered decoded values, with absent values for failed subcalls.
    :raises MulticallStateProblem: If an aggregate has an unexpected length.
    """
    if not calls:
        return []

    batch_size = get_multicall_batch_size_from_env()
    multicall = get_multicall_contract(web3, address=MULTICALL_DEPLOY_ADDRESS)
    values = []
    for batch in batched(calls, batch_size):
        encoded = [EncodedCall.from_contract_call(call) for call in batch]
        targets = [(call.address, call.data) for call in encoded]
        _, _, outputs = multicall.functions.tryBlockAndAggregate(False, targets).call(block_identifier=block_number)
        # A truncated aggregate cannot identify which input is missing. Abort
        # rather than attribute a result to the wrong product or fan out reads.
        if len(outputs) != len(batch):
            raise MulticallStateProblem(f"GMX catalogue Multicall returned {len(outputs)} results for {len(batch)} calls at block {block_number}")

        for call, (success, data) in zip(batch, outputs, strict=True):
            value = None
            if success and len(data) == CATALOGUE_ABI_WORD_SIZE:
                try:
                    (value,) = decode_function_output(call, data)
                except DecodingError:
                    # An invalid ABI word (for example bool(2)) only affects
                    # this subcall. Its caller will use the direct read.
                    pass
            values.append(value)

    missing = values.count(None)
    logger.log(
        logging.WARNING if missing else logging.INFO,
        "GMX catalogue batch chain=%d block=%d method=%s subcalls=%d usable=%d direct_fallbacks=%d",
        GMX_CATALOGUE_MULTICALL_CHAIN_ID,
        block_number,
        calls[0].fn_name,
        len(values),
        len(values) - missing,
        missing,
    )
    return values


def _fetch_paginated_reader_items(reader_call: Callable[[int, int], ContractFunction], *, page_size: int, block_identifier: BlockIdentifier) -> Iterator[tuple]:
    """Yield every item returned by one GMX Reader pagination function.

    :param reader_call:
        Contract-function factory accepting ``(start, end)`` indices.
    :param page_size:
        Positive maximum number of products requested in one call.
    :param block_identifier:
        Block at which the catalogue is read.
    :return:
        Reader items in their onchain order.
    """
    assert page_size > 0, f"Invalid page size: {page_size}"

    start = 0
    while True:
        page = reader_call(start, start + page_size).call(block_identifier=block_identifier)
        if not page:
            return

        yield from page
        if len(page) < page_size:
            return
        start += page_size


def _fetch_token_metadata(web3: Web3, chain_id: int, token_address: HexAddress, token_cache: dict | None) -> tuple[str, str, int]:
    """Fetch the small ERC-20 metadata subset required for a vault row.

    :param web3:
        Web3 connection for the product chain.
    :param chain_id:
        Product chain ID, passed to the shared token cache.
    :param token_address:
        GM or GLV share-token address.
    :param token_cache:
        Optional shared token-details cache.
    :return:
        Share-token symbol, name and decimals.
    """
    token = fetch_erc20_details(
        web3,
        token_address,
        chain_id=chain_id,
        cache=token_cache,
        cause_diagnostics_message="Enumerating GMX V2 vault products",
    )
    return token.symbol, token.name, token.decimals


def _fetch_market_enabled(datastore: Contract, market_address: HexAddress, block_identifier: BlockIdentifier) -> bool:
    """Read the current enablement flag for one GM market token.

    :param datastore:
        GMX DataStore contract.
    :param market_address:
        GM market-token address.
    :param block_identifier:
        Block at which the catalogue is read.
    :return:
        ``True`` when GMX has not disabled the market.
    """
    return not datastore.functions.getBool(is_market_disabled_key(market_address)).call(block_identifier=block_identifier)


def _fetch_glv_enabled(datastore: Contract, glv_address: HexAddress, markets: tuple[HexAddress, ...], block_identifier: BlockIdentifier) -> bool:
    """Determine whether a GLV has at least one currently enabled market.

    :param datastore:
        GMX DataStore contract.
    :param glv_address:
        GLV token address.
    :param markets:
        Current GLV-supported GM market tokens.
    :param block_identifier:
        Block at which the catalogue is read.
    :return:
        ``True`` when at least one supported market is enabled for the GLV.
    """
    return any(not datastore.functions.getBool(is_glv_market_disabled_key(glv_address, market_address)).call(block_identifier=block_identifier) for market_address in markets)


def _fetch_gm_products(
    *,
    web3: Web3,
    chain_id: int,
    datastore: Contract,
    reader: Contract,
    datastore_address: HexAddress,
    page_size: int,
    block_identifier: BlockIdentifier,
    token_cache: dict | None,
) -> Iterator[GMXVaultProduct]:
    """Yield GM market-token products from a paginated GMX Reader.

    :param web3:
        Web3 connection for the product chain.
    :param chain_id:
        Product chain ID.
    :param datastore:
        GMX DataStore contract.
    :param reader:
        GMX SyntheticsReader contract.
    :param datastore_address:
        Address accepted by the Reader.
    :param page_size:
        Positive Reader page size.
    :param block_identifier:
        Block at which the catalogue is read.
    :param token_cache:
        Optional shared token-details cache.
    :return:
        Every GM market-token product, including disabled markets.
    """

    def market_call(start: int, end: int) -> ContractFunction:
        """Build one page request for the SyntheticsReader."""
        return reader.functions.getMarkets(datastore_address, start, end)

    raw_markets = _fetch_paginated_reader_items(market_call, page_size=page_size, block_identifier=block_identifier)
    markets: Iterable[dict] = (reader_named_output([raw_market], "getMarkets")[0] for raw_market in raw_markets)
    disabled_flags = {}
    if can_batch_gmx_catalogue_reads(chain_id, block_identifier):
        markets = tuple(markets)
        market_addresses = [to_checksum_address(market["marketToken"]) for market in markets]
        calls = [datastore.functions.getBool(is_market_disabled_key(address)) for address in market_addresses]
        disabled_flags = dict(zip(market_addresses, fetch_gmx_catalogue_multicall(web3, calls, block_identifier), strict=True))

    for named_market in markets:
        market_address = to_checksum_address(named_market["marketToken"])
        index_token = to_checksum_address(named_market["indexToken"])
        long_token = to_checksum_address(named_market["longToken"])
        short_token = to_checksum_address(named_market["shortToken"])
        symbol, name, decimals = _fetch_token_metadata(web3, chain_id, market_address, token_cache)
        disabled = disabled_flags.get(market_address)
        enabled = _fetch_market_enabled(datastore, market_address, block_identifier) if disabled is None else not disabled
        yield GMXVaultProduct(
            chain_id=chain_id,
            token_address=market_address,
            product_type="gm",
            symbol=symbol,
            name=name,
            decimals=decimals,
            component_addresses=(market_address, index_token, long_token, short_token),
            accepted_deposit_tokens=(long_token, short_token),
            is_enabled=enabled,
        )


def _fetch_glv_products(
    *,
    web3: Web3,
    chain_id: int,
    datastore: Contract,
    glv_reader: Contract,
    datastore_address: HexAddress,
    page_size: int,
    block_identifier: BlockIdentifier,
    token_cache: dict | None,
) -> Iterator[GMXVaultProduct]:
    """Yield GLV products from a paginated GMX GlvReader.

    :param web3:
        Web3 connection for the product chain.
    :param chain_id:
        Product chain ID.
    :param datastore:
        GMX DataStore contract.
    :param glv_reader:
        GMX GlvReader contract.
    :param datastore_address:
        Address accepted by the GlvReader.
    :param page_size:
        Positive Reader page size.
    :param block_identifier:
        Block at which the catalogue is read.
    :param token_cache:
        Optional shared token-details cache.
    :return:
        Every GLV product, including products without enabled constituent markets.
    """

    def glv_call(start: int, end: int) -> ContractFunction:
        """Build one page request for the GlvReader."""
        return glv_reader.functions.getGlvInfoList(datastore_address, start, end)

    for raw_glv_info in _fetch_paginated_reader_items(glv_call, page_size=page_size, block_identifier=block_identifier):
        raw_glv, raw_markets = raw_glv_info
        glv_address, long_token, short_token = (to_checksum_address(address) for address in raw_glv)
        markets = tuple(to_checksum_address(address) for address in raw_markets)
        symbol, name, decimals = _fetch_token_metadata(web3, chain_id, glv_address, token_cache)
        yield GMXVaultProduct(
            chain_id=chain_id,
            token_address=glv_address,
            product_type="glv",
            symbol=symbol,
            name=name,
            decimals=decimals,
            component_addresses=(glv_address, long_token, short_token, *markets),
            accepted_deposit_tokens=(long_token, short_token),
            is_enabled=_fetch_glv_enabled(datastore, glv_address, markets, block_identifier),
        )


def fetch_gmx_v2_vault_products(
    web3: Web3,
    *,
    page_size: int = 100,
    block_identifier: BlockIdentifier = "latest",
    token_cache: dict | None = None,
) -> Iterator[GMXVaultProduct]:
    """Enumerate GMX V2 GM and GLV share tokens from the current chain state.

    This uses the onchain Reader and GlvReader as the identity source. REST
    data is intentionally not consulted: API listing status is useful later as
    enrichment, but cannot be allowed to add or remove a vault identity.

    :param web3:
        Archive-capable Web3 connection to Arbitrum One or Avalanche.
    :param page_size:
        Positive Reader page size. The reader is paged instead of relying on
        today's market count or GLV count.
    :param block_identifier:
        Block at which all product facts are read.
    :param token_cache:
        Optional shared token-details cache.
    :return:
        GM products followed by GLV products, each retaining disabled entries.
    :raises ValueError:
        If the connected chain is not a supported GMX V2 deployment.
    """
    chain_id = web3.eth.chain_id
    try:
        chain_name = GMX_CHAIN_NAMES_BY_ID[chain_id]
    except KeyError:
        raise ValueError(f"GMX V2 vault catalogue is unsupported on chain {chain_id}") from None

    addresses = get_contract_addresses(chain_name)
    datastore = get_datastore_contract(web3, chain_name)
    reader = get_reader_contract(web3, chain_name)
    glv_reader = get_glv_reader_contract(web3, chain_name)

    logger.info("Enumerating GMX V2 GM and GLV products on %s", chain_name)
    yield from _fetch_gm_products(
        web3=web3,
        chain_id=chain_id,
        datastore=datastore,
        reader=reader,
        datastore_address=addresses.datastore,
        page_size=page_size,
        block_identifier=block_identifier,
        token_cache=token_cache,
    )
    yield from _fetch_glv_products(
        web3=web3,
        chain_id=chain_id,
        datastore=datastore,
        glv_reader=glv_reader,
        datastore_address=addresses.datastore,
        page_size=page_size,
        block_identifier=block_identifier,
        token_cache=token_cache,
    )
