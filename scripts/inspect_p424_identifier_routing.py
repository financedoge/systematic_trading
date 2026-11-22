"""Bounded aggregate/metadata diagnosis of an empty historical-ISIN capture."""
import argparse
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

from audit_p424_stock_sources import digest, read, save, verified_query
from capture_p424_identity import COLUMNS
from extend_p424_holdings import check_manifest
from setup_wrds_access import WrdsProxyTunnel, connect, default_passfile, write_ca_bundle

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'research/p424-global-id-routing-20261122-v1'
CONNECTION = "SELECT current_setting('transaction_read_only') AS read_only, current_setting('statement_timeout') AS statement_timeout"
PROFILE = """SELECT item,COUNT(*) AS row_count,COUNT(itemvalue) AS nonnull_values,
COUNT(*) FILTER (WHERE effdate IS NULL) AS null_starts,COUNT(*) FILTER (WHERE thrudate IS NULL) AS null_ends,
MIN(effdate) AS first_start,MAX(effdate) AS last_start,MIN(thrudate) AS first_end,MAX(thrudate) AS last_end,
MIN(LENGTH(itemvalue)) AS min_value_length,MAX(LENGTH(itemvalue)) AS max_value_length
FROM comp_global_daily.g_sec_history GROUP BY item ORDER BY item LIMIT 101"""
CURRENT = "SELECT COUNT(*) AS exact_current_rows,COUNT(DISTINCT isin) AS exact_current_isins FROM comp_global_daily.g_security WHERE isin=ANY(%s)"


def now():
    return datetime.now(UTC).isoformat()


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Already frozen')
    parent = ROOT/'research/p424-identity-capture-20261122-v2'
    check_manifest(parent)
    c = read(parent/'capture.json')
    archive = Path(c['archive'])
    if digest((archive/'manifest.json').read_bytes()) != c['manifest_sha256']:
        raise ValueError('Changed parent archive')
    manifest = read(archive/'manifest.json')
    q = next(q for q in manifest['queries'] if q['name']=='metadata-tables')
    data = verified_query(archive,q)
    tables = [dict(zip(data['columns'],row,strict=True)) for row in data['rows']]
    for name in ['sec_idhist','sec_idcurrent']:
        if not any(r['schema']=='comp_na_daily_all' and r['relation']==name for r in tables):
            raise ValueError('Unobserved metadata target')
    demand = ROOT/'research/p424-stock-sources-20261122-v1/public-identifier-demand.json'
    queries = [dict(name='connection',sql=CONNECTION,parameters=None,max_rows=1),
               dict(name='old-history-item-profile',sql=PROFILE,parameters=None,max_rows=100),
               dict(name='current-global-overlap-count',sql=CURRENT,parameters=[read(demand)['non_us_isin']],max_rows=1)]
    for name in ['sec_idhist','sec_idcurrent']:
        queries += [dict(name=name+'-columns',sql=COLUMNS,parameters=['comp_na_daily_all',name],max_rows=500),
                    dict(name=name+'-read',sql=f'SELECT 1 AS row_present FROM "comp_na_daily_all"."{name}" LIMIT 1',parameters=None,max_rows=1)]
    names = ['scripts/inspect_p424_identifier_routing.py','scripts/setup_wrds_access.py','scripts/capture_p424_identity.py','scripts/audit_p424_stock_sources.py',
             'research/p424-identity-capture-20261122-v2/artifact-manifest.json','research/p424-identity-capture-20261122-v2/capture.json',
             'research/p424-global-identity-20261122-v2/protocol.json','research/p424-global-identity-20261122-v2/capture.json',
             'research/p424-global-identity-20261122-v2/assessment.json','research/p424-global-identity-20261122-v1/source-semantics.json',demand.relative_to(ROOT).as_posix()]
    save(OUT/'protocol.json',dict(id=OUT.name,frozen_at=now(),input_hashes={n:digest((ROOT/n).read_bytes()) for n in names},
        queries=queries,max_queries=7,statement_timeout_seconds=90,read_only=True,tls='verify-full',source_release=None,
        historical_availability_certified=False,licensed_identity_rows_requested=False,
        purpose='Diagnose zero exact historical matches using item/date/length aggregates and observed replacement-table metadata. Current-master counts cannot fill historical gaps.'))


