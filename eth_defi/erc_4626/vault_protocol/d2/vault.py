"""Read D2 Finance epoch state and build investor calls for open windows.

A D2 epoch is a vault-wide trading period. Funding and redemption windows
determine when an otherwise synchronous ERC-4626 transaction can settle.
:class:`D2HistoricalReader` samples the epoch alongside the vault price.
:class:`D2DepositManager` checks the live window and the investor's
eligibility before constructing a deposit or redemption.

HYPE++ also admits a public investor whose token balance is above a
threshold. If that token is the denomination asset, spending the whole
balance on entry would make the same investor ineligible to exit.
:meth:`D2DepositManager.fetch_denomination_balance_reserve` tells the
fork simulator how much extra to fund so both calls use the public route.
"""

import datetime
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Final, Literal

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract
from web3.exceptions import BadFunctionCallOutput, ContractLogicError

from eth_defi.abi import ZERO_ADDRESS_STR
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager, ERC4626DepositRequest, ERC4626RedemptionRequest
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.event_reader.conversion import convert_int256_bytes_to_int
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.token import fetch_erc20_details
from eth_defi.utils import from_unix_timestamp
from eth_defi.vault.base import (
    DEPOSIT_CLOSED_FUNDING_PHASE,
    REDEMPTION_CLOSED_FUNDS_CUSTODIED,
    VaultHistoricalRead,
    VaultHistoricalReader,
    VaultSpec,
    WithdrawalDelayType,
    WithdrawalPeriod,
    normalise_vault_description,
    normalise_vault_short_description,
)
from eth_defi.vault.deposit_redeem import DepositAcceptance, DepositAcceptanceStatus, VaultDepositManagerCapability, VaultFlowUnavailable, WhitelistingRequired

logger = logging.getLogger(__name__)

#: Verified non-proxy Arbitrum vault with no amount floor.
_REVIEWED_HYPE_SPEC: Final[VaultSpec] = VaultSpec(42161, HexAddress("0x75288264fdfea8ce68e6d852696ab1ce2f3e5004"))

#: First block containing the reviewed vault deployment.
_REVIEWED_HYPE_VAULT_BLOCK: Final[int] = 276_124_793


class D2DepositManager(ERC4626DepositManager):
    """D2 Finance epoch-gated ERC-4626 lifecycle with zero-price admission failure.

    D2 vaults are managed derivative-strategy vaults that cycle through
    offchain-scheduled *funding*, *trading* (epoch) and *withdrawal* phases.
    Onchain deposits and redemptions use the standard synchronous ERC-4626
    entry points, but they only succeed inside the correct phase. This manager
    keeps the plain ERC-4626 transaction construction of its parent while adding
    preflight phase gating and an explicit failure when D2 pricing is
    unavailable, so a caller sees an actionable :class:`VaultFlowUnavailable`
    instead of paying gas for a guaranteed revert or trusting a zero estimate.

    **Deposit process**

    Synchronous. The owner ``approve()``s the denomination token and
    :meth:`create_deposit_request` builds a single ERC-4626 ``deposit`` call
    (inherited construction), but only after :meth:`_assert_flow_open` confirms
    the vault is in its funding phase (``isFunding()``); otherwise it raises
    :class:`VaultFlowUnavailable` carrying the next funding open time.
    :meth:`estimate_deposit` overrides the parent: it first rejects a closed
    funding phase, then calls the standard ``previewDeposit``-based estimator,
    and finally raises :class:`ValueError` when the estimate is zero, because a
    zero share price means D2 pricing is undefined rather than that the deposit
    is free.

    **Redemption process**

    Synchronous. :meth:`create_redemption_request` builds a single ERC-4626
    ``redeem`` call (inherited construction) after :meth:`_assert_flow_open`
    confirms redemptions are open — D2 permits withdrawal only when funds are
    not custodied and no epoch is running (``notCustodiedAndNotDuringEpoch()``).
    A closed window raises :class:`VaultFlowUnavailable` with the next
    redemption open time.

    **Queues and settlement**

    No per-owner request queue: each ``deposit`` / ``redeem`` settles in its own
    transaction. The only gating is the vault-wide epoch phase, evaluated live
    from ``isFunding()`` and ``notCustodiedAndNotDuringEpoch()``. Custodied
    epochs, operator NAV changes and delayed withdrawals are outside this
    adapter and are not modelled as tickets.

    **Lockups and cooldowns**

    No per-owner cooldown, but capital is effectively locked for the trading
    epoch: :meth:`D2Vault.get_estimated_lock_up` reports the current epoch
    duration (``epoch_end - epoch_start``), which D2 documents as roughly
    30-60 days. Deposits made during funding are custodied through the following
    trading epoch and can only be redeemed once the vault returns to a
    not-custodied, not-in-epoch state.

    **Deposit eligibility**

    The historical ``onlyWhitelisted`` modifier also admits any account
    holding more than the public minimum balance of ``whitelistAsset``.
    The HYPE++ simulation keeps the required USDC in the investor's balance
    after the deposit so the same public account can redeem.

    **Anvil settlement (force_settle)**

    The standard ``deposit`` and ``redeem`` calls complete in their originating
    transaction, so the inherited :meth:`force_settle` needs no ticket.
    Both paths were exercised on the reviewed HYPE++ deployment during a
    funding window. The simulator preserves the observed custody and epoch
    state.
    """

    def fetch_denomination_balance_reserve(self, owner: HexAddress) -> int:
        f = self.vault.vault_contract.functions
        if not f.whitelisted(owner).call() and f.whitelistAsset().call().lower() == self.vault.denomination_token.address_lower:
            # Solidity uses a strict comparison on both deposit and redeem.
            return f.whitelistBalance().call() + 1
        return 0

    def estimate_deposit(
        self,
        owner: HexAddress | None,
        amount: Decimal,
        block_identifier: BlockIdentifier = "latest",
    ) -> Decimal:
        """Return an estimate or an actionable zero-price failure.

        :param owner:
            Deposit owner passed to the standard ERC-4626 estimator.
        :param amount:
            Decimal denomination amount.
        :param block_identifier:
            Block number or ``"latest"``.
        :return:
            Estimated decimal shares.
        :raise ValueError:
            If D2 pricing is undefined or the funding phase is closed.
        """
        closed_reason = self.vault.fetch_deposit_closed_reason()
        if closed_reason is not None:
            raise self.refuse_deposit(DepositAcceptanceStatus.closed, closed_reason, owner, detail="deposit_closed", protocol=D2_PROTOCOL_NAME, next_open=self.vault.fetch_deposit_next_open())
        estimate = super().estimate_deposit(owner, amount, block_identifier)
        if estimate <= 0:
            reason = f"D2 deposit estimate is zero for {amount} {self.vault.denomination_token.symbol}; pricing is unavailable"
            raise ValueError(reason)
        return estimate

    def _assert_flow_open(self, owner: HexAddress, direction: Literal["deposit", "redeem"]) -> None:
        """Reject a known closed D2 epoch before constructing a transaction."""
        if direction == "deposit":
            reason = self.vault.fetch_deposit_closed_reason()
            next_open = self.vault.fetch_deposit_next_open()
        else:
            reason = self.vault.fetch_redemption_closed_reason()
            next_open = self.vault.fetch_redemption_next_open()
        if reason is not None:
            raise VaultFlowUnavailable(
                reason,
                protocol=D2_PROTOCOL_NAME,
                vault_address=self.vault.address,
                caller=owner,
                direction=direction,
                phase="preflight",
                preflight_result="deposit_closed" if direction == "deposit" else "redemption_window_closed",
                next_open=next_open,
                deposit_acceptance=DepositAcceptance(DepositAcceptanceStatus.closed, "deposit_closed"),
            )

    def _assert_account_eligible(self, owner: HexAddress, direction: Literal["deposit", "redeem"]) -> None:
        """Enforce D2's account eligibility without conflating it with KYC.

        Mapping-only deployments use the shared whitelist preflight. Public
        deployments accept either mapping membership or an asset balance above
        the configured threshold and report an unmet threshold as a typed
        minimum condition.

        :param owner:
            Deposit controller or redemption owner to inspect.
        :param direction:
            Flow direction used in structured failure evidence.
        :raise VaultFlowUnavailable:
            If a public deployment's balance threshold is not met.
        :raise WhitelistingRequired:
            If a mapping-only deployment does not admit the account.
        """
        vault_contract = self.vault.vault_contract
        if vault_contract.functions.whitelisted(owner).call():
            return

        whitelist_asset = vault_contract.functions.whitelistAsset().call()
        if whitelist_asset.lower() == ZERO_ADDRESS_STR:
            raise WhitelistingRequired(
                f"Depositor {owner} is not whitelisted for D2 vault {self.vault.address} on chain {self.vault.chain_id}",
                protocol=D2_PROTOCOL_NAME,
                vault_address=self.vault.address,
                caller=owner,
                direction=direction,
                phase="preflight",
            )

        whitelist_balance = vault_contract.functions.whitelistBalance().call()
        eligibility_token = fetch_erc20_details(
            self.web3,
            whitelist_asset,
            chain_id=self.vault.chain_id,
            cause_diagnostics_message=f"D2 vault {self.vault.address} eligibility check",
        )
        available_balance = eligibility_token.fetch_raw_balance_of(owner)
        if available_balance > whitelist_balance:
            return

        minimum_balance = whitelist_balance + 1
        raise VaultFlowUnavailable(
            f"D2 account {owner} does not meet the public {eligibility_token.symbol} balance eligibility minimum",
            protocol=D2_PROTOCOL_NAME,
            vault_address=self.vault.address,
            caller=owner,
            asset_address=eligibility_token.address,
            direction=direction,
            phase="preflight",
            decoded_error="InsufficientEligibilityBalance",
            preflight_result="below_minimum",
            # An eligibility-token balance rule, reported with the legacy minimum code.
            deposit_acceptance=DepositAcceptance(DepositAcceptanceStatus.admission_rejected, "below_minimum"),
            available_raw_amount=available_balance,
            minimum_raw_amount=minimum_balance,
        )

    def create_deposit_request(  # noqa: PLR0917
        self,
        owner: HexAddress,
        to: HexAddress | None = None,
        amount: Decimal | None = None,
        raw_amount: int | None = None,
        check_max_deposit: bool = True,  # noqa: FBT001, FBT002
        check_enough_token: bool = True,  # noqa: FBT001, FBT002
    ) -> ERC4626DepositRequest:
        """Build a deposit only during D2's funding phase.

        Arguments match the inherited ERC-4626 request interface so existing
        positional callers remain compatible.

        :return:
            Standard synchronous deposit request.
        :raise VaultFlowUnavailable:
            If the current D2 epoch is not accepting deposits.
        """
        self._assert_flow_open(owner, "deposit")
        self._assert_account_eligible(owner, "deposit")
        return super().create_deposit_request(owner, to, amount, raw_amount, check_max_deposit, check_enough_token)

    def create_deposit_request_for_guard_validation(
        self,
        owner: HexAddress,
        raw_amount: int,
    ) -> ERC4626DepositRequest:
        """Build D2 deposit calldata while its funding epoch is closed.

        This narrow diagnostic exception bypasses D2's temporary funding window
        and denomination-token amount/balance checks so a caller can validate
        the exact manager-generated deposit call through GuardV0. D2's separate
        mapping-or-eligibility-asset admission check still applies. It intentionally does
        not construct or validate an ERC-20 approval, nor prove an
        approval-before-deposit sequence: those checks add no evidence to a
        standalone ``validateCall()`` policy check and remain normal live
        simulation responsibilities.

        :param owner:
            SimpleVaultV0/Safe address that would submit the D2 deposit.
        :param raw_amount:
            Raw D2 denomination-token amount from the rejected preflight.
        :return:
            One standard ERC-4626 deposit call for isolated GuardV0 validation.
        :raise VaultFlowUnavailable:
            If the owner does not meet a public eligibility-asset minimum.
        :raise WhitelistingRequired:
            If a mapping-only deployment does not admit the owner.
        """
        self._assert_anvil_guard_validation()
        self._assert_account_eligible(owner, "deposit")
        return ERC4626DepositManager.create_deposit_request(
            self,
            owner=owner,
            to=owner,
            raw_amount=raw_amount,
            check_max_deposit=False,
            check_enough_token=False,
        )

    def create_redemption_request(  # noqa: PLR0917
        self,
        owner: HexAddress,
        to: HexAddress | None = None,
        shares: Decimal | None = None,
        raw_shares: int | None = None,
        check_max_deposit: bool = True,  # noqa: FBT001, FBT002
        check_enough_token: bool = True,  # noqa: FBT001, FBT002
    ) -> ERC4626RedemptionRequest:
        """Build a redemption only during D2's withdrawal window.

        Arguments match the inherited ERC-4626 request interface so existing
        positional callers remain compatible.

        :return:
            Standard synchronous redemption request.
        :raise VaultFlowUnavailable:
            If the current D2 epoch is not accepting redemptions.
        """
        self._assert_flow_open(owner, "redeem")
        self._assert_account_eligible(owner, "redeem")
        return super().create_redemption_request(owner, to, shares, raw_shares, check_max_deposit, check_enough_token)


