"""Read IPOR Fusion Plasma Vaults and resolve account-specific execution access.

:class:`IPORVaultHistoricalReader` combines ERC-4626 prices with Fusion
utilisation and fee reads. For execution, the vault may delegate admission
to an AccessManager that checks the caller and function selector. A
deployment can therefore implement synchronous deposits and redemptions
while admitting only certain accounts.

:meth:`IPORVault.get_deposit_manager` selects the IPOR manager when the
AccessManager is available. Deployments without a readable AccessManager
use the generic ERC-4626 manager. The simulator exercises that manager
with its funded investor so the result reflects the account and fork block.
"""

import datetime
from collections.abc import Iterable
from decimal import Decimal
from functools import cached_property

from eth_typing import HexAddress
from hexbytes import HexBytes
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import BadFunctionCallOutput, ContractLogicError
from web3.types import BlockIdentifier

from eth_defi.abi import ZERO_ADDRESS_STR, fetch_erc1167_implementation, get_deployed_contract, get_function_selector
from eth_defi.chain import get_chain_name
from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.erc_4626.vault_protocol.ipor.deposit_redeem import IPORDepositManager
from eth_defi.erc_4626.vault_protocol.ipor.offchain_metadata import IPORVaultMetadata, fetch_ipor_vault_atomist, fetch_ipor_vault_is_listed, fetch_ipor_vault_metadata
from eth_defi.erc_4626.vault_protocol.ipor.tags import STRATEGY_TAGS
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.types import Percent
from eth_defi.vault.base import (
    DEPOSIT_CLOSED_UTILISATION,
    VaultHistoricalRead,
    VaultHistoricalReader,
    WithdrawalDelayType,
    WithdrawalPeriod,
)
from eth_defi.vault.deposit_redeem import VaultDepositManagerCapability
from eth_defi.vault.flag import MISSING_IN_PROTOCOL_FRONTEND, VaultFlag
from eth_defi.vault.handwritten_metadata import get_handwritten_vault_metadata
from eth_defi.vault.risk import VaultTechnicalRisk
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags
from eth_defi.vault.withdrawal_capacity_readers import ipor_observation

#: function getPerformanceFeeData() external view returns (PlasmaVaultStorageLib.PerformanceFeeData memory feeData);
#: PlasmaVaultLib.sol
#: https://etherscan.io/address/0xabab980f0ecb232d52f422c6b68d25c3d0c18e3e#code
PERFORMANCE_FEE_CALL_SIGNATURE = Web3.keccak(text="getPerformanceFeeData()")[0:4]


#: function getManagementFeeData() external view returns (PlasmaVaultStorageLib.PerformanceFeeData memory feeData);
#: https://etherscan.io/address/0xabab980f0ecb232d52f422c6b68d25c3d0c18e3e#code
MANAGEGEMENT_FEE_CALL_SIGNATURE = Web3.keccak(text="getManagementFeeData()")[0:4]

#: function FEE_MANAGER() external view returns (address);
#: FeeAccount.sol
FEE_MANAGER_CALL_SIGNATURE = Web3.keccak(text="FEE_MANAGER()")[0:4]

#: function getDepositFee() external view returns (uint256);
#: FeeManager.sol
DEPOSIT_FEE_CALL_SIGNATURE = Web3.keccak(text="getDepositFee()")[0:4]

#: Ethereum restricted USDC clone and verified deposit route contracts.
IPOR_RESTRICTED_USDC_VAULT: HexAddress = HexAddress("0x95b2ed8f821570f85fd0e3e6e7088c6296587088")
IPOR_RESTRICTED_USDC_IMPLEMENTATION: HexAddress = HexAddress("0x967fe60231ea5133f2c6516a3a14ae341c115286")
IPOR_RESTRICTED_USDC_BASE: HexAddress = HexAddress("0xc25bdd9099eb0dcd9ac1e7a566f4dfc0260043e7")
IPOR_RESTRICTED_USDC_ASSET: HexAddress = HexAddress("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48")
IPOR_RESTRICTED_USDC_FEE_ACCOUNT: HexAddress = HexAddress("0x833643119a4c1daaafa425cf861c8aeb3265f836")
IPOR_RESTRICTED_USDC_FEE_MANAGER: HexAddress = HexAddress("0x12edd8d02d973769393c2e5e4e24f0d4513aabe1")
#: Fixed-point denominator for a raw deposit fee rate.
IPOR_DEPOSIT_FEE_SCALE = 10**18

ABI_WORD_BYTES = 32
ABI_ADDRESS_OFFSET_BYTES = 12


