"""ERC-4626 vault type classification.

- Used in vault discovery to figure out what kind of vaults we have autodetected
- Use Multicall to probe contracts
"""

import datetime
import hashlib
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import eth_abi
from attr import dataclass
from eth_typing import HexAddress
from web3 import Web3
from web3.types import BlockIdentifier

from eth_defi.abi import ZERO_ADDRESS_STR, get_contract, get_deployed_contract
from eth_defi.erc_4626.core import FLUID_WRAPPER_FEATURES, RYSK_PREMIUM_CHAIN_IDS, ERC4626Feature
from eth_defi.erc_4626.vault_protocol.alphaprimer.constants import ALPHAPRIMER_CHAIN_ID, ALPHAPRIMER_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.antarctic.constants import ANTARCTIC_BY_ADDRESS, ANTARCTIC_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.arcus.constants import ARCUS_BRIDGE_VAULT, ARCUS_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.axis.constants import AXIS_ETHEREUM_CHAIN_ID, AXIS_ETHEREUM_STAKED_USDX_VAULT, AXIS_PLASMA_CHAIN_ID, AXIS_PLASMA_STAKED_USDX_VAULT
from eth_defi.erc_4626.vault_protocol.flying_tulip.constants import FLYING_TULIP_SFTUSD_BY_CHAIN, FLYING_TULIP_SSFTUSD_BY_CHAIN
from eth_defi.erc_4626.vault_protocol.frankencoin.constants import FRANKENCOIN_SHARES_ADDRESS, FRANKENCOIN_SHARES_CHAIN_ID
from eth_defi.erc_4626.vault_protocol.frankencoin.shares import FrankencoinSharesVault
from eth_defi.erc_4626.vault_protocol.frankencoin.vault import FRANKENCOIN_SAVINGS_VAULTS
from eth_defi.erc_4626.vault_protocol.frax.constants import FRAX_STAKING_VAULT_ADDRESSES, FRAX_STAKING_VAULTS_BY_CHAIN, FRAXLEND_DEPLOYERS_BY_CHAIN
from eth_defi.erc_4626.vault_protocol.infinit.constants import INFINIT_CHAIN_ID, INFINIT_PRODUCTS
from eth_defi.erc_4626.vault_protocol.infinite_trading.constants import FACTORIES as CHAMBER_FACTORIES
from eth_defi.erc_4626.vault_protocol.infinite_trading.constants import POOL_ABI as CHAMBER_POOL_ABI
from eth_defi.erc_4626.vault_protocol.infinite_trading.discovery import fetch_managed_pools
from eth_defi.erc_4626.vault_protocol.k3.constants import K3_VAULTS
from eth_defi.erc_4626.vault_protocol.kiloex.constants import KILOEX_VAULT_ADDRESSES, KILOEX_VAULTS_BY_CHAIN
from eth_defi.erc_4626.vault_protocol.nara.constants import NARAUSD_PLUS_VAULT
from eth_defi.erc_4626.vault_protocol.nova_markets.constants import NOVA_MARKETS_CHAIN_ID, NOVA_POOL_ADDRESS
from eth_defi.erc_4626.vault_protocol.pallas.constants import PALLAS_VAULT_ADDRESSES, PALLAS_VAULTS_BY_CHAIN
from eth_defi.erc_4626.vault_protocol.pear.constants import PEAR_CHAIN_ID, PEAR_VAULT_FACTORY
from eth_defi.erc_4626.vault_protocol.shift.constants import SHIFT_VAULT_ADDRESSES, SHIFT_VAULTS_BY_CHAIN
from eth_defi.erc_4626.vault_protocol.shift_defi.constants import SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.tori.constants import TORI_CHAIN_ID, TORI_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.tori.vault import ToriVault
from eth_defi.erc_4626.vault_protocol.vault_morpho.vault import VaultMorphoVault
from eth_defi.erc_4626.vault_protocol.veranta.constants import VERANTA_CHAIN_ID, VERANTA_VAULT_ADDRESS
from eth_defi.erc_4626.vault_protocol.yearn.endorsement import add_yearn_registry_exclusion
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult, MultiprocessMulticallReader, read_multicall_chunked
from eth_defi.event_reader.web3factory import Web3Factory
from eth_defi.midas.constants import MIDAS_PRODUCTS, MIDAS_PRODUCTS_BY_TOKEN
from eth_defi.provider.rpcdb import RPCRequestStats
from eth_defi.tokenised_fund.asseto.constants import ASSETO_PRODUCTS, ASSETO_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.asseto.royalty_constants import ROYALTY_CHAIN_ID, ROYALTY_VAULT_ADDRESS
from eth_defi.tokenised_fund.centrifuge.constants import CENTRIFUGE_TRANCHE_PRODUCTS, CENTRIFUGE_TRANCHE_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.fdit.constants import FDIT_PRODUCTS, FDIT_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.franklin.constants import FRANKLIN_PRODUCTS, FRANKLIN_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.kaio.constants import KAIO_PRODUCTS, KAIO_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.libeara.constants import LIBEARA_PRODUCTS, LIBEARA_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.ondo.constants import ONDO_PRODUCTS, ONDO_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.openeden.constants import OPENEDEN_CHAIN_ID, OPENEDEN_TBILL_ADDRESS
from eth_defi.tokenised_fund.spiko.constants import SPIKO_PRODUCTS
from eth_defi.tokenised_fund.superstate.constants import SUPERSTATE_PRODUCTS_BY_CHAIN
from eth_defi.tokenised_fund.sygnum.constants import SYGNUM_PRODUCTS_BY_CHAIN
from eth_defi.tokenised_fund.theo.constants import THEO_ITOKEN_PRODUCTS, THEO_ITOKEN_PRODUCTS_BY_TOKEN
from eth_defi.tokenised_fund.usyc.constants import USYC_TOKEN_ADDRESS
from eth_defi.tokenised_fund.wisdomtree.constants import WISDOMTREE_PRODUCTS, WISDOMTREE_PRODUCTS_BY_TOKEN
from eth_defi.vault.base import VaultBase, VaultSpec
from eth_defi.vault.risk import BROKEN_VAULT_CONTRACTS
from eth_defi.vault_street.constants import PRIME_USD_ADDRESS
from eth_defi.wstgbp.constants import WSTGBP
from eth_defi.yield_basis.addresses import YIELD_BASIS_ACTIVE_MARKETS

logger = logging.getLogger(__name__)

#: Exact Nova deployment published at https://docs.nova.markets/#/contracts.
#: Intentionally excludes ``gains_like``: shared code is not protocol identity.
NOVA_MARKETS_HARDCODED_PROTOCOLS = {NOVA_POOL_ADDRESS: {ERC4626Feature.nova_markets_like}}

#: ABI-encoded address return value length in bytes.
ABI_ENCODED_ADDRESS_LENGTH = 32
ABI_ENCODED_UINT256_LENGTH = 32

#: JPMorgan OnChain Liquidity-Token Money Market Fund (JLTXX) ODA-FACT diamond.
#:
#: https://eth.blockscout.com/address/0x09864f52B035AE22eE739dFa5c748fA080D07bD8
ODA_FACT_JLTXX_ADDRESS = HexAddress("0x09864f52b035ae22ee739dfa5c748fa080d07bd8")

#: Ethereum mainnet chain id.
ODA_FACT_JLTXX_CHAIN_ID = 1

#: J.P. Morgan My OnChain Net Yield Fund (MONY) FACT diamond.
#:
#: https://etherscan.io/address/0x6a7c6aa2b8b8a6a891de552bdeffa87c3f53bd46
ODA_FACT_MONY_ADDRESS = HexAddress("0x6a7c6aa2b8b8a6a891de552bdeffa87c3f53bd46")

#: JLTXX ODA-FACT deployment block.
#:
#: Source: Blockscout creation transaction
#: ``0xb15855289d18025769583dee24f16e5cdd33be9c0e20586cc9d2c20a103f4f43``.
ODA_FACT_JLTXX_FIRST_SEEN_AT_BLOCK = 25_042_223

#: JLTXX deployment timestamp, stored as naive UTC.
ODA_FACT_JLTXX_FIRST_SEEN_AT = datetime.datetime(2026, 5, 7, 9, 20, 11, tzinfo=datetime.UTC).replace(tzinfo=None)

#: MONY Diamond deployment block.
#:
#: Determined from the first Ethereum block containing runtime bytecode for
#: the exact Sourcify-verified deployment.
ODA_FACT_MONY_FIRST_SEEN_AT_BLOCK = 23_890_166

#: MONY Diamond deployment timestamp, stored as naive UTC.
ODA_FACT_MONY_FIRST_SEEN_AT = datetime.datetime(2025, 11, 27, 12, 52, 11, tzinfo=datetime.UTC).replace(tzinfo=None)

#: Hardcoded ODA-FACT lead data used because the single production contract does
#: not emit ERC-4626 ``Deposit``/``Withdraw`` discovery events.
ODA_FACT_HARDCODED_LEADS = (
    (
        ODA_FACT_JLTXX_CHAIN_ID,
        ODA_FACT_JLTXX_ADDRESS,
        ODA_FACT_JLTXX_FIRST_SEEN_AT_BLOCK,
        ODA_FACT_JLTXX_FIRST_SEEN_AT,
    ),
    (
        ODA_FACT_JLTXX_CHAIN_ID,
        ODA_FACT_MONY_ADDRESS,
        ODA_FACT_MONY_FIRST_SEEN_AT_BLOCK,
        ODA_FACT_MONY_FIRST_SEEN_AT,
    ),
)

#: ODA-FACT hardcoded classification flags.
ODA_FACT_HARDCODED_PROTOCOLS = {
    ODA_FACT_JLTXX_ADDRESS: {ERC4626Feature.oda_fact_like},
    ODA_FACT_MONY_ADDRESS: {ERC4626Feature.oda_fact_like},
}

#: Midas hardcoded classification flags.
MIDAS_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.midas_like} for token in MIDAS_PRODUCTS_BY_TOKEN}

#: Ondo issuer share tokens are chain-aware, non-ERC-4626 products whose NAV
#: is published by separate issuer oracles.
ONDO_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.ondo_like} for token in ONDO_PRODUCTS_BY_TOKEN}

#: Circle USYC is a single permissioned ERC-20 fund token on Ethereum.
#:
#: https://usyc.docs.hashnote.com/overview/smart-contracts
USYC_HARDCODED_PROTOCOLS = {USYC_TOKEN_ADDRESS: {ERC4626Feature.usyc_like}}

#: Franklin Templeton Benji fund shares require chain-aware address matching.
FRANKLIN_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.franklin_like} for token in FRANKLIN_PRODUCTS_BY_TOKEN}
#: Centrifuge Tranche tokens are permissioned ERC-20 shares. They must be
#: routed separately from Centrifuge's ERC-7540 LiquidityPool vaults.
CENTRIFUGE_TRANCHE_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.centrifuge_tranche_like} for token in CENTRIFUGE_TRANCHE_PRODUCTS_BY_TOKEN}
#: WisdomTree compliance ERC-20 fund shares require chain-aware routing.
WISDOMTREE_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.wisdomtree_like} for token in WISDOMTREE_PRODUCTS_BY_TOKEN}
#: Superstate tokenised fund products require chain-aware address matching.
SUPERSTATE_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.superstate_like} for tokens in SUPERSTATE_PRODUCTS_BY_CHAIN.values() for token in tokens}
#: CMTAT is shared by unrelated security tokens, so only reviewed Libeara
#: products are classified through this chain-aware allow-list.
LIBEARA_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.libeara_like} for token in LIBEARA_PRODUCTS_BY_TOKEN}

#: Spiko's reviewed permissioned fund tokens require chain-aware routing.
SPIKO_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.spiko_like} for _chain_id, token in SPIKO_PRODUCTS}

#: Sygnum FILQ share tokens are reviewed permissioned SygToken proxies.
SYGNUM_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.sygnum_like} for products in SYGNUM_PRODUCTS_BY_CHAIN.values() for token in products}

#: FDIT and CASHx are reviewed Ethereum-only permissioned fund-share tokens.
FDIT_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.fdit_like} for token in FDIT_PRODUCTS_BY_TOKEN}
KAIO_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.kaio_like} for token in KAIO_PRODUCTS_BY_TOKEN}
OPENEDEN_HARDCODED_PROTOCOLS = {OPENEDEN_TBILL_ADDRESS: {ERC4626Feature.openeden_like}}

#: Theo iTokens are multi-asset fund tokens, not standard ERC-4626 vaults.
THEO_ITOKEN_HARDCODED_PROTOCOLS = {token: {ERC4626Feature.theo_itoken_like} for token in THEO_ITOKEN_PRODUCTS_BY_TOKEN}

#: wstGBP hardcoded classification flags.
#:
#: This is deliberately address-only for the initial rollout. wstGBP does
#: not yet have a production track record or large vault deployments that
#: warrant maintaining a chain-specific deployment registry. Revisit this
#: allow-list when a material multi-chain deployment is added.
WSTGBP_HARDCODED_PROTOCOLS = {
    WSTGBP.vault: {ERC4626Feature.wstgbp_like},
}

#: KiloEx Hybrid Vaults reuse a Gains-compatible contract surface. Classify
#: known deployments by address instead of the generic ``maxDiscountP()`` probe.
KILOEX_HARDCODED_PROTOCOLS = {address: {ERC4626Feature.kiloex_like} for address in KILOEX_VAULT_ADDRESSES}

#: Pallas has no public deployment registry, so the reviewed custom
#: asynchronous HyperEVM and Arbitrum vaults are classified by address.
PALLAS_HARDCODED_PROTOCOLS = {address: {ERC4626Feature.pallas_like} for address in PALLAS_VAULT_ADDRESSES}

#: Deployments whose classification and activity exemptions are chain-scoped.
#: Their data enters the per-chain signature independently of shared probe rules.
CHAIN_SCOPED_VAULT_FEATURES = {
    (ALPHAPRIMER_CHAIN_ID, ALPHAPRIMER_VAULT_ADDRESS): ERC4626Feature.alphaprimer_like,
    **dict.fromkeys(PALLAS_VAULTS_BY_CHAIN, ERC4626Feature.pallas_like),
}

#: Cached membership for keeping the address-only compatibility lookup.
_CHAIN_SCOPED_VAULT_ADDRESSES = frozenset(address for _, address in CHAIN_SCOPED_VAULT_FEATURES)

#: Aave V3 ATokenVault deployments, identified by the Aave-specific
#: ``ATOKEN()`` accessor. Addresses are chain-aware because several addresses
#: are deployed on more than one chain.
#:
#: Smart contract source: https://github.com/aave/aave-vault/blob/main/src/ATokenVault.sol
AAVE_ATOKEN_VAULTS_BY_CHAIN: dict[int, frozenset[HexAddress]] = {
    1: frozenset(
        {
            "0x010190578dffba6380f30b5c7c0b3b9aee7d9cc1",
            "0x04da4b99ffc82f0e44ded14c3539a6fdad08e2fe",
            "0x09a2a86a4570bda567a58c3fc2421678b0b49fc4",
            "0x16f1894adb7498da9df9b18b99a1777ed72c6419",
            "0x16fe34a39fd82eda94376b9ca55fe1ecf2802434",
            "0x2ee1dcb6806daaf883146761d135432d8c1223a4",
            "0x36b22e03bc9f8d08109ca4bb36241e3bfb7077fa",
            "0x3aa807b06a496d08a930c9e028248426a1238264",
            "0x415e5ac92aa395427cc287f0510f3a7beaac9caf",
            "0x4543bcaf294820ec9d5b973ce557a9a7ce022468",
            "0x4763d306c0b073dd50fb0907a19cc1f597f04115",
            "0x53485973afb5f11dfc304776fe762a5f944353c7",
            "0x6a1800a2ba6a542b015690d5a98959e049d55704",
            "0x7a69e552616ac38d212cea26467a8afb42d8facd",
            "0x7c15e25ad5a219030a2f748fbd68eeea36191e29",
            "0xa5ac3b049d91f46ad5b2eaf46154b6849ef8836b",
            "0xad0702c6b51689c67b7dd5142da041661c1cd4d1",
            "0xb1ea329f0b79d0b213957569594ca2a9de637215",
            "0xb5d3002e79adb74d4a7a5e7bc7923a03fde320db",
            "0xb829831fd41f3a9b89e16462756c2393651f1c6d",
            "0xbc370b5b13233e5c7241a750f6a88316a8469d2b",
            "0xc41a49cfadc574dce1c1255c4669bf00e2ae33f8",
            "0xdbeb19dfccd30b94df7a122512ffc20aa9101aa3",
            "0xe9d881f0d5312119b94cf60cb9cf361ee012c1d7",
            "0xfaccbbe7b83c340db7a416f6155ad8ba9674107a",
            "0xfbdc620f1410c13dcb1e53db20cdac367790e18b",
            "0xfdeb3cf6f7ead01d9c6468dce89082021ecb1238",
            "0xfe2870319b5db8443ed80b717f6a777991a3f625",
        }
    ),
    10: frozenset(
        {
            "0x18f831d3d795ac8fc2138f79f9c476c64e0a440d",
            "0x23be1786d4ca421219acc64f1ca8f7114480f379",
            "0x50cff7e5c7d76a1e8a089625178614c0de63cbe8",
            "0x6dcecf33b429feeca46d3a1795094a0b81f7986a",
            "0xe478fadfc2b8f26fa1c4231069793d007a52d30e",
        }
    ),
    56: frozenset(
        {
            "0x010190578dffba6380f30b5c7c0b3b9aee7d9cc1",
            "0x04d77868f6dbf9d5cc910d149f0622893cb706ba",
            "0x2c6984c29f0d04438f9c8c9e4b613098776d97b3",
            "0x2ee1dcb6806daaf883146761d135432d8c1223a4",
            "0x36b22e03bc9f8d08109ca4bb36241e3bfb7077fa",
            "0x42fd8d4e5274cac0dacf6fcca80dc5c253a35d0b",
            "0x43408ba0e12353344b5758c516183b19579589ad",
            "0x4543bcaf294820ec9d5b973ce557a9a7ce022468",
            "0x474d27825116fcf617c6ac4da476769fbcbfd62f",
            "0x4763d306c0b073dd50fb0907a19cc1f597f04115",
            "0x50cff7e5c7d76a1e8a089625178614c0de63cbe8",
            "0x5defdde3c35222a1ae3c2ed388a8c0664f461aee",
            "0x60eba6aba19389f79ee4d974b1a93c3c5c825ee7",
            "0x7c15e25ad5a219030a2f748fbd68eeea36191e29",
            "0x8e684882ce2085ba1d0905ea736c44f966ed3b78",
            "0xad0702c6b51689c67b7dd5142da041661c1cd4d1",
            "0xc41a49cfadc574dce1c1255c4669bf00e2ae33f8",
            "0xdfd5f62748eb4f8e16296100e2a80f58b1196e69",
            "0xebf2ad5e3bcf30228a4caa4485eeb41fa73d6d84",
            "0xfdeb3cf6f7ead01d9c6468dce89082021ecb1238",
            "0xfe2870319b5db8443ed80b717f6a777991a3f625",
        }
    ),
    100: frozenset({"0x9f40ca84a70685d2c48003b9dec27b3d98ace348"}),
    137: frozenset(
        {
            "0x04d77868f6dbf9d5cc910d149f0622893cb706ba",
            "0x1f810098716f47507f6c4fee7a032c5461004db8",
            "0x2ee1dcb6806daaf883146761d135432d8c1223a4",
            "0x36b22e03bc9f8d08109ca4bb36241e3bfb7077fa",
            "0x42fd8d4e5274cac0dacf6fcca80dc5c253a35d0b",
            "0x548db1b10d62c25cf39f47b980989a0cbee08d66",
            "0x88f6d430aed64062391d7343024e3fbf55604682",
            "0x8e684882ce2085ba1d0905ea736c44f966ed3b78",
            "0xad0702c6b51689c67b7dd5142da041661c1cd4d1",
            "0xda848e1fa5a5b6fc22cc6563fde4e761ea97e171",
            "0xdaf742cf0526d190598fea7adbd6c0fab6bf48e5",
            "0xebf2ad5e3bcf30228a4caa4485eeb41fa73d6d84",
        }
    ),
    8453: frozenset(
        {
            "0x05c9bfebe153540fdf2749d20d0903b942887215",
            "0x09f2675ca6d422ee6bbbca0c156b0ead36dea364",
            "0x0fa3c7bbc28aae2391effc853b33a77e24db65d8",
            "0x18ed89d5adac015ec8faaa513f8f4f3abfdc4fb1",
            "0x21cfee84158fde9ddb89f3404e2ec2148d3f0b91",
            "0x2a9cff5e49612945813acc1e428e9dfd0a07040b",
            "0x373f209b719f1e738c7fe4e80997a94ba7a25344",
            "0x4cc1950a1861caca5af3e46deb541febc30da7a8",
            "0x5a38d0a4f33d2b352169fe1803898cf0b9c50c1f",
            "0x5c4a2e6cb536d271aee396409a870abfd42647c4",
            "0x606eee2c9f86c9f2172b3a8fa6bb249f02a0a396",
            "0x76924dff2160383d1ffeafe032f3c8a217413c11",
            "0x9520c52b9a4cf0863c0bf61d88fa6e7f6f8d0cb8",
            "0xac939fafcdc611cd813a08c47ed1a66fe7798a6e",
            "0xade93c638474f1197ea37818ee72251b7a7dad18",
            "0xb3dcf17ab965d3e3eb9976ed233af6461de2dfd6",
            "0xb75b9fedea62517600711317149d59ba43f4cdfe",
            "0xbe5e98d89a730520a9bdcaa7d33cf123742945b2",
            "0xc535f4afca6871610d8b78b83f5537ea9f795c60",
            "0xc797e22436e5d1e2d646bed8c427f5c76205986b",
            "0xc90be3abb83c2370a31724fe036deda1d26d1b21",
            "0xcccae05e8d9cfff2edc75ac4a49b29eb86567425",
            "0xd120faa78b69a363570aa8c14299fb703020b0a0",
            "0xd81745a0864733f4ff134be4c7dd94de0d6bf73a",
            "0xe5c88c0f64a30b2788825909bf659e9e18c72179",
            "0xf8e36333a43fabd6d6335354d2a88afa4953ad95",
        }
    ),
    42161: frozenset(
        {
            "0x03ee88c9769f2c61a93f1cbaffe89549a9405df1",
            "0x05c9bfebe153540fdf2749d20d0903b942887215",
            "0x36b22e03bc9f8d08109ca4bb36241e3bfb7077fa",
            "0x3e7aaeec48fc9197ccf207f1852918c40925a0ff",
            "0x4543bcaf294820ec9d5b973ce557a9a7ce022468",
            "0x50cff7e5c7d76a1e8a089625178614c0de63cbe8",
            "0x68f30a3f6b95c0e7c526d7c480590d86952c7fd9",
            "0x750763ea6f9135d1035951c7c6f7b46364a2f5c1",
            "0x8e8ee3b6d44d546618a4f780e8ab4d1b6e09856b",
            "0xae30d1534a6056425927f22e2314eaf10dbb645f",
            "0xbf528c77200d82c7536cd7161ff9def6d2e33e09",
            "0xc64f11e3b6b8ced8fa6930c87b84640352d9a757",
            "0xcd9d2a2c74e49cfafb024006be614b04c82d5273",
            "0xfe2870319b5db8443ed80b717f6a777991a3f625",
            "0xffa8a407f067f44fb06de7fae075c8857346a94e",
        }
    ),
    43114: frozenset(
        {
            "0x09a858562f28d5a443e3e13f8a8cf70d7a1d16ed",
            "0x0f9769fc8fedded4ce61457543bcb8ded621dcf3",
            "0x2e0d7d85d0a68ed1d7dd17d44419a17b76c5f166",
            "0x3c9a197cd40873cddede4e30fc1c88fd7817aa18",
            "0x637ad57ad1a2028f61b72277cdf5d851419f3df9",
            "0x7433478146a2055ae0c3d426cd2a89f2f0e1dce3",
            "0x74f6730babb9d2e43f091f0ee3c1d5a071bd7dff",
            "0x8be669c95cf6c814743b3b6b8941ab3a3b66d2c3",
            "0x91d83ca9b146cbf2f556d52393b5394c2f22ea34",
            "0xee9655aee14a8615989fc19016cf217eb536a76e",
            "0xf371fc948f7e6e2dd431b807d0a68185b696bf18",
        }
    ),
}
#: Frankencoin hardcoded classification flags.
FRANKENCOIN_HARDCODED_PROTOCOLS = {HexAddress(address): {ERC4626Feature.frankencoin_like} for address in FRANKENCOIN_SAVINGS_VAULTS}
FRANKENCOIN_HARDCODED_PROTOCOLS[FRANKENCOIN_SHARES_ADDRESS] = {ERC4626Feature.frankencoin_fcs_like}

