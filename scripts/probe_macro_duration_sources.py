"""Bounded SEC duration source feasibility, without publication or portfolio fits.

Reuses retained SEC registry/bulk indexes by verified reference. New public XML,
index and dissemination captures use the existing provenance-preserving reader
in a new source archive. No prior research or runtime source is changed.
"""
from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from decimal import Decimal
import gzip
import io
from pathlib import Path
import re
import struct
from xml.etree import ElementTree as ET
import zlib
import requests

import qualify_p424_filings as acquisition
import acquire_p421_quarter as bulk_acquisition
from qualify_p424_filings import digest, feed_line, read, save

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'research/macro-duration-feasibility-20261202-v1'
ARCHIVE = ROOT/'var/research/macro-duration-source-20261202-v1'
PRIOR = ROOT/'var/research/p421-quarter-20261104-v1'
SYMBOLS = ('IEF', 'TLT', 'SHY', 'TIP', 'AGG', 'MBB', 'HYG', 'LQD', 'EMB', 'LEMB', 'IBND', 'IGOV')
NS = '{http://www.sec.gov/edgar/nport}'
TENORS = ('period3Mon', 'period1Yr', 'period5Yr', 'period10Yr', 'period30Yr')


def verified(folder, key, url=None):
    body, receipt = folder/(key+'.gz'), folder/(key+'.json')
    metadata = read(receipt)
    raw = gzip.decompress(body.read_bytes())
    if digest(raw) != metadata['sha256'] or len(raw) != metadata['bytes']:
        raise ValueError('Changed retained source '+key)
    if url is not None and metadata['url'] != url:
        raise ValueError('Retained URL differs '+key)
    reference = dict(body=str(body.relative_to(ROOT)), body_sha256=digest(body.read_bytes()),
        receipt=str(receipt.relative_to(ROOT)), receipt_sha256=digest(receipt.read_bytes()),
        metadata=metadata)
    return raw, reference


def complete_members(raw):
    """Read only complete CRC-checked members from a retained ZIP prefix."""
    offset, found = 0, {}
    while offset+30 <= len(raw):
        sig, _, flags, method, _, _, crc, size, full, nl, el = struct.unpack_from('<4s5H3I2H', raw, offset)
        if sig != b'PK\x03\x04':
            break
        if flags & 8 or method != 8:
            raise ValueError('Unsupported ZIP member contract')
        name = raw[offset+30:offset+30+nl].decode()
        start = offset+30+nl+el
        offset = start+size
        if offset > len(raw):
            break
        data = zlib.decompress(raw[start:offset], -15)
        if len(data) != full or zlib.crc32(data) != crc:
            raise ValueError('Corrupt ZIP member '+name)
        found[name] = data
    return found


def rows(raw, delimiter='\t'):
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), delimiter=delimiter))


