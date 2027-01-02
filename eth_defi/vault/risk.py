"""Vault risk classification.

- What are the vault risk levels and how they are classified
- The current data of known protocols
"""

import enum

from eth_typing import HexAddress

from eth_defi.vault.flag import BAD_FLAGS, get_vault_special_flags

#: Retired ``minimal`` risk value used by existing vault database pickles.
LEGACY_MINIMAL_RISK_VALUE = 10


class VaultTechnicalRisk(enum.Enum):
    """Vault risk profile enum.

    This risk profile classification is about the technical risk of the vault.
    Outside technical risk, you have market risk, volatility risk and such risk factors which can be modelled separately using finance best practices.

    - Used to classify vaults by their risk profile
    - How this vault risk compares to other vaults (All vaults are high risk compared to the traditional finance)
    - Having a point of time technical audit does not meaningfully lower the risk, because all systems should be evaluated as a whole
      and have continuous transparency and open source development to be considered low risk.

    The unverified smart contracts are the biggest red flag, because
    we cannot verify if they match what the audit says (if there is any).
    """

    #: Reserved only for immutable strategies without an upgrade mechanism,
    #: privileged administration, or other mutable control surface.
    negligible = 1

    #: ``minimal`` and ``low`` had no material semantic distinction and made
    #: the classification needlessly confusing, so they are unified as low.
    low = 20

    #: Deprecated compatibility alias for :attr:`low`.
    #:
    #: New classifications must use :attr:`low`. Historic persisted values
    #: from the former standalone ``minimal = 10`` level are normalised by
    #: :meth:`_missing_` during deserialisation.
    minimal = low

    #: See vault technicak risk matrix documentation.
    high = 30

    #: See vault technicak risk matrix documentation.
    severe = 40

    #: See vault technicak risk matrix documentation.
    dangerous = 50

    #: This vault is blacklisted because it is known not to be "real" in a sense
    #: it is a developer test, using fake stablecoins or tokens, etc.
    #:
    #: By blacklisting vaults, we get them off the reports.
    #:
    blacklisted = 999

    @classmethod
    def _missing_(cls, value: object) -> "VaultTechnicalRisk | None":
        """Map the retired minimal risk value in persisted vault data to low.

        Historic vault database pickles serialise enum members by value. Keep
        them readable after merging the old standalone ``minimal`` level.

        :param value:
            Unknown enum value encountered during deserialisation.
        :return:
            The matching technical risk level, if a legacy mapping exists.
        """

        if value == LEGACY_MINIMAL_RISK_VALUE:
            return cls.low
        return None

    def get_risk_level_name(self) -> str:
        return self.name.replace("_", " ").title()


