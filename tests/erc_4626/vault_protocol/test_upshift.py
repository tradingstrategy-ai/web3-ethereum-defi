"""Test Upshift vault metadata"""

import datetime
import os
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import flaky
import pytest
from web3 import Web3

from eth_defi.abi import ZERO_ADDRESS_STR
from eth_defi.erc_4626.classification import create_vault_instance, create_vault_instance_autodetect
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.upshift.deposit_redeem import UpshiftMultiAssetDepositManager
from eth_defi.erc_4626.vault_protocol.upshift.vault import UpshiftMultiAssetHistoricalReader, UpshiftVault
from eth_defi.event_reader.multicall_batcher import read_multicall_historical
from eth_defi.provider.anvil import AnvilLaunch, fund_erc20_on_anvil
from eth_defi.provider.multi_provider import MultiProviderWeb3Factory, create_multi_provider_web3
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import AVALANCHE_MIDNIGHT_BLOCK, ETHEREUM_MIDNIGHT_BLOCK
from eth_defi.token import USDC_NATIVE_TOKEN, TokenDiskCache
from eth_defi.vault.base import WithdrawalDelayType
from eth_defi.vault.deposit_redeem import VaultFlowUnavailable
from eth_defi.vault.fee import VaultFeeMode
from eth_defi.vault.risk import VaultTechnicalRisk

JSON_RPC_ETHEREUM = os.environ.get("JSON_RPC_ETHEREUM")
JSON_RPC_AVALANCHE = os.environ.get("JSON_RPC_AVALANCHE")

pytestmark = pytest.mark.skipif(JSON_RPC_ETHEREUM is None, reason="JSON_RPC_ETHEREUM needed to run these tests")

UPSHIFT_MULTI_ASSET_FORK_BLOCK = 25_405_251
UPSHIFT_TORI_VAULT = "0xcd69123b3FBBfC666E1f6a501da27B564C00De54"
UPSHIFT_CTUSD_VAULT = "0xc87DBBB8C67e4F19fCD2E297c05937567b2572Ce"
UPSHIFT_NEMO_USDC_VAULT = "0x955256B31097dDf47a9E47A95aDfDFB4460D8522"
UPSHIFT_SENTORA_USD_EARN_VAULT = "0x74ad2f789ed583dbd141bbdafc673fe1f033718b"
UPSHIFT_SENTORA_ONE_UNIT_RAW_SHARES = 969_683
UPSHIFT_SENTORA_INSTANT_REDEMPTION_FEE = 0.002
UPSHIFT_GAMMA_BTC_VAULT = "0x3e4ef6ccc7e4a045c9d3f48b08813d59df14e256"
UPSHIFT_GAMMA_BTC_MANAGEMENT_FEE = 0.005
UPSHIFT_GAMMA_BTC_PERFORMANCE_FEE = 0.1
EIGHTEEN_DECIMALS = 18
UPSHIFT_TORI_HISTORY_START_BLOCK = 25_355_071
UPSHIFT_TORI_HISTORY_STEP_BLOCKS = 7_200
UPSHIFT_TORI_HISTORY_SAMPLE_COUNT = 8
UPSHIFT_TORI_HISTORY_END_BLOCK = UPSHIFT_TORI_HISTORY_START_BLOCK + UPSHIFT_TORI_HISTORY_STEP_BLOCKS * UPSHIFT_TORI_HISTORY_SAMPLE_COUNT


