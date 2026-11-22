"""Guard source inventory against silent identity and integrity failures."""

import importlib.util
import gzip
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("p424_inventory", SCRIPTS / "inventory_p424_readiness.py")
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)
sys.path.remove(str(SCRIPTS))


def inputs():
    tables = {
        "SUBMISSION.tsv": b"ACCESSION_NUMBER\tREPORT_DATE\tFILING_DATE\tSUB_TYPE\nA\t31-DEC-2024\t27-FEB-2025\tNPORT-P\n",
        "REGISTRANT.tsv": b"ACCESSION_NUMBER\tCIK\tFILE_NUM\tREGISTRANT_NAME\nA\t123\t811-1\tExample Trust\n",
        "FUND_REPORTED_INFO.tsv": b"ACCESSION_NUMBER\tSERIES_ID\nA\t\n",
    }
    funds = {"EXAMPLE": dict(cik=123, series=None, file="811-1", name="Example Trust")}
    return tables, funds


def test_filing_date_is_never_promoted_to_historical_availability():
    tables, funds = inputs()
    row, = inventory.scan_tables(tables, funds)
    assert row["filed"] == "2025-02-27"
    assert row["historical_available_at"] is None
    assert row["status"] == "metadata_candidate_not_admitted"


@pytest.mark.parametrize("field,value", [("file", "811-2"), ("name", "Other Trust")])
def test_identity_mismatch_is_explicitly_withheld(field, value):
    tables, funds = inputs()
    funds["EXAMPLE"][field] = value
    row, = inventory.scan_tables(tables, funds)
    assert row["status"] == "identity_review_required"
    assert row["identity_issues"]
    assert row["historical_available_at"] is None


def test_duplicate_accession_cannot_silently_overwrite():
    tables, funds = inputs()
    tables["FUND_REPORTED_INFO.tsv"] += b"A\tS999\n"
    with pytest.raises(ValueError, match="Duplicate accession"):
        inventory.scan_tables(tables, funds)


def test_incomplete_prefix_is_not_coverage():
    tables, funds = inputs()
    del tables["SUBMISSION.tsv"]
    with pytest.raises(ValueError, match="Incomplete"):
        inventory.scan_tables(tables, funds)


def test_amendments_remain_distinct_records():
    tables, funds = inputs()
    tables["SUBMISSION.tsv"] += b"B\t31-DEC-2024\t28-FEB-2025\tNPORT-P/A\n"
    tables["REGISTRANT.tsv"] += b"B\t123\t811-1\tExample Trust\n"
    tables["FUND_REPORTED_INFO.tsv"] += b"B\t\n"
    rows = inventory.scan_tables(tables, funds)
    assert [r["filing"] for r in rows] == ["NPORT-P", "NPORT-P/A"]


def test_changed_source_fails_hash_check(tmp_path):
    path = tmp_path / "source"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Hash mismatch"):
        inventory.checked(path, inventory.sha(b"original"))


@pytest.mark.parametrize("count_key", ["row_count", "rows"])
def test_wrds_archive_checks_rows_without_exporting_them(tmp_path, count_key):
    raw = json.dumps(dict(columns=["licensed_value"], rows=[["private-source-row"]])).encode()
    compressed = gzip.compress(raw)
    (tmp_path / "response.gz").write_bytes(compressed)
    query = dict(name="sample", path="response.gz", sha256=inventory.sha(compressed),
                 response_sha256=inventory.sha(raw), **{count_key: 1})
    manifest = dict(status="captured_pending_qualification", files={}, queries=[query])
    manifest_raw = json.dumps(manifest).encode()
    (tmp_path / "manifest.json").write_bytes(manifest_raw)
    result = inventory.verify_archive(dict(archive=str(tmp_path), manifest_sha256=inventory.sha(manifest_raw)))
    assert result["queries"][0]["rows"] == 1
    assert "private-source-row" not in json.dumps(result)
    query[count_key] = 2
    manifest_raw = json.dumps(manifest).encode()
    (tmp_path / "manifest.json").write_bytes(manifest_raw)
    with pytest.raises(ValueError, match="row-count mismatch"):
        inventory.verify_archive(dict(archive=str(tmp_path), manifest_sha256=inventory.sha(manifest_raw)))
