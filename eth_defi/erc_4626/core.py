"""ERC-4626 core functions.

- Access ERC-4626 ABI
- Feature flags vaults can have

"""

import dataclasses
import datetime
import enum

from eth_typing import HexAddress
from web3 import Web3
from web3.contract import Contract

from eth_defi.abi import get_contract, get_deployed_contract
from eth_defi.erc_4626.vault_protocol.lagoon.constants import is_kamui_lagoon_vault
from eth_defi.erc_4626.vault_protocol.pear.constants import PEAR_FIRST_DEPOSIT_BLOCKS
from eth_defi.event_reader.multicall_batcher import HYPEREVM_CHAIN_ID
from eth_defi.vault.base import VaultSpec

#: Minimum deposit events for a vault to be included in the price scanner.
#:
#: Low-activity vaults are skipped unless protocol-specific exemptions apply.
MIN_PRICE_SCAN_DEPOSIT_COUNT = 5

#: Minimum configuration events for a T3tris migration-pool vault to bypass
#: :py:data:`MIN_PRICE_SCAN_DEPOSIT_COUNT`.
MIN_PRICE_SCAN_CONFIGURATION_EVENT_COUNT = 1

#: Chains with verified Rysk Premium LiquidityPool deployments.
RYSK_PREMIUM_CHAIN_IDS = {1, 999}


