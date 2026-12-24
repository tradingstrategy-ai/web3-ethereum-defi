"""Euler Vault Kit and EulerEarn integrations.

- EVK (Euler Vault Kit): Credit vaults with borrowing functionality
  https://github.com/euler-xyz/euler-vault-kit
  Metadata repo: https://github.com/euler-xyz/euler-labels/blob/master/130/vaults.json

- EulerEarn: Metamorpho-based metavault for yield aggregation on top of EVK
  https://github.com/euler-xyz/euler-earn
  Documentation: https://docs.euler.finance/developers/euler-earn/
"""

import datetime
import logging
from decimal import Decimal
from functools import cached_property
from typing import Iterable

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput

from eth_defi.abi import ZERO_ADDRESS_STR, get_deployed_contract
from eth_defi.chain import get_chain_name
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.erc_4626.vault_protocol.euler.deposit_redeem import EulerEarnDepositManager
from eth_defi.erc_4626.vault_protocol.euler.offchain_metadata import EulerVaultMetadata, fetch_euler_vault_metadata
from eth_defi.erc_4626.vault_protocol.euler.tags import get_strategy_tags as get_euler_strategy_tags
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.types import Percent
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, VaultHistoricalRead, VaultHistoricalReader, VaultTechnicalRisk, WithdrawalPeriod
from eth_defi.vault.flag import BAD_FLAGS, get_vault_special_flags
from eth_defi.vault.strategy_tag import StrategyTag
from eth_defi.vault.withdrawal_capacity_readers import euler_observation

logger = logging.getLogger(__name__)

#: Keccak signatures for Euler EVK multicall
CASH_SIGNATURE = Web3.keccak(text="cash()")[0:4]
TOTAL_BORROWS_SIGNATURE = Web3.keccak(text="totalBorrows()")[0:4]
INTEREST_FEE_SIGNATURE = Web3.keccak(text="interestFee()")[0:4]
HOOK_CONFIG_SIGNATURE = Web3.keccak(text="hookConfig()")[0:4]

#: EVK operation bitmap values from ``Constants.sol``.
EULER_OP_DEPOSIT = 1 << 0
EULER_OP_MINT = 1 << 1

#: Reviewed EVK factory and dispatcher pair by chain.
EVK_MINIMUM_DEPOSIT_DEPLOYMENTS = {
    1: (
        "0x29A56a1b8214D9cF7c5561811750D5cBDb45CC8e",
        "0x8Ff1C814719096b61aBf00Bb46EAd0c9A529Dd7D",
    ),
    56: (
        "0x7F53E2755eB3c43824E162F7F6F087832B9C9Df6",
        "0xB236413f1A8Fd4C5D5545ecAaC5e64fF686afe4e",
    ),
    143: (
        "0xba4Dd672062dE8FeeDb665DD4410658864483f1E",
        "0xef17750D3a162E28a302E266c474ff8989d60ECD",
    ),
    146: (
        "0xF075cC8660B51D0b8a4474e3f47eDAC5fA034cFB",
        "0x11f95aaa59F1AD89576c61E3C9Cd24DF1FdCF46f",
    ),
    999: (
        "0xcF5552580fD364cdBBFcB5Ae345f75674c59273A",
        "0x05de079A28386135E048369cdf0Bc4D326d5EBDF",
    ),
    8453: (
        "0x7f321498A801A191a93C840750ed637149dDf8D0",
        "0x30a9A9654804F1e5b3291a86E83EdeD7cF281618",
    ),
    9745: (
        "0x42388213C6F56D7E1477632b58Ae6Bba9adeEeA3",
        "0x8346BeBaA0789Eb92CFfCC07033b8bF9f3eFdcAB",
    ),
    42161: (
        "0x78Df1CF5bf06a7f27f2ACc580B934238C1b80D50",
        "0x832fF4011A3164ea76ceA06A313EE0B6CD72ba96",
    ),
    43114: (
        "0xaf4B4c18B17F6a2B32F6c398a3910bdCD7f26181",
        "0x29E9b639e165d919FEcf02521F8A9dA0492D4f21",
    ),
    59144: (
        "0x84711986Fd3BF0bFe4a8e6d7f4E22E67f7f27F04",
        "0x58270C41552Bb2bef3Dc4e103b6f0c226032f007",
    ),
    80094: (
        "0x5C13fb43ae9BAe8470f646ea647784534E9543AF",
        "0x402598Ac4034D24f2cB37BDb0721A67365aD19BD",
    ),
}

#: Monad mainnet chain id.
MONAD_CHAIN_ID = 143


#: AlphaGrowth's Euler Light frontend for Monad EVK vaults that Euler's
#: official frontend cannot list because they use Balancer LP tokens as collateral.
ALPHAGROWTH_EULER_LIGHT_BASE_URL = "https://euler.alphagrowth.io"

