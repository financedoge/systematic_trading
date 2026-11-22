"""Dated identity and source integrity boundaries for the stock prerequisite audit."""
import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('stock_sources', SCRIPTS/'audit_p424_stock_sources.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
sys.path.remove(str(SCRIPTS))


def test_identifier_checks_require_consistent_valid_fields():
    assert m.stock_key('037833100', ['US0378331005']) == ('037833100', None)
    assert m.stock_key(None, ['US0378331005']) == ('037833100', None)
    assert m.stock_key('594918104', ['US0378331005'])[1] == 'conflicting_cusip_and_isin'
    assert m.stock_key('037833101', [])[1] == 'invalid_cusip'
    assert m.stock_key(None, ['US0378331006'])[1] == 'invalid_isin'
    assert m.stock_key(None, ['GB0005405286'])[1] == 'foreign_isin_requires_bridge'
    assert m.stock_key('000000000', [])[1] == 'missing_identifier'


def test_dated_identity_does_not_extend_a_record_past_its_effective_window():
    row = dict(permno=1, secinfostartdt='2024-01-01', secinfoenddt='2025-01-01')
    records = {'X':[row, dict(row)]}
    assert m.dated_identity(records, 'X', '2024-12-31')[0]['permno'] == 1
    assert m.dated_identity(records, 'X', '2025-02-01')[1] == 'missing_dated_identity'
    records['X'].append({**row, 'permno':2})
    assert m.dated_identity(records, 'X', '2024-12-31')[1] == 'ambiguous_dated_identity'


@pytest.mark.parametrize('legacy', [False, True])
def test_source_checks_support_legacy_receipts_without_inventing_old_decoded_hashes(tmp_path, legacy):
    raw = json.dumps(dict(columns=['permno'], rows=[[1]])).encode()
    packed = gzip.compress(raw)
    (tmp_path/'q.gz').write_bytes(packed)
    q = dict(name='q', path='q.gz', sha256=m.digest(packed), rows=1)
    if not legacy:
        q['response_sha256'] = m.digest(raw)
    result = m.verified_query(tmp_path, q)
    assert result['_decoded_sha256'] == m.digest(raw)
    assert ('response_sha256' in q) == (not legacy)
    (tmp_path/'q.gz').write_bytes(gzip.compress(raw+b' '))
    with pytest.raises(ValueError, match='Changed WRDS'):
        m.verified_query(tmp_path, q)


def test_source_row_count_and_shape_remain_strict(tmp_path):
    raw = json.dumps(dict(columns=['permno'], rows=[[1,2]])).encode()
    packed = gzip.compress(raw)
    (tmp_path/'q.gz').write_bytes(packed)
    q = dict(name='q', path='q.gz', sha256=m.digest(packed), rows=1)
    with pytest.raises(ValueError, match='Ragged'):
        m.verified_query(tmp_path, q)
    q['rows'] = 2
    with pytest.raises(ValueError, match='row-count'):
        m.verified_query(tmp_path, q)
