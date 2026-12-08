"""Publish model-only warmup arrays from the already audited price batch.

No feature scores, forward returns, model fits, portfolio targets or performance
are calculated. The parent 2020-2026 replay arrays remain immutable references.
"""
from __future__ import annotations

import argparse
from datetime import datetime, date, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import macro_group_exposures as group
import research_macro_budget_duration_v2 as prior
from systematic_trading.live.trading_calendar import is_us_trading_day, us_equity_market_close
from systematic_trading.research.governed_inputs import GovernedInputs

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'research/seven-group-momentum-20261203-v1'
WORK = ROOT/'var/research/seven-group-momentum-20261203-v1'
START, END, REPLAY_DECISION_START = '2012-01-03', '2026-11-30', '2019-12-31'
CONTRACT = dict(version='seven-group-model-warmup-inputs-v1',start=START,end=END,
    purpose='Model-only earlier training panel; exact prior replay/control remains2020-2026.',
    price_basis='Published dividend/split-adjusted OHLC; published raw OHLC/volume for admission.',
    admission='253 consecutive positive finite adjusted OHLC sessions and63 positive finite raw OHLC/volume sessions; '
        'median raw dollars>=5million/minimum>=0.5million; one duplicate representative by median then candidateID.',
    missingness='Missing prelisting/unsupported fields remain NaN; no splice, fill, substitution or common-start truncation.',
    grouping='Same qualified published static mandate conventions and strictly dated AGG/DBC/DBA holdings; no early holdings backfill.',
    overlap='Every parent-overlap price and mapping must match. Admission must match from2019-12-31 onward. '
        'Legitimate earlier admission may differ from the parent artificial initial252-row mask.',
    availability_limit='Reconstructed historical audited prices and current-cohort static mandates are not certified historical dissemination/security-master evidence.',
    sample_claim='Already captured and inspected historical development data; not fresh prospective validation.')


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def write(path,value):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    Path(path).write_text(json.dumps(value,indent=2,sort_keys=True,allow_nan=False)+'\n',encoding='utf8')


def complete(valid,window):
    counts=np.vstack([np.zeros((1,valid.shape[1]),int),valid.cumsum(axis=0)])
    out=np.zeros(valid.shape,bool)
    out[window-1:]=counts[window:]-counts[:-window]==window
    return out


def verify():
    receipt=read(OUT/'model-input-receipt.json')
    if receipt['contract']!=CONTRACT:
        raise ValueError('Model input contract changed')
    for section in ('artifacts','source_pins','parent_pins'):
        for path,expected in receipt[section].items():
            if digest(ROOT/path)!=expected:
                raise ValueError('Model input lineage changed: '+path)
    reader=GovernedInputs(Path(receipt['price_pin']['root']),receipt['price_pin']['batch'])
    for symbol in receipt['symbols']+['URTH']:
        reader.audit(symbol)
        reader.rows(symbol,START,END)
    if reader.used!=receipt['published_price_files']:
        raise ValueError('Published price source inventory changed')
    if group.verify_publication()!=receipt['mapping_publication']:
        raise ValueError('Published mapping changed')
    return receipt


def load_model_inputs():
    receipt=verify()
    return dict(np.load(WORK/'model-inputs.npz',allow_pickle=False)),receipt