#: AlphaGrowth-curated Monad EVK vaults that need the Euler Light frontend.
#:
#: Kyril from AlphaGrowth explained that these vaults have custom Balancer LP
#: collateral support, so Euler cannot list them on the official frontend.
#: AlphaGrowth curates its Euler vaults with governorAdmin
#: ``0x4f894Bfc9481110278C356adE1473eBe2127Fd3C``, but only these two Monad
#: vaults currently need this custom frontend link.
ALPHAGROWTH_EULER_LIGHT_MONAD_METADATA: dict[str, EulerVaultMetadata] = {
    "0x438cedce647491b1d93a73d491ec19a50194c222": {
        "name": "AlphaGrowth AUSD Borrow Vault",
        "description": "Borrow AUSD against Balancer BPT collateral.",
        "entity": "alphagrowth",
        "entities": ["alphagrowth", "balancer", "euler"],
        "product": "ausd-bpt-leverage",
        "product_name": "Stablecoin BPT Leverage",
    },
    "0x75b6c392f778b8bcf9bdb676f8f128b4dd49ac19": {
        "name": "AlphaGrowth WMON Borrow Vault",
        "description": "Borrow WMON against Balancer BPT collateral.",
        "entity": "alphagrowth",
        "entities": ["alphagrowth", "balancer", "euler"],
        "product": "wmon-bpt-leverage",
        "product_name": "WMON BPT Leverage",
    },
}

ALPHAGROWTH_EULER_LIGHT_MONAD_VAULTS = frozenset(ALPHAGROWTH_EULER_LIGHT_MONAD_METADATA.keys())


#: Usual's bUSD0 Zero Rate Vault is detected through the EulerEarn-compatible
#: supply queue interface, but it is not listed in Euler's public Earn metadata.
#: Euler's app therefore displays ``Unable to load Vault`` for this address.
#: Fira maintains the vault's working user interface.
#:
#: Source: https://app.fira.money/market/busd0-usd0?type=variable
FIRA_EULER_EARN_VAULT_LINKS: dict[tuple[int, str], str] = {
    (1, "0xfe7c47895edb12a990b311df33b90cfea1d44c24"): "https://app.fira.money/market/busd0-usd0?type=variable",
}


def is_alphagrowth_euler_light_vault(chain_id: int, vault_address: str) -> bool:
    """Check if an Euler EVK vault should link to AlphaGrowth's Euler Light UI.

    AlphaGrowth hosts a dedicated Euler Light interface for its Monad EVK vaults
    that cannot be listed on Euler's official frontend because of their custom
    Balancer LP token collateral handling. This helper is deliberately based on
    the explicit unlisted vault addresses, instead of governorAdmin discovery,
    because other AlphaGrowth-curated Euler vaults can still use the normal
    Euler frontend.

    :param chain_id:
        EVM chain id for the vault.

    :param vault_address:
        ERC-4626 vault contract address.

    :return:
        ``True`` if the vault should use the AlphaGrowth Euler Light frontend.
    """
    return chain_id == MONAD_CHAIN_ID and vault_address.lower() in ALPHAGROWTH_EULER_LIGHT_MONAD_VAULTS


def get_alphagrowth_euler_light_metadata(chain_id: int, vault_address: str) -> EulerVaultMetadata | None:
    """Get AlphaGrowth-specific metadata for Monad Euler Light vaults.

    AlphaGrowth maintains labels for its Euler Light frontend in
    ``alphagrowth/ag-euler-balancer-labels``.  The source labels identify the
    AUSD vault as ``AUSD Borrow Vault`` and the WMON vault as
    ``WMON Borrow Vault`` with ``alphagrowth`` as the entity.  We prefix the
    display names with ``AlphaGrowth`` so our current curator detection, which
    matches against vault names, can recognise these vaults without a separate
    on-chain governorAdmin lookup.

    Source:
    https://github.com/alphagrowth/ag-euler-balancer-labels/tree/main/143

    :param chain_id:
        EVM chain id for the vault.

    :param vault_address:
        ERC-4626 vault contract address.

    :return:
        Metadata override for AlphaGrowth Euler Light vaults, or ``None``.
    """
    if chain_id != MONAD_CHAIN_ID:
        return None
    return ALPHAGROWTH_EULER_LIGHT_MONAD_METADATA.get(vault_address.lower())


