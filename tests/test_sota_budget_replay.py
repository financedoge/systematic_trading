"""Causal execution and shadow/actual separation on deterministic synthetic bars."""
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sota_budget_replay import Study
from systematic_trading.backtest.engine import DailyBacktestEngine
from systematic_trading.domain.portfolio import AllocationTarget, CashBalance


def fixture():
    dates = [str(date(2026, 1, 1) + timedelta(days=i)) for i in range(96)]
    symbols = ["SPY", "IEF", "GLD"]
    close = np.array([[100 + i * .10, 100 + i * .03, 100 + i * .05] for i in range(95)])
    # At signal 66 SPY becomes negative, at 67 it turns positive again. The
    # delayed exit will occur at 68, after restoration was already signalled.
    close[66, 0] = 95
    close[67:, 0] += 5
    opens = close * 1.001
    inputs = dict(days=np.array(dates[:-1]), symbols=np.array(symbols), close=close, open=opens)
    tape = {dates[t + 1]: dict(known_through=dates[t], signal_session=dates[t + 1],
              weights={"SPY": "0.4000000000000000000000000001", "IEF": ".30", "GLD": ".20"})
            for t in range(63, 95)}
    monthly = {dates[t]: deepcopy(tape[dates[t]]) for t in (64, 85)}
    recipe = {"universeMembers": [dict(symbol=s, name=s, asset_class="etf", exchange="NYSE",
               quote_currency="USD", country="US") for s in symbols]}
    return inputs, monthly, tape, recipe, dates


def make():
    inputs, monthly, tape, recipe, dates = fixture()
    return Study(inputs, monthly, tape, recipe, start=dates[64]), dates


def test_exact_parent_schedule_matches_shared_engine_to_cent():
    study, dates = make()
    result = study.run()
    sessions = [date.fromisoformat(d) for d in dates[64:95]]
    engine = DailyBacktestEngine().run(
        trade_dates=sessions, instruments=study.members,
        initial_cash=[CashBalance(currency="USD", amount=D(1_000_000))],
        daily_prices={d: study.prices["close"][study.day_index[str(d)]] for d in sessions},
        daily_rebalance_prices={d: study.prices["close"][study.day_index[str(d)] - 1] for d in sessions},
        daily_execution_prices={d: study.prices["open"][study.day_index[str(d)]] for d in sessions},
        daily_fx_to_cnh={d: {"USD": D(1)} for d in sessions}, transaction_cost_bps=D(5),
        target_schedule={date.fromisoformat(d): [AllocationTarget(symbol=s, target_weight=D(w),
            sleeve="test", rationale="test") for s, w in row["weights"].items()]
            for d, row in study.monthly.items()})
    assert [r["nav"] for r in result["paths"]] == [float(r.nav_cnh) for r in engine.nav_series]
    assert [r["cash"] for r in result["paths"]] == [float(r.cash_cnh) for r in engine.nav_series]
    assert result["audit"][-1]["quantities"] == {p.symbol: p.quantity for p in engine.final_snapshot.positions}


def test_exit_and_restore_retain_survivor_shares_and_virtual_budget():
    study, dates = make()
    result = study.run(holding="restore")
    fills = [(f["date"], f["symbol"], f["reason"]) for f in result["fills"]]
    assert (dates[67], "SPY", "exit") in fills
    assert (dates[68], "SPY", "restore") in fills
    audit = {r["date"]: r for r in result["audit"]}
    assert "SPY" not in audit[dates[67]]["quantities"]
    assert audit[dates[67]]["virtual_budget"][0] > 0
    for s in ("IEF", "GLD"):
        assert audit[dates[65]]["quantities"][s] == audit[dates[68]]["quantities"][s]
    assert all(r["cash"] >= 0 for r in result["paths"])
    for row in result["audit"]:
        assert sum(row["virtual_budget"]) == pytest.approx(1.)


