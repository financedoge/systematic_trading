"""Follow up observed historical-ID and CRSP alias catalogs; no market rows."""
import argparse
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

from audit_p424_stock_sources import digest, read, save, verified_query
from capture_p424_identity import COLUMNS, TABLES
from setup_wrds_access import WrdsProxyTunnel, connect, default_passfile, write_ca_bundle

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'research/p424-global-metadata-20261122-v1'
PRIOR = ROOT/'research/p424-identity-capture-20261122-v2'
GLOBAL = ['g_sec_history', 'g_secnamesd', 'g_sec_dprc', 'g_sec_dtrt', 'g_sec_adjfact', 'g_sec_divid', 'g_sec_split']
ALIASES = ['crsp', 'crspa', 'crspm', 'crspq', 'crsp_a_stock_new']
STOCK_TABLES = ['stksecurityinfohist', 'dsf_v2', 'stkdistributions', 'stkdelists']
CONNECTION = "SELECT current_setting('transaction_read_only') AS read_only, current_setting('statement_timeout') AS statement_timeout"


def now():
    return datetime.now(UTC).isoformat()


def checked_prior():
    receipt = read(PRIOR/'capture.json')
    archive = Path(receipt['archive'])
    if digest((archive/'manifest.json').read_bytes()) != receipt['manifest_sha256']:
        raise ValueError('Changed parent archive')
    manifest = read(archive/'manifest.json')
    payloads = {}
    for query in manifest['queries']:
        if query['name'] in {'metadata-schemas', 'metadata-tables'}:
            data = verified_query(archive, query)
            payloads[query['name']] = [dict(zip(data['columns'], row, strict=True)) for row in data['rows']]
    if not set(ALIASES) <= {r['schema'] for r in payloads['metadata-schemas']}:
        raise ValueError('Unobserved alias schema')
    if not set(GLOBAL) <= {r['relation'] for r in payloads['metadata-tables'] if r['schema']=='comp_global_daily'}:
        raise ValueError('Unobserved global table')


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Protocol already frozen')
    checked_prior()
    names = ['research/p424-identity-capture-20261122-v2/'+n for n in ['protocol.json', 'capture.json', 'assessment.json']]
    names += ['scripts/'+n for n in ['inspect_p424_global_metadata.py', 'capture_p424_identity.py',
                                   'setup_wrds_access.py', 'audit_p424_stock_sources.py']]
    save(OUT/'protocol.json', dict(id=OUT.name, frozen_at=now(), input_hashes={n:digest((ROOT/n).read_bytes()) for n in names},
        parent_capture_manifest_sha256=read(PRIOR/'capture.json')['manifest_sha256'],
        global_schema='comp_global_daily', global_tables=GLOBAL, alias_schemas=ALIASES, alias_table_names=STOCK_TABLES,
        tables_sql=TABLES, columns_sql=COLUMNS, connection_sql=CONNECTION, max_queries=56, max_alias_tables=20,
        max_table_rows=10000, max_columns=500, statement_timeout_seconds=90,
        constant_read_probe='SELECT 1 AS row_present FROM <safely quoted observed schema.table> LIMIT 1',
        read_only=True, tls='verify-full', source_release=None, historical_availability_certified=False,
        purpose='Inspect previously observed historical-identifier and component-price metadata plus CRSP alias access. No price/identity/event data rows.',
        scope='All 29 equity funds remain research candidates; metadata is not universe admission.',
        rules=['No retries, source substitutions or licensed observations in Git.',
               'Capture and retain denied queries as evidence; column metadata alone does not establish usable access.',
               'Stop and retain N+1 overflow; preserve all source receipts and supporting files.']))
    print('Frozen 7 global metadata targets and at most 20 CRSP alias targets.')


