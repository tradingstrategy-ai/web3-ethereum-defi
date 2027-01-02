"""Chamber deployments used by Infinite Trading.

Factory and manager addresses:
https://github.com/DefiLlama/DefiLlama-Adapters/blob/main/projects/infinite/index.js
"""

from eth_typing import HexAddress

PROTOCOL_NAME = "Infinite Trading"

FACTORY_ABI = "dhedge/PoolFactoryCurrent.json"
POOL_ABI = "dhedge/PoolLogicCurrent.json"
MANAGER_ABI = "dhedge/PoolManagerLogicCurrent.json"
LEGACY_FACTORY_ABI = "dhedge/PoolFactoryV24.json"

#: Shared Chamber V2 factory proxies, by EVM chain.
FACTORIES: dict[int, HexAddress] = {
    1: HexAddress("0x96D33bCF84DdE326014248E2896F79bbb9c13D6d"),
    10: HexAddress("0x5e61a079A178f0E5784107a4963baAe0c5a680c6"),
    137: HexAddress("0xfdc7b8bFe0DD3513Cc669bB8d601Cb83e2F69cB0"),
    8453: HexAddress("0x49Afe3abCf66CF09Fab86cb1139D8811C8afe56F"),
    42161: HexAddress("0xffFb5fB14606EB3a548C113026355020dDF27535"),
}

#: DAO treasury, DAO gas Safe and operations wallet.
MANAGERS = (
    HexAddress("0xb5dB6e5a301E595B76F40319896a8dbDc277CEfB"),
    HexAddress("0x1E2cD0E5905AFB73a67c497D82be271Cc65302Eb"),
    HexAddress("0xE6C312d661bE5e3eC022e2F18e084713A434A340"),
)

#: Chamber counts NAV, USD/share and pool token supply in 18-decimal units.
ACCOUNTING_SCALE = 10**18