#: Default classification of vault protocols by their risk profile.
#:
#: See :py:func:`eth_defi.erc_4626.core.get_vault_protocol_name` for the names list.
#:
VAULT_PROTOCOL_RISK_MATRIX = {
    "K3": None,
    "Buoy": None,
    # Verified upgradeable vault/manager and published audits, but no maintained
    # public core-contract development repository. The public SDK and audit
    # reports do not establish ongoing contract-development transparency.
    # See docs/protocol-research/veranta-0x944766f715b51967e56afde5f0aa76ceacc9e7f9.md.
    "Veranta": VaultTechnicalRisk.severe,
    # Compatibility for cached metadata written under the former name.
    "Avantis": VaultTechnicalRisk.severe,
    "Infinit": VaultTechnicalRisk.dangerous,
    # Chamber V2 has verified open-source contracts, public third-party
    # audits and onchain positions. See docs/source/vaults/infinite_trading/index.rst.
    "Infinite Trading": VaultTechnicalRisk.low,
    # Flying Tulip's reviewed sftUSD vault, wrapper and circuit breaker are
    # upgradeable and no public report-level audit covering these deployments
    # has been identified.
    "Flying Tulip": VaultTechnicalRisk.severe,
    # GMX V2 is an established, open-source liquidity protocol with publicly
    # verifiable deployments. Market and oracle exposure remain separate from
    # this technical smart-contract-risk classification.
    "GMX": VaultTechnicalRisk.low,
    # YieldBasis contracts and deployment records are public and maintained,
    # but leveraged AMM/oracle controls remain material protocol risks.
    "YieldBasis": VaultTechnicalRisk.low,
    "Euler": VaultTechnicalRisk.negligible,
    "Morpho": VaultTechnicalRisk.negligible,
    "Enzyme": VaultTechnicalRisk.low,
    "Lagoon Finance": VaultTechnicalRisk.low,
    "T3tris": VaultTechnicalRisk.low,
    "IPOR Fusion": VaultTechnicalRisk.low,
    # Bulla Network has verified, publicly maintained Factoring contracts and
    # published audits. Pool-specific borrower, collection and liquidity risks
    # remain outside this technical smart-contract-risk classification.
    "Bulla Network": VaultTechnicalRisk.low,
    # Kinexys ODA-FACT contracts are permissioned RWA tokens for institutional fund products.
    "Kinexys": VaultTechnicalRisk.low,
    # Midas is a permissioned tokenised investment product platform with
    # audited, verified contracts and centralised NAV/oracle operations.
    "Midas": VaultTechnicalRisk.low,
    # Asseto's AoABT deployment has verified contracts and a public audit.
    "Asseto": VaultTechnicalRisk.low,
    # Rysk Premium uses curator-controlled, epoch-priced option-writing pools.
    # The Rysk contracts and the NAV committee process require separate review.
    "Antarctic": None,
    "Rysk": None,
    # Wildcat markets are mostly unsecured loans to single borrowers. Credit
    # risk depends on the borrower and needs human assessment.
    "Wildcat": None,
    # Franklin Templeton Benji is a permissioned, proprietary fund-token
    # platform. Product and operational risks need human assessment.
    "Franklin Templeton": None,
    # Permissioned, upgradeable CMTAT proxies with issuer-controlled rule engines.
    "Libeara": None,
    # Permissioned issuer-operated token and NAV oracle infrastructure.
    "Spiko": VaultTechnicalRisk.low,
    # Permissioned proprietary SygToken contracts require human risk review.
    "Sygnum": None,
    # Verified upgradeable multi-asset iToken with issuer and basket risks.
    "Theo": VaultTechnicalRisk.low,
    # Securitize DSToken implementations are verified and the underlying
    # protocol is open source. Product-specific fund, issuer, custody and
    # compliance risks need separate assessment.
    "Securitize": VaultTechnicalRisk.low,
    # Ondo share-token and oracle contracts are verified but issuer-operated,
    # permissioned infrastructure with product-specific eligibility controls.
    "Ondo": VaultTechnicalRisk.low,
    # Circle USYC is a permissioned fund token with verified proxy contracts
    # and a centrally operated NAV oracle.
    "Circle USYC": VaultTechnicalRisk.low,
    # WisdomTree's WTGXX deployment depends on permissioned issuer operations
    # and private off-chain NAV data that cannot be independently verified.
    "WisdomTree": VaultTechnicalRisk.dangerous,
    # Superstate USTB uses a verified permissioned fund-token implementation
    # and issuer-operated oracle/allowlist infrastructure.
    "Superstate": VaultTechnicalRisk.low,
    # wstGBP is a non-custodial tokenised sterling wrapper with public contracts.
    "wstGBP": VaultTechnicalRisk.low,
    # Vault Street primeUSD is a permissioned institutional product.
    "Vault Street": VaultTechnicalRisk.low,
    "Velvet Capital": VaultTechnicalRisk.high,
    "Umami": VaultTechnicalRisk.severe,
    # Unverified contracts, no open source repo
    # https://arbiscan.io/address/0xd15a07a4150b0c057912fe883f7ad22b97161591#code
    "Peapods": VaultTechnicalRisk.dangerous,
    "Ostium": VaultTechnicalRisk.high,
    "gTrade": VaultTechnicalRisk.high,
    # Manual review approved 2026-10-28: concentrated governance, operated
    # oracles, no verified Nova-specific audit or public development history.
    "Nova Markets": VaultTechnicalRisk.dangerous,
    "KiloEx": None,
    # Manual review 2026-12-15: the deployed vault source is verified, but Pallas
    # names no operating company or team, has internal audits only and no public
    # repository or development history. Depositor capital leaves the Arbitrum
    # vaults for 2-of-5 Safes whose signers Pallas does not identify, and
    # authorised accounts set the share price and can upgrade the proxies.
    # https://pallas.fund/docs/#safe-and-governance
    "Pallas": VaultTechnicalRisk.severe,
    # Kiln OmniVault contracts are audited and use verified beacon-proxy deployments.
    "Kiln": VaultTechnicalRisk.low,
    "Domination Finance": VaultTechnicalRisk.severe,
    # No audits
    "Plutus": VaultTechnicalRisk.severe,
    "Harvest Finance": VaultTechnicalRisk.low,
    "D2 Finance": VaultTechnicalRisk.high,
    "Untangle Finance": VaultTechnicalRisk.low,
    "Yearn": VaultTechnicalRisk.low,
    "Goat Protocol": VaultTechnicalRisk.low,
    "USDai": VaultTechnicalRisk.low,
    "AUTO Finance": VaultTechnicalRisk.low,
    "NashPoint": VaultTechnicalRisk.low,
    # AlphaPrimer has no published independent audit. Its security review
    # names no reviewer. Upgrades require a 4-of-5 Safe and a 24-hour timelock.
    # https://github.com/alphaprimer-research/defi-autopilot/blob/main/security/SECURITY_REVIEW.md
    "AlphaPrimer": VaultTechnicalRisk.severe,
    # Barker H1 uses an upgradeable implementation which is not verified on
    # HyperEVM Scan. No public audit or source repository was located.
    "Barker": None,
    "Silo Finance": VaultTechnicalRisk.low,
    # Summer.fi was blacklisted after 2026-07-06 exploit reporting.
    #
    # CryptoBriefing reported that Blockaid flagged an active Summer.fi exploit
    # with approx. $6M DAI drained from Ethereum contracts including
    # 0x98C49e13bf99D7CAd8069faa2A370933EC9EcF17.
    #
    # Source: https://cryptobriefing.com/blockaid-detects-6m-exploit-summer-fi/
    "Summer.fi": VaultTechnicalRisk.blacklisted,
    "Llama Lend": VaultTechnicalRisk.low,
    "Foxify": VaultTechnicalRisk.dangerous,
    "Liquid Royalty": VaultTechnicalRisk.severe,
    "cSigma Finance": VaultTechnicalRisk.severe,
    "Spark": VaultTechnicalRisk.negligible,
    # Frankencoin - open-source, over-collateralised stablecoin protocol with
    # verified ERC-4626 savings vaults.
    "Frankencoin": VaultTechnicalRisk.low,
    # 3Jane - uncollateralised credit money market; audited (Veridise, Sherlock, Electisec) and open source
    "3Jane": VaultTechnicalRisk.low,
    "Teller": VaultTechnicalRisk.severe,
    "Deltr": VaultTechnicalRisk.dangerous,
    # The reviewed Arcus pTokens use a BeaconProxy whose implementation is not
    # source-verified. Their product mechanics, fee schedule, and redemption
    # terms have not been independently verified.
    "Arcus": VaultTechnicalRisk.dangerous,
    "Upshift": VaultTechnicalRisk.severe,
    # Shift has public source code and an SB Security audit; executor and TVL
    # feed operational risks remain separate from this technical classification.
    "Shift": VaultTechnicalRisk.low,
    "Shift DeFi": None,
    "Sky": VaultTechnicalRisk.negligible,
    "Maple": VaultTechnicalRisk.negligible,
    "Centrifuge": VaultTechnicalRisk.negligible,
    "Ethena": VaultTechnicalRisk.negligible,
    # Reviewed 2026-10-29: public matched source and audits, but upgradeable
    # contracts, privileged loss reporting and offchain backing visibility.
    # docs/protocol-research/tori-vault-risk-and-fees.md
    "Tori Finance": VaultTechnicalRisk.high,
    "Decentralized USD": VaultTechnicalRisk.severe,
    "Term Finance": VaultTechnicalRisk.low,
    # The vault does not give any indication what kind of underlying activity and positions
    # the vault has. Users cannot assess what they are investing in.
    # See https://app.superform.xyz/vault/1_0x942bed98560e9b2aa0d4ec76bbda7a7e55f6b2d6
    "Superform": VaultTechnicalRisk.severe,
    "Royco": None,
    "ETH Strategy": VaultTechnicalRisk.low,
    "Yuzu Money": VaultTechnicalRisk.low,
    "Altura": VaultTechnicalRisk.blacklisted,
    "Spectra": VaultTechnicalRisk.low,
    "Gearbox": VaultTechnicalRisk.low,
    # Mainstreet Finance vaults are blacklisted due to a reported scam.
    "Mainstreet Finance": VaultTechnicalRisk.blacklisted,
    "YieldFi": None,
    "Resolv": None,
    "Curvance": None,
    "Singularity Finance": None,
    "Brink": None,
    "Accountable": VaultTechnicalRisk.severe,
    "YieldNest": VaultTechnicalRisk.low,
    # Nest's verified vault contracts are upgradeable and depend on accountants,
    # issuers and offchain real-world-asset operations. Product risk is separate.
    "Nest": None,
    "Secured Finance": VaultTechnicalRisk.low,
    "Dolomite": None,
    # No public GitHub repository for the contract development
    "HypurrFi": VaultTechnicalRisk.severe,
    "Fluid": VaultTechnicalRisk.low,
    "ZeroLend": VaultTechnicalRisk.dangerous,
    "USDX Money": None,
    # Nara's documentation states that public audit reports are still outstanding.
    "Nara": None,
    "Hyperlend": VaultTechnicalRisk.severe,
    "Sentiment": VaultTechnicalRisk.low,
    "infiniFi": None,
    # Unverified smart contract source code
    "Renalta": VaultTechnicalRisk.dangerous,
    # Avant - strategies are not published smart contracts
    "Avant": VaultTechnicalRisk.severe,
    # aarnâ - new protocol, risk not yet assessed
    "aarnâ": None,
    # Aera - Github activity does not indicate transparent development process and lacks basic unit testing best practices
    "Aera": VaultTechnicalRisk.severe,
    # Yo - YoVault_V2 source was not available on Github, and the development seems not to be transparent
    "Yo": VaultTechnicalRisk.severe,
    # Frax - extensively audited, open source, well-established protocol
    "Frax": VaultTechnicalRisk.low,
    # Axis's fully custodial offchain assets and trading positions are not transparently disclosed.
    "Axis": VaultTechnicalRisk.severe,
    # Hyperdrive - unverified smart contracts, suffered $782k exploit in 2025
    "Hyperdrive": VaultTechnicalRisk.dangerous,
    # BaseVol - options protocol on Base, audited by FailSafe, Diamond proxy architecture
    "BaseVol": VaultTechnicalRisk.severe,
    # sBOLD - audited by ChainSecurity, open source on GitHub
    "sBOLD": VaultTechnicalRisk.low,
    # Hyperliquid - native vaults on Hypercore, closed-source centralised exchange
    "Hyperliquid": VaultTechnicalRisk.severe,
    # GRVT - centralised perp DEX on ZKsync-based chain, closed-source
    "GRVT": VaultTechnicalRisk.severe,
    # Ember - audited, open-source contracts at https://github.com/ember-protocol/Ember-Vaults-EVM
    "Ember": VaultTechnicalRisk.low,
    # Lighter - centralised perp DEX on ZK-rollup, closed-source
    "Lighter": VaultTechnicalRisk.severe,
    # Hibachi - closed-source native perp venue
    "Hibachi": VaultTechnicalRisk.severe,
    # Native managed exchange subaccounts; a vault-specific risk review is pending.
    "Derive": None,
    # Transparency dashboards do not remove centralised counterparty, custody
    # and asset-freeze risks when capital is deployed to external venues.
    # Execution is not restricted to decentralised exchanges: the documented
    # venue mix includes centralised exchanges, DEXs and DeFi protocols.
    # https://docs.neutral.trade/neutral-strategy-vaults/how-they-work
    "Neutral Trade": VaultTechnicalRisk.high,
    # ApeX - closed-source native perp venue with centrally published metrics
    "ApeX": VaultTechnicalRisk.severe,
    # Inverse Finance - sDOLA savings vault, open source but limited audits
    "Inverse Finance": VaultTechnicalRisk.severe,
    # 40acres - 4 independent audits by Sherlock, active bug bounty, open source contracts
    "40acres": VaultTechnicalRisk.low,
    # ForgeYields - audited (see https://forge-labs.gitbook.io/forge-docs/other/audits)
    "ForgeYields": None,
    # CrystalClear - verified contracts on Hyperscan, UUPS proxy, no public audits yet
    "CrystalClear": None,
    # Pear's deployed HyperEVM vault source is unpublished. The public audit
    # could not be tied to the live implementation. See the Pear verification table.
    # https://web3-ethereum-defi.readthedocs.io/vaults/pear/index.html#execution-support
    "Pear": VaultTechnicalRisk.dangerous,
    # Aave - v4 Tokenization Spoke; blue-chip lending protocol, audited (ChainSecurity)
    # and a 6-week public security contest, open source contracts.
    "Aave": VaultTechnicalRisk.low,
    # Mellow - audited Core Vault architecture with verified component contracts.
    "Mellow": VaultTechnicalRisk.low,
    # Atoma - verified Arbitrum ERC1967 proxy implementation, but new protocol and no public audit found.
    "Atoma": VaultTechnicalRisk.severe,
    # Symbiotic Core V2 is verified, open source, and has public audit reports;
    # each curator's delegated strategy still requires separate risk assessment.
    "Symbiotic": VaultTechnicalRisk.low,
}

