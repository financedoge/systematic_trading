"""Offline source inventory and dated constituent identity gaps; no return calculation."""
import argparse
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from audit_holdings_identity import valid_cusip, valid_isin
from audit_p424_filings import NS, conservative_dates, positions
from extend_p424_holdings import source_bytes, source_urls

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'research/p424-stock-sources-20261122-v1'
HOLDINGS = ROOT / 'research/p424-holdings-20261122-v1'
ARCHIVES = Path('D:/systematic_trading_data/source-archives/wrds')


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True)+'\n', encoding='utf8')


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Already frozen')
    parent = read(HOLDINGS/'artifact-manifest.json')
    for name, expected in parent.items():
        if digest((HOLDINGS/name).read_bytes()) != expected:
            raise ValueError('Changed holdings evidence')
    archive_pins = {str(p): digest(p.read_bytes()) for p in sorted(ARCHIVES.glob('*/manifest.json'))}
    inputs = [HOLDINGS/'artifact-manifest.json', HOLDINGS/'capture.json', HOLDINGS/'protocol.json', HOLDINGS/'assessment.json',
              ROOT/'research/p421-alpha33-pilot-20261108-v2/protocol.json',
              ROOT/'research/p421-alpha33-pilot-20261108-v2/publication.json',
              ROOT/'scripts/audit_holdings_identity.py', ROOT/'scripts/audit_p424_filings.py', ROOT/'scripts/extend_p424_holdings.py',
              ROOT/'src/systematic_trading/research/strategy_assets.json']
    save(OUT/'protocol.json', dict(id=OUT.name, frozen_at=datetime.now(UTC).isoformat(),
        input_hashes={p.relative_to(ROOT).as_posix(): digest(p.read_bytes()) for p in inputs},
        archive_manifests=archive_pins, rules=[
            'Inspect all eight retained WRDS archives; incomplete captures and failed probes are not qualified sources.',
            'Measure every original report across all 29 funds; keep VGK pooled-series diagnostics separate from the existing exclusion.',
            'Re-use checksum helpers. Accept a direct valid CUSIP or consistent US-ISIN embedded CUSIP; foreign ISIN requires an explicit crosswalk.',
            'Require exactly one dated identity at the report date and the same permanent identifier at the conditional decision date. No ticker-only matching.',
            'Source-row spans and identity matches are diagnostics, not price or return admission. No forward filling or return calculation.',
            'Retain all WRDS extracts locally. Output only aggregate counts, fields, dates, hashes and query recipe metadata, never licensed rows.',
            'The target extraction window 2023-08-31 through 2026-11-20 is a preparation envelope, not a selected signal horizon or performance period.'
        ], preparation_window=['2023-08-31','2026-11-20'], runtime_publication=False, strategy_authority=False))


def stock_key(cusip, isins):
    direct = cusip if cusip not in (None, '', 'N/A', 'NA', '000000000', '999999999') else None
    if direct and not valid_cusip(direct):
        return None, 'invalid_cusip'
    actual = set(isins) - {'', 'N/A', 'NA'}
    if any(not valid_isin(v) for v in actual):
        return None, 'invalid_isin'
    if len(actual) > 1:
        return None, 'multiple_isins'
    embedded = {s[2:11] for s in actual if s.startswith('US')}
    if any(not valid_cusip(v) for v in embedded):
        return None, 'invalid_embedded_cusip'
    keys = embedded | ({direct} if direct else set())
    if len(keys) > 1:
        return None, 'conflicting_cusip_and_isin'
    if not keys:
        return None, 'foreign_isin_requires_bridge' if actual else 'missing_identifier'
    return next(iter(keys)), None


def dated_identity(histories, key, day):
    # Exact repeated source records across two extracts are deduplicated, not competing versions.
    matches = {json.dumps(r, sort_keys=True): r for r in histories.get(key, [])
               if r['secinfostartdt'] <= day <= r['secinfoenddt']}
    if len(matches) != 1:
        return None, 'missing_dated_identity' if not matches else 'ambiguous_dated_identity'
    return next(iter(matches.values())), None


