# ruff: noqa: N999 - Numbered migration filenames are required by the runner.
"""Persist the January 2027 Lagoon review: copy, tags and reviewed vaults.

Purpose: Publish rewritten Lagoon descriptions and four strategy
    classifications, and apply the updated reviewed list and manual flags.
Scope: 49 vaults for _description and _short_description, 4 for
    _strategy_tags, and 11 for _flags, _notes, _deposits_open,
    _deposit_closed_reason and _redemption_closed_reason. All frozen below.
Branch: feat/lagoon-curators-descriptions
PR title: feat: refresh Lagoon descriptions, curators and reviewed vaults
PR: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pulls?q=head%3Afeat%2Flagoon-curators-descriptions
Preserves: Existing tags, names, custom notes, prices, leads, reader state,
    timestamp caches, other Lagoon vaults and every other protocol.
Expected: 59 rows and 124 changed fields on the 24 December 2026 snapshot,
    after migration 160. Missing rows are reported.

LLM-generated operational migration. Changes require human review.

Asks Lagoon's public API about the 11 status vaults, one request per second. Any
unanswered vault aborts before the commit. Applying it again to its own output
changes nothing. Run it after migration 160.

Curators are worked out at export time, so they need no stored change. Run the
first export afterwards with FORCE_EXPORT_PROTOCOLS=lagoon-finance.
"""

from eth_defi.erc_4626.vault_protocol.lagoon.constants import LAGOON_PROTOCOL_NAMES
from eth_defi.vault.base import VaultSpec, normalise_vault_description, normalise_vault_short_description
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.vaultdb import VaultDatabase
from eth_defi.vault_protocols.migration import MigrationContext
from eth_defi.vault_protocols.repairs.lagoon import fetch_lagoon_answers, resolve_lagoon_status_updates
from eth_defi.vault_protocols.repairs.strategy_tags import collect_strategy_tag_updates

#: Vaults whose listing warning or manual flag changes.
STATUS_TARGETS = (
    # Removed from the reviewed list: no evidence of who runs them.
    VaultSpec(1, "0xba6cfe8a9d199cd7f3e50114c4e4ec66f2d52c87"),  # Der base USDC
    VaultSpec(1, "0x22f99228f3ba7cfc7189ddf14366970fe0cef0cb"),  # TowerBridge
    VaultSpec(1, "0xf10801bcc3deaf467fb8b3dbb7430111822e6dab"),  # Der USDC
    VaultSpec(1, "0xef39d77c7fb6224ac974c5fa4e3151a6c6ce9594"),  # Muchacho USDC
    VaultSpec(1, "0x23b27310451f2754de34d9c04aa24e8be367124a"),  # UEB3
    VaultSpec(42161, "0x1723cb57af58efb35a013870c90fcc3d60174a4e"),  # Angmar Capital
    VaultSpec(42161, "0xc047d64dafe9e6ac76508835c17c6719f9278c1c"),  # Dynamic Alpha Fundamental 2X
    # Added to the reviewed list.
    VaultSpec(1, "0x8e58388e11edda9a4ae40181f44763c1cfdd5355"),  # Syntropia USDC #2
    # New manual flags.
    VaultSpec(42161, "0xc55c9be465a44717062669d9ebef4a7785cfc2a3"),  # DAMM Stablecoin Fund, abandoned first deployment
    VaultSpec(42161, "0x4bffc9c90bd68b60886bbab59d9bfad89f426776"),  # TetLAg
    VaultSpec(42161, "0x49e09ec55a2d278adc841151a4bc07f34947072a"),  # MVP_HOPPER_USDC
)

#: Vaults that had no strategy tags.
TAG_TARGETS = (
    VaultSpec(56, "0x2795f40bf9a20575125a8f42daa6461b4c0e5615"),  # Supro Vault
    VaultSpec(999, "0xc723add84ee4646044ff28e552808e0a3ac48b54"),  # HyperAI Vault
    VaultSpec(999, "0xb718bdaa857d5ab82c09c7f0c75bfba2f831090a"),  # Etesia Trend Following
    VaultSpec(42161, "0x92e07d29b9982d719dc0b38d1a096b52e089d97c"),  # Master Vault
)