#: Vault Street hardcoded classification flags.
#:
#: primeUSD is a non-ERC-4626 token whose NAV comes from a separate oracle.
VAULT_STREET_HARDCODED_PROTOCOLS = {PRIME_USD_ADDRESS: {ERC4626Feature.vault_street_like}}

#: Frax stablecoin staking vaults use shared linear-reward implementations, so
#: the reviewed sFRAX and sfrxUSD deployments are routed by address.
FRAX_STAKING_HARDCODED_PROTOCOLS = {address: {ERC4626Feature.frax_staking_like} for address in FRAX_STAKING_VAULT_ADDRESSES}

#: Reviewed current K3 wrappers. Chain matching is enforced before selection.
K3_HARDCODED_PROTOCOLS = {address: {ERC4626Feature.k3_like, ERC4626Feature.erc_7540_like, ERC4626Feature.erc_7575_like} for chain, address in K3_VAULTS}

#: Axis's reviewed vaults cannot be identified safely from a protocol-specific
#: accessor. V2 implements ERC-7540 and ERC-7575; Plasma V1 implements neither.
AXIS_HARDCODED_PROTOCOLS_BY_CHAIN = {
    (AXIS_ETHEREUM_CHAIN_ID, AXIS_ETHEREUM_STAKED_USDX_VAULT): {ERC4626Feature.axis_like, ERC4626Feature.erc_7540_like, ERC4626Feature.erc_7575_like},
    (AXIS_PLASMA_CHAIN_ID, AXIS_PLASMA_STAKED_USDX_VAULT): {ERC4626Feature.axis_like},
}

#: Address-only compatibility index used by :data:`HARDCODED_PROTOCOLS`.
AXIS_HARDCODED_PROTOCOLS = {address: features for (_chain_id, address), features in AXIS_HARDCODED_PROTOCOLS_BY_CHAIN.items()}

#: NaraUSD+ is Nara's only reviewed production staking vault.
NARA_HARDCODED_PROTOCOLS = {NARAUSD_PLUS_VAULT: {ERC4626Feature.nara_like}}

#: ShiftVault is a custom ERC-20 share vault with request-and-batch settlement,
#: not an ERC-4626 contract. Classify only Shift's published deployments so an
#: unrelated contract cannot be selected by its generic ERC-20 surface.
SHIFT_HARDCODED_PROTOCOLS = {address: {ERC4626Feature.shift_like} for address in SHIFT_VAULT_ADDRESSES}

#: Reviewed Flying Tulip staking products, separated by reward accounting.
#: Their generic ERC-4626 surface cannot establish protocol identity. Only
#: reviewed chain/address pairs may select either adapter; no selector probes.
FLYING_TULIP_PROTOCOLS_BY_CHAIN: dict[tuple[int, str], set[ERC4626Feature]] = {
    **{(chain_id, address.lower()): {ERC4626Feature.flying_tulip_like, ERC4626Feature.share_price_equivalence} for chain_id, address in FLYING_TULIP_SFTUSD_BY_CHAIN.items()},
    **{(chain_id, address.lower()): {ERC4626Feature.flying_tulip_stable_like} for chain_id, address in FLYING_TULIP_SSFTUSD_BY_CHAIN.items()},
}

#: Address-only index retained for discovery eligibility; routing is chain-aware.
FLYING_TULIP_HARDCODED_PROTOCOLS = {address: features for (_, address), features in FLYING_TULIP_PROTOCOLS_BY_CHAIN.items()}

#: YieldBasis LTs are not ERC-4626 vaults. Keep reviewed Ethereum addresses
#: routable while the Factory catalogue remains the discovery source of truth.
YIELD_BASIS_HARDCODED_PROTOCOLS: dict[str, set[ERC4626Feature]] = {
    review.lt_address.lower(): {
        ERC4626Feature.yield_basis_lt,
        ERC4626Feature.amm_pool_like,
        ERC4626Feature.share_price_equivalence,
    }
    for review in YIELD_BASIS_ACTIVE_MARKETS.values()
}


#: Legacy Ember address fallbacks, to be phased out as contract detection takes over.
#: Each address is scoped to its deployment chain because other chains can reuse it.
EMBER_LEGACY_VAULTS: dict[HexAddress, int] = {
    HexAddress("0xf3190a3ecc109f88e7947b849b281918c798a0c4"): 1,  # EmberVault
    HexAddress("0x373152feef81cc59502da2c8de877b3d5ae2e342"): 1,  # Ember UDL (eUDL)
    HexAddress("0x0b9342c15143e8f54a83f887c280a922f4c48771"): 1,  # Polymarket Vault
    HexAddress("0x821fc97196d47566b618d27515df2c5201cc4125"): 1,  # Ember YN (eYN)
    HexAddress("0xde88c15bbc9c4254a147a964f1fc937bae12712e"): 1,  # Pharos Alpha Vault (pALPHA)
    HexAddress("0xb920ed46dec7455d0caf52b357d9a9f55b4daeca"): 1,  # Metaversal USD (metaUSD)
    HexAddress("0x7e1916fa3bb694d4e7a038771e8fe97222e775ca"): 1,  # Ember ETH (etETH)
    HexAddress("0x9be9294722f8aad37b11a9792be2c782182cafa2"): 1,  # Ember Earn (eEARN)
    HexAddress("0x2b13311fd553e74b421d4ccc96e348f71e179dcf"): 1,  # Ember Apollo ACRED (eACRED)
    HexAddress("0x953972ea0c1703c58f09fb6fd2477fdcf0fee074"): 1,  # Ember Y10K (eY10K)
    HexAddress("0xbc5d3722376d44f3bc316c6ea61c9bd553be8cbe"): 1,  # Bitwise Premium+
    HexAddress("0x1e739418366065f39ff42dde878004fe1e6c3982"): 1,  # Bitwise Basis Arbitrage
    HexAddress("0x18e2e2de82de517a14d48d6da8ed3fc5ffc06227"): 42161,  # Bitget Bitwise Basis Arbitrage
    HexAddress("0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26"): 1,  # Ember TulipaPRWA
    HexAddress("0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a"): 143,  # Ember Zodiac Treasury Plus
    HexAddress("0x9f00c771253fb8d231c08b8d57390a989d48c938"): 1,  # Ember Hilbert
    HexAddress("0xc3aacb558afb635307b66fdb405188138576fc4c"): 1,  # Ember Pharos Alpha
}


def is_hardcoded_vault(address: HexAddress | str, chain_id: int | None = None) -> bool:
    """Check whether a vault has a hardcoded entry for activity filtering.

    The legacy Ember exemptions follow the deployment's chain, so a reused
    address on another chain must pass the usual activity checks.

    :param address: Vault contract address.
    :param chain_id: EVM chain ID, required for Ember's legacy addresses and
        used to constrain the Pallas and AlphaPrimer deployment exemptions.
    :return: Whether the vault can bypass the minimum activity check.
    """
    address = address.lower()
    if address in EMBER_LEGACY_VAULTS:
        return chain_id == EMBER_LEGACY_VAULTS[address]
    if chain_id is not None and address in _CHAIN_SCOPED_VAULT_ADDRESSES:
        # A reviewed deployment allows readers to bypass the generic activity
        # threshold only on its own chain, where the adapter can recognise it.
        return (chain_id, address) in CHAIN_SCOPED_VAULT_FEATURES
    return address in HARDCODED_PROTOCOLS


def _get_hardcoded_protocol_features(address: HexAddress | str, chain_id: int | None = None) -> set[ERC4626Feature] | None:
    """Return hardcoded protocol features for a vault address.

    Midas reuses some mToken addresses across chains. When the caller knows the
    chain id, require a chain-aware Midas product match so Base/Arbitrum mTBILL
    is not misclassified as the Ethereum-only adapter product.

    :param address:
        Vault address.
    :param chain_id:
        Optional EVM chain id. Ember's legacy fallback requires an exact chain.
    :return:
        Hardcoded feature set, if any.
    """

    normalised_address = HexAddress(address.lower())
    if normalised_address == VERANTA_VAULT_ADDRESS:
        return {ERC4626Feature.veranta_like, ERC4626Feature.gains_tranche_like} if chain_id == VERANTA_CHAIN_ID else None
    if normalised_address == SHIFT_DEFI_VAULT_ADDRESS:
        return {ERC4626Feature.shift_defi_like} if chain_id == SHIFT_DEFI_CHAIN_ID else None
    if normalised_address == ALPHAPRIMER_VAULT_ADDRESS:
        feature = CHAIN_SCOPED_VAULT_FEATURES.get((chain_id, normalised_address))
        return {feature} if feature is not None else None
    if normalised_address == TORI_VAULT_ADDRESS:
        return {ERC4626Feature.tori_like} if chain_id == TORI_CHAIN_ID else None
    if normalised_address in NOVA_MARKETS_HARDCODED_PROTOCOLS:
        return NOVA_MARKETS_HARDCODED_PROTOCOLS[normalised_address].copy() if chain_id == NOVA_MARKETS_CHAIN_ID else None
    if normalised_address == ROYALTY_VAULT_ADDRESS:
        return {ERC4626Feature.asseto_royalty_like} if chain_id == ROYALTY_CHAIN_ID else None
    if normalised_address in INFINIT_PRODUCTS:
        return {ERC4626Feature.infinit_like} if chain_id == INFINIT_CHAIN_ID else None
    if normalised_address in ANTARCTIC_BY_ADDRESS:
        return {ERC4626Feature.antarctic_like, ERC4626Feature.share_price_equivalence} if chain_id == ANTARCTIC_CHAIN_ID else None
    if normalised_address == FRANKENCOIN_SHARES_ADDRESS:
        return FRANKENCOIN_HARDCODED_PROTOCOLS[normalised_address] if chain_id == FRANKENCOIN_SHARES_CHAIN_ID else None
    if normalised_address in FLYING_TULIP_HARDCODED_PROTOCOLS:
        features = FLYING_TULIP_PROTOCOLS_BY_CHAIN.get((chain_id, normalised_address))
        return set(features) if features is not None else None
    if normalised_address in YIELD_BASIS_HARDCODED_PROTOCOLS:
        return YIELD_BASIS_HARDCODED_PROTOCOLS[normalised_address] if chain_id == 1 else None

    if normalised_address in K3_HARDCODED_PROTOCOLS:
        return set(K3_HARDCODED_PROTOCOLS[normalised_address]) if (chain_id, normalised_address) in K3_VAULTS else None

    if chain_id is not None:
        if normalised_address in ODA_FACT_HARDCODED_PROTOCOLS:
            if chain_id == ODA_FACT_JLTXX_CHAIN_ID:
                return ODA_FACT_HARDCODED_PROTOCOLS[normalised_address]
            return None
        aave_atoken_vaults = AAVE_ATOKEN_VAULTS_BY_CHAIN.get(chain_id, frozenset())
        if normalised_address in aave_atoken_vaults:
            return {ERC4626Feature.aave_like}
        if any(normalised_address in vaults for vaults in AAVE_ATOKEN_VAULTS_BY_CHAIN.values()):
            return None
        if (chain_id, normalised_address) in KILOEX_VAULTS_BY_CHAIN:
            return {ERC4626Feature.kiloex_like}
        if normalised_address in KILOEX_VAULT_ADDRESSES:
            return None
        if normalised_address in PALLAS_VAULT_ADDRESSES:
            # Keep Pallas's existing precedence among other address rules.
            feature = CHAIN_SCOPED_VAULT_FEATURES.get((chain_id, normalised_address))
            return {feature} if feature is not None else None
        if (chain_id, normalised_address) in MIDAS_PRODUCTS:
            return MIDAS_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in MIDAS_HARDCODED_PROTOCOLS:
            return None
        if (chain_id, normalised_address) in FDIT_PRODUCTS:
            return FDIT_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in FDIT_HARDCODED_PROTOCOLS:
            return None
        if (chain_id, normalised_address) in KAIO_PRODUCTS:
            return KAIO_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in KAIO_HARDCODED_PROTOCOLS:
            return None
        if normalised_address in OPENEDEN_HARDCODED_PROTOCOLS:
            if chain_id == OPENEDEN_CHAIN_ID:
                return OPENEDEN_HARDCODED_PROTOCOLS[normalised_address]
            return None
        if (chain_id, normalised_address) in ASSETO_PRODUCTS:
            return {ERC4626Feature.asseto_like}
        if normalised_address in ASSETO_PRODUCTS_BY_TOKEN:
            return None
        if (chain_id, normalised_address) in ONDO_PRODUCTS:
            return ONDO_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in ONDO_HARDCODED_PROTOCOLS:
            return None
        if normalised_address in USYC_HARDCODED_PROTOCOLS:
            if chain_id == 1:
                return USYC_HARDCODED_PROTOCOLS[normalised_address]
            return None
        if (chain_id, normalised_address) in FRANKLIN_PRODUCTS:
            return FRANKLIN_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in FRANKLIN_HARDCODED_PROTOCOLS:
            return None
        if (chain_id, normalised_address) in CENTRIFUGE_TRANCHE_PRODUCTS:
            return CENTRIFUGE_TRANCHE_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in CENTRIFUGE_TRANCHE_HARDCODED_PROTOCOLS:
            return None
        if (chain_id, normalised_address) in WISDOMTREE_PRODUCTS:
            return WISDOMTREE_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in WISDOMTREE_HARDCODED_PROTOCOLS:
            return None
        superstate_products = SUPERSTATE_PRODUCTS_BY_CHAIN.get(chain_id, frozenset())
        if normalised_address in superstate_products:
            return SUPERSTATE_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in SUPERSTATE_HARDCODED_PROTOCOLS:
            return None
        if (chain_id, normalised_address) in LIBEARA_PRODUCTS:
            return LIBEARA_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in LIBEARA_HARDCODED_PROTOCOLS:
            return None
        if (chain_id, normalised_address) in SPIKO_PRODUCTS:
            return SPIKO_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in SPIKO_HARDCODED_PROTOCOLS:
            return None
        sygnum_products = SYGNUM_PRODUCTS_BY_CHAIN.get(chain_id, frozenset())
        if normalised_address in sygnum_products:
            return SYGNUM_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in SYGNUM_HARDCODED_PROTOCOLS:
            return None
        if (chain_id, normalised_address) in THEO_ITOKEN_PRODUCTS:
            return THEO_ITOKEN_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in THEO_ITOKEN_HARDCODED_PROTOCOLS:
            return None
        if normalised_address == PRIME_USD_ADDRESS:
            if chain_id == 1:
                return VAULT_STREET_HARDCODED_PROTOCOLS[normalised_address]
            return None
        frax_staking_vaults = FRAX_STAKING_VAULTS_BY_CHAIN.get(chain_id, frozenset())
        if normalised_address in frax_staking_vaults:
            return FRAX_STAKING_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in FRAX_STAKING_VAULT_ADDRESSES:
            return None

        if axis_features := AXIS_HARDCODED_PROTOCOLS_BY_CHAIN.get((chain_id, normalised_address)):
            return axis_features
        if normalised_address in AXIS_HARDCODED_PROTOCOLS:
            return None

        if normalised_address in NARA_HARDCODED_PROTOCOLS:
            if chain_id == 1:
                return NARA_HARDCODED_PROTOCOLS[normalised_address]
            return None

        shift_vaults = SHIFT_VAULTS_BY_CHAIN.get(chain_id, frozenset())
        if normalised_address in shift_vaults:
            return SHIFT_HARDCODED_PROTOCOLS[normalised_address]
        if normalised_address in SHIFT_HARDCODED_PROTOCOLS:
            return None

    if normalised_address in EMBER_LEGACY_VAULTS:
        return {ERC4626Feature.ember_like} if chain_id == EMBER_LEGACY_VAULTS[normalised_address] else None
    return HARDCODED_PROTOCOLS.get(normalised_address)


#: Royco chains that may host WrappedVault or tranche vault markets.
#:
#: Based on Royco ``vault/explore`` and ``market/explore`` API rows, plus
#: locally observed Royco vault rows that may temporarily disappear from the
#: API response.
ROYCO_CHAIN_IDS = {
    1,  # Ethereum
    146,  # Sonic
    999,  # HyperEVM
    8453,  # Base
    42161,  # Arbitrum
    43114,  # Avalanche
    80094,  # Berachain
    98866,  # Plume
    11155111,  # Sepolia
    21000000,  # Corn
}

