---
name: categorise-vault-strategy
description: Categorise a DeFi vault's investment strategy from its address, link, name, and published strategy context. Use when adding or reviewing StrategyTag classifications for VaultBase adapters or native perpetual DEX vault exports, including their maintained tags.py mappings.
---

# Categorise vault strategy

Assign evidence-based strategy tags to a known vault. Keep the maintained
address-to-tag mapping next to its vault protocol adapter.

## Workflow

1. Identify the vault and its adapter.

   - Resolve the chain and lowercase contract address from the supplied link,
     address, or name. Do not classify a same-address deployment on a different
     chain without confirming it is the same product.
   - For an ERC-4626 adapter, locate
     `eth_defi/erc_4626/vault_protocol/{slug}/vault.py` and read its
     description, `short_description`, nearby address overlays, and protocol
     metadata. Use the vault's official documentation or announcement to
     corroborate material claims.
   - Treat ApeX, Hyperliquid, GRVT, Hibachi, and Lighter as native perpetual DEX
     integrations, not `VaultBase` adapters. Their vaults are materialised by
     `eth_defi/{slug}/vault_data_export.py` with either an address, a platform
     vault ID, or a synthetic address.

2. Select tags from `eth_defi.vault.strategy_tag.StrategyTag`.

   Podcast coverage is an editorial tag maintained by chain and vault address in
   `eth_defi/vault/podcast_tags.py`. Record the episode that covers the vault
   and verify the deployment against the linked vault page or official docs.

   - Assign every supported tag that the documented strategy warrants; tags
     are additive and are not mutually exclusive.
   - Add `multistrategy` to every mixed strategy vault. Keep the specific
     tags for each documented strategy, including `rwa` when applicable.
     For example, both 3Jane tranches fund crypto credit lines and purchases
     of real-world receivables through the same pool. Multiple tags describing
     one activity, such as `rwa` and `rwa_lending` for a single loan strategy,
     are insufficient evidence of a mix.
   - Add `discretionary_trading` when product-specific evidence shows that a
     person or investment team chooses, approves or rebalances investments.
     This includes curator-selected lending markets, yield farms, underlying
     vaults and credit deals, even when the return comes from interest or fees
     rather than trading prices. Retain the supported income-mechanism tags.
   - Identify who makes investment decisions separately from who executes them.
     Human selection with automated execution or allocation can warrant both
     `discretionary_trading` and `algorithmic_trading`, when each is supported.
     A curator name, admin role, multisig, permissioned deposits or the word
     “managed” alone does not establish discretion. Fully rules-driven
     allocation without evidence of human investment choices does not receive
     the discretionary tag. Routine settlement or reward claiming alone does
     not establish algorithmic trading either.
   - Record the evidence of human decisions for the exact product in its tag
     comment. Do not propagate one discretionary product's tags to every vault
     of the same curator, including fixed-universe and automated products.
   - Prefer the most specific tag and include a relevant parent tag where it
     conveys useful search or reporting context. For example, an RWA lending
     vault normally receives both `rwa` and `rwa_lending`.
   - Reserve `index` for passive tracking of a defined basket with equal
     weights, market-capitalisation weights or a comparable weighting rule.
     Rebalancing to match the index is part of tracking. Classify actively
     traded strategies by how they trade, even when marketed as an index.
   - Do not infer a tag merely from a token symbol, protocol name, or generic
     yield marketing. When the strategy is not documented well enough, leave
     the address out of the mapping: `get_strategy_tags()` then returns
     `None`, meaning the information is missing. Use `unknown` only when a
     researched classification explicitly establishes that the strategy is
     unknown.