class EulerVaultHistoricalReader(ERC4626HistoricalReader):
    """Read Euler EVK vault core data + utilisation metrics.

    For EVK vaults:
    - cash() = underlying tokens currently held by vault
    - totalBorrows() = outstanding borrows including accrued interest
    - Utilisation = totalBorrows / (cash + totalBorrows)
    """

    def get_warmup_calls(self) -> Iterable[tuple[str, callable, any]]:
        """Yield warmup calls for Euler EVK vaults.

        Includes base ERC-4626 calls plus Euler-specific utilisation calls.
        """
        yield from super().get_warmup_calls()

        vault_contract = self.vault.vault_contract
        cash_call = vault_contract.functions.cash()
        yield ("cash", lambda: cash_call.call(), cash_call)

        total_borrows_call = vault_contract.functions.totalBorrows()
        yield ("totalBorrows", lambda: total_borrows_call.call(), total_borrows_call)

        interest_fee_call = vault_contract.functions.interestFee()
        yield ("interestFee", lambda: interest_fee_call.call(), interest_fee_call)

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()
        yield from self.construct_utilisation_calls()

    def construct_utilisation_calls(self) -> Iterable[EncodedCall]:
        """Add Euler EVK-specific utilisation calls."""
        if not self.should_skip_call("cash"):
            cash_call = EncodedCall.from_keccak_signature(
                address=self.vault.address,
                signature=CASH_SIGNATURE,
                function="cash",
                data=b"",
                extra_data={"vault": self.vault.address},
                first_block_number=self.first_block,
            )
            yield cash_call

        if not self.should_skip_call("totalBorrows"):
            total_borrows_call = EncodedCall.from_keccak_signature(
                address=self.vault.address,
                signature=TOTAL_BORROWS_SIGNATURE,
                function="totalBorrows",
                data=b"",
                extra_data={"vault": self.vault.address},
                first_block_number=self.first_block,
            )
            yield total_borrows_call

        if not self.should_skip_call("interestFee"):
            interest_fee_call = EncodedCall.from_keccak_signature(
                address=self.vault.address,
                signature=INTEREST_FEE_SIGNATURE,
                function="interestFee",
                data=b"",
                extra_data={"vault": self.vault.address},
                first_block_number=self.first_block,
            )
            yield interest_fee_call

    def process_utilisation_result(self, call_by_name: dict[str, EncodedCallResult]) -> tuple[Decimal | None, Percent | None]:
        """Decode Euler EVK utilisation data.

        Utilisation = totalBorrows / (cash + totalBorrows)
        """
        cash_result = call_by_name.get("cash")
        total_borrows_result = call_by_name.get("totalBorrows")

        if cash_result is None or total_borrows_result is None:
            return None, None

        denomination_token = self.vault.denomination_token
        if denomination_token is None:
            return None, None

        cash_raw = int.from_bytes(cash_result.result[0:32], byteorder="big")
        total_borrows_raw = int.from_bytes(total_borrows_result.result[0:32], byteorder="big")

        available_liquidity = denomination_token.convert_to_decimals(cash_raw)

        total_pool = cash_raw + total_borrows_raw
        if total_pool == 0:
            utilisation = 0.0
        else:
            utilisation = total_borrows_raw / total_pool

        return available_liquidity, utilisation

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        call_by_name = self.dictify_multicall_results(block_number, call_results)

        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)
        available_liquidity, utilisation = self.process_utilisation_result(call_by_name)

        # Get interest fee if available
        interest_fee_result = call_by_name.get("interestFee")
        performance_fee = None
        if interest_fee_result is not None:
            performance_fee = float(int.from_bytes(interest_fee_result.result[0:32], byteorder="big") / (10**4))

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=performance_fee,
            management_fee=0.0,
            errors=errors,
            max_deposit=max_deposit,
            available_liquidity=available_liquidity,
            utilisation=utilisation,
        )


