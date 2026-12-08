"""Execute one explicit frozen research SQL plan with private parameters."""
import argparse
import gzip
import json
from datetime import UTC,datetime
from pathlib import Path
from audit_p424_stock_sources import digest,read,save,verified_query
from setup_wrds_access import WrdsProxyTunnel,connect,default_passfile,write_ca_bundle
ROOT=Path(__file__).resolve().parents[1]
CONNECTION="SELECT current_setting('transaction_read_only') AS read_only,current_setting('statement_timeout') AS statement_timeout"
def run(folder):
    out=ROOT/folder;p=read(out/'protocol.json')
    if (out/'capture.json').exists():raise FileExistsError('Retain prior capture')
    for name,h in p['input_hashes'].items():
        if digest((ROOT/name).read_bytes())!=h:raise ValueError('Changed frozen input')
    private=Path(p['private_parameters'])
    if digest(private.read_bytes())!=p['private_parameters_sha256']:raise ValueError('Private inputs changed')
    params=read(private)
    root=Path('D:/systematic_trading_data/source-archives/wrds')/('p424-data-gate-'+datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ'));root.mkdir(parents=True,exist_ok=False)
    files=[Path(__file__),ROOT/'scripts/setup_wrds_access.py',out/'protocol.json',private]
    for f in files:(root/f.name).write_bytes(f.read_bytes())
    m=dict(status='in_progress',queries=[],started_at=datetime.now(UTC).isoformat(),files={f.name:digest(f.read_bytes()) for f in files},protocol_sha256=digest((out/'protocol.json').read_bytes()),read_only=True,tls='verify-full',source_release=None,historical_availability_certified=False)
    tunnel=None
    try:
        ca=root/'trusted-ca.pem';write_ca_bundle(ca);m['files'][ca.name]=digest(ca.read_bytes());save(root/'manifest.json',m)
        tunnel=WrdsProxyTunnel('http://127.0.0.1:7892');tunnel.start()
        with connect('wudf26',default_passfile(),ca,via_proxy=True) as conn:
            conn.autocommit=True;conn.execute('SET statement_timeout=90000')
            specs=[dict(name='connection',sql=CONNECTION,max_rows=1)]+p['queries']
            if len(specs)>p['max_queries']:raise ValueError('Query cap')
            for spec in specs:
                sql=spec['sql']
                if not sql.lstrip().upper().startswith(('SELECT ','WITH ')) or ';' in sql:raise ValueError('Read-only single SELECT required')
                q=dict(name=spec['name'],query=sql,parameters=params.get(spec['name']),max_rows=spec['max_rows'],status='in_progress',started_at=datetime.now(UTC).isoformat());m['queries'].append(q);save(root/'manifest.json',m)
                try:
                    with conn.cursor() as cur:
                        cur.execute(sql,q['parameters']);cols=[v.name for v in cur.description];oids=[v.type_code for v in cur.description];rows=cur.fetchmany(q['max_rows']+1)
                except Exception as e:
                    q.update(status='failed',error_type=type(e).__name__,sqlstate=getattr(e,'sqlstate',None));save(root/'manifest.json',m)
                    if q['name']=='connection':raise ValueError('Policy query failed') from None
                    print(q['name'],'failed',q['error_type'],flush=True);continue
                raw=json.dumps(dict(columns=cols,postgres_type_oids=oids,rows=rows),default=str,allow_nan=False).encode();target=root/(q['name']+'.json.gz');target.write_bytes(gzip.compress(raw,mtime=0));q.update(status='captured' if len(rows)<=q['max_rows'] else 'overflow',path=target.name,rows=len(rows),sha256=digest(target.read_bytes()),response_sha256=digest(raw),captured_at=datetime.now(UTC).isoformat());save(root/'manifest.json',m)
                if len(rows)>q['max_rows']:raise ValueError('Row cap exceeded')
                if q['name']=='connection' and (cols!=['read_only','statement_timeout'] or rows!=[('on','90s')]):raise ValueError('Read-only policy failed')
                print(q['name'],len(rows),'retained',flush=True)
        m.update(status='captured_with_gaps' if any(q['status']!='captured' for q in m['queries']) else 'captured_pending_qualification',completed_at=datetime.now(UTC).isoformat())
    except Exception as e:m.update(status='incomplete',error_type=type(e).__name__,sqlstate=getattr(e,'sqlstate',None))
    finally:
        if tunnel:tunnel.close()
        save(root/'manifest.json',m);save(out/'capture.json',dict(archive=str(root),manifest_sha256=digest((root/'manifest.json').read_bytes()),protocol_sha256=m['protocol_sha256'],status=m['status']))
    print(m['status'],flush=True)
    if m['status']=='incomplete':raise SystemExit(1)
def verified(folder):
    out=ROOT/folder;p=read(out/'protocol.json');c=read(out/'capture.json');root=Path(c['archive'])
    assert digest((root/'manifest.json').read_bytes())==c['manifest_sha256']
    m=read(root/'manifest.json');assert m['status'] in ['captured_pending_qualification','captured_with_gaps'];assert m['protocol_sha256']==digest((out/'protocol.json').read_bytes())
    for n,h in p['input_hashes'].items():assert digest((ROOT/n).read_bytes())==h
    for n,h in m['files'].items():assert digest((root/n).read_bytes())==h
    params=read(root/Path(p['private_parameters']).name)
    specs=[dict(name='connection',sql=CONNECTION,max_rows=1)]+p['queries'];assert len(m['queries'])==len(specs)<=p['max_queries']
    result={}
    for q,spec in zip(m['queries'],specs,strict=True):
        assert(q['name'],q['query'],q['max_rows'],q['parameters'])==(spec['name'],spec['sql'],spec['max_rows'],params.get(spec['name']))
        if q['status']=='failed':result[q['name']]=None;continue
        assert q['status']=='captured';d=verified_query(root,q);assert len(d['rows'])<=q['max_rows'];result[q['name']]=[dict(zip(d['columns'],r,strict=True)) for r in d['rows']]
    assert result['connection']==[dict(read_only='on',statement_timeout='90s')]
    return result
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder');args=p.parse_args();run(args.folder)
