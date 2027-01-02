# ruff: noqa: N999 - Numbered filenames are required by the runner.
"""Onboard the reviewed Infinite Trading DAO Chamber vaults.

Purpose: Index 68 managed pools and fill early USD share prices for the 12 with at least $1,000 in reviewed NAV.
Scope: Ethereum, Optimism, Polygon, Base and Arbitrum registry and Hypersync data
    reviewed on 2 January 2027 at the blocks recorded below.
Branch: add-infinite-trading-vault-protocol
PR title: feat: index Infinite Trading Chamber vaults
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1960
Preserves: Unrelated metadata, existing price observations, reader state and caches.
Expected: up to 68 metadata rows and 12 bounded early-history targets.

Requires archive RPCs and the dense timestamp caches on the five chains. See
docs/source/vaults/infinite_trading/index.rst for the production run reminder.

LLM-generated operational migration. Changes require human review.
"""

import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow.dataset as ds
from eth_typing import HexAddress
from joblib import Parallel, delayed
from tqdm_loggable.auto import tqdm
from web3 import Web3

from eth_defi.compat import native_datetime_utc_fromtimestamp, native_datetime_utc_now
from eth_defi.erc_4626.core import ERC4262VaultDetection, ERC4626Feature
from eth_defi.erc_4626.discovery_base import PotentialVaultMatch
from eth_defi.erc_4626.scan import create_vault_scan_record
from eth_defi.erc_4626.vault_protocol.infinite_trading.constants import PROTOCOL_NAME
from eth_defi.erc_4626.vault_protocol.infinite_trading.discovery import fetch_managed_pools
from eth_defi.erc_4626.vault_protocol.infinite_trading.offchain_metadata import use_infinite_trading_metadata_cache
from eth_defi.provider.env import read_json_rpc_url
from eth_defi.provider.multi_provider import create_multi_provider_web3
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.vaultdb import VaultDatabase, VaultRow
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import PRICE_FILE_NAME, PriceBackfillTarget, check_pending_reader_publication, read_price_cursor, run_price_backfill

logger = logging.getLogger(__name__)