#: Reviewed disabled GMX GM markets on Arbitrum One (chain 42161).
#:
#: The 2026-10-01 smoke scan found these among 47 overdue vaults. On
#: 2026-10-02 a real Multicall read of GMX DataStore confirmed
#: ``getBool(is_market_disabled_key(market)) == True`` for all 14 at block
#: 510,963,697. This is explicit protocol disablement, not an inference from
#: old prices, low TVL or a transient provider failure. Each entry below also
#: records its last positive cached deposit-context valuation observation.
#:
#: Source semantics: :func:`eth_defi.gmx.vault_catalog._fetch_market_enabled`
#: reads the key defined by GMX's canonical ``Keys.sol``:
#: https://github.com/gmx-io/gmx-synthetics/blob/main/contracts/data/Keys.sol
#: Investigation and the complete affected-vault inventory:
#: https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1614#issuecomment-5950718827
#:
#: One maintained set feeds both report risk overrides and the scanner's
#: existing contract blacklist. This prevents a disabled product's old TVL
#: from demanding new source prices, while preserving its saved metadata,
#: historical prices, source events and reader cursor. Catalogue refreshes
#: still retain these products, making later protocol re-enablement observable.
#: If GMX re-enables an entry, review its genuine valuation source and remove
#: it here to restore both reporting and scanning. Enabled but quiet GMX
#: products, Antarctic's sparse settlements and unresolved ERC-4626 reads
#: are deliberately outside this reviewed exclusion.
REVIEWED_DISABLED_GMX_VAULTS: frozenset[HexAddress] = frozenset(
    HexAddress(address.lower())
    for address in {
        # GM swap [USDC-DAI]; last valuation 2026-01-15 13:36:20 UTC.
        HexAddress("0xe2fedb9e6139a182b98e7c2688ccfa3e9a53c665"),
        # GM swap [USDe-USDC]; last valuation 2024-09-19 08:12:47 UTC.
        HexAddress("0x45ad16aaa28fb66ef74d5ca0ab9751f2817c81a4"),
        # GM SATS [WBTC-USDC]; last valuation 2026-02-24 14:09:07 UTC.
        HexAddress("0x8ea4fb801493dad8724f90fb2e279534fa591366"),
        # GM TON [WETH-USDC]; last valuation 2026-08-31 23:49:17 UTC.
        HexAddress("0x15c6ebd4175fff9ee3c2615c556fcf62d2d9499c"),
        # GM BOME [WBTC-USDC]; last valuation 2026-02-14 05:56:22 UTC.
        HexAddress("0x71237f8c3d1484495a136022e16840b70ff84a69"),
        # GM MEME [WBTC-USDC]; last valuation 2026-02-24 06:55:21 UTC.
        HexAddress("0x6cb901cc64c024c3fe4404c940ff9a3acc229d2c"),
        # GM MEW [WBTC-USDC]; last valuation 2026-02-24 13:07:06 UTC.
        HexAddress("0x71b7ff592a974e2b501d8a7a11f5c42dcd365244"),
        # GM MELANIA [WETH-USDC]; last valuation 2026-07-30 18:04:14 UTC.
        HexAddress("0x12fd1a4bdb96219e637180ff5293409502b2951d"),
        # GM AI16Z [WBTC-USDC]; last valuation 2026-07-30 11:59:14 UTC.
        HexAddress("0xd60f1ba6a76979effe706bf090372ebc0a5bf169"),
        # GM OM [WBTC-USDC]; last valuation 2026-02-18 16:33:43 UTC.
        HexAddress("0x89eb78679921499632ff16b1be3ee48295cfcd91"),
        # GM PI [WBTC-USDC]; last valuation 2026-08-22 18:10:47 UTC.
        HexAddress("0x39ac3c494950a4363d739201ba5a0861265c9ae5"),
        # GM BRETT [WETH-USDC]; last valuation 2026-02-24 06:34:20 UTC.
        HexAddress("0x6eee8098dbc106aede99763fa5f955a5bbc42c50"),
        # GM KTA [WETH-USDC]; last valuation 2026-05-27 02:34:18 UTC.
        HexAddress("0x970b730b5dd18de53a230ee8f4af088dbc3a6f8d"),
        # GM IP [WBTC-USDC]; last valuation 2026-06-28 12:30:11 UTC.
        HexAddress("0x5ff52be1968107d7886a8e9a64874a45c8f5d96a"),
    }
)


