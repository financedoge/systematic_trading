"""Bounded WRDS identities and catalog metadata; licensed responses stay outside Git."""
import argparse
import gzip
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from audit_p424_stock_sources import digest, read, save
from setup_wrds_access import WrdsProxyTunnel, connect, default_passfile, write_ca_bundle

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'research/p424-identity-capture-20261122-v2'
PRIOR = ROOT / 'research/p424-stock-sources-20261122-v1'
ARCHIVES = Path('D:/systematic_trading_data/source-archives/wrds')
SCHEMAS = """SELECT nspname AS schema,has_schema_privilege(oid,'USAGE') AS schema_usage
FROM pg_namespace WHERE nspname<>'information_schema' AND left(nspname,3)<>'pg_'
ORDER BY nspname LIMIT 2001"""
TABLES = """SELECT n.nspname AS schema,c.relname AS relation,c.relkind AS kind,
has_schema_privilege(n.oid,'USAGE') AS schema_usage,
has_table_privilege(c.oid,'SELECT') AS table_select,obj_description(c.oid,'pg_class') AS description
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname=ANY(%s) AND c.relkind IN ('r','v','m','p','f')
ORDER BY n.nspname,c.relname LIMIT 10001"""
COLUMNS = """SELECT a.attnum AS ordinal,a.attname AS name,
format_type(a.atttypid,a.atttypmod) AS type,a.attnotnull AS not_null,
col_description(c.oid,a.attnum) AS description FROM pg_attribute a
JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped
ORDER BY a.attnum LIMIT 501"""
SCHEMA_PATTERN = r'^(comp($|_)|compg|compd|compm|datastream|worldscope|wscope|tr_ds|tr_world|refinitiv)'
GLOBAL_PRIORITY = ['g_security', 'g_secd', 'g_secm', 'g_names', 'g_company', 'g_sechist',
                   'g_secdel', 'g_secevent', 'g_exrt_dly', 'g_exrt_mth']


def now():
    return datetime.now(UTC).isoformat()


def verify_inputs(protocol):
    for name, checksum in protocol['input_hashes'].items():
        if digest((ROOT/name).read_bytes()) != checksum:
            raise ValueError('Changed frozen input: '+name)
    plan = read(PRIOR/'next-capture-plan.json')
    expected = dict(sql=plan['first_capture']['sql'], chunk_size=100, max_rows=20000, statement_timeout_seconds=90)
    if protocol['identity_query'] != expected or protocol['preparation_window'] != plan['preparation_window']:
        raise ValueError('Capture differs from pinned identity plan')
    if (protocol['metadata']['schemas_sql'], protocol['metadata']['tables_sql'], protocol['metadata']['columns_sql']) != (SCHEMAS, TABLES, COLUMNS):
        raise ValueError('Capture differs from pinned metadata queries')
    demand = read(PRIOR/'public-identifier-demand.json')
    from audit_holdings_identity import valid_cusip, valid_isin
    keys = demand['cusip9']
    if keys != sorted(set(keys)) or len(keys) != 3904 or not all(valid_cusip(k) for k in keys):
        raise ValueError('Invalid frozen CUSIP demand')
    foreign = demand['non_us_isin']
    if foreign != sorted(set(foreign)) or len(foreign) != 3559 or not all(valid_isin(k) and not k.startswith('US') for k in foreign):
        raise ValueError('Invalid frozen foreign demand')
    return keys


