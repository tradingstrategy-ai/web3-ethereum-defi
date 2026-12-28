"""ERC-20 token deployment and manipulation.

Deploy ERC-20 tokens to be used within your test suite.

`Read also unit test suite for tokens to see how ERC-20 can be manipulated in pytest <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/tests/test_token.py>`_.
"""

import datetime
import json
import logging
import os
import warnings
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from functools import cached_property
from pathlib import Path
from typing import Any, Iterable, Optional, TypeAlias, TypedDict, Union

import cachetools
from eth_abi.exceptions import DecodingError
from web3.contract.contract import ContractFunction, ContractFunctions

from eth_defi.compat import native_datetime_utc_now
from eth_defi.event_reader.conversion import convert_int256_bytes_to_int, convert_solidity_bytes_to_string
from eth_defi.event_reader.multicall_batcher import DEFAULT_MULTICALL_BATCH_SIZE, EncodedCall, EncodedCallResult, read_multicall_chunked
from eth_defi.event_reader.web3factory import Web3Factory
from eth_defi.provider.named import get_provider_name
from eth_defi.sqlite_cache import PersistentKeyValueStore

with warnings.catch_warnings():
    # DeprecationWarning: pkg_resources is deprecated as an API. See https://setuptools.pypa.io/en/latest/pkg_resources.html
    warnings.simplefilter("ignore")
    try:
        from eth_tester.exceptions import TransactionFailed
    except ImportError:
        # New Web3.py versions got rid of this?
        # Mock here
        class TransactionFailed(Exception):
            pass


from eth_typing import BlockIdentifier, HexAddress
from requests.exceptions import ReadTimeout
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

from eth_defi.abi import get_deployed_contract
from eth_defi.deploy import deploy_contract
from eth_defi.utils import sanitise_string

logger = logging.getLogger(__name__)

#: List of exceptions JSON-RPC provider can through when ERC-20 field look-up fails
#: TODO: Add exceptios from real HTTPS/WSS providers
#: `ValueError` is raised by Ganache
_call_missing_exceptions = (TransactionFailed, BadFunctionCallOutput, ValueError, ContractLogicError)

#: By default we cache 1024 token details using LRU in the process memory.
#:
#: For long-running batch jobs you probably want a persistent on-disk cache instead —
#: see :py:class:`TokenDiskCache`, which survives across process restarts and can be
#: warmed up with multicall.
#:
DEFAULT_TOKEN_CACHE = cachetools.LRUCache(1024)

#: ERC-20 address, 0x prefixed string
TokenAddress: TypeAlias = str


#: ERC-7528 address returned by vaults denominated in the chain's native asset.
NATIVE_ASSET_ADDRESS = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"


#: Reviewed native denominations, as name, symbol and decimals.
# The marker is shared across chains. The chain and the vault asset role
# together determine its denomination, independently of any ERC-20 cache.
# Monad incident: https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1915
_NATIVE_VAULT_DENOMINATIONS = {1: ("Ether", "ETH", 18), 143: ("Monad", "MON", 18), 999: ("Hyperliquid", "HYPE", 18)}


#: Ethereum Mellow deployments with reviewed native ETH valuation.
MELLOW_NATIVE_ETH_VAULTS = (
    HexAddress("0x277c6a642564a91ff78b008022d65683cee5ccc5"),
    HexAddress("0x6a37725ca7f4ce81c004c955f7280d5c704a249e"),
    HexAddress("0xdbc81b33a23375a90c8ba4039d5738cb6f56fe8d"),
)


def is_native_vault_denomination(chain_id: int, address: HexAddress | str, *, vault_address: HexAddress | None = None) -> bool:
    """Identify a supported ERC-7528 marker in the denomination role.

    Use this for the asset address returned by the vault. The marker has
    no ERC-20 methods. A wrapped native token has its own contract address.

    :param chain_id: EVM chain of the vault.
    :param address: Vault asset address.
    :param vault_address: Deployment identity for the reviewed Ethereum scope.
    :return: Whether the descriptor can be resolved without token RPCs.
    """
    if address.lower() != NATIVE_ASSET_ADDRESS:
        return False
    if chain_id == 1:
        return vault_address is not None and vault_address.lower() in MELLOW_NATIVE_ETH_VAULTS
    return chain_id in _NATIVE_VAULT_DENOMINATIONS


#: Addresses of wrapped native token (WETH9) of different chains
WRAPPED_NATIVE_TOKEN: dict[int, HexAddress | str] = {
    # Mainnet
    1: "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    # Base
    8453: "0x4200000000000000000000000000000000000006",
    # WBNB
    56: "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c",
    # WETH: Arbitrum
    42161: "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",
    # WAVAX
    43114: "0xB31f66AA3C1e785363F0875A1B74E27b85FD66c7",
    # WETH: Arbitrum Sepolia (Uniswap canonical)
    421614: "0x980B62Da83eFf3D4576C647993b0c1D7faf17c73",
    # WETH: Base Sepolia (OP Stack predeploy, same as Base mainnet)
    84532: "0x4200000000000000000000000000000000000006",
    # WETH: Derive (OP Stack, same as Base/Optimism)
    957: "0x4200000000000000000000000000000000000006",
    # WHYPE: HyperEVM
    999: "0x5555555555555555555555555555555555555555",
    # WHYPE: HyperEVM testnet (same address as mainnet)
    998: "0x5555555555555555555555555555555555555555",
    # WMON: Monad
    # https://docs.monad.xyz/developer-essentials/network-information
    143: "0x3bd359C1119dA7Da1D913D1C4D2B7c461115433A",
}