class EulerVault(ERC4626Vault):
    """Euler vault support.

    - Handle special offchain metadata
    - Example vault https://etherscan.io/address/0x1e548CfcE5FCF17247E024eF06d32A01841fF404#code
    - Euler ABIs https://github.com/euler-xyz/euler-interfaces

    TODO: Fees
    """

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Read the same-block EVK withdrawal buffer and directional hook state.

        :param block_identifier: Numeric block shared by cash, TVL and hook reads.
        :return: Primitive withdrawal-capacity observation in denomination units.
        """
        return euler_observation(self, block_identifier)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the amount that first yields a positive EVK share balance.

        The Euler-maintained `EVault deposit module at the Ethereum/Base source commit <https://github.com/euler-xyz/euler-vault-kit/blob/9e3c760e051f5d769f7c6edb9be30198a55117d4/src/EVault/modules/Vault.sol>`__
        and `deposit module for the other reviewed chains <https://github.com/euler-xyz/euler-vault-kit/blob/422bf2447047d32aa9f4e5bab4be16ab3ea67ec2/src/EVault/modules/Vault.sol>`__
        round shares down and revert with ``E_ZeroShares`` when a positive
        deposit mints no shares. Their ``previewMint(1)`` path rounds the
        inverse amount up, yielding the amount needed for one raw share in the
        vault's denomination token.

        Euler's `per-chain verification reports
        <https://github.com/euler-xyz/euler-interfaces/tree/3ab308dda14dd57ccc340bcf55840f2c70760cfb/verify>`__
        tie the reviewed factories, dispatchers and Vault modules to their
        deployed bytecode. The factory's
        ``getProxyConfig()`` returns the effective implementation for an
        upgradeable proxy and the stored implementation for an immutable
        proxy. The reviewed `Ethereum factory source <https://sourcify.dev/server/v2/contract/1/0x29a56a1b8214d9cf7c5561811750d5cbdb45cc8e?fields=sources>`__
        and `Base factory source <https://sourcify.dev/server/v2/contract/8453/0x7f321498a801a191a93c840750ed637149ddf8d0?fields=sources>`__
        confirm this lookup.

        The `shared EVault hook path <https://github.com/euler-xyz/euler-vault-kit/blob/422bf2447047d32aa9f4e5bab4be16ab3ea67ec2/src/EVault/shared/Base.sol>`__
        is called by ``deposit()`` through ``initOperation(OP_DEPOSIT, ...)``
        before share conversion. With the deposit-hook bit set, a zero target
        reverts with ``E_OperationDisabled``. A non-zero custom target receives
        the deposit call and caller and can impose additional rules. An
        enabled deposit hook therefore returns ``None``. Official factory
        coverage is limited to the deployment table above.

        :param block_identifier: Block shared by the factory, hook and preview reads.
        :return: Dynamic floor in denomination-token units, or ``None`` for an
            unreviewed route, active deposit hook, or unavailable denomination
            metadata. Other RPC failures may propagate.
        """
        deployment = EVK_MINIMUM_DEPOSIT_DEPLOYMENTS.get(self.chain_id)
        if deployment is None:
            return None

        factory_address, reviewed_implementation = deployment
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        factory = get_deployed_contract(self.web3, "euler/GenericFactory.json", factory_address)
        try:
            _, implementation, _ = factory.functions.getProxyConfig(self.address).call(block_identifier=block)
        except BadFunctionCallOutput:
            return None
        if implementation.lower() != reviewed_implementation.lower():
            return None

        functions = get_deployed_contract(self.web3, "euler/EVault.json", self.address).functions
        _, hooked_ops = functions.hookConfig().call(block_identifier=block)
        if hooked_ops & EULER_OP_DEPOSIT:
            return None

        token = self.denomination_token
        if token is None:
            return None
        raw_minimum = functions.previewMint(1).call(block_identifier=block)
        return token.convert_to_decimals(max(1, raw_minimum))

    def get_strategy_tags(self) -> set[StrategyTag]:
        """Return automatic lending plus any maintained Euler tags.

        Euler EVK vaults are lending markets by construction. Address-specific
        classifications are merged in by the Euler tag registry.

        :return:
            Strategy tags including :attr:`StrategyTag.lending`.
        """
        return get_euler_strategy_tags(self.vault_address)

    def is_whitelisted_deposit(self) -> bool:
        """Determine whether EVK deposit hooks impose an identity gate.

        Euler Vault Kit exposes the hook target and operation bitmap through
        ``hookConfig()``. Deposits are permissionless when neither ``deposit``
        nor ``mint`` is hooked. A zero hook target with either bit set disables
        that operation for everyone, which is availability rather than KYC.
        A non-zero custom hook is not assumed to be an allow-list because EVK
        hooks are arbitrary protocol extensions.

        :return:
            ``False`` for the canonical unhooked or globally disabled cases.
        :raise NotImplementedError:
            If a custom deposit or mint hook needs protocol-specific analysis.
        """
        hook_target, hooked_ops = self.fetch_hook_config()
        deposit_hooks = hooked_ops & (EULER_OP_DEPOSIT | EULER_OP_MINT)
        if deposit_hooks == 0 or hook_target.lower() == ZERO_ADDRESS_STR:
            return False
        raise NotImplementedError(f"Euler EVK vault {self.address} uses custom deposit hooks {hook_target} with operation bitmap {hooked_ops:#x}")

    def fetch_hook_config(self, block_identifier: BlockIdentifier | None = None) -> tuple[HexAddress, int]:
        """Read the canonical EVK hook target and operation bitmap.

        EVK's `hookConfig()` packs the hook contract and operation bitmap into
        its standard return tuple. Deposit permission classification only uses
        the deposit and mint bits.

        See `Euler Vault Kit hooks <https://github.com/euler-xyz/euler-vault-kit/blob/master/docs/whitepaper.md#hooks>`__.

        :param block_identifier:
            Block at which the EVK configuration is inspected.
        :return:
            Hook contract address and complete hooked-operation bitmap.
        """
        call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=HOOK_CONFIG_SIGNATURE,
            function="hookConfig",
            data=b"",
            extra_data=None,
        )
        if block_identifier is None:
            block_identifier = self._get_block_identifier()
        data = call.call(self.web3, block_identifier)
        hook_target = Web3.to_checksum_address(data[12:32])
        hooked_ops = int.from_bytes(data[32:64], byteorder="big")
        return hook_target, hooked_ops

    def get_risk(self) -> VaultTechnicalRisk | None:
        # Check for vault-specific flags (e.g., xUSD exposure) first
        flags = get_vault_special_flags(self.address)
        if flags & BAD_FLAGS:
            return VaultTechnicalRisk.blacklisted
        return VaultTechnicalRisk.low

    @cached_property
    def euler_metadata(self) -> EulerVaultMetadata:
        return fetch_euler_vault_metadata(self.web3, self.vault_address)

    @property
    def name(self) -> str:
        if alphagrowth_metadata := get_alphagrowth_euler_light_metadata(self.chain_id, self.vault_address):
            return alphagrowth_metadata["name"]

        if self.euler_metadata:
            # Euler metadata might not have an entry for this vault yet
            return self.euler_metadata.get("name", super().name)
        return super().name

    @property
    def description(self) -> str | None:
        if alphagrowth_metadata := get_alphagrowth_euler_light_metadata(self.chain_id, self.vault_address):
            return alphagrowth_metadata.get("description")

        if self.euler_metadata:
            return self.euler_metadata.get("description")
        return None

    @property
    def entity(self) -> str | None:
        if alphagrowth_metadata := get_alphagrowth_euler_light_metadata(self.chain_id, self.vault_address):
            return alphagrowth_metadata.get("entity")

        if self.euler_metadata:
            return self.euler_metadata.get("entity")
        return None

    @property
    def manager_name(self) -> str | None:
        """Euler product entity slug from Euler offchain metadata."""
        return self.entity

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Euler vault kit vaults never have management fee"""
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get Euler fee.

        - Euler vaults have only fee called "interest fee"
        - This is further split to "governor fee" and "protocol fee" but this distinction is not relevant for the vault user
        - See https://github.com/euler-xyz/euler-vault-kit/blob/5b98b42048ba11ae82fb62dfec06d1010c8e41e6/src/EVault/EVault.sol

        :return:
            None if fee reading is broken
        """

        # https://github.com/euler-xyz/euler-vault-kit/blob/5b98b42048ba11ae82fb62dfec06d1010c8e41e6/src/EVault/IEVault.sol#L378
        fee_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="interestFee()")[0:4],
            function="interestFee",
            data=b"",
            extra_data=None,
        )
        try:
            data = fee_call.call(self.web3, block_identifier)
        except ValueError as e:
            logger.warning(
                "interestFee() read reverted on Euler vault %s: %s",
                self,
                str(e),
                exc_info=e,
            )
            return None

        performance_fee = float(int.from_bytes(data[0:32], byteorder="big") / (10**4))
        return performance_fee

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the Euler EVK vault frontend.

        Most EVK vaults use Euler's official frontend. AlphaGrowth's two Monad
        EVK vaults with custom Balancer LP collateral support are linked to
        AlphaGrowth's Euler Light frontend instead, because Euler cannot list
        them on the official frontend.

        :param referral:
            Optional referral code. Not used by Euler links.

        :return:
            Frontend URL for this vault.
        """
        del referral

        if is_alphagrowth_euler_light_vault(self.chain_id, self.vault_address):
            return f"{ALPHAGROWTH_EULER_LIGHT_BASE_URL}/lend/{self.vault_address}"

        return f"https://app.euler.finance/lend/{self.vault_address}?network={self.chain_id}"

    def can_check_redeem(self) -> bool:
        """Euler EVK does NOT support address(0) checks for redemption availability."""
        return False

    def get_historical_reader(self, stateful: bool) -> VaultHistoricalReader:
        """Get Euler EVK-specific historical reader with utilisation metrics."""
        return EulerVaultHistoricalReader(self, stateful)

    def fetch_available_liquidity(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Get the amount of denomination token available for immediate withdrawal.

        Uses Euler's `cash()` function which returns the underlying tokens currently
        held by the vault (not lent out).

        :param block_identifier:
            Block to query. Defaults to "latest".

        :return:
            Amount in denomination token units (human-readable Decimal).
        """
        cash_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=CASH_SIGNATURE,
            function="cash",
            data=b"",
            extra_data=None,
        )
        try:
            data = cash_call.call(self.web3, block_identifier)
            cash_raw = int.from_bytes(data[0:32], byteorder="big")
            denomination_token = self.denomination_token
            if denomination_token is None:
                return None
            return denomination_token.convert_to_decimals(cash_raw)
        except Exception:
            return None

    def fetch_utilisation_percent(self, block_identifier: BlockIdentifier = "latest") -> Percent | None:
        """Get the percentage of assets currently lent out.

        Utilisation = totalBorrows / (cash + totalBorrows)

        :param block_identifier:
            Block to query. Defaults to "latest".

        :return:
            Utilisation as float between 0.0 and 1.0 (0% to 100%).
        """
        try:
            cash_call = EncodedCall.from_keccak_signature(
                address=self.address,
                signature=CASH_SIGNATURE,
                function="cash",
                data=b"",
                extra_data=None,
            )
            total_borrows_call = EncodedCall.from_keccak_signature(
                address=self.address,
                signature=TOTAL_BORROWS_SIGNATURE,
                function="totalBorrows",
                data=b"",
                extra_data=None,
            )

            cash_data = cash_call.call(self.web3, block_identifier)
            total_borrows_data = total_borrows_call.call(self.web3, block_identifier)

            cash = int.from_bytes(cash_data[0:32], byteorder="big")
            total_borrows = int.from_bytes(total_borrows_data[0:32], byteorder="big")

            total_pool = cash + total_borrows
            if total_pool == 0:
                return 0.0
            return total_borrows / total_pool
        except Exception:
            return None


