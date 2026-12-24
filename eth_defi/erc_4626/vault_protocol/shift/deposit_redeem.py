"""Build and reconcile the investor calls for verified Shift vaults.

Shift stores a single request of each kind per investor. Its immutable
contracts expose no deposit status getter or unique request identifiers.
Read the verified storage layout to bind a ticket to the request that was
actually mined. The deposit request itself carries no cash. The funded
claim spends the approved allowance and transfers the assets directly to
Shift's configured executor.
"""

# The manager mirrors the shared VaultDepositManager signatures.
# ruff: noqa: FBT001, FBT002, PLR0904, PLR0917, PLR6301

import datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from eth_typing import BlockIdentifier, HexAddress
from hexbytes import HexBytes
from web3 import Web3
from web3.contract.contract import ContractFunction
from web3.exceptions import MethodUnavailable
from web3.logs import DISCARD
from web3.types import BlockData, EventData, TxReceipt

from eth_defi.abi import ZERO_ADDRESS
from eth_defi.compat import native_datetime_utc_fromtimestamp
from eth_defi.vault.deposit_redeem import (
    DepositAcceptance,
    DepositAcceptanceStatus,
    AsyncVaultRequestStatus,
    DepositRedeemEventAnalysis,
    DepositRedeemEventFailure,
    DepositRequest,
    DepositTicket,
    RedemptionRequest,
    RedemptionTicket,
    VaultDepositManager,
    VaultFlowUnavailable,
    VaultRequestInvariantViolation,
    VaultTransactionFailed,
    WhitelistingRequired,
)

if TYPE_CHECKING:
    from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault

#: The operator resolved the batch and the shares are still time-locked.
_WITHDRAWAL_RESOLVED = 2
#: The operator resolved the batch and the payout can be claimed.
_WITHDRAWAL_CLAIMABLE = 3


@dataclass(slots=True)
class ShiftDepositTicket(DepositTicket):
    """Receipt-bound request to obtain a Shift valuation."""

    #: Unix second through which this specific request can be completed.
    expiry: int


@dataclass(slots=True)
class ShiftRedemptionTicket(RedemptionTicket):
    """Receipt-bound shares escrowed in a Shift withdrawal batch."""

    #: Configured withdrawal batch at request time.
    batch: int
    #: Timestamp of the request transaction, in Unix seconds.
    requested_at: int
    #: Earliest claim timestamp according to the request-time lock.
    unlock_at: int

    def get_request_id(self) -> int:
        """Return the batch number used together with the owner and timestamp."""
        return self.batch


class ShiftDepositRequest(DepositRequest):
    """Parse a successful, owner-bound request with no token movement."""

    def parse_deposit_transaction(self, tx_hashes: list[HexBytes]) -> ShiftDepositTicket:
        """Bind the owner and expiry to the mined request.

        :param tx_hashes: Mined transactions, ending with the custody request.
        :return: Ticket carrying the unfunded amount and request expiry.
        :raise VaultRequestInvariantViolation: If the receipt and state cannot establish the request.
        """
        manager = self.vault.get_deposit_manager()
        receipts = [manager._fetch_receipt(tx_hash, "deposit") for tx_hash in tx_hashes]
        receipt = receipts[-1]
        request = manager._check_event(receipt, "DepositRequested", self.owner, "deposit")
        block = self.web3.eth.get_block(receipt["blockHash"])
        _, expiry = manager._fetch_deposit_state(self.owner, block["number"])
        validity = manager.contract.functions.requestValidity().call(block_identifier=block["number"])
        if expiry != block["timestamp"] + validity:
            # A claim can clear the mapping before the end of the request
            # block. The feed's approval records the actual request expiry.
            events = manager._fetch_deposit_events(self.owner, block["hash"])
            next_event = next((event for event in events if event["logIndex"] > request["logIndex"]), None)
            if next_event is None or next_event["event"] != "DepositAllowed":
                raise manager._invariant(self.owner, "deposit")
            expiry = next_event["args"]["expirationTime"]
        return ShiftDepositTicket(
            vault_address=self.vault.address,
            owner=self.owner,
            to=self.to,
            raw_amount=self.raw_amount,
            tx_hash=receipt["transactionHash"],
            gas_used=sum(item["gasUsed"] for item in receipts),
            block_number=block["number"],
            block_timestamp=native_datetime_utc_fromtimestamp(block["timestamp"]),
            expiry=expiry,
        )


