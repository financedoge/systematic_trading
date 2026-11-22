"""Capture the frozen global identifier cohort; retain licensed rows locally."""
import argparse
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

from audit_holdings_identity import valid_isin
from audit_p424_stock_sources import digest, read, save
from extend_p424_holdings import check_manifest
from setup_wrds_access import WrdsProxyTunnel, connect, default_passfile, write_ca_bundle

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'research/p424-global-identity-20261122-v3'
PLAN = ROOT/'research/p424-global-id-routing-20261122-v1/next-capture-plan.json'
PRIOR = ROOT/'research/p424-identity-capture-20261122-v2'
METADATA = ROOT/'research/p424-global-metadata-20261122-v1'
DEMAND = ROOT/'research/p424-stock-sources-20261122-v1/public-identifier-demand.json'
CONNECTION = "SELECT current_setting('transaction_read_only') AS read_only, current_setting('statement_timeout') AS statement_timeout"
ARCHIVES = Path('D:/systematic_trading_data/source-archives/wrds')


def now():
    return datetime.now(UTC).isoformat()


def verify_inputs(protocol):
    for name, checksum in protocol['input_hashes'].items():
        if digest((ROOT/name).read_bytes()) != checksum:
            raise ValueError('Changed frozen input: '+name)
    previous = read(PLAN)
    if protocol['capture_plan'] != previous['immediate_next_step']:
        raise ValueError('Changed declared global capture plan')
    if digest(DEMAND.read_bytes()) != previous['public_identifier_demand_sha256']:
        raise ValueError('Changed public identifier demand')
    keys = read(DEMAND)['non_us_isin']
    if len(keys)!=3559 or keys!=sorted(set(keys)) or not all(valid_isin(k) and not k.startswith('US') for k in keys):
        raise ValueError('Invalid frozen foreign identifier demand')
    return keys


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Protocol already frozen')
    for folder in [PRIOR, METADATA, ROOT/'research/p424-holdings-20261122-v1', ROOT/'research/p424-stock-sources-20261122-v1']:
        check_manifest(folder)
    previous = read(PLAN)
    plan = previous['immediate_next_step']
    names = ['research/p424-identity-capture-20261122-v2/'+n for n in ['artifact-manifest.json','protocol.json','capture.json','assessment.json','next-capture-plan.json']]
    names += ['research/p424-global-metadata-20261122-v1/'+n for n in ['artifact-manifest.json','protocol.json','capture.json','assessment.json']]
    names += ['research/p424-holdings-20261122-v1/'+n for n in ['artifact-manifest.json','protocol.json','capture.json']]
    names += ['research/p424-stock-sources-20261122-v1/artifact-manifest.json', DEMAND.relative_to(ROOT).as_posix()]
    names += ['scripts/'+n for n in ['capture_p424_global_identity_v3.py','capture_p424_global_identity_v2.py','capture_p424_global_identity.py','audit_p424_global_identity.py','audit_p424_global_identity_v2.py','setup_wrds_access.py','audit_p424_stock_sources.py',
                                     'audit_holdings_identity.py','audit_p424_filings.py','extend_p424_holdings.py']]
    names.append('src/systematic_trading/research/strategy_assets.json')
    predecessor = ROOT/'research/p424-global-identity-20261122-v1'
    check_manifest(predecessor)
    names += ['research/p424-global-identity-20261122-v1/'+n for n in ['artifact-manifest.json','protocol.json','capture.json','connection-diagnostic.json','source-semantics.json']]
    check_manifest(ROOT/'research/p424-global-id-routing-20261122-v1')
    check_manifest(ROOT/'research/p424-global-identity-20261122-v2')
    names += ['research/p424-global-id-routing-20261122-v1/'+n for n in ['artifact-manifest.json','protocol.json','capture.json','assessment.json','next-capture-plan.json']]
    names += ['research/p424-global-identity-20261122-v2/'+n for n in ['artifact-manifest.json','protocol.json','capture.json','assessment.json']]
    protocol = dict(id=OUT.name, frozen_at=now(), capture_runner='scripts/capture_p424_global_identity_v3.py',capture_plan_source='research/p424-global-id-routing-20261122-v1/next-capture-plan.json',
        revision_reason='Observed old table has no ISIN items; explicitly migrate capture to verified sec_idhist route/raw efffrom-effthru fields. Same cohort, dates and bounds.',
        predecessor='research/p424-global-identity-20261122-v2',
        input_hashes={n:digest((ROOT/n).read_bytes()) for n in names}, capture_plan=plan,
        preparation_window=plan['preparation_window'], connection_sql=CONNECTION,
        parent_capture_manifest_sha256=previous['parent_capture_manifest_sha256'],
        metadata_capture_manifest_sha256=previous['completed_metadata_addendum']['capture_manifest_sha256'],
        read_only=True, tls='verify-full', source_release=None, historical_availability_certified=False,
        runtime_publication=False, strategy_authority=False,
        global_identity_policy=[
            'Audit all 232 original snapshots and 29 funds, with VGK pooled-series scope preserved.',
            'Validate SEC identifiers before provider matching; preserve missing, invalid, multiple and contradictory fields.',
            'Profile each exact returned item code independently. No item taxonomy is qualified from its name alone.',
            'Deduplicate identical records; retain gvkey+iid as an issue-level string pair with leading zeros.',
            'Finite effective-from/through dates support inclusive-interval diagnostics only, not historical publication availability.',
            'NULL endpoints remain unresolved. Potentially overlapping NULL-boundary rows prevent a definite match at that date.',
            'Reversed intervals are invalid and excluded. Preserve ambiguous overlaps, multiple issues, date gaps and changed issues.',
            'Foreign ISIN/CUSIP overlays do not certify listing, venue, currency or interchangeability; do not silently union with CRSP.',
            'Export only aggregate findings, public SEC identifiers when needed, schema, queries and hashes; no licensed mappings.'
        ], reuse_reviews=dict(
            asset_search={'identity': [], 'global': []},
            decision='Reuse frozen SEC/source readers, checksum validators and WRDS connection/archive contracts. No runtime asset or shared data service created.',
            prices_adjusted_v1='Existing governed provider remains the future publication path; no prices requested or admitted.'))
    verify_inputs(protocol)
    save(OUT/'protocol.json', protocol)
    print('Frozen 3559 foreign ISINs in 36 bounded identity batches; no prices.')