#: Mellow Core chains with official Core deployments.
#:
#: Source: https://docs.mellow.finance/core-vaults/core-deployments
MELLOW_CORE_CHAIN_IDS = {
    1,  # Ethereum
    9745,  # Plasma
    42161,  # Arbitrum
    143,  # Monad
}

ACCOUNTABLE_PROBE_FUNCTIONS = {"strategy", "queue"}

#: Chain restrictions for protocols deployed on a known limited chain set.
#:
#: Maps probe function names to the set of chain IDs where that protocol is deployed.
#: Probes for these protocols will be skipped on chains not in their set.
#:
#: Data source: https://top-defi-vaults.tradingstrategy.ai/top_vaults_by_chain.json
#: Data checked: 2026-01-13
#:
#: When changing vault classification probes, remember that already discovered
#: vaults keep stored feature flags in ``vault-metadata-db.pickle`` and reader
#: progress in reader-state pickle files. Manually purge or repair the database
#: and rescan affected vaults; see ``scripts/erc-4626/purge-royco-tranche-data.py``
#: for an example.
CHAIN_RESTRICTED_PROBES: dict[str, set[int]] = {
    # Disabled protocols - not found in vault data, disable everywhere
    "outputToLp0Route": set(),  # Baklava Space - not found in data
    "agent": set(),  # Astrolab - not found in data
    # Single chain protocols
    "marketManager": {143},  # Curvance - Monad only
    "validateComponentRatios": {42161},  # NashPoint - Arbitrum only
    "SAY_TRADER_ROLE": {42161},  # Plutus - Arbitrum only
    "aggregateVault": {42161},  # Umami - Arbitrum only
    "bridgedSupply": {42161},  # USDai - Arbitrum only
    "routerRegistry": {8453},  # Singularity Finance - Base only
    "strategist": {5000},  # Brink - Mantle only
    "vaultManager": {5000},  # Brink - Mantle only
    "POOL": {999},  # Sentiment - HyperEVM only
    "DEPLOYER_ADDRESS": {1, 42161},  # Fraxlend - Ethereum, Arbitrum
    "shareManager": MELLOW_CORE_CHAIN_IDS,  # Mellow Core - Ethereum, Plasma, Arbitrum, Monad
    "getAssetCount": MELLOW_CORE_CHAIN_IDS,  # Mellow Core - Ethereum, Plasma, Arbitrum, Monad
    "getGrossTVL": {42161, 4663},  # T3tris - Arbitrum, Robinhood
    "bridgeVault": {ARCUS_CHAIN_ID},  # Arcus pToken vaults - Robinhood only
    "collateralAllocated": RYSK_PREMIUM_CHAIN_IDS,
    "collateralAsset": RYSK_PREMIUM_CHAIN_IDS,
    # Two chain protocols
    "claimableKeeper": {137, 42161},  # Untangle Finance - Polygon, Arbitrum
    # Three chain protocols
    "getPerformanceFeeData": {1, 8453, 42161},  # IPOR - Ethereum, Base, Arbitrum
    "borrowed_token": {1, 10, 42161},  # Llama Lend - Ethereum, Optimism, Arbitrum
    "previewRateAfterDeposit": {1, 42161, 80094},  # Royco - Ethereum, Arbitrum, Berachain
    "getRawNAV": ROYCO_CHAIN_IDS,  # Royco senior/junior tranche vaults
    "repoTokenHoldings": {1, 9745, 43114},  # Term Finance - Ethereum, Plasma, Avalanche
    "depositController": {1, 56, 42161},  # TrueFi - Ethereum, BSC, Arbitrum
    "poolId": {1, 8453, 42161},  # Centrifuge - Ethereum, Base, Arbitrum
    "wards": {1, 8453, 42161},  # Centrifuge - Ethereum, Base, Arbitrum
    "SPOKE_REVISION": {1},  # Aave v4 Tokenization Spoke - Ethereum only
    "withdrawalQueue": {1},  # Symbiotic Core V2 - Ethereum only
    # NestVaultCore deployments in Nest's first-party catalogue, checked 2026-10-06.
    # Arc, Base, Monad and Robinhood selectors were also verified by live eth_call.
    # Morph (2818) remains excluded until an RPC is configured and verified.
    "operatorRegistry": {1, 56, 143, 480, 4663, 5042, 8453, 9745, 43114, 98866},
}


def _should_yield_probe(func_name: str, chain_id: int | None) -> bool:
    """Check if a probe call should be yielded based on chain restrictions.

    :param func_name:
        The function name of the probe call.

    :param chain_id:
        The chain ID to check against. If None, always returns True (no filtering).

    :return:
        True if the probe should be yielded, False if it should be skipped.
    """
    if chain_id is None:
        return True  # No filtering when chain_id not provided

    if func_name in ACCOUNTABLE_PROBE_FUNCTIONS:
        return True

    if func_name in CHAIN_RESTRICTED_PROBES:
        return chain_id in CHAIN_RESTRICTED_PROBES[func_name]

    return True  # No restriction, always yield


#: Sentinel result for probes that were filtered out (not executed).
#: Used when accessing probe results for probes that were skipped due to chain filtering.
_MISSING_PROBE_RESULT = None


class _ProbeResultsDict(dict):
    """Wrapper for probe results that returns a "missing" result for filtered probes.

    When probes are filtered by chain_id, some probe keys won't exist in the results.
    This wrapper returns a fake "not successful" result for missing keys, allowing
    identify_vault_features() to work without KeyError.
    """

    def __getitem__(self, key: str) -> EncodedCallResult:
        try:
            return super().__getitem__(key)
        except KeyError:
            # Return a fake result that indicates the probe was not executed
            # This happens when the probe was filtered out due to chain restrictions
            return _MissingProbeResult(key)


class _MissingProbeResult:
    """Fake EncodedCallResult for probes that were filtered out.

    Always returns success=False and empty result, so feature detection
    will correctly skip this protocol.
    """

    __slots__ = ("func_name",)

    def __init__(self, func_name: str):
        self.func_name = func_name

    @property
    def success(self) -> bool:
        return False

    @property
    def result(self) -> bytes:
        return b""


@dataclass(frozen=True, slots=True)
class VaultFeatureProbe:
    """Results of a multicall probing to a vault address."""

    address: HexAddress
    features: set[ERC4626Feature]


#: How many probe calls :py:func:`detect_vault_features` packs into one Multicall3
#: request.
#:
#: Autodetect issues ~50 probe signatures per vault. Sent one JSON-RPC call at a
#: time (the behaviour before batching) that is ~50 sequential round-trips, and on
#: an Anvil mainnet fork whose state is not yet cached each of those also triggers
#: lazy upstream archive fetches — slow enough that the whole detection could
#: exceed the caller's read timeout and never finish.
#:
#: Ten keeps each batch small enough to stay well inside node gas/response limits
#: (a batch is one ``eth_call`` executing every packed probe) while cutting the
#: round-trips by an order of magnitude.
DETECT_VAULT_FEATURES_CHUNK_SIZE = 10


def create_probe_calls(
    addresses: Iterable[HexAddress],
    share_probe_amount=1_000_000,
    chain_id: int | None = None,
) -> Iterable[EncodedCall]:
    """Create calls that call each vault address using multicall.

    - Because ERC standards are such a shit show, and nobody is using good interface standard,
      we figure out the vault type by probing it with various calls
    - Skips protocol-specific probes for protocols only deployed on certain chains
      (see :py:data:`CHAIN_RESTRICTED_PROBES` for the list)

    :param addresses:
        Iterable of vault contract addresses to probe.

    :param share_probe_amount:
        Amount used for convertToShares() probe call.

    :param chain_id:
        If provided, filters out probe calls for protocols that are not deployed on this chain.
        This reduces unnecessary RPC calls when scanning chains where certain protocols don't exist.
        Protocols with a known limited deployment set have their probes skipped on other chains.
        If None, all probes are generated (no filtering).
    """

    assert chain_id is not None, "Changed: always pass chain_id"

    convert_to_shares_payload = eth_abi.encode(["uint256"], [share_probe_amount])
    zero_uint_payload = eth_abi.encode(["uint256"], [0])
    double_address = eth_abi.encode(["address", "address"], [ZERO_ADDRESS_STR, ZERO_ADDRESS_STR])
    zero_address_payload = eth_abi.encode(["address"], [ZERO_ADDRESS_STR])

    # Encode the no-argument ABI call once, then use each lead as its target.
    ember_vault = get_contract(Web3(), "ember/EmberVault.json")
    ember_queue_probe = EncodedCall.from_contract_call(ember_vault.functions.getPendingWithdrawalsLength())

    # TODO: Might be bit slowish here, but we are not perf intensive
    for address in addresses:
        # ====================
        # Core probes - always yield (required for basic ERC-4626 detection)
        # ====================

        # Probe for broken contracts - if this succeeds, the contract is broken
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="EVM IS BROKEN SHIT()")[0:4],
            function="EVM IS BROKEN SHIT",
            data=b"",
            extra_data=None,
        )

        # name() - should be present on all ERC-4626 vaults
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="name()")[0:4],
            function="name",
            data=b"",
            extra_data=None,
        )

        # convertToShares() - should be present in all ERC-4626 vaults
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="convertToShares(uint256)")[0:4],
            function="convertToShares",
            data=convert_to_shares_payload,
            extra_data=None,
        )

        yield replace(ember_queue_probe, address=address, extra_data=None)

        if chain_id == PEAR_CHAIN_ID:
            # Explorer verification does not provide a Pear implementation ABI.
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="factory()")[:4],
                function="pear_factory",
                data=b"",
                extra_data=None,
            )

        # Mellow Core Vaults are not ERC-4626, but use this same probe
        # envelope so factory leads and autodetect follow the normal adapter
        # routing path. The two-call signature is intentionally narrow:
        # shareManager() identifies the share-accounting component and
        # getAssetCount() identifies the Core Vault asset registry.
        if _should_yield_probe("shareManager", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="shareManager()")[0:4],
                function="shareManager",
                data=b"",
                extra_data=None,
            )

        if _should_yield_probe("getAssetCount", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="getAssetCount()")[0:4],
                function="getAssetCount",
                data=b"",
                extra_data=None,
            )

        # Securitize Digital Securities Protocol (DS Protocol) tokens are
        # permissioned ERC-20 securities rather than ERC-4626 vaults. The
        # public service-id constant identifies the DSToken contract surface.
        # https://github.com/securitize-io/dstoken
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="COMPLIANCE_SERVICE()")[0:4],
            function="COMPLIANCE_SERVICE",
            data=b"",
            extra_data=None,
        )

        # Rysk Premium LiquidityPool. The custom EpochPriceSet lead event and this
        # protocol-specific accounting accessor together distinguish its
        # non-ERC-4626 LP shares.
        # https://etherscan.io/address/0x6ca8d390c37acc6883e96fa5283246fc39239741#code
        if _should_yield_probe("collateralAllocated", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="collateralAllocated()")[0:4],
                function="collateralAllocated",
                data=b"",
                extra_data=None,
            )

        if _should_yield_probe("collateralAsset", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="collateralAsset()")[0:4],
                function="collateralAsset",
                data=b"",
                extra_data=None,
            )

        # ====================
        # Protocol-specific probes - some filtered by chain_id
        # ====================

        # IPOR - Ethereum, Base, Arbitrum only
        # See ipor/vault.py
        if _should_yield_probe("getPerformanceFeeData", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="getPerformanceFeeData()")[0:4],
                function="getPerformanceFeeData",
                data=b"",
                extra_data=None,
            )

        # Harvest Finance
        # https://github.com/harvest-finance/harvest/blob/14420a4444c6aaa7bf0d2303a5888feb812a0521/contracts/Vault.sol#L86C12-L86C26
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="vaultFractionToInvestDenominator()")[0:4],
            function="vaultFractionToInvestDenominator",
            data=b"",
            extra_data=None,
        )

        # ERC-7540 async vault detection
        # function isOperator(address controller, address operator) external returns (bool);
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="isOperator(address,address)")[0:4],
            function="isOperator",
            data=double_address,
            extra_data=None,
        )

        # Baklava Space - disabled (not found in data)
        # BRT2: vAMM
        # https://basescan.org/address/0x49AF8CAf88CFc8394FcF08Cf997f69Cee2105f2b#readProxyContract
        if _should_yield_probe("outputToLp0Route", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="outputToLp0Route(uint256)")[0:4],
                function="outputToLp0Route",
                data=zero_uint_payload,
                extra_data=None,
            )

        # Astrolab - disabled (not found in data)
        # https://basescan.org/address/0x2aeB4A62f40257bfC96D5be55519f70DB871c744#readContract
        if _should_yield_probe("agent", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="agent()")[0:4],
                function="agent",
                data=b"",
                extra_data=None,
            )

        # Gains Network / gToken vaults
        # https://github.com/0xOstium/smart-contracts-public/blob/da3b944623bef814285b7f418d43e6a95f4ad4b1/src/OstiumVault.sol#L243
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="maxDiscountP()")[0:4],
            function="maxDiscountP",
            data=b"",
            extra_data=None,
        )

        # Gains Network tranches
        # https://basescan.org/address/0x944766f715b51967E56aFdE5f0Aa76cEaCc9E7f9#readProxyContract
        # https://github.com/GainsNetwork/gTrade-v6.1/tree/main
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="depositCap()")[0:4],
            function="depositCap",
            data=b"",
            extra_data=None,
        )

        # Morpho V1
        # Moonwell runs on Morpho
        # https://basescan.org/address/0x6b13c060F13Af1fdB319F52315BbbF3fb1D88844#readContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="MORPHO()")[0:4],
            function="MORPHO",
            data=b"",
            extra_data=None,
        )

        # An unattributed VaultMorpho implementation adds a global deposit cap.
        # Bind the stored contract interface without a provider: the existing
        # batch reader executes the call alongside the other detection calls.
        # The contract proxy checksums the address; restore the caller's form
        # so every probe for one vault carries an identical address string.
        cap_call = EncodedCall.from_contract_call(get_deployed_contract(Web3(), "vault_morpho/VaultMorpho.json", address).functions.tvlCap(), extra_data=None)
        cap_call.address = address
        yield cap_call

        # Morpho V2 - newer adapter-based architecture
        # https://docs.morpho.org/learn/concepts/vault-v2/
        # https://arbiscan.io/address/0xbeefff13dd098de415e07f033dae65205b31a894
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="adaptersLength()")[0:4],
            function="adaptersLength",
            data=b"",
            extra_data=None,
        )

        # ERC-7575 detection
        # interface IERC7575 is IERC4626 { function share() external view returns (address); }
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="share()")[0:4],
            function="share",
            data=b"",
            extra_data=None,
        )

        # Arcus pToken vaults on Robinhood Chain expose a shared bridge-vault
        # address. Keep this single uncommon selector tightly constrained to
        # the reviewed chain.
        # https://tradingstrategy.ai/vaults/hood-3x-long
        if _should_yield_probe("bridgeVault", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="bridgeVault()")[0:4],
                function="bridgeVault",
                data=b"",
                extra_data=None,
            )

        # NestVaultCore exposes its configured operator registry. Restricting
        # the probe to Nest's published deployment chains prevents this generic
        # accessor from classifying unrelated ERC-7540/ERC-7575 vaults.
        # https://github.com/plumenetwork/nest-protocol/blob/main/contracts/NestVaultCore.sol
        if _should_yield_probe("operatorRegistry", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="operatorRegistry()")[0:4],
                function="operatorRegistry",
                data=b"",
                extra_data=None,
            )

        # Kiln OmniVaults
        # https://docs.kiln.fi/v1/kiln-products/omnivaults/security/source-code
        # https://arbiscan.io/address/0x19A0F016Ac3989e754ab8216810beD8503bDA37e#readProxyContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="additionalRewardsStrategy()")[0:4],
            function="additionalRewardsStrategy",
            data=b"",
            extra_data=None,
        )

        # Symbiotic Core V2 vaults use a dedicated WithdrawalQueue. The
        # predecessor Core V1 vault also exposes delegator(), so this V2-only
        # accessor is used to identify V2 vaults.
        # https://github.com/symbioticfi/core/blob/main/src/interfaces/vault/IVaultV2.sol
        if _should_yield_probe("withdrawalQueue", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="withdrawalQueue()")[0:4],
                function="withdrawalQueue",
                data=b"",
                extra_data=None,
            )

        # Older Lagoon releases.
        # https://basescan.org/address/0x6a5ea384e394083149ce39db29d5787a658aa98a#readContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="MAX_MANAGEMENT_RATE()")[0:4],
            function="MAX_MANAGEMENT_RATE",
            data=b"",
            extra_data=None,
        )

        # Recent Lagoon deployments expose this protocol-specific accessor.
        # https://github.com/hopperlabsxyz/lagoon-v0/blob/v0.5.0/src/v0.5.0/Vault.sol
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="isTotalAssetsValid()")[0:4],
            function="isTotalAssetsValid",
            data=b"",
            extra_data=None,
        )
        # T3tris - ERC-4626-derived asynchronous vaults on Arbitrum and Robinhood.
        # Live app ABI exposes this protocol-specific accounting getter.
        # https://app.t3tris.finance/vaults
        if _should_yield_probe("getGrossTVL", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="getGrossTVL()")[0:4],
                function="getGrossTVL",
                data=b"",
                extra_data=None,
            )

        # Yearn V2
        # https://etherscan.io/address/0x4cE9c93513DfF543Bc392870d57dF8C04e89Ba0a#readContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="GOV()")[0:4],
            function="GOV",
            data=b"",
            extra_data=None,
        )

        # Yearn TokenizedStrategy compounders (Solidity).
        # Both legacy and modern strategy instances expose this version marker.
        # https://etherscan.io/address/0xD377919FA87120584B21279a491F82D5265A139c#code
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="apiVersion()")[0:4],
            function="apiVersion",
            data=b"",
            extra_data=None,
        )

        # Yearn V3 (Vyper)
        # https://polygonscan.com/address/0xa013fbd4b711f9ded6fb09c1c0d358e2fbc2eaa0#readContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="get_default_queue()")[0:4],
            function="get_default_queue",
            data=b"",
            extra_data=None,
        )

        # Superform
        # https://basescan.org/address/0x84d7549557f0fb69efbd1229d8e2f350b483c09b#readContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="THIS_CHAIN_ID()")[0:4],
            function="THIS_CHAIN_ID",
            data=b"",
            extra_data=None,
        )

        # Superform (alternative)
        # https://etherscan.io//address/0x862c57d48becB45583AEbA3f489696D22466Ca1b#readProxyContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="METADEPOSIT_TYPEHASH()")[0:4],
            function="METADEPOSIT_TYPEHASH",
            data=b"",
            extra_data=None,
        )

        # Term Finance - Ethereum, Plasma, Avalanche only
        # https://etherscan.io/address/0xa10c40f9e318b0ed67ecc3499d702d8db9437228#readProxyContract
        if _should_yield_probe("repoTokenHoldings", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="repoTokenHoldings()")[0:4],
                function="repoTokenHoldings",
                data=b"",
                extra_data=None,
            )

        # Euler V1
        # https://basescan.org/address/0x30a9a9654804f1e5b3291a86e83eded7cf281618#code
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="MODULE_VAULT()")[0:4],
            function="MODULE_VAULT",
            data=b"",
            extra_data=None,
        )

        # EulerEarn - Metamorpho-based metavault for Euler ecosystem
        # https://github.com/euler-xyz/euler-earn
        # https://snowtrace.io/address/0xE1A62FDcC6666847d5EA752634E45e134B2F824B
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="supplyQueueLength()")[0:4],
            function="supplyQueueLength",
            data=b"",
            extra_data=None,
        )

        # Umami - Arbitrum only
        # https://arbiscan.io/address/0x5f851f67d24419982ecd7b7765defd64fbb50a97#readContract
        if _should_yield_probe("aggregateVault", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="aggregateVault()")[0:4],
                function="aggregateVault",
                data=b"",
                extra_data=None,
            )

        # Plutus - Arbitrum only
        if _should_yield_probe("SAY_TRADER_ROLE", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="SAY_TRADER_ROLE()")[0:4],
                function="SAY_TRADER_ROLE",
                data=b"",
                extra_data=None,
            )

        # Bulla Network Factoring V2
        # https://arbiscan.io/address/0xc099773267308D8e9E805f47EABf9ab13bBc9e37#code
        #
        # The Bulla DAO fee-recipient getter is specific to Bulla Factoring
        # vaults. This is intentionally the only Bulla-specific ABI probe.
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="bullaDao()")[0:4],
            function="bullaDao",
            data=b"",
            extra_data=None,
        )

        # D2 Finance
        # https://arbiscan.io/address/0x75288264fdfea8ce68e6d852696ab1ce2f3e5004#code
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="getCurrentEpochInfo()")[0:4],
            function="getCurrentEpochInfo",
            data=b"",
            extra_data=None,
        )

        # Untangled Finance - Polygon, Arbitrum only
        # https://app.untangled.finance/
        # https://arbiscan.io/address/0x4a3f7dd63077cde8d7eff3c958eb69a3dd7d31a9#code
        if _should_yield_probe("claimableKeeper", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="claimableKeeper()")[0:4],
                function="claimableKeeper",
                data=b"",
                extra_data=None,
            )

        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="MaatAddressProvider()")[0:4],
            function="MaatAddressProvider",
            data=b"",
            extra_data=None,
        )

        # Yearn TokenizedStrategy / Fluid conflicting
        # https://arbiscan.io/address/0xb739ae19620f7ecb4fb84727f205453aa5bc1ad2#code
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="tradeFactory()")[0:4],
            function="tradeFactory",
            data=b"",
            extra_data=None,
        )

        # Goat Protocol
        # https://github.com/goatfi/contracts
        # https://github.com/goatfi/contracts/blob/main/src/infra/multistrategy/Multistrategy.sol
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="DEGRADATION_COEFFICIENT()")[0:4],
            function="DEGRADATION_COEFFICIENT",
            data=b"",
            extra_data=None,
        )

        # USDai - Arbitrum only
        # https://arbiscan.io/address/0xc0540184de0e42eab2b0a4fc35f4817041001e85#code
        if _should_yield_probe("bridgedSupply", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="bridgedSupply()")[0:4],
                function="bridgedSupply",
                data=b"",
                extra_data=None,
            )

        # Autopool (Tokemak)
        # https://arbiscan.io/address/0xf63b7f49b4f5dc5d0e7e583cfd79dc64e646320c#readProxyContract
        # https://github.com/Tokemak/v2-core-pub
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="autoPoolStrategy()")[0:4],
            function="autoPoolStrategy",
            data=b"",
            extra_data=None,
        )

        # NashPoint - Arbitrum only
        # https://arbiscan.io/address/0x6ca200319a0d4127a7a473d6891b86f34e312f42#readContract
        if _should_yield_probe("validateComponentRatios", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="validateComponentRatios()")[0:4],
                function="validateComponentRatios",
                data=b"",
                extra_data=None,
            )

        # Llama Lend (LLAMMA) - Ethereum, Optimism, Arbitrum only
        # https://arbiscan.io/address/0xe296ee7f83d1d95b3f7827ff1d08fe1e4cf09d8d#code
        if _should_yield_probe("borrowed_token", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="borrowed_token()")[0:4],
                function="borrowed_token",
                data=b"",
                extra_data=None,
            )

        # Summer Earn
        # https://arbiscan.io/address/0xe296ee7f83d1d95b3f7827ff1d08fe1e4cf09d8d#code
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="ADMIRALS_QUARTERS_ROLE()")[0:4],
            function="ADMIRALS_QUARTERS_ROLE",
            data=b"",
            extra_data=None,
        )

        # Silo Finance
        # https://arbiscan.io/address/0xacb7432a4bb15402ce2afe0a7c9d5b738604f6f9#readContract
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="utilizationData()")[0:4],
            function="utilizationData",
            data=b"",
            extra_data=None,
        )

        # TrueFi - Ethereum, BSC, Arbitrum only
        # https://github.com/TrueFi-Protocol
        # https://arbiscan.io/address/0x8626a4234721A605Fc84Bb49d55194869Ae95D98#readContract
        if _should_yield_probe("depositController", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="depositController()")[0:4],
                function="depositController",
                data=b"",
                extra_data=None,
            )

        # Yearn Morpho Compounder strategy - uses auction() for reward liquidation
        # https://etherscan.io/address/0x6D2981FF9b8d7edbb7604de7A65BAC8694ac849F
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="auction()")[0:4],
            function="auction",
            data=b"",
            extra_data=None,
        )

        # Yearn TokenizedStrategy - vault() points to parent vault
        # https://etherscan.io/address/0x6D2981FF9b8d7edbb7604de7A65BAC8694ac849F
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="vault()")[0:4],
            function="vault",
            data=b"",
            extra_data=None,
        )

        # Teller Protocol - LenderCommitmentGroup_Pool_V2 long-tail lending pools
        # https://basescan.org/address/0x13cd7cf42ccbaca8cd97e7f09572b6ea0de1097b
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="TELLER_V2()")[0:4],
            function="TELLER_V2",
            data=b"",
            extra_data=None,
        )

        # Buoy's cached seven-word accounting snapshot; no Core precompile reads.
        if chain_id == 999:
            yield EncodedCall.from_keccak_signature(address=address, signature=Web3.keccak(text="getNavSnapshot()")[0:4], function="getNavSnapshot", data=b"", extra_data=None)

        # Upshift - TokenizedAccount vaults built on August infrastructure
        # https://etherscan.io/address/0x69fc3f84fd837217377d9dae0212068ceb65818e
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="settlementAccount()")[0:4],
            function="settlementAccount",
            data=b"",
            extra_data=None,
        )

        # Upshift multi-asset vaults - RockawayX Tori and Earn ctUSD
        # These vault proxies do not expose ERC-20 share metadata or the
        # standard ERC-4626 totalAssets()/convertToAssets() surface directly.
        # Probe one implementation-specific method only; the adapter reads
        # ``lpTokenAddress()``, ``getSharePrice()`` and ``getTotalAssets()``
        # later after this feature flag routes the vault to UpshiftVault.
        # https://etherscan.io/address/0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2#code
        # Unrestricted: Upshift multi-asset vaults may appear on any chain, so
        # probe on every chain rather than gating via CHAIN_RESTRICTED_PROBES.
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="assetsWhitelistAddress()")[0:4],
            function="assetsWhitelistAddress",
            data=b"",
            extra_data=None,
        )

        # Centrifuge - Ethereum, Base, Arbitrum only
        # LiquidityPool vaults for RWA financing
        # https://etherscan.io/address/0xa702ac7953e6a66d2b10a478eb2f0e2b8c8fd23e
        # https://github.com/centrifuge/liquidity-pools
        if _should_yield_probe("poolId", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="poolId()")[0:4],
                function="poolId",
                data=b"",
                extra_data=None,
            )

        # Centrifuge wards call for additional verification
        if _should_yield_probe("wards", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="wards(address)")[0:4],
                function="wards",
                data=zero_address_payload,
                extra_data=None,
            )

        # Royco Protocol - Ethereum, Arbitrum, Berachain only
        # WrappedVault contracts with reward distribution
        # https://etherscan.io/address/0x887d57a509070a0843c6418eb5cffc090dcbbe95
        if _should_yield_probe("previewRateAfterDeposit", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="previewRateAfterDeposit(address,uint256)")[0:4],
                function="previewRateAfterDeposit",
                data=eth_abi.encode(["address", "uint256"], [ZERO_ADDRESS_STR, 0]),
                extra_data=None,
            )

        # Royco tranche vaults - senior/junior tranche accounting interface
        # https://etherscan.io/address/0x059bc7aa5000a26aae2601cfbf060653adf8fd91
        # https://etherscan.io/address/0x1ba515a409dd702105415cdaae439059aa0b402a
        if _should_yield_probe("getRawNAV", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="getRawNAV()")[0:4],
                function="getRawNAV",
                data=b"",
                extra_data=None,
            )

        # Gearbox Protocol - PoolV3 lending pools that return "POOL" from contractType()
        # https://github.com/Gearbox-protocol/core-v3/blob/main/contracts/pool/PoolV3.sol
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="contractType()")[0:4],
            function="contractType",
            data=b"",
            extra_data=None,
        )

        # Gearbox Protocol - PoolV3 lending pools on Ethereum mainnet (older deployment without contractType())
        # poolQuotaKeeper() is unique to Gearbox PoolV3 contracts
        # https://etherscan.io/address/0x4d56c9cba373ad39df69eb18f076b7348000ae09
        yield EncodedCall.from_keccak_signature(
            address=address,
            signature=Web3.keccak(text="poolQuotaKeeper()")[0:4],
            function="poolQuotaKeeper",
            data=b"",
            extra_data=None,
        )

        # Curvance Protocol - Monad only
        # BorrowableCToken and other cToken vaults have marketManager()
        # https://github.com/curvance/curvance-contracts
        # https://monadscan.com/address/0xad4aa2a713fb86fbb6b60de2af9e32a11db6abf2
        if _should_yield_probe("marketManager", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="marketManager()")[0:4],
                function="marketManager",
                data=b"",
                extra_data=None,
            )

        # Singularity Finance DynaVaults - Base only
        # routerRegistry() returns the address of the router registry contract
        # https://basescan.org/address/0xdf71487381Ab5bD5a6B17eAa61FE2E6045A0e805
        if _should_yield_probe("routerRegistry", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="routerRegistry()")[0:4],
                function="routerRegistry",
                data=b"",
                extra_data=None,
            )

        # Brink vaults - Mantle only
        # Uses modified events (DepositFunds/WithdrawFunds) instead of standard ERC-4626
        # https://mantlescan.xyz/address/0xE12EED61E7cC36E4CF3304B8220b433f1fD6e254
        if _should_yield_probe("strategist", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="strategist()")[0:4],
                function="strategist",
                data=b"",
                extra_data=None,
            )

        if _should_yield_probe("vaultManager", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="vaultManager()")[0:4],
                function="vaultManager",
                data=b"",
                extra_data=None,
            )

        # Accountable Capital
        # AccountableAsyncRedeemVault with ERC-7540 async redemption queue
        # https://monadscan.com/address/0x58ba69b289De313E66A13B7D1F822Fc98b970554
        # https://etherscan.io/address/0xb9c317cAE7dd05eCb0c0925020e529934c96f84D
        # https://robinhoodchain.blockscout.com/address/0x24b84023c8e4da635be228c380c09bfe5271bf9d
        if _should_yield_probe("strategy", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="strategy()")[0:4],
                function="strategy",
                data=b"",
                extra_data=None,
            )

        if _should_yield_probe("queue", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="queue()")[0:4],
                function="queue",
                data=b"",
                extra_data=None,
            )

        # Sentiment - HyperEVM only
        # SuperPool vault aggregator with POOL() returning the singleton Pool contract
        # https://github.com/sentimentxyz/protocol-v2
        # https://hyperevmscan.io/address/0xe45e7272da7208c7a137505dfb9491e330bf1a4e
        if _should_yield_probe("POOL", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="POOL()")[0:4],
                function="POOL",
                data=b"",
                extra_data=None,
            )

        # Frax Fraxlend lending pairs. FraxlendPairDeployer emits LogDeploy for
        # event discovery and seeds every pair through a standard Deposit event.
        # DEPLOYER_ADDRESS() is the pair's single immutable family discriminator.
        # https://github.com/FraxFinance/fraxlend/blob/main/src/contracts/FraxlendPairAccessControl.sol
        # https://github.com/FraxFinance/fraxlend/blob/main/src/contracts/FraxlendPairDeployer.sol
        # https://etherscan.io/address/0x0601b72bef2b3f09e9f48b7d60a8d7d2d3800c6e#code
        if _should_yield_probe("DEPLOYER_ADDRESS", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="DEPLOYER_ADDRESS()")[0:4],
                function="DEPLOYER_ADDRESS",
                data=b"",
                extra_data=None,
            )

        # Aave (v4) Tokenization Spoke - Ethereum only
        # ERC-4626 spoke wrapping a Hub asset; SPOKE_REVISION() is a spoke-specific accessor.
        # https://etherscan.io/address/0x531E90a2376902DE8915789Fcc1075e3B0c153E7#readProxyContract
        if _should_yield_probe("SPOKE_REVISION", chain_id):
            yield EncodedCall.from_keccak_signature(
                address=address,
                signature=Web3.keccak(text="SPOKE_REVISION()")[0:4],
                function="SPOKE_REVISION",
                data=b"",
                extra_data=None,
            )


