"""Bounded public filing discovery/capture for mixed-fund economic exposure.

No portfolio fitting, provider-price reads, or application publication occurs.
Raw sources remain separately hashed; normalize only after identity checks.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import gzip
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import qualify_p424_filings as acquisition
from qualify_p424_filings import digest, read, save

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'research/macro-budget-duration-20261202-v1'
ARCHIVE = ROOT/'var/research/macro-group-source-20261202-v1'
FUNDS = {'DBC':1328237, 'DBA':1383082}
THROUGH = '2026-11-30'


def source(key, url):
    acquisition.SOURCES=ARCHIVE
    raw,receipt=acquisition.source(key,url)
    return raw,dict(body=str((ARCHIVE/(key+'.gz')).relative_to(ROOT)),
        body_sha256=digest((ARCHIVE/(key+'.gz')).read_bytes()),
        receipt=str((ARCHIVE/(key+'.json')).relative_to(ROOT)),
        receipt_sha256=digest((ARCHIVE/(key+'.json')).read_bytes()),metadata=receipt)


def records(table):
    n=len(table['accessionNumber'])
    if any(len(v)!=n for v in table.values()):
        raise ValueError('SEC submissions arrays differ in length')
    return [{key:values[i] for key,values in table.items()} for i in range(n)]


def public_feed(raw, record):
    """A shared trust accession may legitimately have multiple filer rows."""
    candidates=[line for line in raw.decode('latin1').splitlines()
                if line.endswith('/'+record['accession']+'.txt')]
    expected=f"edgar/data/{record['cik']}/{record['accession']}.txt"
    selected=[line for line in candidates if line.split('|')[-1]==expected]
    if len(selected)!=1:
        raise ValueError('Fund CIK/accession absent or duplicated in public feed')
    fields=selected[0].split('|')
    if fields[0]!=str(record['cik']) or fields[2:4]!=[record['filing'],record['filed'].replace('-','')]:
        raise ValueError('Fund public-feed identity/form/date differs')
    return selected[0],candidates


def discover():
    output={};references={}
    for symbol,cik in FUNDS.items():
        url=f'https://data.sec.gov/submissions/CIK{cik:010d}.json'
        raw,ref=source(symbol+'-submissions',url)
        data=json.loads(raw)
        if int(data['cik'])!=cik:
            raise ValueError('SEC company identity mismatch')
        references[symbol]=[ref]
        allrows=records(data['filings']['recent'])
        for old in data['filings'].get('files',[]):
            if old['filingTo']<'2019-01-01' or old['filingFrom']>THROUGH:
                continue
            oldraw,oldref=source(symbol+'-'+old['name'].removesuffix('.json'),
                                'https://data.sec.gov/submissions/'+old['name'])
            references[symbol].append(oldref)
            allrows.extend(records(json.loads(oldraw)))
        selected={}
        for row in allrows:
            if (row['form'] not in ('10-K','10-Q','10-K/A','10-Q/A')
                or not '2019-01-01'<=row.get('reportDate','')<=THROUGH
                or row['filingDate']>THROUGH):
                continue
            accession=row['accessionNumber']
            normalized=dict(symbol=symbol,cik=cik,accession=accession,
                filing=row['form'],filed=row['filingDate'],as_of=row['reportDate'],
                primary_document=row['primaryDocument'],
                submissions_acceptance=row.get('acceptanceDateTime'),
                company_name=data['name'])
            if accession in selected and selected[accession]!=normalized:
                raise ValueError('Conflicting submissions rows')
            selected[accession]=normalized
        output[symbol]=sorted(selected.values(),key=lambda r:(r['as_of'],r['filed'],r['accession']))
        print(symbol,'discovered',len(output[symbol]),'quarter/annual filings',flush=True)
    save(OUT/'commodity-source-inventory.json',dict(created_at=datetime.now(UTC).isoformat(),
        query=dict(ciks=FUNDS,forms=['10-K','10-Q','10-K/A','10-Q/A'],
                   report_from='2019-01-01',filed_through=THROUGH),
        references=references,records=output,source_only=True,portfolio_fitted=False))


def capture(limit=None):
    inventory=read(OUT/'commodity-source-inventory.json')
    rows=[row for group in inventory['records'].values() for row in group]
    if limit:
        # A bounded format pilot, oldest and newest per symbol, not outcomes.
        rows=[group[0] for group in inventory['records'].values()]+[group[-1] for group in inventory['records'].values()]
        rows=rows[:limit]
    failures=[]
    for i,row in enumerate(rows,1):
        accession,day=row['accession'],row['filed']
        base=f"https://www.sec.gov/Archives/edgar/data/{row['cik']}/{accession.replace('-','')}/"
        quarter=(int(day[5:7])-1)//3+1
        urls=dict(document=base+row['primary_document'],index=base+accession+'-index.htm',
            daily=f"https://www.sec.gov/Archives/edgar/daily-index/{day[:4]}/QTR{quarter}/master.{day.replace('-','')}.idx")
        bodies={};references={}
        try:
            for kind,url in urls.items():
                key='daily-'+day if kind=='daily' else accession+'-'+kind
                bodies[kind],references[kind]=source(key,url)
            public,cofilers=public_feed(bodies['daily'],row)
            accepted=re.search(rb'Accepted\s*</div>\s*<div[^>]*>\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})',bodies['index'])
            if accepted is None:
                raise ValueError('Missing acceptance evidence')
            accepted_ny=datetime.strptime(accepted[1].decode(),'%Y-%m-%d %H:%M:%S').replace(tzinfo=ZoneInfo('America/New_York'))
            declared=datetime.fromisoformat(row['submissions_acceptance'].replace('Z','+00:00'))
            if accepted_ny.astimezone(UTC)!=declared.astimezone(UTC) or accepted_ny.date().isoformat()>day:
                raise ValueError('Acceptance timestamp differs across sources')
            if row['primary_document'].encode() not in bodies['index']:
                raise ValueError('Primary document absent from filing index')
            if b'Invesco' not in bodies['document'] and b'INVESCO' not in bodies['document']:
                raise ValueError('Unexpected commodity fund document')
            save(OUT/'commodity-filings'/(accession+'.json'),dict(record=row,references=references,
                accepted_new_york=accepted[1].decode(),public_date=day,public_daily_index_row=public,
                accession_public_feed_rows=cofilers,
                availability_rule='First session close strictly after public-index date, followed by next execution open; as-of never substitutes for availability.',
                historical_available_at=None,status='captured; not normalized/audited/published'))
            print(i,'/',len(rows),row['symbol'],row['as_of'],row['filing'],'captured',flush=True)
        except Exception as exc:
            failures.append(dict(accession=accession,symbol=row['symbol'],error=type(exc).__name__+': '+str(exc)))
            print(row['symbol'],accession,type(exc).__name__,flush=True)
    save(OUT/'commodity-capture-status.json',dict(completed_at=datetime.now(UTC).isoformat(),
        complete=not failures and limit is None,pilot_limit=limit,attempted=len(rows),failures=failures,
        inventory_sha256=digest((OUT/'commodity-source-inventory.json').read_bytes())))


def verified_document(record):
    ref=record['references']['document']
    body=ROOT/ref['body'];receipt=ROOT/ref['receipt']
    if digest(body.read_bytes())!=ref['body_sha256'] or digest(receipt.read_bytes())!=ref['receipt_sha256']:
        raise ValueError('Changed captured document')
    raw=gzip.decompress(body.read_bytes())
    if digest(raw)!=ref['metadata']['sha256']:
        raise ValueError('Changed decoded document')
    return raw


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['discover','capture'])
    parser.add_argument('--limit',type=int)
    args=parser.parse_args()
    discover() if args.stage=='discover' else capture(args.limit)