#: Vaults with new or rewritten descriptions.
DESCRIPTION_TARGETS = (
    VaultSpec(1, "0x16b85563902556d205f5c2b4485df3d26b153f96"),  # Gami D1
    VaultSpec(1, "0x23b27310451f2754de34d9c04aa24e8be367124a"),  # UEB3
    VaultSpec(1, "0x2746f31096f23670caf4043f8b30d8d02405a257"),  # stETH Redemption Carry
    VaultSpec(1, "0x33e1339567c183fbadcb43f72d11c47229d468ab"),  # Gami Stake DAO USDC
    VaultSpec(1, "0x401550bc1ce4fb0ffdd86015f49142bbaad29ad8"),  # VOLTA90 MULTI ASSET STRATEGY
    VaultSpec(1, "0x4cb280e63251b9ab24a54def74bf5995d82ff398"),  # Rho X Liquidity Provider
    VaultSpec(1, "0x59b7942f7d2afd085691ce65c152e0d38d4eff22"),  # Gami lvlUSD
    VaultSpec(1, "0x68c2243619760abe0982378197c8fef2f651bd31"),  # BOLD friendly forks Earn
    VaultSpec(1, "0x7895a046b26cc07272b022a0c9bafc046e6f6396"),  # Noon tacUSN
    VaultSpec(1, "0x7d2bd5eb7066957c135585f0f055443451baadad"),  # wstETH Dynamic Leveraged
    VaultSpec(1, "0x7d2c2f54792ad72cb834d298f542145b06b703cb"),  # Murmurr USDC One
    VaultSpec(1, "0x7f35dea44a192764aa50d50e5f0ece1d5a8b0e45"),  # Flint USD
    VaultSpec(1, "0x8595f5ee036e1f7c4f3ca66327ba5f38c21cb7fb"),  # Stablecoin Market Making
    VaultSpec(1, "0x9a458370556a68bdc130a80c35b294d0ad947a6a"),  # Hub Capital crvUSD Vault
    VaultSpec(1, "0x9e0db8f43bb91e2148b0db920e21370525cf3aab"),  # Kamui Boosted Vault
    VaultSpec(1, "0xa00f63e85b3d242568a9edecb48f5e2cf879b07b"),  # Moon Digital AM USDC
    VaultSpec(1, "0xa5ae405242f42c47996a0c6857ff10a77f9bdee6"),  # Kamui Balanced Vault
    VaultSpec(1, "0xca790385506b790554571cbc9da73f0130cdcfd5"),  # Hub Capital USDC vault
    VaultSpec(1, "0xcda323c2df692d989b24ba51d0acca924cf9a344"),  # Kamui Stable Vault
    VaultSpec(1, "0xe6189108823025af329e1d23c8898a7db144bd8e"),  # Vetro USD
    VaultSpec(1, "0xf02030ab0d7385ce4cc2f7f64b7b44430fb44c89"),  # Cross-chain USDC Lending
    VaultSpec(56, "0x2795f40bf9a20575125a8f42daa6461b4c0e5615"),  # Supro Vault
    VaultSpec(143, "0xe95074a86fead8647edff36af2f3f1dd7e8f7adb"),  # DeTrade Core AUSD
    VaultSpec(999, "0x706741d8b6934e3fa7195a55efd97305f9d9d0ef"),  # Dark Jedi Quant Night Stinger Vault
    VaultSpec(999, "0xb718bdaa857d5ab82c09c7f0c75bfba2f831090a"),  # Etesia Trend Following
    VaultSpec(999, "0xc723add84ee4646044ff28e552808e0a3ac48b54"),  # HyperAI Vault
    VaultSpec(8453, "0x06e8b5fde792d74fd2112ece0c2c3f1e5b42f394"),  # Jarvis FX Neutral
    VaultSpec(8453, "0x0a63471da694fc822f5a0a0b65978dda8c8edbe5"),  # DeTrade Applefarm USDC
    VaultSpec(8453, "0x4efc07dca8697792119484af33549f33ab11bf3c"),  # MoneyFi FlowForge Vault
    VaultSpec(8453, "0x79238962903c62865f319f660177e75652ee4780"),  # Fixed/Variable Rate Arbitrage USDC Lending
    VaultSpec(8453, "0x8092ca384d44260ea4feaf7457b629b8dc6f88f0"),  # DeTrade Core USDC
    VaultSpec(8453, "0x87b433543660001cf64ad50afc51cc2a27e73e1d"),  # BTC DCA - Regime Vault
    VaultSpec(8453, "0x9b97bfdfe44d1b113ecd4bf2f243ed36aca34523"),  # DeTrade Core ETH
    VaultSpec(8453, "0xb09f761cb13baca8ec087ac476647361b6314f98"),  # 722Capital-USDC
    VaultSpec(8453, "0xb725f2277f3f62ad017a6dc418433b326a9f6334"),  # MSA - Portefeuille Défensif
    VaultSpec(8453, "0xbe7db44f4ce20dac83b578b94fd35087f66e9754"),  # TruMarket
    VaultSpec(8453, "0xd4401d8bea82e4e6c40bb26ae3a04d2fb7ca4550"),  # DeTrade Core EURC
    VaultSpec(8453, "0xd5c22fa3f7ee979ed7c28e36669b29797ab277e4"),  # GUSDC
    VaultSpec(8453, "0xf56bfe07b8d6e6d74258cdb6969a633629b06b08"),  # MSA - Portefeuille Dynamique
    VaultSpec(9745, "0x0c1c83c9c203f6920726a0045ff1ea95e9698d0a"),  # TID Capital Plasma Yield
    VaultSpec(9745, "0x5f264836ce02496ccf55d7f9aa5cb34e34319db5"),  # Plasma fxSAVE
    VaultSpec(9745, "0xff5ef6464896516c6ccf60da9e199680929fb01c"),  # Cassa Yen Carry & Divergence Trade
    VaultSpec(42161, "0x0f30d4cc24024e51bee5e7805bc7f3e6a88ea59f"),  # Cross-Sectional Statistical Arbitrage
    VaultSpec(42161, "0x647b5ad322c9173a8d3bdf8041b8bddfc456ddc4"),  # TID Capital Arbitrum Yield
    VaultSpec(42161, "0x7c43710b240d1810d9799001ec0964512ffdb077"),  # Nutria
    VaultSpec(42161, "0x92e07d29b9982d719dc0b38d1a096b52e089d97c"),  # Master Vault
    VaultSpec(42161, "0x9e6de1f581d63129af453fe1ea7253b280b4dca8"),  # Volta90 Multi-asset trading strategy
    VaultSpec(43114, "0x3048925b3ea5a8c12eecccb8810f5f7544db54af"),  # Turtle Avalanche USDC
    VaultSpec(43114, "0xb8a14b03900828f863aedd9dd905363863bc31f4"),  # Excellion USDC Vault
)


