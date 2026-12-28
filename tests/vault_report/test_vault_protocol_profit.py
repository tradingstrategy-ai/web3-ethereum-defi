"""Calendar-year protocol rankings for the standalone growth charts."""

import runpy
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import plotly.graph_objects as go
import pytest
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.vault_report.vault_probes import Exposure

SCRIPT_PATH = Path(__file__).parents[2] / "scripts/erc-4626/plot-vault-strategy-growth.py"


def test_protocol_profit(tmp_path: Path) -> None:
    """Rank cleaned, fee-adjusted returns within each protocol and weight vaults equally."""
    calculate = runpy.run_path(str(SCRIPT_PATH))["calculate_protocol_profit"]
    # A and B have different return ranges. A global quartile would miss B.
    # A has a tie at the cutoff and a performance fee on the highest return.
    gains = [0.50, 0.30, 0.30, 0.20, 0.15, 0.04, 0.03, 0.02, -1.0, 0.90, 0.80, 0.70, 0.60]
    ids = [f"vault-{i}" for i in range(len(gains))]
    fees = {"fee_mode": "externalised", "management": 0.0, "performance": 0.2, "deposit": 0.0, "withdraw": 0.0}
    vaults = pd.DataFrame(
        {
            "protocol_label": ["A"] * 5 + ["B"] * 4 + ["A", "B", "C", "B"],
            "protocol_identified": True,
            "risk": "Low",
            "flags": [None] * len(gains),
            "address": ids,
            "risk_numeric": [1] * 10 + [999, 1, 1],
            "net_fees": [fees] + [None] * (len(gains) - 1),
        },
        index=ids,
    )
    vaults["protocol"] = vaults["protocol_label"]
    rates = pd.Series(1.0, index=ids)
    records = []
    for vault_id, gain in zip(ids, gains, strict=True):
        # The opening observation's return starts in 2025. Only the next
        # two intervals belong to this window. One vault is too young.
        start = "2026-10-01" if vault_id == "vault-9" else "2026-01-01"
        assets = {"vault-0": 25_001, "vault-12": float("inf")}.get(vault_id, 100_000)
        for date, change in [(start, 3.0), ("2026-11-01", gain), ("2026-12-13 12:00", 0.1), ("2026-12-14", 5.0)]:
            records.append((vault_id, pd.Timestamp(date), change, assets))
    path = tmp_path / "prices.parquet"
    pd.DataFrame(records, columns=["id", "timestamp", "returns_1h", "total_assets"]).assign(block_number=100).to_parquet(path)

    result = calculate(path, vaults, rates, pd.Timestamp("2026-12-13"))

    # C has one qualifying vault and still takes part in the protocol ranking.
    assert result.index.tolist() == ["C", "A", "B"]
    assert result["eligible"].tolist() == [1, 5, 4]
    assert result["selected"].tolist() == [1, 2, 1]
    # The first vault earns 65% gross and 52% net over 346.5 days.
    exponent = 365.25 / 346.5
    assert result.at["A", "average_cagr"] == pytest.approx((1.52**exponent + 1.43**exponent) / 2 - 1)
    assert result.at["B", "average_cagr"] == pytest.approx(1.144**exponent - 1)
    assert result.at["C", "average_cagr"] == pytest.approx(1.87**exponent - 1)