D2_PROTOCOL_NAME = "D2 Finance"
D2_STRATEGY_URL_TEMPLATE = "https://d2.finance/strategies/{address}"
D2_TEXAS_HEDGE_ADDRESS = "0x208f63a7f60c319597c05fa5ec67fde41839bad6"
D2_TEXAS_HEDGE_BLOG_URL = "https://medium.com/@D2.Finance/texas-hedge-epoch-2-elon-takes-us-to-space-x-fec66a354ad3"

#: GlobalMacro on Robinhood Chain, reviewed on 2026-11-05.
#: https://tradingstrategy.ai/vaults/globalmacro
#: https://robinhoodchain.blockscout.com/address/0x3a87f340c7aa52694c3dd806ba13d1b2ebf48dd8
D2_GLOBAL_MACRO_CHAIN_ID = 4663
D2_GLOBAL_MACRO_ADDRESS = HexAddress("0x3a87f340c7aa52694c3dd806ba13d1b2ebf48dd8")
D2_GLOBAL_MACRO_BLOG_URL = "https://medium.com/@D2.Finance/globalmacro-gm-vault-on-robinhood-take-from-the-markets-that-sleep-give-to-the-one-that-never-a66b2c62f300"
#: Official post; text checked through the mirror below because X refused access.
#: https://instalker.org/D2_Finance/status/2117815338616152350
D2_GLOBAL_MACRO_UPDATE_URL = "https://x.com/D2_Finance/status/2117815338616152350"

#: Maintained Markdown for this deployment only; historical claims are dated.
D2_GLOBAL_MACRO_DESCRIPTION = f"""#### Vault's trading strategy

Trades in equity indices, commodities and currencies are triggered by [moving-average signals]({D2_GLOBAL_MACRO_BLOG_URL}). Positions follow [momentum](https://tradingstrategy.ai/glossary/momentum) across trading sessions, with larger positions taken on stronger signals. Between signals, collateral earns lending interest in a Steakhouse portfolio on [Morpho](https://morpho.org/).

[Options](https://tradingstrategy.ai/glossary/options) are preferred when implied volatility is low relative to the expected move. Otherwise, directional exposure is taken through futures, including perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). **The options venue is undisclosed.**

Trading is overseen by [D2's investment team](https://docs.d2.finance/docs/vault-design). The frequency of signal updates and the scope for discretionary overrides are undisclosed. A [strategy update]({D2_GLOBAL_MACRO_UPDATE_URL}) covers the roadmap.

#### Risk and withdrawals

[Leverage](https://tradingstrategy.ai/glossary/leverage) magnifies losses. The **10% loss-limit policy per trading cycle** cannot guarantee an exit at that level or cap cumulative losses across cycles.

Funds may be held by the trader during the cycle. Withdrawals depend on their return even after the scheduled end date."""

