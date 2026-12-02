"""Symbiotic Core V2 ERC-4626 vault support.

Symbiotic V2 vaults allocate a single collateral asset through a Universal
Delegator. The official `Core V2 interface <https://github.com/symbioticfi/core/blob/main/src/interfaces/vault/IVaultV2.sol>`__
defines the vault's management and performance fees, while the `vault guide
<https://docs.symbiotic.fi/get-started/what/components/vaults>`__ describes
how adapter liquidity affects redemptions.
"""

import datetime
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.symbiotic.offchain_metadata import SymbioticVaultMetadata, fetch_symbiotic_vault_metadata
from eth_defi.erc_4626.vault_protocol.symbiotic.tags import STRATEGY_TAGS
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

#: Reviewed Ethereum Keyrock vault proxy.
_REVIEWED_KEYROCK_VAULT = HexAddress("0x007e0b8e99c6134e81a1eaae754460e3202cb671")

#: Code behind the reviewed Keyrock ERC-4626 proxy.
_REVIEWED_KEYROCK_VAULT_IMPLEMENTATION = HexAddress("0x41069a712facc421fe194caa59667456863a780e")

#: Ethereum USDC denomination used by the reviewed route.
_REVIEWED_KEYROCK_ASSET = HexAddress("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48")

#: Delegator configured for the reviewed vault.
_REVIEWED_KEYROCK_DELEGATOR = HexAddress("0xc6017834f5838176800c6c4db8cdeb6463f33d78")

#: Delegator implementation whose deposit hook and queue sweeps were reviewed.
_REVIEWED_KEYROCK_DELEGATOR_IMPLEMENTATION = HexAddress("0xa74f3107c29d514084ba37bc0e7650cc55fc39e4")

#: Adapter proxies in delegation order with the verified versions of each.
_REVIEWED_KEYROCK_ADAPTERS: dict[HexAddress, tuple[HexAddress, ...]] = {
    HexAddress("0x37cf0f8f123c615b22f77a06e9176333ca585e47"): (HexAddress("0xdf46e374c73907ec8537c35b302009f935a035cd"),),
    HexAddress("0xa9c40a41b7b03d2848348d3940029cba2a0b48ee"): (HexAddress("0xc41b9c2300e444d7031ebde8ae24e40c268fae91"),),
    HexAddress("0x037356ac97ff97be419cc608279e4389fa7f2cfc"): (
        HexAddress("0x62a3bff08b021bcd3abad49bf44f77e93a93f86a"),
        HexAddress("0x396dfd78c2ea65940ddcb8c9496c9844d063e2a5"),
    ),
}