class ERC4626Feature(enum.Enum):
    """Additional extensionsERc-4626 vault may have.

    Helps to classify for which protocol the vault belongs and then extract useful
    data out of it, like proprietary fee calls.

    - Flag ERC-4626 matches in the scan with features detected from the smart contract probes
    - Use name/known calls to flag the protocol for which the vault belongs

    Feature values are persisted in :class:`eth_defi.vault.vaultdb.VaultDatabase`
    pickles. Removing or renaming a value breaks existing vault databases at
    unpickling time. Any such migration must add a value-level compatibility
    case in :meth:`_missing_` that maps the retired value to its canonical
    replacement; see `PR #1318 <https://github.com/tradingstrategy-ai/web3-ethereum-defi/pull/1318>`__.
    """

    #: Failed when probing with multicall, Deposit() event likely for other protocol
    broken = "broken"

    #: Asynchronous vault extension (ERC-7540)
    #: https://eips.ethereum.org/EIPS/eip-7540
    erc_7540_like = "erc_7540_like"

    #: Multi-asset vault extension (ERC-7575)
    #: https://eips.ethereum.org/EIPS/eip-7575
    erc_7575_like = "erc_7575_like"

    #: Lagoon protocol
    #:
    #: https://app.lagoon.finance/
    lagoon_like = "lagoon_like"

    #: T3tris protocol
    #:
    #: https://app.t3tris.finance/
    t3tris_like = "t3tris_like"

    #: Kinexys tokenised fund contract using the ODA-FACT surface.
    #:
    #: Routing marker for non-ERC-4626 ODA-FACT instruments that are read
    #: through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    oda_fact_like = "oda_fact_like"

    #: Midas tokenised investment products.
    #:
    #: Routing marker for non-ERC-4626 mToken instruments that are read
    #: through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    midas_like = "midas_like"

    #: Asseto tokenised fund products.
    #:
    #: Routing marker for non-ERC-4626 Asseto products that are read through
    #: a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    asseto_like = "asseto_like"

    #: Asseto IP Vault on Soneium; separate onchain reader, still under verification.
    asseto_royalty_like = "asseto_royalty_like"

    #: Rysk Premium epoch-settled DeFi option-writing pool share, not a fund.
    #:
    #: https://docs.rysk.finance/rysk-premium/rysk-premium-explainer
    #: Routing marker for non-ERC-4626 Rysk Premium LP shares discovered and
    #: priced from protocol-specific onchain events.
    rysk_premium_like = "rysk_premium_like"

    #: Antarctic perpetual exchange LP settlement prices.
    #: https://www.antarctic.exchange/lp/amlp
    antarctic_like = "antarctic_like"

    #: Wildcat Finance version 2 lending market.
    #:
    #: Not ERC-4626. A single-borrower credit market whose rebasing market
    #: token is the lender's share, discovered from the ``WildcatArchController``
    #: registry. https://app.wildcat.finance/lender
    wildcat_like = "wildcat_like"

    #: Infinit managed trading vaults: https://www.infinit.tech/.
    infinit_like = "infinit_like"

    #: Franklin Templeton Benji tokenised fund share.
    #:
    #: https://digitalassets.franklintempleton.com/benji/
    #: Routing marker for non-ERC-4626 permissioned Benji instruments read
    #: through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    franklin_like = "franklin_like"

    #: Securitize Digital Securities Protocol token.
    #:
    #: Routing marker for non-ERC-4626 ``DSToken`` instruments that are read
    #: through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    securitize_like = "securitize_like"

    #: Ondo permissioned tokenised fund products.
    #:
    #: Routing marker for non-ERC-4626 issuer share tokens read through a
    #: :py:class:`eth_defi.vault.base.VaultBase` adapter.
    ondo_like = "ondo_like"

    #: Circle USYC tokenised money market fund.
    #:
    #: Routing marker for the non-ERC-4626, permissioned USYC ERC-20 token
    #: read through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    usyc_like = "usyc_like"
    #: Centrifuge permissioned ``Tranche`` share token.
    #:
    #: This marks a direct share token, not Centrifuge's separate ERC-7540
    #: LiquidityPool vault contract.
    centrifuge_tranche_like = "centrifuge_tranche_like"
    #: WisdomTree permissioned tokenised-fund products.
    #:
    #: Routing marker for non-ERC-4626 compliance ERC-20 fund shares read
    #: through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    wisdomtree_like = "wisdomtree_like"
    #: Superstate tokenised fund products.
    #:
    #: Routing marker for non-ERC-4626 allowlisted fund tokens that are read
    #: through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    superstate_like = "superstate_like"
    #: Libeara CMTAT tokenised fund shares.
    libeara_like = "libeara_like"

    #: Spiko permissioned tokenised fund shares.
    spiko_like = "spiko_like"

    #: Sygnum permissioned FILQ share tokens.
    sygnum_like = "sygnum_like"

    #: Fidelity Digital Interest Token permissioned fund shares.
    fdit_like = "fdit_like"

    #: KAIO permissioned CASHx fund shares.
    kaio_like = "kaio_like"

    #: OpenEden permissioned TBILL fund shares.
    openeden_like = "openeden_like"

    #: GMX V2 GM market-token liquidity-provider share.
    #:
    #: https://docs.gmx.io/docs/providing-liquidity/
    gmx_gm = "gmx_gm"

    #: GMX V2 GLV multi-market liquidity-provider share.
    #:
    #: https://docs.gmx.io/docs/providing-liquidity/
    gmx_glv = "gmx_glv"

    #: YieldBasis unstaked yb-LP leveraged liquidity-provider share.
    #:
    #: YieldBasis LTs are ERC-20 shares whose fundamental value is read from
    #: ``pricePerShare()`` and a Curve Cryptoswap asset/crvUSD oracle.
    #: https://docs.yieldbasis.com/user/overview/how-yieldbasis-works
    yield_basis_lt = "yield_basis_lt"

    #: Vault-like share that represents liquidity in an automated market maker pool.
    #:
    #: GMX GM and GLV tokens are market-making claims on pools that hold the
    #: assets used to settle swaps and perpetual-trading PnL.
    #: https://docs.gmx.io/docs/providing-liquidity/
    amm_pool_like = "amm_pool_like"

    #: Vault-like product without a standard contract share-price method.
    #:
    #: GMX GM and GLV holders earn or lose value through their pro-rata claim
    #: on the market pool: trader PnL changes the pool value, while a share of
    #: trading, liquidation, borrowing and swap fees accrues to liquidity
    #: providers. The scanner therefore derives a USD NAV-per-token equivalent
    #: from GMX pool-value and token-supply events.
    share_price_equivalence = "share_price_equivalence"

    #: Flying Tulip's externally rewarded sftUSD vault.
    #:
    #: sftUSD deliberately keeps its ERC-4626 conversion at one ftUSD per
    #: share.  Its FT reward distributions are represented separately through
    #: a :attr:`share_price_equivalence` historical series.
    flying_tulip_like = "flying_tulip_like"

    #: Flying Tulip ssftUSD with ftUSD rewards compounded into its share price.
    flying_tulip_stable_like = "flying_tulip_stable_like"

    #: Theo multi-asset iToken tokenised funds.
    theo_itoken_like = "theo_itoken_like"

    #: wstGBP tokenised asset contracts.
    #:
    #: Routing marker for the non-ERC-4626 wstGBP instrument that is read
    #: through a :py:class:`eth_defi.vault.base.VaultBase` adapter.
    wstgbp_like = "wstgbp_like"

    @classmethod
    def _missing_(cls, value: object) -> "ERC4626Feature | None":
        """Map retired feature values retained in persisted vault databases.

        Vault discovery state is pickled, and enum unpickling resolves members
        by their value. ``maseer_one_like`` was renamed to ``wstgbp_like`` and
        the old ambiguous ``enzyme_like`` value now means ``enzyme_onyx_like``;
        retain these value-level migrations so existing scan databases remain
        readable without reclassification or data loss.

        :param value:
            Serialised enum value.
        :return:
            Canonical enum member for a retired value, or ``None`` when the
            value is unknown.
        """

        if value == "maseer_one_like":
            return cls.wstgbp_like
        if value == "enzyme_like":
            return cls.enzyme_onyx_like
        return None

    #: Vault Street permissioned tokenised investment products.
    #:
    #: Routing marker for non-ERC-4626 products read through a
    #: :py:class:`eth_defi.vault.base.VaultBase` adapter.
    vault_street_like = "vault_street_like"

    #: Ipor protocol
    #:
    #: https://app.ipor.io/fusion
    ipor_like = "ipor_like"

    #: Moonwell protocol
    moonwell_like = "moonwell_like"

    #: MetaMorpho-compatible interface, used by Morpho Vault V1 and compatible implementations.
    #:
    #: The classifier sets this flag after a successful ``MORPHO()`` probe.
    #: In canonical MetaMorpho, that getter returns the underlying Morpho Blue
    #: lending contract. It identifies an interface family, not the vault's
    #: operator, investor permissions, available liquidity or whether Morpho maintains it.
    #:
    #: The factory normally selects
    #: :py:class:`~eth_defi.erc_4626.vault_protocol.morpho.vault_v1.MorphoV1Vault`,
    #: but checks implementation-specific flags such as
    #: :attr:`~eth_defi.erc_4626.core.ERC4626Feature.vault_morpho_like`
    #: first. Those additional flags coexist with this one, so callers must not
    #: treat it as a promise that every deployment has canonical deposit rules.
    #: A recognised third-party implementation may therefore receive generic
    #: protocol attribution despite retaining this compatibility feature.
    #: Morpho Vault V2 has a separate ``morpho_v2_like`` feature.
    #:
    #: Canonical Solidity source:
    #: https://github.com/morpho-org/metamorpho/blob/87ee5faf910d7224cee70120a94b0921c15ecab7/src/MetaMorpho.sol
    #:
    #: See :ref:`morpho-vault-classification` for detection checks, adapter
    #: selection, protocol naming and verified contract sources.
    morpho_like = "morpho_like"

    #: Unattributed VaultMorpho implementation with a vault-wide deposit cap.
    #:
    #: Set alongside ``morpho_like`` when ``MORPHO()`` succeeds and ``tvlCap()``
    #: returns one 32-byte word. The common getter exposes its Morpho Blue lending
    #: dependency; it does not establish that Morpho owns or maintains the vault.
    #:
    #: The verified ``deposit()`` checks ``totalAssets() + assets <= tvlCap``,
    #: although market-based ``maxDeposit()`` can remain positive after the cap
    #: is exhausted. The factory selects the separate
    #: :py:class:`~eth_defi.erc_4626.vault_protocol.vault_morpho.vault.VaultMorphoVault`
    #: adapter. Its :meth:`~eth_defi.erc_4626.vault_protocol.vault_morpho.vault.VaultMorphoVault.fetch_deposit_capacity`
    #: supplies the missing limit to deposit checks.
    #:
    #: The implementation's owning protocol and upstream GitHub repository are
    #: unidentified. Attribute it to generic ``ERC-4626`` instead of inheriting
    #: Morpho's website, fee mode, risk rating, API coverage or permission policy.
    #: The canonical MetaMorpho GitHub source linked on ``morpho_like`` is not
    #: the source of this capped implementation and must not be substituted for it.
    #:
    #: Verified implementation source:
    #: https://etherscan.io/address/0xf392a5b96d3248440bb4841b4f50f0862060c1a3#code
    #: See :ref:`vault-morpho-unattributed` for deployment/owner evidence,
    #: classification, cap units and the still unidentified GitHub source repository.
    vault_morpho_like = "vault_morpho_like"

    #: Morpho Vault V2
    #:
    #: Newer version with adapter-based architecture for multi-protocol yield allocation.
    #: Uses adaptersLength() function for identification.
    #: https://docs.morpho.org/learn/concepts/vault-v2/
    #: https://github.com/morpho-org/vault-v2
    morpho_v2_like = "morpho_v2_like"

    #: Harvest Finance like protocol
    harvest_finance = "harvest_finance"

    #: Panoptic
    #: https://panoptic.xyz/
    panoptic_like = "panoptic_like"

    #: Baklavaf
    #: BRT2
    baklava_space_like = "baklava_space_like"

    #: https://astrolab.fi/
    astrolab_like = "astrolab_like"

    #: KiloEx Hybrid Vault.
    #:
    #: https://www.kiloex.io/
    kiloex_like = "kiloex_like"

    #: Gains network and Ostium
    #: gToken vaults
    #: https://github.com/GainsNetwork
    gains_like = "gains_like"

    #: Nova Markets Conviction Pool, independently operated on Arbitrum.
    #: https://docs.nova.markets/#/contracts
    nova_markets_like = "nova_markets_like"

    #: ALmost like Gains, but Ostium LP
    ostium_like = "ostium_like"

    #: Domination Finance
    #:
    #: Gains/Ostium-family counterparty liquidity vault for dominance perpetual futures.
    #: https://domination.finance/
    domination_finance_like = "domination_finance_like"

    #: Veranta (formerly Avantis) unified USDC liquidity vault on Base.
    #: https://docs.veranta.xyz/liquidity-providers/veranta-lp-vault-avusdc
    veranta_like = "veranta_like"

    #: Gains tranche?
    #: https://basescan.org/address/0x2ac590a4a78298093e5bc7742685446af96d56e7#code
    gains_tranche_like = "gains_tranche_like"

    #: Return Finacne
    return_finance_like = "return_finance_like"

    #: Arcadia Finance
    #: https://defillama.com/protocol/arcadia-finance
    arcadia_finance_like = "arcadia_finance_like"

    #: SATS DAO
    #: https://github.com/satsDAO/Satoshi
    satoshi_stablecoin = "satoshi_stablecoin"

    #: Athena
    #: https://www.athenafinance.io/
    athena_like = "athena_like"

    #: Reserve
    #: https://reserve.org/
    reserve_like = "reserve_like"

    #: Fluid
    #: https://docs.fluid.instadapp.io/
    fluid_like = "fluid_like"

    #: MAAT strategies restrict deposits to token vaults registered by their provider.
    maat_like = "maat_like"

    #: Kiln OmniVaults.
    #:
    #: https://docs.kiln.fi/v1/kiln-products/omnivaults
    kiln_metavault_like = "kiln_metavault_like"

    #: Peopods
    #: https://beta.peapods.finance/
    peapods_like = "peapods_like"

    #: Yearn compounding vault.
    #: Written in Solidity.
    #: https://yearn.fi/
    #: https://etherscan.io/address/0x4cE9c93513DfF543Bc392870d57dF8C04e89Ba0a#readProxyContract
    #: Contracts have both proxy and non-proxy functions.
    yearn_compounder_like = "yearn_compounder_like"

    #: Yearn v3
    #: Written in vyper.
    #: https://yearn.fi/
    #: https://etherscan.io/address/0xa10c40f9e318b0ed67ecc3499d702d8db9437228#readProxyContract
    yearn_v3_like = "yearn_v3_like"

    #: Excluded from Yearn attribution in Trading Strategy's vault catalogue.
    #:
    #: This offchain provenance marker preserves the technical Yearn interface
    #: feature while excluding the vault from Yearn protocol attribution.
    #: The scanner adds it for explicit negative registry decisions. The export
    #: cleanup also adds it when a Yearn-labelled row lacks the registry's
    #: positive ``inclusion.isYearn`` decision. This is an offchain catalogue
    #: attribution policy, not an ownership, safety, or code-provenance claim.
    #: https://kong.yearn.fi/api/rest/list/vaults
    yearn_registry_excluded = "yearn_registry_excluded"

    #: Yearn silo strategy
    #: By
    #:
    #: https://github.com/johnnyonline/yearn-v3-silo-lender/blob/34b35bd1649f746020f972844cc27cd6f2916374/src/strategies/silo/SiloStrategy.sol#L35
    yearn_tokenised_strategy = "yearn_tokenised_strategy"

    #: Superform
    #: Metavault - cross-chain yield.
    #: https://www.superform.xyz/vault/BB5FPH0VNwM1AxdvVnhn8/
    #: Non-metavault?
    #: https://www.superform.xyz/vault/b6XXUtR2K4ktxzAuDhZUI/
    #: https://etherscan.io//address/0x862c57d48becB45583AEbA3f489696D22466Ca1b#readProxyContract
    #: https://basescan.org/address/0x84d7549557f0fb69efbd1229d8e2f350b483c09b#code
    superform_like = "superform_like"

    #: Term Finance
    #: https://mytermfinance.com/
    #: https://etherscan.io/address/0xa10c40f9e318b0ed67ecc3499d702d8db9437228#readProxyContract
    term_finance_like = "term_finance_like"

    #: Euler
    #:
    #: In vault names EVK stands for "Euler Vault Kit"
    #: https://github.com/euler-xyz/euler-vault-kit/blob/master/docs/whitepaper.md
    #:
    #: https://app.euler.finance/vault/0xC063C3b3625DF5F362F60f35B0bcd98e0fa650fb?network=base
    #: https://basescan.org/address/0x30a9a9654804f1e5b3291a86e83eded7cf281618#code
    euler_like = "euler_like"

    #: EulerEarn
    #:
    #: EulerEarn is a Metamorpho-based metavault that aggregates deposits into multiple ERC-4626 vaults.
    #: Built on top of Euler Vault Kit (EVK).
    #: https://github.com/euler-xyz/euler-earn
    #: https://docs.euler.finance/developers/euler-earn/
    #:
    #: Example vault: https://snowtrace.io/address/0xE1A62FDcC6666847d5EA752634E45e134B2F824B
    euler_earn_like = "euler_earn_like"

    #: Umami DAO
    #:
    #: gmUSDC vault - ERC-4626 custom in-house, no Github repo
    #: https://arbiscan.io/address/0x5f851f67d24419982ecd7b7765defd64fbb50a97#readContract
    #:
    #:
    #: deposit() custom signature
    umami_like = "umami_like"

    #: Plutus
    #:
    #: https://plutus.fi/Vaults
    #:
    plutus_like = "plutus_like"

    #: Bulla Network invoice-factoring vaults.
    #:
    #: https://www.bulla.network/
    bulla_like = "bulla_like"

    #: D2 Finance
    #:
    #:
    #: https://arbiscan.io/address/0x75288264fdfea8ce68e6d852696ab1ce2f3e5004#code
    #:
    d2_like = "d2_like"

    #: Untangled Finance
    #:
    #:
    #: https://arbiscan.io/address/0x4a3f7dd63077cde8d7eff3c958eb69a3dd7d31a9#readContract
    #:
    untangled_like = "untangled_like"

    #: Goat protocol
    #:
    #:
    #: https://github.com/goatfi/contracts/blob/main/src/infra/multistrategy/Multistrategy.sol
    goat_like = "goat_like"

    #: USD.ai
    #:
    #: https://usd.ai/
    usdai_like = "usdai_like"

    #: AUTO Finance
    #: Prev. Tokemak Autopilot
    #:
    #: https://app.auto.finance/
    #: https://github.com/Tokemak/v2-core-pub?tab=readme-ov-file
    autopool_like = "autopool_like"

    #: NashPoint
    #:
    #: https://nashpoint.gitbook.io/nashpoint
    nashpoint_like = "nashpoint_like"

    #: AlphaPrimer
    #:
    #: USDC lending optimiser on Arbitrum. The single vault is recognised by address.
    #: https://alphaprimer.com/
    alphaprimer_like = "alphaprimer_like"

    #: Barker
    #:
    #: Stablecoin-yield routing platform. The reviewed H1 vault on HyperEVM is
    #: recognised by address because its implementation is unverified.
    #: https://barker.money/
    barker_like = "barker_like"

    #: Llama Lend (powered by LLAMMA)
    #:
    #: Llama Lend is Curve Finance's lending protocol powered by the liquidation protection
    #: mechanism provided by LLAMMA (Lending Liquidating Automated Market Maker Algorithm).
    #: https://lend.curve.fi/
    llamma_like = "llamma_like"

    #: Summer Earn
    #:
    #: "FleerCommander" contract https://github.com/OasisDEX/summer-earn-protocol/blob/8a0eaa6e0ff420f4e574042855514590e0cc610e/packages/core-contracts/src/contracts/FleetCommander.sol
    summer_like = "summer_like"

    #: Silo Finance
    #:
    #: https://arbiscan.io/address/0xacb7432a4bb15402ce2afe0a7c9d5b738604f6f9#readContract
    silo_like = "silo_like"

    #: Savings GYD
    #:
    #: https://app.gyro.finance/sgyd/arbitrum/https://app.gyro.finance/sgyd/arbitrum/
    gyroscope = "gyroscope"

    #: TrueFi
    #:
    #: https://truefi.io/
    #: https://arbiscan.io/address/0x8626a4234721a605fc84bb49d55194869ae95d98#readContract
    truefi_like = "truefi_like"

    #: Covered Agent Protocol (CAP)
    #:
    #: https://cap.ag/
    #: Uses Yearn V3 vault infrastructure
    #: https://etherscan.io/address/0x3ed6aa32c930253fc990de58ff882b9186cd0072
    cap_like = "cap_like"

    #: Foxify
    #:
    #: https://www.foxify.trade/
    foxify_like = "foxify_like"

    #: Liquid Royalty
    #:
    #: https://www.liquidroyalty.com/vaults
    liquid_royalty_like = "liquid_royalty_like"

    #: Deprecated: renamed to liquid_royalty_like.
    #: Kept for backwards compatibility with pickled databases.
    liquidity_royalty_like = "liquidity_royalty_like"

    #: cSigma Finance
    #:
    #: https://csigma.finance
    csigma_like = "csigma_like"

    #: Spark
    #:
    #: https://spark.fi/
    spark_like = "spark_like"

    #: Frankencoin savings vault
    #:
    #: https://frankencoin.com/token/
    frankencoin_like = "frankencoin_like"

    #: Frankencoin Shares (FCS), the protocol-equity ERC-4626 wrapper.
    #:
    #: https://docs.frankencoin.com/pool-shares/fcs
    frankencoin_fcs_like = "frankencoin_fcs_like"

    #: Yearn Morpho Compounder strategy
    #:
    #: A Yearn V3 vault that uses MorphoCompounder strategies to invest
    #: in Morpho vaults and compound rewards.
    #: https://yearn.fi/
    #: https://etherscan.io/address/0x6D2981FF9b8d7edbb7604de7A65BAC8694ac849F
    yearn_morpho_compounder_like = "yearn_morpho_compounder_like"

    #: Teller Protocol
    #:
    #: Long-tail lending pools where lenders deposit assets to earn yield
    #: from borrower interest payments. Uses time-based loan expiration
    #: instead of price-based liquidations.
    #: https://www.teller.org/
    #: https://basescan.org/address/0x13cd7cf42ccbaca8cd97e7f09572b6ea0de1097b
    teller_like = "teller_like"

    #: Deltr
    #:
    #: StakeddUSD vault for dUSD staking.
    #: https://etherscan.io/address/0xa7a31e6a81300120b7c4488ec3126bc1ad11f320
    deltr_like = "deltr_like"

    #: Arcus pToken vaults on Robinhood Chain.
    #:
    #: Detected through the reviewed pToken ``bridgeVault()`` return value on
    #: Robinhood Chain only. The deployed implementation is not source-verified.
    #: https://arcus.xyz/
    arcus_like = "arcus_like"

    #: Upshift
    #:
    #: Institutional-grade DeFi yield strategies through non-custodial vaults.
    #: https://www.upshift.finance/
    upshift_like = "upshift_like"

    #: Upshift multi-asset vault.
    #:
    #: Uses a vault proxy for accounting calls and a separate ``lpTokenAddress()``
    #: ERC-20 token for share metadata and supply.
    #: https://etherscan.io/address/0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2#code
    upshift_multi_asset_like = "upshift_multi_asset_like"

    #: Shift Protocol custom ERC-20 share vaults.
    #:
    #: ShiftVault does not implement ERC-4626 accounting. Reviewed deployments
    #: are selected through Shift's public address registry and read through a
    #: tokenised-fund-style adapter.
    #: https://shiftprotocol.gitbook.io/shift/resources/addresses
    shift_like = "shift_like"

    #: Shift DeFi Vault V1, a custom batch-settled ERC-20 share vault.
    shift_defi_like = "shift_defi_like"

    #: Sky (formerly MakerDAO)
    #:
    #: stUSDS vault for USDS staking.
    #: https://sky.money/
    #: https://etherscan.io/address/0x99cd4ec3f88a45940936f469e4bb72a2a701eeb9
    sky_like = "sky_like"

    #: Maple Finance Syrup
    #:
    #: Institutional-grade DeFi lending protocol with Syrup yield products.
    #: https://maple.finance/
    maple_like = "maple_like"

    #: Maple Finance AQRU Pool
    #:
    #: AQRU Receivables Pool for IRS tax credit receivables on Maple Finance.
    #: Real-world receivables pool bridging DeFi with traditional assets.
    #: https://aqru.io/real-world-receivables/
    maple_aqru_like = "maple_aqru_like"

    #: Centrifuge
    #:
    #: Real-world asset (RWA) tokenisation and financing protocol.
    #: Each pool can have multiple tranches, and each tranche is a separate
    #: deployment of an ERC-7540 Vault and a Tranche Token.
    #: https://centrifuge.io/
    centrifuge_like = "centrifuge_like"

    #: Ethena
    #:
    #: Synthetic dollar protocol with sUSDe staking vault.
    #: https://ethena.fi/
    ethena_like = "ethena_like"

    #: Tori Finance native strUSD staking vault.
    #:
    #: https://docs.tori.finance/products/strusd
    tori_like = "tori_like"

    #: Decentralized USD (USDD)
    #:
    #: Decentralized stablecoin protocol with sUSDD savings vault.
    #: https://usdd.io/
    usdd_like = "usdd_like"

    #: Royco Protocol
    #:
    #: Incentivised Action Market (IAM) Protocol with WrappedVault infrastructure.
    #: https://royco.org/
    royco_like = "royco_like"

    #: Royco tranche vaults
    #:
    #: Senior/junior tranche vaults with Royco ``AssetClaims`` tuple accounting.
    #: https://royco.org/
    royco_tranche_like = "royco_tranche_like"

    #: ZeroLend
    #:
    #: Multi-chain DeFi lending protocol built on Layer 2 solutions, based on Aave V3.
    #: Uses Royco WrappedVault infrastructure for incentivised vaults.
    #: https://zerolend.xyz/
    zerolend_like = "zerolend_like"

    #: ETH Strategy
    #:
    #: DeFi treasury protocol offering leveraged ETH exposure without liquidation risk.
    #: https://www.ethstrat.xyz/
    eth_strategy_like = "eth_strategy_like"

    #: Yuzu Money
    #:
    #: DeFi protocol packaging high-yield strategies into an overcollateralised stablecoin.
    #: Deployed on Plasma chain with yzUSD, syzUSD, and yzPP products.
    #: https://yuzu.money/
    yuzu_money_like = "yuzu_money_like"

    #: Altura
    #:
    #: Multi-strategy yield protocol on HyperEVM (Hyperliquid) with NAV oracle pricing.
    #: https://altura.trade/
    altura_like = "altura_like"

    #: Spectra USDN Wrapper
    #:
    #: Spectra ERC4626 wrapper for WUSDN (SmarDex delta-neutral synthetic dollar).
    #: This is a wrapper contract, not a core Spectra yield tokenisation vault.
    #: https://www.spectra.finance/
    #: https://smardex.io/usdn
    spectra_usdn_wrapper_like = "spectra_usdn_wrapper_like"

    #: Gearbox Protocol
    #:
    #: Composable leverage protocol with ERC-4626 compatible lending pools (PoolV3).
    #: https://gearbox.finance/
    gearbox_like = "gearbox_like"

    #: Mainstreet Finance
    #:
    #: Synthetic USD stablecoin ecosystem with smsUSD staking vault on Sonic.
    #: https://mainstreet.finance/
    mainstreet_like = "mainstreet_like"

    #: YieldFi
    #:
    #: Web3 asset management platform with vyToken vaults.
    #: https://yield.fi/
    yieldfi_like = "yieldfi_like"

    #: Resolv
    #:
    #: Delta-neutral stablecoin protocol with wstUSR wrapped staking vault.
    #: https://resolv.xyz/
    resolv_like = "resolv_like"

    #: Curvance
    #:
    #: Next-generation DeFi lending protocol with capital-efficient money markets.
    #: https://www.curvance.com/
    curvance_like = "curvance_like"

    #: Spectra ERC4626 Wrapper
    #:
    #: Generic Spectra ERC4626 wrapper for rebasing tokens on various chains.
    #: These wrappers make rebasing tokens compatible with Spectra's PT/YT system.
    #: https://www.spectra.finance/
    spectra_erc4626_wrapper_like = "spectra_erc4626_wrapper_like"

    #: Singularity Finance
    #:
    #: AI-powered DeFi yield vaults using DynaVaults framework.
    #: https://singularityfinance.ai/
    singularity_like = "singularity_like"

    #: Brink
    #:
    #: Brink vaults on Mantle and other chains.
    #: Uses modified events (DepositFunds/WithdrawFunds) instead of standard ERC-4626 events.
    #: https://brink.trade/
    brink_like = "brink_like"

    #: Accountable Capital
    #:
    #: Blockchain-based financial verification technology with ERC-7540 async redemption vaults.
    #: Primarily deployed on Monad.
    #: https://www.accountable.capital/
    accountable_like = "accountable_like"

    #: YieldNest
    #:
    #: https://www.yieldnest.finance
    yieldnest_like = "yieldnest_like"

    #: Nest
    #:
    #: Tokenised real-world-asset vault infrastructure operated by Plume.
    #: https://www.nest.credit/
    nest_like = "nest_like"

    #: Secured Finance
    #:
    #: Fixed-rate lending protocol with ERC-4626 lender vaults.
    #: https://secured.finance/
    secured_finance_like = "secured_finance_like"

    #: Dolomite
    #:
    #: Next-generation DeFi lending and borrowing platform on Arbitrum.
    #: https://dolomite.io/
    dolomite_like = "dolomite_like"

    #: HypurrFi
    #:
    #: Lending market on HyperEVM (Hyperliquid) for leveraged yield strategies.
    #: https://www.hypurr.fi/
    hypurrfi_like = "hypurrfi_like"

    #: USDX Money
    #:
    #: Synthetic USD stablecoin protocol with sUSDX staking vault.
    #: https://usdx.money/
    usdx_money_like = "usdx_money_like"

    #: Nara
    #:
    #: PayFi-backed NaraUSD+ staking vault.
    #: https://www.nara.io/
    nara_like = "nara_like"

    #: Hyperlend
    #:
    #: Wrapped HLP vault for HyperLiquidity Provider on HyperEVM.
    #: https://app.hyperlend.finance/hlp
    hyperlend_like = "hyperlend_like"

    #: Sentiment
    #:
    #: Decentralised leverage lending protocol with SuperPool vault aggregators.
    #: https://www.sentiment.xyz/
    sentiment_like = "sentiment_like"

    #: infiniFi
    #:
    #: On-chain fractional reserve banking protocol with siUSD liquid staking.
    #: https://infinifi.xyz/
    infinifi_like = "infinifi_like"

    #: Renalta
    #:
    #: Unverified smart contract source code - treat with caution.
    #: https://renalta.com/
    renalta_like = "renalta_like"

    #: Avant Protocol
    #:
    #: Stablecoin protocol on Avalanche with savUSD staking vault.
    #: https://www.avantprotocol.com/
    avant_like = "avant_like"

    #: aarnâ
    #:
    #: Agentic Onchain Treasury (AOT) protocol using AI agents for DeFi management.
    #: https://www.aarna.ai/
    aarna_like = "aarna_like"

    #: Aera
    #:
    #: Onchain vault infrastructure for treasury management and multi-depositor
    #: yield strategies.
    #: https://www.aera.finance/
    aera_like = "aera_like"

    #: Yo Protocol
    #:
    #: DeFi protocol with ERC-4626 vault and asynchronous redemption mechanism.
    #: https://www.yo.xyz/
    yo_like = "yo_like"

    #: Frax
    #:
    #: Decentralised stablecoin and lending protocol with Fraxlend lending pairs.
    #: https://frax.com/
    frax_like = "frax_like"

    #: Frax stablecoin staking vault.
    #:
    #: Address-routed sFRAX and sfrxUSD vaults. This is separate from
    #: :py:attr:`frax_like`, which is retained for Fraxlend compatibility.
    #: https://frax.com/earn
    frax_staking_like = "frax_staking_like"

    #: Axis StakedUSDx rewards vault.
    #:
    #: Address-routed because the reviewed single-vault deployment uses a
    #: generic ERC-4626/ERC-7540 interface.
    #: https://docs.axis.to/susdx-the-rewards-vault/susdx
    axis_like = "axis_like"

    #: K3 epoch-staged vaults: https://github.com/K3-Capital/k3-vault-contracts
    k3_like = "k3_like"

    #: Hyperdrive (HyperEVM)
    #:
    #: Stablecoin money market and yield hub on Hyperliquid (HyperEVM).
    #: https://hyperdrive.fi/
    hyperdrive_hl_like = "hyperdrive_hl_like"

    #: BaseVol
    #:
    #: Onchain options protocol with AI-managed yield vaults on Base.
    #: https://basevol.com/
    basevol_like = "basevol_like"

    #: sBOLD
    #:
    #: Yield-bearing tokenised representation of deposits into Liquity V2 Stability Pools.
    #: https://www.k3.capital/
    sbold_like = "sbold_like"

    #: Hypercore native vault
    #:
    #: Native Hyperliquid perpetuals trading vault on Hypercore (non-EVM).
    #: Not an ERC-4626 vault but shares the same metrics interface.
    #: https://app.hyperliquid.xyz/vaults
    hypercore_native = "hypercore_native"

    #: GRVT native vault
    #:
    #: Native GRVT (Gravity Markets) perpetuals trading vault.
    #: Not an ERC-4626 vault but shares the same metrics interface.
    #: https://grvt.io/exchange/strategies
    grvt_native = "grvt_native"

    #: Lighter native pool
    #:
    #: Native Lighter perpetuals trading pool on their ZK-rollup.
    #: Not an ERC-4626 vault but shares the same metrics interface.
    #: https://lighter.xyz
    lighter_native = "lighter_native"

    #: Hibachi native vault
    #:
    #: Native Hibachi perpetuals trading vault (non-EVM, custom L2).
    #: Not an ERC-4626 vault but shares the same metrics interface.
    #: https://hibachi.xyz/vaults
    hibachi_native = "hibachi_native"

    #: Neutral Trade native Solana vault data from partner REST API.
    neutral_trade_native = "neutral_trade_native"

    #: Derive v3 native vault
    #:
    #: Managed exchange subaccount with native shares and public API pricing.
    #: https://app.derive.xyz/v3
    derive_v3_native = "derive_v3_native"

    #: ApeX native vault
    #:
    #: Native ApeX Omni perpetuals trading vault.
    #: Not an ERC-4626 vault but shares the same metrics interface.
    #: https://omni.apex.exchange/
    apex_native = "apex_native"

    #: Ember Protocol
    #:
    #: Investment platform for launching and distributing onchain financial products.
    #: Uses custom VaultDeposit/RequestRedeemed events instead of standard ERC-4626.
    #: https://ember.so/
    ember_like = "ember_like"

    #: Inverse Finance
    #:
    #: sDOLA savings vault — yield-bearing ERC-4626 vault for DOLA staking.
    #: Yield from FiRM lending revenues via DBR auction mechanism.
    #: https://www.inverse.finance/
    inverse_finance_like = "inverse_finance_like"

    #: 40acres
    #:
    #: Cashflow lending protocol for veNFT collateral with USDC supply vaults.
    #: https://www.40acres.finance/
    forty_acres_like = "forty_acres_like"

    #: ForgeYields
    #:
    #: Cross-chain, non-custodial yield aggregator for underwritten frontier DeFi strategies.
    #: Uses TokenGateway cross-chain deposit architecture (Hyperlane-based).
    #: https://www.forgeyields.com/
    forgeyields_like = "forgeyields_like"

    #: CrystalClear
    #:
    #: Algorithmic trading vaults on HyperEVM that trade perpetuals on HyperCore.
    #: ERC-4626 with UUPS proxy, two-step withdrawal, externalised performance fee.
    #: https://crystalclear.finance/
    crystalclear_like = "crystalclear_like"

    #: Pear trading vaults on HyperEVM.
    pear_like = "pear_like"

    #: 3Jane
    #:
    #: Decentralised credit-based money market issuing the USD3 (senior) and
    #: sUSD3 (junior) ERC-4626 tranche vaults backed by uncollateralised lending.
    #: https://www.3jane.xyz/
    threejane_like = "threejane_like"

    #: Pallas
    #:
    #: HyperEVM vaults with custom asynchronous request and claim methods.
    #: https://app.pallas.fund/
    pallas_like = "pallas_like"

    #: Aave (v3 and v4)
    #:
    #: Aave V3 ATokenVault wraps an interest-bearing Aave aToken into ERC-4626
    #: shares. Aave v4 Tokenization Spokes tokenise Hub assets into fungible
    #: ``wa{Hub}{Asset}`` shares (e.g. ``waCoreUSDC``). V3 ATokenVaults are
    #: identified by a chain-aware address registry; v4 spokes expose the
    #: spoke-specific ``SPOKE_REVISION()`` accessor.
    #: https://aave.com/
    aave_like = "aave_like"

    #: Mellow Core Vault.
    #:
    #: Routing marker for Mellow vaults discovered through Core Vault factory
    #: events. Mellow vaults are not ERC-4626 vault contracts; the primary
    #: vault address is separate from the ERC-20 ShareManager.
    #: https://docs.mellow.finance/core-vaults
    mellow_like = "mellow_like"

    #: Buoy published-accounting vault; bespoke Router requests, read-only.
    buoy_like = "buoy_like"

    #: Infinite Trading DAO-managed Chamber pools.
    infinite_trading_like = "infinite_trading_like"

    #: Enzyme Onyx Shares vault.
    #:
    #: Routing marker for the non-ERC-4626 Enzyme Onyx vaults discovered from
    #: the official SharesFactory ``ProxyDeployed`` factory event.
    #: https://docs.enzyme.finance/onyx-protocol/contract-addresses
    enzyme_onyx_like = "enzyme_onyx_like"

    #: Backwards-compatible alias for :py:attr:`enzyme_onyx_like`.
    #:
    #: ``enzyme_like`` was introduced for Onyx before Enzyme Blue was named as
    #: a separate feature. Persisted ``"enzyme_like"`` values are mapped to
    #: :py:attr:`enzyme_onyx_like` in :meth:`_missing_`.
    enzyme_like = "enzyme_onyx_like"

    #: Enzyme Blue VaultProxy and paired ComptrollerProxy vault.
    #:
    #: Blue is the established two-contract Enzyme architecture, distinct from
    #: Onyx Shares and its component system. Existing Blue helpers live under
    #: :mod:`eth_defi.enzyme.vault`; this marker prevents a Blue vault from
    #: being confused with a factory-discovered Onyx Shares vault.
    #: https://docs.enzyme.finance/enzyme-blue-protocol/architecture/persistent
    enzyme_blue_like = "enzyme_blue_like"

    #: Atoma
    #:
    #: Delta-neutral USDC vault on Arbitrum with epoch-based withdrawals.
    #: https://app.atoma.fi/
    atoma_like = "atoma_like"

    #: Symbiotic Core V2 vault.
    #:
    #: Symbiotic vaults use a Universal Delegator to allocate collateral across
    #: applications and external strategies, with a withdrawal queue for exits.
    #: https://docs.symbiotic.fi/get-started/what/components/vaults
    symbiotic_like = "symbiotic_like"