@pytest.fixture(scope="module")
def anvil_ethereum_fork(anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Share the established fixed Ethereum fork for Upshift metadata tests."""
    return anvil_fork_pool.get_launch(JSON_RPC_ETHEREUM, UPSHIFT_MULTI_ASSET_FORK_BLOCK)


@pytest.fixture(scope="module")
def web3(anvil_ethereum_fork: AnvilLaunch) -> Web3:
    """Connect to the shared deterministic Upshift fork."""
    return create_multi_provider_web3(anvil_ethereum_fork.json_rpc_url)


@pytest.fixture(scope="module")
def anvil_sentora_deposit_fork(anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Share the canonical fixed Ethereum fork for Sentora tests."""
    return anvil_fork_pool.get_launch(JSON_RPC_ETHEREUM, ETHEREUM_MIDNIGHT_BLOCK)


@pytest.fixture(scope="module")
def sentora_web3(anvil_sentora_deposit_fork: AnvilLaunch) -> Web3:
    """Connect to the deterministic Sentora lifecycle fork."""
    return create_multi_provider_web3(anvil_sentora_deposit_fork.json_rpc_url)


@pytest.fixture
def sentora_snapshot(anvil_sentora_deposit_fork: AnvilLaunch) -> Iterator[None]:
    """Restore the shared Sentora fork after a mutating lifecycle test."""
    yield from evm_snapshot_revert(anvil_sentora_deposit_fork)


@pytest.mark.xdist_group("fork:ethereum:upshift-metadata")
def test_upshift(
    web3: Web3,
):
    """Read Upshift vault metadata.

    Example vault: https://etherscan.io/address/0x69fc3f84fd837217377d9dae0212068ceb65818e
    """

    vault = create_vault_instance_autodetect(
        web3,
        vault_address="0x69fc3f84fd837217377d9dae0212068ceb65818e",
    )

    assert isinstance(vault, UpshiftVault)
    assert vault.get_protocol_name() == "Upshift"
    assert vault.features == {ERC4626Feature.upshift_like}
    assert vault.get_deposit_manager().get_min_deposit() == Decimal("0.000002")

    # Vault name should contain "Upshift"
    assert "Upshift" in vault.name
    assert vault.name == "Upshift AZT"
    assert vault.symbol == "upAZT"

    # Instant redemption fees sit outside the shared fee schema
    assert vault.has_custom_fees() is True
    assert vault.get_management_fee("latest") == 0.0
    assert vault.get_performance_fee("latest") == 0.0
    assert vault.get_fee_mode() == VaultFeeMode.internalised_skimming

    # Upshift uses a daily claim processing system
    assert vault.get_estimated_lock_up().days == 1

    # Vault link should point to the Upshift app
    link = vault.get_link()
    assert "app.upshift.finance" in link
    assert "0x69FC3f84FD837217377d9Dae0212068cEB65818e" in link  # Checksummed address

    # Risk level should be None (not yet assessed)
    assert vault.get_risk() is VaultTechnicalRisk.severe

    # Check maxDeposit/maxRedeem with address(0)
    max_deposit = vault.vault_contract.functions.maxDeposit(ZERO_ADDRESS_STR).call()
    max_redeem = vault.vault_contract.functions.maxRedeem(ZERO_ADDRESS_STR).call()
    assert max_deposit >= 0
    assert max_redeem >= 0

    # Upshift doesn't support address(0) checks for maxDeposit/maxRedeem
    assert vault.can_check_redeem() is False


# CI flaky since 2026-07-24: archive-backed Anvil reads timed out under xdist;
# case 1 passed on retry in the same CI run and both cases pass locally.
@flaky.flaky
@pytest.mark.xdist_group("fork:ethereum:upshift-metadata")
@pytest.mark.parametrize(
    "case",
    [
        (UPSHIFT_TORI_VAULT, "Tori Ecosystem Vault", "etrUSD", "trUSD", 18, None),
        (UPSHIFT_CTUSD_VAULT, "Earn ctUSD", "EctUSD", "USDC", 6, "Upshift depositCap() has been reached"),
    ],
)
def test_upshift_multi_asset_vault_metadata(
    web3: Web3,
    case: tuple[str, str, str, str, int, str | None],
):
    """Read Upshift multi-asset vault metadata.

    These vaults use the Upshift ``multiAssetVault`` implementation where the
    vault proxy exposes ``getSharePrice()`` and ``getTotalAssets()``, while
    ``lpTokenAddress()`` points to the ERC-20 share token.

    Tori: https://etherscan.io/address/0xcd69123b3FBBfC666E1f6a501da27B564C00De54
    Earn ctUSD: https://etherscan.io/address/0xc87DBBB8C67e4F19fCD2E297c05937567b2572Ce
    Implementation: https://etherscan.io/address/0xEB5f80aCEa6060764E91c185bE93752Ab40F01c2#code
    """

    vault_address, expected_name, expected_symbol, expected_accounting_symbol, expected_share_decimals, expected_deposit_closed_reason = case

    vault = create_vault_instance_autodetect(
        web3,
        vault_address=vault_address,
    )

    assert isinstance(vault, UpshiftVault)
    assert vault.get_protocol_name() == "Upshift"
    assert vault.features == {ERC4626Feature.upshift_like, ERC4626Feature.upshift_multi_asset_like}
    assert vault.multi_asset_like is True
    assert vault.get_deposit_manager().get_min_deposit() is None

    assert vault.name == expected_name
    assert vault.symbol == expected_symbol
    assert vault.share_token.decimals == expected_share_decimals
    denomination_tokens = vault.fetch_all_denomination_tokens()
    assert denomination_tokens
    assert vault.denomination_token.symbol == expected_accounting_symbol
    # The verified withdrawal implementation pays ``asset()``, independently
    # of extra accepted inputs. Tori must retain trUSD accounting for USDC deposits.
    payout_address = vault.upshift_contract.functions.asset().call()
    assert vault.denomination_token.address_lower == payout_address.lower()
    assert denomination_tokens[0].address_lower == payout_address.lower()
    if vault_address == UPSHIFT_TORI_VAULT:
        assert vault.denomination_token.decimals == 18
        assert USDC_NATIVE_TOKEN[1].lower() in {token.address_lower for token in denomination_tokens}

    assert isinstance(vault.get_historical_reader(stateful=False), UpshiftMultiAssetHistoricalReader)
    assert vault.fetch_share_price(UPSHIFT_MULTI_ASSET_FORK_BLOCK) > 0
    assert vault.get_deposit_manager_capability().as_dict() == {
        "can_deposit": True,
        "can_redeem": True,
        "deposit_flow": "synchronous",
        "redemption_flow": "asynchronous",
        "supports_anvil_settlement": True,
        "deposit_assets": [token.address for token in denomination_tokens],
    }
    assert vault.fetch_total_assets(UPSHIFT_MULTI_ASSET_FORK_BLOCK) > 0
    assert vault.fetch_total_supply(UPSHIFT_MULTI_ASSET_FORK_BLOCK) > 0
    assert vault.fetch_available_liquidity(UPSHIFT_MULTI_ASSET_FORK_BLOCK) is None
    assert vault.fetch_deposit_closed_reason() == expected_deposit_closed_reason
    assert vault.fetch_redemption_closed_reason() == "Upshift withdrawalsPaused() is true"
    assert vault.can_check_deposit() is False

    assert isinstance(vault.get_deposit_manager(), UpshiftMultiAssetDepositManager)

    link = vault.get_link()
    assert "app.upshift.finance" in link
    assert Web3.to_checksum_address(vault_address) in link


@pytest.mark.xdist_group("fork:ethereum:upshift-metadata")
def test_upshift_nemo_withdrawal_period(web3: Web3) -> None:
    """NEMO exports its vault-specific Upshift withdrawal timelock."""
    vault = create_vault_instance_autodetect(web3, vault_address=UPSHIFT_NEMO_USDC_VAULT)

    assert isinstance(vault, UpshiftVault)
    assert vault.multi_asset_like is True

    period = vault.get_withdrawal_period()
    configured_lag = vault.upshift_contract.functions.lagDuration().call()

    assert period is not None
    assert period.min_period == datetime.timedelta(seconds=configured_lag)
    assert period.max_period == datetime.timedelta(seconds=configured_lag)
    assert period.delay_type is WithdrawalDelayType.delay


@pytest.mark.xdist_group("fork:ethereum:midnight")
@pytest.mark.parametrize("alternative_asset", [None, "USDT"], ids=("denomination-default", "explicit-alternative"))
def test_upshift_sentora_multi_asset_deposit_lifecycle(sentora_web3: Web3, sentora_snapshot: None, monkeypatch: pytest.MonkeyPatch, alternative_asset: str | None) -> None:
    """Exercise ordinary denomination deposits and the explicit alternative API.

    The request contains its required ERC-20 approval followed by Upshift's
    non-ERC-4626 ``deposit(asset, assets, receiver)`` call. At this fixed block,
    one unit of USDC or the explicit USDT input mints the same shares. Fund
    the Anvil account directly without relying on a mutable mainnet holder.
    """
    del sentora_snapshot
    vault = create_vault_instance_autodetect(sentora_web3, vault_address=UPSHIFT_SENTORA_USD_EARN_VAULT)
    assert isinstance(vault, UpshiftVault)
    manager = vault.get_deposit_manager()
    assert isinstance(manager, UpshiftMultiAssetDepositManager)

    owner = sentora_web3.eth.accounts[0]
    asset = vault.denomination_token if alternative_asset is None else next(asset for asset in manager.fetch_accepted_assets() if asset.symbol == alternative_asset)
    raw_amount = asset.convert_to_raw(Decimal(1))
    capability = vault.get_deposit_manager_capability()
    assert capability.as_initial_public_schema() == {
        "can_deposit": True,
        "can_redeem": True,
        "deposit_flow": "synchronous",
        "redemption_flow": "asynchronous",
        "supports_anvil_settlement": True,
        "deposit_assets": [token.address for token in manager.fetch_accepted_assets()],
    }
    assert manager.has_synchronous_deposit() is True
    assert manager.has_synchronous_redemption() is False
    assert manager.can_create_deposit_request(owner) is True
    assert manager.can_create_redemption_request(owner) is False

    assert manager.estimate_deposit(owner, Decimal(1)) == Decimal("0.969683")
    assert manager.estimate_redeem(owner, Decimal(1)) > 0

    assert manager.estimate_deposit_for_asset(owner, Decimal(1), asset.address) == Decimal("0.969683")
    max_deposit = manager.fetch_max_deposit_for_asset(asset.address)
    assert max_deposit == asset.convert_to_raw(Decimal(100_000_000))
    eighteen_decimal_asset = next(token for token in manager.fetch_accepted_assets() if token.decimals == EIGHTEEN_DECIMALS)
    assert manager.estimate_deposit_for_asset(owner, Decimal(1), eighteen_decimal_asset.address) == Decimal("0.969683")
    eighteen_decimal_max_deposit = manager.fetch_max_deposit_for_asset(eighteen_decimal_asset.address)
    assert eighteen_decimal_asset.convert_to_decimals(eighteen_decimal_max_deposit) == asset.convert_to_decimals(max_deposit)

    # The generic limit uses the denomination even if catalogue ordering changes.
    monkeypatch.setattr(manager, "fetch_accepted_assets", lambda: (eighteen_decimal_asset, asset, vault.denomination_token))
    hook_limit = manager.fetch_depositable_raw_assets(owner)
    assert hook_limit == manager.fetch_max_deposit_for_asset(vault.denomination_token.address)
    assert hook_limit > 0

    with pytest.raises(VaultFlowUnavailable, match="protocol limits") as exc_info:
        manager.create_deposit_request(
            owner=owner,
            raw_amount=max_deposit + 1,
            accepted_asset=asset.address,
            check_enough_token=False,
        )
    assert exc_info.value.available_raw_amount == max_deposit
    assert exc_info.value.requested_raw_amount == max_deposit + 1

    fund_erc20_on_anvil(sentora_web3, asset.address, owner, raw_amount)
    deposit_ticket = manager.create_deposit_request(
        owner=owner,
        raw_amount=raw_amount,
        **({"accepted_asset": asset.address} if alternative_asset is not None else {}),
    ).broadcast()
    monkeypatch.setattr(manager, "fetch_accepted_assets", lambda: ())
    analysis = manager.analyse_deposit(deposit_ticket.tx_hash, deposit_ticket)
    assert analysis.denomination_amount == Decimal(1)
    assert analysis.share_count == Decimal("0.969683")
    assert vault.share_token.fetch_raw_balance_of(owner) == UPSHIFT_SENTORA_ONE_UNIT_RAW_SHARES
    assert manager.force_settle(None).settlement_required is False


@pytest.mark.xdist_group("fork:ethereum:upshift-metadata")
def test_upshift_multi_asset_fee_data(web3: Web3) -> None:
    """Read the complete shared fee model from Sentora USD Earn.

    Sentora USD Earn is an Upshift multi-asset vault with a separate 20-basis-
    point instant-redemption fee.  That fee is intentionally exposed through a
    protocol-specific accessor, not the standard queued-withdrawal field.

    :param web3:
        Web3 client connected to the deterministic Ethereum fork.
    """
    vault = create_vault_instance_autodetect(web3, vault_address=UPSHIFT_SENTORA_USD_EARN_VAULT)

    assert isinstance(vault, UpshiftVault)
    assert vault.multi_asset_like is True
    assert vault.has_custom_fees() is True
    assert vault.fetch_instant_redemption_fee("latest") == UPSHIFT_SENTORA_INSTANT_REDEMPTION_FEE

    fee_data = vault.get_fee_data()
    assert fee_data.fee_mode == VaultFeeMode.internalised_skimming
    assert fee_data.management == 0.0
    assert fee_data.performance == 0.0
    assert fee_data.deposit == 0.0
    assert fee_data.withdraw == 0.0


# CI flaky since 2026-07-24: the archive-backed fee read timed out on attempt 2;
# the identical test passed on attempt 1 without a code change.
@flaky.flaky
@pytest.mark.xdist_group("fork:ethereum:upshift-metadata")
def test_upshift_multi_asset_fee_units(web3: Web3) -> None:
    """Read non-zero Upshift multi-asset fees with their protocol-specific units.

    Management fees use basis points, while performance fees use parts per
    million in the verified ``TokenizedVault`` implementation.

    :param web3:
        Web3 client connected to the deterministic Ethereum fork.
    """
    vault = create_vault_instance_autodetect(web3, vault_address=UPSHIFT_GAMMA_BTC_VAULT)

    assert isinstance(vault, UpshiftVault)
    fee_data = vault.get_fee_data()
    assert fee_data.management == UPSHIFT_GAMMA_BTC_MANAGEMENT_FEE
    assert fee_data.performance == UPSHIFT_GAMMA_BTC_PERFORMANCE_FEE


@pytest.mark.xdist_group("fork:ethereum:midnight")
@pytest.mark.parametrize(
    ("vault_address", "expected_management_fee"),
    [
        # TokenizedAccount 0xa47e4dc2 with managementFeePercent() = 50
        ("0xeaa3b922e9febca37d1c02d2142a59595094c605", 0.005),
        # Older TokenizedAccount 0x1175f223 with managementFeePercent() = 100
        ("0x396a3f77ee1faf5a3c46e878ba7b7a2dcbe55517", 0.01),
        # LendingPoolv3 0xc0026e55 with managementFeePercent() = 150
        ("0xd684af965b1c17d628ee0d77cae94259c41260f4", 0.015),
    ],
)
def test_upshift_legacy_fee_data(sentora_web3: Web3, vault_address: str, expected_management_fee: float) -> None:
    """Read basis-point management fees from non-multi-asset Upshift vaults.

    These contracts take the management fee from vault assets and have no
    performance fee.

    :param sentora_web3: Web3 client connected to the canonical Ethereum fork.
    :param vault_address: Upshift Edge USDC, Multipli Upshift USDC or Ethena Growth sUSDe.
    :param expected_management_fee: Annual fee fraction at the fork block.
    """
    vault = create_vault_instance_autodetect(sentora_web3, vault_address=vault_address)

    assert isinstance(vault, UpshiftVault)
    assert vault.multi_asset_like is False
    fee_data = vault.get_fee_data()
    assert fee_data.fee_mode == VaultFeeMode.internalised_skimming
    assert fee_data.management == pytest.approx(expected_management_fee)
    assert fee_data.performance == 0.0
    assert fee_data.withdraw == 0.0


@pytest.mark.xdist_group("fork:ethereum:midnight")
def test_upshift_unreviewed_implementation_fees(sentora_web3: Web3, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep fees unknown when the proxy points to an unreviewed implementation.

    The fee unit differs between Upshift contract versions, so reading the
    getter of an unreviewed implementation could publish a wrong fee.

    :param sentora_web3: Web3 client connected to the canonical Ethereum fork.
    :param monkeypatch: Replaces the ERC-1967 implementation read.
    """
    vault = create_vault_instance_autodetect(sentora_web3, vault_address="0xeaa3b922e9febca37d1c02d2142a59595094c605")
    monkeypatch.setattr(
        "eth_defi.erc_4626.vault_protocol.upshift.vault.fetch_eip1967_implementation",
        lambda *args: "0x0000000000000000000000000000000000000001",
    )

    fee_data = vault.get_fee_data()
    assert fee_data.fee_mode is None
    assert fee_data.management is None
    assert fee_data.performance is None


@pytest.mark.skipif(JSON_RPC_AVALANCHE is None, reason="JSON_RPC_AVALANCHE needed to run this test")
@pytest.mark.xdist_group("fork:avalanche:midnight")
def test_upshift_lending_pool_v2_percent_fee(anvil_fork_pool: AnvilForkPool) -> None:
    """Read LendingPoolv2's whole-percent management fee.

    Upshift Avalanche AUSD uses LendingPoolv2 ``0x237f498c``, whose
    ``calculateManagementFee()`` divides by 100 instead of 10,000. The raw
    getter value 2 is therefore a 2% annual fee, not 2 basis points.

    :param anvil_fork_pool: Session fork pool for the canonical Avalanche block.
    """
    web3 = anvil_fork_pool.get_web3(JSON_RPC_AVALANCHE, AVALANCHE_MIDNIGHT_BLOCK)
    vault = create_vault_instance_autodetect(web3, vault_address="0x3408b22d8895753c9a3e14e4222e981d4e9a599e")

    assert isinstance(vault, UpshiftVault)
    fee_data = vault.get_fee_data()
    assert fee_data.fee_mode == VaultFeeMode.internalised_skimming
    assert fee_data.management == pytest.approx(0.02)
    assert fee_data.performance == 0.0


# CI flaky since 2026-07-22: a fixed-fork historical RPC read timed out; the
# retry passed in the same CI run without a code change.
@flaky.flaky
def test_upshift_tori_historical_reader_7d_share_price(
    tmp_path: Path,
):
    """Read seven days of Tori Ecosystem Vault historical share prices.

    The fixed range starts at the 2026-06-20 UTC block and samples eight daily
    points, giving a seven-day span between first and last sample. This covers
    the multi-asset Upshift reader path that uses ``getSharePrice()``,
    ``getTotalAssets()`` and the LP token ``totalSupply()``.
    """

    web3 = create_multi_provider_web3(JSON_RPC_ETHEREUM, hint="Ethereum RPC")
    web3factory = MultiProviderWeb3Factory(
        JSON_RPC_ETHEREUM,
        retries=2,
        skip_verification=True,
        expected_chain_id=1,
    )
    token_cache = TokenDiskCache(tmp_path / "tokens.sqlite")

    vault = create_vault_instance(
        web3,
        UPSHIFT_TORI_VAULT,
        features={ERC4626Feature.upshift_like, ERC4626Feature.upshift_multi_asset_like},
        token_cache=token_cache,
    )
    vault.first_seen_at_block = UPSHIFT_TORI_HISTORY_START_BLOCK

    reader = vault.get_historical_reader(stateful=False)
    calls = list(reader.construct_multicalls())
    combined_results = read_multicall_historical(
        chain_id=1,
        web3factory=web3factory,
        calls=calls,
        start_block=UPSHIFT_TORI_HISTORY_START_BLOCK,
        end_block=UPSHIFT_TORI_HISTORY_END_BLOCK,
        step=UPSHIFT_TORI_HISTORY_STEP_BLOCKS,
        max_workers=2,
        display_progress=False,
        require_multicall_result=True,
    )
    reads = [
        reader.process_result(
            block_number=combined_result.block_number,
            timestamp=combined_result.timestamp,
            call_results=combined_result.results,
        )
        for combined_result in combined_results
    ]

    reads = sorted(reads, key=lambda entry: entry.block_number)
    assert len(reads) == UPSHIFT_TORI_HISTORY_SAMPLE_COUNT
    assert reads[0].block_number == UPSHIFT_TORI_HISTORY_START_BLOCK
    assert reads[-1].block_number - reads[0].block_number == UPSHIFT_TORI_HISTORY_STEP_BLOCKS * (UPSHIFT_TORI_HISTORY_SAMPLE_COUNT - 1)
    assert reads[-1].timestamp - reads[0].timestamp >= datetime.timedelta(days=6, hours=20)

    assert all(read.vault.address == Web3.to_checksum_address(UPSHIFT_TORI_VAULT) for read in reads)
    assert all(read.errors is None for read in reads)
    assert all(read.share_price is not None and read.share_price > 0 for read in reads)
    assert all(read.total_assets is not None and read.total_assets > 0 for read in reads)
    assert all(read.total_supply is not None and read.total_supply > 0 for read in reads)