class EulerEarnVault(ERC4626Vault):
    """EulerEarn metavault support.

    EulerEarn is a protocol for noncustodial risk management on top of accepted ERC-4626 vaults,
    especially the EVK (Euler Vault Kit) vaults. Based on Metamorpho architecture.

    - EulerEarn allows only accepted ERC-4626 vaults to be used as strategies
    - EulerEarn vaults are themselves ERC-4626 vaults
    - One EulerEarn vault is related to one underlying asset
    - Users can supply or withdraw assets at any time, depending on the available liquidity
    - A maximum of 30 strategies can be enabled on a given EulerEarn vault
    - There are 4 different roles: owner, curator, guardian & allocator
    - The vault owner can set a performance fee up to 50% of the generated interest

    Links:

    - GitHub: https://github.com/euler-xyz/euler-earn
    - Documentation: https://docs.euler.finance/developers/euler-earn/
    - Integrator guide: https://docs.euler.finance/developers/euler-earn/integrator-guide/
    - Example vault: https://snowtrace.io/address/0xE1A62FDcC6666847d5EA752634E45e134B2F824B
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Leave EulerEarn's routed deposit floor unknown.

        The `verified Avalanche EulerEarn deployment source <https://api.routescan.io/v2/network/mainnet/evm/43114/etherscan/api?module=contract&action=getsourcecode&address=0xE1A62FDcC6666847d5EA752634E45e134B2F824B>`__
        calculates and checks the shares minted by the metavault, then routes
        assets through its configurable ``supplyQueue``. Each strategy is an
        ERC-4626 deposit call. Failures are skipped and the transaction reverts
        if the queue cannot place all remaining assets. Strategy-specific
        rules therefore make the full accepted-amount boundary depend on the
        configured queue and current strategy state, which the metavault's
        share preview alone cannot reproduce.

        :param block_identifier: Requested observation block.
        :return: ``None`` because routed strategy acceptance is unresolved.
        """
        del block_identifier
        return None

    def get_deposit_manager(self) -> EulerEarnDepositManager:
        """Use EulerEarn's bounded redemption rounding preflight."""
        return EulerEarnDepositManager(self)

    def get_strategy_tags(self) -> set[StrategyTag]:
        """Return automatic lending plus any maintained Euler tags.

        EulerEarn vaults aggregate lending strategies. Address-specific
        classifications are merged in by the Euler tag registry.

        :return:
            Strategy tags including :attr:`StrategyTag.lending`.
        """
        return get_euler_strategy_tags(self.vault_address)

    def is_whitelisted_deposit(self) -> bool:
        """Report canonical EulerEarn vault deposits as permissionless.

        :return:
            Always ``False`` because EulerEarn has no depositor identity gate.
        """
        return False

    def get_risk(self) -> VaultTechnicalRisk | None:
        """EulerEarn vaults have negligible risk due to battle-tested infrastructure.

        Based on Metamorpho architecture with extensive audits.
        However, individual vaults may be blacklisted due to specific issues (e.g., xUSD exposure).
        """
        # Check for vault-specific flags (e.g., xUSD exposure) first
        flags = get_vault_special_flags(self.address)
        if flags & BAD_FLAGS:
            return VaultTechnicalRisk.blacklisted
        return VaultTechnicalRisk.negligible

    def has_custom_fees(self) -> bool:
        """EulerEarn has on-chain readable performance fees."""
        return True

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """EulerEarn vaults do not have management fees.

        Only performance fee is charged on generated interest.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get EulerEarn performance fee.

        - EulerEarn charges a performance fee on generated interest
        - The fee is stored as a uint96 in WAD (1e18) format
        - Maximum fee is 50% (0.5e18)

        See: https://github.com/euler-xyz/euler-earn/blob/main/src/EulerEarn.sol

        :return:
            Performance fee as a decimal (e.g., 0.10 for 10%), or None if reading fails
        """
        fee_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="fee()")[0:4],
            function="fee",
            data=b"",
            extra_data=None,
        )
        try:
            data = fee_call.call(self.web3, block_identifier)
        except ValueError as e:
            logger.info(
                "fee() read reverted on EulerEarn vault %s: %s",
                self,
                str(e),
            )
            return None

        # Fee is stored in WAD format (1e18)
        fee_wad = int.from_bytes(data[0:32], byteorder="big")
        performance_fee = fee_wad / (10**18)
        return performance_fee

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """EulerEarn vaults allow instant withdrawals.

        Users can withdraw at any time depending on available liquidity.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get link to EulerEarn vault on Euler app.

        EulerEarn vaults are shown on the Euler Finance app under the "earn"
        section. The app's canonical ``network`` value is the numerical EVM
        chain id. Some EulerEarn-compatible vaults are not listed by Euler and
        use their own frontend instead.
        """
        del referral

        custom_link = FIRA_EULER_EARN_VAULT_LINKS.get((self.chain_id, self.vault_address.lower()))
        if custom_link:
            return custom_link

        return f"https://app.euler.finance/earn/{self.vault_address}?network={self.chain_id}"

    def get_supply_queue_length(self, block_identifier: BlockIdentifier = "latest") -> int | None:
        """Get the number of strategies in the supply queue.

        :return:
            Number of strategies in the supply queue, or None if reading fails
        """
        supply_queue_length_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="supplyQueueLength()")[0:4],
            function="supplyQueueLength",
            data=b"",
            extra_data=None,
        )
        try:
            data = supply_queue_length_call.call(self.web3, block_identifier)
        except ValueError as e:
            logger.warning(
                "supplyQueueLength() read reverted on EulerEarn vault %s: %s",
                self,
                str(e),
                exc_info=e,
            )
            return None

        return int.from_bytes(data[0:32], byteorder="big")

    def get_withdraw_queue_length(self, block_identifier: BlockIdentifier = "latest") -> int | None:
        """Get the number of strategies in the withdraw queue.

        :return:
            Number of strategies in the withdraw queue, or None if reading fails
        """
        withdraw_queue_length_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="withdrawQueueLength()")[0:4],
            function="withdrawQueueLength",
            data=b"",
            extra_data=None,
        )
        try:
            data = withdraw_queue_length_call.call(self.web3, block_identifier)
        except ValueError as e:
            logger.warning(
                "withdrawQueueLength() read reverted on EulerEarn vault %s: %s",
                self,
                str(e),
                exc_info=e,
            )
            return None

        return int.from_bytes(data[0:32], byteorder="big")

    def get_curator(self, block_identifier: BlockIdentifier = "latest") -> str | None:
        """Get the curator address for this vault.

        The curator can manage vault parameters and strategy allocations.

        :return:
            Curator address, or None if reading fails
        """
        curator_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="curator()")[0:4],
            function="curator",
            data=b"",
            extra_data=None,
        )
        try:
            data = curator_call.call(self.web3, block_identifier)
        except ValueError as e:
            logger.warning(
                "curator() read reverted on EulerEarn vault %s: %s",
                self,
                str(e),
                exc_info=e,
            )
            return None

        return Web3.to_checksum_address(data[12:32])

    def can_check_redeem(self) -> bool:
        """EulerEarn does NOT support address(0) checks for redemption availability."""
        return False

    def get_historical_reader(self, stateful: bool) -> VaultHistoricalReader:
        """Get EulerEarn-specific historical reader with utilisation metrics."""
        return EulerEarnVaultHistoricalReader(self, stateful)

    def fetch_available_liquidity(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Get the amount of denomination token available for immediate withdrawal.

        Uses the idle assets pattern: asset().balanceOf(vault) returns unallocated assets.

        :param block_identifier:
            Block to query. Defaults to "latest".

        :return:
            Amount in denomination token units (human-readable Decimal).
        """
        try:
            denomination_token = self.denomination_token
            if denomination_token is None:
                return None
            idle_raw = denomination_token.contract.functions.balanceOf(self.address).call(block_identifier=block_identifier)
            return denomination_token.convert_to_decimals(idle_raw)
        except Exception:
            return None

    def fetch_utilisation_percent(self, block_identifier: BlockIdentifier = "latest") -> Percent | None:
        """Get the percentage of assets currently allocated to strategies.

        Utilisation = (totalAssets - idle) / totalAssets

        :param block_identifier:
            Block to query. Defaults to "latest".

        :return:
            Utilisation as float between 0.0 and 1.0 (0% to 100%).
        """
        try:
            denomination_token = self.denomination_token
            if denomination_token is None:
                return None

            total_assets = self.vault_contract.functions.totalAssets().call(block_identifier=block_identifier)
            idle = denomination_token.contract.functions.balanceOf(self.address).call(block_identifier=block_identifier)

            if total_assets == 0:
                return 0.0
            return (total_assets - idle) / total_assets
        except Exception:
            return None


#: Keccak signature for EulerEarn fee
FEE_SIGNATURE = Web3.keccak(text="fee()")[0:4]


class EulerEarnVaultHistoricalReader(ERC4626HistoricalReader):
    """Read EulerEarn vault core data + utilisation metrics.

    For EulerEarn (metavault):
    - Idle assets = asset().balanceOf(vault)
    - Utilisation = (totalAssets - idle) / totalAssets

    .. warning::

        EulerEarn vaults have maxDeposit() disabled because it uses excessive gas.

        **Research notes on TelosC Surge vault (0xa9C251F8304b1B3Fc2b9e8fcae78D94Eff82Ac66)**:

        The EulerEarn architecture (based on Metamorpho) has loop-heavy operations that
        cause maxDeposit(address(0)) to consume 21-36M gas - nearly the entire Plasma
        block gas limit of 36M.

        The gas consumption comes from:

        1. **_maxDeposit() in EulerEarnVaultModule.sol** iterates through supplyQueue
           to calculate maxTotalDeposit for each strategy

        2. **_convertToShares() in EulerEarnBase.sol** triggers _accruedFeeAndAssets()
           which loops through the entire withdrawQueue to calculate accrued fees

        3. **Maximum queue length of 30 strategies** (defined in ConstantsLib.MAX_QUEUE_LENGTH)
           means up to 60 external contract calls per maxDeposit() invocation

        Source code references:

        - EulerEarnVaultModule.sol: _maxDeposit() at supplyQueue iteration
        - EulerEarnBase.sol: _accruedFeeAndAssets() at withdrawQueue iteration
        - ConstantsLib.sol: MAX_QUEUE_LENGTH = 30

        Plasmascan: https://plasmascan.to/address/0xa9C251F8304b1B3Fc2b9e8fcae78D94Eff82Ac66

        Since Multicall3 does not support per-call gas limits, and calling maxDeposit()
        would consume the entire block gas limit, we unconditionally skip this call
        for all EulerEarn vaults.
    """

    def should_skip_call(self, function_name: str) -> bool:
        """Check if a specific function call should be skipped.

        EulerEarn vaults always skip maxDeposit due to excessive gas usage.
        See class docstring for detailed research notes.
        """
        if function_name == "maxDeposit":
            return True
        return super().should_skip_call(function_name)

    def get_warmup_calls(self) -> Iterable[tuple[str, callable, any]]:
        """Yield warmup calls for EulerEarn vaults.

        Includes base ERC-4626 calls (except maxDeposit) plus idle_assets and fee calls.
        maxDeposit is excluded because EulerEarn vaults use excessive gas for this call.
        """
        # Yield base calls but filter out maxDeposit
        for warmup_item in super().get_warmup_calls():
            function_name = warmup_item[0]
            if function_name == "maxDeposit":
                continue  # Skip maxDeposit - uses excessive gas on EulerEarn
            yield warmup_item

        denomination_token = self.vault.denomination_token
        if denomination_token is not None:
            idle_call = denomination_token.contract.functions.balanceOf(self.vault.address)
            yield ("idle_assets", lambda: idle_call.call(), idle_call)

        vault_contract = self.vault.vault_contract
        fee_call = vault_contract.functions.fee()
        yield ("fee", lambda: fee_call.call(), fee_call)

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()
        yield from self.construct_utilisation_calls()
        yield from self.construct_fee_calls()

    def construct_utilisation_calls(self) -> Iterable[EncodedCall]:
        """Add idle assets call for utilisation calculation.

        Note: We use the asset token's balanceOf to get idle assets.
        This requires an additional call to the asset token contract.
        """
        if self.should_skip_call("idle_assets"):
            return

        denomination_token = self.vault.denomination_token
        if denomination_token is None:
            return

        # Get idle assets via balanceOf on the asset token
        idle_call = EncodedCall.from_contract_call(
            denomination_token.contract.functions.balanceOf(self.vault.address),
            extra_data={
                "function": "idle_assets",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield idle_call

    def construct_fee_calls(self) -> Iterable[EncodedCall]:
        """Add EulerEarn fee call."""
        if self.should_skip_call("fee"):
            return

        fee_call = EncodedCall.from_keccak_signature(
            address=self.vault.address,
            signature=FEE_SIGNATURE,
            function="fee",
            data=b"",
            extra_data={"vault": self.vault.address},
            first_block_number=self.first_block,
        )
        yield fee_call

    def process_utilisation_result(
        self,
        call_by_name: dict[str, EncodedCallResult],
        total_assets: Decimal | None,
    ) -> tuple[Decimal | None, Percent | None]:
        """Decode EulerEarn utilisation data.

        Utilisation = (totalAssets - idle) / totalAssets
        """
        idle_result = call_by_name.get("idle_assets")

        if idle_result is None or total_assets is None:
            return None, None

        denomination_token = self.vault.denomination_token
        if denomination_token is None:
            return None, None

        idle_raw = int.from_bytes(idle_result.result[0:32], byteorder="big")
        available_liquidity = denomination_token.convert_to_decimals(idle_raw)

        if total_assets == 0:
            utilisation = 0.0
        else:
            total_assets_raw = denomination_token.convert_to_raw(total_assets)
            utilisation = (total_assets_raw - idle_raw) / total_assets_raw

        return available_liquidity, utilisation

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        call_by_name = self.dictify_multicall_results(block_number, call_results)

        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)
        available_liquidity, utilisation = self.process_utilisation_result(call_by_name, total_assets)

        # Get performance fee if available
        fee_result = call_by_name.get("fee")
        performance_fee = None
        if fee_result is not None:
            fee_wad = int.from_bytes(fee_result.result[0:32], byteorder="big")
            performance_fee = fee_wad / (10**18)

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=performance_fee,
            management_fee=0.0,
            errors=errors,
            max_deposit=max_deposit,
            available_liquidity=available_liquidity,
            utilisation=utilisation,
        )