def inventory():
    registry, registry_reference = verified(PRIOR, 'registry')
    funds = {}
    for row in rows(registry, ','):
        symbol = row['Class Ticker'].strip()
        if symbol in SYMBOLS:
            if symbol in funds:
                raise ValueError('Ambiguous SEC share-class ticker')
            funds[symbol] = dict(cik=int(row['CIK Number']), series=row['Series ID'],
                share_class=row['Class ID'], name=row['Series Name'], file=row['Reporting File Number'])
    if set(funds) != set(SYMBOLS):
        raise ValueError('Incomplete bond ETF identity inventory')
    lookup = {(v['cik'], v['series']):s for s,v in funds.items()}
    sources, records = [], {}
    prefixes = [*PRIOR.glob('zip-*.json'), *ARCHIVE.glob('zip-*.json')]
    quarters = sorted({p.stem.split('-')[1] for p in prefixes})
    for quarter in quarters:
        choices = sorted((p for p in prefixes if p.stem.split('-')[1]==quarter),
            key=lambda p:int(p.stem.rsplit('-', 1)[1]))
        raw, reference = verified(choices[-1].parent, choices[-1].stem)
        members = complete_members(raw)
        tables = {name:rows(members[name]) for name in ('SUBMISSION.tsv', 'REGISTRANT.tsv',
            'FUND_REPORTED_INFO.tsv')}
        submission = {r['ACCESSION_NUMBER']:r for r in tables['SUBMISSION.tsv']}
        registrant = {r['ACCESSION_NUMBER']:r for r in tables['REGISTRANT.tsv']}
        risk = rows(members['INTEREST_RATE_RISK.tsv']) if 'INTEREST_RATE_RISK.tsv' in members else []
        sources.append(dict(quarter=quarter, reference=reference,
            member_hashes={k:digest(v) for k,v in members.items() if k in tables or k=='INTEREST_RATE_RISK.tsv'},
            interest_rate_table_complete=bool(risk)))
        for portfolio in tables['FUND_REPORTED_INFO.tsv']:
            accession = portfolio['ACCESSION_NUMBER']
            entity = registrant[accession]
            symbol = lookup.get((int(entity['CIK']), portfolio['SERIES_ID']))
            if symbol is None:
                continue
            sub = submission[accession]
            parse = lambda value:datetime.strptime(value, '%d-%b-%Y').date().isoformat()
            item = dict(symbol=symbol, accession=accession, cik=int(entity['CIK']),
                series=portfolio['SERIES_ID'], share_class=funds[symbol]['share_class'],
                as_of=parse(sub['REPORT_DATE']), filed=parse(sub['FILING_DATE']),
                filing=sub['SUB_TYPE'], nav=portfolio['NET_ASSETS'],
                interest_rate_rows=[r for r in risk if r['ACCESSION_NUMBER']==accession],
                releases=[quarter])
            if accession in records:
                old = records[accession]
                if any(item[k] != old[k] for k in ('symbol','series','as_of','filed','nav','filing')):
                    raise ValueError('Conflicting retained filing metadata')
                old['releases'].append(quarter)
                if item['interest_rate_rows']:
                    if old['interest_rate_rows'] and old['interest_rate_rows'] != item['interest_rate_rows']:
                        raise ValueError('Conflicting cross-release rate-risk rows')
                    old['interest_rate_rows'] = item['interest_rate_rows']
            else:
                records[accession] = item
    result = dict(status='source feasibility only; not audited published research inputs',
        funds=funds, registry_reference=registry_reference, retained_sources=sources,
        records=sorted(records.values(), key=lambda r:(r['as_of'],r['symbol'],r['filed'],r['accession'])),
        existing_duration_asset_search={}, no_strategy_or_price_calculation=True)
    save(OUT/'inventory.json', result)
    print('Inventoried', len(records), 'bond filings; complete bulk DV01 rows for',
        sum(bool(r['interest_rate_rows']) for r in records.values()), 'from retained evidence.', flush=True)
    return result


def source(key, url):
    for folder in (ARCHIVE, PRIOR):
        if (folder/(key+'.json')).exists():
            return verified(folder, key, url)
    acquisition.SOURCES = ARCHIVE
    acquisition.source(key, url)
    return verified(ARCHIVE, key, url)


def early_prefixes(quarters):
    """Bounded official metadata/risk prefixes, not full 200–700 MB ZIPs."""
    bulk_acquisition.CACHE = ARCHIVE
    for quarter in quarters:
        if quarter not in ('2019q4', '2020q1'):
            raise ValueError('Feasibility probe permits only two early releases')
        url = f'https://www.sec.gov/files/dera/data/form-n-port-data-sets/{quarter}_nport.zip'
        raw, _ = bulk_acquisition.source('zip-'+quarter+'-8000000', url, 8000000)
        member_names = complete_members(raw)
        if not {'SUBMISSION.tsv','REGISTRANT.tsv','FUND_REPORTED_INFO.tsv','INTEREST_RATE_RISK.tsv'} <= member_names.keys():
            raise ValueError('Required early metadata/risk tables not complete in bounded prefix')
        print(quarter,'metadata/risk prefix verified',flush=True)