#: Reviewed factory creation block, UTC timestamp and pool-local flow counts
#: through each chain's review block (inclusive). The 12 pools with at least $1,000 in
#: reviewed NAV carry a first-deposit block for the historical backfill.
REVIEWED = {
    1: (
        ("0xa1dfc84db58bef9e2ef676d314d240ee9007c06e", 26_438_952, 1_794_968_915, 2, 0, 26_438_991),  # AI-Managed Blue Chip Index
        ("0xed91a6bf44fff551fed864e86c1aa034636ff475", 23_463_405, 1_759_085_591, 2, 0, None),  # USD Stablecoins Yield Optimizer
    ),
    10: (
        ("0x08837d4bc031b9f7641e25cc901d91424081a176", 106_419_697, 1_688_438_171, 48, 46, None),  # USD Savings Account
        ("0x0889d928cf4e6841d6a55822b521524096b34320", 106_405_872, 1_688_410_521, 15, 19, None),  # Momentum AI Tradebot OP-USDC
        ("0x22584410ecf5b16d5f42df1aebdb311e73dd1a8a", 145_155_936, 1_765_910_649, 0, 0, None),  # RI
        ("0x33d872342d8b03802c22bd753db04776341fc27e", 157_815_236, 1_791_229_249, 0, 0, None),  # TESTEO
        ("0x3f9f29af59b0918b4f5f16d2455d7fe95f96b2cf", 139_509_417, 1_754_617_611, 1, 4, None),  # Ethereum Alpha Vault
        ("0x423582afb8e8693a427bf67d76adf9f6a8e33124", 121_532_328, 1_718_663_433, 12, 13, None),  # USD Stablecoins Velodrome Yield
        ("0x42d1ee9771cc223b545b6370393745da4929758b", 148_518_728, 1_772_636_233, 1, 0, None),  # Ethereum Alpha
        ("0x6a18000ebd71b79d345f9f9753253ae4fff84e27", 139_509_619, 1_754_618_015, 6, 2, 139_509_648),  # Bitcoin Alpha Vault
        ("0x86729853f9cca4c1ec0c160792f36e1bf97d58c3", 142_781_863, 1_761_162_503, 3, 0, None),  # SNX Trading Bot
        ("0x9b1a83432996e4e075dd24d4ed7288a2c4ca730a", 146_594_173, 1_768_787_123, 3, 2, None),  # AAVE Trend Trading Bot
        ("0xa2ffe6ed599e8f7aac8047f5ee0de3d83de1b320", 94_790_421, 1_682_609_930, 66, 54, 94_791_371),  # Ethereum Savings Account
        ("0xa74d3d3227f2e95157d22a09f68ea5e2259329fa", 139_500_786, 1_754_600_349, 2, 4, None),  # VELO-USDC Trading Bot
        ("0xb3daeb9b47bab1e56f29a77eb7a9c7f0ff63221d", 134_407_676, 1_744_414_129, 5, 1, 134_407_728),  # ETH-USDC EMA 11/33 Crossover
        ("0xc92d091325d98c1569c74e7781621586d5dc718a", 144_718_347, 1_765_035_471, 0, 0, None),  # ITP
        ("0xd1fcc6cfa3053c148d1f84424e47cefab45e0b8c", 113_582_508, 1_702_763_793, 4, 5, None),  # Delta Neutral Strategy
        ("0xdf6aee03da0aabe63105780233b8c03aa50067d4", 145_863_453, 1_767_325_683, 1, 1, None),  # Optimism Token (OP) Trading Bot
        ("0xe3c5d61b7caebf0b272d7c8753e45a10e25203ae", 156_789_561, 1_789_177_899, 1, 0, None),  # Optimism Alpha V2 Vault
        ("0xe51af0ba747b9c464057b9099040f4df0b29a7de", 119_485_247, 1_714_569_271, 25, 26, None),  # Bitcoin Yield
        ("0xf819bc2d6aec4f1fb267e84a70078d62640d515d", 150_250_779, 1_776_100_335, 0, 0, None),  # LINK Alpha Vault
    ),
    137: (
        ("0x269782b044b2229a596439c4d8ec99baf32e4c60", 86_779_051, 1_778_603_048, 1, 1, None),  # Chainlink Alpha (LINK)
        ("0x31e109968aa38542c4d9efb9a2daa34b442efa44", 38_676_076, 1_675_020_123, 29, 15, None),  # DeFi 100X Gems
        ("0x4bc2ee59d978a107addc3ab934722c4f01425b9e", 75_869_712, 1_756_620_576, 1, 1, None),  # Polygon Alpha Vault
        ("0x7e850fcd65698224b87a1d25fe637a5de960e5b6", 75_869_678, 1_756_620_502, 1, 1, None),  # Polygon Alpha Vault
        ("0x8bf89709acf102c76c846058ce23f2a363d16f2b", 99_976_014, 1_798_669_557, 1, 0, None),  # Agentic AAVE-USDC Trading + Yiel
        ("0x9112be29c3abedba545cc151103ff7152f11c7b9", 93_642_362, 1_789_168_576, 1, 0, None),  # Polygon Alpha V2 Vault
        ("0x948720ff3f5f26f889b42e22ee8d1c23da5063a3", 44_996_866, 1_689_181_413, 34, 9, 44_997_312),  # Matic Yield
        ("0xb48a390270d41a1663a68708210b7ef4d89ba9f6", 52_247_105, 1_705_088_007, 22, 16, None),  # Infinite Bitcoin Trading
        ("0xb990f805c16b65eb9400a390fd9087e4a249e681", 39_807_758, 1_677_594_253, 7, 13, None),  # LINK-USDC AI Risk Managed
        ("0xc3ffa8d537e31ebf83e7f5f43b481c8101545352", 44_899_969, 1_688_969_776, 11, 10, None),  # USD Delta Neutral Yield
        ("0xd8e1ed48f2ff726642e1caeae2dafc8a2f9aef01", 41_745_741, 1_681_991_149, 10, 4, None),  # Inflation Hedge
        ("0xda1c925f0e42c4577234b1a85e401477f478ccf7", 93_642_384, 1_789_168_609, 1, 0, None),  # Uniswap Alpha V2 Vault
        ("0xe8f78aaa6ac51db0ea5fe64340cbe724c2fa0079", 38_244_294, 1_674_074_917, 62, 51, None),  # HETHS
    ),
    8453: (
        ("0x025fc30f416031c0d57aa40da0ed3bfc1b0f0f8f", 76_592_564, 1_798_508_888, 1, 0, None),  # Agentic ETH-USDC Regime Trading
        ("0x03d1a73d66556f0d7ad0e1f57043e866a7c08d6d", 44_405_818, 1_775_600_983, 5, 2, 44_405_845),  # ETH Alpha Bot
        ("0x052d53ab415dd863881000f4d428b37b1f3f1820", 25_765_821, 1_738_320_989, 11, 2, None),  # Ethereum Maximizer
        ("0x0ae4be81cdbbd7a0a0e86ceb8ef9201837ae41b4", 45_818_367, 1_778_426_081, 1, 0, None),  # Morpho Alpha
        ("0x0b9594ebf3bf815539ab586e18116b7d34043073", 52_550_496, 1_791_890_339, 1, 0, None),  # Coinbase Bitcoin Agentic Trading
        ("0x0d332815152283a6c3ed6ae9dce564b7ab7ab01b", 53_218_158, 1_793_225_663, 1, 0, None),  # Infinite Agent Scalping
        ("0x16faa252b7eace12e8fda63ab42797d0c4f1091d", 75_769_549, 1_798_344_285, 1, 0, None),  # Agentic BTC-USDC Trading + Yield
        ("0x18631250ea45d67f434843a0223e53ed53a1ef8f", 52_451_319, 1_791_691_985, 3, 1, None),  # Ethereum Metamodel Agentic Tradi
        ("0x28ab4579b27c89125c3a8562f60ff9a1a1a9ebe5", 73_489_593, 1_797_888_294, 1, 0, None),  # Agentic DRV Trading
        ("0x29491e215550f5e44ea5cbf8266cbfbf15bac172", 51_068_821, 1_788_926_989, 1, 0, None),  # ETH-USD Agentic Trading
        ("0x2e640bbc82f39761543d822c4403d75236641528", 76_163_250, 1_798_423_025, 1, 0, None),  # Agentic BTC-USDC Trading + Yield
        ("0x43739532376609ae41f6266799acd8553344b7c2", 36_537_969, 1_759_865_285, 8, 0, 36_538_221),  # Base DeFi Protocols Index
        ("0x4664592131d0e2b65c42879dc9cb6da353b62e37", 75_720_956, 1_798_334_566, 1, 0, None),  # Agentic ETH-USDC Trading + Yield
        ("0x48b227d228d8eade9e2de04e0b21319874e9fc15", 53_182_844, 1_793_155_035, 1, 0, None),  # Agentic Leader Rotation
        ("0x4ce9628fae744c86b3e5435d6777aa4ff2cd15b6", 37_626_094, 1_762_041_535, 12, 1, 37_627_345),  # Agentic AERO Trading
        ("0x537bcf9107079501ef71b16e7bdd75cc2b32bca6", 75_720_761, 1_798_334_527, 1, 0, None),  # Agentic DRV Trading II
        ("0x54db076bfac96c02e9a2a66410d69f35ac481fe6", 12_639_877, 1_712_069_101, 13, 14, 12_639_973),  # Ethereum Yield
        ("0x6044e5c34f34f203b715383b19b012146fce30c4", 32_260_830, 1_751_311_007, 4, 1, None),  # cbBTC-USD EMA Crossover
        ("0x640fa02105f58e266d7dd9c16ff06a802087108d", 33_910_303, 1_754_609_953, 4, 3, None),  # AERO Trading Bot
        ("0x7c8c4849b57db7fd6eebf970b851b882d148d38c", 75_721_116, 1_798_334_598, 1, 0, None),  # Agentic ETH-USDC Trading + Yield
        ("0x86bd1921c1511b30326b1df727825704711afc37", 52_665_008, 1_792_119_363, 3, 0, None),  # Infinite Scalping Agent
        ("0x89a36572933540e59a608eeaebe649386e2f2317", 75_764_369, 1_798_343_249, 1, 0, None),  # Agentic Morpho-USDC Trading
        ("0x906b3fa71f011eda7643aad064ad5c38015846d1", 19_338_402, 1_725_466_151, 1, 4, None),  # DHT Automated Trading Bot
        ("0xa3ff483dcc9791d69d876981b1112269a6ed062d", 37_179_361, 1_761_148_069, 5, 1, None),  # Morpho Momentum Trading Bot
        ("0xb1569ec05aba57fd9256ba3816ae9221f23306ee", 22_801_971, 1_732_393_289, 8, 3, 22_802_021),  # Bitcoin Yield
        ("0xbb707e4969d7e9288aa1d96273f1afd61e48e908", 45_556_356, 1_777_902_059, 3, 0, 45_556_544),  # Bitcoin Alpha V2 - Trading Bot
        ("0xc40780f5530248c03e00c947afe6034b3787fbb1", 52_450_520, 1_791_690_387, 1, 1, None),  # ETH-USD Metamodel Test
        ("0xd24261b3830b508a74dbf860e4dd55cbd021f58e", 53_336_410, 1_793_462_167, 1, 0, None),  # ITP API Smoke Test
        ("0xd770898671f6d73c6206a4517d7c92d392ce4b9f", 12_088_650, 1_710_966_647, 7, 10, None),  # USD Yield
        ("0xd92989c7e93a46fc10e6f49b796b529e2b076e3d", 36_538_731, 1_759_866_809, 3, 1, 36_955_816),  # cbBTC Trading Bot
        ("0xdea767d563bb8f4ada0bbd9d681722b2dce2ae87", 45_556_333, 1_777_902_013, 0, 0, None),  # Bitcoin Alpha V2 - Trading Bot
        ("0xe0d20251122bd4c58154880c9f8ddfc2ef4fa967", 44_652_854, 1_776_095_055, 1, 0, None),  # BTC Alpha Vault
    ),
    42161: (
        ("0x37acdfc02b78b53c9a0e21a58746cc71e23a8f05", 169_114_196, 1_704_912_975, 16, 5, None),  # Ethereum Savings Account
        ("0xa50f3446445a1e09546d003b30c798377e97c7e4", 169_080_120, 1_704_904_313, 11, 6, None),  # Arbitrum 100X Gems Index
    ),
}