class ShiftRedemptionRequest(RedemptionRequest):
    """Parse the request event and its escrow record."""

    def parse_redeem_transaction(self, tx_hashes: list[HexBytes]) -> ShiftRedemptionTicket:
        """Match the custody request's shares and timestamp to the onchain escrow.

        :param tx_hashes: Mined transactions, ending with the custody request.
        :return: Ticket identifying the batch, custody and escrowed shares.
        :raise VaultRequestInvariantViolation: If the event and escrow disagree.
        """
        manager = self.vault.get_deposit_manager()
        tx_hash = tx_hashes[-1]
        receipt = manager._fetch_receipt(tx_hash, "redeem")
        event = manager._check_event(receipt, "WithdrawRequested", self.owner, "redeem")
        block = receipt["blockNumber"]
        batch, requested_at = manager._fetch_withdrawal_identity(self.owner, block)
        _, shares, _, unlock = manager._fetch_withdrawal_status(self.owner, block)
        if shares != self.raw_shares or event["args"]["shareAmount"] != self.raw_shares or requested_at != self.web3.eth.get_block(block)["timestamp"]:
            raise manager._invariant(self.owner, "redeem")
        return ShiftRedemptionTicket(self.vault.address, self.owner, self.to, shares, tx_hash, batch, requested_at, unlock)