3. Create or update the protocol tag mapping.

   For a `VaultBase` adapter, use
   `eth_defi/erc_4626/vault_protocol/{slug}/tags.py` with plain lowercase
   string keys. Do not wrap table literals in verbose `HexAddress(...)`
   constructors:

   ```python
   """Maintained strategy classifications for {Protocol} vaults."""

   from eth_defi.vault.strategy_tag import StrategyTag

   STRATEGY_TAGS: dict[str, set[StrategyTag]] = {
       #: Vault: Example RWA lending vault.
       #: Added: 2026-08-17.
       #: Decision material: The issuer describes this product as lending
       #: against real-world assets.
       #: Sources:
       #: - https://issuer.example/vaults/example
       "0x...": {StrategyTag.rwa, StrategyTag.rwa_lending},
   }
   ```

   Where the protocol has `CHAIN_STRATEGY_TAGS` (including Lagoon and Morpho),
   use its `(chain_id, lowercase_address)` keys for deployment-specific evidence.
   Pass the chain ID through both the adapter and persisted-tag resolver; do not
   let an unrelated same-address deployment inherit the classification.

   Keep every EVM address key lowercase and scope every entry to an individual
   vault. `lookup_strategy_tags()` normalises the adapter's `HexAddress`
   input before looking up the string key. Put a Sphinx line-comment block
   immediately above every address-specific entry.
   It must include the vault name, the UTC date the tagging entry was added,
   and the decision material used to assign the tags. Include every page URL
   consulted during the decision directly in the comment; cite repository
   files by their path. Do not add an entry where the source material does not
   support the selected tags. Do not use a bundled or historical research
   snapshot as the sole evidence for a current address classification; verify
   the current metadata row or a current official protocol source before adding
   the entry.

   Aave, Euler, and Morpho adapters automatically add the generic
   `StrategyTag.lending` tag to every vault. Their `STRATEGY_TAGS` mappings are
   additive and should contain only additional address-specific classifications.

   For a native perpetual DEX, use `eth_defi/{slug}/tags.py` with string keys,
   because ApeX, GRVT vault IDs and Hibachi/Lighter synthetic addresses are not
   EVM addresses. Its resolver normally combines the maintained address-specific
   tags with `StrategyTag.perpetual_futures`. If the source description
   explicitly identifies a product as a non-perpetual RWA or fund product,
   omit that default for the address by adding its lowercase identifier to the
   protocol's `NON_PERPETUAL_VAULTS` set and documenting the exception in the
   entry comments; do not infer perpetual-futures exposure from the platform
   name alone.

4. Wire the classification into the correct data path.

   For a `VaultBase` adapter, ensure the corresponding vault class reads the
   mapping:

   ```python
   from eth_defi.erc_4626.vault_protocol.{slug}.tags import STRATEGY_TAGS
   from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

   def get_strategy_tags(self) -> set[StrategyTag] | None:
       """Return maintained strategy tags for this vault."""
       return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)
   ```

   Return a copy so callers cannot mutate the maintained mapping. Preserve
   `None` for an address with no mapping entry.

   For a native perpetual DEX, import the resolver in its
   `vault_data_export.py` module and save its return value in the synthetic
   `VaultRow` as `_strategy_tags`. Do not add a fictional vault class or use
   `HexAddress` for a non-EVM identifier.

5. Add or update focused no-RPC coverage. For a `VaultBase` adapter, check the
   known address returns the exact tag set and an unmapped address returns
   `None`. For a native perpetual DEX, check both the default
   `perpetual_futures` tag and an address-specific tag added by its mapping.
   Format modified Python files and run the focused test.

6. Add a numbered migration for the persisted strategy tags.

   - Read the [migration documentation](../../docs/migration-scripts.md).
     Standalone repair scripts are **legacy format and must not be used** for
     this task. The retired `migrate-vault-strategy-tags.py` command is not a
     production entry point.
   - Allocate a new `migration/scripts/NNN-name.py` for this tag change, even
     if initial migration 008 has already run. Successful numbered scripts are
     immutable and skipped; never reuse 008 as an ongoing refresh command.
   - Reuse `collect_strategy_tag_updates()` from
     `eth_defi/vault_protocols/repairs/strategy_tags.py` against
     `context.metadata()`, stage only `_strategy_tags`, report counts and call
     `context.commit_metadata()`. Do not acquire locks in the helper.
   - Keep metadata writes out of authoring; use isolated snapshots for preview
     and tests when authorised. Do not apply to production while categorising.
   - When a PR is requested, add a **Run after merge** comment following the
     migration guide. Stop the daemon and competing writers before both preview
     and apply, use the direct Compose command for the full pending batch
     (the host launcher is optional),
     then restart the same inspected image for cleaning, exports and uploads.

## Chat output

When reporting a completed categorisation, output one entry per vault with:

- Vault name
- Vault address
- Tags added
- Link to the production migration comment when a pull request was opened.