REVIEW_BLOCKS = {
    1: 26_764_027,
    10: 161_643_896,
    137: 100_120_685,
    8453: 78_480_971,
    42161: 538_923_829,
}


def is_complete_row(row: VaultRow | None) -> bool:
    """Identify a completed Infinite Trading read, including a zero NAV pool."""
    return bool(row and row.get("Protocol") == PROTOCOL_NAME and ERC4626Feature.infinite_trading_like in row.get("features", set()) and row.get("NAV") is not None and row.get("_share_token"))


def fetch_catalogue_row(web3: Web3, block: int, lead: PotentialVaultMatch, cache_path: Path) -> VaultRow:
    """Read the normal scan record at the pinned metadata block.

    :param web3: RPC connection for the pool.
    :param block: Reviewed metadata block for this chain.
    :param lead: Frozen factory identity and activity counts.
    :param cache_path: Scratch path for optional descriptions.
    :return: Complete scan row, ready to stage.
    """
    detected = ERC4262VaultDetection(
        chain=lead.chain,
        address=lead.address,
        features={ERC4626Feature.infinite_trading_like},
        first_seen_at_block=lead.first_seen_at_block,
        first_seen_at=lead.first_seen_at,
        updated_at=native_datetime_utc_now(),
        deposit_count=lead.deposit_count,
        redeem_count=lead.withdrawal_count,
    )
    with use_infinite_trading_metadata_cache(cache_path):
        row = create_vault_scan_record(web3, detected, block, token_cache=None)
    if not is_complete_row(row):
        raise RuntimeError(f"Incomplete Infinite Trading scan row for {lead.chain}-{lead.address} at block {block}")
    return row