#: Features that identify lending protocol vaults.
#:
#: Lending protocols have borrowers and lenders, with utilisation-based liquidity.
#: These vaults support `fetch_available_liquidity()` and `fetch_utilisation_percent()` APIs.
LENDING_PROTOCOL_FEATURES: frozenset[ERC4626Feature] = frozenset(
    {
        ERC4626Feature.gearbox_like,
        ERC4626Feature.ipor_like,
        ERC4626Feature.euler_like,
        ERC4626Feature.euler_earn_like,
        ERC4626Feature.morpho_like,
        ERC4626Feature.morpho_v2_like,
        ERC4626Feature.fluid_like,
        ERC4626Feature.silo_like,
        ERC4626Feature.llamma_like,
        ERC4626Feature.forty_acres_like,
        ERC4626Feature.wildcat_like,
    }
)


#: HyperEVM deployments whose NAV depends on HyperCore's current state. HYPED
#: reads staking balances from precompiles; other Hyperdrive products can have
#: ordinary archive-readable NAV. The initial Pear addresses also match older
#: catalogue rows saved before the factory classifier recognised the protocol.
#: See docs/README-hyperevm-hypercore-read-gas.md for the HYPED measurements.
HYPEREVM_LATEST_NAV_ADDRESSES = frozenset({*PEAR_FIRST_DEPOSIT_BLOCKS, "0x4d0ff6a0dd9f7316b674fb37993a3ce28bea340e"})


