"""Pinned research-only publication and causal reader for SEC key-rate risk.

The published measure is an explicitly non-cancelling USD sensitivity norm,
not effective duration or a directional parallel-yield loss forecast. The
reader consumes only verified published observations, never provider archives.
"""
from __future__ import annotations

import argparse
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PUBLICATION = ROOT/'var/governance/macro-duration-20261202-v1'
NORMALIZATION_VERSION = 'nport-usd-keyrate-norm-v1'
CONTRACT = {
    'asset_id': 'sec-nport-usd-keyrate-risk-v1',
    'normalization_version': NORMALIZATION_VERSION,
    'formula': '100 * sum(abs(reported USD key-rate DV01)) / reported USD NAV',
    'meaning': 'Non-cancelling adverse +/-100bp tenor sensitivity norm; not issuer duration or directional parallel loss.',
    'currency_policy': 'Only vectors whose every reported currency is USD qualify; foreign units unresolved remain missing.',
    'availability': 'End of evidenced public filing date in America/New_York; strictly before decision close.',
    'selection': 'Latest report date publicly available, then latest acceptance timestamp; never backfill an amendment.',
    'max_report_age_days': 180,
    'max_publication_age_days': 120,
    'missingness': 'No backfill, forward fill beyond age gates, FX guess, current-duration substitution or synthetic scalar.',
    'curve_identity': 'USD_reported_fund_rate; SEC currency field does not establish a Treasury/real-yield curve.',
    'cadence': 'Latest observed public filing, historically quarterly; no synthetic monthly observations.',
    'acquisition_public_cutoff': '2026-11-30',
    'monitoring': 'Publication/source hashes, identity/accounting/risk reconciliation, availability, report/publication age, missingness.',
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)+'\n').encode()


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def verify_publication(publication=DEFAULT_PUBLICATION):
    publication = Path(publication)
    manifest_path = publication/'manifest.json'
    manifest = load_json(manifest_path)
    receipt = load_json(publication/'publication-receipt.json')
    if digest(manifest_path.read_bytes()) != receipt['manifest_sha256']:
        raise ValueError('Duration publication manifest hash mismatch')
    if manifest['contract'] != CONTRACT:
        raise ValueError('Duration publication contract differs from pinned reader')
    without_id = {k:v for k,v in manifest.items() if k!='batch_id'}
    if digest(encoded(without_id)) != manifest['batch_id'] or receipt['batch_id']!=manifest['batch_id']:
        raise ValueError('Duration publication batch identity mismatch')
    for name, expected in manifest['files'].items():
        if Path(name).name != name or digest((publication/name).read_bytes()) != expected:
            raise ValueError('Duration publication observation hash mismatch')
    return dict(batch_id=manifest['batch_id'], manifest_sha256=receipt['manifest_sha256'],
        publication=str(publication.resolve()), files=manifest['files'], contract=manifest['contract'],
        audit=manifest['audit'])