#: Particular vaults that are broken, misleading or otherwise problematic.
#: Users do not want to interact with these and they cause confusion, so we just drop them from reports.
#:
#: Lowercase address-specific assessments, including explicit unassessed entries.
VAULT_SPECIFIC_RISK = {
    # Liquid USDC has verified Vault V1 contracts and published audits.
    # Timelocked upgrades and operator-settled batches still rely on privileged
    # administration, cross-chain messaging, bridging and oracle inputs.
    # https://docs.shiftdefi.com/security/multisig-and-timelock
    # https://docs.shiftdefi.com/security/audits
    "0x1d71c888961c4600cf0e31f6196b4da7fe72e4b3": VaultTechnicalRisk.high,
    # Native Ethereum strUSD review, 2026-10-29. Match the protocol matrix
    # when older scans retain a weaker rating. This existing matrix is
    # address-scoped; classification itself remains chain-aware.
    # docs/protocol-research/tori-vault-risk-and-fees.md
    "0x280839980a7ed0d7717f64125fe241012e5f5815": VaultTechnicalRisk.high,
    # Manual Nova risk decision, 2026-10-28. Include both addresses so the
    # reviewed rating also supersedes stale scan metadata. NLP remains Lagoon.
    # See vault_protocol/nova_markets/README-Nova-Markets.md for the evidence.
    "0x9ca80193712f372e2ff33a00127292884f6f8598": VaultTechnicalRisk.dangerous,
    "0xeeed7bb939d65938fe8f40dd898cd5942e32f09e": VaultTechnicalRisk.dangerous,
    # Asseto IP Vault remains under verification; do not inherit AoABT's assessment.
    # docs/protocol-research/ip-vault-0x2ba3fc5bdbbe7be2630fb71e759739625246bcd9.md
    "0x2ba3fc5bdbbe7be2630fb71e759739625246bcd9": None,
    # FCS equity has not been assigned the savings product's technical risk rating.
    "0xdb861830d9ae2d1fcf99fa0cfd3973de382b0b5b": None,
    # Kitsune
    # https://arbiscan.io/address/0xe5a4f22fcb8893ba0831babf9a15558b5e83446f#code
    "0xe5a4f22fcb8893ba0831babf9a15558b5e83446f": VaultTechnicalRisk.blacklisted,
    # kUSDC
    # https://basescan.org/address/0x43e3e6ffb2e363e64cd480cbb7cd0cf47bc6b477
    "0x43e3e6ffb2e363e64cd480cbb7cd0cf47bc6b477": VaultTechnicalRisk.blacklisted,
    # Savings GYD
    # Protocol no longer active?
    # https://x.com/TradingProtocol/status/1999448052034076863
    "0xea50f402653c41cadbafd1f788341db7b7f37816": VaultTechnicalRisk.blacklisted,
    # Yearn ARB/USDC.e silo strategy vault
    # 100% utilisation on Silo V1, likely cooked
    # https://gov.yearn.fi/t/what-is-the-status-of-silo-lender-arb-usdc-e/14572
    # "0x9fa306b1f4a6a83fec98d8ebbabedff78c407f6b": VaultTechnicalRisk.low,
    # Superform vault - no indication of underlying activity or positions
    # https://app.superform.xyz/vault/1_0x942bed98560e9b2aa0d4ec76bbda7a7e55f6b2d6
    "0x942bed98560e9b2aa0d4ec76bbda7a7e55f6b2d6": VaultTechnicalRisk.blacklisted,
    # -----------------------------------------------------------------------
    # HyperEVM (chain id 999) vaults that value themselves from HyperCore
    #
    # Full write-up, measurements and reproduction snippet:
    #   docs/README-hyperevm-hypercore-read-gas.md
    # Investigation, blacklist audit and the reasoning behind these entries:
    #   https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1536
    #
    # Read this before adding, removing or trusting any HyperEVM entry below.
    #
    # What HyperCore is
    # -----------------
    # Hyperliquid runs two paired execution environments: HyperCore (the L1
    # order book, spot balances, staking and vault equity) and HyperEVM (the
    # EVM chain). A HyperEVM contract cannot read HyperCore storage directly;
    # it staticcalls the HyperCore *read precompiles* in the range
    # 0x...0800 - 0x...0810:
    #
    #   0x...0800 position              0x...0806 mark price
    #   0x...0801 spot balance          0x...0807 oracle price
    #   0x...0802 user vault equity     0x...0808 spot price
    #   0x...0803 withdrawable          0x...0809 L1 block number
    #   0x...0804 delegations           0x...080a-0x...080c asset/token info
    #   0x...0805 delegator summary     0x...0810 core user exists
    #
    # Vaults whose NAV lives on HyperCore therefore call precompiles inside
    # totalAssets(), and transitively inside convertToAssets() and
    # maxDeposit(). totalSupply() stays a plain ERC-20 storage read.
    #
    # The fingerprint
    # ---------------
    # That asymmetry is how this failure mode is recognised: totalAssets(),
    # convertToAssets() and maxDeposit() misbehave while totalSupply() always
    # answers. A vault that is dead or cooked fails on all four.
    #
    # Failure mode A - the HyperCore view is only available near the head
    # -------------------------------------------------------------------
    # A read precompile answers from the node's live HyperCore view, not from
    # the historical EVM state trie. Outside that view the staticcall fails and
    # the contract turns it into a revert. Hyperdrive's CoreReaderLib raises
    # ReadFailure(address) = 0x18c34104, whose argument names the precompile
    # that could not be read; other implementations use their own strings, for
    # example "SpotBalance precompile call failed".
    #
    # Measured on 2026-08-28: for HYPED the boundary was a single block, with
    # totalAssets() reverting up to 44,372,819 and succeeding from 44,372,820,
    # roughly two minutes behind the head. At the same block one provider
    # answers and another reverts, and the two swap places minutes later. So
    # this is a per-node, per-moment property, not a property of the block, and
    # no provider can reconstruct these vaults' NAV for an arbitrary past
    # block. Historical gaps for such a vault must never be "repaired" by
    # rescanning: the data does not exist anywhere.
    #
    # Failure mode B - provider gas accounting, not real out of gas
    # -------------------------------------------------------------
    # goldsky and dRPC attribute an enormous gas figure to precompile
    # staticcalls. The same totalAssets() that executes in about 117k gas on
    # Alchemy is accounted at tens of millions there, and Alchemy's own
    # estimate_gas for it inside Multicall3 reports 2,843,730. Consequences:
    #
    # - The batch is rejected up front with
    #   -32003 "out of gas: gas required exceeds: <cap>", echoing whatever cap
    #   we send: 1M, 10M, 30M, 100M and 299M all come back refused. Nothing
    #   actually runs out of gas during execution.
    # - Multicall3 tryBlockAndAggregate() concatenates every sub-call, so one
    #   such vault aborts the whole historical price batch and the scanner
    #   loops with provider rotation and batch shrinking. Shrinking only helps
    #   when the offending vault happens to drop out of the batch, which is why
    #   the failure looks random and moves between fallbacks.
    #
    # How to diagnose before touching this list
    # -----------------------------------------
    # 1. Replay the logged tryBlockAndAggregate (0x399542e9) payload group by
    #    group per address, and duplicate one address's calls x2 / x4 / x8. A
    #    real hog fails alone when duplicated; a bystander never does.
    # 2. Call *without* an explicit gas field. An imposed cap produces false
    #    verdicts: the 2,000,000 CALL_GAS default of
    #    scripts/erc-4626/poke-hyperevm-vault-calls.py is what wrongly
    #    condemned LONGV4 and Altcopy Flagship, see below.
    # 3. Probe at head, head-20k, head-100k and head-500k on every provider in
    #    JSON_RPC_HYPERLIQUID, not just the one that failed.
    # 4. Run debug_traceCall with callTracer and list the callees in the
    #    0x...0800 - 0x...0810 range. This works even for unverified vaults and
    #    proves the HyperCore dependency.
    # 5. Fetch verified source through the Etherscan v2 unified API with
    #    chainid=999 (Sourcify has no HyperEVM coverage) and grep for
    #    CoreReaderLib. Resolve the proxy implementation first.
    #
    # Blacklist policy for this failure mode
    # --------------------------------------
    # Blacklist only when the whole valuation surface is unusable, including at
    # the head, on every provider. A provider refusing to price a batch, or an
    # exceeded cap that we imposed ourselves, is not evidence of a broken
    # contract, and blacklisting on that basis silently deletes a live vault
    # from reports. Hyperdrive Liquid Staked Hype
    # 0x4d0fF6a0DD9f7316b674Fb37993A3Ce28BEA340e is the worked counter-example:
    # it triggers both failure modes and is deliberately kept off this list.
    #
    # The entries below are blacklisted for the narrower reason that their
    # historical valuation is unobtainable on every provider, which is what the
    # price pipeline needs. They are live at the head, so if a head-NAV-only
    # path is ever added they should be revisited.
    # -----------------------------------------------------------------------
    #
    # Altcopy Index. debug_traceCall shows totalAssets() reading the spot
    # balance precompile 0x...0801 and the user vault equity precompile
    # 0x...0802 eight times. Cheap at the head (estimate_gas 222,530, 8,168
    # USDC of assets) but the call fails at head-20k, head-100k and head-500k
    # on every provider (PR #1536).
    #
    # LONGV4 0x2eee42a0704dd4c0ff8141f85e24de9085a76093 and Altcopy Flagship
    # 0xcdb9671e671562b60481e4929ef80a5360af718b were removed from this list on
    # 2026-08-28. Their entries claimed "all providers reject the 2,000,000-gas
    # probes", which was diagnosis step 2 above going wrong: that 2M is our own
    # CALL_GAS default, not a provider limit. Without it LONGV4 reads to
    # head-500k on Alchemy and Altcopy Flagship reads to head-500k on all three
    # providers (PR #1536).
    "0xf8f7c57fb94cc1f7f2c77dc29b5216c4d3c3125d": VaultTechnicalRisk.blacklisted,
    # Hyperdrive HLP and Gamma Symphony Vault. Both failure modes above,
    # measured on 2026-08-28 (PR #1536):
    #
    # - Both proxies share the implementation
    #   0xa05959fbd41e30396446c36d099e5f3b20fb6ad6, verified on chain 999 as
    #   TokenizedVaultUpgradeable, which consumes the same CoreReaderLib as
    #   HYPED. debug_traceCall shows totalAssets() staticcalling the L1 block
    #   number precompile 0x...0809.
    # - They answer at the head (9,024 USDC and 36 USDC of assets), so the
    #   0x18c34104 = ReadFailure(0x...0809) reverts recorded for them at block
    #   41,858,003 and at head-20,000 on all three providers mean "no
    #   historical NAV", not "broken vault".
    # - totalSupply() has always worked, which is the fingerprint above.
    #
    # Current-state probes working again does not restore the missing history,
    # so they stay listed until a head-only valuation path exists.
    "0x6ed613e86e8d0b6617e445f17323ac0162ff6ce6": VaultTechnicalRisk.blacklisted,
    "0x2b37f3566933e4dbe59c6b86bedbc91c1e04d774": VaultTechnicalRisk.blacklisted,
    # Raga Hype Stable Strategy (rHYPE) on HyperEVM, asset USDt0
    # 0xb8ce59fc3717ada4c02eadf9682a9e934f625ebb. The ERC-1967 proxy delegates
    # totalAssets() to an AccountMarginSummary HyperCore precompile read at
    # 0x...080f. At the head the direct call is cheap (~94k gas), but two copies
    # of the normal four ERC-4626 scanner probes make both Goldsky and dRPC
    # reject Multicall3 with out-of-gas. Alchemy can answer at the head, but
    # totalAssets() already reverts at head-200 on Alchemy, Goldsky and dRPC:
    # "Account margin summary precompile call failed". Repeated provider
    # failover, smaller batches and direct calls therefore cannot produce the
    # historical NAV required by the generic price scanner.
    "0xa4ab2aa522234a2ea2713ebade0fec069e4f3a95": VaultTechnicalRisk.blacklisted,
    # RatesETF (RATES) on HyperEVM, asset USDt0
    # 0xb8ce59fc3717ada4c02eadf9682a9e934f625ebb. The proxy's totalAssets()
    # reads HyperCore's withdrawable-balance precompile at 0x...0803. The call
    # is ~197k gas on a working head, yet combining it with another affected
    # vault's four ERC-4626 probes exhausts Goldsky's and dRPC's Multicall3 gas
    # accounting. Historical calls at head-200 fail on all three configured
    # providers with "Withdrawable precompile call failed". This has remained
    # unreliable despite repeated provider retries, batch reduction and
    # Alchemy failover, so it cannot be a generic historical valuation source.
    "0xda482b56c85da2ec8e59d65ec4b1f9a6b414061e": VaultTechnicalRisk.blacklisted,
    # Raga Hype Stable Strategy (rHYPE) on HyperEVM, asset USDt0
    # 0xb8ce59fc3717ada4c02eadf9682a9e934f625ebb. This is a separate proxy
    # from the rHYPE vault above; totalAssets() reaches HyperCore SpotBalance
    # at 0x...0801. It is inexpensive (~94k gas) when the provider can serve
    # current Core state, but duplicating its four-probe batch causes Goldsky
    # and dRPC to reject the Multicall3 request as out of gas. At head-200 its
    # valuation read fails on Alchemy, Goldsky and dRPC with "SpotBalance
    # precompile call failed". Many direct-call, retry, batch-size and provider
    # failover attempts have not made historical reads reliable; blacklist it
    # rather than repeatedly stalling the scanner.
    "0x77f1652d969dd56a75a2cb1a7c60fb7c314d71a3": VaultTechnicalRisk.blacklisted,
    # Rocket Markets Survivor Vaults on Monad.
    #
    # Scanner failure context:
    #
    # - Chain: Monad (chain id 143).
    # - Failed scanner block: 87,952,850.
    # - Contracts advertise themselves as ERC-4626-like vaults:
    #   name() returns "Rocket Markets Survivor Vault", symbol() returns "RKTSV".
    # - asset() returns Monad USDC 0x754704Bc059F8C67012fEd69BC8A327a5aafb603.
    # - totalSupply() and metadata calls work, so the contracts pass enough
    #   probes to enter the scanner.
    # - Manual historical replay using JSON_RPC_MONAD reproduced that
    #   totalAssets() (0x01e1d114) and convertToAssets(uint256) (0x07a2d13a)
    #   revert with empty data at block 87,952,850.
    # - The same calls still reverted at the current head when checked, so this
    #   is not just a transient eRPC or historical-state issue.
    #
    # The historical reader batches these calls through Multicall3. On Goldsky
    # Monad RPC the reverts surface as retryable -32003 "out of gas" failures,
    # causing the whole batch to be retried and eventually stall. Because the
    # core valuation calls are broken, these vaults are not useful for the
    # export pipeline and should be both hidden from end-user reports and
    # skipped by the Multicall reader.
    "0xdafeeae1fceec53d30a3534041121a7c1d3b7f9a": VaultTechnicalRisk.blacklisted,
    "0xf51ddfc0ecdf061f57ce4e2dd4aff2899ae0957c": VaultTechnicalRisk.blacklisted,
    "0x982cac08b77511b67c296a758668f4a4fe012746": VaultTechnicalRisk.blacklisted,
    # Additional Rocket Markets Survivor Vaults discovered in a failing Monad
    # historical scanner batch on 2026-07-28. At block 91,095,183 and again
    # at the current head, totalAssets() and convertToAssets(uint256) revert
    # with empty data, while asset(), totalSupply() and maxDeposit() succeed.
    # Each vault's core four-call Multicall3 probe consumes about 8.15M gas;
    # adding normal adjacent calls exhausts the provider limit and aborts the
    # whole historical price batch with -32003 "out of gas". They are not
    # usable generic ERC-4626 valuation sources.
    "0x1462519131836e6eff76ccf7720c323604f380c7": VaultTechnicalRisk.blacklisted,
    "0x2b1264bde2dccfa82a42e4c141094f9dede63537": VaultTechnicalRisk.blacklisted,
    "0x1681f371c88b0655d32e61e83d398c75dcdfcd13": VaultTechnicalRisk.blacklisted,
}