def uses_hyperevm_latest_nav(chain_id: int, address: HexAddress, features: set[ERC4626Feature] | None) -> bool:
    """Select the current-state valuation pass for a reviewed vault.

    Both catalogue metadata and the price scanner use this rule. Use a protocol
    feature when all its deployments require live state, or a deployment address
    when the dependency is strategy-specific. A failed archive RPC request alone
    cannot distinguish a HyperCore dependency from a temporary provider outage.
    The scanner's normal admission and blacklist decisions still apply.

    :param chain_id: EVM chain on which the vault is deployed.
    :param address: Vault proxy address, in either checksum or lowercase form.
    :param features: Features available from the catalogue or the vault adapter.
    :return: Whether to observe NAV at the literal latest tag on HyperEVM mainnet.
    """
    return chain_id == HYPEREVM_CHAIN_ID and (address.lower() in HYPEREVM_LATEST_NAV_ADDRESSES or ERC4626Feature.pear_like in (features or ()))


def is_lending_protocol(features: set[ERC4626Feature]) -> bool:
    """Check if the vault features indicate a lending protocol.

    Lending protocols have borrowers and lenders with utilisation-based liquidity.
    These vaults support `fetch_available_liquidity()` and `fetch_utilisation_percent()` APIs.

    :param features:
        Set of detected vault features.

    :return:
        True if the vault is a lending protocol vault.
    """
    return bool(features & LENDING_PROTOCOL_FEATURES)