#: Addresses of USDC of different chains
USDC_NATIVE_TOKEN: dict[int, HexAddress | str] = {
    # OP Mainnet native USDC, Circle official contract directory.
    10: "0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85",
    # Mainnet
    1: "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    # Base
    8453: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    # Ava
    43114: "0xB97EF9Ef8734C71904D8002F8b6Bc66Dd9c48a6E",
    # Arbitrum
    42161: "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",
    # BNB
    # https://www.coingecko.com/en/coins/binance-bridged-usdc-bnb-smart-chain
    56: "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d",
    # Arbitrum Sepolia
    421614: "0x75faf114eafb1BDbe2F0316DF893fd58CE46AA4d",
    # Base Sepolia
    84532: "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
    # Ethereum Sepolia
    11155111: "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238",
    # Derive (Lyra L2)
    957: "0x6879287835A86F50f784313dBEd5E5cCC5bb8481",
    # HyperEVM
    999: "0xb88339CB7199b77E23DB6E890353E22632Ba630f",
    # HyperEVM testnet (6 decimals, actual testnet USDC)
    998: "0x2B3370eE501B4a559b57D449569354196457D8Ab",
    # Monad
    # https://developers.circle.com/stablecoins/usdc-contract-addresses
    143: "0x754704Bc059F8C67012fEd69BC8A327a5aafb603",
}

#: Bridged USDC of different chains
BRIDGED_USDC_TOKEN: dict[int, HexAddress | str] = {
    # Arbitrum
    42161: "0xff970a61a04b1ca14834a43f5de4533ebddb5cc8",
}


#: Used in fork testing
USDC_WHALE: dict[int, HexAddress | str] = {
    # Ethereum
    # https://etherscan.io/token/0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48#balances
    1: "0x37305B1cD40574E4C5Ce33f8e8306Be057fD7341",
    # Base
    #
    8453: "0x40EbC1Ac8d4Fedd2E144b75fe9C0420BE82750c6",
    # Arbitrum
    # Coinbase 10
    # https://arbiscan.io/token/0xaf88d065e77c8cc2239327c5edb3a432268e5831#balances
    42161: "0x3DD1D15b3c78d6aCFD75a254e857Cbe5b9fF0aF2",
    # To find large holder accounts, use polygonscan <https://polygonscan.com/token/0x2791bca1f2de4661ed88a30c99a7a9449aa84174#balances>
    # Monad
    # RWA Backed Lending by Valos vault — large USDC holder
    143: "0x8d3f9f9eb2f5e8b48efbb4074440d1e2a34bc365",
}

# Bridged USDC.e
# Used in fork testing
USDCE_WHALE: dict[int, HexAddress | str] = {
    # To find large holder accounts, use polygonscan <https://polygonscan.com/token/0x2791bca1f2de4661ed88a30c99a7a9449aa84174#balances>
    #
    # 137: "0x611f7bF868a6212f871e89F7e44684045DdFB09d",
    # Okex https://intel.arkm.com/explorer/token/bridged-usdc-polygon-pos-bridge
    137: "0x343d752bB710c5575E417edB3F9FA06241A4749A",
}

#: Used in fork testing
USDT_WHALE: dict[int, HexAddress | str] = {
    # BNB Chain
    # https://bscscan.com/token/0x55d398326f99059ff775485246999027b3197955#balances
    56: Web3.to_checksum_address("0x128463A60784c4D3f46c23Af3f65Ed859Ba87974"),
    # Arbitrum
    # https://arbiscan.io/token/0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9#balances
    42161: "0x9E36CB86a159d479cEd94Fa05036f235Ac40E1d5",
}

#: Addresses USDT Tether of different chains
USDT_NATIVE_TOKEN: dict[int, HexAddress] = {
    # Mainnet
    1: "0xdAC17F958D2ee523a2206206994597C13D831ec7",
    56: "0x55d398326f99059fF775485246999027B3197955",
    # Avalanche USDT.E
    43114: "0x9702230A8Ea53601f5cD2dc00fDBc13d4dF4A8c7",
    # Arbitrum
    42161: "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9",
}


#: Sky (MakerDAO) new tokens
SUSDS_NATIVE_TOKEN: dict[int, HexAddress] = {
    # Base
    8453: "0x5875eEE11Cf8398102FdAd704C9E96607675467a",
}

#: Berachain
#: 0xFCBD14DC51f0A4d49d5E53C2E0950e0bC26d0Dce
#: https://docs.berachain.com/learn/pol/tokens/honey
HONEY_NATIVE_TOKEN: dict[int, HexAddress] = {
    # Berachain
    80094: "0xFCBD14DC51f0A4d49d5E53C2E0950e0bC26d0Dce",
}


# Re-export stablecoin classification from dedicated module for backward compatibility.
# The actual data now lives in YAML files under eth_defi/data/stablecoins/.
from eth_defi.stablecoin_metadata import (  # noqa: E402
    ALL_STABLECOIN_LIKE as ALL_STABLECOIN_LIKE,
)
from eth_defi.stablecoin_metadata import (
    STABLECOIN_LIKE as STABLECOIN_LIKE,
)
from eth_defi.stablecoin_metadata import (
    WRAPPED_STABLECOIN_LIKE as WRAPPED_STABLECOIN_LIKE,
)
from eth_defi.stablecoin_metadata import (
    YIELD_BEARING_STABLES as YIELD_BEARING_STABLES,
)
from eth_defi.stablecoin_metadata import (
    StablecoinInfo as StablecoinInfo,
)
from eth_defi.stablecoin_metadata import (
    is_stablecoin_like as is_stablecoin_like,
)
from eth_defi.stablecoin_metadata import (
    load_all_stablecoin_metadata as load_all_stablecoin_metadata,
)
from eth_defi.stablecoin_metadata import (
    normalise_token_symbol as normalise_token_symbol,
)

