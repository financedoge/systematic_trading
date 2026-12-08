from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal, Inexact, ROUND_DOWN, localcontext

import pytest

from systematic_trading.domain.market import PriceBar
from systematic_trading.signals.base import SignalContext
from systematic_trading.signals.library import compute_signal_features
from systematic_trading.signals.workspace import FeatureWorkspace

DAY = date(2024, 1, 2)


def bar(index=0):
    value = Decimal(100) + Decimal(index % 23) / 10
    return PriceBar(trade_date=DAY - timedelta(days=500 - index), open=value, high=value + 1,
                    low=value - 1, close=value, volume=10000 + 17 * index)


def context(rows, workspace=None, as_of=DAY):
    return SignalContext(as_of=as_of, instruments={}, trade_dates=[], bars_by_symbol={"A": rows},
                         feature_workspace=workspace)


def workspace(**kwargs):
    return FeatureWorkspace(as_of=DAY, input_identity="verified-fixture-generation", **kwargs)


def call(scope, rows, function, parameters=(), as_of=DAY):
    return scope.get(provider=function, as_of=as_of, windows=(rows,), parameters=parameters, calculate=function)


def test_full_features_and_decimal_flags_match_with_safe_result_copies():
    rows = [bar(i) for i in range(500)]
    with localcontext() as decimal_context, workspace() as scope:
        decimal_context.clear_flags()
        expected = compute_signal_features(symbol="A", context=context(rows))
        flags = decimal_context.flags.copy()
        for _ in range(2):
            decimal_context.clear_flags()
            actual = compute_signal_features(symbol="A", context=context(rows, scope))
            assert {k: v.hex() if isinstance(v, float) else v for k, v in actual.items()} == {
                k: v.hex() if isinstance(v, float) else v for k, v in expected.items()}
            assert decimal_context.flags == flags
            actual["mom_20"] = 999
        assert scope.hits == 1
    assert scope.stats()["closed"]
    assert all(scope.stats()[key] == 0 for key in ("retained_results", "retained_bar_references",
                                                 "retained_windows", "retained_sequences"))


@pytest.mark.parametrize("change", ["history", "order", "score", "macro", "precision", "rounding", "traps"])
def test_keys_separate_feature_dependencies(change):
    rows = [bar(i) for i in range(500)]
    with localcontext() as decimal_context, workspace() as scope:
        # Keep both calls' initial flags equal so only the selected dependency differs.
        decimal_context.clear_flags()
        compute_signal_features(symbol="A", context=context(rows, scope))
        decimal_context.clear_flags()
        kwargs = dict(symbol="A", context=context(rows, scope))
        if change == "history":
            kwargs["context"] = context(rows[:-1] + [rows[-1].model_copy(update={"close": Decimal(200)})], scope)
        elif change == "order":
            kwargs["context"] = context(list(reversed(rows)), scope)
        elif change == "score":
            kwargs["valuation_scores"] = {"A": Decimal("0.5")}
        elif change == "macro":
            kwargs["macro_scores"] = {"A": Decimal("0.5")}
        elif change == "precision":
            decimal_context.prec = 12
        elif change == "rounding":
            decimal_context.rounding = ROUND_DOWN
        else:
            decimal_context.traps[Inexact] = True
        if change == "traps":
            with pytest.raises(Inexact):
                compute_signal_features(**kwargs)
        else:
            compute_signal_features(**kwargs)
        assert scope.hits == 0


def test_input_generations_dates_threads_and_closed_scopes_are_isolated():
    rows = (bar(),)
    def value():
        return {"value": 1}
    first, second = workspace(), FeatureWorkspace(as_of=DAY, input_identity="another-generation")
    for scope in (first, second):
        with scope:
            assert call(scope, rows, value) == {"value": 1}
            with pytest.raises(ValueError, match="decision date"):
                call(scope, rows, value, as_of=DAY + timedelta(days=1))
            with pytest.raises(ValueError, match="decision date"):
                context(rows, scope, DAY + timedelta(days=1))
            with ThreadPoolExecutor(max_workers=1) as pool:
                with pytest.raises(RuntimeError, match="owning thread"):
                    pool.submit(call, scope, rows, value).result()
        assert scope.misses == 1 and scope.hits == 0
        with pytest.raises(RuntimeError):
            call(scope, rows, value)
        with pytest.raises(RuntimeError):
            with scope:
                pass