def decode_abi_address_word(data: bytes) -> str:
    """Decode an ABI address value from the first 32-byte word.

    :param data:
        ABI-encoded call result.

    :return:
        EVM address as a checksum string, or zero address if the word is zero.
    """
    assert isinstance(data, bytes), f"Expected bytes, got {type(data)}"
    assert len(data) >= ABI_WORD_BYTES, f"Expected at least one ABI word, got {len(data)} bytes"

    address_bytes = data[ABI_ADDRESS_OFFSET_BYTES:ABI_WORD_BYTES]
    if int.from_bytes(address_bytes, byteorder="big") == 0:
        return ZERO_ADDRESS_STR
    return Web3.to_checksum_address(f"0x{address_bytes.hex()}")


class IPORVaultHistoricalReader(ERC4626HistoricalReader):
    """Read IPOR vault core data + fees + utilisation"""

    def get_risk(self) -> VaultTechnicalRisk | None:
        return VaultTechnicalRisk.low

    def get_warmup_calls(self) -> Iterable[tuple[str, callable, any]]:
        """Yield warmup calls for IPOR vaults."""
        yield from super().get_warmup_calls()

        denomination_token = self.vault.denomination_token
        if denomination_token is not None:
            idle_call = denomination_token.contract.functions.balanceOf(self.vault.address)
            yield ("idle_assets", lambda: idle_call.call(), idle_call)

        vault_contract = self.vault.vault_contract
        perf_fee_call = vault_contract.functions.getPerformanceFeeData()
        yield ("getPerformanceFeeData", lambda: perf_fee_call.call(), perf_fee_call)

        mgmt_fee_call = vault_contract.functions.getManagementFeeData()
        yield ("getManagementFeeData", lambda: mgmt_fee_call.call(), mgmt_fee_call)

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()
        yield from self.construct_fee_calls()
        yield from self.construct_utilisation_calls()

    def construct_utilisation_calls(self) -> Iterable[EncodedCall]:
        """Add idle assets call for utilisation calculation."""
        if self.should_skip_call("idle_assets"):
            return

        denomination_token = self.vault.denomination_token
        if denomination_token is None:
            return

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
        if not self.should_skip_call("getPerformanceFeeData"):
            performance_fee_call = EncodedCall.from_keccak_signature(
                address=self.vault.address,
                signature=PERFORMANCE_FEE_CALL_SIGNATURE,
                function="getPerformanceFeeData",
                data=b"",
                extra_data={
                    "vault": self.vault.address,
                },
                first_block_number=self.first_block,
            )
            yield performance_fee_call

        if not self.should_skip_call("getManagementFeeData"):
            management_fee_call = EncodedCall.from_keccak_signature(
                address=self.vault.address,
                signature=MANAGEGEMENT_FEE_CALL_SIGNATURE,
                function="getManagementFeeData",
                data=b"",
                extra_data={
                    "vault": self.vault.address,
                },
                first_block_number=self.first_block,
            )
            yield management_fee_call

    def process_ipor_fee_result(self, call_by_name: dict[str, EncodedCallResult]) -> tuple:
        """Decode IPOR specific data."""

        # File 21 of 47 : PlasmaVaultStorageLib.sol
        #     /// @custom:storage-location erc7201:io.ipor.PlasmaVaultPerformanceFeeData
        #     struct PerformanceFeeData {
        #         address feeManager;
        #         uint16 feeInPercentage;
        #     }
        data = call_by_name["getPerformanceFeeData"].result
        performance_fee = int.from_bytes(data[32:64], byteorder="big") / 10_000

        #
        #     /// @custom:storage-location erc7201:io.ipor.PlasmaVaultManagementFeeData
        #     struct ManagementFeeData {
        #         address feeManager;
        #         uint16 feeInPercentage;
        #         uint32 lastUpdateTimestamp;
        #     }
        #
        data = call_by_name["getManagementFeeData"].result
        management_fee = int.from_bytes(data[32:64], byteorder="big") / 10_000

        return performance_fee, management_fee

    def process_utilisation_result(
        self,
        call_by_name: dict[str, EncodedCallResult],
        total_assets: Decimal | None,
    ) -> tuple[Decimal | None, Percent | None]:
        """Decode IPOR utilisation data.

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

        # Decode common variables
        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)
        performance_fee, management_fee = self.process_ipor_fee_result(call_by_name)
        available_liquidity, utilisation = self.process_utilisation_result(call_by_name, total_assets)

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=performance_fee,
            management_fee=management_fee,
            errors=errors,
            max_deposit=max_deposit,
            available_liquidity=available_liquidity,
            utilisation=utilisation,
        )


class IPORVault(ERC4626Vault):  # noqa: PLR0904
    """IPOR vault support.

    - Add specialised reader with fees support

    - `See Fusion vaults here <https://app.ipor.io/fusion>`__

    - `Example contract <https://etherscan.io/address/0xabab980f0ecb232d52f422c6b68d25c3d0c18e3e#code>`__
      and ` Example vault <https://app.ipor.io/fusion/base/0x45aa96f0b3188d47a1dafdbefce1db6b37f58216>`__

    - `IPOR custom error codes <https://www.codeslaw.app/contracts/ethereum/0x1f8397de7c32cc7f042477326892953ca102ded0?tab=abi>`__ like `0x1425ea42` ABI-decoded

    Fee mode
    ~~~~~~~~

    IPOR Fusion uses :py:attr:`~eth_defi.vault.fee.VaultFeeMode.internalised_minting`.
    Both the management fee and the performance fee are realised by **minting
    new vault shares** to dedicated technical holding accounts. Fees are therefore
    paid by existing share holders through **dilution** — the share price itself
    is never rewritten, and investors do not pay any explicit fee at deposit or
    redemption.

    Fee caps (from ``PlasmaVaultLib.sol``):

    - Management fee: up to **5% per year** on assets under management
      (``MANAGEMENT_MAX_FEE_IN_PERCENTAGE = 500``, 2-decimal precision).
    - Performance fee: up to **50%** on gains above a high-water mark
      (``PERFORMANCE_MAX_FEE_IN_PERCENTAGE = 5000``).

    Share-minting mechanism (``contracts/vaults/PlasmaVault.sol``):

    - Every vault operation (deposit, mint, withdraw, redeem, execute,
      updateMarketsBalances) runs through fee hooks that call
      ``_realizeManagementFee()`` and ``_addPerformanceFee()``
      (see call sites at lines 417, 451, 677, 738, 758, 1258, 1275, 1364).

    - ``_realizeManagementFee()`` at line 1413 — NatSpec: *"Realizes management
      fees by minting shares to fee recipient"*. Time-based accrual on
      ``grossTotalAssets`` is converted to shares via ``convertToShares()``
      and those shares are minted directly to ``MANAGEMENT_FEE_ACCOUNT``::

          _mint(recipient, unrealizedFeeInShares);  // line 1437

      The management-fee timestamp is only updated after a successful mint
      (IL-6959 fix) to prevent fee suppression by many small transactions.

    - ``_addPerformanceFee()`` at line 1381 — uses a high-water mark (HWM)
      model. If ``totalAssetsAfter >= totalAssetsBefore``, the gain above the
      HWM is multiplied by the performance-fee rate, converted to shares by
      ``PlasmaVaultFeesLib.prepareForAddPerformanceFee()`` and minted::

          _mint(recipient, feeShares);  // line 1402

      Both mint paths temporarily disable ``totalSupplyCap`` validation so the
      fee mint cannot be blocked by the cap. The HWM is stored in
      ``HighWaterMarkPerformanceFeeStorage`` and can be auto-lowered on a
      configurable update interval (``updateIntervalHighWaterMarkPerformanceFee``).

    Downstream distribution (``contracts/managers/fee/FeeManager.sol``):

    - ``harvestManagementFee()`` (line 194) and ``harvestPerformanceFee()``
      (line 247) read the already-minted share balances via::

          IERC4626(PLASMA_VAULT).balanceOf(MANAGEMENT_FEE_ACCOUNT);
          IERC4626(PLASMA_VAULT).balanceOf(PERFORMANCE_FEE_ACCOUNT);

    - ``_transferDaoFee()`` (line 636) moves the IPOR DAO share via
      ``PLASMA_VAULT.transferFrom(feeAccount, daoRecipient, amount)``
      (line 650), and ``_transferRecipientFee()`` (line 682) distributes the
      remainder to atomist-defined recipients using the same ``transferFrom``
      pattern (line 705).

    - ``FeeAccount`` (``contracts/managers/fee/FeeAccount.sol``) is a tiny
      holding contract that only exposes ``approveMaxForFeeManager()`` so the
      ``FeeManager`` can pull the pre-minted shares — it never mints or burns
      anything itself.

    Summary of why this is ``internalised_minting`` and **not** skimming or
    externalised:

    - Skimming would transfer underlying assets out of the vault at the moment
      of profit. IPOR never moves assets for fees — it mints shares.
    - Externalised fees (e.g. Lagoon) would deduct from the investor at
      redemption, so the vault share price is fees-gross. IPOR share price is
      fees-net: the dilution has already happened on-chain by the time
      ``totalAssets()`` / ``convertToAssets()`` are read.
    - The ``FeeManager`` is a distribution layer on top of already-minted
      fee shares, not a separate fee-collection mechanism.

    Optional deposit fee:

    - ``FeeManager.setDepositFee()`` (line 508) allows an atomist to configure
      an explicit deposit fee with 18-decimal precision. NatSpec says the fee
      is *"deducted from the user's deposit amount before minting shares"*,
      making it an externalised fee at deposit time. This is a per-vault
      optional add-on and is orthogonal to the management/performance fee mode.
      ``previewDeposit()`` already returns shares net of this fee.

    References:

    - `IPOR Fusion fee distribution (deepwiki) <https://deepwiki.com/IPOR-Labs/ipor-fusion/6.2-fee-distribution>`__
    - `PlasmaVault.sol <https://github.com/IPOR-Labs/ipor-fusion/blob/main/contracts/vaults/PlasmaVault.sol>`__
    - `PlasmaVaultLib.sol <https://github.com/IPOR-Labs/ipor-fusion/blob/main/contracts/libraries/PlasmaVaultLib.sol>`__
    - `FeeManager.sol <https://github.com/IPOR-Labs/ipor-fusion/blob/main/contracts/managers/fee/FeeManager.sol>`__
    - `FeeAccount.sol <https://github.com/IPOR-Labs/ipor-fusion/blob/main/contracts/managers/fee/FeeAccount.sol>`__
    """

    def fetch_withdrawal_capacity_observation(self, block_identifier: BlockIdentifier) -> dict:
        """Read block-pinned assets while preserving unknown route constraints.

        :param block_identifier: Numeric source block.
        :return: Primitive buffer and TVL observation.
        """
        return ipor_observation(self, block_identifier)

    @cached_property
    def atomist(self) -> str | None:
        """IPOR Fusion atomist display name from cached IPOR metadata."""
        return fetch_ipor_vault_atomist(self.web3, self.vault_address)

    @property
    def manager_name(self) -> str | None:
        """IPOR Fusion atomist exposed through the generic manager field."""
        return self.atomist

    @cached_property
    def ipor_metadata(self) -> IPORVaultMetadata | None:
        """Offchain metadata from IPOR's customisation API.

        - Fetched from ``api.ipor.io/fusion/vaults-customization-list``
        - Cached on first access
        - Returns None if the vault's atomist has not set a description
        """
        return fetch_ipor_vault_metadata(self.web3, self.vault_address)

    @cached_property
    def listed_by_ipor(self) -> bool:
        """Whether IPOR lists this vault in its public app/offchain data."""
        return fetch_ipor_vault_is_listed(self.web3, self.vault_address)

    @property
    def description(self) -> str | None:
        """Full strategy description from reviewed copy or IPOR's API.

        Address-scoped handwritten copy takes precedence, including for legacy
        deployments absent from the API. Otherwise the original customisation
        description and optional prospectus link are retained.

        :return: Reviewed or API-supplied strategy description, if available.
        """
        handwritten = get_handwritten_vault_metadata(self.chain_id, self.address)
        if handwritten:
            return handwritten.description
        metadata = self.ipor_metadata
        if not metadata:
            return None

        text = metadata.get("description")
        if not text:
            return None

        prospectus = metadata.get("prospectus_link")
        if prospectus:
            text = f"{text}\n\n[View prospectus]({prospectus})"

        return text

    @property
    def short_description(self) -> str | None:
        """Return a reviewed summary or the first sentence of IPOR's description.

        Handwritten summaries also cover legacy products without API metadata.

        :return: One-sentence summary when strategy metadata is available.
        """
        handwritten = get_handwritten_vault_metadata(self.chain_id, self.address)
        if handwritten:
            return handwritten.short_description
        metadata = self.ipor_metadata
        if not metadata:
            return None

        text = metadata.get("description")
        if not text:
            return None

        # Take the first sentence
        dot_idx = text.find(". ")
        if dot_idx >= 0:
            return text[: dot_idx + 1]
        # If no sentence boundary, return the whole text (it's likely one sentence)
        return text.rstrip(".") + "."

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained strategy tags for this IPOR vault.

        :return:
            Copy of the tag set, or ``None`` when this vault has not yet been
            classified.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    def get_flags(self) -> set[VaultFlag]:
        """Get vault flags, auto-flagging vaults missing from IPOR's public list.

        - If the vault is not in IPOR's public API, frontend atomist config or
          customisation API, it is flagged as ``unofficial``
        - Manual flags from :py:data:`~eth_defi.vault.flag.VAULT_FLAGS_AND_NOTES` take precedence
        """
        flags = super().get_flags()
        if flags:
            return flags
        if not self.listed_by_ipor:
            return {VaultFlag.unofficial}
        return flags

    def get_notes(self) -> str | None:
        """Get notes for this vault.

        - Returns manual notes from the vault flags if set
        - If vault is missing from IPOR's public list, returns the missing note
        - Otherwise falls back to the full description
        """
        manual_notes = super().get_notes()
        if manual_notes:
            return manual_notes
        if not self.listed_by_ipor:
            return MISSING_IN_PROTOCOL_FRONTEND
        return self.description

    @cached_property
    def plasma_vault(self) -> Contract:
        """Get IPOR's proprietary PlasmaVault implementation."""
        return get_deployed_contract(
            self.web3,
            fname="ipor/PlasmaVaultBase.json",
            address=self.vault_address,
        )

    @cached_property
    def access_manager(self) -> Contract | None:
        """Get IPOR's contract managing vault access rules.

        - Redemption delay, and such
        """
        plasma_vault = self.plasma_vault

        try:
            access_manager = plasma_vault.functions.getAccessManagerAddress().call()
        except (BadFunctionCallOutput, ContractLogicError, ExtraValueError):
            return None

        return get_deployed_contract(
            self.web3,
            fname="ipor/AccessManager.json",
            address=access_manager,
        )

    def get_deposit_function_selector(self) -> HexBytes:
        """Return the IPOR ERC-4626 deposit selector used for access checks.

        IPOR's :solidity:`AccessManager` authorises calls by target address and
        four-byte selector.  Constructing the selector from the deployed vault
        ABI ensures the pre-flight checks the same overloaded entry point that
        the transaction manager will submit.

        :return:
            Four-byte ``deposit(uint256,address)`` selector.
        """
        return HexBytes(get_function_selector(self.vault_contract.functions.deposit))

    def get_redeem_function_selector(self) -> HexBytes:
        """Return the IPOR ERC-4626 redemption selector used for access checks.

        The access policy can differ between deposit and redemption.  The
        specialised manager therefore resolves the selector independently
        instead of assuming that deposit admission implies redemption access.

        :return:
            Four-byte ``redeem(uint256,address,address)`` selector.
        """
        return HexBytes(get_function_selector(self.vault_contract.functions.redeem))

    def is_whitelisted_deposit(self) -> bool:
        """Determine whether IPOR restricts the ERC-4626 deposit selector.

        OpenZeppelin's AccessManager assigns ``PUBLIC_ROLE`` to selectors that
        any account may call.  Any other target-function role means the vault
        has a whitelist or role-based deposit policy.

        :return:
            ``True`` when the deposit selector is restricted.

        :raise NotImplementedError:
            If this IPOR deployment has no readable access manager.
        """
        access_manager = self.access_manager
        if access_manager is None:
            # WrappedPlasmaVault has a public ERC-4626 entry point; its own
            # address is the depositor into the underlying Plasma vault.
            try:
                wrapped = self.web3.eth.call({"to": self.address, "data": Web3.keccak(text="PLASMA_VAULT()")[:4]})
            except (BadFunctionCallOutput, ContractLogicError, ExtraValueError):
                wrapped = b""
            if len(wrapped) == 32 and int.from_bytes(wrapped, "big") != 0:
                try:
                    authority = self.web3.eth.call({"to": self.address, "data": Web3.keccak(text="authority()")[:4]})
                except (BadFunctionCallOutput, ContractLogicError, ExtraValueError) as error:
                    response = error.args[0] if error.args and isinstance(error.args[0], dict) else {}
                    if response.get("code") == 3 and "execution reverted" in str(response.get("message", "")).lower() and response.get("data") in (None, "0x"):
                        authority = bytes(32)
                    else:
                        raise NotImplementedError(f"Unreadable IPOR wrapper authority for {self.address}") from error
                if len(authority) == 32 and int.from_bytes(authority, "big") == 0:
                    return False
                raise NotImplementedError(f"IPOR wrapper {self.address} has an unreviewed authority")
            raise NotImplementedError(f"IPOR vault {self.address} has no readable access manager")
        role = access_manager.functions.getTargetFunctionRole(Web3.to_checksum_address(self.address), self.get_deposit_function_selector()).call()
        public_role = access_manager.functions.PUBLIC_ROLE().call()
        return role != public_role

    def fetch_selector_access(self, address: HexAddress, selector: HexBytes) -> tuple[bool, int]:
        """Read an account's IPOR AccessManager result for a vault selector.

        Web3.py requires checksum addresses for ABI encoding, while scanner and
        report rows commonly preserve lowercase address strings.  Normalising
        both values here keeps the public account-policy method and transaction
        pre-flight consistent.

        :param address:
            Account whose selector permission is queried.
        :param selector:
            Four-byte vault function selector.

        :return:
            Tuple of immediate admission and scheduling delay in seconds.

        :raise NotImplementedError:
            If this IPOR deployment has no readable access manager.
        """
        access_manager = self.access_manager
        if access_manager is None:
            raise NotImplementedError(f"IPOR vault {self.address} has no readable access manager")
        immediate, delay = access_manager.functions.canCall(
            Web3.to_checksum_address(address),
            Web3.to_checksum_address(self.address),
            selector,
        ).call()
        return bool(immediate), int(delay)

    def is_account_whitelisted(self, address: HexAddress) -> bool:
        """Determine whether an account belongs to IPOR's deposit access policy.

        AccessManager returns both immediate permission and a possible
        scheduling delay.  A non-zero delay proves that the account belongs to
        the policy but does not mean a synchronous deposit can be submitted
        immediately; the deposit manager enforces that distinction.

        :param address:
            Account to query for the deposit selector.

        :return:
            ``True`` for immediate or scheduled policy membership.

        :raise NotImplementedError:
            If this IPOR deployment has no readable access manager.
        """
        immediate, delay = self.fetch_selector_access(address, self.get_deposit_function_selector())
        return immediate or delay > 0

    def fetch_redemption_request_unlock(self, owner: HexAddress) -> datetime.datetime | None:
        return self.get_redemption_delay_over(owner)

    def get_deposit_manager(self) -> IPORDepositManager | ERC4626DepositManager:
        """Create the IPOR manager with AccessManager admission pre-flights.

        IPOR uses ordinary ERC-4626 transaction shapes after the caller is
        admitted.  Deployments without a readable AccessManager retain the
        generic ERC-4626 manager behaviour; their deposit permission is
        reported as ``unknown`` instead of refusing every account.

        :return:
            Caller-aware IPOR manager when its AccessManager is available,
            otherwise the generic synchronous ERC-4626 manager.
        """
        if self.access_manager is None:
            return ERC4626DepositManager(self)
        return IPORDepositManager(self)

    def get_deposit_manager_capability(self) -> VaultDepositManagerCapability:
        """Declare the implemented synchronous IPOR transaction lifecycle.

        Access policy is reported separately through
        :meth:`is_whitelisted_deposit`; static manager capability does not
        promise that an arbitrary account is currently admitted.

        :return:
            Two-way synchronous manager capability.
        """
        return self.get_synchronous_deposit_manager_capability()

    def get_historical_reader(self, stateful) -> VaultHistoricalReader:
        return IPORVaultHistoricalReader(self, stateful)

    def call_raw_signature(
        self,
        address: str,
        function: str,
        signature: bytes,
        block_identifier: BlockIdentifier,
    ) -> bytes:
        """Call a raw IPOR selector.

        IPOR Fusion fee helpers live across PlasmaVault, FeeAccount and
        FeeManager contracts. Some helper ABIs are not bundled locally, so
        selector-level reads keep the dependency small.

        :param address:
            Contract address to call.
        :param function:
            Human-readable function name for diagnostics.
        :param signature:
            Four-byte selector.
        :param block_identifier:
            Block to read.
        :return:
            Raw ABI-encoded result bytes.
        """
        call = EncodedCall.from_keccak_signature(
            address=address,
            function=function,
            signature=signature,
            data=b"",
            extra_data=None,
        )
        return call.call(self.web3, block_identifier=block_identifier)

    def fetch_performance_fee_account(self, block_identifier: BlockIdentifier) -> str:
        """Read the IPOR performance fee account address.

        The performance fee account is a ``FeeAccount`` contract that exposes
        ``FEE_MANAGER()``. The FeeManager stores the deposit/onboarding fee.

        :param block_identifier:
            Block to read.
        :return:
            Fee account address, or zero address if unset.
        """
        data = self.call_raw_signature(
            address=self.address,
            function="getPerformanceFeeData",
            signature=PERFORMANCE_FEE_CALL_SIGNATURE,
            block_identifier=block_identifier,
        )
        return decode_abi_address_word(data)

    def fetch_fee_manager(self, block_identifier: BlockIdentifier) -> str | None:
        """Read the IPOR FeeManager address.

        :param block_identifier:
            Block to read.
        :return:
            FeeManager address, or ``None`` if the fee account is unset.
        """
        performance_fee_account = self.fetch_performance_fee_account(block_identifier)
        if performance_fee_account == ZERO_ADDRESS_STR:
            return None

        try:
            data = self.call_raw_signature(
                address=performance_fee_account,
                function="FEE_MANAGER",
                signature=FEE_MANAGER_CALL_SIGNATURE,
                block_identifier=block_identifier,
            )
        except ValueError:
            return None

        fee_manager = decode_abi_address_word(data)
        if fee_manager == ZERO_ADDRESS_STR:
            return None
        return fee_manager

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Get the current management fee as a percent.

        :return:
            0.1 = 10%
        """
        data = self.call_raw_signature(
            address=self.address,
            function="getManagementFeeData",
            signature=MANAGEGEMENT_FEE_CALL_SIGNATURE,
            block_identifier=block_identifier,
        )
        management_fee = int.from_bytes(data[32:64], byteorder="big") / 10_000
        return management_fee

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float:
        """Get the current performancae fee as a percent.

        :return:
            0.1 = 10%
        """
        data = self.call_raw_signature(
            address=self.address,
            function="getPerformanceFeeData",
            signature=PERFORMANCE_FEE_CALL_SIGNATURE,
            block_identifier=block_identifier,
        )
        performance_fee = int.from_bytes(data[32:64], byteorder="big") / 10_000
        return performance_fee

    def get_deposit_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current deposit/onboarding fee as a percent.

        IPOR stores this fee in ``FeeManager.getDepositFee()`` using 18-decimal
        precision where ``1e18`` is 100%. PlasmaVault ``previewDeposit()``
        already returns shares after this fee.

        :param block_identifier:
            Block to read.
        :return:
            ``0.008`` means 0.8%.
        """
        fee_manager = self.fetch_fee_manager(block_identifier)
        if fee_manager is None:
            return 0.0

        try:
            data = self.call_raw_signature(
                address=fee_manager,
                function="getDepositFee",
                signature=DEPOSIT_FEE_CALL_SIGNATURE,
                block_identifier=block_identifier,
            )
        except ValueError:
            return 0.0

        deposit_fee = int.from_bytes(data[:32], byteorder="big") / 10**18
        return deposit_fee

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the one-share floor for the reviewed Ethereum USDC vault.

        The `restricted USDC clone <https://etherscan.io/address/0x95b2ed8f821570f85fd0e3e6e7088c6296587088#code>`__
        uses verified `PlasmaVault <https://etherscan.io/address/0x967fe60231ea5133f2c6516a3a14ae341c115286#code>`__
        and `PlasmaVaultBase <https://etherscan.io/address/0xc25bdd9099eb0dcd9ac1e7a566f4dfc0260043e7#code>`__.
        Deposits require positive assets and positive net shares. The verified
        `FeeAccount <https://etherscan.io/address/0x833643119a4c1daaafa425cf861c8aeb3265f836#code>`__
        uses a `FeeManager <https://etherscan.io/address/0x12edd8d02d973769393c2e5e4e24f0d4513aabe1#code>`__
        that rounds fee shares down. A rate below 100% leaves at least one
        net share whenever gross shares are positive. ``previewMint(1)``
        is then the upward-rounded asset cost of the first accepted raw share.

        A deposit pre-hook or management fee mint can change the share rate
        before the deposit. For example, the reviewed BDUSD vault uses a
        `balance-updating hook <https://etherscan.io/address/0x0cf053385492fef81e538f849e1e5308befc1a5c#code>`__.
        The reader measures the floor when those changes are absent and
        no votes plugin can add a check during minting. IPOR's separate
        AccessManager defines account admission.

        :param block_identifier: Common block for route, fee and preview reads.
        :return: Decimal USDC amount, or ``None`` for an unreviewed route.
        """
        if self.chain_id != 1 or self.vault_address_checksumless != IPOR_RESTRICTED_USDC_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if fetch_erc1167_implementation(self.web3, self.address, block) != IPOR_RESTRICTED_USDC_IMPLEMENTATION:
            return None

        vault = get_deployed_contract(self.web3, "ipor/PlasmaVault.json", self.address)
        base = self.plasma_vault
        if vault.functions.PLASMA_VAULT_BASE().call(block_identifier=block).lower() != IPOR_RESTRICTED_USDC_BASE:
            return None
        if vault.functions.PLASMA_VAULT_VOTES_PLUGIN().call(block_identifier=block) != ZERO_ADDRESS_STR:
            return None
        if vault.functions.asset().call(block_identifier=block).lower() != IPOR_RESTRICTED_USDC_ASSET:
            return None

        deposit_selector = self.get_deposit_function_selector()
        if base.functions.getPreHookImplementation(deposit_selector).call(block_identifier=block) != ZERO_ADDRESS_STR:
            return None
        if base.functions.getManagementFeeData().call(block_identifier=block)[1] or vault.functions.getUnrealizedManagementFee().call(block_identifier=block):
            return None

        fee_account_address = base.functions.getPerformanceFeeData().call(block_identifier=block)[0]
        if fee_account_address.lower() != IPOR_RESTRICTED_USDC_FEE_ACCOUNT:
            return None
        fee_account = get_deployed_contract(self.web3, "ipor/FeeAccount.json", fee_account_address)
        fee_manager_address = fee_account.functions.FEE_MANAGER().call(block_identifier=block)
        if fee_manager_address.lower() != IPOR_RESTRICTED_USDC_FEE_MANAGER:
            return None
        fee_manager = get_deployed_contract(self.web3, "ipor/FeeManager.json", fee_manager_address)
        if fee_manager.functions.getDepositFee().call(block_identifier=block) >= IPOR_DEPOSIT_FEE_SCALE:
            return None

        denomination = self.denomination_token
        if denomination is None or denomination.address.lower() != IPOR_RESTRICTED_USDC_ASSET:
            return None
        raw_minimum = vault.functions.previewMint(1).call(block_identifier=block)
        return denomination.convert_to_decimals(raw_minimum) if raw_minimum > 0 else None

    def get_redemption_delay(self) -> datetime.timedelta | None:
        """Get the redemption delay for the vault.

        :return: Redemption delay as a timedelta.
        """
        # IPOR vaults do not have a redemption delay
        # https://basescan.org/address/0x187937aab9b2d57D606D0C3fB98816301fcE0d1f#readContract
        access_manager = self.access_manager
        if not access_manager:
            # Buggy vault without access manager
            return None
        seconds = access_manager.functions.REDEMPTION_DELAY_IN_SECONDS().call()
        return datetime.timedelta(seconds=seconds)

    def get_redemption_delay_over(self, address: str) -> datetime.datetime | None:
        """Get the redemption delay left for an account.

        :return: When the account can redeem.
        """
        # IPOR vaults do not have a redemption delay
        # https://basescan.org/address/0x187937aab9b2d57D606D0C3fB98816301fcE0d1f#readContract
        access_manager = self.access_manager
        if not access_manager:
            # Buggy vault without access manager
            return None
        unix_timestamp = access_manager.functions.getAccountLockTime(address).call()
        return datetime.datetime.fromtimestamp(unix_timestamp, tz=datetime.timezone.utc).replace(tzinfo=None)

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        return self.get_redemption_delay()

    def get_withdrawal_period(self) -> WithdrawalPeriod | None:
        """Return IPOR's onchain account redemption delay.

        The accessor is part of IPOR's `Fusion vault access manager <https://app.ipor.io/>`__.
        """
        period = self.get_redemption_delay()
        if period is None:
            return None
        return WithdrawalPeriod(period, period, WithdrawalDelayType.delay)

    # https://app.ipor.io/fusion/arbitrum/0x4c4f752fa54dafb6d51b4a39018271c90ba1156f
    def get_link(self, referral: str | None = None) -> str:
        chain_name = get_chain_name(self.chain_id).lower()
        return f"https://app.ipor.io/fusion/{chain_name}/{self.vault_address_checksumless}"

    def fetch_deposit_closed_reason(self) -> str | None:
        """Check maxDeposit to determine if deposits are closed.

        IPOR vaults are utilisation-based.
        """
        try:
            max_deposit = self.vault_contract.functions.maxDeposit(ZERO_ADDRESS_STR).call()
            if max_deposit == 0:
                return f"{DEPOSIT_CLOSED_UTILISATION} (maxDeposit=0)"
        except Exception:
            pass
        return None

    def fetch_redemption_closed_reason(self) -> str | None:
        """IPOR maxRedeem check is unreliable, so we skip it."""
        return None

    def fetch_deposit_next_open(self) -> datetime.datetime | None:
        """Deposit timing is unpredictable - utilisation-based."""
        return None

    def fetch_redemption_next_open(self) -> datetime.datetime | None:
        """Withdrawal timing is unpredictable - utilisation-based."""
        return None

    def can_check_redeem(self) -> bool:
        """IPOR maxRedeem check is unreliable, so we skip it."""
        return False

    def fetch_lending_snapshot(self, total_assets: Decimal, block_identifier: BlockIdentifier) -> tuple[Decimal | None, Percent | None]:
        """Reuse TVL and one idle-balance read for IPOR metadata.

        This preserves the adapter's idle-assets liquidity definition.

        :param total_assets: TVL already read at the supplied source block.
        :param block_identifier: Common source block for both metrics.
        :return: Idle liquidity and utilisation fraction.
        """
        return self.fetch_idle_lending_snapshot(total_assets, block_identifier)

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