VAULT_SPECIFIC_RISK.update(dict.fromkeys(REVIEWED_DISABLED_GMX_VAULTS, VaultTechnicalRisk.blacklisted))


def get_vault_risk(
    protocol_name: str,
    vault_address: HexAddress | str | None = None,
    default: VaultTechnicalRisk | None = None,
) -> VaultTechnicalRisk | None:
    """Resolve technical risk, including explicit unassessed overrides.

    Incident flags take precedence over an address-specific assessment. An
    address mapped to ``None`` remains unassessed instead of inheriting the
    protocol's default rating.

    :param protocol_name: Protocol label used by the maintained risk matrix.
    :param vault_address: Optional address for incident and product overrides.
    :param default: Result for a protocol without a maintained assessment.
    :return: Technical risk level, or ``None`` when unassessed.
    """

    if vault_address:
        normalised_address = vault_address.lower()
        # Check for xUSD incidents and other address-specific manual flags.
        flags = get_vault_special_flags(normalised_address, protocol_name)
        if flags & BAD_FLAGS:
            return VaultTechnicalRisk.blacklisted

        if normalised_address in VAULT_SPECIFIC_RISK:
            return VAULT_SPECIFIC_RISK[normalised_address]

    return VAULT_PROTOCOL_RISK_MATRIX.get(protocol_name, default)