#: Some test accounts with funded USDC for Anvil mainnet forking
#:
#: TBD: In theory we can find ERC-20 balance slots and write value there with Anvil, but
#: it is difficult to do reliably.
LARGE_USDC_HOLDERS = {
    # Arbitrum
    42161: "0xaf88d065e77c8cC2239327C5EDb3A432268e5831",
    # Ave
    43114: "0x9f8c163cBA728e99993ABe7495F06c0A3c8Ac8b9",
    # Base
    # Bybits hot wallet
    # https://basescan.org/token/0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913
    8453: "0xBaeD383EDE0e5d9d72430661f3285DAa77E9439F",
}


@dataclass(frozen=True, slots=True)
class DummyPickledContract:
    """Contract placeholder making contract references pickable"""

    address: str


@dataclass
class TokenDetails:
    """ERC-20 token Python presentation.

    - A helper class to work with ERC-20 tokens.

    - Read on-chain data, deal with token value decimal conversions.

    - Any field can be ``None`` for non-well-formed tokens.

    - Supports one-way pickling

    - Don't construct directly, use :py:func:`fetch_erc20_details` to read data onchain, with optional caching

    Example how to get USDC details on Polygon:

    .. code-block:: python

        usdc = fetch_erc20_details(web3, "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174")  # USDC on Polygon
        formatted = f"Token {usdc.name} ({usdc.symbol}) at {usdc.address} on chain {usdc.chain_id}"
        assert formatted == "Token USD Coin (PoS) (USDC) at 0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174 on chain 137"
    """

    #: The underlying ERC-20 contract proxy class instance
    contract: Contract

    #: Token name e.g. ``USD Circle``
    name: Optional[str] = None

    #: Token symbol e.g. ``USDC``
    symbol: Optional[str] = None

    #: Token supply as raw units
    total_supply: Optional[int] = None

    #: Number of decimals
    decimals: Optional[int] = None

    #: Extra metadata, e.g. related to caching this result
    extra_data: dict[str, Any] = field(default_factory=dict)

    def __eq__(self, other):
        """Token is the same if it's on the same chain and has the same contract address."""
        assert isinstance(other, TokenDetails)
        return (self.contract.address == other.contract.address) and (self.chain_id == other.chain_id)

    def __hash__(self):
        """Token hash."""
        return hash((self.chain_id, self.contract.address))

    def __repr__(self):
        return f"<{self.name} ({self.symbol}) at {self.contract.address}, {self.decimals} decimals, on chain {self.chain_id}>"

    def __getstate__(self):
        """Contract cannot be pickled."""
        state = self.__dict__.copy()
        state["contract"] = DummyPickledContract(address=self.contract.address)
        return state

    def __setstate__(self, state):
        """Contract cannot be pickled."""
        self.__dict__.update(state)

    @cached_property
    def chain_id(self) -> int:
        """The EVM chain id where this token lives."""
        return self.contract.w3.eth.chain_id

    @cached_property
    def address(self) -> HexAddress:
        """The address of this token.

        See also :py:meth:`address_lower`.
        """
        return self.contract.address

    @cached_property
    def address_lower(self) -> HexAddress:
        """The address of this token.

        Always lowercase.
        """
        return self.contract.address.lower()

    @property
    def functions(self) -> ContractFunctions:
        """Alias for underlying Web3 contract method"""
        return self.contract.functions

    def convert_to_decimals(self, raw_amount: int) -> Decimal:
        """Convert integer token units without rounding a large balance.

        Temporarily use enough Decimal precision for every input digit. This
        preserves the balance when converted back to integer units, even if the
        caller uses a lower precision. The caller's precision is unchanged.

        :param raw_amount: Balance in the token's smallest integer units.
        :return: Token amount scaled by this token's decimal places.

        Example:

        .. code-block:: python

            details = fetch_erc20_details(web3, token_address)
            # The smallest unit depends on this token's decimal places.
            assert details.convert_to_decimals(1) == Decimal(1) / 10**details.decimals

        """
        assert type(raw_amount) == int, f"Got {type(raw_amount)}, expected int: {raw_amount}"
        with localcontext() as context:
            context.prec = max(context.prec, len(str(abs(raw_amount))))
            return Decimal(raw_amount) / Decimal(10**self.decimals)

    def convert_to_raw(self, decimal_amount: Decimal) -> int:
        """Convert a token amount to integer units, preserving Decimal precision.

        Increase local precision for Decimal inputs before scaling, so a large
        share balance cannot round up into a withdrawal larger than the balance.
        Fractions smaller than one token unit are truncated towards zero without
        changing the caller's precision. Other numeric types remain supported;
        float inputs can lose precision both before this call and during scaling.
        Use Decimal or integer inputs when quantities must remain exact.

        :param decimal_amount: Token amount; use Decimal to preserve exact digits.
        :return: Amount in the token's smallest integer units.

        Example:

        .. code-block:: python

            details = fetch_erc20_details(web3, token_address)
            # Convert 1.0 USDC to raw unit with 6 decimals
            assert details.convert_to_raw(1) == 1_000_000

        """
        if isinstance(decimal_amount, Decimal):
            with localcontext() as context:
                context.prec = max(context.prec, len(decimal_amount.as_tuple().digits))
                return int(decimal_amount * 10**self.decimals)
        return int(decimal_amount * 10**self.decimals)

    def fetch_balance_of(self, address: HexAddress | str, block_identifier="latest") -> Decimal:
        """Get an address token balance.

        :param block_identifier:
            A specific block to query if doing archive node historical queries

        :return:
            Converted to decimal using :py:meth:`convert_to_decimal`
        """
        address = Web3.to_checksum_address(address)
        raw_amount = self.contract.functions.balanceOf(address).call(block_identifier=block_identifier)
        return self.convert_to_decimals(raw_amount)

    def transfer(
        self,
        to: HexAddress | str,
        amount: Decimal,
    ) -> ContractFunction:
        """Prepare a ERC20.transfer() transaction with human-readable amount.

        Example:

        .. code-block:: python

            another_new_depositor = web3.eth.accounts[6]
            tx_hash = base_usdc.transfer(another_new_depositor, Decimal(500)).transact({"from": usdc_holder, "gas": 100_000})
            assert_transaction_success_with_explanation(web3, tx_hash)

        :return:
            Bound contract function you need to turn to a tx
        """
        assert isinstance(amount, Decimal), f"Give amounts in decimal, got {type(amount)}"
        to = Web3.to_checksum_address(to)
        raw_amount = self.convert_to_raw(amount)
        return self.contract.functions.transfer(to, raw_amount)

    def approve(
        self,
        to: HexAddress | str,
        amount: Decimal,
    ) -> ContractFunction:
        """Prepare a ERC20.approve() transaction with human-readable amount.

        Example:

        .. code-block:: python

            usdc_amount = Decimal(9.00)
            tx_hash = usdc.approve(vault.address, usdc_amount).transact({"from": depositor})
            assert_transaction_success_with_explanation(web3, tx_hash)

        :return:
            Bound contract function you need to turn to a tx
        """
        assert isinstance(amount, Decimal), f"Give amounts in decimal, got {type(amount)}"
        to = Web3.to_checksum_address(to)
        raw_amount = self.convert_to_raw(amount)
        return self.contract.functions.approve(to, raw_amount)

    def fetch_raw_balance_of(self, address: HexAddress | str, block_identifier="latest") -> Decimal:
        """Get an address token balance.

        :param block_identifier:
            A specific block to query if doing archive node historical queries

        :return:
            Raw token amount.
        """
        address = Web3.to_checksum_address(address)
        raw_amount = self.contract.functions.balanceOf(address).call(block_identifier=block_identifier)
        return raw_amount

    @staticmethod
    def generate_cache_key(chain_id: int, address: str) -> str:
        """Generate a cache key for this token.

        - Cached by (chain, address) as a string

        - Validate the inputs before generating the key

        - Address is always lowercase

        :return:
            Human reaadable {chain_id}-{address}
        """
        assert type(chain_id) == int, f"Bad chain id: {chain_id}"
        assert type(address) == str
        assert address.startswith("0x"), f"Bad token address: {address}"
        return f"{chain_id}-{address.lower()}"

    @classmethod
    def from_cache_entry(cls, contract: Contract, chain_id: int, entry: dict) -> "TokenDetails":
        """Bind cached ERC-20 metadata to the caller's Web3 connection.

        Both strict metadata reads and historical pricing use this conversion
        after checking the fields required by their own consumers. No network
        call is made and a missing optional field stays unknown.

        :param contract: ERC-20 contract for the cached address.
        :param chain_id: Chain namespace of the entry.
        :param entry: Decoded token cache record, owned by the caller.
        :return: Token with the same symbol overrides as a direct read.
        """
        # The Arbitrum bridge token reports USDC onchain. Preserve the
        # distinction from native USDC even when Multicall supplied the name.
        bridged_usdc = chain_id == 42161 and contract.address.lower() == BRIDGED_USDC_TOKEN[42161]
        return cls(contract, entry.get("name"), "USDC.e" if bridged_usdc else entry.get("symbol"), entry.get("supply"), entry["decimals"], extra_data={"cached": True})

    def export(self) -> dict:
        """Create a serialisable entry of this class.

        Removes web3 connection and such unserialisable data.

        :return:
            Python dict of exported data.
        """
        clone = dict(**self.__dict__)
        clone["address"] = self.address
        clone["chain"] = self.chain_id
        del clone["contract"]
        return clone

    def is_stablecoin_like(self) -> bool:
        """Smell test for stablecoins.

        - Symbol check for common stablecoins
        - Not immune to scams
        - For the list see :py:func:`is_stablecoin_like`

        :return:
            True if we think this could be a stablecoin.
        """
        return is_stablecoin_like(self.symbol)


