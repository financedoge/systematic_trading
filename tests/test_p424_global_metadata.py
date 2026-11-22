"""Metadata review must reject market-row SQL and preserve prior assessments."""
import gzip
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import audit_p424_global_metadata as m
sys.path.remove(str(SCRIPTS))


def test_observed_identifier_quoting_stays_constant_only():
    assert m.constant_probe('s"x', "t") == 'SELECT 1 AS row_present FROM "s""x"."t" LIMIT 1'


@pytest.mark.parametrize("change", [{"query": 'SELECT * FROM "s"."t" LIMIT 1'}, {"max_rows": 2}, {"parameters": ["unexpected"]}])
def test_query_recipe_and_bounds_are_exact(change, tmp_path):
    sql = m.constant_probe("s", "t")
    query = dict(name="probe", query=sql, parameters=None, max_rows=1, status="failed", error_type="Denied", ended_at="TIME")
    with pytest.raises(ValueError, match="recipe or bound"):
        m.validate_query({**query, **change}, (sql, None, 1, ["row_present"]), tmp_path)


def test_probe_cannot_export_nonconstant_rows(tmp_path):
    sql = m.constant_probe("s", "t")
    raw = json.dumps(dict(columns=["row_present"], postgres_type_oids=[23], rows=[[42]])).encode()
    blob = gzip.compress(raw)
    (tmp_path / "probe.json.gz").write_bytes(blob)
    query = dict(name="probe", query=sql, parameters=None, max_rows=1, status="captured", rows=1,
                 path="probe.json.gz", sha256=m.digest(blob), response_sha256=m.digest(raw))
    with pytest.raises(ValueError, match="Nonconstant"):
        m.validate_query(query, (sql, None, 1, ["row_present"]), tmp_path)


def test_replay_preserves_existing_results_and_sealed_missing_fails(tmp_path):
    path = tmp_path / "assessment.json"
    m.retain_result(path, {"version": 1}, False)
    original = path.read_bytes()
    m.retain_result(path, {"version": 1}, True)
    with pytest.raises(ValueError, match="Existing assessment differs"):
        m.retain_result(path, {"version": 2}, False)
    assert path.read_bytes() == original
    with pytest.raises(ValueError, match="Sealed assessment missing"):
        m.retain_result(tmp_path / "missing.json", {}, True)