def prepare_from_observations(days, symbols, observations):
    """Pure causal alignment; all dates are audited NY session decision closes."""
    days, symbols = [str(d)[:10] for d in days], list(map(str, symbols))
    if len(set(days)) != len(days) or days != sorted(days):
        raise ValueError('Unique chronological decision days required')
    if len(set(symbols)) != len(symbols):
        raise ValueError('Unique instrument symbols required')
    by_symbol = {s:[] for s in symbols}
    for row in observations:
        if row['symbol'] in by_symbol:
            by_symbol[row['symbol']].append(row)
    shape = (len(days),len(symbols))
    ready = np.zeros(shape, dtype=bool)
    norm = np.full(shape, np.nan)
    diagnostics = []
    for i, day in enumerate(days):
        date = datetime.fromisoformat(day).date()
        close = datetime.combine(date,time(16),ZoneInfo('America/New_York')).astimezone(timezone.utc)
        per_symbol = {}
        for j,symbol in enumerate(symbols):
            candidates = [r for r in by_symbol[symbol] if datetime.fromisoformat(r['available_at']) < close]
            if not candidates:
                per_symbol[symbol] = dict(ready=False,reason='no_public_observation')
                continue
            row = max(candidates,key=lambda r:(r['as_of'],r['accepted_new_york'] or r['public_date']+' 23:59:59',r['accession']))
            report_age = (date-datetime.fromisoformat(row['as_of']).date()).days
            public_age = (date-datetime.fromisoformat(row['public_date']).date()).days
            if report_age < 0 or public_age < 0:
                raise ValueError('Future observation passed availability gate')
            reason = row['normalization_reason'] if not row['normalization_ready'] else 'ready'
            if reason=='ready' and report_age>CONTRACT['max_report_age_days']:
                reason = 'report_age_exceeds_180_days'
            if reason=='ready' and public_age>CONTRACT['max_publication_age_days']:
                reason = 'publication_age_exceeds_120_days'
            if reason=='ready':
                value = float(row['stress100bp_norm'])
                if not np.isfinite(value) or value<0:
                    raise ValueError('Qualified duration norm must be finite and nonnegative')
                if row['normalization_version'] != NORMALIZATION_VERSION or not row['monetary_unit_verified']:
                    raise ValueError('Unqualified normalization reached ready array')
                curves = row['curve_stress100bp_norm']
                if set(curves)!={'USD_reported_fund_rate'} or abs(sum(map(float,curves.values()))-value)>1e-12:
                    raise ValueError('Curve norm fails exact scalar reconciliation')
                ready[i,j], norm[i,j] = True,value
            per_symbol[symbol] = dict(ready=bool(ready[i,j]),reason=reason,accession=row['accession'],
                as_of=row['as_of'], public_date=row['public_date'], available_at=row['available_at'],
                report_age_days=report_age,publication_age_days=public_age,
                stress100bp_norm=float(norm[i,j]) if ready[i,j] else None,
                source_sha256=row['source_sha256'],normalization_version=row['normalization_version'],
                monetary_unit_verified=row['monetary_unit_verified'],
                curve_stress100bp_norm=row['curve_stress100bp_norm'] if ready[i,j] else {})
        diagnostics.append(dict(day=day,per_symbol=per_symbol))
    return dict(ready=ready,stress100bp_norm=norm,
        curve_stress100bp_norm={'USD_reported_fund_rate':norm.copy()},diagnostics=diagnostics)


def prepare_duration(days, symbols, publication=DEFAULT_PUBLICATION):
    verified = verify_publication(publication)
    rows = json.loads(gzip.decompress((Path(publication)/'observations.json.gz').read_bytes()))
    result = prepare_from_observations(days,symbols,rows)
    result['publication'] = verified
    return result