def migrate(context: MigrationContext) -> None:
    """Work out every change before staging any of them.

    :param context: Runner-owned staged database, report and atomic commit.
    :return: None after a complete preview or apply.
    :raises RuntimeError: If Lagoon leaves a status vault unanswered.
    :raises ValueError: If a target belongs to another protocol, or its copy or
        tags are missing from the code.
    """
    database = context.metadata()
    targets = dict.fromkeys((*STATUS_TARGETS, *TAG_TARGETS, *DESCRIPTION_TARGETS))
    rows = {spec: database.rows[spec] for spec in targets if spec in database.rows}
    updates: dict[VaultSpec, dict[str, object]] = {spec: {} for spec in rows}
    for spec, row in rows.items():
        if row.get("Protocol") not in LAGOON_PROTOCOL_NAMES:
            raise ValueError(f"Expected a Lagoon vault for {spec.as_string_id()}")

    for spec in DESCRIPTION_TARGETS:
        metadata = get_handwritten_vault_metadata(spec.chain_id, spec.vault_address)
        if metadata is None:
            raise ValueError(f"No reviewed copy for {spec.as_string_id()}")
        if spec in rows:
            updates[spec] |= {"_description": normalise_vault_description(metadata.description), "_short_description": normalise_vault_short_description(metadata.short_description)}

    tag_updates, skipped, invalid = collect_strategy_tag_updates(VaultDatabase(rows={spec: rows[spec] for spec in TAG_TARGETS if spec in rows}))
    if skipped or invalid or any(not update.new_tags for update in tag_updates):
        raise ValueError("Could not resolve the reviewed Lagoon strategy tags")
    for update in tag_updates:
        updates[update.spec]["_strategy_tags"] = set(update.old_tags or ()) | update.new_tags

    for spec, snapshot in fetch_lagoon_answers(spec for spec in STATUS_TARGETS if spec in rows):
        updates[spec] |= resolve_lagoon_status_updates(spec, rows[spec], snapshot)

    changed = {spec: {key: value for key, value in fields.items() if rows[spec].get(key) != value} for spec, fields in updates.items()}
    for spec, fields in changed.items():
        database.rows[spec].update(fields)
    context.report(
        inspected_rows=len(rows),
        changed_rows=sum(bool(fields) for fields in changed.values()),
        changed_descriptions=sum("_description" in fields or "_short_description" in fields for fields in changed.values()),
        changed_tags=sum("_strategy_tags" in fields for fields in changed.values()),
        changed_flags={spec.as_string_id(): sorted(flag.value for flag in fields["_flags"]) for spec, fields in changed.items() if "_flags" in fields},
        updated_fields=sum(len(fields) for fields in changed.values()),
        missing_specs=[spec.as_string_id() for spec in targets if spec not in rows],
    )
    context.commit_metadata()