def history_prefixes():
    """Bounded 28-release discovery, reusing adequate retained prefixes in place."""
    bulk_acquisition.CACHE = ARCHIVE
    quarters = ['2019q4']+[f'{year}q{q}' for year in range(2020,2027)
        for q in range(1,5) if year < 2026 or q <= 3]
    status = {}
    for quarter in quarters:
        retained = sorted([*PRIOR.glob('zip-'+quarter+'-*.json'),
            *ARCHIVE.glob('zip-'+quarter+'-*.json')], key=lambda p:int(p.stem.rsplit('-',1)[1]))
        if retained:
            raw, reference = verified(retained[-1].parent, retained[-1].stem)
            if 'INTEREST_RATE_RISK.tsv' in complete_members(raw):
                status[quarter] = dict(ready=True, reference=reference, reused=True)
                continue
        url = f'https://www.sec.gov/files/dera/data/form-n-port-data-sets/{quarter}_nport.zip'
        try:
            for size in (4500000,8000000):
                raw, _ = bulk_acquisition.source(f'zip-{quarter}-{size}', url, size)
                if 'INTEREST_RATE_RISK.tsv' in complete_members(raw):
                    break
            else:
                raise ValueError('Risk table exceeds bounded prefix')
            _, reference = verified(ARCHIVE, f'zip-{quarter}-{size}')
            status[quarter] = dict(ready=True, reference=reference, reused=False)
            print(quarter,'verified duration metadata',flush=True)
        except (requests.RequestException, ValueError) as exc:
            status[quarter] = dict(ready=False, url=url, error=str(exc))
            print(quarter,type(exc).__name__,flush=True)
            if getattr(getattr(exc,'response',None),'status_code',None) in (403,429):
                save(OUT/'history-prefix-status.json',status)
                raise
        save(OUT/'history-prefix-status.json',status)
    save(OUT/'history-prefix-status.json',status)


def capture(symbols, all_history=False, records_override=None):
    data = read(OUT/'inventory.json')
    captured = {}
    records = []
    for symbol in symbols:
        if symbol not in SYMBOLS:
            raise ValueError('Symbol outside frozen bond source cohort')
        candidates = [r for r in data['records'] if r['symbol']==symbol and r['filing']=='NPORT-P']
        if all_history:
            candidates = [r for r in data['records'] if r['symbol']==symbol]
        records.extend(candidates if all_history else [min(candidates, key=lambda r:(r['filed'],r['accession']))])
    if records_override is not None:
        records = records_override
    # Fetch each shared public-day index once before parallel per-filing captures.
    public_evidence = {}
    for day in sorted({r['filed'] for r in records}):
        quarter = (int(day[5:7])-1)//3+1
        url = f"https://www.sec.gov/Archives/edgar/daily-index/{day[:4]}/QTR{quarter}/master.{day.replace('-', '')}.idx"
        try:
            public_evidence[day] = ('daily', *source('daily-'+day, url))
        except requests.HTTPError as exc:
            if exc.response.status_code not in (403,404):
                raise
            # Independent official quarterly index has exact accession and filing date.
            url = f'https://www.sec.gov/Archives/edgar/full-index/{day[:4]}/QTR{quarter}/master.idx'
            public_evidence[day] = ('quarterly', *source(f'quarterly-{day[:4]}q{quarter}', url))
        print('Public date index verified',day,flush=True)
    def one(record):
        symbol = record['symbol']
        accession, day = record['accession'], record['filed']
        base = f"https://www.sec.gov/Archives/edgar/data/{record['cik']}/{accession.replace('-', '')}/"
        urls = {'xml':base+'primary_doc.xml', 'index':base+accession+'-index.htm'}
        bodies, references = {}, {}
        for kind,url in urls.items():
            key = 'daily-'+day if kind=='daily' else accession+'-'+kind
            try:
                bodies[kind], references[kind] = source(key, url)
            except requests.HTTPError as exc:
                if kind!='index' or exc.response.status_code not in (500,502,503,504):
                    raise
                bodies[kind], references[kind] = source(key+'-html',url+'l')
        kind, raw, ref = public_evidence[day]
        references[kind] = ref
        if kind=='daily':
            public_row = feed_line(raw, record)
        else:
            lines = [line for line in raw.decode('latin1').splitlines()
                if line.endswith('/'+record['accession']+'.txt')]
            if len(lines)!=1:
                raise ValueError('Quarterly public accession missing or duplicated')
            fields = lines[0].split('|')
            if (fields[0]!=str(record['cik']) or fields[2]!=record['filing'] or
                    fields[3].replace('-','')!=record['filed'].replace('-','')):
                raise ValueError('Quarterly public identity/form/date mismatch')
            public_row = lines[0]
        accepted = re.search(rb'Accepted\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})', bodies['index'])
        if accepted is None:
            raise ValueError('Missing acceptance evidence')
        root = ET.fromstring(bodies['xml'])
        info = root.find(NS+'formData/'+NS+'genInfo')
        fund = root.find(NS+'formData/'+NS+'fundInfo')
        if (int(info.findtext(NS+'regCik')) != record['cik'] or
                info.findtext(NS+'seriesId') != record['series'] or info.findtext(NS+'repPdDate') != record['as_of']):
            raise ValueError('XML fund/date identity conflict')
        nav = Decimal(fund.findtext(NS+'netAssets'))
        if abs(nav-Decimal(record['nav'])) > Decimal('.02'):
            raise ValueError('XML/bulk NAV mismatch')
        balance = Decimal(fund.findtext(NS+'totAssets'))-Decimal(fund.findtext(NS+'totLiabs'))
        if abs(balance-nav) > Decimal('.02'):
            raise ValueError('Fund accounting does not reconcile')
        risk_nodes = {child.tag.removeprefix(NS):ET.tostring(child,encoding='unicode') for child in fund
            if any(x in child.tag.lower() for x in ('curmetric','risk','dv01','dv100','crditsprd'))}
        notes = [dict(node.attrib) for node in root.iter() if node.tag==NS+'explntrNote']
        item = dict(record=record, references=references, accepted_new_york=accepted[1].decode(),
            public_daily_index_row=public_row, public_date=day, exact_intraday_dissemination=None,
            availability_rule='Use a session close strictly after evidenced public date; no as-of backdating.',
            fund_name=info.findtext(NS+'seriesName'), net_assets_usd=str(nav), risk_nodes=risk_nodes,
            explanatory_notes=notes, holdings_count=len(root.findall(NS+'formData/'+NS+'invstOrSecs/'+NS+'invstOrSec')),
            status='source captured and identity/accounting checked; sensitivity units pending review')
        save(OUT/'filings'/(accession+'.json'), item)
        print(symbol, record['as_of'], 'public',day, 'risk nodes',list(risk_nodes), flush=True)
        return item
    failures = []
    # Three workers plus source's 250ms pause remain below SEC's 10rps ceiling.
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending = {pool.submit(one,r):r for r in records}
        for job in as_completed(pending):
            record = pending[job]
            try:
                item = job.result()
                captured[record['accession']] = item
            except (requests.RequestException,ValueError,OSError,ET.ParseError) as exc:
                failures.append(dict(record=record,error=str(exc)))
                print('Capture unresolved',record['symbol'],record['accession'],str(exc),flush=True)
    save(OUT/'capture-status.json',dict(requested=len(records),complete=len(captured),failures=failures))
    return captured