class SymbioticVault(ERC4626Vault):
    """Read Symbiotic Core V2 fee configuration and vault links.

    A Symbiotic curator may charge management and performance fees, and the
    protocol may add its own cached fee component. Both are collected by share
    minting and are reflected in the ERC-4626 share price. Direct redemption
    can wait for adapter deallocation, so this adapter deliberately does not
    certify the inherited synchronous deposit manager.
    """

    #: Symbiotic V2 fee denominator from ``IVaultV2.MAX_FEE``.
    FEE_SCALE = 10**18

    @cached_property
    def symbiotic_metadata(self) -> SymbioticVaultMetadata | None:
        """Fetch official curator-submitted vault metadata on first access.

        :return:
            Metadata from Symbiotic's public metadata API, or ``None`` when
            the vault has no reviewed metadata record.
        """
        return fetch_symbiotic_vault_metadata(self.vault_address)

    @property
    def description(self) -> str | None:
        """Return the curator-provided vault strategy description.

        :return:
            Full vault description from official offchain metadata, if present.
        """
        return self.symbiotic_metadata.get("description") if self.symbiotic_metadata else None

    @property
    def short_description(self) -> str | None:
        """Return a listing-friendly first sentence of the vault description.

        :return:
            First sentence of the official description, if present.
        """
        description = self.description
        if not description:
            return None
        sentence_end = description.find(". ")
        return description[: sentence_end + 1] if sentence_end >= 0 else description.rstrip(".") + "."

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained strategy tags for this Symbiotic vault.

        :return:
            Copy of the tag set, or ``None`` when this vault has not yet been
            classified.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    @property
    def manager_name(self) -> str | None:
        """Return the official Symbiotic curator display name.

        :return:
            Curator name from official metadata, if present.
        """
        return self.symbiotic_metadata.get("curator_name") if self.symbiotic_metadata else None

    def is_whitelisted_deposit(self) -> bool:
        """Read Symbiotic V2's optional depositor allowlist.

        :return: Whether the depositor whitelist is enabled.
        """
        return bool(self.fetch_uint256("depositWhitelist()", "latest"))

    def is_account_whitelisted(self, address: str) -> bool:
        """Check the sender against the enabled Symbiotic whitelist.

        :param address: Account submitting the deposit.
        :return: Whether the deposit policy admits this sender.
        """
        if not self.is_whitelisted_deposit():
            return True
        result = self.web3.eth.call({"to": self.address, "data": Web3.keccak(text="isDepositorWhitelisted(address)")[:4] + bytes.fromhex(address.removeprefix("0x")).rjust(32, b"\x00")})
        return bool(int.from_bytes(result, "big"))

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the absence of an amount floor for the reviewed Keyrock route.

        The `Keyrock VaultV2 implementation <https://etherscan.io/address/0x41069a712facc421fe194caa59667456863a780e#code>`__
        accepts deposits that round down to zero shares. Its deposit hook calls
        the `UniversalDelegator <https://etherscan.io/address/0xa74f3107c29d514084ba37bc0e7650cc55fc39e4#code>`__
        to sweep pending withdrawals and allocate free assets.
        The reviewed `Morpho adapter <https://etherscan.io/address/0xdf46e374c73907ec8537c35b302009f935a035cd#code>`__
        catches failed external deposits and withdrawals. The
        `LiquidLane <https://etherscan.io/address/0xc41b9c2300e444d7031ebde8ae24e40c268fae91#code>`__
        adapter and both ThreeF versions
        (`earlier <https://etherscan.io/address/0x62a3bff08b021bcd3abad49bf44f77e93a93f86a#code>`__,
        `later <https://etherscan.io/address/0x396dfd78c2ea65940ddcb8c9496c9844d063e2a5#code>`__)
        supply no automatic deposit allocation. The route has no
        minimum amount. Admission, deposit capacity and pending withdrawals
        affect whether a given transaction can complete.

        :param block_identifier:
            Block at which the vault, delegator, and adapter implementations
            are checked. ``latest`` is resolved once so all reads use one block.
        :return:
            Zero denomination-token units for the reviewed route, or ``None``
            when the deployment or any registered adapter is outside scope.
        """
        if self.chain_id != 1 or self.vault_address.lower() != _REVIEWED_KEYROCK_VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier

        if fetch_eip1967_implementation(self.web3, self.vault_address, block) != _REVIEWED_KEYROCK_VAULT_IMPLEMENTATION:
            return None

        vault = get_deployed_contract(self.web3, "symbiotic/VaultV2.json", self.vault_address)
        asset = vault.functions.asset().call(block_identifier=block)
        if asset.lower() != _REVIEWED_KEYROCK_ASSET:
            return None

        delegator_address = vault.functions.delegator().call(block_identifier=block)
        if delegator_address.lower() != _REVIEWED_KEYROCK_DELEGATOR:
            return None

        if fetch_eip1967_implementation(self.web3, _REVIEWED_KEYROCK_DELEGATOR, block) != _REVIEWED_KEYROCK_DELEGATOR_IMPLEMENTATION:
            return None

        delegator = get_deployed_contract(self.web3, "symbiotic/UniversalDelegator.json", _REVIEWED_KEYROCK_DELEGATOR)
        adapter_count = delegator.functions.getAdaptersLength().call(block_identifier=block)
        if adapter_count != len(_REVIEWED_KEYROCK_ADAPTERS):
            return None

        for index, (expected_adapter, reviewed_implementations) in enumerate(_REVIEWED_KEYROCK_ADAPTERS.items()):
            adapter = delegator.functions.adapters(index).call(block_identifier=block)
            if adapter.lower() != expected_adapter:
                return None
            if fetch_eip1967_implementation(self.web3, expected_adapter, block) not in reviewed_implementations:
                return None

        return Decimal(0)

    def fetch_uint256(self, function_signature: str, block_identifier: BlockIdentifier) -> int:
        """Read a no-argument unsigned integer method from the vault.

        Symbiotic publishes the canonical interface, so a short stable-selector
        reader is sufficient for the four fee fields and avoids vendoring a
        large generated ABI.

        :param function_signature:
            Canonical Solidity signature of the no-argument view function.
        :param block_identifier:
            Block at which to read the configuration.
        :return:
            Decoded unsigned integer result.
        """
        result = self.web3.eth.call(
            {
                "to": self.vault_address,
                "data": Web3.keccak(text=function_signature)[:4],
            },
            block_identifier=block_identifier,
        )
        return int.from_bytes(result, byteorder="big")

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """Return the combined annual management fee as a ratio.

        Symbiotic stores management fees per second. This method annualises the
        curator fee and the protocol fee cached on the vault so the common vault
        fee schema can report the amount paid by a share holder.

        :param block_identifier:
            Block at which to read the active fee configuration.
        :return:
            Annual management fee ratio, such as ``0.01`` for 1%.
        """
        raw_fee_per_second = self.fetch_uint256("managementFee()", block_identifier) + self.fetch_uint256("lastProtocolManagementFee()", block_identifier)
        return raw_fee_per_second * datetime.timedelta(days=365).total_seconds() / self.FEE_SCALE

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float:
        """Return the combined performance fee as a ratio.

        Both curator and protocol performance fees use ``MAX_FEE`` scaling and
        are collected through share minting when the vault realises interest.

        :param block_identifier:
            Block at which to read the active fee configuration.
        :return:
            Performance fee ratio, such as ``0.20`` for 20%.
        """
        raw_fee = self.fetch_uint256("performanceFee()", block_identifier) + self.fetch_uint256("lastProtocolPerformanceFee()", block_identifier)
        return raw_fee / self.FEE_SCALE

    def get_estimated_lock_up(self) -> datetime.timedelta | None:  # noqa: PLR6301
        """Return no fixed lock-up estimate for adapter-backed withdrawals.

        A redemption can trigger adapter deallocation and may be queued. The
        duration depends on the curator's selected adapters rather than a vault
        constant, so reporting a zero duration would be misleading.

        :return:
            ``None`` because no protocol-wide duration can be calculated.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:  # noqa: ARG002
        """Return the official Symbiotic application link for this vault.

        :param referral:
            Optional referral code, unsupported by the Symbiotic vault URL.
        :return:
            Address-specific Symbiotic application URL.
        """
        return f"https://app.symbiotic.fi/vault/{self.vault_address}"