def plan_chain_backfill(prices: ds.Dataset, chain: int, first_deposits: dict[str, int], cursor_end: int) -> list[PriceBackfillTarget]:
    """Plan a chain's early history without replacing existing price samples."""
    if not first_deposits:
        return []
    existing = prices.to_table(
        columns=["address", "block_number"],
        filter=(ds.field("chain") == chain) & ds.field("address").isin(list(first_deposits)),
    )
    first_prices = {}
    for address, number in zip(existing["address"].to_pylist(), existing["block_number"].to_pylist(), strict=True):
        first_prices[address] = min(first_prices.get(address, number), number)
    targets = []
    for address, start in first_deposits.items():
        handoff = min(first_prices.get(address, cursor_end), cursor_end)
        if start < handoff:
            targets.append(PriceBackfillTarget(chain, HexAddress(address), start, handoff))
    return targets


def fetch_reviewed_leads(web3: Web3, chain: int, block: int, database: VaultDatabase) -> tuple[dict[VaultSpec, PotentialVaultMatch], dict[str, int]]:
    """Restrict the frozen migration inventory to pools still managed by the DAO.

    :param web3: Archive RPC connection.
    :param chain: Chain identifier in the reviewed inventory.
    :param block: Current block for checking manager attribution.
    :param database: Existing catalogue, used to retain newer flow observations.
    :return: Cumulative leads and first deposit blocks for the price backfill.
    """
    inventory = REVIEWED[chain]
    managed = fetch_managed_pools(web3, chain, block)
    additions = managed.difference(address for address, *_ in inventory)
    if additions:
        logger.info("Incremental discovery will recover %d additional Infinite Trading pools on chain %d: %s", len(additions), chain, sorted(additions))
    candidates = {}
    first_deposits = {}
    for address, first_block, timestamp, deposit_count, withdrawal_count, first_deposit in inventory:
        if address not in managed:
            logger.warning("Skipping former Infinite Trading pool %s on chain %d", address, chain)
            continue
        spec = VaultSpec(chain, HexAddress(address))
        previous = database.leads.get(spec)
        # Keep the snapshot counts and their cursor together. Discovery
        # reconciles any gap to the global event cursor on its first run.
        lead = PotentialVaultMatch(
            chain=chain,
            address=spec.vault_address,
            first_seen_at_block=first_block,
            first_seen_at=native_datetime_utc_fromtimestamp(timestamp),
            deposit_count=deposit_count,
            withdrawal_count=withdrawal_count,
            configuration_count=getattr(previous, "configuration_count", 0),
            infinite_trading_last_block=REVIEW_BLOCKS[chain],
        )
        candidates[spec] = previous if (getattr(previous, "infinite_trading_last_block", None) or 0) > REVIEW_BLOCKS[chain] else lead
        if first_deposit is not None:
            first_deposits[address] = first_deposit
    return candidates, first_deposits