class TokenDetailError(Exception):
    """Cannot extract token details for an ERC-20 token for some reason."""


def create_token(
    web3: Web3,
    deployer: str,
    name: str,
    symbol: str,
    supply: int,
    decimals: int = 18,
) -> Contract:
    """Deploys a new ERC-20 token on local dev, testnet or mainnet.

    - Uses `ERC20Mock <https://github.com/sushiswap/sushiswap/blob/canary/contracts/mocks/ERC20Mock.sol>`_ contract for the deployment.

    - Waits until the transaction has completed

    Example:

    .. code-block::

        # Deploys an ERC-20 token where 100,000 tokens are allocated ato the deployer address
        token = create_token(web3, deployer, "Hentai books token", "HENTAI", 100_000 * 10**18)
        print(f"Deployed token contract address is {token.address}")
        print(f"Deployer account {deployer} has {token.functions.balanceOf(user_1).call() / 10**18} tokens")

    Find more examples in :ref:`tutorials` and unit testing source code.

    :param web3:
        Web3 instance

    :param deployer:
        Deployer account as 0x address.

        Make sure this account has enough ETH or native token to cover the gas cost.

    :param name: Token name

    :param symbol: Token symbol

    :param supply: Token starting supply as raw units.

        E.g. ``500 * 10**18`` to have 500 tokens minted to the deployer
        at the start.

    :param decimals: How many decimals ERC-20 token values have

    :return:
        Instance to a deployed Web3 contract.
    """
    return deploy_contract(web3, "ERC20MockDecimals.json", deployer, name, symbol, supply, decimals)


def get_erc20_contract(
    web3: Web3,
    address: HexAddress,
    contract_name="ERC20MockDecimals.json",
) -> Contract:
    """Wrap address as ERC-20 standard interface."""
    return get_deployed_contract(web3, contract_name, address)