def is_activity_filter_exempt(detection: "ERC4262VaultDetection") -> bool:
    """Check if a vault detection bypasses deposit/redeem count filters.

    Some shared vault database entries are not discovered from canonical
    ERC-4626 ``Deposit`` and ``Withdraw`` events emitted by the vault address.
    Enzyme Blue and Onyx use protocol-specific investor actions, so their
    factory-confirmed vaults have no canonical ERC-4626 deposit count. Mellow
    Core Vaults have the same split: the vault identity comes from
    ``Factory.Created`` while user flow events live on per-asset queue
    contracts. Upshift multi-asset vaults are another exception: older
    production metadata can be seeded or refreshed by address after the custom
    event support lands, and targeted price rescans should not be blocked by a
    stale low deposit counter. GMX GM and GLV products are enumerated from the
    protocol Reader contracts and use asynchronous ExchangeRouter requests, so
    they do not emit the ERC-4626 flow events counted by this filter. Rysk
    Premium is discovered from epoch-price configuration and may have a valid
    finalised curve below the generic LP-deposit threshold. Kamui's reviewed
    permissioned Lagoon vaults use asynchronous flows without vault-local
    ``Deposit`` events, so exact chain-address matches bypass the generic
    threshold. T3tris migration-pool vaults are handled
    separately by :py:func:`passes_price_scan_activity_filter`, which requires
    a recorded configuration event instead of broadly exempting the protocol.
    Nest routes can be imported from the first-party catalogue without observed
    deposit counts. They must keep their published historical lower bound;
    zero observed events must not move them into a recent-only bootstrap. Shift
    DeFi uses custom batch events, so the public Liquid USDC vault is priced
    from onchain settlement events independently of the generic deposit count.

    :param detection:
        Shared vault detection envelope.

    :return:
        ``True`` if low activity count filters should not drop this detection.
    """

    protocol_exempt = any(
        feature in detection.features
        for feature in (
            ERC4626Feature.buoy_like,
            ERC4626Feature.infinite_trading_like,
            ERC4626Feature.mellow_like,
            ERC4626Feature.enzyme_onyx_like,
            ERC4626Feature.enzyme_blue_like,
            ERC4626Feature.upshift_multi_asset_like,
            ERC4626Feature.gmx_gm,
            ERC4626Feature.gmx_glv,
            ERC4626Feature.yield_basis_lt,
            ERC4626Feature.rysk_premium_like,
            ERC4626Feature.antarctic_like,
            ERC4626Feature.wildcat_like,
            ERC4626Feature.asseto_royalty_like,
            ERC4626Feature.infinit_like,
            ERC4626Feature.nest_like,
            ERC4626Feature.shift_defi_like,
        )
    )
    kamui_exempt = ERC4626Feature.lagoon_like in detection.features and is_kamui_lagoon_vault(detection.chain, detection.address)
    return protocol_exempt or kamui_exempt


