"""MAAT strategies accept deposits only from registered token vaults."""

from decimal import Decimal

from eth_typing import BlockIdentifier
from web3 import Web3

from eth_defi.abi import get_deployed_contract
from eth_defi.vault.fee import VaultFeeMode

from eth_defi.erc_4626.vault import ARBITRUM_MAAT_PUBLIC_VAULT, ERC4626Vault


#: Verified runtime hash of the direct Arbitrum MaatVaultV1 deployment.
_MAAT_ARBITRUM_V1_RUNTIME_HASH = "a20d22df7963f98b5647b696c88d72df23ec8f179926f43108e01dde4af997c4"


def fetch_maat_public_vault_v1_minimum_deposit(
    vault: ERC4626Vault,
    block_identifier: BlockIdentifier = "latest",
) -> Decimal | None:
    """Read the configurable floor on MAAT's public MaatVaultV1 deployment.

    The verified direct Arbitrum deployment checks ``_assets >= minAmount``
    before converting shares, and its owner can change ``minAmount``. Sourcify
    verifies the exact source and runtime at
    `MaatVaultV1 0x6bcc...ee2b <https://sourcify.dev/server/v2/contract/42161/0x6bccf39ddc5f71b559b5fada94330eec6945ee2b?fields=all>`__.
    The helper checks the observed runtime and denomination before reading
    the amount at the observation block.

    :param vault: Generic ERC-4626 descriptor for the public MaatVaultV1.
    :param block_identifier: State block for runtime, asset and minimum reads.
    :return: Decimal asset-token minimum, or ``None`` outside the verified scope.
    """
    if vault.spec != ARBITRUM_MAAT_PUBLIC_VAULT:
        return None

    block = vault.web3.eth.block_number if block_identifier == "latest" else block_identifier
    runtime = vault.web3.eth.get_code(vault.address, block_identifier=block)
    if Web3.keccak(runtime).hex() != _MAAT_ARBITRUM_V1_RUNTIME_HASH:
        return None

    contract = get_deployed_contract(vault.web3, "maat/MaatVaultV1.json", vault.address)
    asset = contract.functions.asset().call(block_identifier=block)
    denomination = vault.denomination_token
    if denomination is None or asset.lower() != denomination.address.lower():
        return None

    raw_minimum = contract.functions.minAmount().call(block_identifier=block)
    return denomination.convert_to_decimals(raw_minimum)


class MaatVault(ERC4626Vault):
    """Identify MAAT strategies that accept deposits only from registered vaults.

    The MAAT address-provider contract maintains this registration. An ordinary
    wallet cannot deposit merely because the strategy uses an ERC-4626 interface.
    """

    def is_whitelisted_deposit(self) -> bool:
        """Mark deposits as restricted because ``onlyTokenVault`` requires registration.

        :return: ``True`` because MAAT's provider must register the caller.
        """
        return True

    def is_account_whitelisted(self, address: str) -> bool:
        """Check registration in the provider used by MAAT's deposit restriction.

        Read the provider address from the strategy, then ask its ``isVault``
        function about the depositing account. Both reads use the adapter's
        selected block so historical checks use the corresponding registration.

        :param address: Account submitting the deposit.
        :return: Whether the provider recognises this account as a token vault.
        """
        provider = self.web3.eth.call({"to": self.address, "data": Web3.keccak(text="MaatAddressProvider()")[:4]}, block_identifier=self._get_block_identifier())
        if len(provider) != 32 or not int.from_bytes(provider, "big"):
            raise NotImplementedError(f"Unreadable MAAT address provider for {self.address}")
        provider_address = Web3.to_checksum_address(provider[-20:])
        result = self.web3.eth.call({"to": provider_address, "data": Web3.keccak(text="isVault(address)")[:4] + bytes.fromhex(address.removeprefix("0x")).rjust(32, b"\x00")}, block_identifier=self._get_block_identifier())
        if len(result) != 32:
            raise NotImplementedError(f"Unreadable MAAT admission for {self.address}")
        return bool(int.from_bytes(result, "big"))

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the unknown amount for the restricted MAAT strategy.

        The verified
        `Arbitrum HarvestV2Strategy <https://sourcify.dev/server/v2/contract/42161/0x466aa7fe90e1b2797f53ab303e677379c6542e7f?fields=sources,compilation>`__
        rejects zero shares and deposits on behalf of registered token vaults.
        At block 487,039,644 it held one raw asset unit with zero shares,
        so its conversion rounded every deposit to zero. The nested
        `Harvest implementation <https://arbiscan.io/address/0x3ec0dd8a5b6c13e17a3713e38fc20e49f11330e7#code>`__
        also delegates to a strategy when ``investOnDeposit()`` is enabled.

        :param block_identifier: Unused for this review of the restricted route.
        :return: ``None`` because the reviewed strategy has no usable amount floor.
        """
        del block_identifier
        return None

    def get_fee_mode(self) -> VaultFeeMode:
        """MAAT collects performance fees by minting strategy shares.

        :return: Fee mode where newly minted shares dilute existing holders.
        """
        return VaultFeeMode.internalised_minting

    def get_management_fee(self, block_identifier: BlockIdentifier = "latest") -> float:
        """MAAT's reviewed Strategy charges no management fee.

        :param block_identifier: Unused for the fixed zero management fee.
        :return: Zero annual management fee.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier = "latest") -> float:
        """Convert the stored performance fee using MAAT's declared scale.

        Divide ``performanceFee`` by ``feePrecision`` from the same requested
        block rather than assuming that the stored number is a percentage.

        :param block_identifier: Contract state snapshot.
        :return: Performance fee as a fraction.
        """
        values = [int.from_bytes(self.web3.eth.call({"to": self.address, "data": Web3.keccak(text=name)[:4]}, block_identifier=block_identifier), "big") for name in ("performanceFee()", "feePrecision()")]
        return values[0] / values[1]