def test_protocol_profit_eligibility(tmp_path: Path) -> None:
    """Filter closing USD TVL, blacklists and active withdrawal warnings before ranking."""
    calculate = runpy.run_path(str(SCRIPT_PATH))["calculate_protocol_profit"]
    ids = ["leader", "second", "third", "fourth", "exact", "below", "missing", "blacklisted", "flagged", "registry", "illiquid", "withdrawals-paused", "old-pause", "deposits-paused", "observed-pause", "stale-balance"]
    vaults = pd.DataFrame(
        {
            "protocol": "Example",
            "protocol_label": "Example",
            "protocol_identified": True,
            "address": ids,
            "risk": "Low",
            "risk_numeric": 20,
            "flags": [None] * len(ids),
            "net_fees": None,
        },
        index=ids,
    )
    vaults.at["blacklisted", "risk"] = "Blacklisted"
    vaults.at["flagged", "flags"] = ["broken"]
    vaults.at["registry", "address"] = "0xf80c0529bd94c773844e459853cd91b9263dd525"
    vaults["withdrawal_capacity_limit"] = None
    vaults.at["illiquid", "withdrawal_capacity_limit"] = {"capacity_warning": True}
    vaults.at["withdrawals-paused", "withdrawal_capacity_limit"] = {"withdrawals_paused": True}
    vaults.at["old-pause", "withdrawal_capacity_limit"] = {"pause_warning": True}
    # The export reports a combined pause warning and stores its direction separately.
    vaults["withdrawal_capacity_observation"] = None
    vaults.at["deposits-paused", "withdrawal_capacity_limit"] = {"pause_warning": True}
    vaults.at["deposits-paused", "withdrawal_capacity_observation"] = {"deposits_paused": True}
    vaults.at["observed-pause", "withdrawal_capacity_observation"] = {"withdrawals_paused": True}
    rates = pd.Series(1.0, index=ids)
    rates["leader"] = 2.0
    rates["below"] = 0.5
    balances = {"leader": 12_501, "exact": 25_000, "below": 49_999, "missing": None}
    # Every excluded vault would win the ranking if it slipped through.
    gains = {"leader": 0.1, "second": 0.05, "third": 0.05, "fourth": 0.05, "exact": 0.04, "deposits-paused": 0.03}
    records = []
    for vault_id in ids:
        records.extend(
            [
                (vault_id, "2026-01-01", 0.0, 100_000),
                (vault_id, "2026-10-01", gains.get(vault_id, 0.9), 100_000),
                (vault_id, "2026-12-13", None, balances.get(vault_id, 100_000)),
                (vault_id, "2026-12-14", 0.0, 100_000),
            ]
        )
    prices = pd.DataFrame(records, columns=["id", "timestamp", "returns_1h", "total_assets"])
    prices["timestamp"] = pd.to_datetime(prices["timestamp"])
    # The last pre-cutoff balance must be in the closing week.
    prices.loc[(prices["id"] == "stale-balance") & (prices["timestamp"] == "2026-12-13"), "timestamp"] = pd.Timestamp("2026-12-06 23:59:59")
    path = tmp_path / "prices.parquet"
    prices.assign(block_number=100).to_parquet(path)

    result = calculate(path, vaults, rates, pd.Timestamp("2026-12-13"))

    assert result.at["Example", "eligible"] == len(gains)
    assert result["selected"].to_dict() == {"Example": 2}
    exponent = 365.25 / 273
    assert result.at["Example", "average_cagr"] == pytest.approx((1.1**exponent + 1.05**exponent) / 2 - 1)


def test_lending_capacity_before_quartile(tmp_path: Path) -> None:
    """Reject missing, stale and insufficient lending capacity before choosing the winners."""
    calculate = runpy.run_path(str(SCRIPT_PATH))["calculate_protocol_profit"]
    ids = ["exact", "short", "above-tvl", "unmeasured", "stale", "paused", "maple", "credit", "other", "146-0x94e84f3a18a9f318a2915058d4f49c3565bc935e", "43114-0xddee006f6f0b2eab40531b82be9e5c7cf7ec4ca9", "1-0xe9d33286f0e37f517b1204aa6da085564414996d"]
    vaults = pd.DataFrame(
        {
            "protocol": "Euler",
            "protocol_label": "Euler",
            "protocol_slug": "euler",
            "group": "lending",
            "strategy_tags": [[] for _ in ids],
            "protocol_identified": True,
            "address": [key.split("-")[-1] for key in ids],
            "risk": "Low",
            "risk_numeric": 20,
            "flags": [None] * len(ids),
            "net_fees": None,
            "withdrawal_capacity_limit": [{"capacity_warning": False, "current_tvl": "100000", "current_capacity": "15000"} for _ in ids],
            "withdrawal_capacity_observation": [{"status": "measured"} for _ in ids],
        },
        index=ids,
    )
    vaults.at["above-tvl", "withdrawal_capacity_limit"]["current_capacity"] = "100001"
    vaults.at["short", "withdrawal_capacity_limit"]["current_capacity"] = "14999.999999"
    vaults.at["stale", "withdrawal_capacity_observation"]["status"] = "stale"
    vaults.at["paused", "withdrawal_capacity_observation"]["withdrawals_paused"] = True
    for key in ("maple", "credit", "other", ids[-1]):
        slug = "maple" if key == ids[-1] else key
        vaults.loc[key, ["protocol_label", "protocol", "protocol_slug", "group"]] = [slug, slug, slug, "other"]
    vaults.at["credit", "strategy_tags"] = ["rwa_lending"]
    for key in ("unmeasured", "maple", "credit", "other"):
        vaults.at[key, "withdrawal_capacity_limit"] = None
    records = [(key, pd.Timestamp(date), gain, 100000, 42) for key in ids for date, gain in [("2026-01-01", 0), ("2026-12-13", 0.05 if key == "exact" else 0.9)]]
    path = tmp_path / "prices.parquet"
    pd.DataFrame(records, columns=["id", "timestamp", "returns_1h", "total_assets", "block_number"]).to_parquet(path)
    result = calculate(path, vaults, pd.Series(1.0, index=ids), pd.Timestamp("2026-12-13"))
    assert result["eligible"].to_dict() == {"Euler": 1, "other": 1}
    assert result.at["Euler", "average_cagr"] == pytest.approx(1.05 ** (365.25 / 346) - 1)