def prepare():
    if (OUT/'model-input-receipt.json').exists():
        verify()
        print('Existing immutable model inputs verified; no regeneration.',flush=True)
        return
    prior.verify_inputs()
    prior.verify_targets()
    parent_receipt=prior.parent.verify_inputs()
    parent=dict(np.load(prior.parent.WORK/'inputs.npz',allow_pickle=False))
    qualified=dict(np.load(prior.WORK/'qualified-inputs.npz',allow_pickle=False))
    recipe=read(prior.parent.WORK/'recipe.json')
    metadata=read(recipe['candidate_source'])
    metadata={r['symbol']:r for r in metadata}
    symbols=parent['symbols'].tolist()
    first,last=date.fromisoformat(START),date.fromisoformat(END)
    days=[str(first+timedelta(days=i)) for i in range((last-first).days+1)
        if is_us_trading_day(first+timedelta(days=i))]
    index={d:i for i,d in enumerate(days)}
    reader=GovernedInputs(Path(parent_receipt['price_pin']['root']),parent_receipt['price_pin']['batch'])
    fields=('open','high','low','close','raw_open','raw_high','raw_low','raw_close','raw_volume')
    values={name:np.full((len(days),len(symbols)),np.nan) for name in fields}
    benchmark={f'urth_{name}':np.full(len(days),np.nan) for name in fields}
    inventory={}
    for j,symbol in enumerate([*symbols,'URTH']):
        audit=reader.audit(symbol)
        if audit['status']!='audited_with_limitations':
            raise ValueError('Unsupported published audit status: '+symbol)
        fund=metadata.get(symbol,{'requires_recorder':False})
        if fund.get('requires_recorder',True) and audit.get('research_recorder',{}).get('isin')!=fund['isin']:
            raise ValueError('Published issuer identity mismatch: '+symbol)
        rows=reader.rows(symbol,START,END)
        if not rows or rows[-1]['trade_date']!=END:
            raise ValueError('Published history misses frozen end: '+symbol)
        for row in rows:
            day=row['trade_date']
            if day not in index:
                raise ValueError('Published source is outside supported US calendar: '+day)
            for name in fields:
                source=name if name.startswith('raw_') else 'adjusted_'+name
                raw=row.get(source)
                value=float(raw) if raw is not None else np.nan
                if symbol=='URTH':
                    benchmark['urth_'+name][index[day]]=value
                else:
                    values[name][index[day],j]=value
        inventory[symbol]=dict(first_source=rows[0]['trade_date'],source_rows=len(rows),
            calendar_missing_rows=len(days)-len(rows),audit_status=audit['status'])
    adjusted_ok=np.logical_and.reduce([np.isfinite(values[k])&(values[k]>0) for k in ('open','high','low','close')])
    raw_ok=np.logical_and.reduce([np.isfinite(values[k])&(values[k]>0) for k in fields if k.startswith('raw_')])
    complete253=complete(adjusted_ok,253)
    complete63=complete(raw_ok,63)
    dollars=pd.DataFrame(values['raw_close']*values['raw_volume'])
    median=dollars.rolling(63).median().to_numpy()
    minimum=dollars.rolling(63).min().to_numpy()
    eligible=complete253&complete63&(median>=5_000_000)&(minimum>=500_000)
    admitted=np.zeros_like(eligible)
    for i in range(len(days)):
        duplicates={}
        for j in np.flatnonzero(eligible[i]):
            duplicates.setdefault(metadata[symbols[j]]['duplicate_review_group'],[]).append(j)
        for members in duplicates.values():
            j=min(members,key=lambda k:(-median[i,k],metadata[symbols[k]]['candidate_id']))
            admitted[i,j]=True
    exposures=np.zeros((*admitted.shape,7))
    mapping_ready=np.zeros_like(admitted)
    mapping_audit=[]
    for i,day in enumerate(days):
        d=date.fromisoformat(day)
        close=datetime.combine(d,us_equity_market_close(d),ZoneInfo('America/New_York'))
        exposures[i],mapping_ready[i],provenance=group.resolve_exposures(symbols,close)
        mapping_audit.append(dict(day=day,dated=[r for r in provenance if r['symbol'] in ('AGG','DBC','DBA')]))
    overlap=np.array([index[str(d)] for d in parent['days']])
    for key in fields:
        np.testing.assert_array_equal(values[key][overlap],parent[key])
        np.testing.assert_array_equal(benchmark['urth_'+key][overlap],parent['urth_'+key])
    np.testing.assert_array_equal(exposures[overlap],qualified['exposures'])
    np.testing.assert_array_equal(mapping_ready[overlap],qualified['mapping_ready'])
    parent_active=parent['days']>=REPLAY_DECISION_START
    np.testing.assert_array_equal(admitted[overlap[parent_active]],parent['admitted_at_close'][parent_active])
    mismatch=np.any(admitted[overlap]!=parent['admitted_at_close'],axis=1)
    mismatch_days=parent['days'][mismatch].tolist()
    if any(day>=REPLAY_DECISION_START for day in mismatch_days):
        raise ValueError('Model-only admission drift entered replay period')
    parent_row=np.full(len(days),-1,int)
    parent_row[overlap]=np.arange(len(overlap))
    arrays=dict(values,**benchmark,days=np.array(days),symbols=np.array(symbols),
        admitted_at_close=admitted,complete_feature_history=complete253,complete_raw_activity=complete63,
        median_raw_dollars_63=median,minimum_raw_dollars_63=minimum,
        mapping_ready=mapping_ready,exposures=exposures,parent_row_index=parent_row)
    WORK.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(WORK/'model-inputs.npz',**arrays)
    audit_path=WORK/'model-mapping-audit.json.gz'
    audit_path.write_bytes(gzip.compress(json.dumps(mapping_audit,separators=(',',':'),allow_nan=False).encode(),mtime=0))
    source_paths=[Path(__file__),ROOT/'scripts/macro_group_exposures.py',
        ROOT/'src/systematic_trading/research/governed_inputs.py',ROOT/'src/systematic_trading/live/trading_calendar.py']
    parent_paths=[prior.parent.WORK/'inputs.npz',prior.parent.WORK/'recipe.json',
        prior.WORK/'qualified-inputs.npz',prior.OUT/'input-receipt.json',Path(recipe['candidate_source'])]
    artifacts=[WORK/'model-inputs.npz',audit_path]
    receipt=dict(created_at=datetime.now(timezone.utc).isoformat(),contract=CONTRACT,
        price_pin=parent_receipt['price_pin'],published_price_files=reader.used,
        mapping_publication=group.verify_publication(),symbols=symbols,groups=list(group.GROUPS),
        rows=len(days),inventory=inventory,
        artifacts={str(p.relative_to(ROOT)):digest(p) for p in artifacts},
        source_pins={str(p.relative_to(ROOT)):digest(p) for p in source_paths},
        parent_pins={str(p.relative_to(ROOT)):digest(p) for p in parent_paths},
        overlap=dict(rows=len(overlap),prices_exact=True,qualified_mapping_exact=True,
            admission_exact_from=REPLAY_DECISION_START,intentional_model_only_admission_difference_days=mismatch_days,
            explanation='Parent truncation reset its253-session warmup. New earlier model history preserves legitimate causal eligibility; no parent inputs are replaced.'),
        no_forward_labels=True,no_feature_scores=True,no_model_fits=True,no_portfolio_targets=True,
        no_portfolio_performance=True,promotion_eligible=False)
    write(OUT/'model-input-receipt.json',receipt)
    verify()
    print(json.dumps(dict(rows=len(days),symbols=len(symbols),overlap=len(overlap),
        intentional_warmup_difference_days=len(mismatch_days),source_files=len(reader.used),
        status='Immutable model-only input publication verified; no labels/fits/targets/performance.')),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    verify() if args.verify else prepare()
