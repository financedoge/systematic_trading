"""Refreshed identity capture must not mix partitions, dates or licensed output."""

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("identity_capture", SCRIPTS / "audit_p424_identity_capture.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
sys.path.remove(str(SCRIPTS))


def sample():
    columns = ["cusip9", "permno", "secinfostartdt", "secinfoenddt"] + [f"field_{i}" for i in range(32)]
    row = ["037833100", 1, "2024-01-01", "2025-12-31"] + [None] * 32
    query = dict(query="FROZEN SQL", parameters=[["037833100"], "2026-11-20", "2023-08-31"], rows=1)
    return query, dict(columns=columns, rows=[row])


def validate(query, data):
    return m.validate_identity_query(query, data, ["037833100"], ["2023-08-31", "2026-11-20"], "FROZEN SQL")


def test_membership_and_exact_query_are_checked_before_identity_use():
    query, data = sample()
    assert validate(query, data)[0]["permno"] == 1
    other = copy.deepcopy(data)
    other["rows"][0][0] = "594918104"
    with pytest.raises(ValueError, match="outside requested"):
        validate(query, other)
    with pytest.raises(ValueError, match="recipe/partition"):
        validate({**query, "query": "OTHER SQL"}, data)
    with pytest.raises(ValueError, match="recipe/partition"):
        validate({**query, "parameters": [["594918104"], "2026-11-20", "2023-08-31"]}, data)


@pytest.mark.parametrize("start,end", [(None, "2025-12-31"), ("2025-02-30", "2025-12-31"),
                                      ("2025-12-31", "2025-01-01"), ("2027-01-01", "2027-02-01"),
                                      ("2022-01-01", "2023-01-01")])
def test_missing_invalid_reversed_and_outside_intervals_fail(start, end):
    query, data = sample()
    data["rows"][0][2:4] = [start, end]
    with pytest.raises(ValueError):
        validate(query, data)


def test_row_schema_counts_and_bounds_remain_strict():
    query, data = sample()
    with pytest.raises(ValueError, match="bound/count"):
        validate({**query, "rows": 2}, data)
    with pytest.raises(ValueError, match="bound/count"):
        m.validate_identity_query(query, data, ["037833100"], ["2023-08-31", "2026-11-20"], "FROZEN SQL", max_rows=0)
    data["columns"][5] = "permno"
    with pytest.raises(ValueError, match="schema"):
        validate(query, data)


def test_duplicates_are_deduplicated_but_competing_intervals_stay_ambiguous():
    row = dict(cusip9="037833100", permno=1, secinfostartdt="2024-01-01", secinfoenddt="2026-01-01")
    rows = {"037833100": [row, dict(row)]}
    assert m.match_report_and_decision(rows, "037833100", "2024-09-30", "2024-12-02") == "report_and_decision_identity_match"
    rows["037833100"].append({**row, "permno": 2})
    assert m.match_report_and_decision(rows, "037833100", "2024-09-30", "2024-12-02") == "ambiguous_dated_identity_at_report"


def test_decision_missing_ambiguity_and_changed_permno_are_separate():
    first = dict(permno=1, secinfostartdt="2024-01-01", secinfoenddt="2024-10-31")
    later = dict(permno=2, secinfostartdt="2024-11-01", secinfoenddt="2025-12-31")
    assert m.match_report_and_decision({"X": [first]}, "X", "2024-09-30", "2024-12-02") == "missing_dated_identity_at_decision"
    assert m.match_report_and_decision({"X": [first, later]}, "X", "2024-09-30", "2024-12-02") == "changed_permno_at_decision"
    assert m.match_report_and_decision({"X": [first, later, {**later, "permno": 3}]}, "X", "2024-09-30", "2024-12-02") == "ambiguous_dated_identity_at_decision"


def test_public_conflict_stays_excluded_even_if_both_cusips_map_to_one_permno():
    row = dict(permno=1, secinfostartdt="2024-01-01", secinfoenddt="2027-01-01")
    histories = {key: [row] for key in ["57142B203", "57142B104"]}
    assert m.identify_holding(histories, "57142B203", ["US57142B1044"], "2026-06-30", "2026-08-27") == (None, "conflicting_cusip_and_isin")


def test_metadata_output_does_not_export_unknown_or_licensed_rows():
    payload = dict(columns=["permno", "cusip9"], rows=[[12345, "LICENSED_CANARY"]], _decoded_sha256="HASH")
    result = m.metadata_summary({"name": "metadata-tables"}, payload)
    assert "catalog_metadata" not in result and "LICENSED_CANARY" not in json.dumps(result)
    meta = dict(columns=["schema", "table_name", "column_name"], rows=[["schema_a", "table_a", "field_a"]], _decoded_sha256="HASH")
    assert m.metadata_summary({"name": "metadata-columns-00"}, meta)["catalog_metadata"][0]["column_name"] == "field_a"


@pytest.mark.parametrize("status", ["incomplete", "in_progress", "failed"])
def test_incomplete_archive_cannot_produce_a_full_assessment(status):
    with pytest.raises(ValueError, match="Incomplete"):
        m.validate_capture_state({"status": status}, {"status": status, "protocol_sha256": "PIN"}, "PIN")


def test_metadata_gaps_require_matching_capture_status_and_protocol():
    manifest = {"status": "captured_with_gaps", "protocol_sha256": "PIN"}
    m.validate_capture_state({"status": "captured_with_gaps"}, manifest, "PIN")
    with pytest.raises(ValueError):
        m.validate_capture_state({"status": "captured_pending_qualification"}, manifest, "PIN")
    with pytest.raises(ValueError):
        m.validate_capture_state({"status": "captured_with_gaps"}, manifest, "OTHER")


def test_required_connection_or_identity_query_must_have_successful_evidence():
    receipt = {"status": "captured", "path": "query.json.gz", "response_sha256": "PIN"}
    m.require_captured_query(receipt)
    for override in ({"status": "failed"}, {"path": None}, {"response_sha256": None}):
        with pytest.raises(ValueError, match="Required query"):
            m.require_captured_query({**receipt, **override})


def test_metadata_recipe_uses_only_selected_table_and_constant_read():
    manifest = {"selected_tables": [["schema_a", "table_a"]]}
    receipt = {"name": "metadata-read-00", "query": 'SELECT 1 AS row_present FROM "schema_a"."table_a" LIMIT 1',
               "parameters": None, "max_rows": 1}
    assert m.validate_metadata_query(receipt, {}, manifest) == 1
    with pytest.raises(ValueError, match="recipe/bound"):
        m.validate_metadata_query({**receipt, "query": 'SELECT * FROM "schema_a"."table_a" LIMIT 1'}, {}, manifest)