def current_filings():
    """Seven official October filings discovered after the latest bulk quarter."""
    discovered = {
        'IEF':'0002071691-26-024228','TLT':'0002071691-26-024225',
        'SHY':'0002071691-26-024219','AGG':'0001410368-26-108090',
        'MBB':'0001410368-26-108088','HYG':'0001410368-26-108075',
        'LQD':'0001410368-26-108086',
    }
    data = read(OUT/'inventory.json')
    records = []
    for symbol,accession in discovered.items():
        fund = data['funds'][symbol]
        base = f"https://www.sec.gov/Archives/edgar/data/{fund['cik']}/{accession.replace('-','')}/"
        raw,xml_ref = source(accession+'-xml',base+'primary_doc.xml')
        index,index_ref = source(accession+'-index',base+accession+'-index.htm')
        date = re.search(rb'Filing Date\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2})',index)
        if date is None:
            raise ValueError('Missing current filing-date evidence')
        root = ET.fromstring(raw)
        info = root.find(NS+'formData/'+NS+'genInfo')
        fund_info = root.find(NS+'formData/'+NS+'fundInfo')
        if info.findtext(NS+'seriesId')!=fund['series'] or int(info.findtext(NS+'regCik'))!=fund['cik']:
            raise ValueError('Current source fund identity mismatch')
        records.append(dict(symbol=symbol,accession=accession,cik=fund['cik'],series=fund['series'],
            share_class=fund['share_class'],as_of=info.findtext(NS+'repPdDate'),filed=date[1].decode(),
            filing=root.findtext(NS+'headerData/'+NS+'submissionType'),nav=fund_info.findtext(NS+'netAssets'),
            interest_rate_rows=[],releases=[],discovery='official_filing_index_after_latest_bulk',
            discovery_references={'xml':xml_ref,'index':index_ref}))
    save(OUT/'current-inventory.json',dict(records=records,
        scope='Seven August2026 reports identified on original SEC filing indexes; current bulk unavailable.'))
    return capture(list(discovered),records_override=records)