def migrate(context: MigrationContext) -> None:
    """Stage reviewed metadata and backfill the bounded early price intervals.

    The first live price or scheduled reader cursor determines the handoff.
    Starting from the first deposit skips the period before shares exist.
    """
    check_pending_reader_publication(context.data_dir)
    database = context.metadata()
    prices = ds.dataset(context.data_dir / PRICE_FILE_NAME, format="parquet")
    rebuilt = {}
    leads = {}
    targets = []
    workers = int(os.environ.get("MAX_WORKERS", "4"))
    with TemporaryDirectory(prefix="infinite-trading-metadata-") as directory:
        for chain in REVIEWED:
            web3 = create_multi_provider_web3(read_json_rpc_url(chain))
            block = web3.eth.block_number
            end = read_price_cursor(context.data_dir, chain) + 1
            if block < max(REVIEW_BLOCKS[chain], end - 1):
                raise RuntimeError(f"RPC head {block} is behind the reviewed inventory or the price cursor on chain {chain}")
            candidates, first_deposits = fetch_reviewed_leads(web3, chain, block, database)
            targets.extend(plan_chain_backfill(prices, chain, first_deposits, end))

            # A retry after the metadata commit must keep newer observations.
            # Chamber can reject Matic Yield's live Uniswap v3 price, so seed
            # missing data from the reviewed block and leave refreshes to the scanner.
            missing = {spec: lead for spec, lead in candidates.items() if not is_complete_row(database.rows.get(spec))}
            records = Parallel(n_jobs=workers, backend="threading", return_as="generator")(delayed(fetch_catalogue_row)(web3, REVIEW_BLOCKS[chain], lead, Path(directory)) for lead in missing.values())
            for spec, row in zip(missing, tqdm(records, total=len(missing), desc=f"Read Infinite Trading on chain {chain}"), strict=True):
                previous_row = database.rows.get(spec, {})
                for field in ("_flags", "_notes"):
                    if previous_row.get(field):
                        row[field] = previous_row[field]
                for field in ("_description", "_short_description", "_strategy_tags"):
                    if row.get(field) is None and previous_row.get(field) is not None:
                        row[field] = previous_row[field]
                rebuilt[spec] = previous_row | row
            leads.update(candidates)

    database.rows.update(rebuilt)
    database.leads.update(leads)
    context.report(reviewed_vaults=len(leads), seeded_vaults=len(rebuilt), historical_targets=len(targets))
    context.commit_metadata()
    if targets:
        run_price_backfill(context, targets)
