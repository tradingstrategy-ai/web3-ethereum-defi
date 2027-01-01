# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Fill missing early price history for 39 newly visible Lagoon vaults.

Purpose: Migration 160 makes hidden vaults visible. Some have no prices between
    their first deposit and the first scanned price, so their lifetime returns
    and charts start late.
Scope: 39 exact vaults on Ethereum, HyperEVM, Base, Plasma, Arbitrum and
    Avalanche. Each had a TVL of at least $5,000 and a gap longer than seven
    days. A range starts at the first-seen block in the vault's detection record
    and stops before its first raw hourly price. Both were read from the
    24 December 2026 production snapshot.
Branch: fix/lagoon-listing-status
PR title: fix: stop blacklisting hidden, closed and paused Lagoon vaults
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pulls?q=head%3Afix%2Flagoon-listing-status
Preserves: Metadata, reader state, prices outside the ranges and every other
    vault.
Expected: 39 vaults written, about 4,150 days of hourly prices in total.

LLM-generated operational migration. Changes require human review.

Needs archive RPCs and the dense timestamp cache of all six chains.
"""

from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_PROTOCOL_NAMES
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import PriceBackfillTarget, run_price_backfill

#: Reviewed gaps: first-seen block to the first raw price row, exclusive.
TARGETS = (
    # Ethereum
    PriceBackfillTarget(1, HexAddress("0xb1e65871a38a483eee9436791ac016ddce3ae4ad"), 25_239_048, 25_495_361),  # Evergreen.001
    PriceBackfillTarget(1, HexAddress("0x175ea882b492c9b7a6d5852fe9da560dc7af1c72"), 23_878_752, 24_186_467),  # pyUSDC
    PriceBackfillTarget(1, HexAddress("0xec5dfbb37bf296980d15086b6edfbd12d2836e50"), 24_791_439, 24_878_101),  # Der EURC
    PriceBackfillTarget(1, HexAddress("0x14b8de97d078cabf38ba3d0b7e067618f0e8ab7d"), 24_425_845, 24_516_001),  # Mt Pelerin x Montaigne - Strategy pool
    PriceBackfillTarget(1, HexAddress("0x7d798ce99ee2adc183a865d76b112810d5395ea2"), 25_625_426, 26_028_465),  # 722 Capital USDC
    PriceBackfillTarget(1, HexAddress("0xbc61b1398d2eefa0bc5c3e34511d67606551a6bf"), 25_601_898, 26_028_465),  # Odyssey EURC
    PriceBackfillTarget(1, HexAddress("0xb4a4c9a736f91e2694c6b921445eef3e3585a591"), 24_871_657, 25_123_801),  # Zharta RWA Prime USDC
    PriceBackfillTarget(1, HexAddress("0xeee210457620c065a23ead4ade27d54234d2d43e"), 25_688_728, 26_028_465),  # fsmartDCA
    PriceBackfillTarget(1, HexAddress("0x06940f2a8db4d579eebbc03f8dfa2abf46d64a41"), 25_560_891, 25_665_164),  # Odyssey Stablecoins Systematic
    PriceBackfillTarget(1, HexAddress("0x6c8dc1bf9b5945543bcb046b1e6ab258e57b33d2"), 25_902_563, 26_028_465),  # esmartBTC
    PriceBackfillTarget(1, HexAddress("0xba71097e426983d840569edfa1a01396b56d86ad"), 24_948_056, 26_028_465),  # RockSolid MegaETH USDm Vault
    PriceBackfillTarget(1, HexAddress("0x09857dd84fde6cf5fec2849d703461157ad7f562"), 24_572_515, 24_752_701),  # Bayalis EUR
    PriceBackfillTarget(1, HexAddress("0x8a52dc763a89cab9ab0aad4044e6b089af053323"), 24_771_563, 26_028_465),  # mUSDCx
    PriceBackfillTarget(1, HexAddress("0x128272086dde4bd54b5a85110f97f07559bf7331"), 25_374_448, 26_028_465),  # Odyssey Altcoins
    PriceBackfillTarget(1, HexAddress("0xb9516ba4687a170fbd8d24fb2f7f4b30e7ab42f8"), 24_681_060, 24_942_901),  # Scyther USD
    PriceBackfillTarget(1, HexAddress("0x040604bb6f9a909c4eefc65f0e2565f34e0b1389"), 25_781_725, 26_028_465),  # F(X)N
    PriceBackfillTarget(1, HexAddress("0x5029db6c80de46b6fea2835cfbfe49b9d97c46eb"), 25_153_884, 25_303_201),  # Bayalis USD
    # HyperEVM
    PriceBackfillTarget(999, HexAddress("0xc723add84ee4646044ff28e552808e0a3ac48b54"), 30_558_165, 42_740_003),  # HyperAI Vault
    # Base
    PriceBackfillTarget(8453, HexAddress("0xbe7db44f4ce20dac83b578b94fd35087f66e9754"), 44_524_615, 46_751_410),  # TruMarket
    PriceBackfillTarget(8453, HexAddress("0x2bff679b1a9fbcc202316c1402172747ba2fbf56"), 44_617_550, 45_091_810),  # For Yield v2
    PriceBackfillTarget(8453, HexAddress("0x5f79a4d8400e95399f868b5966d68881568684e5"), 43_606_327, 51_619_408),  # Bayalis EUR
    PriceBackfillTarget(8453, HexAddress("0x075f4d545fda11cd0750ff5c6d2859858d2dfd18"), 42_352_059, 43_889_410),  # ForYield USDFY
    PriceBackfillTarget(8453, HexAddress("0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394"), 62_102_433, 70_514_208),  # Jarvis FX Neutral
    # Plasma
    PriceBackfillTarget(9745, HexAddress("0x5f264836ce02496ccf55d7f9aa5cb34e34319db5"), 2_483_354, 4_736_845),  # Plasma fxSAVE
    PriceBackfillTarget(9745, HexAddress("0x3b9846b9341c16e334b2bb83897fb53eca74922b"), 2_916_396, 4_625_245),  # Excellion Plasma Vault
    PriceBackfillTarget(9745, HexAddress("0x0c1c83c9c203f6920726a0045ff1ea95e9698d0a"), 2_555_936, 33_153_172),  # TID Capital Plasma Yield
    # Arbitrum
    PriceBackfillTarget(42161, HexAddress("0x14f2a9ebbd7b4d60b925053c6cc7900b48f96400"), 408_906_725, 419_029_121),  # AB Nexus USD Vault
    PriceBackfillTarget(42161, HexAddress("0x307139c61d3f884def18c8dc1676eb88e1ed7839"), 428_990_051, 507_212_861),  # USDC Yield
    PriceBackfillTarget(42161, HexAddress("0x57587aee66d70d99024b02919901cfe552f5a0d4"), 440_405_487, 507_212_861),  # Dynamic Alpha Sentiment 2X
    PriceBackfillTarget(42161, HexAddress("0x7f14715bc12214f1ff26a6863334e7c8b644f4f7"), 421_224_315, 507_212_861),  # TID Capital Perp Market Maker
    PriceBackfillTarget(42161, HexAddress("0x433d416cb1437ea5712d82db57ce4221b01c4b39"), 493_779_109, 507_212_861),  # TRX staking
    PriceBackfillTarget(42161, HexAddress("0x8c9e5487bbb195a4d34245cf88cf71e7e9eb7472"), 477_386_536, 498_529_660),  # Hyper Futures Vault
    PriceBackfillTarget(42161, HexAddress("0x4bffc9c90bd68b60886bbab59d9bfad89f426776"), 414_387_240, 507_212_861),  # TetLAg
    PriceBackfillTarget(42161, HexAddress("0x96eeac5402e5ceda9dc8c0b2c34354408430145e"), 423_049_394, 507_212_861),  # Smart Beta Fundamental 2X
    PriceBackfillTarget(42161, HexAddress("0xb414a1f53b987e6b5a33546a165757d3f948b434"), 408_922_229, 507_212_861),  # Smart Beta Sentiment 2X
    PriceBackfillTarget(42161, HexAddress("0x9b96f5e55d55d38187dedaa68bebbf6983a479ff"), 435_763_323, 507_212_861),  # Risk-Adjusted Yield Vault
    PriceBackfillTarget(42161, HexAddress("0x13b9f3709b40fc282b6b4def56b0aa1e877cd81a"), 450_890_295, 503_382_460),  # Lagoon DeFi Vault
    PriceBackfillTarget(42161, HexAddress("0x7c43710b240d1810d9799001ec0964512ffdb077"), 471_141_041, 507_212_861),  # Nutria
    # Avalanche
    PriceBackfillTarget(43114, HexAddress("0xe33e36aac3d791b55d8bd3f1fc8fc84dc5515b5b"), 68_962_216, 96_280_387),  # TiD Capital Avalanche Yield
)


def migrate(context: MigrationContext) -> None:
    """Backfill the reviewed gaps.

    :param context: Guarded runner attempt.
    :raises ValueError: If a target is not a stored Lagoon vault.
    """
    database = context.metadata()
    for target in TARGETS:
        if database.rows.get(target.as_spec(), {}).get("Protocol") not in LAGOON_PROTOCOL_NAMES:
            raise ValueError(f"{target.as_spec().as_string_id()} is not a stored Lagoon vault")
    run_price_backfill(context, TARGETS)