#: The API name, never the secondary label or share-token name. The December
#: CLAV++ and d2Earn listings supplement the November API snapshot. See
#: docs/protocol-research/d2-vault-descriptions.md for evidence and coverage.
D2_VAULT_NAMES: dict[tuple[int, str], str] = {
    (1, "0x07dff4087b43c4a759f4fc69511c26d51929daf4"): "DRV++",
    (1, "0x09dfcf4731149582d163a763e7dd553ebc18852d"): "ftUSDC",
    (1, "0x1f7bae0549f9f0baf15d0d637900056bb9434c36"): "Debasement++",
    (1, "0x2406aacbdf8463176deb285adaa81768415b6c7e"): "HYPE++ Ethena",
    (1, "0x90a23c5cf9dd0897ced19de6a77a856c228b57c3"): "d2Earn",
    (1, "0xbedec0b5228f3f1b105dc0e2d309b10dc7803ba6"): "CLAV++",
    (10, "0x20833f2e96ab236d66d18a0064e1e8171b70e22e"): "Kimchi Corridor",
    (10, "0xafd240a8e564ad34663b6c42475027ed083088a2"): "Kimchi Premium",
    (999, "0x0f00008223b4d4c2c466b4456df1d483743cbd60"): "HGB",
    (999, "0x140e81f8c033c0705036e55be2f2fbce43e4595c"): "dgnHYPE++",
    (999, "0x195eb4d088f222c982282b5dd495e76dba4bc7d1"): "Alpha Strategies",
    (999, "0x208f63a7f60c319597c05fa5ec67fde41839bad6"): "texasHedge",
    (999, "0x3ebb11ba6a5b61c04d1a703ea10728d519945440"): "d2HYPE",
    (999, "0x4de611ed46aaf54a6850f97542ce7a58e7c8d0fe"): "hKRAKEN",
    (999, "0x6bf9345b5d6b27b5cbf2e463dc5e0b2afcedc21c"): "dgnVengeance",
    (999, "0x7410e69958a8ece2a51c231c8528513d4d668c7a"): "USDT0 hRWA",
    (999, "0x7da637df83778704464208f092dbdbf9f386df96"): "Hype EVM++",
    (999, "0x8ef30c5ce9a460bfae82f1f039f7c5e5427d7018"): "hSOL",
    (999, "0xade27c7dec9211973278876f3819aedc28cd50ca"): "USDT0 Hyperliquid-RWA Strategies",
    (999, "0xf44f49e6577b3934f981c6f0629d15154d2606e6"): "hXXI BTC",
    (1116, "0xa6c99234ebcda225ef32cefb8472363e09a51aea"): "CoreSolvBTC Covered Call",
    (4663, "0x3a87f340c7aa52694c3dd806ba13d1b2ebf48dd8"): "Global Macro",
    (8453, "0x2406aacbdf8463176deb285adaa81768415b6c7e"): "Alpha Strategies",
    (8453, "0x6c05a7d2c24b48fc3c615d294fec2eb068548897"): "dgnBTC v2",
    (8453, "0xafd240a8e564ad34663b6c42475027ed083088a2"): "Hot7",
    (42161, "0x0178b56fea3d7b5b9f9e0cdad486522de948730f"): "HyperBera.weETH",
    (42161, "0x0f76de33a3679a6065d14780618b54584a3907d4"): "dgnETH v2",
    (42161, "0x1176c3760af6a1dbaa5bbd0cc6cda8a2ed6b785e"): "GTxD2",
    (42161, "0x183424d5ae5ec9fd486634bc566d0f75ad9c9109"): "LYRA++",
    (42161, "0x195a9e0f29f96d4ab2139ee1272380a4aa352890"): "d2ETH",
    (42161, "0x23f556f4df7a263ce68ee29659aa4ea632a6a5bc"): "VERTEXMOBY++",
    (42161, "0x27d22eb71f00495eccc89bb02c2b68e6988c6a42"): "ETH++",
    (42161, "0x291344fbaac4fe14632061e4c336fe3b94c52320"): "ARB++",
    (42161, "0x34f0fdd80a51dfd8ba42343c20f89217280d760e"): "Dewhales v2",
    (42161, "0x36b1939adf539a4ac94b57dbad32faecd5bcf4d0"): "PlsDAO++ v2",
    (42161, "0x5b49d7fae00de64779ddcd6b067c8eb046bd9a0b"): "GEARPENDLE++",
    (42161, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004"): "Alpha Strategies",
    (42161, "0x80c403807b1032d7cb19b6d612ce23f05a213d36"): "renzoSilo++",
    (42161, "0x907a9f69061736ad82811cccd6add9dc4a2352a9"): "wHLP",
    (42161, "0x999a57ae7694298126a5db2e44f778ca486b14fc"): "xD2e",
    (42161, "0x9aa9bd7b032e527b0820c85cee89093dc33df8bd"): "dgnLYRA",
    (42161, "0xab2743a3a2e06d457368e901f5f927f271fa1374"): "GMX++",
    (42161, "0xac75f0c46723432a2303f2a7c7769535a179ed56"): "wHYPE",
    (42161, "0xb0730aa7d6e880f901b5d71a971096db56895a0f"): "iARB",
    (42161, "0xc027ec28f76d92d4124fcbffcf6b25137a84968c"): "HyperBera",
    (42161, "0xd1d64daeed7504ef3eb056aa2d973bd064843a84"): "d2USDC v2",
    (42161, "0xeb3194d69201b04729f1a618d95519cdae24d6c0"): "Test",
    (42161, "0xfddd73ecd0d0d75e902a567811a70e167a262fab"): "HyperTRUMP",
    (80094, "0x2b8d0420996a2753ef21c25c94eae9fc0c0aed1e"): "Kodiak++",
    (80094, "0x36b933554782b108bb9962ac00c498acbceb706d"): "HyperBERA.USDC",
    (80094, "0xace42f7e3f4672607897bf1951468031f0214359"): "hBERA",
    (80094, "0xbe75c8a7e58c7901d2e128dc8d3b6de2481f1f79"): "dgnBeraland",
    (80094, "0xbf075980792f8cc89dfb74b553acf6750a7e941b"): "dgnUpside",
    (80094, "0xc4fee8c68293a63241b64e5a2ef07fcf89005dd3"): "dgnOOGA",
    (80094, "0xcd18006cc69c6d5fa4fd4eaf99910b58464fa3ae"): "2xBERA",
    (80094, "0xf650ba4303ce164e1f6b215d4cbb5e212d307056"): "HyperEuler",
}

#: Omit products without an evidenced strategy, including bespoke mandates
#: where the only information supplied is the type of client.
D2_VAULT_SHORT_DESCRIPTIONS: dict[tuple[int, str], str] = {
    (1, "0x07dff4087b43c4a759f4fc69511c26d51929daf4"): "Options and futures relative value on Derive and Hyperliquid with lending income",
    (1, "0x09dfcf4731149582d163a763e7dd553ebc18852d"): "Fixed-rate lending to the HYPE++ trading portfolio",
    (1, "0x1f7bae0549f9f0baf15d0d637900056bb9434c36"): "Long gold, long bitcoin calls, short gold puts and short Strategy shares",
    (1, "0x2406aacbdf8463176deb285adaa81768415b6c7e"): "Volatility and funding arbitrage with Derive options and Hyperliquid perpetual futures",
    (1, "0x90a23c5cf9dd0897ced19de6a77a856c228b57c3"): "Fixed-term lending to D2 Finance's multi-strategy fund",
    (1, "0xbedec0b5228f3f1b105dc0e2d309b10dc7803ba6"): "Bitcoin risk reversals with a short perpetual futures hedge on Hyperliquid",
    (10, "0x20833f2e96ab236d66d18a0064e1e8171b70e22e"): "Long bitcoin volatility and short Korean equity volatility through a spread swap",
    (10, "0xafd240a8e564ad34663b6c42475027ed083088a2"): "Short Korean stock-market volatility through a KOSPI 200 realised volatility swap",
    (999, "0x0f00008223b4d4c2c466b4456df1d483743cbd60"): "HYPE-backed borrowing for gold and bitcoin exposure with basket options",
    (999, "0x140e81f8c033c0705036e55be2f2fbce43e4595c"): "Leveraged carry on HYPE++ principal tokens on Pendle",
    (999, "0x195eb4d088f222c982282b5dd495e76dba4bc7d1"): "Volatility and funding arbitrage with Derive options and Hyperliquid perpetual futures",
    (999, "0x208f63a7f60c319597c05fa5ec67fde41839bad6"): "Discretionary equity options around year-end selling and Anthropic share unlocks",
    (999, "0x3ebb11ba6a5b61c04d1a703ea10728d519945440"): "Weekly covered calls, volatility arbitrage and dynamic delta hedging on HYPE",
    (999, "0x4de611ed46aaf54a6850f97542ce7a58e7c8d0fe"): "Covered calls on tokenised Kraken equity claims",
    (999, "0x6bf9345b5d6b27b5cbf2e463dc5e0b2afcedc21c"): "Leveraged ether exposure through out-of-the-money calls",
    (999, "0x7410e69958a8ece2a51c231c8528513d4d668c7a"): "S&P 500 options, lending on Felix and Hyperlend and liquidity provision on Hyperswap",
    (999, "0x8ef30c5ce9a460bfae82f1f039f7c5e5427d7018"): "Short SOL puts with premium reinvestment in funding arbitrage and hRWA",
    (999, "0xade27c7dec9211973278876f3819aedc28cd50ca"): "S&P 500 options, lending on Felix and Hyperlend and liquidity provision on Hyperswap",
    (999, "0xf44f49e6577b3934f981c6f0629d15154d2606e6"): "Bitcoin covered calls, volatility arbitrage and cross-venue basis trading",
    (1116, "0xa6c99234ebcda225ef32cefb8472363e09a51aea"): "Systematic covered calls backed by SolvBTC",
    (4663, "0x3a87f340c7aa52694c3dd806ba13d1b2ebf48dd8"): "Systematic momentum in equity indices, commodities and currencies through options and Hyperliquid perpetual futures",
    (8453, "0x2406aacbdf8463176deb285adaa81768415b6c7e"): "Volatility and funding arbitrage with Derive options and Hyperliquid perpetual futures",
    (8453, "0x6c05a7d2c24b48fc3c615d294fec2eb068548897"): "Leveraged bitcoin upside through options on Derive and D2's internal market",
    (8453, "0xafd240a8e564ad34663b6c42475027ed083088a2"): "Monthly momentum basket of seven US stocks via Hyperliquid futures and equity options",
    (42161, "0x0178b56fea3d7b5b9f9e0cdad486522de948730f"): "Long ether exposure with Hyperliquid liquidity provision and Derive trading",
    (42161, "0x0f76de33a3679a6065d14780618b54584a3907d4"): "Leveraged long ether derivatives with downside protection",
    (42161, "0x1176c3760af6a1dbaa5bbd0cc6cda8a2ed6b785e"): "On-demand time-weighted execution of large orders",
    (42161, "0x195a9e0f29f96d4ab2139ee1272380a4aa352890"): "Ether-backed borrowing to finance an allocation to ETH++",
    (42161, "0x27d22eb71f00495eccc89bb02c2b68e6988c6a42"): "Ether volatility and funding arbitrage with delta hedges on Hyperliquid and GMX",
    (42161, "0x291344fbaac4fe14632061e4c336fe3b94c52320"): "Partial directional exposure to Arbitrum's ARB token",
    (42161, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004"): "Volatility and funding arbitrage with Derive options and Hyperliquid perpetual futures",
    (42161, "0x907a9f69061736ad82811cccd6add9dc4a2352a9"): "Leveraged liquidity provision in Hyperliquid's HLP market-making pool",
    (42161, "0x999a57ae7694298126a5db2e44f778ca486b14fc"): "Transferable xD2 holdings with protocol rewards",
    (42161, "0xab2743a3a2e06d457368e901f5f927f271fa1374"): "GMX-backed borrowing on Silo and Dolomite for liquidity provision and derivatives trading",
    (42161, "0xac75f0c46723432a2303f2a7c7769535a179ed56"): "Wrapped HYPE exposure with reward points",
    (42161, "0xb0730aa7d6e880f901b5d71a971096db56895a0f"): "Partial directional exposure to Arbitrum's ARB token",
    (42161, "0xc027ec28f76d92d4124fcbffcf6b25137a84968c"): "Long bitcoin exposure with Hyperliquid liquidity provision and Derive trading",
    (42161, "0xd1d64daeed7504ef3eb056aa2d973bd064843a84"): "Funding and cross-market arbitrage with dynamic hedging on GMX",
    (42161, "0xfddd73ecd0d0d75e902a567811a70e167a262fab"): "Event-driven TRUMP volatility and funding trades with HyperBera.weETH exposure",
    (80094, "0x2b8d0420996a2753ef21c25c94eae9fc0c0aed1e"): "Leveraged liquidity provision on Kodiak with options hedges",
    (80094, "0x36b933554782b108bb9962ac00c498acbceb706d"): "Market-neutral options and funding trades with Berachain liquidity incentives",
    (80094, "0xace42f7e3f4672607897bf1951468031f0214359"): "Long BERA against short positions in other blockchain tokens on Hyperliquid",
    (80094, "0xbe75c8a7e58c7901d2e128dc8d3b6de2481f1f79"): "Long BERA options for leveraged upside exposure",
    (80094, "0xbf075980792f8cc89dfb74b553acf6750a7e941b"): "Automated long options on bitcoin, ether and BERA with liquidity rewards",
    (80094, "0xc4fee8c68293a63241b64e5a2ef07fcf89005dd3"): "OOGA exposure with Kodiak liquidity provision and lending on Dolomite",
    (80094, "0xcd18006cc69c6d5fa4fd4eaf99910b58464fa3ae"): "Leveraged BERA staking with Hyperliquid futures and a downside hedge",
    (80094, "0xf650ba4303ce164e1f6b215d4cbb5e212d307056"): "Leveraged lending on Euler, Kodiak liquidity provision and Hyperliquid funding arbitrage",
}

D2_ALPHA_DESCRIPTION = """#### Vault's trading strategy

[Volatility and relative value trades](https://medium.com/@D2.Finance/hype-strategy-faq-654bc8d0efc9) combine [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/) with perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). Returns come from repricing of volatility, cross-venue convergence and [funding](https://tradingstrategy.ai/glossary/funding-rate).

The [shared portfolio](https://medium.com/@D2.Finance/31-positive-months-later-d2s-alpha-strategies-hype-expands-its-mandate-to-tradfi-falconx-02de2f1d1276) covers bitcoin, ether and HYPE, as well as listed equities and equity options. The exchanges for the listed trades are undisclosed.

[Flowdesk](https://www.flowdesk.co/) and [Hyperdelta](https://hyperdelta.com/) are [options counterparties](https://medium.com/@D2.Finance/hype-base-institutional-grade-defi-bdce160e66b6). Portfolio exposures are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design) with rule-based hedges and discretionary positioning around events. The hedge adjustment frequency is undisclosed."""

D2_HRWA_DESCRIPTION = """#### Vault's trading strategy

[S&P 500 options trades](https://medium.com/@D2.Finance/introducing-usdt0-hrwa-the-ultimate-stablecoin-yield-engine-on-hyperevm-f7e8b58068db) target differences in [volatility](https://tradingstrategy.ai/glossary/volatility) pricing alongside lending interest from [Felix](https://www.usefelix.xyz/) and [Hyperlend](https://hyperlend.finance/). The options venue is undisclosed.

Additional income comes from trading fees on [Hyperswap](https://hyperswap.exchange/) and [staking](https://tradingstrategy.ai/glossary/staking) through [Kinetiq](https://kinetiq.xyz/). The allocation is managed by [D2's investment team](https://docs.d2.finance/docs/vault-design) without a published rebalancing rule."""

D2_ARB_DESCRIPTION = """#### Vault's trading strategy

Part of the portfolio remains exposed to [ARB](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc), the governance token of Arbitrum. The instruments and venues for generating additional income are undisclosed."""

#: Reviewed trading mandates by deployment. Address alone is ambiguous.
D2_VAULT_DESCRIPTIONS: dict[tuple[int, str], str] = {
    # DRV++
    (1, "0x07dff4087b43c4a759f4fc69511c26d51929daf4"): """#### Vault's trading strategy

[Relative value trades](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) pair [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/) with futures on [Hyperliquid](https://hyperliquid.xyz/). Returns depend on convergence between the two markets and interest on collateral.

The original allocation included lending on [Aave](https://aave.com/), [principal tokens](https://tradingstrategy.ai/glossary/principal-token) on [Pendle](https://pendle.finance/) redeemable at maturity and a yield-bearing token from [Ethena](https://ethena.fi/). Position sizes are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design), with no published entry thresholds or rebalance schedule.""",
    # ftUSDC
    (1, "0x09dfcf4731149582d163a763e7dd553ebc18852d"): """#### Vault's trading strategy

[Fixed-rate loans](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) provide collateral for HYPE++ derivatives trades. Drawdowns are at the discretion of [D2's investment team](https://docs.d2.finance/docs/vault-design) as trading opportunities arise. Trading losses can impair repayment even though the interest rate is fixed.""",
    # Debasement++
    (1, "0x1f7bae0549f9f0baf15d0d637900056bb9434c36"): """#### Vault's trading strategy

The [four-leg trade](https://medium.com/@D2.Finance/debasement-do-not-fade-the-money-printer-8f39a12eb777) combines gold held through the gold-backed token XAUT, short puts on the SPDR Gold Shares fund, long bitcoin calls and a short position in Strategy shares. Returns depend on gold and bitcoin appreciation, put premiums and a narrowing of the share price premium over the company's bitcoin holdings.

Exposure is adjusted by [D2's investment team](https://docs.d2.finance/docs/vault-design) within a target range using [options](https://tradingstrategy.ai/glossary/options) prices and the share premium. Execution venues and the adjustment schedule are undisclosed. A fall in gold can generate losses on both the gold holding and the short puts.""",
    # HYPE++ Ethena
    (1, "0x2406aacbdf8463176deb285adaa81768415b6c7e"): """#### Vault's trading strategy

[Volatility and relative value trades](https://medium.com/@D2.Finance/hype-strategy-faq-654bc8d0efc9) combine [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/) with perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). Returns come from repricing of volatility, cross-venue convergence and [funding](https://tradingstrategy.ai/glossary/funding-rate).

[Flowdesk](https://www.flowdesk.co/) and [Hyperdelta](https://hyperdelta.com/) are [options counterparties](https://medium.com/@D2.Finance/hype-base-institutional-grade-defi-bdce160e66b6). Portfolio exposures are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design) with rule-based hedges and discretionary positioning around events. The hedge adjustment frequency is undisclosed.""",
    # d2Earn
    (1, "0x90a23c5cf9dd0897ced19de6a77a856c228b57c3"): """#### Vault's trading strategy

Interest accrues on [fixed-term loans](https://tradingstrategy.ai/vaults/d2earn) to D2 Finance for its multi-strategy fund. Repayment depends on the borrower's ability to return the principal and interest. The allocation of borrowed funds across individual trades and venues is undisclosed.""",
    # CLAV++
    (1, "0xbedec0b5228f3f1b105dc0e2d309b10dc7803ba6"): """#### Vault's trading strategy

[Bitcoin risk reversals](https://medium.com/@D2.Finance/clav-short-fear-maxxing-35febe050881) across four expiries pair short puts with long calls. Put premiums fund the calls and leave a net credit. A short perpetual futures hedge on [Hyperliquid](https://hyperliquid.xyz/) reduces initial exposure and is bought back as bitcoin rallies.

Strikes are selected at the discretion of D2's trading team. [Options](https://tradingstrategy.ai/glossary/options) are routed to [FalconX](https://www.falconx.io/), [Flowdesk](https://www.flowdesk.co/), [Derive](https://www.derive.xyz/) or [Deribit](https://www.deribit.com/) for the best available price.

The puts are backed by WTGXX, a tokenised government money market fund from [WisdomTree](https://www.wisdomtreeprime.com/). Interest goes to Alpha Strategies in exchange for posting margin. **A fall in bitcoin to zero could wipe out the deposit.**""",
    # Kimchi Corridor
    (10, "0x20833f2e96ab236d66d18a0064e1e8171b70e22e"): """#### Vault's trading strategy

The [volatility spread swap](https://medium.com/@D2.Finance/texas-hedge-got-twins-kimchi-premium-and-the-ibit-ewy-volatility-corridor-e88c72b03ec0) paired long realised [volatility](https://tradingstrategy.ai/glossary/volatility) on IBIT, a bitcoin fund, with short realised volatility on EWY, a Korean equity fund. Gains accrued when the Korean volatility premium fell below the strike.

The swap was matched with HYPE++ through D2's internal Central Book and held to expiry without discretionary rebalancing. The strike was fixed using Bloomberg prices. The contractual loss limit applied at settlement and excluded counterparty failure.""",
    # Kimchi Premium
    (10, "0xafd240a8e564ad34663b6c42475027ed083088a2"): """#### Vault's trading strategy

A [KOSPI 200 volatility swap](https://medium.com/@D2.Finance/texas-hedge-got-twins-kimchi-premium-and-the-ibit-ewy-volatility-corridor-e88c72b03ec0) provided [short volatility](https://tradingstrategy.ai/glossary/short-volatility) exposure to Korean equities. Realised volatility below the strike generated a gain and volatility above it generated a loss.

Terms were fixed using Bloomberg prices and the swap was matched with HYPE++ through D2's internal Central Book. The position was held to expiry without discretionary rebalancing. The contractual loss limit applied at settlement and excluded counterparty failure.""",
    # HGB
    (999, "0x0f00008223b4d4c2c466b4456df1d483743cbd60"): """#### Vault's trading strategy

Under the [investment mandate](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc), HYPE serves as [collateral](https://tradingstrategy.ai/glossary/collateral) for borrowing to finance gold and bitcoin exposure. Basket [options](https://tradingstrategy.ai/glossary/options) give exposure to the combined moves of several assets.

Allocations are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design). The lender, options venue and rebalancing rules are undisclosed. Falling HYPE prices can trigger [liquidation](https://tradingstrategy.ai/glossary/liquidation) even if gold and bitcoin appreciate.""",
    # dgnHYPE++
    (999, "0x140e81f8c033c0705036e55be2f2fbce43e4595c"): """#### Vault's trading strategy

Stablecoins borrowed against HYPE fund [purchases](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) of HYPE++ [principal tokens](https://tradingstrategy.ai/glossary/principal-token) on [Pendle](https://pendle.finance/). These tokens represent claims on the underlying portfolio at maturity.

Purchases are made by [D2's investment team](https://docs.d2.finance/docs/vault-design) when the discount is attractive relative to funding costs. The lending venue and entry threshold are undisclosed. Borrowing costs or losses in HYPE++ can erase the discount.""",
    # Alpha Strategies
    (999, "0x195eb4d088f222c982282b5dd495e76dba4bc7d1"): D2_ALPHA_DESCRIPTION,
    # texasHedge
    (999, "0x208f63a7f60c319597c05fa5ec67fde41839bad6"): """#### Vault's trading strategy

The [December 2026 positions](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) combine call spreads on US shares sold off at year end with [options](https://tradingstrategy.ai/glossary/options) around scheduled Anthropic share unlocks. Gains depend on a rebound in the selected shares and the size of the moves around each unlock.

The call spreads are matched with the related Hot7 portfolio through D2's internal Central Book. The Anthropic options venue is undisclosed. Trades are selected at the discretion of [D2's investment team](https://docs.d2.finance/docs/vault-design) for each cycle.

The [June 2026 positions](https://medium.com/@D2.Finance/texas-hedge-epoch-2-elon-takes-us-to-space-x-fec66a354ad3) combined a loan from HYPE++ for SpaceX exposure with equity and index options. **The entire deposit can be lost.**""",
    # d2HYPE
    (999, "0x3ebb11ba6a5b61c04d1a703ea10728d519945440"): """#### Vault's trading strategy

[Weekly covered calls](https://medium.com/@D2.Finance/d2hype-turn-hype-volatility-into-20-apr-yield-b570d72a4ec0) on HYPE earn premiums in exchange for upside above the strike. Relative value trades target differences in [volatility](https://tradingstrategy.ai/glossary/volatility) across strikes, with protective puts sourced through dealers including [Flowdesk](https://www.flowdesk.co/).

[Delta hedges](https://tradingstrategy.ai/glossary/delta-hedged) are adjusted using market prices and onchain signals. Execution is algorithmic under [D2's investment team](https://docs.d2.finance/docs/vault-design), with undisclosed signal thresholds and hedge frequency. Idle capital can earn lending interest on [HypurrFi](https://hypurrfi.com/) when rates are attractive.""",
    # hKRAKEN
    (999, "0x4de611ed46aaf54a6850f97542ce7a58e7c8d0fe"): """#### Vault's trading strategy

[Calls on Kraken shares](https://medium.com/@D2.Finance/introducing-hkraken-pioneering-tokenized-pre-ipo-options-6292f2f3d03c) are sold to HYPE++ against tokenised claims on the shares. Premiums are paid in dgnUpside, a separate portfolio of cryptoasset [options](https://tradingstrategy.ai/glossary/options).

Trades are matched internally through D2 contracts. Strike selection and rollover timing are undisclosed. A fall in the value of dgnUpside can reduce the premium income even if the calls expire worthless.""",
    # dgnVengeance
    (999, "0x6bf9345b5d6b27b5cbf2e463dc5e0b2afcedc21c"): """#### Vault's trading strategy

Ether collateral funded [out-of-the-money calls](https://medium.com/@D2.Finance/dgnvengeance-dgnupsides-last-dance-969739fb2325) when implied [volatility](https://tradingstrategy.ai/glossary/volatility) was low relative to historical levels and technology share options. Returns depended on an ether rally large enough to recover the premium.

The calls were selected by [D2's investment team](https://docs.d2.finance/docs/vault-design) for the November 2026 expiry. The execution venue was undisclosed. The loss limit on the scheduled payoff excluded counterparty failure.""",
    # USDT0 hRWA
    (999, "0x7410e69958a8ece2a51c231c8528513d4d668c7a"): D2_HRWA_DESCRIPTION,
    # hSOL
    (999, "0x8ef30c5ce9a460bfae82f1f039f7c5e5427d7018"): """#### Vault's trading strategy

[SOL puts](https://medium.com/@D2.Finance/introducing-hsol-20-apr-target-on-sol-with-hyperliquid-5b10672f6369) are sold to HYPE++ through an internal arrangement. Premiums are allocated to [funding](https://tradingstrategy.ai/glossary/funding-rate) arbitrage or hRWA, a portfolio combining lending and traditional market derivatives.

Positions are selected by [D2's investment team](https://docs.d2.finance/docs/vault-design). [Hyperliquid](https://hyperliquid.xyz/) provides access to the underlying market, but the venues for the funding trades and the allocation triggers are undisclosed. A sharp fall in SOL can produce losses well beyond the premiums.""",
    # USDT0 Hyperliquid-RWA Strategies
    (999, "0xade27c7dec9211973278876f3819aedc28cd50ca"): D2_HRWA_DESCRIPTION,
    # hXXI BTC
    (999, "0xf44f49e6577b3934f981c6f0629d15154d2606e6"): """#### Vault's trading strategy

[Covered calls and relative value trades](https://medium.com/@D2.Finance/introducing-hyperliquid-xxi-hxxi-the-future-of-bitcoin-accumulation-on-chain-499c488e67ca) target option premiums, differences in implied [volatility](https://tradingstrategy.ai/glossary/volatility) across strikes and expiries, and price convergence across bitcoin markets. [Funding](https://tradingstrategy.ai/glossary/funding-rate) on futures can also add to bitcoin holdings.

Exposure is dynamically hedged against other D2 portfolios by [D2's investment team](https://docs.d2.finance/docs/vault-design). The external options and futures venues and hedge triggers are undisclosed. Short calls can limit gains in a rally.""",
    # CoreSolvBTC Covered Call
    (1116, "0xa6c99234ebcda225ef32cefb8472363e09a51aea"): """#### Vault's trading strategy

[Synthetic bitcoin calls](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) are sold against SolvBTC, a token backed by bitcoin. Premiums supplement the bitcoin holding while gains above the strike accrue to the call buyer.

Sales follow rules set by [D2's investment team](https://docs.d2.finance/docs/vault-design) and combine resting [options](https://tradingstrategy.ai/glossary/options) orders with purchases by other D2 portfolios. The external venues, strike rules and sale schedule are undisclosed.""",
    # Global Macro
    (4663, "0x3a87f340c7aa52694c3dd806ba13d1b2ebf48dd8"): D2_GLOBAL_MACRO_DESCRIPTION,
    # Alpha Strategies
    (8453, "0x2406aacbdf8463176deb285adaa81768415b6c7e"): """#### Vault's trading strategy

[Volatility and relative value trades](https://medium.com/@D2.Finance/hype-strategy-faq-654bc8d0efc9) combine [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/) with perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). Returns come from repricing of volatility, cross-venue convergence and [funding](https://tradingstrategy.ai/glossary/funding-rate).

The [shared portfolio](https://medium.com/@D2.Finance/31-positive-months-later-d2s-alpha-strategies-hype-expands-its-mandate-to-tradfi-falconx-02de2f1d1276) covers bitcoin, ether and HYPE, as well as listed equities and equity options. The exchanges for the listed trades are undisclosed. Collateral is also allocated to [Aave](https://aave.com/) and [ether.fi](https://www.ether.fi/).

[Flowdesk](https://www.flowdesk.co/) and [Hyperdelta](https://hyperdelta.com/) are [options counterparties](https://medium.com/@D2.Finance/hype-base-institutional-grade-defi-bdce160e66b6). Portfolio exposures are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design) with rule-based hedges and discretionary positioning around events. The hedge adjustment frequency is undisclosed.""",
    # dgnBTC v2
    (8453, "0x6c05a7d2c24b48fc3c615d294fec2eb068548897"): """#### Vault's trading strategy

[Bitcoin derivatives](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) increased exposure to rallies while limiting downside through a protective position. A [completed cycle](https://medium.com/@D2.Finance/hype-base-institutional-grade-defi-bdce160e66b6) combined [options](https://tradingstrategy.ai/glossary/options) on [Derive](https://www.derive.xyz/) with options matched internally by D2. The hedge rules and current venue allocation are undisclosed.""",
    # Hot7
    (8453, "0xafd240a8e564ad34663b6c42475027ed083088a2"): """#### Vault's trading strategy

At monthly expiry, [seven US stocks](https://medium.com/@D2.Finance/hot7-structured-products-rwas-are-boring-d2-brings-the-spice-7b8d14dcd662) are selected by [momentum](https://tradingstrategy.ai/glossary/momentum) from shares with both listed options and perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). The futures basket is equally weighted at each reset and held between resets.

Call spreads sold on the selected shares finance a protective put spread on the S&P 500. The [options](https://tradingstrategy.ai/glossary/options) are matched with HYPE++ through D2's internal Central Book. Losses on individual stocks can exceed the index hedge.

The initial collateral allocation earned interest on [Aave](https://aave.com/). The lending venue is reviewed at each reset by [D2's investment team](https://docs.d2.finance/docs/vault-design).""",
    # HyperBera.weETH
    (42161, "0x0178b56fea3d7b5b9f9e0cdad486522de948730f"): """#### Vault's trading strategy

The [original allocation](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) combined ether exposure with a stake in HLP, the market-making pool on [Hyperliquid](https://hyperliquid.xyz/). Returns depended on the pool's trading results, positions on [Derive](https://www.derive.xyz/) and liquidity incentives from Berachain's Boyco launch programme.

Allocations were managed by [D2's investment team](https://docs.d2.finance/docs/vault-design). The specific Derive instruments and rebalancing triggers were undisclosed.""",
    # dgnETH v2
    (42161, "0x0f76de33a3679a6065d14780618b54584a3907d4"): """#### Vault's trading strategy

[Long ether derivatives](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) increase participation in rallies through [leverage](https://tradingstrategy.ai/glossary/leverage). A protective position is intended to reduce exposure as ether falls. The hedge structure, adjustment triggers and trading venues are undisclosed.""",
    # GTxD2
    (42161, "0x1176c3760af6a1dbaa5bbd0cc6cda8a2ed6b785e"): """#### Vault's trading strategy

Large orders are split into smaller trades over a specified period to target the [time-weighted average price](https://tradingstrategy.ai/glossary/twap). The [execution service](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) covers order placement on request, with no separate yield component. Trading venues and order intervals are undisclosed.""",
    # d2ETH
    (42161, "0x195a9e0f29f96d4ab2139ee1272380a4aa352890"): """#### Vault's trading strategy

A portion of [loans secured by ether](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) is invested in ETH++, a derivatives portfolio trading volatility and funding spreads. Gains depend on trading returns exceeding borrowing costs while the collateral remains exposed to ether.

Borrowing and hedges are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design). The lender and hedge triggers are undisclosed. Falling ether prices can trigger [liquidation](https://tradingstrategy.ai/glossary/liquidation).""",
    # ETH++
    (42161, "0x27d22eb71f00495eccc89bb02c2b68e6988c6a42"): """#### Vault's trading strategy

[Volatility arbitrage](https://medium.com/@D2.Finance/d2-finance-eth-market-launching-on-camelot-5e420cff0181) in ether and other cryptoasset derivatives is combined with [funding](https://tradingstrategy.ai/glossary/funding-rate) arbitrage. Positions are [delta hedged](https://tradingstrategy.ai/glossary/delta-hedged) on [Hyperliquid](https://hyperliquid.xyz/) and [GMX](https://gmx.io/) under the [trading mandate](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc).

Hedges are adjusted by [D2's investment team](https://docs.d2.finance/docs/vault-design) as exposure changes. The execution venues for the initial derivatives trades and the hedge thresholds are undisclosed.""",
    # ARB++
    (42161, "0x291344fbaac4fe14632061e4c336fe3b94c52320"): D2_ARB_DESCRIPTION,
    # Alpha Strategies
    (42161, "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004"): D2_ALPHA_DESCRIPTION,
    # wHLP
    (42161, "0x907a9f69061736ad82811cccd6add9dc4a2352a9"): """#### Vault's trading strategy

[Borrowed capital](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) increases the allocation to HLP, the market-making pool on [Hyperliquid](https://hyperliquid.xyz/). Trading profits and fees accrue to depositors after financing costs.

[Leverage](https://tradingstrategy.ai/glossary/leverage) amplifies losses when the pool loses money. The lending venue and rules for adjusting debt are undisclosed.""",
    # xD2e
    (42161, "0x999a57ae7694298126a5db2e44f778ca486b14fc"): """#### Vault's trading strategy

The [transferable form of xD2](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) provides access to protocol rewards. The value of the holding depends on the token price and the rewards distributed to holders.""",
    # GMX++
    (42161, "0xab2743a3a2e06d457368e901f5f927f271fa1374"): """#### Vault's trading strategy

GMX tokens serve as [collateral](https://tradingstrategy.ai/glossary/collateral) on [Silo](https://www.silo.finance/) and [Dolomite](https://dolomite.io/). The [borrowed funds](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) finance liquidity provision on [GMX](https://gmx.io/) and an allocation to ETH++, a portfolio trading volatility and funding spreads.

Allocations are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design). The futures venue for hedging GMX and the rebalance rules are undisclosed. A fall in GMX can trigger [liquidation](https://tradingstrategy.ai/glossary/liquidation) of the collateral.""",
    # wHYPE
    (42161, "0xac75f0c46723432a2303f2a7c7769535a179ed56"): """#### Vault's trading strategy

[Wrapped HYPE](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) is a transferable claim whose value tracks HYPE. Reward points accrue alongside that exposure without a specified cash entitlement.""",
    # iARB
    (42161, "0xb0730aa7d6e880f901b5d71a971096db56895a0f"): D2_ARB_DESCRIPTION,
    # HyperBera
    (42161, "0xc027ec28f76d92d4124fcbffcf6b25137a84968c"): """#### Vault's trading strategy

The [original allocation](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) combined bitcoin exposure with a stake in HLP, the market-making pool on [Hyperliquid](https://hyperliquid.xyz/). Returns depended on the pool's trading results, positions on [Derive](https://www.derive.xyz/) and liquidity incentives from Berachain's Boyco launch programme.

Allocations were managed by [D2's investment team](https://docs.d2.finance/docs/vault-design). The specific Derive instruments and rebalancing triggers were undisclosed.""",
    # d2USDC v2
    (42161, "0xd1d64daeed7504ef3eb056aa2d973bd064843a84"): """#### Vault's trading strategy

[Cross-market trades](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) target price convergence, [funding](https://tradingstrategy.ai/glossary/funding-rate) spreads and token incentives. Hedges on [GMX](https://gmx.io/) reduce directional exposure.

Positions are monitored continuously and adjusted periodically by [D2's investment team](https://docs.d2.finance/docs/vault-design). The hedge triggers and venues for the other legs are undisclosed.""",
    # HyperTRUMP
    (42161, "0xfddd73ecd0d0d75e902a567811a70e167a262fab"): """#### Vault's trading strategy

[Event-driven positions](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) target TRUMP price moves and changes in futures [funding](https://tradingstrategy.ai/glossary/funding-rate). Trades are selected by [D2's investment team](https://docs.d2.finance/docs/vault-design) in response to news, with no disclosed TRUMP execution venue.

A separate allocation to HyperBera.weETH adds ether exposure and a share of trading results from the HLP market-making pool on [Hyperliquid](https://hyperliquid.xyz/). Losses in that pool can offset gains on TRUMP.""",
    # Kodiak++
    (80094, "0x2b8d0420996a2753ef21c25c94eae9fc0c0aed1e"): """#### Vault's trading strategy

[Borrowed assets](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) were deposited into [Kodiak](https://www.kodiak.finance/) liquidity pools to earn swap fees and Berachain launch incentives. [Options](https://tradingstrategy.ai/glossary/options) were used to hedge the liquidity positions.

Pool allocations were managed by [D2's investment team](https://docs.d2.finance/docs/vault-design). The lender, options venue and hedge triggers were undisclosed. Pool losses and borrowing costs could exceed fee income.""",
    # HyperBERA.USDC
    (80094, "0x36b933554782b108bb9962ac00c498acbceb706d"): """#### Vault's trading strategy

[Options trades and funding arbitrage](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) were paired with liquidity incentives during Berachain's Boyco launch. Offsetting positions were intended to limit directional exposure. The trading venues and [delta hedging](https://tradingstrategy.ai/glossary/delta-hedged) rules were undisclosed.""",
    # hBERA
    (80094, "0xace42f7e3f4672607897bf1951468031f0214359"): """#### Vault's trading strategy

[Short positions](https://medium.com/@D2.Finance/hedged-bera-hbera-betting-on-berachains-community-hedging-against-ghost-towns-72d6332e95e2) on [Hyperliquid](https://hyperliquid.xyz/) hedge a long BERA holding. Tokens with high valuations and little network activity are selected for the short leg, so gains depend on BERA outperforming those tokens.

Borrowing against BERA on [Dolomite](https://dolomite.io/) or [Beraborrow](https://www.beraborrow.com/) finances the positions. The basket is adjusted by [D2's investment team](https://docs.d2.finance/docs/vault-design) as relative valuations change. Both legs can lose money if BERA falls while the shorted tokens rally.""",
    # dgnBeraland
    (80094, "0xbe75c8a7e58c7901d2e128dc8d3b6de2481f1f79"): """#### Vault's trading strategy

[Options on BERA](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) were purchased to increase exposure to a rally during Berachain's launch. Returns depended on the rise in BERA covering the [option premiums](https://tradingstrategy.ai/glossary/options). The venue and strike selection rules were undisclosed.""",
    # dgnUpside
    (80094, "0xbf075980792f8cc89dfb74b553acf6750a7e941b"): """#### Vault's trading strategy

[Automated purchases](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc) of [options](https://tradingstrategy.ai/glossary/options) on bitcoin, ether and BERA increase exposure to rising prices. Liquidity rewards offset part of the cost of the premiums.

Position sizes are adjusted algorithmically under [D2's investment team](https://docs.d2.finance/docs/vault-design). Trading signals, options venues and liquidity pools are undisclosed. Premiums can be lost when prices remain flat.""",
    # dgnOOGA
    (80094, "0xc4fee8c68293a63241b64e5a2ef07fcf89005dd3"): """#### Vault's trading strategy

[OOGA positions](https://medium.com/@D2.Finance/4f10c3fbf0a3) give exposure to a trading aggregator whose fees fund token purchases. Profits are taken after price rises and exposure is reduced during declines, under the oversight of [D2's investment team](https://docs.d2.finance/docs/vault-design).

Under the [allocation mandate](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc), liquidity positions on [Kodiak](https://www.kodiak.finance/) are staked through [Infrared](https://infrared.finance/) and rewards reinvested through [Origami](https://origami.finance/). [Dolomite](https://dolomite.io/) provides lending and borrowing. A fall in OOGA can outweigh fee-funded purchases.""",
    # 2xBERA
    (80094, "0xcd18006cc69c6d5fa4fd4eaf99910b58464fa3ae"): """#### Vault's trading strategy

[Synthetic exposure to BERA](https://medium.com/@D2.Finance/infrared-origami-d2-2xbera-df7e7129df9a) combines [staking](https://tradingstrategy.ai/glossary/staking) through [Origami](https://origami.finance/) and [Infrared](https://infrared.finance/) with futures on [Hyperliquid](https://hyperliquid.xyz/). Staking rewards and positive [funding](https://tradingstrategy.ai/glossary/funding-rate) supplement gains when BERA rises.

A protective contract reduces exposure as BERA falls. Its counterparty and the precise rebalance triggers are undisclosed. [Leverage](https://tradingstrategy.ai/glossary/leverage) can magnify losses before the hedge adjusts.""",
    # HyperEuler
    (80094, "0xf650ba4303ce164e1f6b215d4cbb5e212d307056"): """#### Vault's trading strategy

[Loans on Euler](https://medium.com/@D2.Finance/hypereuler-x-pol-pol-is-here-is-time-to-supercharge-your-bera-4dfaa8805d23) finance liquidity provision on [Kodiak](https://www.kodiak.finance/) to earn fees and rewards. Lending incentives on [Euler](https://www.euler.finance/) and [funding](https://tradingstrategy.ai/glossary/funding-rate) arbitrage on [Hyperliquid](https://hyperliquid.xyz/) add to the [portfolio return](https://d2.finance/api/vaults?page=1&per_page=100&sort=recently_added&direction=desc).

Borrowing and pool allocations are managed by [D2's investment team](https://docs.d2.finance/docs/vault-design) without a published rebalance schedule. Interest costs and pool losses can exceed the rewards.""",
}


def refresh_d2_export_metadata(record: dict, spec: VaultSpec) -> None:
    """Refresh public D2 fields when replaying a cached metrics row.

    Low-TVL deployments can be exported without a new metrics calculation.
    Preserve the URL, prices and observation timestamps of those records.

    :param record: Mutable D2 JSON record owned by the exporter.
    :param spec: Deployment identity from the export key.
    :return: None. Unlisted products keep their name and any useful copy.
    """
    key = (spec.chain_id, spec.vault_address)
    if key in D2_VAULT_NAMES:
        record["name"] = D2_VAULT_NAMES[key]
        record["short_description"] = normalise_vault_short_description(D2_VAULT_SHORT_DESCRIPTIONS.get(key))
        record["description"] = normalise_vault_description(D2_VAULT_DESCRIPTIONS.get(key))
    elif record.get("short_description") == "Strategy details are unavailable for this vault.":
        record["short_description"] = None


#: Optional D2-authored strategy articles from the D2 vault API.
D2_VAULT_ARTICLE_URLS: dict[str, str] = {
    "0x195eb4d088f222c982282b5dd495e76dba4bc7d1": "https://medium.com/@D2.Finance/hype-strategy-faq-654bc8d0efc9",
    D2_TEXAS_HEDGE_ADDRESS: D2_TEXAS_HEDGE_BLOG_URL,
    "0x2406aacbdf8463176deb285adaa81768415b6c7e": "https://medium.com/@D2.Finance/hype-base-institutional-grade-defi-bdce160e66b6",
    "0x27d22eb71f00495eccc89bb02c2b68e6988c6a42": "https://medium.com/@D2.Finance/d2-finance-eth-market-launching-on-camelot-5e420cff0181",
    "0x3ebb11ba6a5b61c04d1a703ea10728d519945440": "https://medium.com/@D2.Finance/d2hype-turn-hype-volatility-into-20-apr-yield-b570d72a4ec0",
    "0x4de611ed46aaf54a6850f97542ce7a58e7c8d0fe": "https://medium.com/@D2.Finance/introducing-hkraken-pioneering-tokenized-pre-ipo-options-6292f2f3d03c",
    "0x7410e69958a8ece2a51c231c8528513d4d668c7a": "https://medium.com/@D2.Finance/introducing-usdt0-hrwa-the-ultimate-stablecoin-yield-engine-on-hyperevm-f7e8b58068db",
    "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004": "https://medium.com/@D2.Finance/hype-strategy-faq-654bc8d0efc9",
    "0x8ef30c5ce9a460bfae82f1f039f7c5e5427d7018": "https://medium.com/@D2.Finance/introducing-hsol-20-apr-target-on-sol-with-hyperliquid-5b10672f6369",
    "0xace42f7e3f4672607897bf1951468031f0214359": "https://medium.com/@D2.Finance/hedged-bera-hbera-betting-on-berachains-community-hedging-against-ghost-towns-72d6332e95e2",
    "0xc4fee8c68293a63241b64e5a2ef07fcf89005dd3": "https://medium.com/@D2.Finance/4f10c3fbf0a3",
    "0xcd18006cc69c6d5fa4fd4eaf99910b58464fa3ae": "https://medium.com/@D2.Finance/infrared-origami-d2-2xbera-df7e7129df9a",
    "0xf44f49e6577b3934f981c6f0629d15154d2606e6": "https://medium.com/@D2.Finance/introducing-hyperliquid-xxi-hxxi-the-future-of-bitcoin-accumulation-on-chain-499c488e67ca",
    "0xf650ba4303ce164e1f6b215d4cbb5e212d307056": "https://medium.com/@D2.Finance/hypereuler-x-pol-pol-is-here-is-time-to-supercharge-your-bera-4dfaa8805d23",
}

#: The same address hosts HYPE++ Ethena on Ethereum and Alpha Strategies on Base.
#: Keep the legacy address table unchanged for migration 034's old-note recognition.
D2_VAULT_ARTICLE_OVERRIDES: dict[tuple[int, str], str] = {
    (1, "0x2406aacbdf8463176deb285adaa81768415b6c7e"): "https://medium.com/@D2.Finance/hype-strategy-faq-654bc8d0efc9",
}

#: Reviewed deployments plus historical addresses from the public export.
D2_VAULT_ADDRESSES: set[str] = {address for _, address in D2_VAULT_NAMES} | {
    "0x17fd8c3d1e0379cf6b1dace21750e624eb9573c2",
    "0x1f1fc659e69318a5f3aab5d69aaad9c9a6245c9a",
    "0x21219173ff017cd333364612764fb2579fd9b0c1",
    "0x26eca524d0eb6ce02603850424c56bc42f53e54b",
    "0x3d493db0d3d616937a930b29c57b3f654f9b41d9",
    "0x4ada76cc8755f62508a2df65d7fafa4fd26e76c6",
    "0x4d823951a8b3a614667e9cabf6948d7d0e73911d",
    "0x575224c6b1fa1d26977cd651974b6d7694f30d52",
    "0x57f467c9c4639b066f5a4d676cd8ed7d87c1791b",
    "0x64167cd42859f64cff2aa4b63c3175ccef9659dd",
    "0x6a4d2462c5f9cf21f05e441911d88d38754a1137",
    "0x6a798ae978a51f976ec667bdd94a9dcf81d940ed",
    "0x7348925d3c63e4e61e9f5308eeec0f06eaa3bb7b",
    "0x7efe92efb73e95fe6481e9bf81bbbe8c03fe2d61",
    "0x864f2414a99f56e28fcc4deac520169f6e81f4ae",
    "0x8b8773f88816387f8aba5bef5cfc2d5e329600cb",
    "0x91acd32da9bea6da3751dc12ee0fbe47169349c1",
    "0xa0820f0934e47d6c191450f47ec6430483d1394e",
    "0xc51971f0676c58c1156e3e08e5e66367f2aa3d1e",
    "0xc5baffd6d9b3755ea680e6c630c44a120154dc58",
    "0xc9ebd0975e7d207c2f8ca2c82007cbbafb262c8c",
    "0xd0db54d54e227584563226206e0f74a7e4ef54af",
    "0xee8bbccaa590a4c087d9d2e48b92f60813ed2b43",
    "0xeee6e115cb08ac280fc55642a61d8adfba85dfed",
}

#: D2 Finance strategy page for every known D2 vault.
#:
#: Keep native vault links on D2's own website. Trading Strategy page links
#: are generated separately by the vault metrics reporting layer.
D2_VAULT_LINK_MATRIX: dict[str, str] = {
    **{address: D2_STRATEGY_URL_TEMPLATE.format(address=address) for address in D2_VAULT_ADDRESSES},
}


def format_d2_strategy_url(address: HexAddress | str) -> str:
    """Format a D2 Finance strategy page URL.

    Each D2 vault has an authoritative strategy page under the D2 website.
    This helper keeps vault note links consistent across D2 notes.

    :param address:
        Vault address.

    :return:
        D2 Finance strategy page URL.
    """

    return D2_STRATEGY_URL_TEMPLATE.format(address=str(address).lower())


#: All D2 strategies use epoch-gated withdrawals; documentation reviewed
#: 2026-11-02 following the user's request to explain closed withdrawal windows.
#: https://docs.d2.finance/docs/vault-design
D2_WITHDRAWAL_NOTE = """#### Withdrawal restrictions

**Deposits and withdrawals are closed during the trading phase.** Each [trading cycle](https://docs.d2.finance/docs/vault-design), called an epoch, has separate funding, trading and withdrawal phases. During trading, the trader may take custody of the vault's funds.

Withdrawals reopen after the trader returns the funds and the epoch ends. A displayed epoch-end time is an estimate, not a guaranteed withdrawal deadline."""


def format_d2_vault_note(address: HexAddress | str, chain_id: int | None = None) -> str:
    """Format a generic D2 Finance vault note.

    D2 vaults are managed strategy vaults with proprietary offchain trading
    logic. The authoritative source for the per-vault setup is the D2 strategy
    page, so link to it for every D2 vault. Chain-specific corrections take
    precedence; omitting the chain retains legacy rendering for migrations.

    :param address:
        Vault address.
    :param chain_id:
        Deployment chain, or ``None`` for legacy address-only rendering.
    :return:
        Markdown vault note.
    """

    address = str(address).lower()
    strategy_url = format_d2_strategy_url(address)
    article_url = D2_VAULT_ARTICLE_OVERRIDES.get((chain_id, address), D2_VAULT_ARTICLE_URLS.get(address))
    article_note = f" and [strategy background]({article_url})" if article_url else ""

    return f"""{D2_WITHDRAWAL_NOTE}

See the [investment strategy]({strategy_url}){article_note} for product-specific information.
"""


def format_d2_texas_hedge_note() -> str:
    """Format the D2 texasHedge vault note.

    The texasHedge vault has a D2-authored strategy article with specific
    tactical and risk context that is more useful than the generic D2 note.

    :return:
        Markdown vault note.
    """

    # The June article explicitly calls the internal funding borrowing: a
    # credit line from HYPE++ charged at ten percent, drawn as needed.
    return f"""USDC funds actively managed bets on asset prices. **The entire deposit can be lost.** The [investment strategy]({format_d2_strategy_url(D2_TEXAS_HEDGE_ADDRESS)}) changes between trading cycles.

#### Historical strategy

The [June 2026 trading cycle]({D2_TEXAS_HEDGE_BLOG_URL}) combined a position funded with borrowed money that tracked SpaceX before its stock-market listing with [options](https://tradingstrategy.ai/glossary/options), contracts granting the right to buy or sell at an agreed price before a deadline. Some options benefited from falls in the S&P 500 stock index; others benefited from rises in Tesla and a group of large US technology stocks.

Selling options on DRAM, a fund investing in memory-chip companies, helped pay for the purchased options. The sold options could lose money if memory-chip stocks rose, with losses compounded if SpaceX also fell. This historical setup does not establish the vault's current holdings.

{D2_WITHDRAWAL_NOTE}
"""


@dataclass(slots=True, frozen=True)
class Epoch:
    funding_start: datetime.datetime
    epoch_start: datetime.datetime
    epoch_end: datetime.datetime


class D2HistoricalReader(ERC4626HistoricalReader):
    """Read D2 Finance vault core data + epoch-based deposit/redemption/trading state.

    - Deposits are open during the funding phase (``isFunding()``)
    - Redemptions are open when funds are not custodied and not during epoch
      (``notCustodiedAndNotDuringEpoch()``)
    - Trading is active when the vault is in an epoch (``isInEpoch()``)
    """

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()
        yield from self.construct_d2_epoch_calls()

    def construct_d2_epoch_calls(self) -> Iterable[EncodedCall]:
        """Add D2-specific epoch state calls."""
        is_funding = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.isFunding(),
            extra_data={
                "function": "isFunding",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield is_funding

        is_in_epoch = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.isInEpoch(),
            extra_data={
                "function": "isInEpoch",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield is_in_epoch

        not_custodied_and_not_during_epoch = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.notCustodiedAndNotDuringEpoch(),
            extra_data={
                "function": "notCustodiedAndNotDuringEpoch",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield not_custodied_and_not_during_epoch

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        call_by_name = self.dictify_multicall_results(block_number, call_results)

        # Decode common variables
        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)

        # Decode D2-specific epoch state
        deposits_open = None
        is_funding_result = call_by_name.get("isFunding")
        if is_funding_result and is_funding_result.success:
            deposits_open = bool(convert_int256_bytes_to_int(is_funding_result.result))

        trading = None
        is_in_epoch_result = call_by_name.get("isInEpoch")
        if is_in_epoch_result and is_in_epoch_result.success:
            trading = bool(convert_int256_bytes_to_int(is_in_epoch_result.result))

        redemption_open = None
        not_custodied_result = call_by_name.get("notCustodiedAndNotDuringEpoch")
        if not_custodied_result and not_custodied_result.success:
            redemption_open = bool(convert_int256_bytes_to_int(not_custodied_result.result))

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=None,
            management_fee=None,
            errors=errors or None,
            max_deposit=max_deposit,
            deposits_open=deposits_open,
            redemption_open=redemption_open,
            trading=trading,
        )


class D2Vault(ERC4626Vault):  # noqa: PLR0904 - Implements the shared vault interface, including display metadata.
    """D2 Finance vaults.

    Deposits and redemptions depend on the funding and trading phases
    described in the `vault design <https://docs.d2.finance/docs/vault-design>`__.
    Fees are set and calculated offchain.

    The reviewed catalogue maps chain and address to a public name and
    investment mandate. The original share-token name is available through
    :attr:`share_token` and is retained for existing public URLs.

    Despite the contract's historical ``whitelisted`` naming, its balance and
    schedule conditions do not represent a KYC or manual identity gate. They
    must not change the public ``deposit_permission`` status.
    """

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment.

        The stored ``VaultV1Whitelisted`` ABI is an exact match for the
        verified direct Arbitrum deployment
        `0x75288264FDFEA8ce68e6D852696aB1cE2f3E5004 <https://sourcify.dev/server/v2/contract/42161/0x75288264FDFEA8ce68e6D852696aB1cE2f3E5004?fields=all>`__.
        """
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="d2/VaultV1Whitelisted.json",
        )

    def get_historical_reader(self, stateful) -> VaultHistoricalReader:
        return D2HistoricalReader(self, stateful)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report the absence of an amount floor on the reviewed D2 Arbitrum vault.

        The exact-match, direct Arbitrum ``VaultV1Whitelisted`` source
        (`Sourcify <https://sourcify.dev/server/v2/contract/42161/0x75288264FDFEA8ce68e6D852696aB1cE2f3E5004?fields=all>`__)
        and Base ``VaultV3`` source
        (`Sourcify <https://sourcify.dev/server/v2/contract/8453/0x2406aacbdF8463176DeB285AdAa81768415B6c7E?fields=all>`__)
        gate ``deposit()`` by funding phase, custody and sender eligibility,
        then enforce ``assets <= maxDeposit(receiver)`` as an availability
        cap. Both delegate to OpenZeppelin ERC-4626, whose share preview rounds
        down. Their ``_deposit()`` hooks only forward the transfer/mint and
        update ``totalDeposits``. Neither path rejects zero assets or zero
        shares, burns first-deposit shares, or checks a minimum resulting
        supply. This static zero is limited to the tested Arbitrum deployment.
        The Base contract is a separate VaultV3 family not detected by this
        adapter, and other D2 addresses remain unknown. Phase, custody and
        sender-eligibility gates can reject transactions but do not impose an
        amount floor for an admitted sender.

        :param block_identifier: State block for the reviewed deployment.
        :return: Zero in denomination units, or None outside the verified scope.
        """
        if self.spec != _REVIEWED_HYPE_SPEC:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < _REVIEWED_HYPE_VAULT_BLOCK):
            return None
        return Decimal(0)

    def get_deposit_manager(self) -> D2DepositManager:
        """Create the D2 phase-aware lifecycle manager.

        :return:
            D2 manager that avoids returning a zero share estimate.
        """
        return D2DepositManager(self)

    def get_deposit_manager_capability(self) -> VaultDepositManagerCapability | None:
        """Advertise the fork-tested two-way HYPE++ lifecycle.

        :meth:`D2DepositManager._assert_flow_open` still checks the current
        epoch and :meth:`D2DepositManager._assert_account_eligible` checks the
        investor. Other D2 deployments can use different contract versions.

        :return: Synchronous capability for the reviewed Arbitrum deployment.
        """
        if self.spec != _REVIEWED_HYPE_SPEC:
            return None
        return self.get_synchronous_deposit_manager_capability()

    def is_whitelisted_deposit(self) -> bool:
        """Report whether D2 uses a mapping-only identity gate.

        The historical ``onlyWhitelisted`` name is misleading for public
        status purposes: any account can satisfy the rule by holding the
        configured public asset minimum. It is an economic eligibility
        condition, not KYC or manual identity approval. A zero whitelist-asset
        address removes that public route and leaves only the explicit mapping,
        which is a genuine account allow-list.

        :return:
            ``False`` when public asset-balance admission is configured;
            otherwise ``True`` for a mapping-only deployment.
        """
        whitelist_asset = self.vault_contract.functions.whitelistAsset().call()
        return whitelist_asset.lower() == ZERO_ADDRESS_STR

    def is_account_eligible(self, address: HexAddress) -> bool:
        """Evaluate D2's legacy mapping-or-asset-balance eligibility rule.

        Both ``deposit()`` and ``redeem()`` execute ``onlyWhitelisted``. The
        balance branch is deliberately read at request construction time,
        rather than cached, because a deposit can consume the balance that
        granted admission.

        :param address:
            Account whose D2 economic eligibility is queried.
        :return:
            ``True`` when the explicit mapping or configured asset balance
            currently admits the account.
        """
        vault_contract = self.vault_contract
        if vault_contract.functions.whitelisted(address).call():
            return True

        whitelist_asset = vault_contract.functions.whitelistAsset().call()
        if whitelist_asset.lower() == ZERO_ADDRESS_STR:
            return False

        whitelist_balance = vault_contract.functions.whitelistBalance().call()
        whitelist_token = fetch_erc20_details(
            self.web3,
            whitelist_asset,
            chain_id=self.chain_id,
            cause_diagnostics_message=f"D2 vault {self.address} whitelist admission check",
        )
        return whitelist_token.fetch_raw_balance_of(address) > whitelist_balance

    def is_account_whitelisted(self, address: HexAddress) -> bool:
        """Read D2 mapping membership when no public balance route exists.

        Public asset-balance eligibility is deliberately exposed through
        :meth:`is_account_eligible` instead of being labelled as whitelist
        membership.

        :param address:
            Account whose explicit D2 mapping membership is inspected.
        :return:
            Whether the account is present in the explicit mapping.
        :raise NotImplementedError:
            If the deployment has a public asset-balance eligibility route.
        """
        if not self.is_whitelisted_deposit():
            raise NotImplementedError("Public D2 asset-balance eligibility is not KYC membership")
        return bool(self.vault_contract.functions.whitelisted(address).call())

    @property
    def name(self) -> str:
        """Prefer the D2 catalogue label while preserving the original token metadata."""
        return D2_VAULT_NAMES.get((self.chain_id, self.address.lower())) or super().name

    @property
    def short_description(self) -> str | None:
        """Return the reviewed trading label when the mandate is known."""
        return D2_VAULT_SHORT_DESCRIPTIONS.get((self.chain_id, self.address.lower()))

    @property
    def description(self) -> str | None:
        """Return sourced strategy details for this deployment, if available."""
        return normalise_vault_description(D2_VAULT_DESCRIPTIONS.get((self.chain_id, self.address.lower())))

    def get_link(self, referral: str | None = None) -> str:  # noqa: ARG002
        """Get the canonical public page for this D2 vault.

        The matrix keeps every native vault link on D2 Finance's strategy
        pages. Trading Strategy links are exported separately by the vault
        metrics reporting layer.

        :param referral:
            Unused because neither supported D2 destination accepts a referral
            parameter.

        :return:
            D2 Finance strategy page URL.
        """
        address = self.address.lower()
        return D2_VAULT_LINK_MATRIX.get(address, format_d2_strategy_url(address))

    def get_notes(self) -> str | None:
        """Get D2-specific vault notes.

        D2 vault notes are owned by the D2 protocol adapter, so scanner output
        can persist the note in the vault metadata row. Manual shared notes and
        flags from the base implementation keep priority.

        :return:
            Markdown note for Trading Strategy vault exports.
        """

        manual_notes = super().get_notes()
        if manual_notes:
            return manual_notes

        address = self.address.lower()
        if address == D2_TEXAS_HEDGE_ADDRESS:
            return format_d2_texas_hedge_note()

        return format_d2_vault_note(address, chain_id=self.chain_id)

    def fetch_current_epoch_id(self) -> int:
        return self.vault_contract.functions.getCurrentEpoch().call()

    def fetch_current_epoch_info(self) -> Epoch:
        data = self.vault_contract.functions.getCurrentEpochInfo().call()
        return Epoch(
            funding_start=from_unix_timestamp(data[0]),
            epoch_start=from_unix_timestamp(data[1]),
            epoch_end=from_unix_timestamp(data[2]),
        )

    def has_custom_fees(self) -> bool:
        """Deposit/withdrawal fees."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Return the separately reported management fee.

        - D2 share price is fees-inclusive per them: https://x.com/D2_Finance/status/1988624499588116979
        """
        del block_identifier
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Return the performance fee internalised in the share price.

        - D2 share price is fees-inclusive per them: https://x.com/D2_Finance/status/1988624499588116979
        """
        del block_identifier
        return 0.20

    def get_estimated_lock_up(self) -> datetime.timedelta:
        epoch = self.fetch_current_epoch_info()
        return epoch.epoch_end - epoch.epoch_start

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Return the D2 redemption window bounds for the current epoch.

        D2 has no post-request cooldown: redemptions become available in the
        withdrawal phase after a trading epoch. Consequently the shortest
        wait is zero and the longest normal wait is one configured epoch.
        Backtests that assume requests arrive uniformly during the trading
        epoch can use half its configured length as the expected wait.

        :return:
            Current epoch-length withdrawal window bounds.
        """
        epoch_length = self.get_estimated_lock_up()
        return WithdrawalPeriod(
            min_period=datetime.timedelta(0),
            max_period=epoch_length,
            delay_type=WithdrawalDelayType.epoch,
            estimated_settlement=epoch_length / 2,
        )

    def fetch_observation_time(self) -> datetime.datetime:
        """Read the EVM timestamp used by the current vault observation.

        Delay calculations use the same block context as the vault state
        instead of the wall clock, which keeps historical and forked reads
        deterministic.

        :return:
            Naive UTC timestamp of the adapter's configured block.
        """
        block = self.web3.eth.get_block(self._get_block_identifier())
        return from_unix_timestamp(block["timestamp"])

    def fetch_deposit_closed_reason(self) -> str | None:
        """Deposits open during isFunding() phase."""
        try:
            is_funding = self.vault_contract.functions.isFunding().call()
            if not is_funding:
                next_open = self.fetch_deposit_next_open()
                if next_open:
                    remaining = next_open - self.fetch_observation_time()
                    hours = remaining.total_seconds() / 3600
                    if hours < 24:
                        return f"{DEPOSIT_CLOSED_FUNDING_PHASE} (opens in {hours:.0f}h)"
                    return f"{DEPOSIT_CLOSED_FUNDING_PHASE} (opens in {hours / 24:.1f}d)"
                return DEPOSIT_CLOSED_FUNDING_PHASE
        except (BadFunctionCallOutput, ContractLogicError, ValueError) as error:
            logger.debug("Could not read D2 deposit phase for %s: %s", self.address, error)
        return None

    def fetch_redemption_closed_reason(self) -> str | None:
        """Redemptions open when notCustodiedAndNotDuringEpoch()."""
        try:
            can_redeem = self.vault_contract.functions.notCustodiedAndNotDuringEpoch().call()
            if not can_redeem:
                next_open = self.fetch_redemption_next_open()
                if next_open:
                    remaining = next_open - self.fetch_observation_time()
                    hours = remaining.total_seconds() / 3600
                    if hours < 24:
                        return f"{REDEMPTION_CLOSED_FUNDS_CUSTODIED} (opens in {hours:.0f}h)"
                    return f"{REDEMPTION_CLOSED_FUNDS_CUSTODIED} (opens in {hours / 24:.1f}d)"
                return REDEMPTION_CLOSED_FUNDS_CUSTODIED
        except (BadFunctionCallOutput, ContractLogicError, ValueError) as error:
            logger.debug("Could not read D2 redemption phase for %s: %s", self.address, error)
        return None

    def fetch_deposit_next_open(self) -> datetime.datetime | None:
        """Get when deposits will next be open.

        - Deposits open at the start of the next funding phase (after epoch ends)
        """
        try:
            if self.vault_contract.functions.isFunding().call():
                return None  # Already open
            epoch = self.fetch_current_epoch_info()
            observation_time = self.fetch_observation_time()
            return epoch.epoch_end if epoch.epoch_end > observation_time else None
        except (BadFunctionCallOutput, ContractLogicError, ValueError) as error:
            logger.debug("Could not read D2 next deposit opening for %s: %s", self.address, error)
            return None

    def fetch_redemption_next_open(self) -> datetime.datetime | None:
        """Get when withdrawals will next be open.

        - Redemptions open when funds are not custodied and not during epoch
        """
        try:
            if self.vault_contract.functions.notCustodiedAndNotDuringEpoch().call():
                return None  # Already open
            epoch = self.fetch_current_epoch_info()
            observation_time = self.fetch_observation_time()
            return epoch.epoch_end if epoch.epoch_end > observation_time else None
        except (BadFunctionCallOutput, ContractLogicError, ValueError) as error:
            logger.debug("Could not read D2 next redemption opening for %s: %s", self.address, error)
            return None