def selected_tables(rows):
    """Deterministic bounded metadata inspection, never an assertion of entitlement."""
    candidates = []
    for row in rows:
        schema, table = row['schema'], row['relation']
        if schema == 'crsp_a_stock' and (table in {'dsf_v2', 'stksecurityinfohist'} or re.search(r'dist|delist|del|split|div', table)):
            rank = (0, {'stksecurityinfohist': 0, 'dsf_v2': 1}.get(table, 2), schema, table)
        elif table in GLOBAL_PRIORITY:
            rank = (1, GLOBAL_PRIORITY.index(table), schema, table)
        elif re.search(r'datastream|worldscope|wscope|tr_ds|tr_world|refinitiv', schema) and re.search(r'sec|equity|price|div|split|event|action|ident|isin', table):
            rank = (2, 0, schema, table)
        else:
            continue
        candidates.append((rank, row))
    candidates.sort(key=lambda pair: pair[0])
    return [row for _, row in candidates[:32]], len(candidates)


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Protocol already frozen')
    for folder in [PRIOR, ROOT/'research/p424-holdings-20261122-v1']:
        for name, checksum in read(folder/'artifact-manifest.json').items():
            if digest((folder/name).read_bytes()) != checksum:
                raise ValueError('Changed prior evidence')
    plan = read(PRIOR/'next-capture-plan.json')
    if digest((PRIOR/'public-identifier-demand.json').read_bytes()) != plan['source_demand_sha256']:
        raise ValueError('Changed identifier demand')
    names = [
        'research/p424-stock-sources-20261122-v1/'+n for n in
        ['artifact-manifest.json', 'protocol.json', 'assessment.json', 'public-identifier-demand.json', 'next-capture-plan.json']
    ] + ['research/p424-holdings-20261122-v1/'+n for n in ['artifact-manifest.json', 'protocol.json', 'capture.json']]
    names += ['scripts/'+n for n in ['capture_p424_identity_v2.py', 'capture_p424_identity.py', 'audit_p424_identity_capture.py', 'setup_wrds_access.py',
        'audit_p424_stock_sources.py', 'audit_holdings_identity.py', 'audit_p424_filings.py', 'extend_p424_holdings.py']]
    names.append('src/systematic_trading/research/strategy_assets.json')
    names += ['research/p424-identity-capture-20261122-v1/'+n for n in ['artifact-manifest.json','protocol.json','capture.json']]
    for name, checksum in read(ROOT/'research/p424-identity-capture-20261122-v1/artifact-manifest.json').items():
        if digest((ROOT/'research/p424-identity-capture-20261122-v1'/name).read_bytes()) != checksum:
            raise ValueError('Changed prior capture attempt')
    p = dict(id=OUT.name, frozen_at=now(), capture_runner='scripts/capture_p424_identity_v2.py',
        predecessor='research/p424-identity-capture-20261122-v1',
        revision_reason='Operator restored local login; same cohort, dates, SQL and bounds; retain failed attempt unchanged.', input_hashes={n:digest((ROOT/n).read_bytes()) for n in names},
        preparation_window=plan['preparation_window'],
        identity_query=dict(sql=plan['first_capture']['sql'], chunk_size=100, max_rows=20000, statement_timeout_seconds=90),
        metadata=dict(schemas_sql=SCHEMAS, tables_sql=TABLES, columns_sql=COLUMNS,
            schema_pattern=SCHEMA_PATTERN, explicit_schema='crsp_a_stock', max_schemas=2000,
            max_candidate_schemas=100, max_tables=10000, max_column_tables=32, max_columns_per_table=500,
            max_queries=108, global_table_priority=GLOBAL_PRIORITY, selection='Pinned runner selected_tables function',
            constant_read_probe='SELECT 1 AS row_present FROM <safely quoted observed schema.table> LIMIT 1',
            limits='Metadata discovery is bounded and provider-pattern scoped; absence is not a universal entitlement conclusion.'),
        source_release=None, read_only=True, tls='verify-full', historical_availability_certified=False,
        runtime_publication=False, strategy_authority=False,
        reuse_reviews=dict(identity='Asset search identity returned no provider; reuse frozen checksum and dated-interval inspection helpers; no runtime asset created.',
            prices_adjusted_v1=dict(sha256='95820f8d59b4b1a0dde448f7d99f1956d29a1a2fe1cd91144b4a28516ab6b17c', decision='Existing governed provider remains the later publication path; no price reads or changes here.'),
            wrds='Reuse read-only verify-full setup helper and retained local archive convention.'),
        rules=['No price or corporate-action rows in this capture; catalog metadata and dated identities only.',
               'All WRDS payloads, failed receipts, SQL, parameters, schema/OIDs and compressed/decoded hashes retained locally.',
               'No retries, ticker joins, current-header substitutions, price backtests or Git export of licensed rows.',
               'N+1 row sentinel: preserve payload and stop on overflow; independently failed queries remain explicit gaps.',
               'Dated identities are source diagnostics, not certified historical availability or listing/currency qualification.',
               'Reuse existing source readers/checksum/dated-match helpers; register no new asset or shared runtime pipeline.'])
    verify_inputs(p)
    save(OUT/'protocol.json', p)
    print('Frozen 40 identity chunks and bounded metadata discovery; no prices.')


class RowBoundExceeded(ValueError):
    pass