def _is_nonzero_abi_address(result: EncodedCallResult) -> bool:
    """Check whether a multicall probe returned an ABI-encoded non-zero address.

    :param result:
        Result returned by the address accessor probe.
    :return:
        ``True`` when the result is a non-zero ABI-encoded address.
    """
    return result.success and len(result.result) == ABI_ENCODED_ADDRESS_LENGTH and int.from_bytes(result.result, byteorder="big") != 0


def _is_abi_encoded_boolean(result: EncodedCallResult) -> bool:
    """Check whether a probe returned an ABI-encoded boolean.

    :param result:
        Result returned by the boolean accessor probe.

    :return:
        ``True`` when the result is a valid ABI boolean, whether its value is
        true or false.
    """
    return result.success and len(result.result) == ABI_ENCODED_ADDRESS_LENGTH and int.from_bytes(result.result, byteorder="big") in {0, 1}


def _has_ember_vault_interface(calls: dict[str, EncodedCallResult]) -> bool:
    """Identify an Ember vault from its redemption queue and ERC-4626 interface.

    The queue getter is specific to the Ember interface among the bundled ABIs.
    Reuse the generic probes to check share conversion and reject permissive
    fallbacks. An empty queue is a valid result.

    :param calls: Probe replies keyed by function name.
    :return: Whether the replies identify the Ember vault interface.
    """
    queue = calls.get("getPendingWithdrawalsLength")
    shares = calls.get("convertToShares")
    if queue is None or shares is None:
        return False
    return queue.success and shares.success and len(queue.result) == len(shares.result) == ABI_ENCODED_UINT256_LENGTH and not calls["EVM IS BROKEN SHIT"].success