def test_latched_exit_is_not_restored_until_budget_rebuild():
    study, dates = make()
    result = study.run(holding="latch")
    assert any(f["date"] == dates[67] and f["reason"] == "exit" for f in result["fills"])
    assert not any(f["reason"] == "restore" for f in result["fills"])
    audit = {r["date"]: r for r in result["audit"]}
    assert "SPY" not in audit[dates[84]]["quantities"]
    assert audit[dates[85]]["quantities"]["SPY"] > 0


def test_delayed_exit_restore_do_not_overwrite_or_lose_reentry():
    study, dates = make()
    result = study.run(holding="restore", delay=1)
    fills = [(f["date"], f["known_through"], f["symbol"], f["reason"]) for f in result["fills"]]
    assert (dates[68], dates[66], "SPY", "exit") in fills
    assert (dates[69], dates[67], "SPY", "restore") in fills
    assert result["schedule"][dates[69]]["reference"]["SPY"] == str(study.prices["close"][67]["SPY"])
    assert len(result["pending"]) == 2
    assert [r["known"] for r in result["pending"]] == dates[93:95]


def test_zero_adopted_budget_cannot_become_holding_on_positive_momentum():
    inputs, monthly, tape, recipe, dates = fixture()
    for row in [*monthly.values(), *tape.values()]:
        row["weights"]["SPY"] = "0"
    study = Study(inputs, monthly, tape, recipe, start=dates[64])
    result = study.run(holding="restore")
    assert all(f["symbol"] != "SPY" for f in result["fills"])
    assert all(r["virtual_budget"][0] == 0 for r in result["audit"])


def test_winner_withholding_keeps_virtual_targets_dates_and_other_weights():
    study, dates = make()
    original = study.run(holding="restore", timing=".10")
    removed = study.run(holding="restore", timing=".10", removed=["SPY"])
    assert removed["events"] == original["events"]
    assert [r["virtual_budget"] for r in removed["audit"]] == [r["virtual_budget"] for r in original["audit"]]
    assert all(f["symbol"] != "SPY" for f in removed["fills"])
    for symbol in ("IEF", "GLD"):
        assert removed["schedule"][dates[64]]["desired"][symbol] == original["schedule"][dates[64]]["desired"][symbol]
    assert removed["paths"][0]["cash"] > original["paths"][0]["cash"]
    assert removed["removed"] == ["SPY"]


def test_future_price_and_target_perturbations_cannot_change_earlier_path():
    inputs, monthly, tape, recipe, dates = fixture()
    first = Study(inputs, monthly, tape, recipe, start=dates[64]).run(
        method="erc", holding="restore", timing=".10", delay=1, until=dates[76])
    changed = deepcopy(inputs)
    changed["close"][77:] *= np.array([3., .5, 2.])
    changed["open"][77:] *= np.array([2., .7, 4.])
    for day, row in tape.items():
        if day > dates[77]:
            row["weights"] = {"SPY": ".1", "IEF": ".4", "GLD": ".3"}
    monthly[dates[85]] = deepcopy(tape[dates[85]])
    second = Study(changed, monthly, tape, recipe, start=dates[64]).run(
        method="erc", holding="restore", timing=".10", delay=1, until=dates[76])
    assert first == second


def test_fixed21_uses_global_phase_and_monthly_collision_priority():
    study, dates = make()
    result = study.run(timing="fixed21", holding="restore")
    assert [r["date"] for r in result["events"]] == [dates[63], dates[84]]
    assert result["schedule"][dates[85]]["kind"] == "rebuild"


def test_parent_monthly_parity_and_causal_clock_are_enforced():
    inputs, monthly, tape, recipe, dates = fixture()
    monthly[dates[85]]["weights"]["SPY"] = ".2"
    with pytest.raises(ValueError, match="monthly parent target mismatch"):
        Study(inputs, monthly, tape, recipe, start=dates[64]).run()
    monthly[dates[85]] = deepcopy(tape[dates[85]])
    tape[dates[70]]["known_through"] = dates[70]
    with pytest.raises(ValueError, match="noncausal"):
        Study(inputs, monthly, tape, recipe, start=dates[64]).run()