def fetch_erc20_details(
    web3: Web3,
    token_address: Union[HexAddress, str],
    max_str_length: int = 256,
    raise_on_error: bool = True,
    contract_name: str = "ERC20MockDecimals.json",
    cache: dict | None = DEFAULT_TOKEN_CACHE,
    chain_id: int | None = None,
    cause_diagnostics_message: str | None = None,
    native_vault_asset: bool = False,
    native_vault_address: HexAddress | None = None,
) -> TokenDetails:
    """Read token details from onchain data.

    Read the ERC-20 metadata through Web3 and sanitise token names and symbols.
    The optional native vault denomination uses the chain-defined HYPE units.

    .. note ::

        Always give ``chain_id`` when possible. Otherwise the caching of data is inefficient.

    Example:

    .. code-block:: python

        details = fetch_erc20_details(web3, token_address)
        assert details.name == "Hentai books token"
        assert details.decimals == 6

    :param web3:
        Web3 instance

    :param token_address:
        ERC-20 contract address or supported native denomination marker.

    :param max_str_length:
        For input sanitisation

    :param raise_on_error:
        Raise :py:class:`TokenDetailError` for missing ERC-20 metadata. Transport
        failures can also interrupt a read when this option is disabled.
        A strict read rechecks cached decimal scales that could come from a
        failed or capped lookup.

    :param contract_name:
        Contract ABI file to use.

        The default is ``ERC20MockDecimals.json``. For USDC use ``centre/FiatToken.json``.

    :param cache:
        Use this cache for cache token detail calls.

        The main purpose is to easily reduce JSON-RPC API call count.

        By default, we use LRU cache of 1024 entries.

        Set to ``None`` to disable the cache.

        Instance of :py:class:`cachetools.Cache`.
        See `cachetools documentation for details <https://cachetools.readthedocs.io/en/latest/#cachetools.LRUCache>`__.

    :param chain_id:
        Chain id hint for the cache.

        If not given do ``eth_chainId`` RPC call to figure out.

    :param cause_diagnostics_message:
        Log in Python logging subsystem why this fetch was done to debug RPC overuse.

    :param native_vault_asset:
        Permit a supported native marker as a valuation denomination.
        Its descriptor supplies units and identity only. Native transfers use
        the EVM balance, and ERC-20 methods do not exist at the marker address.
        See the `ERC-7528 native asset convention <https://eips.ethereum.org/EIPS/eip-7528>`__.

    :param native_vault_address:
        Vault identity for deployment-scoped native denomination support.

    :return:
        Sanitised token info
    """

    if not chain_id:
        chain_id_given = False
        chain_id = web3.eth.chain_id
    else:
        chain_id_given = True

    erc_20 = get_erc20_contract(web3, token_address, contract_name)
    if native_vault_asset and is_native_vault_denomination(chain_id, token_address, vault_address=native_vault_address):
        # Older scanners could cache zero decimals after an empty marker
        # response. Bypass that entry so metadata and price reads agree on
        # the 18-decimal native unit, including on the first scan after upgrade.
        # The contract object supplies the address for TokenDetails. This
        # branch uses no contract methods and leaves the ERC-20 cache alone.
        name, symbol, decimals = _NATIVE_VAULT_DENOMINATIONS[chain_id]
        token = TokenDetails(erc_20, name=name, symbol=symbol, decimals=decimals)
        # Reuse the already resolved chain when TokenDetails.export serialises
        # the descriptor. Exporting native metadata needs no extra chain RPC.
        token.chain_id = chain_id
        return token

    key = TokenDetails.generate_cache_key(chain_id, token_address)
    # The Arbitrum bridge token reports USDC onchain. Keep its established
    # display symbol on both direct reads and hits from Multicall warmup.
    bridged_usdc = chain_id == 42161 and token_address.lower() == BRIDGED_USDC_TOKEN[42161]

    if cache is not None:
        cached = cache.get(key)
        if raise_on_error and cached is not None:
            # A failed decimals() call could leave a zero in either cache
            # format. Older bulk entries have a chain_id, but direct entries
            # also stored this fallback and cannot be identified by that field.
            decimals = cached.get("decimals")
            verified_scale = cached.get("decimals_verified") is True
            unverified_zero = decimals == 0 and not verified_scale
            # Bulk warmup used 99 as a cap and could cache missing metadata
            # alongside a successful symbol. Preserve direct fallback for these
            # entries. Verified scales include a token's genuine zero or 99.
            bulk_entry = "chain_id" in cached
            possibly_capped = bulk_entry and decimals == 99 and not verified_scale
            incomplete_bulk = bulk_entry and (not cached.get("symbol") or not cached.get("name") or cached.get("supply") is None)
            if decimals is None or unverified_zero or possibly_capped or incomplete_bulk:
                # Read through the contract ABI. Keep the existing entry until
                # a successful read can replace it for all cache consumers.
                cached = None
        if cached is not None and not cached.get("symbol"):
            # A missing symbol can be a temporary RPC/contract-read failure.
            # Bound negative reuse so token metadata can recover without wiping
            # the shared cache; existing positive entries keep their old policy.
            checked_at = cached.get("checked_at")
            if checked_at is None or native_datetime_utc_now() - datetime.datetime.fromisoformat(checked_at) >= datetime.timedelta(days=1):
                cached = None
        if cached is not None:
            return TokenDetails.from_cache_entry(erc_20, chain_id, cached)

    logger.info(
        "Fetching uncached token, chain %s, address %s, chain id given: %s, reason: %s, token cache %s has %d entries",
        chain_id,
        token_address,
        chain_id_given,
        cause_diagnostics_message,
        cache.__class__.__name__,
        len(cache) if cache is not None else -1,
    )

    try:
        try:
            if bridged_usdc:
                symbol = "USDC.e"
            else:
                raw_resp = erc_20.functions.symbol().call()
                symbol = sanitise_string(raw_resp[0:max_str_length])
        except BadFunctionCallOutput as e:
            # ABI mismatch
            # MakerDAO f*** yeah
            # *** web3.exceptions.BadFunctionCallOutput: Could not decode contract function call to symbol() with return data: b'MKR\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00', output_types: ['string']
            msg = str(e)

            start = msg.find("b'") + 2
            end = msg.find("\\x00", start)
            if end != -1:
                value = msg[start:end]
                symbol = value
            else:
                raise

    except ReadTimeout as e:
        # Handle this specially because Anvil is piece of hanging shit
        # and we need to manually clean up these all the time
        provider_name = get_provider_name(web3.provider)
        raise TokenDetailError(f"Token {token_address} timeout reading on chain {chain_id}: {e}, provider {provider_name}") from e
    except _call_missing_exceptions as e:
        if raise_on_error:
            raise TokenDetailError(f"Token {token_address} missing symbol on chain {chain_id}: {e}") from e
        symbol = None
    except OverflowError:
        # OverflowError: Python int too large to convert to C ssize_t
        # Que?
        # Sai Stablecoin uses bytes32 instead of string for name and symbol information
        # https://etherscan.io/address/0x89d24a6b4ccb1b6faa2625fe562bdd9a23260359#readContract
        symbol = None

    try:
        name = sanitise_string(erc_20.functions.name().call()[0:max_str_length])
    except BadFunctionCallOutput as e:
        # ABI mismatch
        # MakerDAO f*** yeah
        # *** web3.exceptions.BadFunctionCallOutput: Could not decode contract function call to symbol() with return data: b'MKR\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00', output_types: ['string']
        msg = str(e)

        start = msg.find("b'") + 2
        end = msg.find("\\x00", start)
        if end != -1:
            value = msg[start:end]
            name = value
        else:
            if raise_on_error:
                raise
            else:
                name = None
    except _call_missing_exceptions as e:
        if raise_on_error:
            raise TokenDetailError(f"Token {token_address} missing name: {e}") from e
        name = None
    except OverflowError:
        # OverflowError: Python int too large to convert to C ssize_t
        # Que?
        # Sai Stablecoin uses bytes32 instead of string for name and symbol information
        # https://etherscan.io/address/0x89d24a6b4ccb1b6faa2625fe562bdd9a23260359#readContract
        name = None

    decimals_verified = True
    try:
        decimals = erc_20.functions.decimals().call()
    except _call_missing_exceptions as e:
        if raise_on_error:
            raise TokenDetailError(f"Token {token_address} missing decimals") from e
        # Permissive callers keep their historical fallback. Record how it
        # arose so a strict valuation does not interpret it as a real scale.
        decimals = 0
        decimals_verified = False

    try:
        supply = erc_20.functions.totalSupply().call()
    except _call_missing_exceptions as e:
        if raise_on_error:
            raise TokenDetailError(f"Token {token_address} missing totalSupply") from e
        supply = None

    token_details = TokenDetails(erc_20, name, symbol, supply, decimals, extra_data={"cached": False})
    if cache is not None:
        cache[key] = {
            "name": name,
            "symbol": symbol,
            "supply": supply,
            "decimals": decimals,
            "decimals_verified": decimals_verified,
            "checked_at": native_datetime_utc_now().isoformat(),
        }
    return token_details