def verified_query(folder, query):
    raw_blob = (folder/query['path']).read_bytes()
    raw = gzip.decompress(raw_blob)
    if digest(raw_blob) != query['sha256'] or ('response_sha256' in query and digest(raw) != query['response_sha256']):
        raise ValueError('Changed WRDS source: '+query['name'])
    data = json.loads(raw)
    if len(data['rows']) != query.get('rows', query.get('row_count')):
        raise ValueError('WRDS row-count mismatch')
    if any(len(row) != len(data['columns']) for row in data['rows']):
        raise ValueError('Ragged source row')
    data['_decoded_sha256'] = digest(raw)
    return data


def audit():
    p = read(OUT/'protocol.json')
    for name, expected in p['input_hashes'].items():
        if digest((ROOT/name).read_bytes()) != expected:
            raise ValueError('Changed protocol input: '+name)
    if (OUT/'artifact-manifest.json').exists():
        for name, expected in read(OUT/'artifact-manifest.json').items():
            if digest((OUT/name).read_bytes()) != expected:
                raise ValueError('Changed sealed result')
    archive_results, histories, price_days = [], defaultdict(list), defaultdict(set)
    for path, expected in p['archive_manifests'].items():
        path = Path(path)
        if digest(path.read_bytes()) != expected:
            raise ValueError('Changed archive manifest')
        m = read(path)
        for name, checksum in m.get('files', {}).items():
            if digest((path.parent/name).read_bytes()) != checksum:
                raise ValueError('Changed archive supporting file')
        queries = []
        usable = path.parent.name in {'alpha33-20261107T154857395500Z','pilot-20261107T141349139724Z'}
        for q in m.get('queries', []):
            if not q.get('path'):
                queries.append(dict(name=q['name'], status='no_retained_payload'))
                continue
            data = verified_query(path.parent, q)
            cols = data['columns']
            info = dict(name=q['name'], rows=len(data['rows']), fields=cols, decoded_sha256=data['_decoded_sha256'],
                        decoded_hash_present_in_original_receipt='response_sha256' in q)
            if 'dlycaldt' in cols:
                day_index, id_index = cols.index('dlycaldt'), cols.index('permno')
                dates = {row[day_index] for row in data['rows']}
                info.update(first_date=min(dates) if dates else None, last_date=max(dates) if dates else None,
                            dates=len(dates), securities=len({r[id_index] for r in data['rows']}),
                            has_return_values='dlyret' in cols, has_raw_open_close={'dlyopen','dlyclose'} <= set(cols))
                if usable:
                    for row in data['rows']:
                        price_days[row[id_index]].add(row[day_index])
            if usable and {'cusip9','permno','secinfostartdt','secinfoenddt'} <= set(cols):
                for row in data['rows']:
                    record = dict(zip(cols, row, strict=True))
                    histories[record['cusip9']].append(record)
            queries.append(info)
        archive_results.append(dict(archive=path.parent.name, status=m['status'], manifest_sha256=expected,
                                    source_release=m.get('source_release'), historical_availability_certified=m.get('historical_availability_certified',False), queries=queries))
    captured, holding_protocol = read(HOLDINGS/'capture.json'), read(HOLDINGS/'protocol.json')
    snapshots, all_keys, foreign_isins, exceptions = [], set(), set(), []
    for filing in holding_protocol['filings']:
        if filing['filing'] != 'NPORT-P':
            continue
        key = filing['accession']+'-xml'
        raw = source_bytes(captured['sources'][key], source_urls(filing)[key])
        root = ET.fromstring(raw)
        day = conservative_dates(filing['filed'])['first_eligible_next_open_date']
        counts, weights, unique = Counter(), defaultdict(Decimal), set()
        for line_number, node in enumerate(positions(root), 1):
            conditional = node.find(NS+'assetConditional')
            category = node.findtext(NS+'assetCat') or (conditional.get('assetCat') if conditional is not None else None)
            weight = Decimal(node.findtext(NS+'pctVal'))
            if category != 'EC':
                counts['non_common_equity_lines'] += 1
                weights['non_common_equity_pct_nav'] += weight
                continue
            counts['common_equity_lines'] += 1
            weights['common_equity_pct_nav'] += weight
            ids = [e.get('value','') for e in node.findall(f'{NS}identifiers/{NS}isin')]
            foreign_isins.update(s for s in ids if valid_isin(s) and not s.startswith('US'))
            cusip, error = stock_key(node.findtext(NS+'cusip'), ids)
            if error:
                counts[error] += 1
                weights[error] += weight
                if error != 'foreign_isin_requires_bridge':
                    exceptions.append(dict(symbol=filing['symbol'], as_of=filing['as_of'], accession=filing['accession'],
                        position_line=line_number, name=node.findtext(NS+'name'), cusip=node.findtext(NS+'cusip'),
                        isins=ids, weight_pct_nav=str(weight), reason=error, source='public_SEC_XML'))
                continue
            unique.add(cusip)
            all_keys.add(cusip)
            match, error = dated_identity(histories, cusip, filing['as_of'])
            if error:
                counts[error] += 1
                weights[error] += weight
                continue
            counts['report_date_identity_match'] += 1
            weights['report_date_identity_match'] += weight
            later, error = dated_identity(histories, cusip, day)
            if error or later['permno'] != match['permno']:
                counts['decision_identity_not_confirmed'] += 1
                weights['decision_identity_not_confirmed'] += weight
                continue
            counts['report_and_decision_identity_match'] += 1
            weights['report_and_decision_identity_match'] += weight
            days = price_days.get(match['permno'], set())
            if any(d < day for d in days):
                counts['any_prior_raw_price_row'] += 1
                weights['any_prior_raw_price_row'] += weight
            if p['preparation_window'][0] in days and p['preparation_window'][1] in days:
                counts['preparation_endpoints_present'] += 1
        snapshots.append(dict(symbol=filing['symbol'], as_of=filing['as_of'], accession=filing['accession'],
                              conditional_decision_open=day, pooled_series_only=filing['symbol']=='VGK',
                              counts=dict(counts), weights_pct_nav={k:str(v) for k,v in weights.items()},
                              unique_checksum_valid_cusips=len(unique), qualified_total_return_inputs=0))
    funds = {}
    for symbol in sorted({s['symbol'] for s in snapshots}):
        rows = [s for s in snapshots if s['symbol']==symbol]
        funds[symbol] = dict(snapshots=len(rows), pooled_series_only=symbol=='VGK',
            min_common_equity_pct_nav=str(min(Decimal(r['weights_pct_nav']['common_equity_pct_nav']) for r in rows)),
            min_dated_identity_pct_nav=str(min(Decimal(r['weights_pct_nav'].get('report_and_decision_identity_match','0')) for r in rows)),
            max_dated_identity_pct_nav=str(max(Decimal(r['weights_pct_nav'].get('report_and_decision_identity_match','0')) for r in rows)),
            min_any_prior_raw_price_pct_nav=str(min(Decimal(r['weights_pct_nav'].get('any_prior_raw_price_row','0')) for r in rows)),
            p424_ready=False)
    result = dict(status='source_and_identity_gap_check_complete_no_return_admission', archives=archive_results,
        fund_matrix=funds, snapshots=snapshots, snapshot_count=len(snapshots), unique_checksum_valid_cusips=len(all_keys),
        unique_checksum_valid_foreign_isins=len(foreign_isins), public_identifier_exceptions=exceptions,
        stock_date_min=min(d for ds in price_days.values() for d in ds), stock_date_max=max(d for ds in price_days.values() for d in ds),
        publications=0, backtests=0, licensed_rows_exported=0,
        limits=['Zero qualified total-return inputs means this step admits none, not that every security lacks a provider history.',
                'Dated identity and any prior raw row are upper-bound source diagnostics, not complete return coverage or historical availability.'])
    if (OUT/'artifact-manifest.json').exists():
        if read(OUT/'assessment.json') != result:
            raise ValueError('Sealed replay differs')
        if read(OUT/'public-identifier-demand.json') != dict(cusip9=sorted(all_keys), non_us_isin=sorted(foreign_isins), source='public_SEC_XML_only_not_a_licensed_crosswalk'):
            raise ValueError('Sealed public identifier demand differs')
    else:
        save(OUT/'assessment.json', result)
        save(OUT/'public-identifier-demand.json', dict(cusip9=sorted(all_keys), non_us_isin=sorted(foreign_isins), source='public_SEC_XML_only_not_a_licensed_crosswalk'))
    print('Inspected',len(archive_results),'archives;',len(snapshots),'snapshots;',len(funds),'funds; no licensed rows exported.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['freeze','audit'])
    args = parser.parse_args()
    {'freeze':freeze,'audit':audit}[args.stage]()