def safe_error_categories(error):
    message = str(error).lower()
    markers = {'authentication': ['authentication', 'password', 'duo', 'pam'],
               'timeout': ['timeout', 'timed out'], 'tls': ['ssl', 'tls', 'certificate'],
               'closed_connection': ['closed', 'reset', 'eof'], 'refused_connection': ['refused'],
               'name_resolution': ['translate host', 'resolve host']}
    return [name for name, values in markers.items() if any(v in message for v in values)] or ['unclassified']


def capture():
    if (OUT/'capture.json').exists():
        raise FileExistsError('Capture already recorded; preserve it and introduce a new version')
    p = read(OUT/'protocol.json')
    keys = verify_inputs(p)
    plan, bounds = p['capture_plan'], p['capture_plan']['bounds']
    root = ARCHIVES/('p424-global-identities-'+datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ'))
    root.mkdir(parents=True, exist_ok=False)
    files = [Path(__file__), ROOT/'scripts/setup_wrds_access.py', OUT/'protocol.json', DEMAND]
    for path in files:
        (root/path.name).write_bytes(path.read_bytes())
    m = dict(status='in_progress', started_at=now(), queries=[], files={f.name:digest(f.read_bytes()) for f in files},
        protocol_sha256=digest((OUT/'protocol.json').read_bytes()), read_only=True, tls='verify-full',
        source_release=None, historical_availability_certified=False)

    def persist():
        save(root/'manifest.json', m)

    def extract(conn, name, sql, params, limit):
        if len(m['queries']) >= bounds['total_query_receipts_including_connection']:
            raise ValueError('Frozen query count exceeded')
        q = dict(name=name, query=sql, parameters=params, max_rows=limit, started_at=now(), status='in_progress')
        m['queries'].append(q)
        persist()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                cols, types = [c.name for c in cur.description], [c.type_code for c in cur.description]
                rows = cur.fetchmany(limit+1)
        except Exception as error:
            q.update(status='failed', error_type=type(error).__name__, sqlstate=getattr(error,'sqlstate',None), ended_at=now())
            persist()
            print(name, 'failed', q['error_type'], q['sqlstate'], flush=True)
            return None
        raw = json.dumps(dict(columns=cols, postgres_type_oids=types, rows=rows), default=str, allow_nan=False).encode()
        target = root/(name+'.json.gz')
        target.write_bytes(gzip.compress(raw, mtime=0))
        q.update(status='captured' if len(rows)<=limit else 'row_bound_exceeded', path=target.name,
                 rows=len(rows), sha256=digest(target.read_bytes()), response_sha256=digest(raw), captured_at=now())
        persist()
        print(name, len(rows), q['status'], flush=True)
        if len(rows)>limit:
            raise ValueError('Frozen row count exceeded')
        return [dict(zip(cols, row, strict=True)) for row in rows]

    tunnel = None
    persist()
    try:
        ca = root/'trusted-ca.pem'
        write_ca_bundle(ca)
        m['files'][ca.name] = digest(ca.read_bytes())
        persist()
        tunnel = WrdsProxyTunnel('http://127.0.0.1:7892')
        tunnel.start()
        with connect('wudf26', default_passfile(), ca, via_proxy=True) as conn:
            conn.autocommit = True
            conn.execute('SET statement_timeout=90000')
            state = extract(conn, 'connection', CONNECTION, None, 1)
            if state != [dict(read_only='on', statement_timeout='90s')]:
                raise ValueError('Connection policy check failed')
            start, end = plan['preparation_window']
            chunk = bounds['keys_per_chunk']
            for offset in range(0, len(keys), chunk):
                extract(conn, f'global-identity-{offset:04d}', plan['sql'], [keys[offset:offset+chunk], end, start], bounds['rows_per_chunk'])
        m.update(status='captured_with_gaps' if any(q['status']!='captured' for q in m['queries']) else 'captured_pending_qualification', completed_at=now())
    except Exception as error:
        m.update(status='incomplete', error_type=type(error).__name__, sqlstate=getattr(error,'sqlstate',None), ended_at=now(),
            error_categories=safe_error_categories(error))
        print('Capture stopped:', m['error_type'], m['sqlstate'], flush=True)
    finally:
        if tunnel:
            tunnel.close()
        persist()
        save(OUT/'capture.json',dict(archive=str(root), manifest_sha256=digest((root/'manifest.json').read_bytes()),
             protocol_sha256=m['protocol_sha256'], runner_sha256=digest(Path(__file__).read_bytes()), status=m['status']))
    print(m['status'], str(root), flush=True)
    if m['status']=='incomplete':
        raise SystemExit(1)


def audit():
    import audit_p424_global_identity_v2 as qualifier
    qualifier.OUT = OUT
    qualifier.audit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['freeze','capture','audit'])
    args = parser.parse_args()
    {'freeze':freeze, 'capture':capture, 'audit':audit}[args.stage]()