def capture():
    if (OUT/'capture.json').exists():
        raise FileExistsError('Capture already retained')
    p=read(OUT/'protocol.json')
    for name,h in p['input_hashes'].items():
        if digest((ROOT/name).read_bytes())!=h:
            raise ValueError('Changed frozen input')
    root=Path('D:/systematic_trading_data/source-archives/wrds')/('p424-id-routing-'+datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ'))
    root.mkdir(parents=True,exist_ok=False)
    files=[Path(__file__),ROOT/'scripts/setup_wrds_access.py',ROOT/'scripts/capture_p424_identity.py',OUT/'protocol.json']
    for path in files:
        (root/path.name).write_bytes(path.read_bytes())
    m=dict(status='in_progress',queries=[],started_at=now(),files={f.name:digest(f.read_bytes()) for f in files},
        protocol_sha256=digest((OUT/'protocol.json').read_bytes()),read_only=True,tls='verify-full',source_release=None,historical_availability_certified=False)
    tunnel=None
    save(root/'manifest.json',m)
    try:
        ca=root/'trusted-ca.pem';write_ca_bundle(ca);m['files'][ca.name]=digest(ca.read_bytes())
        tunnel=WrdsProxyTunnel('http://127.0.0.1:7892');tunnel.start()
        with connect('wudf26',default_passfile(),ca,via_proxy=True) as conn:
            conn.autocommit=True;conn.execute('SET statement_timeout=90000')
            if len(p['queries'])!=p['max_queries']:
                raise ValueError('Query count mismatch')
            for spec in p['queries']:
                q=dict(name=spec['name'],query=spec['sql'],parameters=spec['parameters'],max_rows=spec['max_rows'],started_at=now(),status='in_progress')
                m['queries'].append(q);save(root/'manifest.json',m)
                try:
                    with conn.cursor() as cur:
                        cur.execute(q['query'],q['parameters']);cols=[c.name for c in cur.description];oids=[c.type_code for c in cur.description];rows=cur.fetchmany(q['max_rows']+1)
                except Exception as error:
                    q.update(status='failed',error_type=type(error).__name__,sqlstate=getattr(error,'sqlstate',None),ended_at=now());save(root/'manifest.json',m)
                    if q['name']=='connection':
                        raise ValueError('Connection policy unavailable') from None
                    continue
                raw=json.dumps(dict(columns=cols,postgres_type_oids=oids,rows=rows),default=str,allow_nan=False).encode()
                target=root/(q['name']+'.json.gz');target.write_bytes(gzip.compress(raw,mtime=0))
                q.update(status='captured' if len(rows)<=q['max_rows'] else 'row_bound_exceeded',path=target.name,rows=len(rows),sha256=digest(target.read_bytes()),response_sha256=digest(raw),captured_at=now());save(root/'manifest.json',m)
                if len(rows)>q['max_rows']:
                    raise ValueError('Row bound exceeded')
                if q['name']=='connection' and (cols!=['read_only','statement_timeout'] or rows!=[('on','90s')]):
                    raise ValueError('Read-only/timeout guard failed')
                print(q['name'],len(rows),q['status'],flush=True)
        m.update(status='captured_with_gaps' if any(q['status']!='captured' for q in m['queries']) else 'captured_pending_qualification',completed_at=now())
    except Exception as error:
        m.update(status='incomplete',error_type=type(error).__name__,sqlstate=getattr(error,'sqlstate',None),ended_at=now())
    finally:
        if tunnel:
            tunnel.close()
        save(root/'manifest.json',m)
        save(OUT/'capture.json',dict(archive=str(root),manifest_sha256=digest((root/'manifest.json').read_bytes()),protocol_sha256=m['protocol_sha256'],runner_sha256=digest(Path(__file__).read_bytes()),status=m['status']))
    print(m['status'],str(root),flush=True)
    if m['status']=='incomplete':
        raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('stage',choices=['freeze','capture']);args=parser.parse_args()
    {'freeze':freeze,'capture':capture}[args.stage]()