def test_euler_earn_redeemable_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Add idle funds and withdrawable positions, rejecting blacklisted strategies and failed reads."""
    screen = runpy.run_path(str(SCRIPT_PATH))["filter_lending_capacity"]
    ids = ["1-0x" + "1" * 40, "1-0x" + "2" * 40, "1-0x" + "3" * 40, "1-0x" + "4" * 40]
    candidates = pd.DataFrame({"protocol_slug": "euler", "features": [["euler_earn_like"] for _ in ids], "withdrawal_capacity_observation": [{"status": "unsupported"} for _ in ids]}, index=ids)
    exact, short, blacklisted, failed = 111, 222, 333, 444
    blocks = pd.Series([exact, short, blacklisted, failed], index=ids)

    def fetch_positions(web3: Web3, address: HexAddress, chain_id: int, block: int) -> tuple[list[Exposure], float, float]:
        assert web3.eth.chain_id == chain_id == 1 and block == blocks.at[f"1-{address}"]
        if block == failed:
            message = "Missing historical state"
            raise ValueError(message)
        market = "0xae79b0d94e1c53cd2e8160899b8d58ec138d341f" if block == blacklisted else "0x" + "5" * 40
        return [Exposure(market=market, kind="euler_strategy", assets=95, share_of_assets=0.95, redeemable=9 if block == short else 10)], 100, 5

    monkeypatch.delenv("JSON_RPC_ETHEREUM", raising=False)
    with pytest.raises(ValueError, match="JSON_RPC_ETHEREUM"):
        screen(candidates, blocks, max_workers=1)
    monkeypatch.setitem(screen.__globals__, "read_json_rpc_url", lambda _chain_id: "test")
    monkeypatch.setitem(screen.__globals__, "create_multi_provider_web3", lambda _url: SimpleNamespace(eth=SimpleNamespace(chain_id=1)))
    monkeypatch.setitem(screen.__globals__, "fetch_euler_earn_facts", fetch_positions)
    assert screen(candidates, blocks, max_workers=1).index.tolist() == ids[:1]


def test_curator_tvl_across_chains() -> None:
    """Combine balances by curator before checking the weekly $10,000 threshold."""
    build = runpy.run_path(str(SCRIPT_PATH))["build_growth_series"]
    ids = ["1-a", "10-b", "1-c", "1-d", "1-e"]
    vaults = pd.DataFrame({"curator_slug": ["shared", "shared", "solo", "", None], "strategy_tags": [["lending"]] * len(ids), "is_perp_dex": False}, index=ids)
    tvl = pd.DataFrame([[6000, 4000, 10000, 20000, 20000], [6000, 3999, 10000, 20000, 20000]], columns=ids, index=pd.to_datetime(["2026-12-06", "2026-12-13"]))
    charts, _ = build(vaults, tvl)
    assert charts["vault-strategy-types-growth"]["Curators"].tolist() == [2, 1]


def test_us_fund_launches() -> None:
    """Carry earlier year-end totals forward and show the provisional figure only once available."""
    add_launches = runpy.run_path(str(SCRIPT_PATH))["add_us_fund_launches"]
    fig = go.Figure()
    add_launches(fig, pd.Timestamp("2025-01-01"), pd.Timestamp("2026-09-30"))
    assert list(fig.data[-1].x) == [pd.Timestamp("2025-12-31"), pd.Timestamp("2026-09-30")]
    assert list(fig.data[-1].y) == [6020, 7235]
    assert "provisional" in fig.data[-1].text[-1]
    earlier = go.Figure()
    add_launches(earlier, pd.Timestamp("2025-01-01"), pd.Timestamp("2026-09-29"))
    assert list(earlier.data[-1].y) == [6020]


def test_protocol_profit_fee_schedules() -> None:
    """Apply remaining exit fees once and preserve share-price returns for incomplete schedules."""
    annualise = runpy.run_path(str(SCRIPT_PATH))["annualise_vault_return"]
    fees = {"fee_mode": "internalised_minting", "management": 0.0, "performance": 0.0, "deposit": 0.0, "withdraw": 0.01}
    row = pd.Series({"start_at": pd.Timestamp("2026-01-01"), "end_at": pd.Timestamp("2026-12-13"), "growth": 1.10, "net_fees": fees})
    assert annualise(row) == pytest.approx((1.1 * 0.99) ** (365.25 / 346) - 1)
    row["net_fees"] = fees | {"fee_mode": "externalised", "performance": None}
    assert annualise(row) == pytest.approx(1.1 ** (365.25 / 346) - 1)