def capture():
    if (OUT/'capture.json').exists():
        raise FileExistsError('Capture already recorded; use a new version for another capture')
    p = read(OUT/'protocol.json')
    keys = verify_inputs(p)
    root = ARCHIVES / ('p424-identities-'+datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ'))
    root.mkdir(parents=True, exist_ok=False)
    files = [Path(__file__), ROOT/'scripts/setup_wrds_access.py', OUT/'protocol.json', PRIOR/'public-identifier-demand.json']
    for path in files:
        (root/path.name).write_bytes(path.read_bytes())
    m = dict(status='in_progress', started_at=now(), files={f.name:digest(f.read_bytes()) for f in files},
        protocol_sha256=digest((OUT/'protocol.json').read_bytes()), source_release=None,
        read_only=True, tls='verify-full', historical_availability_certified=False, queries=[])

    def persist():
        save(root/'manifest.json', m)

    def extract(conn, name, sql, params, limit):
        if len(m['queries']) >= p['metadata']['max_queries']:
            raise RowBoundExceeded('Frozen query count exceeded')
        q = dict(name=name, query=sql, parameters=params, max_rows=limit, started_at=now(), status='in_progress')
        m['queries'].append(q)
        persist()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                cols, oids = [c.name for c in cur.description], [c.type_code for c in cur.description]
                rows = cur.fetchmany(limit+1)
            raw = json.dumps(dict(columns=cols, postgres_type_oids=oids, rows=rows), default=str, allow_nan=False).encode()
            target = root/(name+'.json.gz')
            target.write_bytes(gzip.compress(raw, mtime=0))
            q.update(path=target.name, sha256=digest(target.read_bytes()), response_sha256=digest(raw),
                rows=len(rows), captured_at=now(), status='captured' if len(rows)<=limit else 'row_bound_exceeded')
            persist()
            print(name, len(rows), q['status'], flush=True)
            if len(rows)>limit:
                raise RowBoundExceeded('Frozen row bound exceeded')
            return [dict(zip(cols, r, strict=True)) for r in rows]
        except RowBoundExceeded:
            raise
        except Exception as error:
            q.update(status='failed', error_type=type(error).__name__, sqlstate=getattr(error, 'sqlstate', None), ended_at=now())
            persist()
            print(name, 'failed', q['error_type'], q['sqlstate'], flush=True)
            return None

    persist()
    tunnel = None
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
            state = extract(conn, 'connection', "SELECT current_setting('transaction_read_only') AS read_only, current_setting('statement_timeout') AS statement_timeout", None, 1)
            if not state or state[0] != dict(read_only='on', statement_timeout='90s'):
                raise ValueError('Read-only/timeout guard failed')
            schemas = extract(conn, 'metadata-schemas', SCHEMAS, None, 2000)
            if schemas is not None:
                chosen = sorted(r['schema'] for r in schemas if r['schema']=='crsp_a_stock' or re.search(SCHEMA_PATTERN, r['schema']))
                if len(chosen)>100:
                    raise RowBoundExceeded('Candidate schema bound exceeded')
                m['candidate_schemas'] = chosen
                tables = extract(conn, 'metadata-tables', TABLES, [chosen], 10000)
                if tables is not None:
                    selected, candidate_count = selected_tables(tables)
                    m['column_candidate_count'] = candidate_count
                    m['selected_tables'] = [[r['schema'], r['relation']] for r in selected]
                    persist()
                    from psycopg import sql as pgsql
                    for i, row in enumerate(selected):
                        params = [row['schema'], row['relation']]
                        extract(conn, f'metadata-columns-{i:02d}', COLUMNS, params, 500)
                        probe = pgsql.SQL('SELECT 1 AS row_present FROM {}.{} LIMIT 1').format(
                            pgsql.Identifier(row['schema']), pgsql.Identifier(row['relation'])).as_string(conn)
                        extract(conn, f'metadata-read-{i:02d}', probe, None, 1)
            start, end = p['preparation_window']
            for offset in range(0, len(keys), 100):
                extract(conn, f'identity-{offset:04d}', p['identity_query']['sql'], [keys[offset:offset+100], end, start], 20000)
        m.update(status='captured_with_gaps' if any(q['status']!='captured' for q in m['queries']) else 'captured_pending_qualification', completed_at=now())
    except Exception as error:
        m.update(status='incomplete', error_type=type(error).__name__, sqlstate=getattr(error, 'sqlstate', None), ended_at=now())
        print('Capture stopped:', m['error_type'], m['sqlstate'], flush=True)
    finally:
        if tunnel:
            tunnel.close()
        persist()
        save(OUT/'capture.json', dict(archive=str(root), manifest_sha256=digest((root/'manifest.json').read_bytes()),
            protocol_sha256=m['protocol_sha256'], runner_sha256=digest(Path(__file__).read_bytes()), status=m['status']))
    print(m['status'], str(root), flush=True)
    if m['status']=='incomplete':
        raise SystemExit(1)


def audit():
    import audit_p424_identity_capture as qualifier
    qualifier.OUT = OUT
    qualifier.audit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['freeze', 'capture', 'audit'])
    args = parser.parse_args()
    {'freeze':freeze, 'capture':capture, 'audit':audit}[args.stage]()