def reset_default_token_cache():
    """Purge the cached token data.

    See :py:data:`DEFAULT_TOKEN_CACHE`
    """
    global DEFAULT_TOKEN_CACHE
    # Cache has a horrible API
    DEFAULT_TOKEN_CACHE.__dict__["_LRUCache__order"] = OrderedDict()
    DEFAULT_TOKEN_CACHE.__dict__["_Cache__currsize"] = 0
    DEFAULT_TOKEN_CACHE.__dict__["_Cache__data"] = dict()


def get_wrapped_native_token_address(chain_id: int):
    address = WRAPPED_NATIVE_TOKEN.get(chain_id)
    assert address, f"Chain id {chain_id} not found"
    return address


def get_chain_stablecoins(chain_id: int) -> set[TokenDetails]:
    """Get all good known stablecoins on a chain.

    :raise AssertionError:
        Chain has zero stablecoins configured
    """

    assert type(chain_id) is int

    tokens = set()
    usdc = USDC_NATIVE_TOKEN.get(chain_id)
    if usdc is not None:
        tokens.add(usdc)

    usdt = USDT_NATIVE_TOKEN.get(chain_id)
    if usdt is not None:
        tokens.add(usdt)

    susds = SUSDS_NATIVE_TOKEN.get(chain_id)
    if susds is not None:
        tokens.add(susds)

    honey = HONEY_NATIVE_TOKEN.get(chain_id)
    if honey is not None:
        tokens.add(honey)

    assert len(tokens) > 0, f"Zero known good stablecoins configured for chain {chain_id}"
    return tokens


def get_chain_known_quote_tokens(chain_id: int) -> set[TokenDetails]:
    """Get all good quote tokens on  chain."""
    pass


def get_weth_contract(web3: Web3, name: str = "1delta/IWETH9.json") -> Contract:
    """Get WETH9 contract for the chain

    - `See WETH9 contract <https://www.contractreader.io/contract/mainnet/0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2>`__
    - WETH9 is different contract with different functions on different chain

    :param web3:
        Web3 instance

    :param name:
        Alternative implementation.

    :return:
        WETH token details
    """
    chain_id = web3.eth.chain_id
    weth_address = get_wrapped_native_token_address(chain_id)
    return get_deployed_contract(
        web3,
        name,
        weth_address,
    )


class TokenCacheWarmupResult(TypedDict):
    """Metadata warmup counts; physical attempts come from RPCRequestStats."""

    #: Token records written, including negative metadata observations.
    tokens_read: int

    #: Legacy field name: encoded subcalls, not Multicall batches or RPC attempts.
    multicalls_done: int