def passes_price_scan_activity_filter(detection: "ERC4262VaultDetection", min_deposit_threshold: int) -> bool:
    """Check whether a vault has enough activity for historical price scanning.

    :param detection:
        Shared vault detection envelope.

    :param min_deposit_threshold:
        Minimum number of vault-local deposit events for ordinary vaults.

    :return:
        ``True`` when the deposit threshold is met, the protocol has a known
        alternative activity source, or a T3tris vault has at least one
        configuration event.
    """
    if detection.deposit_count >= min_deposit_threshold or is_activity_filter_exempt(detection):
        return True

    return ERC4626Feature.t3tris_like in detection.features and getattr(detection, "configuration_count", 0) >= MIN_PRICE_SCAN_CONFIGURATION_EVENT_COUNT


GENERIC_ERC4626_PROTOCOL_NAME = "ERC-4626"
GENERIC_ERC4626_PROTOCOL_SLUG = "erc-4626"
GENERIC_ERC4626_PROTOCOL_SLUG_ALIASES = frozenset(
    {
        GENERIC_ERC4626_PROTOCOL_SLUG,
        "erc4626",
    }
)

#: Yearn ABI features retained to select the specialised adapter when the
#: registry classifies a vault as not Yearn-operated. One shared set keeps the
#: attribution rule and registry lookup gate consistent.
YEARN_TECHNICAL_FEATURES = frozenset(
    {
        ERC4626Feature.yearn_compounder_like,
        ERC4626Feature.yearn_v3_like,
        ERC4626Feature.yearn_tokenised_strategy,
        ERC4626Feature.yearn_morpho_compounder_like,
    }
)


#: These interfaces identify the wrapper. Its display name can still call
#: out Fluid as the underlying allocation.
FLUID_WRAPPER_FEATURES = YEARN_TECHNICAL_FEATURES | {
    ERC4626Feature.kiln_metavault_like,
    ERC4626Feature.royco_like,
    ERC4626Feature.royco_tranche_like,
}


def is_generic_erc4626_protocol_slug(protocol_slug: str | None) -> bool:
    """Is this protocol slug an explicit generic ERC-4626 marker."""
    return protocol_slug in GENERIC_ERC4626_PROTOCOL_SLUG_ALIASES


