"""Offline WRDS capture guards; fake connections never contact a data provider."""
import gzip
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

SCRIPTS = Path(os.environ.get('P424_TEST_SCRIPTS', Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('p424_capture_guard_test', SCRIPTS/'capture_p424_identity.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
sys.path.remove(str(SCRIPTS))


class Denied(Exception):
    sqlstate = '42501'


def synthetic_cusip(number):
    body = str(10000000 + number)
    total = sum(sum(map(int, str(int(char) * (1 + i % 2)))) for i, char in enumerate(body))
    return body + str((-total) % 10)


@pytest.fixture
def capture_env(tmp_path, monkeypatch):
    root, out, prior = tmp_path, tmp_path/'study', tmp_path/'prior'
    out.mkdir()
    prior.mkdir()
    (root/'scripts').mkdir()
    (root/'scripts/setup_wrds_access.py').write_text('# synthetic helper\n')
    (prior/'public-identifier-demand.json').write_text('{}')
    protocol = {
        'metadata': {'max_queries':108},
        'preparation_window':['2023-08-31','2026-11-20'],
        'identity_query': {'sql':'SELECT * FROM crsp_a_stock.stksecurityinfohist WHERE cusip9=ANY(%s) AND secinfostartdt<=%s AND secinfoenddt>=%s ORDER BY cusip9,permno,secinfostartdt LIMIT 20001'},
    }
    (out/'protocol.json').write_text(json.dumps(protocol))
    for name, value in [('ROOT',root),('OUT',out),('PRIOR',prior),('ARCHIVES',tmp_path/'archives')]:
        monkeypatch.setattr(m,name,value)
    env = SimpleNamespace(out=out, keys=[synthetic_cusip(i) for i in range(201)],
        calls=[], identity_count=0, readonly='on', timeout='90s', overflow=False,
        deny_schema=False, deny_first_identity=False, closed=False, connects=0)
    monkeypatch.setattr(m,'verify_inputs',lambda p:env.keys)
    monkeypatch.setattr(m,'write_ca_bundle',lambda path:path.write_text('synthetic CA'))
    monkeypatch.setattr(m,'default_passfile',lambda:tmp_path/'not-a-credential')

    class Cursor:
        def __enter__(self):
            return self
        def __exit__(self,*args):
            pass
        def execute(self,query,params):
            env.calls.append((query,params))
            if 'current_setting' in query:
                cols,rows=['read_only','statement_timeout'],[[env.readonly,env.timeout]]
            elif query == m.SCHEMAS:
                if env.deny_schema:
                    raise Denied('synthetic denied metadata')
                cols,rows=['schema','schema_usage'],[]
            elif query == m.TABLES:
                cols,rows=['schema','relation','kind','schema_usage','table_select','description'],[]
            elif query == protocol['identity_query']['sql']:
                env.identity_count+=1
                if env.deny_first_identity and env.identity_count==1:
                    raise Denied('synthetic denied identity')
                cols=['cusip9','permno','secinfostartdt','secinfoenddt']
                one=[params[0][0],1,'2023-01-01','2027-01-01']
                rows=[one]*20001 if env.overflow else [one]
            else:
                raise AssertionError('Unexpected query in offline fixture')
            self.description=[SimpleNamespace(name=col,type_code=25) for col in cols]
            self.rows=rows
        def fetchmany(self,size):
            return self.rows[:size]

    class Connection:
        autocommit=False
        def __enter__(self):
            return self
        def __exit__(self,*args):
            pass
        def execute(self,query):
            assert query=='SET statement_timeout=90000'
            assert self.autocommit is True
        def cursor(self):
            assert self.autocommit is True
            return Cursor()

    def fake_connect(*args,**kwargs):
        env.connects+=1
        return Connection()
    monkeypatch.setattr(m,'connect',fake_connect)

    class Tunnel:
        def __init__(self,*args):
            pass
        def start(self):
            pass
        def close(self):
            env.closed=True
    monkeypatch.setattr(m,'WrdsProxyTunnel',Tunnel)

    def result():
        receipt=json.loads((out/'capture.json').read_text())
        archive=Path(receipt['archive'])
        manifest=json.loads((archive/'manifest.json').read_text())
        assert receipt['manifest_sha256']==m.digest((archive/'manifest.json').read_bytes())
        return archive,manifest
    env.result=result
    return env


@pytest.mark.parametrize(('readonly','timeout'), [('off','90s'),('on','30s')])
def test_guard_failure_stops_before_catalog_or_identity(capture_env,readonly,timeout):
    capture_env.readonly,capture_env.timeout=readonly,timeout
    with pytest.raises(SystemExit) as error:
        m.capture()
    assert error.value.code==1
    _,manifest=capture_env.result()
    assert manifest['status']=='incomplete'
    assert [q['name'] for q in manifest['queries']]==['connection']
    assert capture_env.identity_count==0 and capture_env.closed


def test_overflow_retains_sentinel_payload_then_stops(capture_env):
    capture_env.overflow=True
    with pytest.raises(SystemExit):
        m.capture()
    archive,manifest=capture_env.result()
    query=manifest['queries'][-1]
    assert query['name']=='identity-0000'
    assert query['status']=='row_bound_exceeded' and query['rows']==20001
    packed=(archive/query['path']).read_bytes()
    raw=gzip.decompress(packed)
    assert m.digest(packed)==query['sha256'] and m.digest(raw)==query['response_sha256']
    assert len(json.loads(raw)['rows'])==20001
    assert capture_env.identity_count==1 and manifest['status']=='incomplete'


@pytest.mark.parametrize('failed_kind',['schema','identity'])
def test_independent_failure_is_retained_and_later_identity_chunks_continue(capture_env,failed_kind):
    capture_env.deny_schema=failed_kind=='schema'
    capture_env.deny_first_identity=failed_kind=='identity'
    m.capture()
    _,manifest=capture_env.result()
    failures=[q for q in manifest['queries'] if q['status']=='failed']
    assert len(failures)==1 and failures[0]['sqlstate']=='42501'
    assert 'path' not in failures[0]
    assert manifest['status']=='captured_with_gaps'
    assert capture_env.identity_count==3
    chunks=[q for q in manifest['queries'] if q['name'].startswith('identity-')]
    assert [len(q['parameters'][0]) for q in chunks]==[100,100,1]
    assert all(q['parameters'][1:]==['2026-11-20','2023-08-31'] for q in chunks)
    assert chunks[-1]['status']=='captured' and capture_env.closed


def test_existing_capture_refuses_connection(capture_env):
    (capture_env.out/'capture.json').write_text('{}')
    with pytest.raises(FileExistsError):
        m.capture()
    assert capture_env.connects==0


def test_query_budget_stops_before_additional_query(capture_env):
    path=capture_env.out/'protocol.json'
    protocol=json.loads(path.read_text())
    protocol['metadata']['max_queries']=3
    path.write_text(json.dumps(protocol))
    with pytest.raises(SystemExit):
        m.capture()
    _,manifest=capture_env.result()
    assert manifest['status']=='incomplete' and len(manifest['queries'])==3
    assert capture_env.identity_count==0


def test_changed_frozen_input_is_rejected_before_use(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'ROOT',tmp_path)
    path=tmp_path/'pinned-input.json'
    path.write_text('original')
    protocol={'input_hashes':{'pinned-input.json':m.digest(path.read_bytes())}}
    path.write_text('changed')
    with pytest.raises(ValueError,match='Changed frozen input'):
        m.verify_inputs(protocol)


@pytest.mark.parametrize('field',['identity_sql','window','metadata_sql'])
def test_protocol_cannot_change_pinned_query_or_window(tmp_path,monkeypatch,field):
    monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr(m,'PRIOR',tmp_path)
    plan={'first_capture':{'sql':'SELECT frozen identity query'},
          'preparation_window':['2023-08-31','2026-11-20']}
    (tmp_path/'next-capture-plan.json').write_text(json.dumps(plan))
    protocol={'input_hashes':{},'preparation_window':list(plan['preparation_window']),
        'identity_query':{'sql':plan['first_capture']['sql'],'chunk_size':100,'max_rows':20000,
                          'statement_timeout_seconds':90},
        'metadata':{'schemas_sql':m.SCHEMAS,'tables_sql':m.TABLES,'columns_sql':m.COLUMNS}}
    if field=='identity_sql':
        protocol['identity_query']['sql']='SELECT different query'
    elif field=='window':
        protocol['preparation_window'][0]='1900-01-01'
    else:
        protocol['metadata']['tables_sql']='SELECT different catalog'
    with pytest.raises(ValueError,match='differs from pinned'):
        m.verify_inputs(protocol)


def test_metadata_selection_cap_is_deterministic_and_keeps_crsp_first():
    rows=[{'schema':f'comp_global_{i:02d}','relation':'g_security'} for i in range(40)]
    rows += [{'schema':'crsp_a_stock','relation':name} for name in ['dsf_v2','stksecurityinfohist','stkdelists','stkdistributions']]
    rows += [{'schema':'unrelated','relation':'arbitrary_data'}]
    selected,count=m.selected_tables(rows)
    reverse_selected,reverse_count=m.selected_tables(list(reversed(rows)))
    assert selected==reverse_selected and count==reverse_count==44
    assert len(selected)==32
    assert [(r['schema'],r['relation']) for r in selected[:2]]==[
        ('crsp_a_stock','stksecurityinfohist'),('crsp_a_stock','dsf_v2')]
    assert len(selected)<count
