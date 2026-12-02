"""YieldFi vault support.

YieldFi is a Web3 asset management platform that actively deploys capital
into risk-managed, high-performing DeFi strategies.
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3.contract import Contract

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import VaultSpec

logger = logging.getLogger(__name__)

#: YieldFi's manager proxy and verified implementation on Ethereum, Base and Arbitrum.
_MANAGER_ADDRESS = HexAddress("0x03acc35286baae6d73d99a9f14ef13752208c8dc")
_MANAGER_IMPLEMENTATION = HexAddress("0x7b7e9dc2ff8e48e311d727786ed6aa7b1ce6bfa8")

#: Legacy Ethereum yToken whose deposit only requires a positive share result.
_LEGACY_YTOKEN = VaultSpec(1, "0x1ce7d9942ff78c328a4181b9f3826fee6d845a97")

#: Chain and vault specific deposit implementations and their ABI files.
YIELDFI_MINIMUM_DEPOSIT_ROUTES: dict[VaultSpec, tuple[HexAddress, str]] = {
    _LEGACY_YTOKEN: (HexAddress("0x769b4010223d5707f964cf5cbeb932e71730fb64"), "lagoon/IERC4626.json"),
    VaultSpec(1, "0x19ebd191f7a24ece672ba13a302212b5ef7f35cb"): (HexAddress("0x5bf44d32260aee6b807c490e92ef0481d15ab493"), "yieldfi/YToken.json"),
    VaultSpec(1, "0x2e3c5e514eef46727de1fe44618027a9b70d92fc"): (HexAddress("0xb94758e90263b48d8f150ffc314b957e2475e247"), "yieldfi/vyToken.json"),
    VaultSpec(42161, "0x4772d2e014f9fc3a820c444e3313968e9a5c8121"): (HexAddress("0x5d83b88f8770de1788e89cc1ec5b2cda8287212c"), "yieldfi/YTokenL2.json"),
    VaultSpec(8453, "0x4772d2e014f9fc3a820c444e3313968e9a5c8121"): (HexAddress("0x5d83b88f8770de1788e89cc1ec5b2cda8287212c"), "yieldfi/YTokenL2.json"),
    VaultSpec(8453, "0xf4f447e6afa04c9d11ef0e2fc0d7f19c24ee55de"): (HexAddress("0x4ed3166fab585d9da1126955c9b1f0f61c971801"), "yieldfi/vyTokenL2.json"),
}

#: The underlying yToken into which each reviewed wrapper forwards deposits.
_YTOKEN_BY_WRAPPER: dict[VaultSpec, VaultSpec] = {
    VaultSpec(1, "0x2e3c5e514eef46727de1fe44618027a9b70d92fc"): VaultSpec(1, "0x19ebd191f7a24ece672ba13a302212b5ef7f35cb"),
    VaultSpec(8453, "0xf4f447e6afa04c9d11ef0e2fc0d7f19c24ee55de"): VaultSpec(8453, "0x4772d2e014f9fc3a820c444e3313968e9a5c8121"),
}


class YieldFiVault(ERC4626Vault):
    """YieldFi vyToken vault support.

    YieldFi is an asset management platform for the onchain economy,
    deploying capital into risk-managed DeFi strategies across stablecoins,
    ETH, and BTC.

    - Homepage: https://yield.fi/
    - Twitter: https://x.com/getyieldfi
    - GitHub: https://github.com/YieldFiLabs
    - Example vault (vyUSD): https://etherscan.io/address/0x2e3c5e514eef46727de1fe44618027a9b70d92fc

    The vyToken vaults use a vesting mechanism for reward distribution
    with configurable vesting periods.
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the source-proven YieldFi deposit floor at one block.

        The Ethereum `YTokenOld implementation <https://etherscan.io/address/0x769b4010223d5707f964cf5cbeb932e71730fb64#code>`_
        rejects zero asset amounts and zero shares. The verified
        `Ethereum yToken <https://etherscan.io/address/0x5bf44d32260aee6b807c490e92ef0481d15ab493#code>`_,
        `Arbitrum yTokenL2 <https://arbiscan.io/address/0x5d83b88f8770de1788e89cc1ec5b2cda8287212c#code>`_
        and `Base yTokenL2 <https://basescan.org/address/0x5d83b88f8770de1788e89cc1ec5b2cda8287212c#code>`_
        also enforce ``minSharesInYToken`` from their
        `verified manager <https://etherscan.io/address/0x7b7e9dc2ff8e48e311d727786ed6aa7b1ce6bfa8#code>`_.
        The `Ethereum vyToken <https://etherscan.io/address/0xb94758e90263b48d8f150ffc314b957e2475e247#code>`_
        and `Base vyTokenL2 <https://basescan.org/address/0x4ed3166fab585d9da1126955c9b1f0f61c971801#code>`_
        apply the same share threshold and deposit into the underlying yToken.

        With zero fees, mint previews give the ceiling-rounded asset cost of
        enough shares. The wrapper must clear both quotes. YieldFi's fee-bearing
        mint preview rounds the gross share count down, so fee-bearing routes
        remain unclassified.

        :param block_identifier: Block shared by the routing, threshold and preview reads.
        :return: Minimum in denomination-token units, or ``None`` outside the reviewed fee-free routes.
        """
        if self.spec not in YIELDFI_MINIMUM_DEPOSIT_ROUTES:
            return None

        block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
        vault = self._fetch_reviewed_token(self.spec, block)
        if vault is None:
            return None

        contracts = [vault]
        underlying_spec = _YTOKEN_BY_WRAPPER.get(self.spec)
        if underlying_spec is not None:
            if vault.functions.yToken().call(block_identifier=block).lower() != underlying_spec.vault_address:
                return None
            underlying = self._fetch_reviewed_token(underlying_spec, block)
            if underlying is None:
                return None
            contracts.append(underlying)

        denomination = self.denomination_token
        if denomination is None or any(contract.functions.asset().call(block_identifier=block) != denomination.address for contract in contracts):
            return None

        minimum_shares = 1
        if self.spec != _LEGACY_YTOKEN:
            if fetch_eip1967_implementation(self.web3, _MANAGER_ADDRESS, block) != _MANAGER_IMPLEMENTATION:
                return None
            for contract in contracts:
                if contract.functions.manager().call(block_identifier=block).lower() != _MANAGER_ADDRESS or contract.functions.fee().call(block_identifier=block) != 0:
                    return None
            manager = get_deployed_contract(self.web3, "yieldfi/Manager.json", _MANAGER_ADDRESS)
            minimum_shares = max(1, manager.functions.minSharesInYToken(contracts[-1].address).call(block_identifier=block))

        raw_minimum = max(contract.functions.previewMint(minimum_shares).call(block_identifier=block) for contract in contracts)
        return denomination.convert_to_decimals(max(1, raw_minimum))

    def _fetch_reviewed_token(self, spec: VaultSpec, block: BlockIdentifier) -> Contract | None:
        """Bind the verified ABI for a yToken or vyToken proxy.

        :param spec: Chain and token address from the reviewed route.
        :param block: Block at which the implementation is checked.
        :return: ABI-backed token contract, or ``None`` after an unreviewed upgrade.
        """
        implementation, abi_file = YIELDFI_MINIMUM_DEPOSIT_ROUTES[spec]
        if fetch_eip1967_implementation(self.web3, spec.vault_address, block) != implementation:
            return None
        return get_deployed_contract(self.web3, abi_file, spec.vault_address)

    def has_custom_fees(self) -> bool:
        """YieldFi uses internalised fee mechanism."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """YieldFi does not charge management fees.

        Fee information based on protocol analysis.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """YieldFi fee structure.

        Fee is configurable via setFee() but currently set to 0 on vyUSD vault.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """YieldFi vaults may have vesting periods for rewards.

        The vesting period is configurable via setVestingPeriod().
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get link to YieldFi vault page.

        YieldFi uses a single app page for all vaults.
        """
        return "https://yield.fi/"

    def can_check_deposit(self) -> bool:
        """YieldFi doesn't support address(0) checks for maxDeposit.

        The contract returns empty data for maxDeposit(address(0)).
        """
        return False