def get_vault_protocol_name(features: set[ERC4626Feature]) -> str:
    """Deduct vault protocol name based on Vault smart contract features.

    Empty features mean a generic synchronous ERC-4626 vault.

    See :py:func:`eth_defi.erc_4626.classification.identify_vault_features`.

    :param features:
        List of detected features for a vault
    """
    if ERC4626Feature.fluid_like in features and features & FLUID_WRAPPER_FEATURES:
        # Old catalogue records may carry both the wrapper interface and the
        # Fluid display-name hint. Resolve the wrapper before Yearn exclusions.
        features = features - {ERC4626Feature.fluid_like}
    if ERC4626Feature.yearn_registry_excluded in features:
        # Keep Yearn interface features for adapter selection, but do not use
        # them for protocol attribution when our registry policy classifies the
        # vault as not Yearn-operated.
        return get_vault_protocol_name(features - {ERC4626Feature.yearn_registry_excluded} - YEARN_TECHNICAL_FEATURES)
    elif not features:
        return GENERIC_ERC4626_PROTOCOL_NAME
    elif ERC4626Feature.broken in features:
        return "<not ERC-4626>"
    elif ERC4626Feature.infinite_trading_like in features:
        return "Infinite Trading"
    elif ERC4626Feature.buoy_like in features:
        return "Buoy"
    elif ERC4626Feature.mellow_like in features:
        return "Mellow"
    elif ERC4626Feature.enzyme_onyx_like in features or ERC4626Feature.enzyme_blue_like in features:
        return "Enzyme"
    elif ERC4626Feature.atoma_like in features:
        return "Atoma"
    elif ERC4626Feature.symbiotic_like in features:
        return "Symbiotic"
    elif ERC4626Feature.vault_morpho_like in features:
        # Supporting the same functions does not establish who operates a vault.
        # This implementation has no identified operator or upstream repository.
        return GENERIC_ERC4626_PROTOCOL_NAME
    elif ERC4626Feature.morpho_v2_like in features:
        return "Morpho"
    elif ERC4626Feature.morpho_like in features:
        return "Morpho"
    elif ERC4626Feature.maat_like in features:
        return "MAAT"
    elif ERC4626Feature.fluid_like in features:
        return "Fluid"
    elif ERC4626Feature.harvest_finance in features:
        return "Harvest Finance"
    elif ERC4626Feature.ipor_like in features:
        return "IPOR Fusion"
    elif ERC4626Feature.lagoon_like in features:
        return "Lagoon Finance"
    elif ERC4626Feature.t3tris_like in features:
        return "T3tris"
    elif ERC4626Feature.oda_fact_like in features:
        return "Kinexys"
    elif ERC4626Feature.midas_like in features:
        return "Midas"
    elif ERC4626Feature.gmx_gm in features or ERC4626Feature.gmx_glv in features:
        return "GMX"
    elif ERC4626Feature.yield_basis_lt in features:
        return "YieldBasis"
    elif features & {ERC4626Feature.flying_tulip_like, ERC4626Feature.flying_tulip_stable_like}:
        return "Flying Tulip"
    elif ERC4626Feature.asseto_like in features or ERC4626Feature.asseto_royalty_like in features:
        return "Asseto"
    elif ERC4626Feature.antarctic_like in features:
        return "Antarctic"
    elif ERC4626Feature.infinit_like in features:
        return "Infinit"
    elif ERC4626Feature.rysk_premium_like in features:
        return "Rysk"
    elif ERC4626Feature.wildcat_like in features:
        return "Wildcat"
    elif ERC4626Feature.franklin_like in features:
        return "Franklin Templeton"
    elif ERC4626Feature.securitize_like in features:
        return "Securitize"
    elif ERC4626Feature.ondo_like in features:
        return "Ondo"
    elif ERC4626Feature.usyc_like in features:
        return "Circle USYC"
    elif ERC4626Feature.centrifuge_tranche_like in features:
        return "Centrifuge"
    elif ERC4626Feature.wisdomtree_like in features:
        return "WisdomTree"
    elif ERC4626Feature.superstate_like in features:
        return "Superstate"
    elif ERC4626Feature.libeara_like in features:
        return "Libeara"
    elif ERC4626Feature.spiko_like in features:
        return "Spiko"
    elif ERC4626Feature.sygnum_like in features:
        return "Sygnum"
    elif ERC4626Feature.fdit_like in features:
        return "Fidelity FDIT"
    elif ERC4626Feature.kaio_like in features:
        return "KAIO"
    elif ERC4626Feature.openeden_like in features:
        return "OpenEden"
    elif ERC4626Feature.theo_itoken_like in features:
        return "Theo"
    elif ERC4626Feature.wstgbp_like in features:
        return "wstGBP"
    elif ERC4626Feature.vault_street_like in features:
        return "Vault Street"
    elif ERC4626Feature.morpho_like in features:
        return "Morpho"
    elif ERC4626Feature.panoptic_like in features:
        return "Panoptic"
    elif ERC4626Feature.astrolab_like in features:
        return "Astrolab"
    elif ERC4626Feature.baklava_space_like in features:
        return "Baklava"
    elif ERC4626Feature.kiloex_like in features:
        return "KiloEx"
    elif ERC4626Feature.domination_finance_like in features:
        return "Domination Finance"
    elif ERC4626Feature.nova_markets_like in features:
        return "Nova Markets"
    elif ERC4626Feature.gains_like in features:
        return "Gains Network"
    elif ERC4626Feature.return_finance_like in features:
        return "Return Finance"
    elif ERC4626Feature.arcadia_finance_like in features:
        return "Arcadia Finance"
    elif ERC4626Feature.satoshi_stablecoin in features:
        return "SATS Token"
    elif ERC4626Feature.athena_like in features:
        return "Athena Finance"
    elif ERC4626Feature.reserve_like in features:
        return "Reserve"
    elif ERC4626Feature.kiln_metavault_like in features:
        return "Kiln"
    elif ERC4626Feature.peapods_like in features:
        return "Peapods"
    elif ERC4626Feature.term_finance_like in features:
        return "Term Finance"
    elif ERC4626Feature.euler_earn_like in features:
        return "Euler"
    elif ERC4626Feature.euler_like in features:
        return "Euler"
    elif ERC4626Feature.superform_like in features:
        return "Superform"
    elif ERC4626Feature.yearn_compounder_like in features:
        return "Yearn"
    elif ERC4626Feature.superform_like in features:
        return "Superform"
    elif ERC4626Feature.yearn_v3_like in features:
        return "Yearn"
    elif ERC4626Feature.yearn_tokenised_strategy in features:
        return "Yearn"
    elif ERC4626Feature.gains_like in features:
        return "gTrade"
    elif ERC4626Feature.veranta_like in features:
        return "Veranta"
    elif ERC4626Feature.ostium_like in features:
        return "Ostium"
    elif ERC4626Feature.umami_like in features:
        return "Umami"
    elif ERC4626Feature.plutus_like in features:
        return "Plutus"
    elif ERC4626Feature.bulla_like in features:
        return "Bulla Network"
    elif ERC4626Feature.d2_like in features:
        return "D2 Finance"
    elif ERC4626Feature.untangled_like in features:
        return "Untangle Finance"
    elif ERC4626Feature.goat_like in features:
        return "Goat Protocol"
    elif ERC4626Feature.usdai_like in features:
        return "USDai"
    elif ERC4626Feature.autopool_like in features:
        return "AUTO Finance"
    elif ERC4626Feature.nashpoint_like in features:
        return "NashPoint"

    elif ERC4626Feature.alphaprimer_like in features:
        return "AlphaPrimer"

    elif ERC4626Feature.barker_like in features:
        return "Barker"

    elif ERC4626Feature.llamma_like in features:
        return "Llama Lend"

    elif ERC4626Feature.summer_like in features:
        return "Summer.fi"

    elif ERC4626Feature.silo_like in features:
        return "Silo Finance"

    elif ERC4626Feature.gyroscope in features:
        return "Gyroscope"

    elif ERC4626Feature.truefi_like in features:
        return "TrueFi"

    elif ERC4626Feature.superform_like in features:
        return "Superform"

    elif ERC4626Feature.threejane_like in features:
        return "3Jane"

    elif ERC4626Feature.pallas_like in features:
        return "Pallas"

    elif ERC4626Feature.aave_like in features:
        return "Aave"

    elif ERC4626Feature.cap_like in features:
        return "CAP"

    elif ERC4626Feature.foxify_like in features:
        return "Foxify"

    elif ERC4626Feature.liquid_royalty_like in features:
        return "Liquid Royalty"

    elif ERC4626Feature.csigma_like in features:
        return "cSigma Finance"

    elif ERC4626Feature.spark_like in features:
        return "Spark"

    elif ERC4626Feature.frankencoin_like in features or ERC4626Feature.frankencoin_fcs_like in features:
        return "Frankencoin"

    elif ERC4626Feature.yearn_morpho_compounder_like in features:
        return "Yearn"

    elif ERC4626Feature.teller_like in features:
        return "Teller"

    elif ERC4626Feature.deltr_like in features:
        return "Deltr"

    elif ERC4626Feature.arcus_like in features:
        return "Arcus"

    elif ERC4626Feature.upshift_like in features:
        return "Upshift"
    elif ERC4626Feature.shift_like in features:
        return "Shift"
    elif ERC4626Feature.shift_defi_like in features:
        return "Shift DeFi"
    elif ERC4626Feature.sky_like in features:
        return "Sky"

    elif ERC4626Feature.maple_like in features:
        return "Maple"

    elif ERC4626Feature.maple_aqru_like in features:
        return "Maple"

    elif ERC4626Feature.centrifuge_like in features:
        return "Centrifuge"

    elif ERC4626Feature.ethena_like in features:
        return "Ethena"

    elif ERC4626Feature.tori_like in features:
        return "Tori Finance"

    elif ERC4626Feature.usdd_like in features:
        return "Decentralized USD"

    elif ERC4626Feature.zerolend_like in features:
        return "ZeroLend"

    elif ERC4626Feature.royco_tranche_like in features:
        return "Royco"

    elif ERC4626Feature.royco_like in features:
        return "Royco"

    elif ERC4626Feature.eth_strategy_like in features:
        return "ETH Strategy"

    elif ERC4626Feature.yuzu_money_like in features:
        return "Yuzu Money"

    elif ERC4626Feature.altura_like in features:
        return "Altura"

    elif ERC4626Feature.spectra_usdn_wrapper_like in features:
        return "Spectra"

    elif ERC4626Feature.gearbox_like in features:
        return "Gearbox"

    elif ERC4626Feature.mainstreet_like in features:
        return "Mainstreet Finance"

    elif ERC4626Feature.yieldfi_like in features:
        return "YieldFi"

    elif ERC4626Feature.resolv_like in features:
        return "Resolv"

    elif ERC4626Feature.curvance_like in features:
        return "Curvance"

    elif ERC4626Feature.spectra_erc4626_wrapper_like in features:
        return "Spectra"

    elif ERC4626Feature.singularity_like in features:
        return "Singularity Finance"

    elif ERC4626Feature.brink_like in features:
        return "Brink"

    elif ERC4626Feature.accountable_like in features:
        return "Accountable"

    elif ERC4626Feature.yieldnest_like in features:
        return "YieldNest"

    elif ERC4626Feature.nest_like in features:
        return "Nest"

    elif ERC4626Feature.secured_finance_like in features:
        return "Secured Finance"

    elif ERC4626Feature.dolomite_like in features:
        return "Dolomite"

    elif ERC4626Feature.hypurrfi_like in features:
        return "HypurrFi"

    elif ERC4626Feature.usdx_money_like in features:
        return "USDX Money"

    elif ERC4626Feature.nara_like in features:
        return "Nara"

    elif ERC4626Feature.hyperlend_like in features:
        return "Hyperlend"

    elif ERC4626Feature.sentiment_like in features:
        return "Sentiment"

    elif ERC4626Feature.infinifi_like in features:
        return "infiniFi"

    elif ERC4626Feature.renalta_like in features:
        return "Renalta"

    elif ERC4626Feature.avant_like in features:
        return "Avant"

    elif ERC4626Feature.aarna_like in features:
        return "aarnâ"

    elif ERC4626Feature.aera_like in features:
        return "Aera"

    elif ERC4626Feature.yo_like in features:
        return "Yo"

    elif ERC4626Feature.frax_like in features or ERC4626Feature.frax_staking_like in features:
        return "Frax"

    elif ERC4626Feature.k3_like in features:
        return "K3"

    elif ERC4626Feature.axis_like in features:
        return "Axis"

    elif ERC4626Feature.hyperdrive_hl_like in features:
        return "Hyperdrive"

    elif ERC4626Feature.basevol_like in features:
        return "BaseVol"

    elif ERC4626Feature.sbold_like in features:
        return "sBOLD"

    elif ERC4626Feature.hypercore_native in features:
        return "Hyperliquid"

    elif ERC4626Feature.grvt_native in features:
        return "GRVT"

    elif ERC4626Feature.lighter_native in features:
        return "Lighter"

    elif ERC4626Feature.hibachi_native in features:
        return "Hibachi"

    elif ERC4626Feature.neutral_trade_native in features:
        return "Neutral Trade"

    elif ERC4626Feature.derive_v3_native in features:
        return "Derive"

    elif ERC4626Feature.apex_native in features:
        return "ApeX"

    elif ERC4626Feature.ember_like in features:
        return "Ember"

    elif ERC4626Feature.inverse_finance_like in features:
        return "Inverse Finance"

    elif ERC4626Feature.forty_acres_like in features:
        return "40acres"

    elif ERC4626Feature.forgeyields_like in features:
        return "ForgeYields"

    elif ERC4626Feature.crystalclear_like in features:
        return "CrystalClear"

    elif ERC4626Feature.pear_like in features:
        return "Pear"

    # No idea
    if ERC4626Feature.erc_7540_like in features:
        return "<unknown ERC-7540>"
    else:
        return "<protocol not yet identified>"