def identify_vault_features(
    address: HexAddress,
    calls: dict[str, EncodedCallResult],
    debug_text: str | None,
    chain_id: int | None = None,
) -> set[ERC4626Feature]:
    """Based on multicall results, create the feature flags for the vault..

    :param calls:
        Call name -> result
    """

    # Keep explicit assignments for other protocols ahead of interface detection.
    # Ember addresses are only a fallback when its own probes do not match.
    hardcoded_features = _get_hardcoded_protocol_features(address, chain_id=chain_id)
    if hardcoded_features is not None and ERC4626Feature.ember_like not in hardcoded_features:
        return hardcoded_features

    if _has_ember_vault_interface(calls):
        return {ERC4626Feature.ember_like}

    if hardcoded_features is not None:
        return hardcoded_features

    features = set()

    # Example probe list
    #
    # EVM IS BROKEN SHIT False
    # name True
    # convertToShares True
    # getPerformanceFeeData False
    # vaultFractionToInvestDenominator False
    # isOperator False
    # outputToLp0Route False
    # agent False
    # depositCap False
    # MORPHO False
    # share False
    # additionalRewardsStrategy False
    # MAX_MANAGEMENT_RATE False
    # GOV False
    # isShutdown False
    # THIS_CHAIN_ID False
    # METADEPOSIT_TYPEHASH False
    # profitMaxUnlockTime True
    # MODULE_VAULT False

    # If a call to an function which cannot exist succeeds, the contract is broken
    if calls["EVM IS BROKEN SHIT"].success:
        return {ERC4626Feature.broken}

    # Pear conversions read HyperCore precompiles unavailable at some numbered
    # blocks. The factory getter reads EVM storage and identifies the deployment
    # independently of the generic conversion test.
    pear_factory = calls.get("pear_factory")
    if chain_id == PEAR_CHAIN_ID and pear_factory is not None and pear_factory.success and pear_factory.result == eth_abi.encode(["address"], [PEAR_VAULT_FACTORY]):
        return {ERC4626Feature.pear_like}

    if calls["shareManager"].success and calls["getAssetCount"].success:
        features.add(ERC4626Feature.mellow_like)

    # Securitize DSTokens deliberately extend ERC-20, but do not implement
    # ERC-4626's convertToShares(). Detect them before the generic ERC-4626
    # failure branch and protocol-specific non-ERC-4626 probes below.
    if (compliance_service := calls.get("COMPLIANCE_SERVICE")) and compliance_service.success:
        return {ERC4626Feature.securitize_like}

    buoy_snapshot = calls.get("getNavSnapshot")
    if chain_id == 999 and buoy_snapshot is not None and buoy_snapshot.success and len(buoy_snapshot.result) == 224:
        return {ERC4626Feature.buoy_like}

    rysk_allocated = calls.get("collateralAllocated")
    rysk_asset = calls.get("collateralAsset")
    convert_to_shares = calls["convertToShares"]
    is_non_erc_4626 = not convert_to_shares.success and len(convert_to_shares.result) != ABI_ENCODED_UINT256_LENGTH
    if rysk_allocated is not None and rysk_asset is not None:
        has_rysk_shape = rysk_allocated.success and len(rysk_allocated.result) == ABI_ENCODED_UINT256_LENGTH and _is_nonzero_abi_address(rysk_asset)
        if is_non_erc_4626 and has_rysk_shape:
            # Rysk publishes operational test pools whose onchain token names begin
            # with "Rysk Internal". Do not export those as user-facing products.
            raw_name = calls["name"].result.lower()
            if b"rysk internal" not in raw_name:
                features.update({ERC4626Feature.rysk_premium_like, ERC4626Feature.share_price_equivalence})

    if calls["assetsWhitelistAddress"].success:
        features.add(ERC4626Feature.upshift_like)
        features.add(ERC4626Feature.upshift_multi_asset_like)

    # Should return uint256 share count. Broken proxies may return 0x or similar response.
    if is_non_erc_4626:
        # Not ERC-4626 vault
        if any(feature in features for feature in (ERC4626Feature.mellow_like, ERC4626Feature.upshift_multi_asset_like, ERC4626Feature.rysk_premium_like)):
            return features
        return {ERC4626Feature.broken}

    if calls["getPerformanceFeeData"].success and len(calls["getPerformanceFeeData"].result) == 64:
        # File 21 of 47 : PlasmaVaultStorageLib.sol
        #     /// @custom:storage-location erc7201:io.ipor.PlasmaVaultPerformanceFeeData
        #     struct PerformanceFeeData {
        #         address feeManager;
        #         uint16 feeInPercentage;
        #     }
        features.add(ERC4626Feature.ipor_like)

    if calls["vaultFractionToInvestDenominator"].success:
        features.add(ERC4626Feature.harvest_finance)

    if calls["isOperator"].success:
        features.add(ERC4626Feature.erc_7540_like)

    if calls["agent"].success:
        features.add(ERC4626Feature.astrolab_like)

    if calls["depositCap"].success and ERC4626Feature.upshift_multi_asset_like not in features:
        features.add(ERC4626Feature.gains_tranche_like)

    if calls["maxDiscountP"].success:
        features.add(ERC4626Feature.gains_like)

    if calls["MORPHO"].success:
        features.add(ERC4626Feature.morpho_like)
        if calls["tvlCap"].success and len(calls["tvlCap"].result) == 32:
            features.add(ERC4626Feature.vault_morpho_like)

    # Morpho V2 - uses adaptersLength() instead of MORPHO()
    # Must check that MORPHO() fails to distinguish from V1
    if calls["adaptersLength"].success and not calls["MORPHO"].success:
        features.add(ERC4626Feature.morpho_v2_like)

    # Triggered by USDai
    # TODO: Any better ways to check this?
    if calls["share"].success:
        features.add(ERC4626Feature.erc_7575_like)

    # Arcus pToken wrappers currently share one bridge-vault address. Restrict
    # both selector and classification to Robinhood Chain.
    if chain_id == ARCUS_CHAIN_ID and _is_nonzero_abi_address(calls["bridgeVault"]):
        bridge_vault = HexAddress("0x" + calls["bridgeVault"].result[-20:].hex())
        if bridge_vault == ARCUS_BRIDGE_VAULT:
            features.add(ERC4626Feature.arcus_like)

    # NestVaultCore exposes an operator registry; the probe is restricted to
    # Nest's published deployment chains to avoid unrelated async vaults.
    if calls["operatorRegistry"].success:
        features.add(ERC4626Feature.nest_like)

    if calls["additionalRewardsStrategy"].success:
        features.add(ERC4626Feature.kiln_metavault_like)

    # The V2-only withdrawal queue gives a compact Symbiotic identification signal.
    if _is_nonzero_abi_address(calls["withdrawalQueue"]):
        features.add(ERC4626Feature.symbiotic_like)

    # Legacy releases expose MAX_MANAGEMENT_RATE(). Recent releases expose the
    # Lagoon-specific total-assets-validity accessor instead.
    lagoon_recent_interface = _is_abi_encoded_boolean(calls["isTotalAssetsValid"])
    if calls["MAX_MANAGEMENT_RATE"].success or lagoon_recent_interface:
        if ERC4626Feature.erc_7540_like in features:
            features.add(ERC4626Feature.lagoon_like)
        else:
            # False positive: contract has a Lagoon-specific accessor but lacks
            # ERC-7540 isOperator(), so it is not a real Lagoon vault.
            # E.g. 0x7be599a641c6b99a5d7c8beb062fc3915ff9dd4f on Base.
            logger.warning("Vault has Lagoon-specific accessors but lacks ERC-7540 isOperator, skipping Lagoon classification: %s", debug_text)

    if calls["getGrossTVL"].success:
        features.add(ERC4626Feature.t3tris_like)

    if calls["GOV"].success or calls["apiVersion"].success:
        features.add(ERC4626Feature.yearn_compounder_like)

    if calls["get_default_queue"].success:
        features.add(ERC4626Feature.yearn_v3_like)

    if calls["THIS_CHAIN_ID"].success or calls["METADEPOSIT_TYPEHASH"].success:
        features.add(ERC4626Feature.superform_like)

    if calls["repoTokenHoldings"].success:
        features.add(ERC4626Feature.term_finance_like)

    if calls["MODULE_VAULT"].success:
        features.add(ERC4626Feature.euler_like)

    # EulerEarn - Metamorpho-based metavault
    # Must check supplyQueueLength AND curator to distinguish from other protocols
    # https://snowtrace.io/address/0xE1A62FDcC6666847d5EA752634E45e134B2F824B
    if calls["supplyQueueLength"].success:
        features.add(ERC4626Feature.euler_earn_like)

    # https://arbiscan.io/address/0x5f851f67d24419982ecd7b7765defd64fbb50a97#readContract
    if calls["aggregateVault"].success:
        features.add(ERC4626Feature.umami_like)

    # https://arbiscan.io/address/0x0f49730bc6ba3a3024d32131c1da7168d226e737#code
    if calls["SAY_TRADER_ROLE"].success:
        features.add(ERC4626Feature.plutus_like)

    if calls["bullaDao"].success:
        features.add(ERC4626Feature.bulla_like)

    if calls["getCurrentEpochInfo"].success:
        features.add(ERC4626Feature.d2_like)

    if calls["claimableKeeper"].success:
        features.add(ERC4626Feature.untangled_like)
        features.add(ERC4626Feature.erc_7540_like)

    if calls["tradeFactory"].success:
        features.add(ERC4626Feature.yearn_tokenised_strategy)

    if calls["DEGRADATION_COEFFICIENT"].success:
        features.add(ERC4626Feature.goat_like)

    # Aave v4 Tokenization Spoke - SPOKE_REVISION() accessor is unique to the spoke
    if calls["SPOKE_REVISION"].success:
        features.add(ERC4626Feature.aave_like)

    if calls["bridgedSupply"].success:
        features.add(ERC4626Feature.usdai_like)
        features.add(ERC4626Feature.erc_7540_like)
        features.add(ERC4626Feature.erc_7575_like)

    if calls["autoPoolStrategy"].success:
        features.add(ERC4626Feature.autopool_like)

    if calls["validateComponentRatios"].success:
        features.add(ERC4626Feature.nashpoint_like)
        features.add(ERC4626Feature.erc_7540_like)
        features.add(ERC4626Feature.erc_7575_like)

    if calls["borrowed_token"].success:
        features.add(ERC4626Feature.llamma_like)

    if calls["ADMIRALS_QUARTERS_ROLE"].success:
        features.add(ERC4626Feature.summer_like)

    if calls["utilizationData"].success:
        features.add(ERC4626Feature.silo_like)

    if calls["depositController"].success:
        features.add(ERC4626Feature.truefi_like)

    # Teller Protocol - LenderCommitmentGroup_Pool_V2
    # https://basescan.org/address/0x13cd7cf42ccbaca8cd97e7f09572b6ea0de1097b
    if calls["TELLER_V2"].success:
        features.add(ERC4626Feature.teller_like)

    # Upshift - TokenizedAccount vaults
    # https://etherscan.io/address/0x69fc3f84fd837217377d9dae0212068ceb65818e
    if calls["settlementAccount"].success:
        features.add(ERC4626Feature.upshift_like)

    # Centrifuge - LiquidityPool vaults for RWA financing
    # https://etherscan.io/address/0xa702ac7953e6a66d2b10a478eb2f0e2b8c8fd23e
    # Both poolId and trancheId must succeed for Centrifuge identification
    if calls["poolId"].success and calls["wards"].success:
        features.add(ERC4626Feature.centrifuge_like)
        features.add(ERC4626Feature.erc_7540_like)

    if calls["MaatAddressProvider"].success:
        features.discard(ERC4626Feature.fluid_like)
        features.add(ERC4626Feature.maat_like)

    # Royco Protocol - WrappedVault with reward distribution
    # https://etherscan.io/address/0x887d57a509070a0843c6418eb5cffc090dcbbe95
    if calls["previewRateAfterDeposit"].success:
        features.add(ERC4626Feature.royco_like)

    # Royco tranche vaults - senior/junior tranches use AssetClaims tuple accounting.
    # Keep this as a single probe because vault discovery can touch tens of thousands
    # of contracts. ``TRANCHE_TYPE()`` is still read later by the runtime adapter.
    if calls["getRawNAV"].success:
        features.add(ERC4626Feature.royco_tranche_like)

    # Gearbox Protocol - PoolV3 lending pools
    # contractType() returns "POOL" as bytes32 (newer deployments e.g. Plasma)
    # poolQuotaKeeper() is unique to PoolV3 (older Ethereum mainnet deployments)
    # https://github.com/Gearbox-protocol/core-v3/blob/main/contracts/pool/PoolV3.sol
    if calls["contractType"].success:
        try:
            contract_type = calls["contractType"].result
            if contract_type:
                # Decode bytes32 to string, strip null bytes
                decoded = contract_type.rstrip(b"\x00").decode("utf-8", errors="ignore")
                if decoded == "POOL":
                    features.add(ERC4626Feature.gearbox_like)
        except Exception:
            pass

    if calls["poolQuotaKeeper"].success:
        features.add(ERC4626Feature.gearbox_like)

    # Curvance Protocol - BorrowableCToken and other cToken vaults
    # marketManager() returns the IMarketManager address
    # https://github.com/curvance/curvance-contracts
    if calls["marketManager"].success:
        features.add(ERC4626Feature.curvance_like)

    # Singularity Finance DynaVaults
    # routerRegistry() returns the address of the router registry contract
    # https://basescan.org/address/0xdf71487381Ab5bD5a6B17eAa61FE2E6045A0e805
    if calls["routerRegistry"].success:
        features.add(ERC4626Feature.singularity_like)

    # Brink vaults
    # Uses modified events (DepositFunds/WithdrawFunds) instead of standard ERC-4626.
    # Both strategist() and vaultManager() must succeed for Brink identification.
    # https://mantlescan.xyz/address/0xE12EED61E7cC36E4CF3304B8220b433f1fD6e254
    if calls["strategist"].success and calls["vaultManager"].success:
        features.add(ERC4626Feature.brink_like)

    # Accountable Capital
    # AccountableAsyncRedeemVault with ERC-7540 async redemption queue.
    # Both strategy() and queue() must succeed for Accountable identification.
    # https://monadscan.com/address/0x58ba69b289De313E66A13B7D1F822Fc98b970554
    if calls["strategy"].success and calls["queue"].success:
        features.add(ERC4626Feature.accountable_like)

    # Sentiment - SuperPool vault aggregator
    # POOL() returns the singleton Pool contract address
    # https://github.com/sentimentxyz/protocol-v2
    # https://hyperevmscan.io/address/0xe45e7272da7208c7a137505dfb9491e330bf1a4e
    if calls["POOL"].success:
        features.add(ERC4626Feature.sentiment_like)

    # Frax Fraxlend lending pairs. DEPLOYER_ADDRESS() is immutable and shared
    # across historical FraxlendPair versions. Match its result against deployers
    # recovered from official LogDeploy events so third-party forks do not inherit
    # the Frax protocol attribution.
    fraxlend_deployer_result = calls["DEPLOYER_ADDRESS"]
    if fraxlend_deployer_result.success and len(fraxlend_deployer_result.result) == 32:
        (fraxlend_deployer,) = eth_abi.decode(["address"], fraxlend_deployer_result.result)
        reviewed_fraxlend_deployers = FRAXLEND_DEPLOYERS_BY_CHAIN.get(chain_id, frozenset())
        if HexAddress(fraxlend_deployer.lower()) in reviewed_fraxlend_deployers:
            features.add(ERC4626Feature.frax_like)

    # # TODO: No way separate from Goat Protocol, see test_superform
    # if calls["PROFIT_UNLOCK_TIME"].success:
    #    features.add(ERC4626Feature.superform_like)

    if len(features) > 4:
        # This contract somehow responses to all calls with success.
        # It is probably some sort of a broken proxy?
        # WARNING:eth_defi.erc_4626.scan:Could not read IPORVault 0xaa3868461c0d3B26F71ee177aF4242E3A3974DC2 ({<ERC4626Feature.gains_like: 'gains_like'>, <ERC4626Feature.astrolab_like: 'astrolab_like'>, <ERC4626Feature.morpho_like: 'morpho_like'>, <ERC4626Feature.erc_7540_like: 'erc_7540_like'>, <ERC4626Feature.kiln_metavault_like: 'kiln_metavault_like'>, <ERC4626Feature.erc_7575_like: 'erc_7575_like'>, <ERC4626Feature.harvest_finance: 'harvest_finance'>, <ERC4626Feature.lagoon_like: 'lagoon_like'>, <ERC4626Feature.ipor_like: 'ipor_like'>}): Node lacked state data when doing eth_call for block 0x1525af9
        return {ERC4626Feature.broken}

    # Panoptics do not expose any good calls we could get hold off.
    # For some minor protocols, we do not bother to read their contracts.
    name = calls["name"].result
    if name:
        name = name.decode("utf-8", errors="ignore")
        if "POPT-V1" in name:
            features.add(ERC4626Feature.panoptic_like)
        elif "Return Finance" in name:
            features.add(ERC4626Feature.panoptic_like)
        elif "ArcadiaV2" in name:
            features.add(ERC4626Feature.arcadia_finance_like)
        elif "BRT2" in name:
            features.add(ERC4626Feature.baklava_space_like)
        elif name == "Satoshi":
            features.add(ERC4626Feature.satoshi_stablecoin)
        elif "Morpho" in name and calls["auction"].success and calls["vault"].success:
            # Yearn Morpho Compounder strategy (TokenizedStrategy with auction mechanism)
            features.add(ERC4626Feature.yearn_morpho_compounder_like)
        elif "Athena" in name:
            features.add(ERC4626Feature.athena_like)
        elif "RightsToken" in name:
            features.add(ERC4626Feature.reserve_like)
        elif "Fluid" in name and not features & (FLUID_WRAPPER_FEATURES | {ERC4626Feature.maat_like}):
            features.add(ERC4626Feature.fluid_like)
        elif "Peapods" in name:
            features.add(ERC4626Feature.peapods_like)
        elif "Savings GYD" in name:
            features.add(ERC4626Feature.gyroscope)
        elif _is_hypurrfi_name(name):
            features.add(ERC4626Feature.hypurrfi_like)

    # Apply the reviewed Yearn list-membership marker after ABI and name probes.
    return add_yearn_registry_exclusion(chain_id, address, features)


def _is_hypurrfi_name(name: str) -> bool:
    """Check if name matches HypurrFi vault naming pattern.

    HypurrFi vault names start with "hy" and end with a hyphen followed by a digit.
    Example: "hyUSDXL (Purr) - 2"

    Note: The name parameter may contain ABI-encoding artifacts (null bytes, length prefixes)
    so we search for the pattern within the string rather than matching from the start.

    :param name:
        The vault name to check (may contain ABI-encoding artifacts)

    :return:
        True if the name matches HypurrFi pattern
    """
    import re

    if not name:
        return False
    # Search for pattern anywhere in the string to handle ABI-encoded data with null bytes
    # Pattern: starts with "hy", contains "-", ends with digit(s) before null bytes
    return bool(re.search(r"hy[^-]+-\s*\d+(?:\x00|$)", name, re.IGNORECASE))


#: Bump when shared external classification dependencies or deployment data
#: change. Pallas and AlphaPrimer registry values are versioned per chain by
#: :py:func:`eth_defi.erc_4626.lead_discovery_state.create_chain_classifier_signature`.
#:
#: Version 2 adds the Pallas Arbitrum deployments from
#: :py:mod:`eth_defi.erc_4626.vault_protocol.pallas.constants`.
VAULT_CLASSIFIER_VERSION = 2


def create_vault_classifier_signature() -> str:
    """Version classification helpers, probe definitions and module data together.

    This compatibility API includes comments and formatting. The live scanner
    uses :py:func:`eth_defi.erc_4626.lead_discovery_state.create_chain_classifier_signature`
    to exclude documentation and deployments on other chains. Both digests
    include the explicit version for shared external dependency changes.

    :return: Stable classifier provenance for finite-lived sidecars.
    """
    return hashlib.sha256(Path(__file__).read_bytes() + str(VAULT_CLASSIFIER_VERSION).encode()).hexdigest()


def probe_vaults(
    chain_id: int,
    web3factory: Web3Factory,
    addresses: list[HexAddress],
    block_identifier: BlockIdentifier,
    max_workers=8,
    progress_bar_desc: str | None = None,
    current_state: bool = False,
    greylist: frozenset[HexAddress] = frozenset(),
) -> Iterable[VaultFeatureProbe]:
    """Perform multicalls against each vault address to extract the features of the vault smart contract.

    Lead discovery calls this only for classifications that lack valid cached
    provenance. Results are buffered per address because a chunk can contain
    probes for multiple candidates. A task-local feature-probe counter is merged
    once into the phase accumulator even if a later chunk fails, preserving the
    physical cost of partial work without transferring parent counter history.

    :param greylist:
        Caller-selected targets on this chain; defaults to empty. Passed to the
        chunked reader for isolation while keeping transport failures strict,
        rather than recording an unavailable RPC response as a contract feature.
    :param chain_id: Chain namespace for probe selection and worker verification.
    :param web3factory: Worker connection factory with optional phase accounting.
    :param addresses: Candidate vault addresses selected for fresh ABI probes.
    :param block_identifier: Requested source block for historical/default probes.
    :param max_workers: Maximum concurrent joblib workers.
    :param progress_bar_desc: Optional label for observable probe progress.
    :param current_state:
        Live scans use threads. Live HyperEVM reads refresh a numeric head before
        each batch to stay within its execution window. Historical callers retain
        pinned blocks and the multiprocessing backend.

    :return:
        Iterator of what vault smart contract features we detected for each
        potential vault address. Results are grouped case-insensitively and
        yielded at most once per input address, using the caller's address form.
    :raise ValueError:
        If the reader returns a result for an address that was not requested.
    """

    assert type(chain_id) == int

    # IP Vault has one explicitly registered deployment and needs no ABI probes,
    # including when discovery uses this batched path instead of autodetection.
    if chain_id == ROYALTY_CHAIN_ID and any(address.lower() == ROYALTY_VAULT_ADDRESS for address in addresses):
        yield VaultFeatureProbe(address=ROYALTY_VAULT_ADDRESS, features={ERC4626Feature.asseto_royalty_like})
        addresses = [address for address in addresses if address.lower() != ROYALTY_VAULT_ADDRESS]
        if not addresses:
            return

    probe_calls = list(create_probe_calls(addresses, chain_id=chain_id))

    # Decode features only once all subcalls have been collected for an address;
    # batching can split one candidate's ABI probes across multiple chunks.
    results_per_address: dict[HexAddress, dict] = defaultdict(dict)

    # Group by the caller's address, not the call's address string. Probes built
    # from a Web3 contract proxy, such as ``tvlCap()``, carry a checksummed
    # address while signature probes keep the caller's (usually lower-case)
    # form. Grouping by the raw string split each vault into a full result set
    # and a ``tvlCap``-only set that decoded as ``broken``, yielding two probes
    # per address and overwriting cached classifications.
    input_addresses = {address.lower(): address for address in addresses}

    parent_stats = getattr(web3factory, "rpc_request_stats", None)
    probe_stats = RPCRequestStats(operation="feature_probe") if parent_stats is not None else None
    try:
        for call_result in read_multicall_chunked(
            chain_id,
            web3factory,
            probe_calls,
            block_identifier=block_identifier,
            progress_bar_desc=progress_bar_desc,
            max_workers=max_workers,
            backend="threading" if current_state else "loky",
            rpc_request_stats=probe_stats,
            timestamped_results=False,
            refresh_current_block=current_state and chain_id == 999,
            greylist=greylist,
        ):
            address = input_addresses.get(call_result.call.address.lower())
            if address is None:
                # A result for an address we did not request would become an
                # extra, partial classification. Fail before callers persist it.
                raise ValueError(f"Vault probe returned a result for unrequested address {call_result.call.address} on chain {chain_id}")
            address_calls = results_per_address[address]
            address_calls[call_result.call.func_name] = call_result

    except Exception:
        # A failed pass cannot publish features, but count the fully served
        # candidates to measure the replay a future checkpoint could avoid.
        # Count served reverts as observations and exclude incomplete sets.
        expected_methods = defaultdict(set)
        for call in probe_calls:
            expected_methods[call.address.lower()].add(call.func_name)
        complete = sum(address_calls.keys() == expected_methods[address.lower()] for address, address_calls in results_per_address.items())
        logger.warning(
            "Vault feature probe interrupted chain=%d block=%s complete=%d candidates=%d counted_rpc_attempts=%s",
            chain_id,
            block_identifier,
            complete,
            len(input_addresses),
            probe_stats.calls.total() if probe_stats is not None else "unavailable",
        )
        raise
    finally:
        if parent_stats is not None:
            parent_stats.merge(probe_stats)

    for address, address_call_results in results_per_address.items():
        # Wrap with _ProbeResultsDict to handle missing probes from chain filtering
        wrapped_results = _ProbeResultsDict(address_call_results)
        features = identify_vault_features(address, wrapped_results, debug_text=f"vault: {address}", chain_id=chain_id)
        yield VaultFeatureProbe(
            address=address,
            features=features,
        )


# def detect_vault_features(
#     web3: Web3,
#     address: HexAddress | str,
#     verbose=True,
# ) -> set[ERC4626Feature]:
#     """Detect the ERC-4626 features of a vault smart contract.

#     - Protocols: Harvest, Lagoon, etc.
#     - Does support ERC-7540
#     - Very slow, only use in scripts and tutorials.
#     - Use to pass to :py:func:`create_vault_instance` to get a correct Python proxy class for the vault institated.
#     - Uses multicall batching with threading backend for efficient RPC calls

#     Example:

#     .. code-block:: python

#         features = detect_vault_features(web3, spec.vault_address, verbose=False)
#         logger.info("Detected vault features: %s", features)

#         vault = create_vault_instance(
#             web3,
#             spec.vault_address,
#             features=features,
#         )

#     :param verbose:
#         Disable for command line scripts
#     """

#     assert address.lower() not in BROKEN_VAULT_CONTRACTS, f"Vault {address} is known broken vault contract like, avoid"

#     hardcoded_flags = HARDCODED_PROTOCOLS.get(address.lower())
#     if hardcoded_flags:
#         features = hardcoded_flags
#         logger.debug("Using hardcoded vault features for %s: %s", address, features)
#         return hardcoded_flags

#     address = Web3.to_checksum_address(address)
#     logger.info("Detecting vault features for %s", address)
#     chain_id = web3.eth.chain_id
#     probe_calls = list(create_probe_calls([address], chain_id=chain_id))
#     block_number = web3.eth.block_number

#     # Use multicall batching with threading backend for efficient RPC calls
#     from eth_defi.event_reader.web3factory import SimpleWeb3Factory

#     web3factory = SimpleWeb3Factory(web3)

#     # TODO: the log output is super noisy here because of Anvil crappiness and warnings
#     results = {}
#     for call_result in read_multicall_chunked(
#         chain_id=chain_id,
#         web3factory=web3factory,
#         calls=probe_calls,
#         block_identifier=block_number,
#         max_workers=1,
#         backend="threading",
#         timestamped_results=False,
#     ):
#         if verbose:
#             logger.info("Result for %s: %s", call_result.call.func_name, call_result.success)
#         results[call_result.call.func_name] = call_result