def capture():
    if (OUT/'capture.json').exists():
        raise FileExistsError('Capture already recorded')
    p = read(OUT/'protocol.json')
    for name, checksum in p['input_hashes'].items():
        if digest((ROOT/name).read_bytes()) != checksum:
            raise ValueError('Changed frozen input')
    checked_prior()
    root = Path('D:/systematic_trading_data/source-archives/wrds')/('p424-global-metadata-'+datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ'))
    root.mkdir(parents=True, exist_ok=False)
    paths = [Path(__file__), ROOT/'scripts/setup_wrds_access.py', ROOT/'scripts/capture_p424_identity.py', OUT/'protocol.json']
    for source in paths:
        (root/source.name).write_bytes(source.read_bytes())
    m = dict(status='in_progress', started_at=now(), queries=[], files={f.name:digest(f.read_bytes()) for f in paths},
             protocol_sha256=digest((OUT/'protocol.json').read_bytes()), read_only=True, tls='verify-full',
             source_release=None, historical_availability_certified=False)

    def persist():
        save(root/'manifest.json', m)

    def extract(conn, name, sql, params, bound):
        if len(m['queries']) >= p['max_queries']:
            raise ValueError('Query limit exceeded')
        q = dict(name=name, query=sql, parameters=params, max_rows=bound, started_at=now(), status='in_progress')
        m['queries'].append(q)
        persist()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                columns, types = [d.name for d in cur.description], [d.type_code for d in cur.description]
                rows = cur.fetchmany(bound+1)
        except Exception as error:
            q.update(status='failed', error_type=type(error).__name__, sqlstate=getattr(error, 'sqlstate', None), ended_at=now())
            persist()
            print(name, 'failed', q['error_type'], q['sqlstate'], flush=True)
            return None
        raw = json.dumps(dict(columns=columns, postgres_type_oids=types, rows=rows), default=str, allow_nan=False).encode()
        target = root/(name+'.json.gz')
        target.write_bytes(gzip.compress(raw, mtime=0))
        q.update(status='captured' if len(rows)<=bound else 'row_bound_exceeded', path=target.name,
                 rows=len(rows), sha256=digest(target.read_bytes()), response_sha256=digest(raw), captured_at=now())
        persist()
        print(name, len(rows), q['status'], flush=True)
        if len(rows)>bound:
            raise ValueError('Row limit exceeded')
        return [dict(zip(columns, row, strict=True)) for row in rows]

    tunnel = None
    persist()
    try:
        ca = root/'trusted-ca.pem'
        write_ca_bundle(ca)
        m['files'][ca.name] = digest(ca.read_bytes())
        tunnel = WrdsProxyTunnel('http://127.0.0.1:7892')
        tunnel.start()
        with connect('wudf26', default_passfile(), ca, via_proxy=True) as conn:
            conn.autocommit = True
            conn.execute('SET statement_timeout=90000')
            state = extract(conn, 'connection', CONNECTION, None, 1)
            if state != [dict(read_only='on', statement_timeout='90s')]:
                raise ValueError('Connection policy guard failed')
            from psycopg import sql as pgsql

            def inspect(schema, table, label):
                extract(conn, label+'-columns', COLUMNS, [schema, table], p['max_columns'])
                sql = pgsql.SQL('SELECT 1 AS row_present FROM {}.{} LIMIT 1').format(pgsql.Identifier(schema), pgsql.Identifier(table)).as_string(conn)
                extract(conn, label+'-read', sql, None, 1)

            for i, table in enumerate(GLOBAL):
                inspect('comp_global_daily', table, f'global-{i:02d}')
            aliases = extract(conn, 'alias-tables', TABLES, [ALIASES], p['max_table_rows'])
            if aliases is not None:
                selected = sorted((r['schema'], r['relation']) for r in aliases if r['relation'] in STOCK_TABLES)
                if len(selected)>p['max_alias_tables']:
                    raise ValueError('Alias target bound exceeded')
                m['selected_alias_tables'] = selected
                persist()
                for i, (schema, table) in enumerate(selected):
                    inspect(schema, table, f'alias-{i:02d}')
        m.update(status='captured_with_gaps' if any(q['status']!='captured' for q in m['queries']) else 'captured_pending_qualification', completed_at=now())
    except Exception as error:
        m.update(status='incomplete', error_type=type(error).__name__, sqlstate=getattr(error, 'sqlstate', None), ended_at=now())
    finally:
        if tunnel:
            tunnel.close()
        persist()
        save(OUT/'capture.json', dict(archive=str(root), manifest_sha256=digest((root/'manifest.json').read_bytes()),
             protocol_sha256=m['protocol_sha256'], runner_sha256=digest(Path(__file__).read_bytes()), status=m['status']))
    print(m['status'], str(root), flush=True)
    if m['status']=='incomplete':
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['freeze', 'capture'])
    args = parser.parse_args()
    {'freeze':freeze, 'capture':capture}[args.stage]()
