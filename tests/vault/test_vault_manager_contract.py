"""Regression coverage for shared concrete managers and temporary recovery delays."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from hexbytes import HexBytes

from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.atoma.deposit_redeem import AtomaDepositManager
from eth_defi.erc_4626.vault_protocol.atoma.vault import AtomaVault
from eth_defi.erc_4626.vault_protocol.lagoon.deposit_redeem import LagoonDepositManager
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonVault
from eth_defi.erc_4626.vault_protocol.upshift.deposit_redeem import UpshiftMultiAssetDepositManager, UpshiftQueuedRedemptionTicket
from eth_defi.erc_4626.vault_protocol.upshift.vault import UpshiftVault
from eth_defi.vault.base import VaultSpec
from eth_defi.vault.deposit_redeem import VaultFlowUnavailable


@pytest.mark.parametrize("vault_type,manager_type", [(ERC4626Vault, ERC4626DepositManager), (LagoonVault, LagoonDepositManager), (AtomaVault, AtomaDepositManager)])
def test_shared_managers_remain_concrete(vault_type: type, manager_type: type) -> None:
    """Instantiate real managers so optional base hooks cannot make them abstract.

    1. Construct the actual adapter type without performing network reads.
    2. Instantiate its actual manager and verify the shared hook is optional.
    """
    # 1. Construct the actual adapter type without performing network reads.
    vault = object.__new__(vault_type)
    # 2. Instantiate its actual manager and verify the shared hook is optional.
    manager = manager_type(vault)
    assert manager.vault is vault
    assert not manager_type.__abstractmethods__


def test_upshift_sender_quota_uses_original_deposit_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use one preview observation for minted shares and sender quota value.

    A second latest-state preview can disagree with the first. The quota must
    receive the reference value accompanying the shares already checked.

    :param monkeypatch: Replace the preview helper with changing results.
    """
    owner = "0x1111111111111111111111111111111111111111"
    vault = MagicMock(spec=UpshiftVault)
    vault.web3 = MagicMock()
    vault.fetch_deposit_closed_reason.return_value = None
    vault.fetch_deposit_cap.return_value = 10_000_000
    vault.upshift_contract.functions.sendersWhitelistAddress.return_value.call.return_value = owner
    manager = UpshiftMultiAssetDepositManager(vault)
    asset = MagicMock()
    asset.convert_to_decimals.return_value = Decimal(1)
    preview = MagicMock(side_effect=[(1_000_000, 1_000_001), (1_000_000, 2_000_000)])
    monkeypatch.setattr(manager, "check_deposit_whitelist", lambda account: None)
    monkeypatch.setattr(manager, "_fetch_accepted_asset", lambda account, selected: asset)
    monkeypatch.setattr(manager, "_fetch_deposit_preview", preview)
    quota = MagicMock()
    monkeypatch.setattr("eth_defi.erc_4626.vault_protocol.upshift.deposit_redeem.get_deployed_contract", lambda *args: quota)

    manager.create_deposit_request(owner, raw_amount=1_000_000, check_max_deposit=False, check_enough_token=False)

    preview.assert_called_once_with(asset, 1_000_000, "latest")
    quota.functions.checkAndRecordDeposit.assert_called_once_with(owner, 1_000_001)
    quota.functions.checkAndRecordDeposit.return_value.call.assert_called_once_with({"from": vault.address})