def get_erc_4626_contract(web3: Web3) -> type[Contract]:
    """Get IERC4626 interface."""
    return get_contract(
        web3,
        "lagoon/IERC4626.json",
    )


def get_deployed_erc_4626_contract(
    web3: Web3,
    address: HexAddress,
    abi_fname="lagoon/IERC4626.json",
) -> Contract:
    """Get IERC4626 deployed at some address."""
    return get_deployed_contract(
        web3,
        abi_fname,
        address=address,
    )


@dataclasses.dataclass(slots=True, frozen=True)
class ERC4262VaultDetection:
    """A ERC-4626 detection."""

    #: Chain
    chain: int

    #: Vault contract address
    address: HexAddress

    #: When this vault was first seen
    first_seen_at_block: int

    #: When this vault was first seen
    first_seen_at: datetime.datetime

    #: Detected features fo this vault
    features: set[ERC4626Feature]

    #: When this entry was scanned on chain
    updated_at: datetime.datetime

    #: Number of on-chain deposit events observed.
    #:
    #: Zero for native protocols (GRVT, Lighter, Hibachi) that do not
    #: support on-chain deposit/redeem event tracking.
    deposit_count: int

    #: Number of on-chain redeem events observed.
    #:
    #: Zero for native protocols that do not support on-chain event tracking.
    redeem_count: int

    #: Number of vault configuration events observed.
    #:
    #: Used by T3tris migration-pool vaults, which may never emit vault-local
    #: deposit events. ``getattr`` access in activity filtering keeps old
    #: persisted detections compatible after this slot was added.
    configuration_count: int = 0

    #: Optional current permission snapshot supplied by a chain-level reader.
    #:
    #: Enzyme Onyx uses this because its Shares contract keeps deposit handlers
    #: in a non-enumerable mapping. Discovery reconstructs the active set once
    #: for the chain and passes the fixed-block result to each direct adapter.
    current_deposit_permission: str | None = None

    def __setstate__(self, state: list[object] | tuple[object, ...]) -> None:
        """Restore persisted detections created before configuration events were tracked.

        Vault metadata databases store this slotted dataclass in pickle files.  Pickles
        written before :attr:`configuration_count` was introduced contain one fewer
        value, so populate the new slot with its backwards-compatible default while
        restoring the existing fields.

        :param state:
            Pickled dataclass field values in declaration order.
        """
        fields = dataclasses.fields(self)
        for field, value in zip(fields, state):
            object.__setattr__(self, field.name, value)

        if len(state) < len(fields) - 1:
            object.__setattr__(self, "configuration_count", 0)
        if len(state) < len(fields):
            object.__setattr__(self, "current_deposit_permission", None)

    def get_spec(self) -> VaultSpec:
        """Chain id/address tuple identifying this vault."""
        return VaultSpec(self.chain, self.address)

    def is_protocol_identifiable(self) -> bool:
        """Did we correctly identify the protocol?"""
        # TODO: Hackish
        protocol_name = get_vault_protocol_name(self.features)
        return "<" not in protocol_name

    def is_erc_7540(self) -> bool:
        """Are we asynchronous vault"""
        return ERC4626Feature.erc_7540_like in self.features

    def is_erc_7575(self) -> bool:
        """Are we asynchronous vault"""
        return ERC4626Feature.erc_7575_like in self.features
