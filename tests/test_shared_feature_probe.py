from datetime import date, timedelta
from decimal import Decimal, Inexact, ROUND_DOWN, localcontext
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from shared_feature_probe import FeatureProbe
from systematic_trading.domain.market import PriceBar
from systematic_trading.signals.base import SignalContext


def bar(day=1, close="100"):
    return PriceBar(trade_date=date(2020, 1, day), open=Decimal(close), high=Decimal(close),
                    low=Decimal(close), close=Decimal(close), volume=100)


def context(rows, day=5):
    return SignalContext(as_of=date(2020, 1, day), instruments={}, bars_by_symbol={"A": rows}, trade_dates=[])


def test_reuse_is_per_decision_and_returns_independent_values():
    probe = FeatureProbe("shared")
    calls = []
    def feature(**kwargs):
        calls.append(kwargs)
        return {"feature": 1.0, "nested": {"value": 2.0}}
    wrapped = probe.wrap("technical", feature)
    rows = [bar()]
    with probe.decision("first"):
        first = wrapped(symbol="A", context=context(rows))
        first["feature"] = 999
        first["nested"]["value"] = 999
        # Fresh context container, identical immutable observations.
        assert wrapped(symbol="A", context=context(rows)) == {"feature": 1.0, "nested": {"value": 2.0}}
    assert len(calls) == 1
    assert not probe.entries and not probe.bars and not probe.windows
    with probe.decision("second"):
        wrapped(symbol="A", context=context(rows))
    assert len(calls) == 2


@pytest.mark.parametrize("change", ["history", "order", "as_of", "valuation", "macro", "precision", "rounding"])
def test_key_separates_inputs_and_arithmetic_context(change):
    probe = FeatureProbe("shared")
    rows = [bar(), bar(2)]
    def feature(**kwargs):
        return {"value": 1.0}
    wrapped = probe.wrap("technical", feature)
    with localcontext() as decimal_context, probe.decision("day"):
        wrapped(symbol="A", context=context(rows))
        kwargs = dict(symbol="A", context=context(rows))
        if change == "history":
            kwargs["context"] = context([rows[0], rows[1].model_copy(update={"close": Decimal(101)})])
        elif change == "order":
            kwargs["context"] = context(list(reversed(rows)))
        elif change == "as_of":
            kwargs["context"] = context(rows, day=6)
        elif change in ("valuation", "macro"):
            kwargs[change + "_scores"] = {"A": Decimal("0.2")}
        elif change == "precision":
            decimal_context.prec = 10
        elif change == "rounding":
            decimal_context.rounding = ROUND_DOWN
        wrapped(**kwargs)
    assert probe.rows["technical"]["executions"] == 2


def test_decimal_status_flags_are_replayed_exactly():
    probe = FeatureProbe("shared")
    def feature(**kwargs):
        return {"value": Decimal(1) / Decimal(3)}
    wrapped = probe.wrap("technical", feature)
    rows = [bar()]
    with localcontext() as decimal_context, probe.decision("day"):
        decimal_context.clear_flags()
        wrapped(symbol="A", context=context(rows))
        expected = decimal_context.flags.copy()
        assert expected[Inexact]
        decimal_context.clear_flags()
        wrapped(symbol="A", context=context(rows))
        assert decimal_context.flags == expected
    assert probe.rows["technical"]["hits"] == 1


def test_activity_keeps_raw_adjusted_and_spec_distinct():
    from systematic_trading.research.flow_concentration import FlowConcentrationSpec
    probe = FeatureProbe("shared")
    def activity(adjusted, raw, spec):
        return {"A": {"value": 1.0}}
    wrapped = probe.wrap("activity", activity)
    adjusted, raw = {"A": [bar()]}, {"A": [bar(close="50")]}
    spec = FlowConcentrationSpec()
    with probe.decision("day"):
        wrapped(adjusted, raw, spec)
        wrapped(adjusted, raw, spec)
        wrapped(raw, adjusted, spec)
        wrapped(adjusted, raw, spec.model_copy(update={"threshold": 1.0}))
    assert probe.rows["activity"]["hits"] == 1
    assert probe.rows["activity"]["executions"] == 3


def test_verification_detects_hidden_state_changes():
    probe = FeatureProbe("verify")
    calls = []
    def feature(**kwargs):
        calls.append(1)
        return {"value": len(calls)}
    wrapped = probe.wrap("technical", feature)
    rows = [bar()]
    with pytest.raises(AssertionError, match="Repeated inputs"), probe.decision("day"):
        wrapped(symbol="A", context=context(rows))
        wrapped(symbol="A", context=context(rows))
    assert not probe.entries and not probe.bars and not probe.active


def test_capacity_bypass_and_exception_cleanup():
    probe = FeatureProbe("shared", max_entries=1)
    def feature(**kwargs):
        return {"value": 1.0}
    wrapped = probe.wrap("technical", feature)
    with probe.decision("day"):
        wrapped(symbol="A", context=context([bar()]))
        wrapped(symbol="A", context=context([bar(close="102")]))
        assert len(probe.entries) == 1
    assert probe.rows["technical"]["capacity_bypasses"] == 1
    from systematic_trading.signals import library, decision_tree
    original_library, original_tree = library.compute_signal_features, decision_tree.compute_signal_features
    with pytest.raises(RuntimeError, match="abort"), probe.installed(), probe.decision("next"):
        raise RuntimeError("abort")
    assert library.compute_signal_features is original_library
    assert decision_tree.compute_signal_features is original_tree
    assert not probe.entries and not probe.bars


def test_future_observations_stay_excluded():
    from systematic_trading.signals.library import compute_signal_features
    probe = FeatureProbe("shared")
    wrapped = probe.wrap("technical", compute_signal_features)
    rows = [bar().model_copy(update={"trade_date": date(2019, 1, 1) + timedelta(days=i)}) for i in range(380)]
    prior = context(rows)
    future = bar().model_copy(update={"trade_date": date(2030, 1, 1), "close": Decimal("99999")})
    with localcontext() as decimal_context, probe.decision("day"):
        decimal_context.clear_flags()
        expected = wrapped(symbol="A", context=prior)
        decimal_context.clear_flags()
        assert expected == wrapped(symbol="A", context=context(rows + [future]))
    assert probe.rows["technical"]["hits"] == 1


def test_mutable_lists_are_not_interned_and_bar_bound_is_enforced():
    probe = FeatureProbe("shared", max_bars=2)
    rows = [bar()]
    with probe.decision("day"):
        before = probe.window(rows)
        rows[0] = bar(close="101")
        assert probe.window(rows) != before
        with pytest.raises(ValueError, match="retained-bar bound"):
            probe.window([bar(close="102")])
    assert not probe.windows and not probe.bars


def test_failed_calls_never_populate_reuse_entries():
    probe = FeatureProbe("shared")
    def feature(**kwargs):
        raise ValueError("missing observations")
    wrapped = probe.wrap("technical", feature)
    with probe.decision("day"):
        with pytest.raises(ValueError, match="missing observations"):
            wrapped(symbol="A", context=context([bar()]))
        assert not probe.entries
    assert not probe.stack and not probe.bars