class TokenDiskCache(PersistentKeyValueStore):
    """Token cache that stores tokens in disk.

    - Use with :py:func:`fetch_erc20_details`
    - For loading hundreds of tokens once
    - Shared across chains
    - Enable fast cache warmup with :py:meth:`load_token_details_with_multicall`
    - Persistent: Make sure subsequent batch jobs do not refetch token data over RPC as it is expensive
    - Store as a SQLite database

    Example:

    .. code-block:: python

        addresses = [
            "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",  # USDC
            "0x4200000000000000000000000000000000000006",  # WETH
            "0x50c5725949A6F0c72E6C4a641F24049A917DB0Cb",  # DAI
            "0x554a1283cecca5a46bc31c2b82d6702785fc72d9",  # UNI
        ]

        cache = TokenDiskCache(tmp_path / "disk_cache.sqlite")
        web3factory = MultiProviderWeb3Factory(JSON_RPC_BASE)
        web3 = web3factory()

        #
        # Do single token lookups against cache
        #
        token = fetch_erc20_details(
            web3,
            token_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
            chain_id=web3.eth.chain_id,
            cache=cache,
        )
        assert token.extra_data["cached"] == False
        assert len(cache) == 1
        # After one look up, we should have it cached
        token = fetch_erc20_details(
            web3,
            token_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
            chain_id=web3.eth.chain_id,
            cache=cache,
        )
        assert token.extra_data["cached"] == True
        cache.purge()

        #
        # Warm up multiple on dry cache
        #
        result = cache.load_token_details_with_multicall(
            chain_id=web3.eth.chain_id,
            web3factory=web3factory,
            addresses=addresses,
            max_workers=max_workers,
            display_progress=False,
        )
        assert result["tokens_read"] == 4
        assert "8453-0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913".lower() in cache
        assert "8453-0x4200000000000000000000000000000000000006".lower() in cache

        cache_data = cache["8453-0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913".lower()]
        assert cache_data["name"] == "USD Coin"
        assert cache_data["symbol"] == "USDC"
        assert cache_data["decimals"] == 6
        assert cache_data["supply"] > 1_000_000

        token = fetch_erc20_details(
            web3,
            token_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
            chain_id=web3.eth.chain_id,
            cache=cache,
        )
        assert token.extra_data["cached"] == True
    """

    DEFAULT_TOKEN_DISK_CACHE_PATH = Path.home() / ".tradingstrategy" / "cache" / "eth-defi-tokens.sqlite"

    def __init__(
        self,
        filename=DEFAULT_TOKEN_DISK_CACHE_PATH,
        max_str_length: int = 256,
    ):
        assert isinstance(filename, Path), f"We got {filename}"
        filename = filename.expanduser()
        dirname = filename.parent
        os.makedirs(dirname, exist_ok=True)
        self.max_str_length = max_str_length
        super().__init__(filename)

    def __repr__(self):
        return f"<TokenDiskCache file={self.filename} entries={len(self)}>"

    def encode_value(self, value: dict) -> Any:
        value["saved_at"] = native_datetime_utc_now().isoformat()
        return json.dumps(value)

    def decode_value(self, value: str) -> Any:
        return json.loads(value)

    def encode_multicalls(self, address: HexAddress) -> EncodedCall:
        """Generate multicalls for each token address"""

        symbol_call = EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="symbol()")[0:4],
            function="symbol",
            data=b"",
            extra_data=None,
        )
        yield symbol_call

        name_call = EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="name()")[0:4],
            function="name",
            data=b"",
            extra_data=None,
        )
        yield name_call

        decimals_call = EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="decimals()")[0:4],
            function="decimals",
            data=b"",
            extra_data=None,
        )
        yield decimals_call

        total_supply = EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="totalSupply()")[0:4],
            function="totalSupply",
            data=b"",
            extra_data=None,
        )
        yield total_supply

    def generate_calls(self, chain_id: int, addresses: list[HexAddress]) -> Iterable[EncodedCall]:
        """Encode metadata reads only for missing or expired negative entries.

        Bulk warmup follows the same daily negative retry policy as individual
        fetch_erc20_details calls. Timeless legacy negatives refresh once; valid
        positive metadata remains reusable across scanner phases and vaults.

        :param chain_id: Chain namespace of the shared token cache.
        :param addresses: Token contracts selected by the warmup caller.
        :return: Lazy encoded subcalls for entries that need a network read.
        """
        for address in addresses:
            cache_key = TokenDetails.generate_cache_key(chain_id, address)
            entry = self.get(cache_key)
            negative_expired = entry is not None and not entry.get("symbol") and (not entry.get("checked_at") or native_datetime_utc_now() - datetime.datetime.fromisoformat(entry["checked_at"]) >= datetime.timedelta(days=1))
            if entry is None or negative_expired:
                yield from self.encode_multicalls(address)
            else:
                logger.debug("Was already cached: %s", address)

    def create_cache_entry(self, call_results: dict[str, EncodedCallResult]) -> dict:
        """Decode one token's Multicall results into a reusable cache record.

        Preserve unavailable fields instead of inventing valid token metadata.
        checked_at bounds retry of negative symbols; it does not make cached
        supply a current observation. Numeric caps below defend serialisation
        against malformed contracts, not validation of economic token values.

        :param call_results: symbol/name/decimals/totalSupply results for one token.
        :return: Address, decoded metadata and naive UTC observation timestamp.
        """
        entry = {}
        entry["checked_at"] = native_datetime_utc_now().isoformat()

        entry["address"] = call_results["symbol"].call.address
        for column in ("symbol", "name"):
            result = call_results[column]
            entry[column] = None
            if result.success and result.result:
                # A successful EVM call can still return truncated ABI data.
                # Decode the optional strings independently so a broken name
                # cannot discard the scale needed for historical valuation.
                try:
                    entry[column] = convert_solidity_bytes_to_string(result.result, self.max_str_length) or None
                except (DecodingError, OverflowError) as error:
                    logger.warning("Malformed ERC-20 %s for %s (%s)", column, entry["address"], type(error).__name__)

        decimals_result = call_results["decimals"]
        # A Solidity integer occupies a complete 32-byte ABI word, even
        # when the declared type is uint8. Empty data from an address with
        # no code must never certify a genuine zero-decimal token.
        valid_word = decimals_result.success and len(decimals_result.result) == 32
        decimals = convert_int256_bytes_to_int(decimals_result.result) if valid_word else 0
        entry["decimals"] = decimals
        entry["decimals_verified"] = valid_word and decimals <= 99

        total_supply_result = call_results["totalSupply"]
        if total_supply_result.success:
            entry["supply"] = convert_int256_bytes_to_int(total_supply_result.result)
        else:
            entry["supply"] = None

        # A poisoned token that blows up stuff and
        # makes JSON serialisation impossible

        def _cap(x, _max=2**256):
            if type(x) == int:
                return min(x, _max)
            return x

        entry["decimals"] = _cap(entry["decimals"], _max=99)
        entry["supply"] = _cap(entry["supply"])

        return entry

    def load_token_details_with_multicall(
        self,
        chain_id: int,
        web3factory: Web3Factory,
        addresses: list[HexAddress],
        display_progress: str | bool = False,
        max_workers: int = 8,
        block_identifier: BlockIdentifier = "latest",
        checkpoint: int = 32,
        batch_size: int = DEFAULT_MULTICALL_BATCH_SIZE,
        *,
        require_complete: bool = False,
    ) -> TokenCacheWarmupResult:
        """Populate the shared token cache with bounded concurrent Multicalls.

        Lead metadata and historical reader preparation use this to amortise
        repeated ERC-20 reads across vaults. The cache stores metadata rather
        than historical observations, so warming it requests no block timestamps.

        :param chain_id: Chain namespace for cache entries.
        :param web3factory: Worker connection factory with optional RPC counters.
        :param addresses: Token addresses whose metadata may need warming.
        :param display_progress: Whether to display warmup progress.
        :param max_workers: Maximum threaded request concurrency.
        :param block_identifier: Source block for uncached metadata reads.
        :param batch_size: Regular encoded-subcall limit, including cold-cache reads.
        :param checkpoint: Number of entries between cache syncs.
        :param require_complete: Skip tokens with missing or malformed
            results so the vault adapter can apply its direct-read policy.
            Record verified decimals, including a genuine zero scale. Other
            callers retain the existing negative-cache behaviour.
        :return: Token and encoded-subcall counts as a TokenCacheWarmupResult.
        """

        assert type(chain_id) == int, "chain_id must be an integer"
        assert type(addresses) == list, "addresses must be a list of HexAddress"

        if type(display_progress) == str:
            progress_bar_desc = display_progress
        else:
            progress_bar_desc = f"Loading token metadata for {len(addresses)} addresses using {max_workers} workers"

        logger.info("Loading token metadata for %d addresses using %d workers", len(addresses), max_workers)

        encoded_calls = list(self.generate_calls(chain_id, addresses))
        # Preserve the public result key for existing callers, but count/name
        # this correctly: four token reads can share one physical Multicall RPC.
        subcalls_encoded = len(encoded_calls)

        # Temporary work buffer were we count that all calls to the address have been made,
        # because results are dropping in one by one
        results_per_address: dict[HexAddress, dict] = defaultdict(dict)

        for call_result in read_multicall_chunked(
            chain_id,
            web3factory,
            encoded_calls,
            block_identifier=block_identifier,
            progress_bar_desc=progress_bar_desc,
            max_workers=max_workers,
            chunk_size=batch_size,
            batch_size=batch_size,
            timestamped_results=False,
            backend="threading",
        ):
            results_per_address[call_result.call.address][call_result.call.func_name] = call_result

        tokens_read = 0

        for address, result_per_address in results_per_address.items():
            if require_complete:
                # The permissive decoder substitutes zero for failed decimals
                # and caps large values. Neither is evidence of a token's unit.
                if any(name not in result_per_address or not result_per_address[name].success or not result_per_address[name].result for name in ("symbol", "name", "decimals", "totalSupply")):
                    continue
                if any(len(result_per_address[name].result) != 32 for name in ("decimals", "totalSupply")) or convert_int256_bytes_to_int(result_per_address["decimals"].result) > 99:
                    continue
            cache_entry = self.create_cache_entry(result_per_address)
            if require_complete and (not cache_entry["symbol"] or not cache_entry["name"]):
                # Empty, malformed and undecodable strings all leave the
                # adapter free to retry using its own direct ABI policy.
                continue
            key = TokenDetails.generate_cache_key(chain_id, address)
            if not cache_entry["decimals_verified"]:
                # An expired negative symbol triggers a refresh of all four
                # fields. A failed scale subcall during that refresh must not
                # overwrite a previously confirmed unit with the fallback.
                previous = self.get(key)
                if previous and previous.get("decimals_verified") is True:
                    cache_entry["decimals"] = previous["decimals"]
                    cache_entry["decimals_verified"] = True
            cache_entry["chain_id"] = chain_id
            try:
                self[key] = cache_entry
            except ValueError as e:
                raise ValueError(f"Could not cache token {address} on chain {chain_id}: {e}, data: {cache_entry}") from e
            tokens_read += 1

            if tokens_read % checkpoint == 0:
                self.commit()

        logger.info(
            "Read %d tokens for chain %d with %d encoded subcalls",
            tokens_read,
            chain_id,
            subcalls_encoded,
        )

        self.commit()

        return TokenCacheWarmupResult(
            tokens_read=tokens_read,
            multicalls_done=subcalls_encoded,
        )
