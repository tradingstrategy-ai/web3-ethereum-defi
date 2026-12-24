# Vault protocol research

These notes record evidence about particular deployments. For current adapter behaviour, see the [vault protocol catalogue](../source/vaults/index.rst). The [protocol identification skill](../../.claude/skills/identify-vault-protocol/SKILL.md) explains how to investigate a new address.

| Research topic | Implementation reference |
| --- | --- |
| Antarctic event history | [AMLP and AHLP adapter](../../eth_defi/erc_4626/vault_protocol/antarctic/README-Antarctic.md) |
| Buoy share pricing | [Read-only integration](../source/vaults/buoy/index.rst) |
| Kinexys fund tokens | [ODA-FACT accounting](../source/api/kinexys/index.rst) |
| Mellow component and share-token identities | [Mellow vault architecture](../source/vaults/mellow/index.rst) |

For tokenised funds, the [contract research](../../eth_defi/tokenised_fund/docs/tokenised-fund-contracts-compiled.md) records the evidence by deployment. The [tokenised fund API](../source/api/tokenised_fund/index.rst) covers the supported readers.

## Historical audits

- [Ember Third Eye and Mantle Index Four pricing incidents, 22 December 2026](stale-share-prices-2026-12-22.md)
- [IPOR Fusion curator review, 14 December 2026](ipor-curators-2026-12-14.md)
- [Curator discovery, May 2026](curator-discovery-2026-05.md) and [Morpho curator snapshot, 5 May 2026](morpho-curators-2026-05-05.md)
- [Stablecoin metadata audit, 10 June 2026](stablecoin-data-audit-2026-06-10.md)
- [Tokenised fund market research](../../eth_defi/tokenised_fund/docs/tokenised-funds-research.md)
- [NB05 vault adapter assessment (2026-10-28)](nb05-vault-adapter-assessment-2026-10-28.md): deposit/redemption coverage for the 54 traded vaults, settlement modelling gaps and implementation priorities.