def publish(publication=DEFAULT_PUBLICATION, dry_run=False):
    """Audit source identity/accounting/risk/timing, then publish immutable rows."""
    import probe_macro_duration_sources as probe
    publication = Path(publication)
    if publication.exists():
        raise FileExistsError('Immutable duration publication already exists; use a new version')
    inventory = load_json(probe.OUT/'inventory.json')
    current_path = probe.OUT/'current-inventory.json'
    if current_path.exists():
        inventory['records'].extend(load_json(current_path)['records'])
    indexed = {r['accession']:r for r in inventory['records']}
    if len(indexed)!=len(inventory['records']):
        raise ValueError('Duplicated filing inventory accession')
    if any(r['filed']>CONTRACT['acquisition_public_cutoff'] for r in indexed.values()):
        raise ValueError('Filing exceeds predeclared study public cutoff')
    observations, audit_errors = [], []
    for path in sorted((probe.OUT/'filings').glob('*.json')):
        item = load_json(path)
        record = item['record']
        expected = indexed[record['accession']]
        for key in ('symbol','cik','series','as_of','filed','nav','filing'):
            if record[key] != expected[key]:
                raise ValueError('Filing/SEC bulk identity conflict '+record['accession'])
        bodies = {}
        for kind,ref in item['references'].items():
            for field,hash_field in (('body','body_sha256'),('receipt','receipt_sha256')):
                if digest((ROOT/ref[field]).read_bytes()) != ref[hash_field]:
                    raise ValueError('Source evidence hash changed')
            bodies[kind] = gzip.decompress((ROOT/ref['body']).read_bytes())
            meta = load_json(ROOT/ref['receipt'])
            if digest(bodies[kind]) != meta['sha256'] or len(bodies[kind]) != meta['bytes']:
                raise ValueError('Decoded source checksum/length conflict')
        xml = ET.fromstring(bodies['xml'])
        info = xml.find(probe.NS+'formData/'+probe.NS+'genInfo')
        fund = xml.find(probe.NS+'formData/'+probe.NS+'fundInfo')
        if (int(info.findtext(probe.NS+'regCik'))!=record['cik'] or info.findtext(probe.NS+'seriesId')!=record['series']
                or info.findtext(probe.NS+'repPdDate')!=record['as_of']):
            raise ValueError('Source XML identity conflict')
        nav = Decimal(fund.findtext(probe.NS+'netAssets'))
        if abs(nav-Decimal(expected['nav']))>Decimal('.02') or abs(nav-(Decimal(fund.findtext(probe.NS+'totAssets'))-Decimal(fund.findtext(probe.NS+'totLiabs'))))>Decimal('.02'):
            raise ValueError('Source XML accounting conflict')
        rebuilt = dict(item,net_assets_usd=str(nav),risk_nodes={child.tag.removeprefix(probe.NS):ET.tostring(child,encoding='unicode') for child in fund if 'curmetric' in child.tag.lower()})
        accepted = re.search(rb'Accepted\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})',bodies['index'])
        if accepted is None or accepted[1].decode()!=item['accepted_new_york']:
            raise ValueError('Acceptance evidence conflict')
        if accepted[1].decode()[:10]>record['filed']:
            raise ValueError('Acceptance occurs after evidenced public filing day')
        public_kind = 'daily' if 'daily' in bodies else 'quarterly'
        lines = [line for line in bodies[public_kind].decode('latin1').splitlines() if line.endswith('/'+record['accession']+'.txt')]
        if len(lines)!=1:
            raise ValueError('Public index accession absent/ambiguous')
        fields = lines[0].split('|')
        if fields[0]!=str(record['cik']) or fields[2]!=record['filing'] or fields[3].replace('-','')!=record['filed'].replace('-','') or item['public_date']!=record['filed']:
            raise ValueError('Public index/date identity conflict')
        row = probe.normalize_filing(rebuilt)
        # Independent official bulk table must match every XML risk value.
        raw = row['raw_signed_risk_by_currency_tenor']
        if expected.get('discovery')!='official_filing_index_after_latest_bulk' and set(raw)!={r['CURRENCY_CODE'] for r in expected['interest_rate_rows']}:
            raise ValueError('XML/bulk risk currency set conflict')
        for bulk in expected['interest_rate_rows']:
            for key,suffix in (('intrstRtRiskdv01','DV01'),('intrstRtRiskdv100','DV100')):
                for tenor,col in zip(probe.TENORS,('3MON','1YR','5YR','10YR','30YR'),strict=True):
                    if abs(Decimal(raw[bulk['CURRENCY_CODE']][key][tenor])-Decimal(bulk[f'INTRST_RATE_CHANGE_{col}_{suffix}']))>Decimal('.005'):
                        raise ValueError('XML/bulk risk value conflict')
        end = datetime.combine(datetime.fromisoformat(row['public_date']).date()+timedelta(days=1),time.min,ZoneInfo('America/New_York'))-timedelta(microseconds=1)
        row.update(available_at=end.astimezone(timezone.utc).isoformat(),
            normalization_version=NORMALIZATION_VERSION,monetary_unit_verified=row['normalization_ready'],
            curve_stress100bp_norm={'USD_reported_fund_rate':row['stress100bp_norm']} if row['normalization_ready'] else {},
            instrument_rate_identity='inflation_linked' if row['symbol']=='TIP' else 'nominal_or_mixed',
            source_sha256=digest(bodies['xml']),filing_form=record['filing'],
            validation_basis='Original XML, accounting, identity, filing index and public dissemination index; bulk cross-check unavailable after latest quarter.'
                if expected.get('discovery')=='official_filing_index_after_latest_bulk' else 'Original XML and independent SEC bulk extraction reconcile; identity/accounting/public-index/acceptance checks pass.')
        row['curves'] = CONTRACT['curve_identity']
        observations.append(row)
    # A known newer filing can never be omitted and silently expose an old ready row.
    captured_ids = {r['accession'] for r in observations}
    inventory_hash = digest((probe.OUT/'inventory.json').read_bytes())
    for accession,record in indexed.items():
        if accession in captured_ids:
            continue
        day = record['filed']
        end = datetime.combine(datetime.fromisoformat(day).date()+timedelta(days=1),time.min,ZoneInfo('America/New_York'))-timedelta(microseconds=1)
        observations.append(dict(symbol=record['symbol'],accession=accession,as_of=record['as_of'],
            public_date=day,available_at=end.astimezone(timezone.utc).isoformat(),
            accepted_new_york=None,acceptance_time_verified=False,
            normalization_ready=False,normalization_reason='known_filing_source_unavailable_or_units_unqualified',
            monetary_unit_verified=False,stress100bp_norm=None,curve_stress100bp_norm={},
            normalization_version=NORMALIZATION_VERSION,source_sha256=inventory_hash,
            net_assets_usd=record['nav'],filing_form=record['filing'],raw_sec_bulk_risk_rows=record['interest_rate_rows'],
            source_kind='verified_SEC_bulk_inventory_only_no_risk_admission',
            validation_basis='Conservative unavailable marker from known public filing inventory; synthetic end-of-day ordering is only for blocking stale fallback, never risk readiness.'))
    observations.sort(key=lambda r:(r['public_date'],r['symbol'],r['accession']))
    audit = dict(expected_source_filings=len(indexed),published_filings=len(observations),
        captured_filings=len(captured_ids),unavailable_markers=len(indexed)-len(captured_ids),
        qualified_usd_filings=sum(r['normalization_ready'] for r in observations),
        by_symbol={s:dict(published=sum(r['symbol']==s for r in observations),
            captured=sum(r['symbol']==s and r['accession'] in captured_ids for r in observations),
            qualified=sum(r['symbol']==s and r['normalization_ready'] for r in observations),
            expected=sum(r['symbol']==s for r in indexed.values())) for s in probe.SYMBOLS},
        errors=audit_errors,checks=['exact source hashes','SEC series and CIK identity','USD NAV balance','XML versus bulk all tenors','independent public index date','original acceptance timestamp'],
        source_inventory_sha256=inventory_hash,
        current_inventory_sha256=digest(current_path.read_bytes()) if current_path.exists() else None,
        limitation='Bulk inventory ends 2026Q3, supplemented by seven verified August2026 reports public in October. Every known unavailable or unqualified filing is explicit. Current supported fund cohort is not a historical security master.')
    if dry_run:
        print(json.dumps(audit,indent=2))
        return audit
    body = gzip.compress(encoded(observations),mtime=0)
    manifest = dict(contract=CONTRACT,files={'observations.json.gz':digest(body)},audit=audit,
        producer_sha256=digest(Path(__file__).read_bytes()),
        source_pipeline_sha256={name:digest((ROOT/name).read_bytes()) for name in (
            'scripts/probe_macro_duration_sources.py','scripts/qualify_p424_filings.py','scripts/acquire_p421_quarter.py')},
        source_inventory_reference=str((probe.OUT/'inventory.json').relative_to(ROOT)))
    manifest['batch_id'] = digest(encoded(manifest))
    publication.mkdir(parents=True)
    (publication/'observations.json.gz').write_bytes(body)
    (publication/'manifest.json').write_bytes(encoded(manifest))
    receipt = dict(manifest_sha256=digest(encoded(manifest)),batch_id=manifest['batch_id'],
        published_at=datetime.now(timezone.utc).isoformat(),status='audited-published-research-only',
        acquisition_public_cutoff=CONTRACT['acquisition_public_cutoff'])
    (publication/'publication-receipt.json').write_bytes(encoded(receipt))
    print(json.dumps(verify_publication(publication),indent=2))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['publish','verify','audit'])
    parser.add_argument('--publication',type=Path,default=DEFAULT_PUBLICATION)
    args = parser.parse_args()
    if args.stage in ('publish','audit'):
        publish(args.publication,dry_run=args.stage=='audit')
    else:
        print(json.dumps(verify_publication(args.publication),indent=2))
