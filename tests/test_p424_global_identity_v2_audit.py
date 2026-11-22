"""Global history diagnostics must retain uncertainty and export no issue maps."""
import copy
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import audit_p424_global_identity_v2 as m
sys.path.remove(str(SCRIPTS))


def row(**changes):
    return dict(gvkey="0001234", iid="01", item="isin", itemvalue="GB0002634946",
                efffrom="2024-01-01", effthru="2026-01-01") | changes


def sample():
    plan = dict(sql="EXACT SQL", preparation_window=["2023-08-31", "2026-11-20"], bounds=dict(rows_per_chunk=10000))
    query = dict(query=plan["sql"], parameters=[["GB0002634946"], "2026-11-20", "2023-08-31"], max_rows=10000, rows=1)
    data = dict(columns=m.COLUMNS, postgres_type_oids=m.OIDS, rows=[list(row().values())])
    return plan, query, data


def validate(query, data, plan):
    return m.validate_query(query, data, ["GB0002634946"], plan)


def test_exact_schema_query_partition_bound_and_leading_zeros():
    plan, query, data = sample()
    result = validate(query, data, plan)[0]
    assert result["gvkey"] == "0001234" and result["iid"] == "01"
    for override in [{"parameters": [["OTHER"], "2026-11-20", "2023-08-31"]}, {"query": "OTHER"}, {"max_rows": 9999}, {"rows": 2}]:
        with pytest.raises(ValueError):
            validate({**query, **override}, data, plan)
    for field, value in [("columns", list(reversed(m.COLUMNS))), ("postgres_type_oids", [25] * 6)]:
        with pytest.raises(ValueError, match="schema/OIDs"):
            validate(query, {**data, field: value}, plan)


@pytest.mark.parametrize("index,value", [(0, 1234), (1, ""), (3, "NOT_REQUESTED"), (4, "2025-02-30"), (4, "2027-01-01"), (5, "2022-01-01")])
def test_membership_types_invalid_dates_and_query_predicates_fail(index, value):
    plan, query, data = sample()
    data = copy.deepcopy(data)
    data["rows"][0][index] = value
    with pytest.raises(ValueError):
        validate(query, data, plan)


def test_reversed_dates_are_retained_but_never_candidate_mappings():
    plan, query, data = sample()
    data["rows"][0][4:6] = ["2025-02-01", "2025-01-01"]
    source = validate(query, data, plan)
    assert m.classify_item(source + [row()], "2024-09-30", "2024-12-02") == "reversed_interval_evidence_excluded_at_report"


def test_potentially_overlapping_null_blocks_otherwise_finite_candidate():
    normal = row()
    assert m.classify_item([normal, row(efffrom=None)], "2024-09-30", "2024-12-02") == "null_boundary_unresolved_at_report"
    assert m.classify_item([normal, row(effthru=None, efffrom="2024-11-01")], "2024-09-30", "2024-12-02") == "null_boundary_unresolved_at_decision"
    assert m.classify_item([normal, row(efffrom=None, effthru="2023-12-31")], "2024-09-30", "2024-12-02") == "same_finite_issue_candidate_at_report_and_decision"


def test_exact_duplicates_same_issue_overlaps_and_multiple_issues_are_distinct():
    normal = row()
    assert m.classify_item([normal, dict(normal)], "2024-09-30", "2024-12-02") == "same_finite_issue_candidate_at_report_and_decision"
    assert m.classify_item([normal, row(efffrom="2024-02-01")], "2024-09-30", "2024-12-02") == "overlapping_interval_ambiguity_at_report"
    assert m.classify_item([normal, row(iid="02")], "2024-09-30", "2024-12-02") == "multiple_issues_at_report"


def test_report_decision_gaps_and_changed_issue_remain_separate():
    assert m.classify_item([], "2024-09-30", "2024-12-02") == "no_history_for_item"
    assert m.classify_item([row(efffrom="2024-10-01")], "2024-09-30", "2024-12-02") == "finite_interval_date_gap_at_report"
    first = row(effthru="2024-10-31")
    assert m.classify_item([first], "2024-09-30", "2024-12-02") == "finite_interval_date_gap_at_decision"
    assert m.classify_item([first, row(iid="02", efffrom="2024-11-01")], "2024-09-30", "2024-12-02") == "changed_issue_at_decision"


def test_foreign_selection_preserves_conflicts_and_cross_market_uncertainty():
    assert m.foreign_key("57142B203", ["US57142B1044"]) == (None, "conflicting_cusip_and_isin")
    assert m.foreign_key(None, []) == (None, "missing_identifier")
    assert m.foreign_key("037833100", ["US0378331005"]) == (None, "no_foreign_identifier")
    assert m.foreign_key(None, ["GB0002634946"]) == ("GB0002634946", "foreign_identifier_present")
    assert m.foreign_key("037833100", ["GB0002634946"]) == ("GB0002634946", "foreign_identifier_present")
    assert m.foreign_key(None, ["GB0002634947"])[1] == "invalid_isin"


def test_existing_and_sealed_outputs_cannot_be_replaced(tmp_path):
    path = tmp_path / "assessment.json"
    m.retain_result(path, {"admitted": 0}, False)
    m.retain_result(path, {"admitted": 0}, True)
    with pytest.raises(ValueError, match="Existing assessment differs"):
        m.retain_result(path, {"admitted": 1}, False)
    with pytest.raises(ValueError, match="Sealed assessment missing"):
        m.retain_result(tmp_path / "missing.json", {}, True)


@pytest.mark.parametrize("status", ["incomplete", "failed", "in_progress"])
def test_incomplete_attempt_cannot_produce_an_assessment(status):
    with pytest.raises(ValueError, match="Incomplete"):
        m.validate_capture_state({"status": status}, {"status": status, "protocol_sha256": "PIN"}, "PIN")


def test_each_required_query_needs_successful_retained_evidence():
    receipt = {"status": "captured", "path": "source.json.gz", "response_sha256": "PIN"}
    m.require_successful_query(receipt)
    for override in [{"status": "failed"}, {"path": None}, {"response_sha256": None}]:
        with pytest.raises(ValueError, match="Required query"):
            m.require_successful_query({**receipt, **override})


def test_empty_capture_partition_is_valid_source_evidence_not_an_identity():
    plan, query, data = sample()
    query["rows"], data["rows"] = 0, []
    assert validate(query, data, plan) == []
    assert m.classify_item([], "2024-09-30", "2024-12-02") == "no_history_for_item"


def test_explicit_far_future_endpoint_remains_distinct_from_null():
    row = dict(gvkey="001234", iid="01W", item="ISIN", itemvalue="GB0005405286", efffrom="2020-01-01", effthru="2900-01-01")
    assert m.iso_day(row["effthru"]) == "2900-01-01"
    assert m.classify_item([row], "2026-03-31", "2026-06-01") == "same_finite_issue_candidate_at_report_and_decision"
    assert m.classify_item([{**row, "effthru": None}], "2026-03-31", "2026-06-01") == "null_boundary_unresolved_at_report"
