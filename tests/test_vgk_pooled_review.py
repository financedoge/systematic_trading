"""Scope/accounting regressions for the non-publishing pooled-series review."""

import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest

runner = Path(__file__).with_name("review_vgk_pooled_sources.py")
if not runner.exists():
    runner = Path(__file__).resolve().parents[1] / "scripts/review_vgk_pooled_sources.py"
spec = importlib.util.spec_from_file_location("pooled_review", runner)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


def registry():
    return [{"Class ID": name, "CIK Number": "123", "Reporting File Number": "811-1", "Series ID": "S1"}
            for name in ("ETF", "SIBLING", "UNREPORTED")]


def check(classes, rows=None):
    return review.class_scope_checks(classes, "ETF", rows or registry(), cik=123, file_number="811-1", series="S1")


def test_class_membership_is_order_independent_without_demanding_absent_registry_classes():
    assert all(check(["SIBLING", "ETF"]).values())
    assert all(check(["ETF", "SIBLING"]).values())


@pytest.mark.parametrize("reported,failed", [
    (["SIBLING"], "target_class_exactly_once"),
    (["ETF", "ETF"], "classes_unique"),
    (["ETF", "UNKNOWN"], "all_classes_in_same_registry_series"),
])
def test_missing_duplicate_and_unknown_classes_fail(reported, failed):
    assert not check(reported)[failed]


def test_foreign_series_and_conflicting_class_mapping_fail():
    foreign = {"Class ID": "FOREIGN", "CIK Number": "123", "Reporting File Number": "811-1", "Series ID": "S2"}
    assert not check(["ETF", "FOREIGN"], registry() + [foreign])["all_classes_in_same_registry_series"]
    conflict = {**foreign, "Class ID": "ETF"}
    assert not check(["ETF"], registry() + [conflict])["all_classes_in_same_registry_series"]


def metrics():
    return {k: Decimal(v) for k, v in dict(totAssets="102", totLiabs="2", netAssets="100", cshNotRptdInCorD="1").items()}


def test_accounting_keeps_unnormalized_weights_and_negative_residual_net_assets():
    result = review.pooled_accounting(metrics(), Decimal("101"), Decimal("101"))
    assert all(result["checks"].values())
    assert result["other_net_assets_usd"] == "-2"
    assert result["cash_outside_positions_usd"] == "1"


def test_accounting_failures_are_not_hidden_by_tolerances_or_renormalization():
    broken = {**metrics(), "totAssets": Decimal("102.03")}
    assert not review.pooled_accounting(broken, Decimal("100"), Decimal("100"))["checks"]["balance_within_two_cents"]
    assert not review.pooled_accounting(metrics(), Decimal("100"), Decimal("99"))["checks"]["weights_within_point_zero_two_pp"]


@pytest.mark.parametrize("nav", ["0", "-1", "NaN"])
def test_nonpositive_or_nonfinite_pooled_nav_fails(nav):
    with pytest.raises(ValueError):
        review.pooled_accounting({**metrics(), "netAssets": Decimal(nav)}, Decimal("100"), Decimal("100"))