def test_consumed_upshift_request_defers_for_indexer_lag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a consumed ticket unresolved when payout discovery is not indexed yet.

    1. Bind the real manager to mocked RPC/indexer transport boundaries.
    2. Refuse stale index height with a temporary typed flow error.
    3. Defer consumed-ticket valuation without marking an aggregate or zero payout.
    """
    # 1. Bind the real manager to mocked RPC/indexer transport boundaries.
    vault = object.__new__(UpshiftVault)
    vault.spec = VaultSpec(1, "0x74aD2F789Ed583DBd141bbdafC673fE1F033718b")
    vault.web3 = MagicMock()
    vault.web3.eth.block_number = 100
    vault.web3.eth.get_transaction_receipt.return_value = {"blockNumber": 100}
    vault.__dict__["vault_contract"] = MagicMock()
    vault.vault_contract.functions.getBurnableAmountByReceiver.return_value.call.return_value = 0
    manager = UpshiftMultiAssetDepositManager(vault)
    owner = "0x1111111111111111111111111111111111111111"
    ticket = UpshiftQueuedRedemptionTicket(vault_address=vault.address, owner=owner, to=owner, raw_shares=10, tx_hash=HexBytes("0x" + "12" * 32), year=2026, month=7, day=27, claimable_epoch=1785110400)
    # Only transport observations are substituted; actual manager refusal logic runs.
    monkeypatch.setattr("eth_defi.hypersync.utils.configure_hypersync_from_env", lambda web3: SimpleNamespace(hypersync_client=MagicMock()))
    monkeypatch.setattr("eth_defi.erc_4626.vault_protocol.upshift.deposit_redeem.run_vault_flow_log_fetch", lambda awaitable: 100)
    # 2. Refuse stale index height with a temporary typed flow error.
    with pytest.raises(VaultFlowUnavailable, match="indexer is behind"):
        manager.fetch_completed_redemption_tx_hash(ticket)
    # 3. Defer consumed-ticket valuation without marking an aggregate or zero payout.
    with pytest.raises(VaultFlowUnavailable, match="payout receipt recovery"):
        manager.fetch_pending_redemption_value(ticket)


@pytest.mark.parametrize(
    "consumed_at,error",
    [(None, None), (100, "indexer is behind"), (99, "no indexed transaction proves its payout")],
    ids=["unpaid", "not-indexed-yet", "unrecognised"],
)
def test_upshift_missing_payout_is_explained(monkeypatch: pytest.MonkeyPatch, consumed_at: int | None, error: str | None) -> None:
    """Blame indexer lag only when the payout is newer than the index.

    The index normally trails the head by a block. Reporting every missing
    payout as lag hid that an indexed payout had not been recognised.

    1. Place the index one block behind the head. The only vault payment to
       the receiver burns no escrowed shares, so it is not a dated payout.
    2. Check the outcome for the block in which the request was consumed.
    3. Check the search was complete and the other payment was never decoded.
    """
    # 1. Place the index one block behind the head. The only vault payment to
    # the receiver burns no escrowed shares, so it is not a dated payout.
    head, indexed = 100, 99
    vault = MagicMock(spec=UpshiftVault)
    vault.address = "0x74aD2F789Ed583DBd141bbdafC673fE1F033718b"
    vault.multi_asset_like = True
    vault.web3 = MagicMock()
    vault.web3.eth.block_number = head
    vault.web3.eth.get_transaction_receipt.return_value = {"blockNumber": 90}
    vault.upshift_contract.functions.getBurnableAmountByReceiver.return_value.call.side_effect = lambda block_identifier: 10 if consumed_at is None or block_identifier < consumed_at else 0
    owner = "0x1111111111111111111111111111111111111111"
    ticket = UpshiftQueuedRedemptionTicket(vault_address=vault.address, owner=owner, to=owner, raw_shares=10, tx_hash=HexBytes("0x" + "12" * 32), year=2026, month=7, day=27, claimable_epoch=1785110400)
    module = "eth_defi.erc_4626.vault_protocol.upshift.deposit_redeem"
    search = MagicMock(return_value=[SimpleNamespace(transaction_hash="0x" + "34" * 32)])
    monkeypatch.setattr("eth_defi.hypersync.utils.configure_hypersync_from_env", lambda web3: SimpleNamespace(hypersync_client=MagicMock()))
    monkeypatch.setattr(f"{module}.run_vault_flow_log_fetch", lambda awaitable: indexed + 1)
    monkeypatch.setattr(f"{module}.get_topic_signature_from_event", lambda event: "0x")
    monkeypatch.setattr(f"{module}.fetch_vault_flow_logs_hypersync", search)
    manager = UpshiftMultiAssetDepositManager(vault)
    # 2. Check the outcome for the block in which the request was consumed.
    if error is None:
        assert manager.fetch_completed_redemption_tx_hash(ticket) is None
    else:
        with pytest.raises(VaultFlowUnavailable, match=error):
            manager.fetch_completed_redemption_tx_hash(ticket)
    # 3. Check the search was complete and the other payment was never decoded.
    assert search.call_args.kwargs["require_complete"] is True
    vault.web3.eth.get_transaction.assert_not_called()
