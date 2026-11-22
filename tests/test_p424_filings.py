"""Preserve accession, vintage, identity and source-integrity boundaries."""

import copy
import importlib.util
import io
import sys
import zipfile
import zlib
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("p424_bulk", SCRIPTS / "inspect_p424_bulk_notes.py")
bulk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bulk)
from qualify_p424_filings import feed_line  # noqa: E402
sys.path.remove(str(SCRIPTS))


def sample():
    record = dict(accession="A", cik=123, file_number="811-1", series="S1",
                  as_of="2025-09-30", filed="2026-07-13", filing="NPORT-P/A", registrant_name="Trust")
    tables = {
        "SUBMISSION.tsv": dict(ACCESSION_NUMBER="A", REPORT_DATE="30-SEP-2025", FILING_DATE="13-JUL-2026", SUB_TYPE="NPORT-P/A"),
        "REGISTRANT.tsv": dict(ACCESSION_NUMBER="A", CIK="123", FILE_NUM="811-1", REGISTRANT_NAME="Trust"),
        "FUND_REPORTED_INFO.tsv": dict(ACCESSION_NUMBER="A", SERIES_ID="S1", TOTAL_ASSETS="102.01", TOTAL_LIABILITIES="2.00", NET_ASSETS="100.01"),
    }
    return record, tables


def test_metadata_balance_uses_decimal_without_claiming_holdings_availability():
    record, tables = sample()
    result = bulk.validate_metadata(record, tables)
    assert result["balance_residual"] == "0.00"
    assert result["historical_available_at"] is None
    assert result["status"] == "metadata_validated_not_holdings_admission"
    tables["FUND_REPORTED_INFO.tsv"]["NET_ASSETS"] = "100.04"
    assert not bulk.validate_metadata(record, tables)["balance_within_two_cents"]


@pytest.mark.parametrize("table,key,value", [
    ("REGISTRANT.tsv", "CIK", "124"),
    ("REGISTRANT.tsv", "FILE_NUM", "811-2"),
    ("REGISTRANT.tsv", "REGISTRANT_NAME", "Unreviewed alias"),
    ("FUND_REPORTED_INFO.tsv", "SERIES_ID", "S2"),
    ("SUBMISSION.tsv", "FILING_DATE", "30-SEP-2025"),
    ("SUBMISSION.tsv", "REPORT_DATE", "31-DEC-2025"),
    ("SUBMISSION.tsv", "SUB_TYPE", "NPORT-P"),
    ("FUND_REPORTED_INFO.tsv", "ACCESSION_NUMBER", "B"),
])
def test_metadata_rejects_mixed_identity_or_vintage(table, key, value):
    record, tables = sample()
    tables[table][key] = value
    with pytest.raises(ValueError):
        bulk.validate_metadata(record, tables)


def test_pair_comparison_retains_new_missing_and_changed_fields():
    original = dict(ACCESSION_NUMBER="A", NET_ASSETS="100", OLD="x")
    amended = dict(ACCESSION_NUMBER="B", NET_ASSETS="101", NEW="y")
    assert bulk.compare_metadata(original, amended) == {"NET_ASSETS": ["100", "101"], "OLD": ["x", None], "NEW": [None, "y"]}
    before = copy.deepcopy(original)
    bulk.compare_metadata(original, amended)
    assert original == before


def test_public_feed_rejects_backdating_and_wrong_form():
    record, _ = sample()
    good = b"123|Trust|NPORT-P/A|20260713|edgar/data/123/A.txt"
    assert feed_line(good, record)
    with pytest.raises(ValueError, match="mismatch"):
        feed_line(good.replace(b"20260713", b"20250930"), record)
    with pytest.raises(ValueError, match="mismatch"):
        feed_line(good.replace(b"NPORT-P/A", b"NPORT-P"), record)
    with pytest.raises(ValueError, match="duplicated"):
        feed_line(good + b"\n" + good, record)


def test_zip_checks_member_identity_and_crc():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("EXPLANATORY_NOTE.tsv", b"ACCESSION_NUMBER\tNOTE\nA\tChanged lending\n")
    raw = stream.getvalue()
    entry = bulk.central_directory(raw)["EXPLANATORY_NOTE.tsv"]
    assert b"Changed lending" in bulk.extract_member(raw, "EXPLANATORY_NOTE.tsv", entry)
    with pytest.raises(ValueError, match="Wrong member"):
        bulk.extract_member(raw, "WRONG.tsv", entry)
    broken = bytearray(raw)
    broken[30 + len("EXPLANATORY_NOTE.tsv") + 3] ^= 255
    with pytest.raises((ValueError, zlib.error)):
        bulk.extract_member(bytes(broken), "EXPLANATORY_NOTE.tsv", entry)
    with pytest.raises(ValueError, match="Missing ZIP"):
        bulk.central_directory(raw[:-22])
