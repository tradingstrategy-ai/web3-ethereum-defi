# ruff: noqa: N999 - Numbered migration filenames are required by the migration runner.
"""Fill the initial funded price gaps for seven Ember vaults.

Purpose: Restore price and NAV observations from the first funded deposits.
Scope: Seven exact vaults on Ethereum, Arbitrum and Monad. Each range starts at
    the first deposit that minted shares, verified with Hypersync vault logs on
    2 December 2026. Each exclusive end is the first raw hourly price block in
    the 23 November 2026 scanner snapshot.
Branch: investigate-ember-vault-mapping
PR title: feat: detect Ember vault contracts across EVM chains
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1845
Preserves: Metadata, scheduled reader state, prices outside the reviewed ranges
    and all prices for other vaults.
Expected: Restore funded observations for each readable range. Monad recovery
    depends on the configured provider retaining state for the requested blocks.

LLM-generated operational migration. Review before applying.
Run after migration 114 with scanner writers stopped and dense timestamp caches
prepared on Ethereum, Arbitrum and Monad. Use the numbered migration runner.
"""

from eth_typing import HexAddress

from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.price_backfill import PriceBackfillTarget, run_price_backfill

#: Start at the first positive share mint and stop before the first raw price.
TARGETS = (
    # Bitwise Premium+
    PriceBackfillTarget(1, HexAddress("0xbc5d3722376d44f3bc316c6ea61c9bd553be8cbe"), 25_567_834, 25_596_035),
    # Bitwise Basis Arbitrage
    PriceBackfillTarget(1, HexAddress("0x1e739418366065f39ff42dde878004fe1e6c3982"), 26_226_590, 26_247_813),
    # Bitget Bitwise Basis Arbitrage
    PriceBackfillTarget(42161, HexAddress("0x18e2e2de82de517a14d48d6da8ed3fc5ffc06227"), 523_008_015, 523_009_765),
    # Ember TulipaPRWA
    PriceBackfillTarget(1, HexAddress("0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26"), 25_223_272, 25_288_201),
    # Ember Zodiac Treasury Plus
    PriceBackfillTarget(143, HexAddress("0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a"), 109_915_307, 112_802_140),
    # Ember Hilbert
    PriceBackfillTarget(1, HexAddress("0x9f00c771253fb8d231c08b8d57390a989d48c938"), 25_182_549, 25_768_964),
    # Ember Pharos Alpha
    PriceBackfillTarget(1, HexAddress("0xc3aacb558afb635307b66fdb405188138576fc4c"), 24_314_962, 24_566_101),
)


def migrate(context: MigrationContext) -> None:
    """Backfill the reviewed intervals using the classified Ember adapters.

    The shared writer stages raw prices and validates the retained observations
    before publishing. It checks Monad state availability before scanning.

    :param context: Numbered runner context owning preview and persistence.
    :raises ValueError: If any target is missing or has not been classified as Ember.
    """
    database = context.metadata()
    for target in TARGETS:
        spec = target.as_spec()
        if database.rows.get(spec, {}).get("Protocol") != "Ember":
            raise ValueError(f"{spec.as_string_id()} is missing or has unexpected Ember metadata")
    run_price_backfill(context, TARGETS)