def test_failures_do_not_cache_and_exception_exit_clears_references():
    rows = (bar(),)
    def broken():
        raise ValueError("missing input")
    scope = workspace()
    with pytest.raises(ValueError, match="missing input"), scope:
        call(scope, rows, broken)
    assert scope.stats()["retained_results"] == scope.stats()["retained_bar_references"] == 0


@pytest.mark.parametrize("limits", [{"max_results": 0}, {"max_bars": 0}, {"max_window_items": 0},
                                    {"max_result_bytes": 0}])
def test_budgets_fall_back_without_changing_outputs(limits):
    def value():
        return {"nested": {"value": 3.0}}
    with workspace(**limits) as scope:
        for _ in range(2):
            assert call(scope, [bar()], value) == value()
        assert scope.bypasses == 2 and scope.hits == 0


def test_mutable_windows_changed_values_and_parameters_do_not_alias():
    def value():
        return {"nested": {"value": 3.0}}
    rows = [bar()]
    with workspace() as scope:
        first = call(scope, rows, value)
        first["nested"]["value"] = 100
        assert call(scope, rows, value) == value()
        rows[0] = bar(1)
        call(scope, rows, value)
        call(scope, rows, value, parameters=(True,))
        call(scope, rows, value, parameters=(1,))
        assert scope.hits == 1 and scope.misses == 4


def test_unsupported_bar_types_and_oversized_windows_use_original_function():
    from types import SimpleNamespace
    def value():
        return 1
    with workspace() as scope:
        assert call(scope, [SimpleNamespace(close=1)], value) == 1
        assert call(scope, [bar()] * 2049, value) == 1
        assert scope.bypasses == 2


def test_future_bars_are_excluded_before_reuse():
    rows = [bar(i) for i in range(500)]
    future = bar().model_copy(update={"trade_date": DAY + timedelta(days=10), "close": Decimal(999)})
    with localcontext() as decimal_context, workspace() as scope:
        decimal_context.clear_flags()
        expected = compute_signal_features(symbol="A", context=context(rows, scope))
        decimal_context.clear_flags()
        assert compute_signal_features(symbol="A", context=context(rows + [future], scope)) == expected
        assert scope.hits == 1


def test_raw_adjusted_activity_and_spec_do_not_alias():
    from systematic_trading.research.candidate_pool import audited_activity_features
    from systematic_trading.research.flow_concentration import FlowConcentrationSpec
    rows = [bar(i) for i in range(500)]
    adjusted = {"A": rows, "B": [r.model_copy(update={"close": r.close + 3}) for r in rows]}
    raw = {s: [r.model_copy(update={"close": r.close / 2}) for r in values] for s, values in adjusted.items()}
    spec = FlowConcentrationSpec(difference_lag=20)
    expected = audited_activity_features(adjusted, raw, spec)
    with localcontext() as decimal_context, workspace() as scope:
        for _ in range(2):
            decimal_context.clear_flags()
            assert audited_activity_features(adjusted, raw, spec, feature_workspace=scope) == expected
        assert scope.hits == 1
        audited_activity_features(raw, adjusted, spec, feature_workspace=scope)
        audited_activity_features(adjusted, raw, spec.model_copy(update={"threshold": 1.0}), feature_workspace=scope)
        assert scope.misses == 3
        with pytest.raises(ValueError, match="calendars differ"):
            audited_activity_features(adjusted, dict(raw, A=raw["A"][:-1]), spec, feature_workspace=scope)


def test_falsey_nonempty_score_mapping_is_not_confused_with_default():
    class Falsey(dict):
        def __bool__(self):
            return False
    with workspace() as scope:
        ctx = context([bar()], scope)
        assert compute_signal_features(symbol="A", context=ctx)["valuation_score"] == 0
        assert compute_signal_features(symbol="A", context=ctx, valuation_scores=Falsey(A="0.5"))["valuation_score"] == 0.5


def test_workspace_source_is_in_calculation_identity_and_switch_is_strict():
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    from systematic_trading.research.usd_monitored import feature_reuse_enabled
    assert any(name.replace("\\", "/") == "signals/workspace.py" for name in calculation_code_hashes())
    assert feature_reuse_enabled({}) is True
    assert feature_reuse_enabled({"feature_reuse_enabled": False}) is False
    for invalid in ("false", None, 0):
        with pytest.raises(ValueError, match="boolean"):
            feature_reuse_enabled({"feature_reuse_enabled": invalid})