#     # Wrap with _ProbeResultsDict to handle missing probes from chain filtering
#     wrapped_results = _ProbeResultsDict(results)
#     features = identify_vault_features(address, wrapped_results, debug_text=f"vault: {address}")
#     return features


def detect_vault_features(
    web3: Web3 | None = None,
    address: HexAddress | str | None = None,
    verbose=True,
    web3factory: Web3Factory | None = None,
    chunk_size: int = DETECT_VAULT_FEATURES_CHUNK_SIZE,
    greylist: frozenset[HexAddress] = frozenset(),
) -> set[ERC4626Feature]:
    """Detect the ERC-4626 features of a vault smart contract.

    - Protocols: Harvest, Lagoon, etc.
    - Does support ERC-7540
    - Use to pass to :py:func:`create_vault_instance` to get a correct Python proxy class for the vault institated.

    Probes ~50 protocol-specific function signatures against the contract and
    infers the protocol from which ones answer. The probes are packed into
    Multicall3 batches of :py:data:`DETECT_VAULT_FEATURES_CHUNK_SIZE`, so one
    detection costs a handful of JSON-RPC round-trips instead of one per probe.

    That matters most on an Anvil mainnet fork: an uncached vault resolves its
    state lazily from the upstream archive, so every extra round-trip added
    another upstream fetch, and a cold vault could exhaust the caller's read
    timeout before detection ever finished.

    .. code-block:: python

        features = detect_vault_features(web3, spec.vault_address, verbose=False)
        logger.info("Detected vault features: %s", features)
        vault = create_vault_instance(
            web3,
            spec.vault_address,
            features=features,
        )

    :param web3:
        Web3 connection to use.

        Legacy parameter, kept first for backwards compatibility. The private
        Multicall reader uses it directly, so existing
        ``detect_vault_features(web3, address)`` callers retain batching. Supply
        either a connection used as-is or a factory that creates it once.

    :param address:
        Vault smart contract address to probe.

    :param verbose:
        Disable for command line scripts

    :param web3factory:
        Factory that creates a Web3 connection when ``web3`` is omitted.

        Called once: chain/head selection and the private
        :py:class:`~eth_defi.event_reader.multicall_batcher.MultiprocessMulticallReader`
        use the same connection. An explicitly supplied ``web3`` takes precedence.
        The reader is constructed per
        call on purpose. ``read_multicall_chunked()`` caches worker-local sessions
        by chain, factory/provider identity and isolation policy. A private reader
        keeps one-off detection tied to the exact caller-owned connection rather
        than the lifetime of a reusable worker session.

    :param chunk_size:
        How many probe calls to pack into a single Multicall3 request.

        Defaults to :py:data:`DETECT_VAULT_FEATURES_CHUNK_SIZE`. Lower it if a
        node rejects a batch on gas or response-size limits; raising it trades
        that risk for fewer round-trips.

    :param greylist:
        Caller-selected isolated targets on this chain, empty by default. CLI
        entrypoints select chain policy; this library detector stays generic
        and retains strict transport failures.

    :return:
        Detected vault features, to pass to :py:func:`create_vault_instance`.
    """

    assert address.lower() not in BROKEN_VAULT_CONTRACTS, f"Vault {address} is known broken vault contract like, avoid"

    # Accept both calling conventions while retaining connection ownership.
    # Factory callers create their connection here; legacy callers supply the
    # exact Web3 instance the private reader must continue to use.
    assert web3 is not None or web3factory is not None, "Give either web3 or web3factory"
    if web3 is None:
        web3 = web3factory()

    chain_id = web3.eth.chain_id

    hardcoded_flags = _get_hardcoded_protocol_features(address, chain_id=chain_id)
    if hardcoded_flags and ERC4626Feature.ember_like not in hardcoded_flags:
        features = hardcoded_flags
        logger.debug("Using hardcoded vault features for %s: %s", address, features)
        return hardcoded_flags

    address = Web3.to_checksum_address(address)
    logger.info("Detecting vault features for %s", address)
    probe_calls = list(create_probe_calls([address], chain_id=chain_id))
    chamber_factory = CHAMBER_FACTORIES.get(chain_id)
    if chamber_factory:
        # Discovery already has registry evidence. Only a standalone address
        # probe needs to check whether the contract names the Chamber factory.
        pool = get_deployed_contract(web3, CHAMBER_POOL_ABI, address)
        probe_calls.append(EncodedCall.from_contract_call(pool.functions.factory()))
    block_number = web3.eth.block_number

    # Batch the probes through Multicall3 instead of issuing one eth_call each.
    #
    # Deliberately construct a private reader bound to *this* connection rather
    # than joining the reusable worker cache in read_multicall_chunked(). The
    # cache distinguishes provider and policy identity, but one-off detection
    # still owns an exact connection lifetime (including mutable fork state).
    # Reuse the connection already used for chain/head selection. Calling the
    # factory again would pay for setup twice and could probe a different fork
    # or provider from the one whose block and hardcoded features we selected.
    reader = MultiprocessMulticallReader(web3, batch_size=chunk_size, greylist=greylist)

    results = {}
    for call_result in reader.process_calls(
        block_identifier=block_number,
        calls=probe_calls,
    ):
        if verbose:
            logger.info("Result for %s: %s, error: %s", call_result.call.func_name, call_result.success, str(call_result.revert_exception))
        results[call_result.call.func_name] = call_result

    factory_result = results.get("factory")
    if chamber_factory and factory_result is not None and factory_result.success and factory_result.result == eth_abi.encode(["address"], [chamber_factory]):
        if address.lower() in fetch_managed_pools(web3, chain_id, block_number):
            return {ERC4626Feature.infinite_trading_like}

    # Wrap with _ProbeResultsDict to handle missing probes from chain filtering
    wrapped_results = _ProbeResultsDict(results)
    features = identify_vault_features(address, wrapped_results, debug_text=f"vault: {address}", chain_id=chain_id)
    return features


def create_vault_instance(
    web3: Web3,
    address: HexAddress | str,
    features: set[ERC4626Feature] | None = None,
    token_cache: dict | None = None,
    auto_detect: bool = False,
    default_block_identifier: BlockIdentifier | None = None,
    require_denomination_token: bool = False,
    current_deposit_permission: str | None = None,
) -> VaultBase | None:
    """Construct the vault adapter selected by :func:`get_vault_class`.

    Scanner and execution callers can reuse the features recorded at discovery.
    Given only an address, :func:`create_vault_instance_autodetect` probes the
    contracts before constructing the adapter. Guard deployment uses
    :func:`~eth_defi.erc_4626.vault_protocol.lagoon.deployment.setup_guard`
    to select the policy for its descriptor.

    :param web3: Connection to the chain containing the vault.
    :param address: Vault contract address on that chain.
    :param features: Previously detected features. An empty set selects the generic ERC-4626 adapter.
    :param token_cache: Optional shared token metadata cache passed to the adapter.
    :param auto_detect: Legacy flag requiring an empty feature set. Use
        :func:`create_vault_instance_autodetect` for onchain detection.

    :param default_block_identifier:
        Override block identifier for onchain metadata reads.

        Set to ``"latest"`` for freshly deployed vaults whose contracts
        do not exist at the safe-cached block number.

    :param require_denomination_token:
        If ``True``, accessing ``denomination_token`` will raise
        :py:exc:`RuntimeError` when the onchain lookup returns ``None``.

    :param current_deposit_permission:
        Optional fixed-block permission snapshot for adapters whose permission
        state must be indexed at chain level, currently Enzyme Onyx.

    :return:
        Configured adapter, or None for an unsupported detection.
    """

    if not features:
        features = set()

    if auto_detect:
        assert not features, "Do not pass features when auto-detecting vault type"

    spec = VaultSpec(web3.eth.chain_id, address.lower())
    kwargs = {
        "token_cache": token_cache,
        "features": features,
        "default_block_identifier": default_block_identifier,
        "require_denomination_token": require_denomination_token,
    }

    vault_class = get_vault_class(features)
    if vault_class is None:
        return None
    if current_deposit_permission is not None:
        from eth_defi.enzyme.onyx_vault import EnzymeVault

        if vault_class is EnzymeVault:
            kwargs["current_deposit_permission"] = current_deposit_permission
    return vault_class(web3, spec, **kwargs)


def get_vault_class(features: set[ERC4626Feature]) -> type[VaultBase] | None:
    """Select the adapter that :func:`create_vault_instance` would construct.

    Catalogue readers can check adapter capabilities without an RPC connection.
    A vault may advertise several interfaces, so the order below also defines
    which implementation handles its transactions.

    :param features: Detected catalogue flags. Mixed flags follow factory precedence.
    :return: Adapter class, or None for an unsupported detection.
    """
    if ERC4626Feature.infinite_trading_like in features:
        from eth_defi.erc_4626.vault_protocol.infinite_trading.vault import InfiniteTradingVault  # noqa: PLC0415 - Match the lazy protocol factory imports.

        return InfiniteTradingVault

    if ERC4626Feature.buoy_like in features:
        from eth_defi.erc_4626.vault_protocol.buoy.vault import BuoyVault

        return BuoyVault
    elif ERC4626Feature.mellow_like in features:
        from eth_defi.mellow.vault import MellowVault

        return MellowVault
    elif ERC4626Feature.enzyme_onyx_like in features:
        from eth_defi.enzyme.onyx_vault import EnzymeVault

        return EnzymeVault
    elif ERC4626Feature.enzyme_blue_like in features:
        from eth_defi.enzyme.blue_vault import EnzymeBlueVault

        return EnzymeBlueVault
    elif ERC4626Feature.gmx_gm in features:
        from eth_defi.gmx.vault import GMXMarketVault

        return GMXMarketVault
    elif ERC4626Feature.gmx_glv in features:
        from eth_defi.gmx.vault import GMXLiquidityVault

        return GMXLiquidityVault
    elif ERC4626Feature.yield_basis_lt in features:
        from eth_defi.yield_basis.vault import YieldBasisVault

        return YieldBasisVault
    elif ERC4626Feature.flying_tulip_stable_like in features:
        from eth_defi.erc_4626.vault_protocol.flying_tulip.vault import FlyingTulipStableVault

        return FlyingTulipStableVault
    elif ERC4626Feature.flying_tulip_like in features:
        from eth_defi.erc_4626.vault_protocol.flying_tulip.vault import FlyingTulipVault

        return FlyingTulipVault
    elif ERC4626Feature.symbiotic_like in features:
        from eth_defi.erc_4626.vault_protocol.symbiotic.vault import SymbioticVault

        return SymbioticVault
    elif ERC4626Feature.securitize_like in features:
        from eth_defi.tokenised_fund.securitize.vault import SecuritizeVault

        return SecuritizeVault
    elif ERC4626Feature.usyc_like in features:
        from eth_defi.tokenised_fund.usyc.vault import USYCVault

        return USYCVault
    elif ERC4626Feature.franklin_like in features:
        from eth_defi.tokenised_fund.franklin.vault import FranklinVault

        return FranklinVault
    elif ERC4626Feature.superstate_like in features:
        from eth_defi.tokenised_fund.superstate.vault import SuperstateVault

        return SuperstateVault
    elif ERC4626Feature.broken in features:
        return None
    elif ERC4626Feature.ipor_like in features:
        # IPOR instance
        from eth_defi.erc_4626.vault_protocol.ipor.vault import IPORVault

        return IPORVault
    elif ERC4626Feature.lagoon_like in features:
        # Lagoon instance
        from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault

        return LagoonVault
    elif ERC4626Feature.t3tris_like in features:
        from eth_defi.erc_4626.vault_protocol.t3tris.vault import T3trisVault

        return T3trisVault
    elif ERC4626Feature.arcus_like in features:
        from eth_defi.erc_4626.vault_protocol.arcus.vault import ArcusVault

        return ArcusVault
    elif ERC4626Feature.oda_fact_like in features:
        from eth_defi.tokenised_fund.kinexys.vault import OdaFactVault

        return OdaFactVault
    elif ERC4626Feature.shift_like in features:
        from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault

        return ShiftVault
    elif ERC4626Feature.shift_defi_like in features:
        from eth_defi.erc_4626.vault_protocol.shift_defi.vault import ShiftDeFiVault

        return ShiftDeFiVault
    elif ERC4626Feature.midas_like in features:
        from eth_defi.midas.vault import MidasVault

        return MidasVault
    elif ERC4626Feature.fdit_like in features:
        from eth_defi.tokenised_fund.fdit.vault import FditVault

        return FditVault
    elif ERC4626Feature.kaio_like in features:
        from eth_defi.tokenised_fund.kaio.vault import KaioVault

        return KaioVault
    elif ERC4626Feature.openeden_like in features:
        from eth_defi.tokenised_fund.openeden.vault import OpenEdenVault

        return OpenEdenVault
    elif ERC4626Feature.asseto_royalty_like in features:
        from eth_defi.tokenised_fund.asseto.royalty import AssetoRoyaltyVault  # noqa: PLC0415 - match the lazy protocol factory imports

        return AssetoRoyaltyVault
    elif ERC4626Feature.asseto_like in features:
        from eth_defi.tokenised_fund.asseto.vault import AssetoVault

        return AssetoVault
    elif ERC4626Feature.antarctic_like in features:
        from eth_defi.erc_4626.vault_protocol.antarctic.vault import AntarcticVault

        return AntarcticVault
    elif ERC4626Feature.infinit_like in features:
        from eth_defi.erc_4626.vault_protocol.infinit.vault import InfinitVault  # noqa: PLC0415 - load optional protocol dependencies only after classification

        return InfinitVault
    elif ERC4626Feature.rysk_premium_like in features:
        from eth_defi.erc_4626.vault_protocol.rysk.vault import RyskVault

        return RyskVault
    elif ERC4626Feature.wildcat_like in features:
        from eth_defi.erc_4626.vault_protocol.wildcat.vault import WildcatMarket

        return WildcatMarket
    elif ERC4626Feature.ondo_like in features:
        from eth_defi.tokenised_fund.ondo.vault import OndoVault

        return OndoVault
    elif ERC4626Feature.centrifuge_tranche_like in features:
        from eth_defi.tokenised_fund.centrifuge.vault import CentrifugeTrancheVault

        return CentrifugeTrancheVault
    elif ERC4626Feature.wisdomtree_like in features:
        from eth_defi.tokenised_fund.wisdomtree.vault import WisdomTreeVault

        return WisdomTreeVault
    elif ERC4626Feature.libeara_like in features:
        from eth_defi.tokenised_fund.libeara.vault import LibearaVault

        return LibearaVault
    elif ERC4626Feature.spiko_like in features:
        from eth_defi.tokenised_fund.spiko.vault import SpikoVault

        return SpikoVault
    elif ERC4626Feature.sygnum_like in features:
        from eth_defi.tokenised_fund.sygnum.vault import SygnumVault

        return SygnumVault
    elif ERC4626Feature.theo_itoken_like in features:
        from eth_defi.tokenised_fund.theo.vault import TheoITokenVault

        return TheoITokenVault
    elif ERC4626Feature.wstgbp_like in features:
        from eth_defi.wstgbp.vault import WSTGBPVault

        return WSTGBPVault
    elif ERC4626Feature.gmx_gm in features or ERC4626Feature.gmx_glv in features:
        from eth_defi.gmx.vault import GMXVault

        return GMXVault
    elif ERC4626Feature.vault_street_like in features:
        from eth_defi.vault_street.vault import VaultStreetVault

        return VaultStreetVault

    # Check the capped implementation first: it also exposes MORPHO(), but
    # must not inherit canonical Morpho fees or deposit rules.
    elif ERC4626Feature.vault_morpho_like in features:
        return VaultMorphoVault
    elif ERC4626Feature.morpho_like in features:
        # Morpho V1 instance
        from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
        from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault

        return MorphoV1Vault
    elif ERC4626Feature.morpho_v2_like in features:
        # Morpho V2 instance (adapter-based architecture)
        from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
        from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault

        return MorphoV2Vault
    elif ERC4626Feature.panoptic_like in features:
        from eth_defi.erc_4626.vault_protocol.panoptic.vault import PanopticVault

        return PanopticVault
    elif ERC4626Feature.euler_earn_like in features:
        # EulerEarn metavault instance
        from eth_defi.erc_4626.vault_protocol.euler.vault import EulerEarnVault

        return EulerEarnVault
    elif ERC4626Feature.euler_like in features:
        # Euler instance
        from eth_defi.erc_4626.vault_protocol.euler.vault import EulerVault

        return EulerVault

    elif ERC4626Feature.domination_finance_like in features:
        from eth_defi.erc_4626.vault_protocol.gains.vault import DominationFinanceVault

        return DominationFinanceVault
    elif ERC4626Feature.kiloex_like in features:
        from eth_defi.erc_4626.vault_protocol.kiloex.vault import KiloExVault

        return KiloExVault
    elif ERC4626Feature.kiln_metavault_like in features:
        from eth_defi.erc_4626.vault_protocol.kiln.vault import KilnVault

        return KilnVault
    elif ERC4626Feature.nova_markets_like in features:
        from eth_defi.erc_4626.vault_protocol.nova_markets.vault import NovaMarketsVault  # noqa: PLC0415 - Factory loads protocol adapters on demand.

        return NovaMarketsVault
    elif ERC4626Feature.gains_like in features:
        # Gains instance
        from eth_defi.erc_4626.vault_protocol.gains.vault import GainsVault

        return GainsVault
    elif ERC4626Feature.veranta_like in features:
        from eth_defi.erc_4626.vault_protocol.veranta.vault import VerantaVault

        return VerantaVault
    elif ERC4626Feature.ostium_like in features:
        # Ostium instance
        from eth_defi.erc_4626.vault_protocol.gains.vault import OstiumVault

        return OstiumVault
    elif ERC4626Feature.umami_like in features:
        from eth_defi.erc_4626.vault_protocol.umami.vault import UmamiVault

        return UmamiVault
    elif ERC4626Feature.plutus_like in features:
        from eth_defi.erc_4626.vault_protocol.plutus.vault import PlutusVault

        return PlutusVault

    elif ERC4626Feature.bulla_like in features:
        from eth_defi.erc_4626.vault_protocol.bulla.vault import BullaVault

        return BullaVault

    elif ERC4626Feature.harvest_finance in features:
        from eth_defi.erc_4626.vault_protocol.harvest.vault import HarvestVault

        return HarvestVault

    elif ERC4626Feature.d2_like in features:
        from eth_defi.erc_4626.vault_protocol.d2.vault import D2Vault

        return D2Vault
    elif ERC4626Feature.untangled_like in features:
        from eth_defi.erc_4626.vault_protocol.untangle.vault import UntangleVault

        return UntangleVault
    elif ERC4626Feature.threejane_like in features:
        from eth_defi.erc_4626.vault_protocol.threejane.vault import ThreeJaneVault

        return ThreeJaneVault
    elif ERC4626Feature.pallas_like in features:
        from eth_defi.erc_4626.vault_protocol.pallas.vault import PallasVault

        return PallasVault
    elif ERC4626Feature.atoma_like in features:
        from eth_defi.erc_4626.vault_protocol.atoma.vault import AtomaVault

        return AtomaVault
    elif ERC4626Feature.cap_like in features:
        # Covered Agent Protocol (CAP) uses Yearn V3 infrastructure
        from eth_defi.erc_4626.vault_protocol.cap.vault import CAPVault

        return CAPVault
    elif ERC4626Feature.foxify_like in features:
        from eth_defi.erc_4626.vault_protocol.foxify.vault import FoxifyVault

        return FoxifyVault
    elif ERC4626Feature.liquid_royalty_like in features:
        from eth_defi.erc_4626.vault_protocol.liquid_royalty.vault import LiquidRoyaltyVault

        return LiquidRoyaltyVault
    elif ERC4626Feature.csigma_like in features:
        from eth_defi.erc_4626.vault_protocol.csigma.vault import CsigmaVault

        return CsigmaVault
    elif ERC4626Feature.spark_like in features:
        from eth_defi.erc_4626.vault_protocol.spark.vault import SparkVault

        return SparkVault
    elif ERC4626Feature.frankencoin_fcs_like in features:
        return FrankencoinSharesVault
    elif ERC4626Feature.frankencoin_like in features:
        from eth_defi.erc_4626.vault_protocol.frankencoin.vault import FrankencoinVault

        return FrankencoinVault
    elif ERC4626Feature.term_finance_like in features:
        from eth_defi.erc_4626.vault_protocol.term_finance.vault import TermFinanceVault

        return TermFinanceVault
    elif ERC4626Feature.yearn_morpho_compounder_like in features:
        # Yearn V3 vault with Morpho Compounder strategy
        from eth_defi.erc_4626.vault_protocol.yearn.morpho_compounder import YearnMorphoCompounderStrategy

        return YearnMorphoCompounderStrategy
    elif ERC4626Feature.yearn_v3_like in features or ERC4626Feature.yearn_tokenised_strategy in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.yearn.vault import YearnV3Vault

        return YearnV3Vault
    elif ERC4626Feature.yearn_compounder_like in features:
        from eth_defi.erc_4626.vault_protocol.yearn.compounder import YearnCompounderVault

        return YearnCompounderVault
    elif ERC4626Feature.goat_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.goat.vault import GoatVault

        return GoatVault
    elif ERC4626Feature.aave_like in features:
        # Aave v4 Tokenization Spoke - fees accrue in Hub share price, no explicit spoke fee
        from eth_defi.erc_4626.vault_protocol.aave.vault import AaveVault

        return AaveVault
    elif ERC4626Feature.usdai_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.usdai.vault import StakedUSDaiVault

        return StakedUSDaiVault
    elif ERC4626Feature.autopool_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.autopool.vault import AutoPoolVault

        return AutoPoolVault
    elif ERC4626Feature.nashpoint_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.nashpoint.vault import NashpointNodeVault

        return NashpointNodeVault

    elif ERC4626Feature.alphaprimer_like in features:
        from eth_defi.erc_4626.vault_protocol.alphaprimer.vault import AlphaPrimerVault

        return AlphaPrimerVault

    elif ERC4626Feature.barker_like in features:
        from eth_defi.erc_4626.vault_protocol.barker.vault import BarkerVault

        return BarkerVault

    elif ERC4626Feature.llamma_like in features:
        # Llama Lend - fees are internalised
        from eth_defi.erc_4626.vault_protocol.llama_lend.vault import LlamaLendVault

        return LlamaLendVault

    elif ERC4626Feature.summer_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.summer.vault import SummerVault

        return SummerVault

    elif ERC4626Feature.silo_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.silo.vault import SiloVault

        return SiloVault

    elif ERC4626Feature.truefi_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.truefi.vault import TrueFiVault

        return TrueFiVault

    elif ERC4626Feature.superform_like in features:
        # Both of these have fees internatilised
        from eth_defi.erc_4626.vault_protocol.superform.vault import SuperformVault

        return SuperformVault

    elif ERC4626Feature.teller_like in features:
        from eth_defi.erc_4626.vault_protocol.teller.vault import TellerVault

        return TellerVault

    elif ERC4626Feature.deltr_like in features:
        from eth_defi.erc_4626.vault_protocol.deltr.vault import DeltrVault

        return DeltrVault

    elif ERC4626Feature.upshift_like in features:
        from eth_defi.erc_4626.vault_protocol.upshift.vault import UpshiftVault

        return UpshiftVault
    elif ERC4626Feature.sky_like in features:
        from eth_defi.erc_4626.vault_protocol.sky.vault import SkyVault

        return SkyVault

    elif ERC4626Feature.maple_like in features:
        from eth_defi.erc_4626.vault_protocol.maple.vault import SyrupVault

        return SyrupVault

    elif ERC4626Feature.maple_aqru_like in features:
        from eth_defi.erc_4626.vault_protocol.maple.aqru_vault import AQRUPoolVault

        return AQRUPoolVault

    elif ERC4626Feature.centrifuge_like in features:
        from eth_defi.erc_4626.vault_protocol.centrifuge.vault import CentrifugeVault

        return CentrifugeVault

    elif ERC4626Feature.ethena_like in features:
        from eth_defi.erc_4626.vault_protocol.ethena.vault import EthenaVault

        return EthenaVault

    elif ERC4626Feature.tori_like in features:
        return ToriVault

    elif ERC4626Feature.usdd_like in features:
        from eth_defi.erc_4626.vault_protocol.usdd.vault import USSDVault

        return USSDVault

    elif ERC4626Feature.zerolend_like in features:
        from eth_defi.erc_4626.vault_protocol.zerolend.vault import ZeroLendVault

        return ZeroLendVault

    elif ERC4626Feature.royco_tranche_like in features:
        from eth_defi.erc_4626.vault_protocol.royco.vault import RoycoTrancheVault

        return RoycoTrancheVault

    elif ERC4626Feature.royco_like in features:
        from eth_defi.erc_4626.vault_protocol.royco.vault import RoycoVault

        return RoycoVault

    elif ERC4626Feature.eth_strategy_like in features:
        from eth_defi.erc_4626.vault_protocol.eth_strategy.vault import EthStrategyVault

        return EthStrategyVault

    elif ERC4626Feature.yuzu_money_like in features:
        from eth_defi.erc_4626.vault_protocol.yuzu_money.vault import YuzuMoneyVault

        return YuzuMoneyVault

    elif ERC4626Feature.altura_like in features:
        from eth_defi.erc_4626.vault_protocol.altura.vault import AlturaVault

        return AlturaVault

    elif ERC4626Feature.spectra_usdn_wrapper_like in features or ERC4626Feature.spectra_erc4626_wrapper_like in features:
        from eth_defi.erc_4626.vault_protocol.spectra.erc4626_wrapper_vault import SpectraERC4626WrapperVault

        return SpectraERC4626WrapperVault

    elif ERC4626Feature.gearbox_like in features:
        from eth_defi.erc_4626.vault_protocol.gearbox.vault import GearboxVault

        return GearboxVault

    elif ERC4626Feature.mainstreet_like in features:
        from eth_defi.erc_4626.vault_protocol.mainstreet.vault import MainstreetVault

        return MainstreetVault

    elif ERC4626Feature.yieldfi_like in features:
        from eth_defi.erc_4626.vault_protocol.yieldfi.vault import YieldFiVault

        return YieldFiVault

    elif ERC4626Feature.resolv_like in features:
        from eth_defi.erc_4626.vault_protocol.resolv.vault import ResolvVault

        return ResolvVault

    elif ERC4626Feature.curvance_like in features:
        from eth_defi.erc_4626.vault_protocol.curvance.vault import CurvanceVault

        return CurvanceVault

    elif ERC4626Feature.singularity_like in features:
        from eth_defi.erc_4626.vault_protocol.singularity.vault import SingularityVault

        return SingularityVault

    elif ERC4626Feature.brink_like in features:
        from eth_defi.erc_4626.vault_protocol.brink.vault import BrinkVault

        return BrinkVault

    elif ERC4626Feature.accountable_like in features:
        from eth_defi.erc_4626.vault_protocol.accountable.vault import AccountableVault

        return AccountableVault

    elif ERC4626Feature.yieldnest_like in features:
        from eth_defi.erc_4626.vault_protocol.yieldnest.vault import YieldNestVault

        return YieldNestVault

    elif ERC4626Feature.nest_like in features:
        from eth_defi.erc_4626.vault_protocol.nest.vault import NestVault

        return NestVault

    elif ERC4626Feature.secured_finance_like in features:
        from eth_defi.erc_4626.vault_protocol.secured_finance.vault import SecuredFinanceVault

        return SecuredFinanceVault

    elif ERC4626Feature.dolomite_like in features:
        from eth_defi.erc_4626.vault_protocol.dolomite.vault import DolomiteVault

        return DolomiteVault

    elif ERC4626Feature.hypurrfi_like in features:
        from eth_defi.erc_4626.vault_protocol.hypurrfi.vault import HypurrFiVault

        return HypurrFiVault

    elif ERC4626Feature.maat_like in features:
        from eth_defi.erc_4626.vault_protocol.maat.vault import MaatVault

        return MaatVault
    elif ERC4626Feature.fluid_like in features:
        from eth_defi.erc_4626.vault_protocol.fluid.vault import FluidVault

        return FluidVault

    elif ERC4626Feature.usdx_money_like in features:
        from eth_defi.erc_4626.vault_protocol.usdx_money.vault import USDXMoneyVault

        return USDXMoneyVault

    elif ERC4626Feature.nara_like in features:
        from eth_defi.erc_4626.vault_protocol.nara.vault import NaraVault

        return NaraVault

    elif ERC4626Feature.hyperlend_like in features:
        from eth_defi.erc_4626.vault_protocol.hyperlend.vault import WrappedHLPVault

        return WrappedHLPVault

    elif ERC4626Feature.sentiment_like in features:
        from eth_defi.erc_4626.vault_protocol.sentiment.vault import SentimentVault

        return SentimentVault

    elif ERC4626Feature.infinifi_like in features:
        from eth_defi.erc_4626.vault_protocol.infinifi.vault import InfiniFiVault

        return InfiniFiVault

    elif ERC4626Feature.renalta_like in features:
        from eth_defi.erc_4626.vault_protocol.renalta.vault import RenaltaVault

        return RenaltaVault

    elif ERC4626Feature.avant_like in features:
        from eth_defi.erc_4626.vault_protocol.avant.vault import AvantVault

        return AvantVault

    elif ERC4626Feature.aarna_like in features:
        from eth_defi.erc_4626.vault_protocol.aarna.vault import AarnaVault

        return AarnaVault

    elif ERC4626Feature.aera_like in features:
        from eth_defi.erc_4626.vault_protocol.aera.vault import AeraVault

        return AeraVault

    elif ERC4626Feature.yo_like in features:
        from eth_defi.erc_4626.vault_protocol.yo.vault import YoVault

        return YoVault

    elif ERC4626Feature.frax_staking_like in features:
        from eth_defi.erc_4626.vault_protocol.frax.vault import FraxStakingVault

        return FraxStakingVault

    elif ERC4626Feature.frax_like in features:
        from eth_defi.erc_4626.vault_protocol.frax.vault import FraxlendPairVault

        return FraxlendPairVault

    elif ERC4626Feature.k3_like in features:
        from eth_defi.erc_4626.vault_protocol.k3.vault import K3Vault

        return K3Vault

    elif ERC4626Feature.axis_like in features:
        from eth_defi.erc_4626.vault_protocol.axis.vault import AxisVault

        return AxisVault

    elif ERC4626Feature.hyperdrive_hl_like in features:
        from eth_defi.erc_4626.vault_protocol.hyperdrive_hl.vault import HyperdriveVault

        return HyperdriveVault

    elif ERC4626Feature.basevol_like in features:
        from eth_defi.erc_4626.vault_protocol.basevol.vault import BaseVolVault

        return BaseVolVault

    elif ERC4626Feature.sbold_like in features:
        from eth_defi.erc_4626.vault_protocol.sbold.vault import SBOLDVault

        return SBOLDVault

    elif ERC4626Feature.ember_like in features:
        from eth_defi.erc_4626.vault_protocol.ember.vault import EmberVault

        return EmberVault

    elif ERC4626Feature.inverse_finance_like in features:
        from eth_defi.erc_4626.vault_protocol.inverse_finance.vault import InverseFinanceVault

        return InverseFinanceVault

    elif ERC4626Feature.forty_acres_like in features:
        from eth_defi.erc_4626.vault_protocol.forty_acres.vault import FortyAcresVault

        return FortyAcresVault

    elif ERC4626Feature.forgeyields_like in features:
        from eth_defi.erc_4626.vault_protocol.forgeyields.vault import ForgeYieldsVault

        return ForgeYieldsVault

    elif ERC4626Feature.arcadia_finance_like in features:
        from eth_defi.erc_4626.vault_protocol.arcadia.vault import ArcadiaVault

        return ArcadiaVault

    elif ERC4626Feature.crystalclear_like in features:
        from eth_defi.erc_4626.vault_protocol.crystalclear.vault import CrystalClearVault

        return CrystalClearVault

    elif ERC4626Feature.pear_like in features:
        from eth_defi.erc_4626.vault_protocol.pear.vault import PearVault

        return PearVault

    else:
        # Generic ERC-4626 without fee data
        from eth_defi.erc_4626.vault import ERC4626Vault

        return ERC4626Vault