def normalize_filing(item):
    """A deliberate non-cancelling risk norm; never infer directional signs/FX."""
    nav = Decimal(item['net_assets_usd'])
    if not nav.is_finite() or nav <= 0:
        raise ValueError('Positive finite reported USD NAV is required')
    currencies = {}
    metrics = ET.fromstring(item['risk_nodes']['curMetrics'])
    for row in metrics.findall(NS+'curMetric'):
        currency = row.findtext(NS+'curCd')
        if not currency or currency in currencies:
            raise ValueError('Missing or duplicated risk currency')
        values = {}
        for key in ('intrstRtRiskdv01','intrstRtRiskdv100'):
            node = row.find(NS+key)
            if node is None or set(node.attrib) != set(TENORS):
                raise ValueError('Incomplete reported risk tenor vector')
            vector = {tenor:Decimal(node.attrib[tenor]) for tenor in TENORS}
            if any(not value.is_finite() for value in vector.values()):
                raise ValueError('Nonfinite reported risk')
            values[key] = {tenor:str(value) for tenor,value in vector.items()}
        currencies[currency] = values
    if not currencies:
        raise ValueError('No reported rate-risk metrics')
    qualified = set(currencies)=={'USD'}
    norm = None
    signed = None
    norm100 = None
    if qualified:
        dv01 = [Decimal(value) for value in currencies['USD']['intrstRtRiskdv01'].values()]
        dv100 = [Decimal(value) for value in currencies['USD']['intrstRtRiskdv100'].values()]
        norm = sum(abs(value) for value in dv01)*100/nav
        signed = sum(dv01)*100/nav
        norm100 = sum(abs(value) for value in dv100)/nav
    return dict(symbol=item['record']['symbol'], accession=item['record']['accession'],
        as_of=item['record']['as_of'], public_date=item['public_date'],
        accepted_new_york=item['accepted_new_york'],
        availability_rule=item['availability_rule'], net_assets_usd=str(nav),
        raw_signed_risk_by_currency_tenor=currencies, normalization_ready=qualified,
        normalization_reason='All risk currency codes USD: local versus USD reporting-unit ambiguity collapses.'
            if qualified else 'Foreign reporting monetary units unverified; no conversion or scalar risk used.',
        stress100bp_norm=str(norm) if norm is not None else None,
        signed_dv01_times100_over_nav=str(signed) if signed is not None else None,
        reported_dv100_norm_over_nav=str(norm100) if norm100 is not None else None,
        convention='100*sum(abs(reported USD key-rate DV01))/USD NAV; non-cancelling sensitivity norm, not a directional parallel-shift loss forecast or issuer effective duration.',
        curves='TIP retains inflation-linked real-rate identity; do not equate its yield curve with nominal USD or foreign curves.',
        explanatory_notes=item['explanatory_notes'], source_references=item['references'])


def audit():
    observations = []
    for path in sorted((OUT/'filings').glob('*.json')):
        item = read(path)
        for reference in item['references'].values():
            for field, hash_field in (('body','body_sha256'),('receipt','receipt_sha256')):
                if digest((ROOT/reference[field]).read_bytes()) != reference[hash_field]:
                    raise ValueError('Changed captured filing evidence')
        observations.append(normalize_filing(item))
    save(OUT/'duration-audit.json',dict(status='Source-audited feasibility; not a governed publication or portfolio input.',
        observations=observations,
        normalization='Sign-agnostic non-cancelling risk norm is explicit; foreign monetary units remain missing.',
        publication_gate='Complete chronological captures, amendments, available-at selection and max-age policy require a separate pinned publication.',
        schema_version='nport-key-rate-norm-feasibility-v1'))
    print('Audited',len(observations),'source observations;',sum(r['normalization_ready'] for r in observations),
        'USD vectors normalize; remaining foreign vectors preserved without scalar.',flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['inventory','capture','capture-all','current','early','history','audit'])
    parser.add_argument('--symbols', nargs='+', default=['IEF','TLT','TIP','AGG','MBB'])
    parser.add_argument('--quarters', nargs='+', default=['2019q4','2020q1'])
    args = parser.parse_args()
    if args.stage=='inventory':
        inventory()
    elif args.stage in ('capture','capture-all'):
        capture(args.symbols, all_history=args.stage=='capture-all')
    elif args.stage=='early':
        early_prefixes(args.quarters)
    elif args.stage=='history':
        history_prefixes()
    elif args.stage=='current':
        current_filings()
    else:
        audit()