class ShiftDepositManager(VaultDepositManager):
    """Execute Shift investor requests and claims using the custody address.

    The feed must approve a deposit and the configured executor must fund and
    resolve a withdrawal batch. These privileged calls are outside the manager.
    """

    def __init__(self, vault: "ShiftVault") -> None:
        super().__init__(vault)
        self.vault = vault
        self.contract = vault.shift_contract

    def _unavailable(
        self,
        reason: str,
        owner: HexAddress | None,
        direction: Literal["deposit", "redeem"],
        deposit_status: DepositAcceptanceStatus = DepositAcceptanceStatus.unavailable,
    ) -> VaultFlowUnavailable:
        return VaultFlowUnavailable(reason, protocol="Shift", vault_address=self.vault.address, caller=owner, direction=direction, deposit_acceptance=DepositAcceptance(deposit_status))

    def _invariant(self, owner: HexAddress, direction: Literal["deposit", "redeem"]) -> VaultRequestInvariantViolation:
        return VaultRequestInvariantViolation("Shift ticket cannot be attributed to the observed request", protocol="Shift", vault_address=self.vault.address, caller=owner, direction=direction)

    def _owner(self, owner: HexAddress, to: HexAddress | None, direction: Literal["deposit", "redeem"]) -> HexAddress:
        if to is not None and to.lower() != owner.lower():
            msg = "Shift routes tokens to the caller only"
            raise self._unavailable(msg, owner, direction)
        return Web3.to_checksum_address(owner)

    def _fetch_deposit_state(self, owner: HexAddress, block: BlockIdentifier) -> tuple[bool, int]:
        """Read oracle approval and the inclusive expiry in Unix seconds."""
        slot = self.vault.product.deposit_state_slot
        return bool(self.vault._fetch_investor_storage(owner, slot, 0, block)), self.vault._fetch_investor_storage(owner, slot, 1, block)

    def _fetch_withdrawal_identity(self, owner: HexAddress, block: BlockIdentifier) -> tuple[int, int]:
        """Read the escrow batch and request time in Unix seconds."""
        slot = self.vault.product.withdrawal_state_slot
        return self.vault._fetch_investor_storage(owner, slot, 0, block), self.vault._fetch_investor_storage(owner, slot, 1, block)

    def _fetch_withdrawal_status(self, owner: HexAddress, block: BlockIdentifier = "latest") -> tuple[int, int, int, int]:
        """Read the status code, raw shares, raw payout and unlock timestamp."""
        return tuple(self.contract.functions.getWithdrawStatus().call({"from": Web3.to_checksum_address(owner)}, block_identifier=block))

    def _fetch_receipt(self, tx_hash: HexBytes, direction: Literal["deposit", "redeem"]) -> TxReceipt:
        """Fetch a mined receipt and raise if the transaction reverted."""
        receipt = self.web3.eth.get_transaction_receipt(tx_hash)
        if receipt["status"] != 1:
            msg = "Shift transaction reverted"
            raise VaultTransactionFailed(msg, protocol="Shift", vault_address=self.vault.address, direction=direction)
        return receipt

    def _check_event(self, receipt: TxReceipt, event_name: str, owner: HexAddress, direction: Literal["deposit", "redeem"]) -> EventData:
        """Require one event emitted by this vault for the custody account."""
        event = getattr(self.contract.events, event_name)
        events = [e for e in event().process_receipt(receipt, errors=DISCARD) if e["address"] == self.contract.address and e["args"]["user"] == owner]
        if len(events) != 1:
            raise self._invariant(owner, direction)
        return events[0]

    def _fetch_deposit_events(self, owner: HexAddress, block: HexBytes) -> list[EventData]:
        """Read one block's ordered deposit lifecycle for a custody account.

        Shift can clear or recreate a request within the block. The ordered
        receipt logs distinguish those transitions even when expiry is equal.

        :param owner: Custody account whose events are relevant.
        :param block: Hash of the mined block containing the request or claim.
        :return: Deposit requests, oracle approvals and funded deposits in log order.
        """
        event_types = (self.contract.events.DepositRequested(), self.contract.events.DepositAllowed(), self.contract.events.Deposited())
        decoders = {HexBytes(event.topic): event for event in event_types}
        try:
            receipts = self.web3.eth.get_block_receipts(block)
        except MethodUnavailable:
            receipts = [self.web3.eth.get_transaction_receipt(tx_hash) for tx_hash in self.web3.eth.get_block(block)["transactions"]]
        events = []
        for receipt in receipts:
            for log in receipt["logs"]:
                if log["address"] == self.contract.address and log["topics"] and log["topics"][0] in decoders:
                    event = decoders[log["topics"][0]].process_log(log)
                    if event["args"]["user"] == owner:
                        events.append(event)
        return sorted(events, key=lambda event: event["logIndex"])

    def _check_start(self, owner: HexAddress, direction: Literal["deposit", "redeem"]) -> None:
        """Check account admission and the vault pause before creating a request."""
        if direction == "deposit":
            self.check_deposit_whitelist(owner)
        elif self.vault.is_whitelisted_deposit() and not self.vault.is_account_whitelisted(owner):
            reason = f"Shift custody {owner} is excluded from vault {self.vault.address} on chain {self.vault.chain_id}"
            raise WhitelistingRequired(reason, protocol="Shift", vault_address=self.vault.address, caller=owner, direction=direction, phase="preflight")
        if self.contract.functions.paused().call():
            msg = "Shift vault is paused"
            raise self._unavailable(msg, owner, direction, DepositAcceptanceStatus.paused)

    def has_synchronous_deposit(self) -> bool:
        return False

    def has_synchronous_redemption(self) -> bool:
        return False

    def estimate_deposit(self, owner: HexAddress | None, amount: Decimal, block_identifier: BlockIdentifier = "latest") -> Decimal:
        """Estimate shares at the fresh quoted price before oracle approval.

        :param owner: Custody address for diagnostics, if known.
        :param amount: Deposit in denomination token units.
        :param block_identifier: Block at which to quote the share price.
        :return: Estimated shares in human-readable units.
        :raise VaultFlowUnavailable: If Shift has no fresh quote at this block.
        """
        price = self.contract.functions.getSharePrice().call(block_identifier=block_identifier)
        if price == 0:
            msg = "Shift has no fresh deposit price"
            raise self._unavailable(msg, owner, "deposit")
        return amount * 10**self.vault.tvl_feed_decimals / Decimal(price)

    def estimate_redeem(self, owner: HexAddress | None, shares: Decimal, block_identifier: BlockIdentifier = "latest") -> Decimal:
        """Estimate proceeds at the last published price before batch resolution.

        :param owner: Custody address, if known. The quote is vault-wide.
        :param shares: Shares in human-readable units.
        :param block_identifier: Block at which to quote the share price.
        :return: Estimated proceeds in denomination token units.
        """
        del owner
        return shares * self.vault.fetch_share_price(block_identifier)

    def get_max_deposit(self, owner: HexAddress) -> Decimal | None:
        """Expose an unknown cap until the oracle selects the deposit valuation."""
        del owner
        return None

    def create_deposit_request(self, owner: HexAddress, to: HexAddress | None = None, amount: Decimal | None = None, raw_amount: int | None = None, check_max_deposit: bool = True, check_enough_token: bool = True) -> ShiftDepositRequest:
        """Build the unfunded deposit intent after checking custody and the floor.

        :param owner: Custody that will request the valuation and fund the deposit.
        :param to: Share receiver, which must be the same custody.
        :param amount: Amount in denomination token units. Supply this or ``raw_amount``.
        :param raw_amount: Amount in the denomination token's smallest units.
        :param check_max_deposit: Require a fresh quote. The feed sets the valuation at approval.
        :param check_enough_token: Check custody can fund the eventual deposit.
        :return: Unsigned intent with no asset movement.
        :raise VaultFlowUnavailable: If custody lacks admission or cannot submit this amount.
        """
        owner = self._owner(owner, to, "deposit")
        token = self.vault.denomination_token
        if (amount is None) == (raw_amount is None):
            msg = "Give exactly one Shift deposit amount"
            raise ValueError(msg)
        if raw_amount is None:
            raw_amount = token.convert_to_raw(amount)
        self._check_start(owner, "deposit")
        if self.is_deposit_in_progress(owner):
            msg = "Shift already has an active deposit request"
            raise self._unavailable(msg, owner, "deposit", DepositAcceptanceStatus.request_pending)
        minimum = self.get_min_deposit()
        if raw_amount <= 0 or (minimum is not None and raw_amount < token.convert_to_raw(minimum)):
            msg = "Shift deposit is below the minimum"
            raise self._unavailable(msg, owner, "deposit", DepositAcceptanceStatus.below_minimum)
        if check_enough_token and token.fetch_raw_balance_of(owner) < raw_amount:
            msg = "Insufficient denomination token balance"
            raise self._unavailable(msg, owner, "deposit", DepositAcceptanceStatus.insufficient_balance)
        if check_max_deposit:
            self.estimate_deposit(owner, token.convert_to_decimals(raw_amount))

        return self.create_deposit_request_for_analysis(owner, raw_amount)

    def create_deposit_request_for_analysis(self, owner: HexAddress, raw_amount: int) -> ShiftDepositRequest:
        """Rebuild the parser without rejecting the request that just mined."""
        owner = Web3.to_checksum_address(owner)
        return ShiftDepositRequest(self.vault, owner, owner, self.vault.denomination_token.convert_to_decimals(raw_amount), raw_amount, [self.contract.functions.reqDeposit()])

    def create_redemption_request(self, owner: HexAddress, to: HexAddress | None = None, shares: Decimal | None = None, raw_shares: int | None = None, check_max_deposit: bool = True, check_enough_token: bool = True) -> ShiftRedemptionRequest:
        """Build the request that escrows the exact requested shares.

        :param owner: Custody that owns the shares and will receive the payout.
        :param to: Payout receiver, which must be the same custody.
        :param shares: Shares in human-readable units. Supply this or ``raw_shares``.
        :param raw_shares: Shares in the share token's smallest units.
        :param check_max_deposit: Verify the quoted payout survives token rounding.
        :param check_enough_token: Verify custody holds enough shares to escrow.
        :return: Unsigned request that moves the specified shares to Shift escrow.
        :raise VaultFlowUnavailable: If custody lacks admission or cannot submit this amount.
        """
        owner = self._owner(owner, to, "redeem")
        if (shares is None) == (raw_shares is None):
            msg = "Give exactly one Shift redemption quantity"
            raise ValueError(msg)
        if raw_shares is None:
            raw_shares = self.vault.share_token.convert_to_raw(shares)
        self._check_start(owner, "redeem")
        if raw_shares <= 0 or self.is_redemption_in_progress(owner):
            msg = "Invalid shares or existing Shift withdrawal"
            raise self._unavailable(msg, owner, "redeem")
        if check_enough_token and self.vault.share_token.fetch_raw_balance_of(owner) < raw_shares:
            msg = "Insufficient Shift shares"
            raise self._unavailable(msg, owner, "redeem")
        request = self.create_redemption_request_for_analysis(owner, raw_shares)
        if check_max_deposit:
            payout = self.estimate_redeem(owner, request.shares)
            if self.vault.denomination_token.convert_to_raw(payout) == 0:
                reason = "Shift redemption estimate rounds down to zero"
                raise self._unavailable(reason, owner, "redeem")
        return request

    def create_redemption_request_for_analysis(self, owner: HexAddress, raw_shares: int) -> ShiftRedemptionRequest:
        """Rebuild the parser after custody shares have moved to escrow."""
        owner = Web3.to_checksum_address(owner)
        return ShiftRedemptionRequest(self.vault, owner, owner, self.vault.share_token.convert_to_decimals(raw_shares), raw_shares, [self.contract.functions.reqWithdraw(raw_shares)])

    def is_deposit_in_progress(self, owner: HexAddress) -> bool:
        block = self.web3.eth.get_block("latest")
        _, expiry = self._fetch_deposit_state(owner, block["number"])
        return expiry >= block["timestamp"]

    def is_redemption_in_progress(self, owner: HexAddress) -> bool:
        return self._fetch_withdrawal_status(owner)[0] != 0

    def can_create_deposit_request(self, owner: HexAddress) -> bool:
        try:
            self._check_start(owner, "deposit")
        except VaultFlowUnavailable:
            return False
        return not self.is_deposit_in_progress(owner)

    def can_create_redemption_request(self, owner: HexAddress) -> bool:
        try:
            self._check_start(owner, "redeem")
        except VaultFlowUnavailable:
            return False
        return not self.is_redemption_in_progress(owner)

    def get_deposit_request_status(self, ticket: ShiftDepositTicket) -> AsyncVaultRequestStatus:
        """Find the authorised intent, or detect expiry without a refund.

        :param ticket: Mined request identifying the custody and expiry.
        :return: Approval status, or ``none`` once consumed or expired.
        :raise VaultRequestInvariantViolation: If another request occupies the custody slot.
        """
        return self._fetch_deposit_request_status(ticket, self.web3.eth.get_block("latest"))

    def _check_ticket(self, ticket: ShiftDepositTicket | ShiftRedemptionTicket, direction: Literal["deposit", "redeem"]) -> None:
        """Reject a ticket for another vault or with a different receiver."""
        if ticket.vault_address.lower() != self.vault.address.lower() or ticket.owner != ticket.to:
            raise self._invariant(ticket.owner, direction)

    def _fetch_deposit_request_status(self, ticket: ShiftDepositTicket, block: BlockData) -> AsyncVaultRequestStatus:
        """Check intent ownership and approval at the supplied block."""
        self._check_ticket(ticket, "deposit")
        allowed, expiry = self._fetch_deposit_state(ticket.owner, block["number"])
        if expiry == 0 or ticket.expiry < block["timestamp"]:
            return AsyncVaultRequestStatus.none
        if ticket.expiry != expiry:
            raise self._invariant(ticket.owner, "deposit")
        self._check_live_deposit_request(ticket, block)
        return AsyncVaultRequestStatus.claimable if allowed else AsyncVaultRequestStatus.pending

    def _check_live_deposit_request(self, ticket: ShiftDepositTicket, block: BlockData) -> None:
        """Check that the original request is the one still occupying its slot.

        Equal block timestamps can produce equal expiries. Check the request
        block and its successors with the same timestamp for intervening
        requests and deposits. A duration change across the observation
        window makes an expiry comparison ambiguous.

        :param ticket: Mined request identifying the custody and original block.
        :param block: Block at which the storage still matches the ticket expiry.
        :raise VaultRequestInvariantViolation: If the observed intent cannot be attributed to the ticket.
        """
        request_block = self.web3.eth.get_block(ticket.block_number)
        events = self._fetch_deposit_events(ticket.owner, request_block["hash"])
        last_change = next((event for event in reversed(events) if event["event"] != "DepositAllowed"), None)
        if last_change is None or last_change["event"] != "DepositRequested" or last_change["transactionHash"] != ticket.tx_hash:
            raise self._invariant(ticket.owner, "deposit")
        if block["number"] == ticket.block_number:
            return

        validity = self.contract.functions.requestValidity()
        if validity.call(block_identifier=block["number"]) != validity.call(block_identifier=ticket.block_number):
            raise self._invariant(ticket.owner, "deposit")
        for number in range(ticket.block_number + 1, block["number"] + 1):
            successor = block if number == block["number"] else self.web3.eth.get_block(number)
            if successor["timestamp"] != request_block["timestamp"]:
                break
            events = self._fetch_deposit_events(ticket.owner, successor["hash"])
            if any(event["event"] != "DepositAllowed" for event in events):
                raise self._invariant(ticket.owner, "deposit")

    def _fetch_checked_withdrawal_status(self, ticket: ShiftRedemptionTicket, block: BlockIdentifier) -> tuple[int, int, int, int]:
        """Read the withdrawal status and verify any live escrow against the ticket."""
        self._check_ticket(ticket, "redeem")
        status, shares, assets, unlock = self._fetch_withdrawal_status(ticket.owner, block)
        if status and (shares != ticket.raw_shares or unlock != ticket.unlock_at or self._fetch_withdrawal_identity(ticket.owner, block) != (ticket.batch, ticket.requested_at)):
            raise self._invariant(ticket.owner, "redeem")
        return status, shares, assets, unlock

    def get_redemption_request_status(self, ticket: ShiftRedemptionTicket, block_identifier: BlockIdentifier = "latest") -> AsyncVaultRequestStatus:
        """Translate the live batch and timelock status at a single block.

        :param ticket: Mined withdrawal request identifying the escrow.
        :param block_identifier: Block at which to read escrow and batch status.
        :return: Pending until both the batch and the lock clear, or ``none`` after escrow is cleared.
        :raise VaultFlowUnavailable: If the resolved batch pays this request zero assets.
        :raise VaultRequestInvariantViolation: If the live escrow belongs to a different request.
        """
        block = self.web3.eth.get_block(block_identifier)["number"]
        status, _, payout, _ = self._fetch_checked_withdrawal_status(ticket, block)
        if status == _WITHDRAWAL_CLAIMABLE and not payout:
            reason = "Shift resolved the withdrawal batch with a zero payout for this request"
            raise self._unavailable(reason, ticket.owner, "redeem")
        return {
            0: AsyncVaultRequestStatus.none,
            1: AsyncVaultRequestStatus.pending,
            _WITHDRAWAL_RESOLVED: AsyncVaultRequestStatus.pending,
            _WITHDRAWAL_CLAIMABLE: AsyncVaultRequestStatus.claimable,
        }[status]

    def can_finish_deposit(self, deposit_ticket: ShiftDepositTicket) -> bool:
        return self.get_deposit_request_status(deposit_ticket) is AsyncVaultRequestStatus.claimable

    def can_finish_redeem(self, redemption_ticket: ShiftRedemptionTicket) -> bool:
        return self.get_redemption_request_status(redemption_ticket) is AsyncVaultRequestStatus.claimable

    def finish_deposit(self, deposit_ticket: ShiftDepositTicket) -> ContractFunction:
        """Build the custody-funded deposit against the approved valuation.

        Shift verifies approval and expiry onchain. Check the age of the
        specific approved TVL snapshot here because the contract accepts stale
        snapshots. Read approval and freshness at the same block.

        :param deposit_ticket: Mined deposit request and raw asset amount.
        :return: Call that spends custody's approved denomination token allowance.
        :raise VaultFlowUnavailable: If approval, request validity or snapshot freshness is missing.
        """
        block = self.web3.eth.get_block("latest")
        owner = deposit_ticket.owner
        if self._fetch_deposit_request_status(deposit_ticket, block) is not AsyncVaultRequestStatus.claimable:
            msg = "Shift deposit intent is not approved or has expired"
            raise self._unavailable(msg, owner, "deposit")
        index = self.vault._fetch_investor_storage(owner, self.vault.product.deposit_state_slot, 2, block["number"])
        _, published_at, supply = self.vault.tvl_feed.functions.getTvlEntry(index).call(block_identifier=block["number"])
        freshness = self.contract.functions.freshness().call(block_identifier=block["number"])
        if not supply or not 0 <= block["timestamp"] - published_at <= freshness:
            reason = "Shift approved deposit valuation is stale or unavailable"
            raise self._unavailable(reason, owner, "deposit")
        return self.contract.functions.deposit(deposit_ticket.raw_amount)

    def finish_redemption(self, redemption_ticket: ShiftRedemptionTicket) -> ContractFunction:
        """Build the custody-owned claim after the batch and timelock clear.

        :param redemption_ticket: Mined escrow request to claim.
        :return: Call that sends payout to the custody that escrowed the shares.
        :raise VaultFlowUnavailable: If the shares are still locked or there is no payable batch.
        """
        if not self.can_finish_redeem(redemption_ticket):
            msg = "Shift withdrawal batch or timelock is pending"
            raise self._unavailable(msg, redemption_ticket.owner, "redeem")
        return self.contract.functions.withdraw()

    def estimate_redemption_delay(self) -> datetime.timedelta:
        """Return the lock duration. Batch resolution can take longer."""
        return self.vault.get_estimated_lock_up()

    def get_redemption_delay_over(self, address: HexAddress | str) -> datetime.datetime | None:
        """Return the recorded unlock time, independent of current settings.

        :param address: Custody account whose shares are escrowed.
        :return: Naive UTC unlock time, or ``None`` without an escrow.
        """
        _, _, _, unlock = self._fetch_withdrawal_status(Web3.to_checksum_address(address))
        return native_datetime_utc_fromtimestamp(unlock) if unlock else None

    def fetch_pending_redemption_value(self, ticket: ShiftRedemptionTicket, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Value escrowed shares until the operator fixes the payout.

        Before batch resolution, use the vault's published share price.
        After resolution, use the assets owed even if the timelock is active.

        :param ticket: Mined withdrawal request identifying the escrow.
        :param block_identifier: Block at which to read escrow and value.
        :return: Value in denomination token units, or ``None`` after escrow clears.
        :raise VaultRequestInvariantViolation: If the live escrow belongs to a different request.
        """
        block = self.web3.eth.get_block(block_identifier)["number"]
        status, shares, assets, _ = self._fetch_checked_withdrawal_status(ticket, block)
        if status == 0:
            return None
        if status >= _WITHDRAWAL_RESOLVED:
            return self.vault.denomination_token.convert_to_decimals(assets)
        return self.estimate_redeem(ticket.owner, self.vault.share_token.convert_to_decimals(shares), block)

    def serialize_deposit_ticket(self, ticket: ShiftDepositTicket) -> dict:
        return {**super().serialize_deposit_ticket(ticket), "shift_expiry": ticket.expiry}

    def reconstruct_deposit_ticket(self, data: dict) -> ShiftDepositTicket:
        ticket = super().reconstruct_deposit_ticket(data)
        return ShiftDepositTicket(ticket.vault_address, ticket.owner, ticket.to, ticket.raw_amount, ticket.tx_hash, ticket.gas_used, ticket.block_number, ticket.block_timestamp, int(data["shift_expiry"]))

    def serialize_redemption_ticket(self, ticket: ShiftRedemptionTicket) -> dict:
        return {**super().serialize_redemption_ticket(ticket), "shift_batch": str(ticket.batch), "shift_requested_at": ticket.requested_at, "shift_unlock_at": ticket.unlock_at}

    def reconstruct_redemption_ticket(self, data: dict) -> ShiftRedemptionTicket:
        return ShiftRedemptionTicket(data["vault_address"], Web3.to_checksum_address(data["vault_owner"]), Web3.to_checksum_address(data["vault_to"]), int(data["vault_raw_amount"]), HexBytes(data["vault_request_tx_hash"]), int(data["shift_batch"]), int(data["shift_requested_at"]), int(data["shift_unlock_at"]))

    def analyse_deposit(self, claim_tx_hash: HexBytes | str, deposit_ticket: ShiftDepositTicket | None) -> DepositRedeemEventAnalysis | DepositRedeemEventFailure:
        """Verify the exact deposit assets and minted shares in the claim.

        :param claim_tx_hash: Transaction that funded the approved deposit.
        :param deposit_ticket: Original custody request.
        :return: Observed settlement, or a failure for a revert or missing ticket.
        :raise VaultRequestInvariantViolation: If the receipt and request disagree.
        """
        return self._analyse(HexBytes(claim_tx_hash), deposit_ticket, "deposit")

    def analyse_redemption(self, claim_tx_hash: HexBytes | str, redemption_ticket: ShiftRedemptionTicket | None) -> DepositRedeemEventAnalysis | DepositRedeemEventFailure:
        """Verify the exact payout to custody and burned escrowed shares.

        :param claim_tx_hash: Transaction that collected the batch payout.
        :param redemption_ticket: Original custody escrow request.
        :return: Observed settlement, or a failure for a revert or missing ticket.
        :raise VaultRequestInvariantViolation: If the receipt and escrow disagree.
        """
        return self._analyse(HexBytes(claim_tx_hash), redemption_ticket, "redeem")

    def _analyse(self, tx_hash: HexBytes, ticket: ShiftDepositTicket | ShiftRedemptionTicket | None, direction: Literal["deposit", "redeem"]) -> DepositRedeemEventAnalysis | DepositRedeemEventFailure:
        receipt = self.web3.eth.get_transaction_receipt(tx_hash)
        if ticket is None or receipt["status"] != 1:
            return DepositRedeemEventFailure(tx_hash=tx_hash, revert_reason="Shift analysis requires a successful claim and its request ticket", protocol="Shift", vault_address=self.vault.address, direction=direction, phase="claim", receipt_status=receipt["status"])
        owner = Web3.to_checksum_address(ticket.owner)
        timestamp = self.web3.eth.get_block(receipt["blockHash"])["timestamp"]
        deposit = direction == "deposit"
        self._check_ticket(ticket, direction)
        event = self._check_event(receipt, "Deposited" if deposit else "Withdrawn", owner, direction)
        if deposit:
            self._check_deposit_claim(ticket, event, timestamp)
        elif not self._fetch_checked_withdrawal_status(ticket, receipt["blockNumber"] - 1)[0]:
            raise self._invariant(owner, direction)
        share = self.vault.share_token
        share_from, share_to = (ZERO_ADDRESS, owner) if deposit else (self.contract.address, ZERO_ADDRESS)
        transfers = share.contract.events.Transfer().process_receipt(receipt, errors=DISCARD)
        raw_shares = sum(x["args"]["value"] for x in transfers if x["address"] == share.address and x["args"]["from"] == share_from and x["args"]["to"] == share_to)
        token = self.vault.denomination_token
        if deposit:
            asset_from = owner
            asset_to = self.contract.functions.executor().call(block_identifier=receipt["blockNumber"])
        else:
            asset_from, asset_to = self.contract.address, owner
        transfers = token.contract.events.Transfer().process_receipt(receipt, errors=DISCARD)
        raw_amount = sum(x["args"]["value"] for x in transfers if x["address"] == token.address and x["args"]["from"] == asset_from and x["args"]["to"] == asset_to)
        matches_ticket = raw_amount == ticket.raw_amount if deposit else raw_shares == ticket.raw_shares
        if not raw_shares or not raw_amount or raw_amount != event["args"]["amount"] or not matches_ticket:
            raise self._invariant(owner, direction)
        return DepositRedeemEventAnalysis(owner, owner, token.convert_to_decimals(raw_amount), share.convert_to_decimals(raw_shares), tx_hash, receipt["blockNumber"], native_datetime_utc_fromtimestamp(timestamp))

    def _check_deposit_claim(self, ticket: ShiftDepositTicket, claim: EventData, timestamp: int) -> None:
        """Attribute a funded call to its request, including in the same block.

        :param ticket: Receipt-bound request to reconcile.
        :param claim: Custody's funded deposit event.
        :param timestamp: Claim block time in Unix seconds.
        :raise VaultRequestInvariantViolation: If the claim used a different intent.
        """
        owner = ticket.owner
        block = claim["blockNumber"]
        if ticket.block_number > block or timestamp > ticket.expiry:
            raise self._invariant(owner, "deposit")
        events = self._fetch_deposit_events(owner, claim["blockHash"])
        preceding = [event for event in events if event["logIndex"] < claim["logIndex"]]
        # An approval does not replace an intent. A new request or a funded
        # deposit does. Compare ordered logs before falling back to parent state.
        last_change = next((event for event in reversed(preceding) if event["event"] != "DepositAllowed"), None)
        if ticket.block_number == block:
            if last_change is None or last_change["event"] != "DepositRequested" or last_change["transactionHash"] != ticket.tx_hash:
                raise self._invariant(owner, "deposit")
            approval = preceding[-1]
            if approval["event"] != "DepositAllowed" or approval["args"]["expirationTime"] != ticket.expiry:
                raise self._invariant(owner, "deposit")
        else:
            _, expiry = self._fetch_deposit_state(owner, block - 1)
            if last_change is not None or expiry != ticket.expiry:
                raise self._invariant(owner, "deposit")
            self._check_live_deposit_request(ticket, self.web3.eth.get_block(block - 1))
