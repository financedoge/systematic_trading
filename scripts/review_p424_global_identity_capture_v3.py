"""Independent aggregate-only verification of the versioned global-ID capture."""
import ast
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path('D:/projects/systematic_trading')
sys.path.insert(0, str(ROOT/'scripts'))
from audit_p424_stock_sources import digest, read, save, verified_query
from audit_holdings_identity import valid_isin

OUT = ROOT/'research/p424-global-identity-20261122-v3'


def checked(path, expected):
    assert digest(path.read_bytes()) == expected, str(path)


def sealed(folder):
    manifest = read(folder/'artifact-manifest.json')
    for name, expected in manifest.items():
        checked(folder/name, expected)
    return len(manifest)


def function_ast(path, name):
    tree = ast.parse(path.read_text(encoding='utf8'))
    return ast.dump(next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name==name))


def review():
    p = read(OUT/'protocol.json')
    for name, expected in p['input_hashes'].items():
        checked(ROOT/name, expected)
    plan = read(ROOT/p['capture_plan_source'])
    assert p['capture_plan'] == plan['immediate_next_step']
    old = read(ROOT/'research/p424-global-identity-20261122-v2/protocol.json')['capture_plan']
    for key in ['bounds', 'demand_count', 'demand_field', 'demand_path', 'parameters', 'preparation_window', 'kind']:
        assert p['capture_plan'][key] == old[key], key
    assert p['capture_plan']['table'] == 'comp_na_daily_all.sec_idhist'
    assert p['capture_plan']['required_columns'] == ['gvkey','iid','item','itemvalue','efffrom','effthru']
    capture_function_unchanged = function_ast(ROOT/'scripts/capture_p424_global_identity_v3.py', 'capture') == function_ast(ROOT/'scripts/capture_p424_global_identity_v2.py', 'capture')
    assert capture_function_unchanged
    old_captures = {}
    for version in [1, 2]:
        folder = ROOT/f'research/p424-global-identity-20261122-v{version}'
        sealed_count = sealed(folder)
        receipt = read(folder/'capture.json')
        archive = Path(receipt['archive'])
        checked(archive/'manifest.json', receipt['manifest_sha256'])
        manifest = read(archive/'manifest.json')
        for name, expected in manifest['files'].items():
            checked(archive/name, expected)
        identity_rows = 0
        for query in manifest['queries']:
            if query.get('path'):
                data = verified_query(archive, query)
                if query['name'].startswith('global-identity-'):
                    identity_rows += len(data['rows'])
        old_captures[str(version)] = dict(status=manifest['status'], sealed_files=sealed_count,
                                          query_receipts=len(manifest['queries']), identity_rows=identity_rows)
    assert old_captures['1']['status'] == 'incomplete' and old_captures['1']['query_receipts'] == 0
    assert old_captures['2']['status'] == 'captured_pending_qualification' and old_captures['2']['identity_rows'] == 0
    receipt = read(OUT/'capture.json')
    checked(OUT/'protocol.json', receipt['protocol_sha256'])
    checked(ROOT/p['capture_runner'], receipt['runner_sha256'])
    archive = Path(receipt['archive'])
    checked(archive/'manifest.json', receipt['manifest_sha256'])
    manifest = read(archive/'manifest.json')
    assert manifest['protocol_sha256'] == receipt['protocol_sha256']
    assert manifest['status'] == receipt['status'] == 'captured_pending_qualification'
    assert manifest['read_only'] and manifest['tls'] == 'verify-full'
    assert manifest['historical_availability_certified'] is False
    for name, expected in manifest['files'].items():
        checked(archive/name, expected)
    demand_path = ROOT/p['capture_plan']['demand_path']
    checked(demand_path, plan['public_identifier_demand_sha256'])
    keys = read(demand_path)['non_us_isin']
    assert len(keys) == 3559 and keys == sorted(set(keys))
    assert all(valid_isin(key) and not key.startswith('US') for key in keys)
    start, end = p['capture_plan']['preparation_window']
    bounds = p['capture_plan']['bounds']
    assert bounds == dict(identity_queries=36, keys_per_chunk=100, rows_per_chunk=10000,
                          statement_timeout_seconds=90, total_query_receipts_including_connection=37)
    queries = manifest['queries']
    assert len(queries) == 37
    assert [q['name'] for q in queries] == ['connection']+[f'global-identity-{i:04d}' for i in range(0,3559,100)]
    connection = queries[0]
    assert connection['status'] == 'captured' and connection['query'] == p['connection_sql']
    assert connection['parameters'] is None and connection['max_rows'] == 1
    data = verified_query(archive, connection)
    assert data['columns'] == ['read_only','statement_timeout'] and data['rows'] == [['on','90s']]
    counts, item_counts, row_counts, observed, oids = Counter(), Counter(), [], set(), None
    for offset, query in zip(range(0,3559,100), queries[1:], strict=True):
        chunk = keys[offset:offset+100]
        assert query['status'] == 'captured' and query['query'] == p['capture_plan']['sql']
        assert query['parameters'] == [chunk,end,start] and query['max_rows'] == 10000
        data = verified_query(archive, query)
        assert data['columns'] == p['capture_plan']['required_columns']
        assert len(data['postgres_type_oids']) == 6
        if oids is not None:
            assert data['postgres_type_oids'] == oids
        oids = data['postgres_type_oids']
        assert len(data['rows']) <= 10000
        row_counts.append(len(data['rows']))
        for gvkey, iid, item, value, first, last in data['rows']:
            assert value in chunk and isinstance(gvkey,str) and isinstance(iid,str)
            assert isinstance(item,str)
            for endpoint in [first,last]:
                if endpoint is not None:
                    assert date.fromisoformat(endpoint).isoformat() == endpoint
            assert first is None or first <= end
            assert last is None or last >= start
            observed.add(value)
            item_counts[item] += 1
            counts['rows'] += 1
            counts['null_from'] += first is None
            counts['null_thru'] += last is None
            counts['reversed_finite_interval'] += first is not None and last is not None and first > last
    result = dict(status='independent_capture_lineage_and_bounds_verified_no_identity_admission',
                  protocol_sha256=receipt['protocol_sha256'], capture_manifest_sha256=receipt['manifest_sha256'],
                  review_runner_sha256=digest(Path(__file__).read_bytes()), frozen_input_hashes_verified=len(p['input_hashes']),
                  capture_loop_unchanged_from_v2=capture_function_unchanged, prior_captures_preserved=old_captures,
                  explicit_route_migration='comp_global_daily.g_sec_history -> comp_na_daily_all.sec_idhist',
                  raw_date_fields=['efffrom','effthru'], source_release=manifest['source_release'],
                  identity_queries=36, requested_keys=len(keys), returned_keys=len(observed), source_row_counts=dict(counts),
                  item_row_counts=dict(item_counts), min_rows_per_chunk=min(row_counts), max_rows_per_chunk=max(row_counts),
                  source_column_oids=oids, read_only=True, tls='verify-full', historical_availability_certified=False,
                  licensed_rows_exported=0, price_queries=0, publications=0,
                  limits=['Counts and interval shape are source diagnostics, not item-taxonomy or interval-policy qualification.',
                          'Explicitly changed route/raw date fields preserve cohort, preparation window and every bound.',
                          'No licensed identifier mappings or source rows leave the local archive.'])
    target = OUT/'independent-capture-review.json'
    if target.exists():
        assert read(target) == result, 'Independent capture review differs'
    else:
        save(target, result)
    print('Independent v3 capture review passed:',len(keys),'keys,',len(queries)-1,'batches,',counts['rows'],'rows; no licensed rows exported.')


if __name__ == '__main__':
    review()