# Addresses: ['0x249CAccaE4b8A4BC9E0F8e468d7Cc9EbFc7e0811', '0x249CAccaE4b8A4BC9E0F8e468d7Cc9EbFc7e0811', '0x249CAccaE4b8A4BC9E0F8e468d7Cc9EbFc7e0811']... total 3
# Multicall3 is 0xcA11bde05977b3631167028862bE2a173976CA11

_BROKEN_VAULT_CONTRACTS = {
    "0x7994157F0c9E6199B15e480FdAcf702aC4F6d8bB",
    "0xc3C12A9E63E466a3ba99E07f3EF1F38b8B81AE1B",
    "0x89567EA00650df98604cd09cDfaC630Cf492e4aB",
    "0xA2851Ec1cF891D138087baC4c06e53499E76B7cB",
    "0x4B6Ddb08E3cA085dD52266e7FD8Ec91010f6F8B5",
    "0xE1746AA4c9489AcABaB5E5fcfe154A8CD8F40edf",
    "0xeC65d776A9624e1186FabE988280b2f8E13bBf80",
    "0x390066ab82d71c644fADD977c7E0d3A839B80250",
    "0x916a3F321834386DD02dAFd1AbC1AA610Bc2507C",
    "0x061Dcb33bba38B2337eb450b89683F0522B1535f",
    "0xd1C54A7896e52D3337A0Acaa41dEA4c66504Eb18",
    "0x2a7C424a06E1483ceb8F895afACf9561F0786a77",
    "0xDB212BB6dD0c9CBC9Fc0c5FFE88Be35b81CBeB92",
    "0x33e6ea47f3Dcf45A36FE3e9be1cb9e155D946202",
    "0xf36Fb419A6Bd6eBfe8A16797519deA43e164Ca70",
    "0x37743836B6011D0655cF6608044C705571417371",
    "0x6df33A763e416889724E8913717710CC7c31d8c7",
    "0xE18898c76a39ba4Cd46a544b87ebe1166fbe7052",
    "0xAA29BC726a2E2807aA1d4d79CA610f3e52295d8C",
    "0xc6493bC0b9ebDfE45aEcDA36c4783E1C892c8d99",
    "0xf921798598877baF6808B944413d9A4d6EE15087",
    "0xc5138D4Bd0eC5C51b6B6bDFCB8528aD9c333af97",
    "0x41A5B8Aa081dCD69AcE566061D5B6AdCb92CaE1c",
    "0x71829ed960594f5e764B9854c89A308c70500432",
    "0x9419FBEcFA0a9E38A96bE2d818DAA13dcA72396E",
    "0xbB2Ee36248da67c87777f43Aa19e6158bb319fC7",
    "0xc6b330dF38D6eF288C953F1F2835723531073CE2",
    "0x6Ea91B94BcA202851CCBB73ff4a16a9F879EF414",
    "0xcb804B9ceB413C3940134B1e2a022402F3b35d50",
    "0x58383879cEc79368EA71EA96dbbF9625F031F08e",
    "0x145c56886E2D51f25845624342b461F1b02E8423",
    "0x2CcC36852446aD785385D9e4446D4BbEb1cb1BF8",
    "0x872dEF0be6A91B212e67BbD56D37B6Cc9513B7B7",
    "0xB591D637cFd989A21e31873dbE64AFa4BF18f169",
    "0x8529019503c5BD707d8Eb98C5C87bF5237F89135",
    "0x9a2d163aB40F88C625Fd475e807Bbc3556566f80",  # Age old mainnet contract
    "0x249CAccaE4b8A4BC9E0F8e468d7Cc9EbFc7e0811",  # Age old mainnet contract
    "0x055ac8b974F075B86fB963e940407168E677585A",  # Age old mainnet contract
    "0x5AF90c9F0f51e918B19A0bE1A0DcD8238bf414A1",  # Age old mainnet contract
    "0xF7709f447AeBC89b31F42BdDb7C4A6caAED6f566",  # Age old mainnet contract
    "0x1DBFCE32a70787002D48B775e774C17B5673Aa4A",  # Age old mainnet contract
    "0xBa74368AA52AD58d08309f1F549aA63bAB0C7e2A",  # Age old mainnet contract
    "0x8AF4dfc5c55eF2D3BCE511E4C14d631253533540",  # Age old mainnet contract
    "0xEA5E5B5af68C4D03482A79573222400b905b37F9",  # Age old mainnet contract
    "0xe6A4ECFF9f9179b7bbB910c8A3d0Bfd5de55d3AD",  # Age old mainnet contract
    "0xc5a9938F265690e3c904fC37c27d1B6D0Aab8612",  # Age old mainnet contract
    "0x8763e4686ba2fdCd0b71CeE0411100585C875278",  # Age old mainnet contract
    "0x6BA59f481C50027d65F7714Ff51741aa3629a559",  # Age old mainnet contract
    "0x7A164dB771CF55Cc45b0CC9AbF5dbFB8c28860d7",  # Age old mainnet contract
    "0x2A0077eD1dF4BE3963b60191011c76DFE0dD4D9b",  # Age old mainnet contract
    "0x46CF29Dc3472F2EADC17f01152adEa1f068eF20f",  # Age old mainnet contract
    "0x21f01A22c417864b20fc9CCbB9b709ad38a9ea8d",  # Age old mainnet contract
    "0xacF999bFA9347e8EbE6816eD30bf44b127233177",  # Age old mainnet contract
    "0x0138C6f526546A0DF647e36D42abcEFb868f412a",  # Age old mainnet contract
    "0x88D371D1FD137c272cEA1E871f801456BF8918dF",  # Age old mainnet contract
    "0xF1d402fCbEb2d0C8946F13196D72dB7258B0B296",  # Age old mainnet contract
    "0x4aEa7cf559F67ceDCAD07E12aE6bc00F07E8cf65",  # Age old mainnet contract
    "0x6323A8711180820b834c0295808c188E7F8cD9e7",  # Age old mainnet contract
    "0xCCDaBEaa4C1C54EfAb58484c791428B22083b432",  # Age old mainnet contract
    "0x811C80a9A4782274F036f06834F9bcA2870FfA67",  # Age old mainnet contract
    "0x7b183E4De8912f04d9dC94E1F109578d62D4a9f9",  # Age old mainnet contract
    "0x5B63655e93E1d805F770Aa0f98a99d20c091A9fC",  # Age old mainnet contract
    "0x64EFb9BE474C2d69eCAc0A051f2df664e453A0dD",  # Age old mainnet contract]
    "0x3DA70c70B9574FF185b31d70878a8E3094603c4c",  # Age old mainnet contract
    "0x27e152aD9BdA44658822CB4581972A438b4746C8",  # Age old mainnet contract
    "0xbF29685856FAE1e228878DFB35B280C0adCC3B05",  # Age old mainnet contract
    "0x802C31C7c0A89D3d289Ca91cD57892d8338BC9cE",  # Age old mainnet contract
    "0x3D75bA301AeB7b707796b3948c1ef20d673a3181",  # Age old mainnet contract
    "0x5c9674C1c5dB468C9f8f89aF67AE58be1746DE05",  # Age old mainnet contract
    "0x89d89BA9a7071c1882d317E3dEB345201DDae299",  # Age old mainnet contract
    "0x3Cb822f51283fE165caBD5b9808BF2D8CBb29b9c",  # Age old mainnet contract
    "0xfec888D0F6C70e03814a0479EF3Ad40c7ee25cbb",  # Age old mainnet contract
    "0xcb866b3e8bF16c792Ec451A7e7090a78F3A09dad",  # Age old mainnet contract
    "0xbA24bfBaF250DC602318b53d2A8C9723aCdd79A4",  # Age old mainnet contract
    "0x964fA8E14FE5e2d48D9ea3dd851f5a8d6102Bd7b",  # Age old mainnet contract
    "0x00c315AC9Ff89bb6aFa7524CD159f0a9766e8c89",  # Age old mainnet contract
    "0x263e7D0802D425dDdC71BDc6192c91Ee5B958BD7",  # Age old mainnet contract
    "0xBca13CbEBFF557143E8Ad089192380E9C9A58c70",  # Age old mainnet contract
    "0x122707749C644DF7526F20f6611b0873F3092E5E",  # Age old mainnet contract
    "0xA52C9316CFA34CcdD745Ec1f36C722f54554862d",  # Age old mainnet contract
    "0xF0A33207A6e363faa58Aed86Abb7b4d2E51591c0",  # Age old mainnet contract
    "0x20Ac542EA6B358066f2308c9805531bE62747e90",  # Age old mainnet contract
    "0x9d1730E92Fcc694Da6270A7a2E9710Ca5Df5927e",  # Age old mainnet contract
    "0x296B13CdF513436CA34889f79D516018884374c1",  # Age old mainnet contract
    "0xFB2fd5080D9919DdaD3005bbB06CEBF68287a86D",  # Age old mainnet contract
    "0x8d12A197cB00D4747a1fe03395095ce2A5CC6819",  # Age old mainnet contract
    "0x63091244180Ae240C87D1F528f5F269134cB07B3",  # Age old mainnet contract
    "0x7e3B5c1Af059c29bA14E07C1179C219230FBb736",  # Age old mainnet contract
    "0xfbf8ECb34aCbC2C4D2d4Cdc645c9a76EFcbE2cFf",  # Age old mainnet contract
    "0x8b908b11c510f4564aed24d766191723BF1967e6",  # Age old mainnet contract
    "0x25066B77Ae6174D372a9fE2B1d7886A2Be150E9b",  # Age old mainnet contract
    "0xD307C5686441Fe6677e9251d1C1C469e0785E331",  # Age old mainnet contract
    "0x36d302F0847a1245dF13218d923151D8d2365107",  # Age old mainnet contract
    "0x7a8C0a8ea623456320E508cb2816D5097A126c01",  # Age old mainnet contract
    "0x0Ad3082f61a3d035605eD429449F7E95f781aFD0",  # Age old mainnet contract
    "0x484f56BeD6ee69C5669357113EfbaAf3BBbE2519",  # Age old mainnet contract
    "0x20E31812E67CE92ffe28cbcDa9d5f98ee007d151",  # Age old mainnet contract
    "0x1cE7AE555139c5EF5A57CC8d814a867ee6Ee33D8",  # Age old mainnet contract
    "0x4D55F76Ce2dBBAE7B48661bef9bD144Ce0C9091b",  # Age old mainnet contract
    "0x2136bbBa2eDcA21AFDddee838fFf19eA70D10F03",  # Age old mainnet contract
    "0x76f586589fc4a15713DB986d97Eb6fDC6ff078F2",  # Age old mainnet contract
    # EtherDelta exchange deployment from early Ethereum mainnet, code present
    # from block 2,500,744. This is a token order-book contract, not an
    # ERC-4626-like vault. A vault-scanner-looped batch at block 25,559,512
    # failed with only this address in the reduced address set, and manual
    # selector replay showed the vault probe calls reverting with
    # "invalid jump destination", so keep it out of historical Multicall3
    # scanner probes.
    "0x373C55C277b866A69dC047cAd488154AB9759466",
    # Unverified old Ethereum mainnet contract, code present from block
    # 2,960,073. The reduced scanner batch at block 25,559,512 contained only
    # this address and failed with -32003 "out of gas: gas required exceeds:
    # 600000000"; direct replay of all decoded probe selectors reverted with
    # "invalid jump destination". It is not a productive vault candidate and
    # should be skipped before it poisons future Multicall3 batches.
    "0x2A575f3B0CE5ad9002c6FF7A24d275761F44AF2d",
    "0x728974844947E09B77f01BA1eF115230DdC8A9A0",  # DecentrEx, EtherDelta-style DEX from 2017 (block 4,544,275) - probe selectors consume >600M gas and poison the multicall batch
    # Old Ethereum mainnet contract, code present from block 4,593,226. A
    # single-address vault-scanner-looped Multicall3 batch at block 25,559,512
    # failed with -32003 "out of gas: gas required exceeds: 1000000000", and
    # the paired batch failed as soon as this address was present. Manual
    # selector replay for the decoded vault probes reverted with
    # "invalid jump destination", matching the legacy bad-contract failure
    # mode already quarantined by this blacklist.
    "0x59044D260EBdB51BBa52855E27dD73c18C780D17",
    "0xffAa9F9AA5E4361f552bADA90DCAcDd08E5B41eb",  # Unverified old mainnet contract from 2017 (block 4,654,191) - probe selectors poison Multicall3 batches with out-of-gas (-32003)
    "0x7d4D20D71c331dF3d5675112CA5A873b3243D3f2",  # ReciveAndSend, 2017 mainnet contract (block 4,706,802) - burns all forwarded gas before reverting, so batched probe calls exhaust the multicall gas limit
    "0x9462EEb9124C99731Cc7617348b3937A8f00B11F",  # Radex, EtherDelta-style DEX from 2017 (block 4,710,488) - dead non-vault contract repeatedly probed in the same failing multicall batches
    "0x6a6E4ad4a5ca14B940Cd6949b1A90f947AE21c19",  # Broken Gains vault on Berachain - its open PnL feed contract (0x5705554B) causes multicall failures
    "0x5705554BAa86Da01fF4A82d29a1598c5B3A8B476",  # Open PnL feed helper contract for broken Gains vault on Berachain
    "0x8fF6aDBC653405245B6b686E31b14A7da7000281",  # BNB broken contract
    "0x6949bcab16c0B389095C5b744f6FBF9741A1b3b6",  # Test vault on Monad
    # HyperEVM (chain id 999) vaults that read HyperCore.
    #
    # These are a different animal from the dead 2017 mainnet contracts around
    # them. They are live, they answer at the head, and only their *history* is
    # unobtainable, because a HyperCore read precompile serves the node's live
    # view. They are listed here so their calls never enter a historical
    # Multicall3 batch, where goldsky and dRPC reject the whole batch with
    # -32003 "out of gas" for any cap we send. The failure mechanism, the
    # measurements and the diagnosis checklist are written out in full above
    # the same addresses in VAULT_SPECIFIC_RISK, and in
    # docs/README-hyperevm-hypercore-read-gas.md / PR #1536.
    #
    # Do not add a HyperEVM address here just because a provider refused a
    # batch or because an imposed CALL_GAS cap was exceeded. LONGV4
    # 0x2eEe42A0704DD4C0fF8141f85E24De9085A76093 and Altcopy Flagship
    # 0xcDB9671E671562B60481e4929eF80A5360af718b were listed here for
    # BasicOutOfGas(2000000), which was our own 2M diagnostic cap rather than a
    # provider limit; both read to head-500k without it and were unlisted on
    # 2026-08-28 (PR #1536).
    "0xF8F7c57FB94CC1F7f2C77Dc29b5216C4D3C3125d",  # Altcopy Index - totalAssets() staticcalls the HyperCore spot balance precompile 0x...0801 and the user vault equity precompile 0x...0802 eight times (debug_traceCall); 8,168 USDC at head, no readable history on any provider
    # Hyperdrive HLP and Gamma Symphony Vault. Both proxies run the verified
    # implementation 0xa05959fbd41e30396446c36d099e5f3b20fb6ad6
    # (TokenizedVaultUpgradeable, a CoreReaderLib consumer). Their
    # totalAssets(), convertToAssets() and maxDeposit() staticcall the L1 block
    # number precompile 0x...0809 and revert with 0x18c34104 =
    # CoreReaderLib.ReadFailure(0x...0809) outside the node's HyperCore view,
    # for example at block 41,858,003 and at head-20,000 on all three
    # providers, while totalSupply() keeps working. They hold 9,024 USDC and 36
    # USDC at the head, so this is missing history, not a broken vault
    # (PR #1536).
    "0x6ED613E86e8D0b6617e445f17323AC0162FF6ce6",
    "0x2b37f3566933E4DBe59c6b86BedbC91c1E04D774",
    # HyperEVM HyperCore-read vaults whose historical totalAssets() calls fail
    # on every configured provider and whose repeated probe batches cause
    # Goldsky/dRPC Multicall3 out-of-gas failures. See the address-specific
    # rejection evidence in VAULT_SPECIFIC_RISK above.
    "0xA4ab2Aa522234a2EA2713eBadE0fec069e4F3A95",  # Raga Hype Stable Strategy (rHYPE), AccountMarginSummary precompile 0x...080f
    "0xdA482B56C85Da2Ec8e59d65eC4b1F9a6B414061E",  # RatesETF (RATES), Withdrawable precompile 0x...0803
    "0x77f1652D969DD56a75a2cb1a7C60FB7C314d71a3",  # Raga Hype Stable Strategy (rHYPE), SpotBalance precompile 0x...0801
    # Rocket Markets Survivor Vault (RKTSV) on Monad. See the detailed
    # VAULT_SPECIFIC_RISK comment above. totalAssets() and convertToAssets()
    # revert at block 87,952,850 and at current head, and the Monad RPC reports
    # the historical Multicall3 batch as -32003 "out of gas".
    "0xDaFEEAE1FCEec53D30a3534041121a7C1D3B7f9A",
    # Same RKTSV/Monad failure mode as above: ERC-4626 metadata works, but
    # totalAssets() and convertToAssets() are broken, so historical Multicall3
    # scans should skip this address instead of repeatedly retrying it.
    "0xf51DDFC0eCDF061F57Ce4e2dD4aff2899AE0957c",
    # Same RKTSV/Monad failure mode as above. This address appeared in the
    # reduced failing batch of four addresses and was manually replayed with
    # JSON_RPC_MONAD at block 87,952,850.
    "0x982cAC08B77511b67C296a758668f4A4fE012746",
    # Additional RKTSV/Monad contracts. Their totalAssets() and
    # convertToAssets() calls revert at block 91,095,183 and current head;
    # their four-call valuation probe needs about 8.15M gas in Multicall3 and
    # poisons adjacent scanner calls with -32003 "out of gas".
    "0x1462519131836e6eff76ccf7720c323604f380c7",
    "0x2b1264bde2dccfa82a42e4c141094f9dede63537",
    "0x1681f371c88b0655d32e61e83d398c75dcdfcd13",
    "0x5a8aFb250525aB8Fa85EF9a5f260Eb11B77a409a",  # Age old mainnet contract from 2017 (block 4,655,173) - burns all forwarded gas before reverting, poisoning the multicall probe batch with out-of-gas (-32003)
    "0x162428775A4C6c513FF8722B91D1aF45a9Caff41",  # Unverified old mainnet EtherDelta-style DEX from 2018 (block 4,934,650) - deposit/trade/withdraw methods, not a vault
    # HYPE Funding Yield (HFY), HyperEVM USD0 vault. Same HyperCore mechanism as
    # the cluster above: totalAssets() staticcalls the spot balance precompile
    # 0x...0801 (debug_traceCall, 2026-08-28) and the unverified runtime
    # bytecode carries the strings "SpotBalance precompile call failed",
    # "MarkPx precompile call failed", "Position precompile call failed" and
    # "Withdrawable precompile call failed"; goldsky answers
    # "execution reverted: SpotBalance precompile ...". It holds 10 USD0 at the
    # head and estimates at 126,909 gas there, but historical reads revert on
    # every provider, so only head valuations exist (PR #1536).
    "0xd3F41DAC84594332E4fF3C7fd2242DeAF7857e79",
    # Securitize AsyncFundVault for the tokenised ARK Venture Fund on Ethereum.
    # It is the ERC-7540-style subscription contract, not a separate fund: it
    # emits ERC-4626 Deposit events, but has no NAV provider, so convertToAssets()
    # returns 0 and totalAssets() is only its USDC redemption reserve. The ARKVX
    # DSToken 0xdf1c8e71cbdf48af50b36f96ad2eb6f5094ba72a is the tracked instrument.
    "0xeF312D033Ed52E2796ba604FEF12B4a56053B292",
}

#: Cause excessive gas fees, RPC havoc.
#:
#: Old Ethereum mainnet contracts when revert was not properly existing.
#: Harmless but cause extra RPC load.
#: These fail when we probe contract calls to identify them.
#:
#: Membership hides an address from discovery, reports and the historical price
#: reader alike, so it is not a "skip the history" switch. The HyperEVM entries
#: are listed under protest for exactly that reason: those vaults are alive at
#: the head and only their HyperCore-backed history is unreadable. See the
#: mechanism block above the same addresses in :py:data:`VAULT_SPECIFIC_RISK`,
#: ``docs/README-hyperevm-hypercore-read-gas.md`` and PR #1536 before adding a
#: chain 999 address here.
BROKEN_VAULT_CONTRACTS = {addr.lower() for addr in _BROKEN_VAULT_CONTRACTS} | REVIEWED_DISABLED_GMX_VAULTS
