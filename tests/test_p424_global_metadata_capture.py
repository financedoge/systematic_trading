"""Offline limits, access checks and parent-catalog guards for metadata capture."""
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
spec = importlib.util.spec_from_file_location('metadata_capture_test', SCRIPTS/'inspect_p424_global_metadata.py')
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
    for name in ['setup_wrds_access.py', 'capture_p424_identity.py']:
        (tmp_path/'scripts'/name).write_text('# synthetic helper\n')
    p = dict(input_hashes={}, max_queries=56, max_alias_tables=20, max_table_rows=10000, max_columns=500)
    (out/'protocol.json').write_text(json.dumps(p))
    monkeypatch.setattr(m, 'ROOT', tmp_path)
    monkeypatch.setattr(m, 'OUT', out)
    monkeypatch.setattr(m, 'checked_prior', lambda: None)
    monkeypatch.setattr(m, 'Path', lambda value: tmp_path/'archives' if value == 'D:/systematic_trading_data/source-archives/wrds' else Path(value))
    monkeypatch.setattr(m, 'write_ca_bundle', lambda path: path.write_text('synthetic CA'))
    monkeypatch.setattr(m, 'default_passfile', lambda: tmp_path/'not-a-credential')
    env = SimpleNamespace(out=out, calls=[], readonly='on', timeout='90s', overflow=False,
                          deny_first_read=False, closed=False, connects=0)

    class Cursor:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def execute(self, query, params):
            env.calls.append((query, params))
            if query == m.CONNECTION:
                columns, rows = ['read_only', 'statement_timeout'], [[env.readonly, env.timeout]]
            elif query == m.COLUMNS:
                columns = ['ordinal', 'name', 'type', 'not_null', 'description']
                rows = [[1, 'synthetic_field', 'text', False, 'Synthetic metadata']] * (501 if env.overflow else 1)
            elif query == m.TABLES:
                columns, rows = ['schema', 'relation'], []
            elif query.startswith('SELECT 1 AS row_present FROM '):
                assert query.endswith(' LIMIT 1') and params is None
                if env.deny_first_read and '"g_sec_history"' in query:
                    raise Denied('synthetic denial')
                columns, rows = ['row_present'], [[1]]
            else:
                raise AssertionError('Unexpected nonmetadata query')
            self.description = [SimpleNamespace(name=name, type_code=25) for name in columns]
            self.rows = rows
        def fetchmany(self, size):
            return self.rows[:size]

    class Connection:
        autocommit = False
        connection = None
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
def test_connection_policy_failure_prevents_table_probes(capture_env, readonly, timeout):
    capture_env.readonly, capture_env.timeout = readonly, timeout
    with pytest.raises(SystemExit):
        m.capture()
    _, manifest = capture_env.result()
    assert manifest['status'] == 'incomplete'
    assert [q['name'] for q in manifest['queries']] == ['connection']
    assert capture_env.closed


def test_column_overflow_is_retained_before_stopping(capture_env):
    capture_env.overflow = True
    with pytest.raises(SystemExit):
        m.capture()
    archive, manifest = capture_env.result()
    query = manifest['queries'][-1]
    assert manifest['status'] == 'incomplete'
    assert query['name'] == 'global-00-columns' and query['status'] == 'row_bound_exceeded'
    packed = (archive/query['path']).read_bytes()
    raw = gzip.decompress(packed)
    assert query['sha256'] == m.digest(packed) and query['response_sha256'] == m.digest(raw)
    assert query['rows'] == len(json.loads(raw)['rows']) == 501
    assert not any(q['name'].endswith('-read') for q in manifest['queries'])


def test_denied_probe_preserved_while_later_targets_continue(capture_env):
    capture_env.deny_first_read = True
    m.capture()
    _, manifest = capture_env.result()
    failures = [q for q in manifest['queries'] if q['status'] == 'failed']
    assert len(failures) == 1 and failures[0]['name'] == 'global-00-read'
    assert failures[0]['sqlstate'] == '42501' and 'path' not in failures[0]
    assert manifest['status'] == 'captured_with_gaps'
    assert next(q for q in manifest['queries'] if q['name'] == 'global-06-read')['status'] == 'captured'
    assert manifest['queries'][-1]['name'] == 'alias-tables'
    assert all(query in {m.CONNECTION, m.COLUMNS, m.TABLES} or query.startswith('SELECT 1 AS row_present FROM ')
               for query, _ in capture_env.calls)


def test_query_budget_stops_before_unrecorded_probe(capture_env):
    path = capture_env.out/'protocol.json'
    p = json.loads(path.read_text())
    p['max_queries'] = 2
    path.write_text(json.dumps(p))
    with pytest.raises(SystemExit):
        m.capture()
    _, manifest = capture_env.result()
    assert manifest['status'] == 'incomplete' and len(manifest['queries']) == len(capture_env.calls) == 2


def test_existing_capture_cannot_be_overwritten(capture_env):
    (capture_env.out/'capture.json').write_text('{}')
    with pytest.raises(FileExistsError):
        m.capture()
    assert capture_env.connects == 0


@pytest.mark.parametrize('missing_kind', ['global', 'alias'])
def test_targets_must_exist_in_verified_parent_catalog(tmp_path, monkeypatch, missing_kind):
    prior, archive = tmp_path/'prior', tmp_path/'archive'
    prior.mkdir()
    archive.mkdir()
    queries = []
    for name, columns, rows in [
        ('metadata-schemas', ['schema'], [[s] for s in m.ALIASES[:-1 if missing_kind == 'alias' else None]]),
        ('metadata-tables', ['schema', 'relation'], [['comp_global_daily', s] for s in m.GLOBAL[:-1 if missing_kind == 'global' else None]]),
    ]:
        raw = json.dumps(dict(columns=columns, rows=rows)).encode()
        packed = gzip.compress(raw, mtime=0)
        path = archive/(name+'.json.gz')
        path.write_bytes(packed)
        queries.append(dict(name=name, path=path.name, rows=len(rows), sha256=m.digest(packed), response_sha256=m.digest(raw)))
    manifest = archive/'manifest.json'
    manifest.write_text(json.dumps(dict(queries=queries)))
    (prior/'capture.json').write_text(json.dumps(dict(archive=str(archive), manifest_sha256=m.digest(manifest.read_bytes()))))
    monkeypatch.setattr(m, 'PRIOR', prior)
    with pytest.raises(ValueError, match='Unobserved'):
        m.checked_prior()
