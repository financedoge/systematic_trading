"""Offline global-identifier capture limits and immutable-plan guards."""
import gzip
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

SCRIPTS = Path(os.environ.get('P424_TEST_SCRIPTS', Path(__file__).resolve().parents[1]/'scripts'))
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('global_identity_capture_test', SCRIPTS/'capture_p424_global_identity.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
sys.path.remove(str(SCRIPTS))


class Denied(Exception):
    sqlstate = '42501'


@pytest.fixture
def capture_env(tmp_path, monkeypatch):
    out = tmp_path/'study'
    out.mkdir()
    (tmp_path/'scripts').mkdir()
    (tmp_path/'scripts/setup_wrds_access.py').write_text('# synthetic helper\n')
    demand = tmp_path/'demand.json'
    demand.write_text('{}')
    plan = dict(sql='SELECT frozen global identifiers', preparation_window=['2023-08-31', '2026-11-20'],
                bounds=dict(total_query_receipts_including_connection=37, keys_per_chunk=100, rows_per_chunk=10000))
    (out/'protocol.json').write_text(json.dumps(dict(capture_plan=plan)))
    for name, value in [('ROOT', tmp_path), ('OUT', out), ('DEMAND', demand), ('ARCHIVES', tmp_path/'archives')]:
        monkeypatch.setattr(m, name, value)
    env = SimpleNamespace(out=out, keys=[f'SYNTHETIC-{i:04d}' for i in range(201)], calls=[],
                          readonly='on', timeout='90s', overflow=False, deny_first=False,
                          connects=0, closed=False, identities=0)
    monkeypatch.setattr(m, 'verify_inputs', lambda protocol: env.keys)
    monkeypatch.setattr(m, 'write_ca_bundle', lambda path: path.write_text('synthetic CA'))
    monkeypatch.setattr(m, 'default_passfile', lambda: tmp_path/'not-a-credential')

    class Cursor:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def execute(self, query, params):
            env.calls.append((query, params))
            if query == m.CONNECTION:
                columns, rows = ['read_only', 'statement_timeout'], [[env.readonly, env.timeout]]
            elif query == plan['sql']:
                env.identities += 1
                if env.deny_first and env.identities == 1:
                    raise Denied('synthetic denial')
                columns = ['gvkey', 'iid', 'item', 'itemvalue', 'effdate', 'thrudate']
                rows = [['00123', '01', 'unqualified_item', params[0][0], '2024-01-01', None]]
                if env.overflow:
                    rows *= 10001
            else:
                raise AssertionError('Unexpected query')
            self.description = [SimpleNamespace(name=name, type_code=25) for name in columns]
            self.rows = rows
        def fetchmany(self, size):
            return self.rows[:size]

    class Connection:
        autocommit = False
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def execute(self, query):
            assert query == 'SET statement_timeout=90000' and self.autocommit
        def cursor(self):
            assert self.autocommit
            return Cursor()

    def connect(*args, **kwargs):
        env.connects += 1
        assert kwargs['via_proxy']
        return Connection()
    monkeypatch.setattr(m, 'connect', connect)

    class Tunnel:
        def __init__(self, *args):
            pass
        def start(self):
            pass
        def close(self):
            env.closed = True
    monkeypatch.setattr(m, 'WrdsProxyTunnel', Tunnel)

    def result():
        receipt = json.loads((out/'capture.json').read_text())
        archive = Path(receipt['archive'])
        assert receipt['manifest_sha256'] == m.digest((archive/'manifest.json').read_bytes())
        return archive, json.loads((archive/'manifest.json').read_text())
    env.result = result
    return env


@pytest.mark.parametrize(('readonly', 'timeout'), [('off', '90s'), ('on', '30s')])
def test_connection_guard_prevents_global_identity_queries(capture_env, readonly, timeout):
    capture_env.readonly, capture_env.timeout = readonly, timeout
    with pytest.raises(SystemExit):
        m.capture()
    _, manifest = capture_env.result()
    assert manifest['status'] == 'incomplete'
    assert [q['name'] for q in manifest['queries']] == ['connection']
    assert capture_env.identities == 0 and capture_env.closed


def test_overflow_payload_is_retained_then_later_batches_stop(capture_env):
    capture_env.overflow = True
    with pytest.raises(SystemExit):
        m.capture()
    archive, manifest = capture_env.result()
    query = manifest['queries'][-1]
    assert manifest['status'] == 'incomplete' and capture_env.identities == 1
    assert query['status'] == 'row_bound_exceeded' and query['rows'] == 10001
    packed = (archive/query['path']).read_bytes()
    raw = gzip.decompress(packed)
    assert m.digest(packed) == query['sha256'] and m.digest(raw) == query['response_sha256']
    assert len(json.loads(raw)['rows']) == 10001


def test_denied_batch_stays_failed_and_never_becomes_complete_evidence(capture_env):
    capture_env.deny_first = True
    m.capture()
    _, manifest = capture_env.result()
    failed = manifest['queries'][1]
    assert failed['status'] == 'failed' and failed['sqlstate'] == '42501' and 'path' not in failed
    assert manifest['status'] == 'captured_with_gaps'
    assert capture_env.identities == 3 and manifest['queries'][-1]['status'] == 'captured'


def test_full_cohort_uses_exact_chunk_date_order_and_37_receipts(capture_env):
    capture_env.keys = [f'SYNTHETIC-{i:04d}' for i in range(3559)]
    m.capture()
    _, manifest = capture_env.result()
    chunks = manifest['queries'][1:]
    assert len(manifest['queries']) == 37 and len(chunks) == 36
    assert [len(q['parameters'][0]) for q in chunks] == [100]*35+[59]
    assert [key for q in chunks for key in q['parameters'][0]] == capture_env.keys
    assert all(q['parameters'][1:] == ['2026-11-20', '2023-08-31'] and q['max_rows'] == 10000 for q in chunks)
    assert [q['name'] for q in chunks] == [f'global-identity-{i:04d}' for i in range(0, 3559, 100)]
    assert manifest['status'] == 'captured_pending_qualification'


def test_query_cap_stops_before_an_extra_batch(capture_env):
    path = capture_env.out/'protocol.json'
    p = json.loads(path.read_text())
    p['capture_plan']['bounds']['total_query_receipts_including_connection'] = 2
    path.write_text(json.dumps(p))
    with pytest.raises(SystemExit):
        m.capture()
    _, manifest = capture_env.result()
    assert manifest['status'] == 'incomplete' and len(manifest['queries']) == 2 and capture_env.identities == 1


def test_existing_capture_is_not_overwritten(capture_env):
    (capture_env.out/'capture.json').write_text('{}')
    with pytest.raises(FileExistsError):
        m.capture()
    assert capture_env.connects == 0


@pytest.mark.parametrize('changed', ['sql', 'preparation_window', 'bounds'])
def test_changed_declared_global_plan_is_rejected(tmp_path, monkeypatch, changed):
    monkeypatch.setattr(m, 'ROOT', tmp_path)
    monkeypatch.setattr(m, 'PRIOR', tmp_path)
    plan = dict(sql='FROZEN SQL', preparation_window=['2023-08-31', '2026-11-20'], bounds={'keys_per_chunk': 100})
    (tmp_path/'next-capture-plan.json').write_text(json.dumps(dict(immediate_next_step=plan)))
    modified = {**plan, changed: 'different'}
    with pytest.raises(ValueError, match='Changed declared global capture plan'):
        m.verify_inputs(dict(input_hashes={}, capture_plan=modified))


def test_changed_frozen_input_is_rejected_before_any_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(m, 'ROOT', tmp_path)
    path = tmp_path/'input.json'
    path.write_text('original')
    p = dict(input_hashes={path.name: m.digest(path.read_bytes())})
    path.write_text('changed')
    with pytest.raises(ValueError, match='Changed frozen input'):
        m.verify_inputs(p)
