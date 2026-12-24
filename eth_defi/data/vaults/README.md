# Vault protocol metadata

This folder contains metadata for vault protocols and shared logo assets for
vault protocols and curators.

1. Vault protocol names can be found in [eth_defi.erc_4626.core.get_vault_protocol_name()](../../erc_4626/core.py)

2. Each protocol is identified by its slug, which name lowercase, spaces replaced by dash. E.g. `Lagoon Finance` becomes `lagoon-finance`.

3. Each slug has a corresponding YAML file in [Strict YAML format](https://github.com/crdoconnor/strictyaml) stored in the `metadata` subfolder. E.g. for Lagoon Finance there is `metadata/lagoon-finance.yaml`

## Supported protocol tables

The supported protocol tables in the [project README](../../../README.md) and on
the [documentation landing page](../../../docs/source/index.rst) are generated
from these metadata files, their `trading_strategy` and
`integration_documentation` links and their formatted logos. After adding a
protocol or changing those fields, run:

```shell
poetry run python scripts/docs/update-supported-protocols.py
poetry run python scripts/docs/add-listing-links.py
```

The second script links each protocol's documentation page to its Trading
Strategy vault listing, and replaces listing links whose slug has changed.

Integrations, data sources and chains that are not vault protocols are listed
in [docs/supported-protocols.yaml](../../../docs/supported-protocols.yaml).

## Formatted logos

Keep raw downloads and their sources under `original_logos/{slug}/`. Save
formatted 256 × 256 PNG brandmarks under `formatted_logos/{slug}/`.

- `generic.png` is the default brandmark.
- `light.png` is the light brandmark for dark backgrounds.
- `dark.png` is the dark brandmark for light backgrounds.

The curator page header uses `generic.png`. Every curator with a formatted
logo needs this file under its logo slug. If `generic.png` is missing and
`light.png` exists, copy `light.png` to `generic.png`. Keep a dedicated
`generic.png` where one exists. An alias can inherit a canonical feeder's
logo when that feeder publishes it in the curator metadata export. If the
canonical feeder only publishes protocol metadata, copy its formatted logos
into the alias folder so the curator export can publish them too.

## Example YAML file fields

```yaml
name: { protocol name here }
slug: { same slug as in the filename }
short_description: |
  {one line description of the protocol}
long_description: |
  {multi-paragraph description of the protocol in Markdown format}
fee_description: |
  {multi-paragraph description of the fees the user might pay when using the vaults in Markdown format}
links:
  homepage: { web page link }
  app: { direct link to the Dapp page of vaults if available }
  twitter: { link to twitter account }
  github: { link to smart contracts github repo }
  documentation: { link to the developer documentation }
  defillama: { link to protocol defillama page if any }
  audits: { link to an audits page of protocol or a single audit }
  fees: { link to the page that describes fee structure }
  trading_strategy: { link to the protocol on the TradingStrategy.ai website, listed here https://tradingstrategy.ai/vaults/protocols }
  integration_documentation: { link to protocol page here https://web3-ethereum-defi.readthedocs.io/vaults/index.html}
  
# List of links to the vault smart contracts on a blockchain explorer like Etherscan, Routescan.
# Can be anywhere between zero to multiple links.
# If there are no examples, this list is not present.
example_smart_contracts:
  - { example link to a smart contract on a blockchain explorer }
```

If any of the information missing the corresponding field is present, but left empty.

## Writing website descriptions

The `short_description`, `long_description` and `fee_description` fields are
public website copy for DeFi professionals. Explain the product, issuer or
curator in clear, neutral language; describe material stablecoin, redemption,
liquidity, eligibility and fee considerations where they are relevant.

Use inline Markdown links in the body for the official homepage and the primary
source behind important claims. Link launch announcements, product terms and
fee disclosures when they support the description; links in the `links` block
are not a substitute for those citations. Name a public founder, executive or
backer only when an authoritative source confirms the relationship and it gives
useful context.

Do not put repository-specific logic, implementation details, contract method
names, ABI terminology, scanner behaviour or unsupported inferences in these
fields. Keep technical integration detail in the API or integration
documentation instead.