def create_vault_instance_autodetect(
    web3: Web3,
    vault_address: HexAddress | str,
    token_cache: dict | None = None,
) -> VaultBase:
    """Create any vault instance.

    - Probes smart contract call first to identify what kind of vault we are dealing with
    """
    features = detect_vault_features(web3, vault_address, verbose=False)
    vault = create_vault_instance(web3, vault_address, features=features, token_cache=token_cache)
    assert vault is not None, f"Could not create vault instance: {vault_address} with features {features}"
    return vault


#: Handle problematic protocols.
#:
#: Some protocols cannot be detected by their vault smart contract structure, because they are using copy-paste smart contracts.
#: For these, we need to do by vault contract address whitelisting here.
#:
HARDCODED_PROTOCOLS = {
    ALPHAPRIMER_VAULT_ADDRESS: {ERC4626Feature.alphaprimer_like},
    TORI_VAULT_ADDRESS: {ERC4626Feature.tori_like},
    **NOVA_MARKETS_HARDCODED_PROTOCOLS,
    **{address: {ERC4626Feature.infinit_like} for address in INFINIT_PRODUCTS},
    **{address: {ERC4626Feature.antarctic_like, ERC4626Feature.share_price_equivalence} for address in ANTARCTIC_BY_ADDRESS},
    **ODA_FACT_HARDCODED_PROTOCOLS,
    **MIDAS_HARDCODED_PROTOCOLS,
    **ONDO_HARDCODED_PROTOCOLS,
    **USYC_HARDCODED_PROTOCOLS,
    **FRANKLIN_HARDCODED_PROTOCOLS,
    **CENTRIFUGE_TRANCHE_HARDCODED_PROTOCOLS,
    **WISDOMTREE_HARDCODED_PROTOCOLS,
    **SUPERSTATE_HARDCODED_PROTOCOLS,
    **LIBEARA_HARDCODED_PROTOCOLS,
    **SPIKO_HARDCODED_PROTOCOLS,
    **SYGNUM_HARDCODED_PROTOCOLS,
    **THEO_ITOKEN_HARDCODED_PROTOCOLS,
    **WSTGBP_HARDCODED_PROTOCOLS,
    **KILOEX_HARDCODED_PROTOCOLS,
    **FRANKENCOIN_HARDCODED_PROTOCOLS,
    **VAULT_STREET_HARDCODED_PROTOCOLS,
    **FRAX_STAKING_HARDCODED_PROTOCOLS,
    **K3_HARDCODED_PROTOCOLS,
    **AXIS_HARDCODED_PROTOCOLS,
    **NARA_HARDCODED_PROTOCOLS,
    **FLYING_TULIP_HARDCODED_PROTOCOLS,
    **YIELD_BASIS_HARDCODED_PROTOCOLS,
    # Barker - H1 USDC vault on HyperEVM.
    # The proxy implementation is not verified on HyperEVM Scan, so this is
    # deliberately classified only by the reviewed deployment address.
    # https://hyperevmscan.io/address/0x54251e24e7e5dfc66c02ea02f41bcb2419380bad
    "0x54251e24e7e5dfc66c02ea02f41bcb2419380bad": {ERC4626Feature.barker_like},
    **SHIFT_HARDCODED_PROTOCOLS,
    **PALLAS_HARDCODED_PROTOCOLS,
    # Asseto IP Vault: chain-scoped by _get_hardcoded_protocol_features().
    ROYALTY_VAULT_ADDRESS: {ERC4626Feature.asseto_royalty_like},
    # 3Jane - USD3 senior tranche credit vault on Ethereum
    # https://etherscan.io/address/0x056B269Eb1f75477a8666ae8C7fE01b64dD55eCc
    "0x056b269eb1f75477a8666ae8c7fe01b64dd55ecc": {ERC4626Feature.threejane_like},
    # 3Jane - sUSD3 junior tranche (staked USD3) credit vault on Ethereum
    # https://etherscan.io/address/0xf689555121e529Ff0463e191F9Bd9d1E496164a7
    "0xf689555121e529ff0463e191f9bd9d1e496164a7": {ERC4626Feature.threejane_like},
    # Atoma - Atoma Vault Share (AVS) USDC vault on Arbitrum
    # https://app.atoma.fi/
    # https://arbiscan.io/address/0xCC56410e1a136aF0eCEb7241c6aE394F4d8b581c
    "0xcc56410e1a136af0eceb7241c6ae394f4d8b581c": {ERC4626Feature.atoma_like},
    # Atoma - Atoma Vault Share 2 (AVS2) USDC vault on Arbitrum
    # https://arbiscan.io/address/0x1C788E14d8e5B446e3F71B5142e2edaBcAB36da1
    "0x1c788e14d8e5b446e3f71b5142e2edabcab36da1": {ERC4626Feature.atoma_like},
    # CAP - Covered Agent Protocol
    "0x3ed6aa32c930253fc990de58ff882b9186cd0072": {ERC4626Feature.cap_like},
    # CAP - Covered Agent Protocol - AaveV3Lender USDC vault on Ethereum
    # https://etherscan.io/address/0x7d7f72d393f242da6e22d3b970491c06742984ff
    "0x7d7f72d393f242da6e22d3b970491c06742984ff": {ERC4626Feature.cap_like},
    # Foxify - Sonic chain
    "0x3ccff8c929b497c1ff96592b8ff592b45963e732": {ERC4626Feature.foxify_like},
    # Liquid Royalty - Junior Vault on Berachain
    "0x3a0a97dca5e6cacc258490d5ece453412f8e1883": {ERC4626Feature.liquid_royalty_like},
    # Liquid Royalty - ALAR SailOut Royalty vault on Berachain
    # https://berascan.com/address/0x09cea16a2563c2d7d807c86f5b8da760389b5915
    "0x09cea16a2563c2d7d807c86f5b8da760389b5915": {ERC4626Feature.liquid_royalty_like},
    # Liquid Royalty - Senior Vault Master on Berachain
    # https://berascan.com/address/0xc38421e5577250eba177bc5bc832e747bea13ee0
    "0xc38421e5577250eba177bc5bc832e747bea13ee0": {ERC4626Feature.liquid_royalty_like},
    # cSigma Finance - csUSD vault on Ethereum
    # https://etherscan.io/address/0xd5d097f278a735d0a3c609deee71234cac14b47e
    "0xd5d097f278a735d0a3c609deee71234cac14b47e": {ERC4626Feature.csigma_like},
    # cSigma Finance - CsigmaV2Pool on Ethereum
    # https://etherscan.io/address/0x438982ea288763370946625fd76c2508ee1fb229
    "0x438982ea288763370946625fd76c2508ee1fb229": {ERC4626Feature.csigma_like},
    # cSigma Finance - cSuperior Quality Private Credit vault on Ethereum
    # https://etherscan.io/address/0x50d59b785df23728d9948804f8ca3543237a1495
    "0x50d59b785df23728d9948804f8ca3543237a1495": {ERC4626Feature.csigma_like},
    # Spark - sUSDC vault on Ethereum
    # https://etherscan.io/address/0xbc65ad17c5c0a2a4d159fa5a503f4992c7b545fe
    "0xbc65ad17c5c0a2a4d159fa5a503f4992c7b545fe": {ERC4626Feature.spark_like},
    # Spark - vault on Ethereum
    # https://etherscan.io/address/0x28b3a8fb53b741a8fd78c0fb9a6b2393d896a43d
    "0x28b3a8fb53b741a8fd78c0fb9a6b2393d896a43d": {ERC4626Feature.spark_like},
    # Spark - spUSDT (Spark Savings USDT) vault on Ethereum
    # https://etherscan.io/address/0xe2e7a17dff93280dec073c995595155283e3c372
    "0xe2e7a17dff93280dec073c995595155283e3c372": {ERC4626Feature.spark_like},
    # Spark - spPYUSD (Spark Savings PYUSD) vault on Ethereum
    # https://etherscan.io/address/0x80128dbb9f07b93dde62a6daeadb69ed14a7d354
    "0x80128dbb9f07b93dde62a6daeadb69ed14a7d354": {ERC4626Feature.spark_like},
    # Spark - spUSDG (Spark Savings USDG) vault on Robinhood Chain
    # https://robinhoodchain.blockscout.com/address/0xde770c84FE66E063336b31737cFE9790f18c4087
    "0xde770c84fe66e063336b31737cfe9790f18c4087": {ERC4626Feature.spark_like},
    # Deltr - StakeddUSD vault on Ethereum
    # https://etherscan.io/address/0xa7a31e6a81300120b7c4488ec3126bc1ad11f320
    "0xa7a31e6a81300120b7c4488ec3126bc1ad11f320": {ERC4626Feature.deltr_like},
    # Sky (formerly MakerDAO) - stUSDS vault on Ethereum
    # https://etherscan.io/address/0x99cd4ec3f88a45940936f469e4bb72a2a701eeb9
    "0x99cd4ec3f88a45940936f469e4bb72a2a701eeb9": {ERC4626Feature.sky_like},
    # Sky (formerly MakerDAO) - sUSDS vault on Ethereum
    # https://etherscan.io/address/0xa3931d71877c0e7a3148cb7eb4463524fec27fbd
    "0xa3931d71877c0e7a3148cb7eb4463524fec27fbd": {ERC4626Feature.sky_like},
    # Sky (formerly MakerDAO) - sDAI (Savings DAI) vault on Ethereum
    # https://etherscan.io/address/0x83f20f44975d03b1b09e64809b757c47f942beea
    "0x83f20f44975d03b1b09e64809b757c47f942beea": {ERC4626Feature.sky_like},
    # Maple Finance - syrupUSDC vault on Ethereum
    # https://etherscan.io/address/0x80ac24aa929eaf5013f6436cda2a7ba190f5cc0b
    "0x80ac24aa929eaf5013f6436cda2a7ba190f5cc0b": {ERC4626Feature.maple_like},
    # Maple Finance - syrupUSDT vault on Ethereum
    # https://etherscan.io/address/0x356b8d89c1e1239cbbb9de4815c39a1474d5ba7d
    "0x356b8d89c1e1239cbbb9de4815c39a1474d5ba7d": {ERC4626Feature.maple_like},
    # Maple Finance - AQRU Pool (Real-World Receivables) on Ethereum
    # https://etherscan.io/address/0xe9d33286f0E37f517B1204aA6dA085564414996d
    "0xe9d33286f0e37f517b1204aa6da085564414996d": {ERC4626Feature.maple_aqru_like},
    # Ethena - sUSDe vault on Ethereum
    # https://etherscan.io/address/0x9d39a5de30e57443bff2a8307a4256c8797a3497
    "0x9d39a5de30e57443bff2a8307a4256c8797a3497": {ERC4626Feature.ethena_like},
    # Decentralized USD (USDD) - sUSDD vault on Ethereum
    # https://etherscan.io/address/0xC5d6A7B61d18AfA11435a889557b068BB9f29930
    "0xc5d6a7b61d18afa11435a889557b068bb9f29930": {ERC4626Feature.usdd_like},
    # Decentralized USD (USDD) - sUSDD vault on BNB Chain
    # https://bscscan.com/address/0x8bA9dA757d1D66c58b1ae7e2ED6c04087348A82d
    "0x8ba9da757d1d66c58b1ae7e2ed6c04087348a82d": {ERC4626Feature.usdd_like},
    # Decentralized USD (USDD) - SavingsUsdd vault on Ethereum
    # https://etherscan.io/address/0xf94f97677914d298844ec8fa590fab09ccc324d0
    "0xf94f97677914d298844ec8fa590fab09ccc324d0": {ERC4626Feature.usdd_like},
    # Yearn SparkCompounder - ysUSDS vault on Ethereum
    # https://etherscan.io/address/0xc9f01b5c6048b064e6d925d1c2d7206d4feef8a3
    "0xc9f01b5c6048b064e6d925d1c2d7206d4feef8a3": {ERC4626Feature.yearn_tokenised_strategy},
    # ZeroLend RWA USDC vault wrapped by Royco on Ethereum
    # https://etherscan.io/address/0x887d57a509070a0843c6418eb5cffc090dcbbe95
    "0x887d57a509070a0843c6418eb5cffc090dcbbe95": {ERC4626Feature.zerolend_like, ERC4626Feature.royco_like},
    # ETH Strategy - ESPN (EthStrategyPerpetualNote) vault on Ethereum
    # https://etherscan.io/address/0xb250c9e0f7be4cff13f94374c993ac445a1385fe
    "0xb250c9e0f7be4cff13f94374c993ac445a1385fe": {ERC4626Feature.eth_strategy_like},
    # Yuzu Money - yzPP (Yuzu Protection Pool) vault on Plasma
    # https://plasmascan.to/address/0xebfc8c2fe73c431ef2a371aea9132110aab50dca
    "0xebfc8c2fe73c431ef2a371aea9132110aab50dca": {ERC4626Feature.yuzu_money_like},
    # Altura - NavVault (AVLT) on HyperEVM
    # https://hyperevmscan.io/address/0xd0ee0cf300dfb598270cd7f4d0c6e0d8f6e13f29
    "0xd0ee0cf300dfb598270cd7f4d0c6e0d8f6e13f29": {ERC4626Feature.altura_like},
    # Spectra Finance - ERC4626 wrapper for WUSDN (SmarDex delta-neutral synthetic dollar)
    # https://etherscan.io/address/0x06a491e3efee37eb191d0434f54be6e42509f9d3
    "0x06a491e3efee37eb191d0434f54be6e42509f9d3": {ERC4626Feature.spectra_usdn_wrapper_like},
    # Spectra Finance - ERC4626 wrapper (sw-earn) on Monad
    # https://monadscan.com/address/0x28e60b466a075cecef930d29f7f1b0facf48f950
    "0x28e60b466a075cecef930d29f7f1b0facf48f950": {ERC4626Feature.spectra_erc4626_wrapper_like},
    # Mainstreet Finance - smsUSD (legacy) vault on Sonic
    # https://sonicscan.org/address/0xc7990369DA608C2F4903715E3bD22f2970536C29
    "0xc7990369da608c2f4903715e3bd22f2970536c29": {ERC4626Feature.mainstreet_like},
    # Mainstreet Finance - Staked msUSD vault on Ethereum
    # https://etherscan.io/address/0x890a5122aa1da30fec4286de7904ff808f0bd74a
    "0x890a5122aa1da30fec4286de7904ff808f0bd74a": {ERC4626Feature.mainstreet_like},
    # YieldFi - vyUSD vault on Ethereum
    # https://etherscan.io/address/0x2e3c5e514eef46727de1fe44618027a9b70d92fc
    "0x2e3c5e514eef46727de1fe44618027a9b70d92fc": {ERC4626Feature.yieldfi_like},
    # YieldFi - yUSD vault on Arbitrum
    # https://arbiscan.io/address/0x4772d2e014f9fc3a820c444e3313968e9a5c8121
    "0x4772d2e014f9fc3a820c444e3313968e9a5c8121": {ERC4626Feature.yieldfi_like},
    # YieldFi - vyUSD vault on Base
    # https://basescan.org/address/0xf4f447e6afa04c9d11ef0e2fc0d7f19c24ee55de
    "0xf4f447e6afa04c9d11ef0e2fc0d7f19c24ee55de": {ERC4626Feature.yieldfi_like},
    # YieldFi - yUSD vault on Ethereum
    # https://etherscan.io/address/0x1ce7d9942ff78c328a4181b9f3826fee6d845a97
    "0x1ce7d9942ff78c328a4181b9f3826fee6d845a97": {ERC4626Feature.yieldfi_like},
    # YieldFi - yUSD vault on Ethereum
    # https://etherscan.io/address/0x19ebd191f7a24ece672ba13a302212b5ef7f35cb
    "0x19ebd191f7a24ece672ba13a302212b5ef7f35cb": {ERC4626Feature.yieldfi_like},
    # Resolv - wstUSR (Wrapped stUSR) vault on Ethereum
    # ERC-4626 wrapper around rebasing staked USR token
    # https://etherscan.io/address/0x1202f5c7b4b9e47a1a484e8b270be34dbbc75055
    "0x1202f5c7b4b9e47a1a484e8b270be34dbbc75055": {ERC4626Feature.resolv_like},
    # Dolomite - dUSDT vault on Arbitrum
    # https://arbiscan.io/address/0xf2d2d55daf93b0660297eaa10969ebe90ead5ce8
    "0xf2d2d55daf93b0660297eaa10969ebe90ead5ce8": {ERC4626Feature.dolomite_like},
    # Dolomite - dUSDC vault on Arbitrum
    # https://arbiscan.io/address/0x444868b6e8079ac2c55eea115250f92c2b2c4d14
    "0x444868b6e8079ac2c55eea115250f92c2b2c4d14": {ERC4626Feature.dolomite_like},
    # USDX Money - sUSDX vault (same address across multiple chains: Ethereum, BSC, Arbitrum, Base)
    # https://bscscan.com/address/0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92
    "0x7788a3538c5fc7f9c7c8a74eac4c898fc8d87d92": {ERC4626Feature.usdx_money_like},
    # Hyperlend - Wrapped HLP (WHLP) vault on HyperEVM
    # https://hyperevmscan.io/address/0x06fd9d03b3d0f18e4919919b72d30c582f0a97e5
    "0x06fd9d03b3d0f18e4919919b72d30c582f0a97e5": {ERC4626Feature.hyperlend_like},
    # YieldNest - ynRWAx vault on Ethereum
    # https://etherscan.io/address/0xf6e1443e3f70724cec8c0a779c7c35a8dcda928b
    "0x01ba69727e2860b37bc1a2bd56999c1afb4c15d8": {ERC4626Feature.yieldnest_like},
    # Secured Finance - JPYC lender vault on Ethereum
    # https://etherscan.io/address/0x6f6046e59501e484152d46045ba5eecf1cab8935
    "0x6f6046e59501e484152d46045ba5eecf1cab8935": {ERC4626Feature.secured_finance_like},
    # infiniFi - siUSD (Staked iUSD) vault on Ethereum
    # https://etherscan.io/address/0xdbdc1ef57537e34680b898e1febd3d68c7389bcb
    "0xdbdc1ef57537e34680b898e1febd3d68c7389bcb": {ERC4626Feature.infinifi_like},
    # Renalta - vault on Base
    # Unverified smart contract source code
    # https://basescan.org/address/0x0ff79b6d6c0fb5faf54bd26db5ce97062a105f81
    "0x0ff79b6d6c0fb5faf54bd26db5ce97062a105f81": {ERC4626Feature.renalta_like},
    # Avant Protocol - savUSD vault on Avalanche
    # https://snowtrace.io/address/0x06d47f3fb376649c3a9dafe069b3d6e35572219e
    "0x06d47f3fb376649c3a9dafe069b3d6e35572219e": {ERC4626Feature.avant_like},
    # aarnâ - atvPTmax Token vault on Ethereum
    # https://etherscan.io/address/0xb9c1344105faa4681bc7ffd68c5c526da61f2ae8
    "0xb9c1344105faa4681bc7ffd68c5c526da61f2ae8": {ERC4626Feature.aarna_like},
    # Aera - Aera Strategy on Ethereum
    # https://etherscan.io/address/0x8041ba598f0e656ebe80c67289efb42c09e86ae3
    "0x8041ba598f0e656ebe80c67289efb42c09e86ae3": {ERC4626Feature.aera_like},
    # Aera - USDC AeraVault Strategy on Ethereum
    # https://etherscan.io/address/0x6593bb7272237f36444dee44df46ab3b0233a9a0
    "0x6593bb7272237f36444dee44df46ab3b0233a9a0": {ERC4626Feature.aera_like},
    # Aera - USDC AeraVault Strategy on Ethereum
    # https://etherscan.io/address/0x7077ef67fe49ffb1260b893f2cd8475eeb72bbbb
    "0x7077ef67fe49ffb1260b893f2cd8475eeb72bbbb": {ERC4626Feature.aera_like},
    # Aera - Aera MultiOwner Wrapper 1 on Polygon
    # https://polygonscan.com/address/0x00be76740759518db9c51bc59ec1993f2ffa4648
    "0x00be76740759518db9c51bc59ec1993f2ffa4648": {ERC4626Feature.aera_like},
    # Aera - Aera MultiOwner Wrapper 2 on Polygon
    # https://polygonscan.com/address/0x83cd3d0e9f027b70cb4833b5c251f6fb62cfd9b0
    "0x83cd3d0e9f027b70cb4833b5c251f6fb62cfd9b0": {ERC4626Feature.aera_like},
    # Yo Protocol - YoVault on Ethereum
    # https://etherscan.io/address/0x0000000f2eb9f69274678c76222b35eec7588a65
    # Same address also deployed on Base:
    # https://basescan.org/address/0x0000000f2eb9f69274678c76222b35eec7588a65
    "0x0000000f2eb9f69274678c76222b35eec7588a65": {ERC4626Feature.yo_like},
    # BaseVol - onchain options protocol on Base
    # Vault addresses sourced from DefiLlama adapters and BaseVol documentation:
    # https://github.com/DefiLlama/DefiLlama-Adapters/blob/3a63c0665de8d6a89f85ff360c5dc61fd40e72dd/projects/basevol/index.js#L6
    # https://basevol.gitbook.io/docs/developers/contracts
    # Genesis Vault (gVAULT)
    # https://basescan.org/address/0xf1BE2622fd0f34d520Ab31019A4ad054a2c4B1e0
    "0xf1be2622fd0f34d520ab31019a4ad054a2c4b1e0": {ERC4626Feature.basevol_like},
    # High Vol Vault (gVAULT-over101-under99)
    # https://basescan.org/address/0x052E7d7FBb4Cf3BE81a4fFC182BcC0FD802417Ae
    "0x052e7d7fbb4cf3be81a4ffc182bcc0fd802417ae": {ERC4626Feature.basevol_like},
    # 99 Over Vault (gVAULT-over99)
    # https://basescan.org/address/0xe34E510B1ef2e97911a646F120bD0dA2CA4ac0ff
    "0xe34e510b1ef2e97911a646f120bd0da2ca4ac0ff": {ERC4626Feature.basevol_like},
    # 101 Under Vault (gVAULT-under101)
    # https://basescan.org/address/0x82b394c5d4eaC1b9755Eb33bF70AD6D08B2d59f4
    "0x82b394c5d4eac1b9755eb33bf70ad6d08b2d59f4": {ERC4626Feature.basevol_like},
    # Hyperdrive - HyperEVM vaults (stablecoin money market on Hyperliquid)
    # https://app.hyperdrive.fi/earn
    # Unverified smart contract source code
    # Hyperdrive HYPE Liquidator (HD-LIQ-HYPE)
    "0x9271a5c684330b2a6775e96b3c140fc1dc3c89be": {ERC4626Feature.hyperdrive_hl_like},
    # Hyperdrive vault
    "0xaeaad6d9b096829e5f3804a747c9fdd6677d78f0": {ERC4626Feature.hyperdrive_hl_like},
    # Hyperdrive vault
    "0x72ee42bd660e4f676106c3718b00af06257c9d35": {ERC4626Feature.hyperdrive_hl_like},
    # Hyperdrive vault
    "0x7f2b789ac6d93521fae86cbc838efcfc4f2b004b": {ERC4626Feature.hyperdrive_hl_like},
    # Hyperdrive vault
    "0x5743aec1f06e896544d1638e0febd15098855cb5": {ERC4626Feature.hyperdrive_hl_like},
    # Hyperdrive Liquid Staked Hype (HYPED) - ERC-7535 native HYPE staking vault.
    # Deliberately kept on the list even though its historical price scans fail:
    # totalAssets(), convertToAssets() and maxDeposit() read HyperCore through the
    # read precompiles, so goldsky and dRPC attribute tens of millions of gas to
    # them (-32003 "out of gas" for the whole Multicall3 batch) and they revert
    # with CoreReaderLib.ReadFailure (0x18c34104) once the node no longer holds the
    # matching HyperCore view. The vault itself is live and its implementation
    # 0x6CA870794cd307243FCc8711899e46C74B2D3f2f is source-verified as
    # StakingVaultUpgradeable, so this is not a blacklist case.
    # See docs/README-hyperevm-hypercore-read-gas.md and PR #1536.
    "0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e": {ERC4626Feature.hyperdrive_hl_like},
    # sBOLD - K3 Capital yield-bearing tokenised Liquity V2 Stability Pool deposit
    # https://etherscan.io/address/0x50bd66d59911f5e086ec87ae43c811e0d059dd11
    "0x50bd66d59911f5e086ec87ae43c811e0d059dd11": {ERC4626Feature.sbold_like},
    # Ostium - ostiumLP vault on Arbitrum
    # https://arbiscan.io/address/0x20d419a8e12c45f88fda7c5760bb6923cee27f98
    "0x20d419a8e12c45f88fda7c5760bb6923cee27f98": {ERC4626Feature.ostium_like},
    # Domination Finance - dfUSDC vault on Base
    # https://basescan.org/address/0xA194082Aabb75Dd1Ca9Dc1BA573A5528BeB8c2Fb
    "0xa194082aabb75dd1ca9dc1ba573a5528beb8c2fb": {ERC4626Feature.domination_finance_like},
    # Keep legacy entries visible in this address-only index. Use
    # is_hardcoded_vault() for chain-aware activity exemptions.
    **{address: {ERC4626Feature.ember_like} for address in EMBER_LEGACY_VAULTS},
    # Inverse Finance - sDOLA vault on Ethereum
    # https://etherscan.io/address/0xb45ad160634c528Cc3D2926d9807104FA3157305
    "0xb45ad160634c528cc3d2926d9807104fa3157305": {ERC4626Feature.inverse_finance_like},
    # 40acres - Blackhole USDC vault on Avalanche
    # https://snowtrace.io/address/0xc0485c4bafb594ae1457820fb6e5b67e8a04bcfd
    "0xc0485c4bafb594ae1457820fb6e5b67e8a04bcfd": {ERC4626Feature.forty_acres_like},
    # 40acres - Pharaoh USDC vault on Avalanche
    # https://snowtrace.io/address/0x124d00b1ce4453ffc5a5f65ce83af13a7709bac7
    "0x124d00b1ce4453ffc5a5f65ce83af13a7709bac7": {ERC4626Feature.forty_acres_like},
    # 40acres - Velodrome USDC vault on Optimism
    # https://optimistic.etherscan.io/address/0x08dCDBf7baDe91Ccd42CB2a4EA8e5D199d285957
    "0x08dcdbf7bade91ccd42cb2a4ea8e5d199d285957": {ERC4626Feature.forty_acres_like},
    # 40acres - Aerodrome USDC vault on Base
    # https://basescan.org/address/0xb99b6df96d4d5448cc0a5b3e0ef7896df9507cf5
    "0xb99b6df96d4d5448cc0a5b3e0ef7896df9507cf5": {ERC4626Feature.forty_acres_like},
    # ForgeYields - fyUSDC vault on Ethereum
    # https://etherscan.io/address/0x943109DC7C950da4592d85ebd4Cfed007Af64670
    "0x943109dc7c950da4592d85ebd4cfed007af64670": {ERC4626Feature.forgeyields_like},
    # ForgeYields - fyETH vault on Ethereum
    # https://etherscan.io/address/0x98CD770b4e9905B1263f0c9ae6cdE34E1923508E
    "0x98cd770b4e9905b1263f0c9ae6cde34e1923508e": {ERC4626Feature.forgeyields_like},
    # ForgeYields - fyWBTC vault on Ethereum
    # https://etherscan.io/address/0xeDca8230366B9eaFf06becdD1D261577836AA507
    "0xedca8230366b9eaff06becdd1d261577836aa507": {ERC4626Feature.forgeyields_like},
    # CrystalClear - algorithmic trading vaults on HyperEVM
    # Hardcoded because convertToShares() reverts when called at a specific block
    # (HyperCore precompiles are not available for historical state queries)
    # https://app.crystalclear.finance/app.html#vaults
    # Onyx
    "0x231f66c336512e897855420a2788b83e164c6adf": {ERC4626Feature.crystalclear_like},
    # Amber
    "0x1b463561f264114f9d4db6ff9ee2771b33076b13": {ERC4626Feature.crystalclear_like},
    # Ruby
    "0xb44169e66c898ff70029f9cf2fdb9685d7bc99c6": {ERC4626Feature.crystalclear_like},
    # Moonstone
    "0x015a70185a80d8c8c034e3d360e25a14c7fb8cf0": {ERC4626Feature.crystalclear_like},
    # Emerald
    "0x1efae1f600947ca5dc0e87aa18657f36c559a40b": {ERC4626Feature.crystalclear_like},
    # Diamond (retired)
    "0x318ca1ee088effc96fa67c1bb50c7893c3c4feaa": {ERC4626Feature.crystalclear_like},
    # Opal
    "0x89c08a6f468ca5af65e7d48bc091e5c4025b42c2": {ERC4626Feature.crystalclear_like},
    # Peridot
    "0x2d7acd39b634b50cd37883fe374e1f430e27ea50": {ERC4626Feature.crystalclear_like},
    # Sapphire
    "0x6b88f2975b784531db1159d37cff9f1629e93fa8": {ERC4626Feature.crystalclear_like},
}

for a in HARDCODED_PROTOCOLS.keys():
    assert a == a.lower(), f"Hardcoded protocol address not lowercased: {a}"
