"""Maintained strategy classifications for Ember vaults."""

from eth_defi.vault.strategy_tag import StrategyTag

#: Strategy classifications reviewed for individual chain and vault pairs.
CHAIN_STRATEGY_TAGS: dict[tuple[int, str], set[StrategyTag]] = {
    #: Vault: Agra Liquidity Vault (eAGRA, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Provides short-term secondary liquidity for tokenised credit and fixed-income
    #: assets. Idle capital earns from tokenised treasuries and DeFi lending.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x66b998fb71ec6b2287be7df81168de2e2820129d"): {StrategyTag.lending, StrategyTag.liquidity_provider, StrategyTag.money_market_fund, StrategyTag.multistrategy, StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: Agra Liquidity Vault (eAGRA, Pharos).
    #: Added: 2026-12-02.
    #: Decision material: Provides short-term secondary liquidity for tokenised credit and fixed-income
    #: assets. Idle capital earns from tokenised treasuries and DeFi lending.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1672, "0xdf6ccf46f0c800ce98c085bf3cf47b72e4a5a519"): {StrategyTag.lending, StrategyTag.liquidity_provider, StrategyTag.money_market_fund, StrategyTag.multistrategy, StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: American Infra Credit Vault (eTRAD, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Finances grid-scale battery equipment through short-tenor senior secured
    #: infrastructure credit.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x848cc9cb2484e016bd4a46073ca1d71ebcbfca08"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Bitget Bitwise Basis Arbitrage (bgBARB, Arbitrum).
    #: Added: 2026-12-02.
    #: Decision material: Uses offsetting positions across crypto and equities to earn funding payments,
    #: basis spreads and other pricing differences.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (42161, "0x18e2e2de82de517a14d48d6da8ed3fc5ffc06227"): {StrategyTag.arbitrage, StrategyTag.carry_trade, StrategyTag.delta_neutral, StrategyTag.funding_rate_arbitrage, StrategyTag.long_short_portfolio},
    #: Vault: Bitwise Premium+ RWA (PPLUS, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Bitwise researches real-world credit opportunities, sets target allocations and
    #: recommends individual transactions for the leveraged credit portfolio.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://ember.so/
    (1, "0xbc5d3722376d44f3bc316c6ea61c9bd553be8cbe"): {StrategyTag.discretionary_trading, StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Ember ACRED (eACRED, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Mints ACRED, the Securitize feeder for Apollo's corporate direct lending, asset-
    #: backed lending and other credit investments.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://investors.securitize.io/news/news-details/2025/Apollo-and-Securitize-Announce-Partnership-and-Launch-Tokenized-Access-to-Credit-Fund-on-Aptos-Avalanche-Ethereum-Ink-Polygon-and-Solana-Networks-01-30-2025/default.aspx
    (1, "0x2b13311fd553e74b421d4ccc96e348f71e179dcf"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Ember Atomic (ATMC, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: The facility advances capital for instant redemptions and earns redemption fees
    #: and positive settlement-period NAV changes.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x43df1df9045443f24394ed79a5ed80d55c582f0c"): {StrategyTag.liquidity_provider},
    #: Vault: Ember Atomic (ATMCi, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: The facility advances capital for instant redemptions and earns redemption fees
    #: and positive settlement-period NAV changes.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xb6df89360a0bfcebde4392429e0c88d793ab676d"): {StrategyTag.liquidity_provider},
    #: Vault: Ember Commodities Reserve (eRWA, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Holds a diversified portfolio of Ember-issued real-world assets.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x08576b9368b9333a2e4be869ad1718c6dffd8d4b"): {StrategyTag.rwa},
    #: Vault: Ember ETH Beta (ebETH, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Runs collateral looping strategies against deposited ETH.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xb2be0501e62555a82ab6ecd6f67d073b458c1133"): {StrategyTag.lending, StrategyTag.lending_looping},
    #: Vault: Ember ETH Vault (eETH, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Combines liquid staking or restaking token loops, stablecoin yield against ETH
    #: collateral and opportunistic liquidity provision.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xad2d4baa8fddf291129d30595b242887b3bc5243"): {StrategyTag.lending, StrategyTag.lending_looping, StrategyTag.liquidity_provider, StrategyTag.multistrategy},
    #: Vault: Ember Earn (eEARN, Ethereum).
    #: Added: 2026-10-21.
    #: Decision material: Combines fixed income, DEX liquidity, lending and rate carry.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x9be9294722f8aad37b11a9792be2c782182cafa2"): {StrategyTag.carry_trade, StrategyTag.lending, StrategyTag.liquidity_provider, StrategyTag.multistrategy},
    #: Vault: Ember High Income (HIGH, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Subscribes to Neuberger Berman's institutional fund for high-yield corporate
    #: credit, bank loans and selected CLO debt.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://ember.so/
    (1, "0x140560d74949c8b01e9ce238b18bdd94ca7b2874"): {StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: Ember Third Eye (eTHIRD, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: The opportunistic market-neutral mandate uses PENDLE and ENA basis trades
    #: alongside STRC-related instruments.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xf3190a3ecc109f88e7947b849b281918c798a0c4"): {StrategyTag.arbitrage, StrategyTag.carry_trade, StrategyTag.delta_neutral, StrategyTag.long_short_portfolio, StrategyTag.multistrategy},
    #: Vault: Ember Trade Finance (TRADE, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Invests in overcollateralised commodity trade finance transactions managed by
    #: TradeFlow Capital Management.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xe6bb49a6f88b81476181e63b58701313336c6f94"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Ember USD Beta (ebUSD, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Runs collateral looping strategies against USDC on Ethereum.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x1783acd7ec7694aa861cd3a21c421a4d7c9ca97a"): {StrategyTag.lending, StrategyTag.lending_looping},
    #: Vault: Enigma ONE USD (oneUSD, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Automatically trades offsetting perpetual positions in correlated pairs and
    #: baskets when prices temporarily diverge.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://ember.so/earn/oneUSD
    (1, "0xbfda6fb6e61bdeb2a2ce3befebbd4939d0d828aa"): {StrategyTag.algorithmic_trading, StrategyTag.arbitrage, StrategyTag.delta_neutral, StrategyTag.long_short_portfolio, StrategyTag.mean_reversion, StrategyTag.pair_trading, StrategyTag.perpetual_futures, StrategyTag.statistical_arbitrage},
    #: Vault: Flowmark Turbo Vault (fTURBO, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Allocates separate sleeves to infrastructure, trade receivables and liquid
    #: assets.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x7180c7dd24eb82db2a17740996f47e42ff0203b6"): {StrategyTag.multistrategy, StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: Flowmark Turbo Vault (fTURBO, Pharos).
    #: Added: 2026-12-02.
    #: Decision material: Allocates separate sleeves to infrastructure, trade receivables and liquid
    #: assets.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1672, "0x0beabf7e3f16e4a599bc4b422f3be5d5157758b4"): {StrategyTag.multistrategy, StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: Goblin Private Credit (GPCI, Pharos).
    #: Added: 2026-12-02.
    #: Decision material: Funds a fixed-rate three-month loan to one institution, secured by financial
    #: assets and credit guarantees.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1672, "0x8360648fba018ee2676c2a13df2ea5bb9b2bd847"): {StrategyTag.lending},
    #: Vault: Hilbert Overcollateralized Lending (hLEND, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Hilbert Finance's lending team originates, underwrites and manages
    #: a portfolio of overcollateralised loans secured by custodied digital assets.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://ir.hilbert.group/pressreleases/hilbert-finance-partners-with-ember-protocol-to-bring-new-capital-to-its-lending-desk
    (1, "0x9f00c771253fb8d231c08b8d57390a989d48c938"): {StrategyTag.discretionary_trading, StrategyTag.lending},
    #: Vault: Hilbert Overcollateralized Lending (hLEND, Base).
    #: Added: 2026-12-02.
    #: Decision material: Hilbert Finance's lending team originates, underwrites and manages
    #: a portfolio of overcollateralised loans secured by custodied digital assets.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://ir.hilbert.group/pressreleases/hilbert-finance-partners-with-ember-protocol-to-bring-new-capital-to-its-lending-desk
    (8453, "0xf93a8e3a5dc9ffef0d091c3539b0cfc753947637"): {StrategyTag.discretionary_trading, StrategyTag.lending},
    #: Vault: Next Gen. Infrastructure (ENGI, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Allocates to Partners Group's private infrastructure equity fund, which invests
    #: in energy, transport, utilities and other infrastructure.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://ember.so/earn/ENGI
    (1, "0xbf3dcdf17f7f387d24a07dc78529f4eff3b4ad52"): {StrategyTag.rwa},
    #: Vault: Otus AI Vault (eOTUS, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: An autonomous agent dynamically reallocates stablecoins among cross-chain lending
    #: markets.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xddde03447327d391cda265c307f8758ee365da86"): {StrategyTag.algorithmic_trading, StrategyTag.lending, StrategyTag.lending_optimisation},
    #: Vault: Pelican RWA Yield Generator (ePYG, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Pelican actively manages allocations to UCITS ETFs covering high-yield corporate
    #: bonds, covered-call equity strategies and dividend equities.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x6da9b2c19adfcf73c4f5690d41e81b2afe948864"): {StrategyTag.discretionary_trading, StrategyTag.multistrategy, StrategyTag.options, StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: Pelican RWA Yield Generator (ePYG, Pharos).
    #: Added: 2026-12-02.
    #: Decision material: Pelican actively manages allocations to UCITS ETFs covering high-yield corporate
    #: bonds, covered-call equity strategies and dividend equities.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1672, "0x1e14f9ae68e6a1c81632da557aa0426b3b145ed7"): {StrategyTag.discretionary_trading, StrategyTag.multistrategy, StrategyTag.options, StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: Pharos Alpha (pALPHA, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Ember identifies this pALPHA deployment as the Axil consumer-credit product. The
    #: asset-backed lending mandate applies to the Ethereum and Pharos deployments in the same catalogue
    #: record.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://www.axil.pro/
    (1, "0xc3aacb558afb635307b66fdb405188138576fc4c"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Pharos Alpha (pALPHA, Pharos).
    #: Added: 2026-12-02.
    #: Decision material: Ember identifies this pALPHA deployment as the Axil consumer-credit product. The
    #: asset-backed lending mandate applies to the Ethereum and Pharos deployments in the same catalogue
    #: record.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://www.axil.pro/
    (1672, "0xe47e9ba4ea2320a6ed87246d02fd5c38485ed7d1"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Polymarket Vault (ePOLY, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: The original ePOLY vault delegates prediction-market investment decisions to
    #: Third Eye. Ember's launch announcement describes managers making trading decisions for depositors.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://trade.bluefin.io/ember/ePOLY
    #: - https://nitter.rdrama.net/EmberProtocol/media
    (1, "0x0b9342c15143e8f54a83f887c280a922f4c48771"): {StrategyTag.discretionary_trading},
    #: Vault: Qiro Short Term Credit (eQCRD, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Deploys USDC into underwritten short-term credit facilities individually approved
    #: by the investor.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x4cd2bf79c4e7335f813e9f5697eeebffee2f72c3"): {StrategyTag.discretionary_trading, StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Qiro Short Term Credit (eQCRD, Pharos).
    #: Added: 2026-12-02.
    #: Decision material: Deploys USDC into underwritten short-term credit facilities individually approved
    #: by the investor.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1672, "0x1281d2f0fcffa7e92765309c98b0b945ae29d786"): {StrategyTag.discretionary_trading, StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Salt Markets Alpha Vault (eSALT, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Provides senior wholesale lending for SME working capital and invoice factoring.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x51acc92414d525cea228932362b3e4705c52464b"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Salt Markets Alpha Vault (eSALT, Arbitrum).
    #: Added: 2026-12-02.
    #: Decision material: Provides senior wholesale lending for SME working capital and invoice factoring.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (42161, "0x4b1d072f3bd6f35696a5d7d87a9b968b035d5196"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Shyft Core (shCORE, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Combines Treasury bills and traditional money-market instruments with a separate
    #: Radiant Prime allocation.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x1508e9f36b50a4023798ddd11f1e266c6d5aa782"): {StrategyTag.money_market_fund, StrategyTag.multistrategy, StrategyTag.rwa},
    #: Vault: Shyft Yield Vault (shYIELD, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Allocates across institutional trading, private credit and curated DeFi
    #: opportunities.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xb81f227d731c891778c400344139d3449f72511d"): {StrategyTag.multistrategy, StrategyTag.rwa, StrategyTag.rwa_credit},
    #: Vault: Syntetika BTC Hilbert Basis+ (hBTC, Base).
    #: Added: 2026-12-02.
    #: Decision material: The BTC-denominated vault retains Bitcoin exposure. Hilbert's underlying fund
    #: uses quantitative signals for spot-perpetual basis and yield-curve arbitrage with a low-delta
    #: options overlay.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://www.hilbert.group/funds/btc-basis-plus
    #: - https://www.hilbert.group/tokenised-funds
    (8453, "0x9c2dcdbdb3f0a0f628d1112bbcabd9ae75353df3"): {StrategyTag.algorithmic_trading, StrategyTag.arbitrage, StrategyTag.btc_only, StrategyTag.carry_trade, StrategyTag.multistrategy, StrategyTag.options, StrategyTag.perpetual_futures},
    #: Vault: Third Eye ETH Vault (etETH, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Ember lists this exact etETH deployment as a lending-looping strategy for ETH
    #: deposits.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x910b09b087d6243cbd403419e805d32c9d26b69a"): {StrategyTag.lending, StrategyTag.lending_looping},
    #: Vault: Third Eye Prediction Markets (eTPM, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Third Eye runs bonding, informational arbitrage and selective directional trades
    #: across prediction-market venues.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x1aa36795ad2e334cab8f57adfd62df22eea7cc19"): {StrategyTag.arbitrage, StrategyTag.directional_trading, StrategyTag.discretionary_trading, StrategyTag.multistrategy},
    #: Vault: Tulipa Multi-Asset RWA (tulPRWA, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Tulipa curates and allocates across a portfolio of real-world real estate
    #: strategies.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0xaa1d6fa2bc21d5518dcbb0fa37e07b44c9899d26"): {StrategyTag.discretionary_trading, StrategyTag.rwa},
    #: Vault: Tulipa Multi-Asset RWA (tulPRWA, Pharos).
    #: Added: 2026-12-02.
    #: Decision material: Tulipa curates and allocates across a portfolio of real-world real estate
    #: strategies.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1672, "0xbae9272f71db2dc9d053e3c6c4840df65ae6aec5"): {StrategyTag.discretionary_trading, StrategyTag.rwa},
    #: Vault: UDL Private LP Vault (epUDL, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: UDL sources LP allocations and curates the portfolio across real-world assets and
    #: DeFi strategies.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x5643468e63a4f776d60f3a19b808859799ead52f"): {StrategyTag.discretionary_trading, StrategyTag.multistrategy, StrategyTag.rwa},
    #: Vault: UDL Vault (eUDL, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Combines leveraged lending loops and basis trading with other cross-chain USDC
    #: yield sources.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://tradingstrategy.ai/vaults/ember-udl
    (1, "0x373152feef81cc59502da2c8de877b3d5ae2e342"): {StrategyTag.arbitrage, StrategyTag.carry_trade, StrategyTag.lending, StrategyTag.lending_looping, StrategyTag.multistrategy},
    #: Vault: USDai Credit Vault (metaUSD, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Passes through USD.AI yield, which is earned from loans secured by computing
    #: hardware.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://docs.usd.ai/
    (1, "0xb920ed46dec7455d0caf52b357d9a9f55b4daeca"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Y10K Capital USD (eY10K, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: The team actively selects private onchain deals and provides seed and anchor
    #: liquidity.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x953972ea0c1703c58f09fb6fd2477fdcf0fee074"): {StrategyTag.discretionary_trading, StrategyTag.liquidity_provider},
    #: Vault: Yield Network Vault (eYN, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Combines leveraged lending loops and basis trading with other cross-chain USDC
    #: yield sources.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (1, "0x821fc97196d47566b618d27515df2c5201cc4125"): {StrategyTag.arbitrage, StrategyTag.carry_trade, StrategyTag.lending, StrategyTag.lending_looping, StrategyTag.multistrategy},
    #: Vault: Zodiac Treasury Plus (eTPLUS, Ethereum).
    #: Added: 2026-12-02.
    #: Decision material: Funds short-duration private credit backed by bank payment, payment processing
    #: and insured trade receivables.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://epoch.credit/news/epoch-new-%5B
    (1, "0x518d3fb6804b2be9641f5712cff8c0f2b5f86afc"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: Zodiac Treasury Plus (eTPLUS, Monad).
    #: Added: 2026-12-02.
    #: Decision material: Funds short-duration private credit backed by bank payment, payment processing
    #: and insured trade receivables.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    #: - https://epoch.credit/news/epoch-new-%5B
    (143, "0x9d753059f0abdd90b197f3be9d3cbc49bc01d31a"): {StrategyTag.rwa, StrategyTag.rwa_credit, StrategyTag.rwa_lending},
    #: Vault: rQQQ Earn (rQQQ+, Arbitrum).
    #: Added: 2026-12-02.
    #: Decision material: Borrows stablecoins against rQQQ and invests them in bgBARB, which earns funding
    #: and basis spreads. The wrapper retains stock collateral exposure.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (42161, "0x69329623de44d31102af9a10cfa3d35aa3d1714e"): {StrategyTag.arbitrage, StrategyTag.carry_trade, StrategyTag.funding_rate_arbitrage},
    #: Vault: rSPY Earn (rSPY+, Arbitrum).
    #: Added: 2026-12-02.
    #: Decision material: Borrows stablecoins against rSPY and invests them in bgBARB, which earns funding
    #: and basis spreads. The wrapper retains stock collateral exposure.
    #: Sources:
    #: - https://vaults.api.prod.ember.so/api/v2/vaults
    (42161, "0x61c3f46c46607c87bc118c7460471bf1a665ce0a"): {StrategyTag.arbitrage, StrategyTag.carry_trade, StrategyTag.funding_rate_arbitrage},
}


def get_strategy_tags(chain_id: int, vault_address: str) -> set[StrategyTag] | None:
    """Return a reviewed Ember deployment's investment strategy tags.

    :param chain_id: EVM chain ID of the vault.
    :param vault_address: Vault proxy address in any case.
    :return: Independent tag set, or ``None`` when no classification is available.
    """
    tags = CHAIN_STRATEGY_TAGS.get((chain_id, vault_address.lower()))
    return tags.copy() if tags is not None else None
