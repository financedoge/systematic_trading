"""Prepare audited inputs only for the finite macro all-weather study.

No model fitting, return labels, performance calculation, acquisition, publication,
monitoring changes or broker operations. All catalogs are explicit immutable pins.
The executable policy/protocol will be frozen separately after the SOTA study.
"""
from __future__ import annotations

import argparse
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import gzip
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

from systematic_trading.lean.contracts import sha256, write_json
from systematic_trading.live.trading_calendar import is_us_trading_day, us_equity_market_close
from systematic_trading.recorders.economics import EconomicInputs, NY, checked_document
from systematic_trading.research.economic_financial import SERIES, panel
from systematic_trading.research.economic_leading_features import CONTEXT, LEADING
from systematic_trading.research.etf_expansion import admission_for_day, load_published_pool
from systematic_trading.research.governed_inputs import GovernedInputs

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / 'research/macro-weather-20261202-v1'
WORK = REPO / 'var/research/macro-weather-20261202-v1'
PRICE_PIN = dict(root=str(REPO / 'var/governance/listed-2026-11-30-b72b20a92a03'),
                 batch='27d339516a853caf1f2c620c97dab95ad29f5dc6d0ee60595864c8734855287b')
ECONOMIC_PIN = dict(root=str(REPO / 'var/governance/economic-catalogs/16761f41d4ab5333014548039935327ee2b91debf05cac2ef89dc8065d02730e'),
                    batch='52921b3bd788ce37bbd11f1ed7a606494fe898de255554387600b9e35943f4a6')
CANDIDATES = REPO / 'var/research/expanded-fr25-net-20261102-v1/candidates.json'
TAXONOMY = REPO / 'research/class-vol-net-20261103-v1/construction.json'
START, THROUGH, LAST_DECISION = '2018-08-24', '2026-11-30', '2026-12-01'
FIRST_SEEN_FROM = '2026-10-10'
PRESSURE_ID = 'cpi-seven-month-pressure-research-v1'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def gzwrite(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Fixed gzip timestamp avoids an incidental timestamp becoming signal lineage.
    with path.open('wb') as raw:
        with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as stream:
            stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False,
                                    separators=(',', ':')).encode('utf8'))


def inflation_pressure(snapshot, known_at, *, availability):
    """New seven-month contract; the original thirteen-row feature is untouched."""
    if known_at.tzinfo is None or availability not in {'archive_daily', 'first_seen'}:
        raise ValueError('Explicit timezone and availability policy required')
    series = snapshot['series']['id']
    if series not in {'CPIAUCSL', 'CPILFESL'}:
        raise ValueError('Seven-month inflation pressure requires a CPI series')
    boundary = datetime.fromisoformat(snapshot[
        'first_seen_at' if availability == 'first_seen' else 'archive_available_at'])
    rows = snapshot['observations'][-7:]
    result = dict(version=PRESSURE_ID, series=series, vintage=snapshot['vintage'],
                  endpoint=snapshot['last'], availability=availability,
                  available_at=boundary.isoformat(), first_seen_at=snapshot['first_seen_at'],
                  required_observations=7, observations=rows, ready=False,
                  latest_3m_annualized=None, preceding_3m_annualized=None,
                  acceleration=None, reason=None)
    if known_at <= boundary:
        result['reason'] = 'not_available_before_decision'
        return result
    age = (known_at.astimezone(NY).date() - date.fromisoformat(snapshot['last'])).days
    if not snapshot['usable'] or age > snapshot['series']['max_age_days']:
        result['reason'] = 'stale_or_missing_endpoint'
        return result
    if len(rows) != 7:
        result['reason'] = 'incomplete_seven_month_window'
        return result
    dates = [date.fromisoformat(row['date']) for row in rows]
    months = [d.year * 12 + d.month for d in dates]
    if any(d.day != 1 for d in dates) or any(b-a != 1 for a, b in zip(months, months[1:])):
        raise ValueError('Noncontiguous published monthly CPI window')
    if rows[-1]['date'] != snapshot['last'] or rows[-1]['date'] > snapshot['vintage']:
        raise ValueError('Published CPI endpoint identity or cutoff violation')
    if any(row['value'] is None for row in rows):
        result['reason'] = 'missing_required_cpi_observation'
        return result
    values = [Decimal(row['value']) for row in rows]
    if any(not x.is_finite() or x <= 0 for x in values):
        raise ValueError('Invalid CPI level')
    recent = (values[-1] / values[-4]) ** 4 - 1
    preceding = (values[-4] / values[0]) ** 4 - 1
    result.update(ready=True, latest_3m_annualized=str(recent),
                  preceding_3m_annualized=str(preceding),
                  acceleration=str(recent-preceding), reason='complete_contiguous_same_vintage_window')
    return result


def paired_pressure(series):
    if set(series) != {'CPIAUCSL', 'CPILFESL'}:
        raise ValueError('Headline and core series are both required')
    ready = all(item['ready'] for item in series.values())
    # Mixing statistical endpoints would create an undeclared hybrid period.
    same_endpoint = len({item['endpoint'] for item in series.values()}) == 1
    same_vintage = len({item['vintage'] for item in series.values()}) == 1
    if not same_vintage:
        raise ValueError('CPI pressure series have different vintages')
    return dict(version=PRESSURE_ID, ready=ready and same_endpoint, series=series,
                mean_acceleration=str(sum(Decimal(item['acceleration']) for item in series.values())/2)
                    if ready and same_endpoint else None,
                reason='both_series_ready' if ready and same_endpoint else
                    'different_statistical_endpoints' if ready else 'required_series_unavailable')


def monthly_cutoffs():
    first, last = date(2015, 12, 1), date.fromisoformat(LAST_DECISION)
    calendar = [first+timedelta(days=i) for i in range((last-first).days+1)]
    days = [d for d in calendar if is_us_trading_day(d)]
    return [(str(day), days[i-1]) for i, day in enumerate(days) if i and
            day >= date(2016, 1, 1) and day.month != days[i-1].month]


def macro_states():
    reader = EconomicInputs(**ECONOMIC_PIN)
    entries = {(r['series'], r['vintage']): r for r in reader.catalog['snapshots']}
    verified, states = {}, {}
    for decision, known in monthly_cutoffs():
        vintage = str(known-timedelta(days=1))
        cutoff = datetime.combine(known, us_equity_market_close(known), NY)
        policy = 'first_seen' if decision >= FIRST_SEEN_FROM else 'archive_daily'
        state = panel(reader, vintage, cutoff)
        state['archive_group_readiness'] = {key: state[key] for key in
            ('leading_ready', 'context_ready', 'financial_ready')}
        state.update(decision=decision, known_through=str(known), availability=policy,
                     labels_or_state_classification_computed=False)
        snapshots = {}
        for symbol in LEADING + CONTEXT + SERIES:
            snapshot = reader.snapshot(symbol, vintage)
            snapshots[symbol] = snapshot
            entry = entries[(symbol, vintage)]
            key = symbol+'/'+vintage
            verified[key] = dict(series=symbol, vintage=vintage, root=entry['root'],
                batch=entry['batch'], first_seen_at=snapshot['first_seen_at'],
                archive_available_at=snapshot['archive_available_at'])
            if policy == 'first_seen' and datetime.fromisoformat(snapshot['first_seen_at']) >= cutoff:
                state['sources'].pop(symbol, None)
                for feature in list(state['features']):
                    if feature == symbol or feature.startswith(symbol+'_'):
                        del state['features'][feature]
                state['unavailable'].append(dict(series=symbol, reason='not_captured_before_decision'))
        state['leading_ready'] = all(s in state['sources'] for s in LEADING)
        state['context_ready'] = all(s in state['sources'] for s in CONTEXT)
        state['financial_ready'] = all(s in state['sources'] for s in SERIES)
        state['inflation_pressure'] = paired_pressure({s:inflation_pressure(snapshots[s], cutoff,
            availability=policy) for s in ('CPIAUCSL', 'CPILFESL')})
        states[decision] = state
    return states, verified


def pool_arrays():
    candidates = read(CANDIDATES)
    reader = GovernedInputs(Path(PRICE_PIN['root']), PRICE_PIN['batch'])
    pool = load_published_pool(reader, candidates, through=THROUGH, start=START)
    benchmark = load_published_pool(reader, [dict(symbol='URTH', requires_recorder=False)],
                                    through=THROUGH, start=pool['common_start'])
    symbols, days = sorted(pool['bars']), pool['calendar']
    if len(candidates) != 54 or len(symbols) != 52 or pool['common_start'] != START:
        raise ValueError('Pinned full-pool scope differs from the inspected input contract')
    if days != benchmark['calendar']:
        raise ValueError('Benchmark session calendar differs')
    values = dict(symbols=np.array(symbols), days=np.array(days))
    for raw in (False, True):
        source, prefix = ('raw_bars', 'raw_') if raw else ('bars', '')
        for field in ('open', 'high', 'low', 'close', 'volume'):
            values[prefix+field] = np.array([[pool[source][s][i][field] for s in symbols]
                for i in range(len(days))], dtype=np.int64 if field == 'volume' else float)
            values['urth_'+prefix+field] = np.array([r[field] for r in benchmark[source]['URTH']],
                dtype=np.int64 if field == 'volume' else float)
    dollars = pd.DataFrame(values['raw_close'] * values['raw_volume'])
    median, minimum = dollars.rolling(63).median().to_numpy(), dollars.rolling(63).min().to_numpy()
    metadata = {r['symbol']: r for r in candidates}
    admitted = np.zeros_like(values['close'], dtype=bool)
    for t in range(252, len(days)):
        groups = {}
        for j, symbol in enumerate(symbols):
            if median[t,j] >= 5_000_000 and minimum[t,j] >= 500_000:
                groups.setdefault(metadata[symbol]['duplicate_review_group'], []).append(j)
        for members in groups.values():
            j = min(members, key=lambda k:(-median[t,k], metadata[symbols[k]]['candidate_id']))
            admitted[t,j] = True
    verified_dates = []
    for t in sorted(set(np.linspace(252, len(days)-2, 12, dtype=int).tolist())):
        expected = admission_for_day(pool['records'], candidates, days[t+1])['admitted']
        if sorted(np.array(symbols)[admitted[t]].tolist()) != expected:
            raise ValueError('Vectorized admission differs from governed prior-close reader')
        verified_dates.append(days[t+1])
    values['admitted_at_close'] = admitted
    values['median_raw_dollars_63'] = median
    values['minimum_raw_dollars_63'] = minimum
    taxonomy = read(TAXONOMY)
    groups = {s: group for group, names in taxonomy['classes'].items() for s in names}
    if not set(symbols) <= set(groups):
        raise ValueError('Existing taxonomy does not cover every supported ETF')
    from systematic_trading.domain.market import Instrument
    instruments = [Instrument(symbol=s, name=metadata.get(s,{}).get('name',s), asset_class='etf',
        exchange='NYSE', quote_currency='USD', country=metadata.get(s,{}).get('exposure_region','US'),
        sector=groups.get(s,'benchmark')).model_dump(mode='json') for s in symbols+['URTH']]
    recipe = dict(id='macro_weather_inputs_research_v1', universeKey='published_full_pool',
        universeMembers=instruments, supported_symbols=symbols, benchmark='URTH',
        candidate_source=str(CANDIDATES), candidate_source_sha256=sha256(CANDIDATES),
        taxonomy_source=str(TAXONOMY), taxonomy_source_sha256=sha256(TAXONOMY),
        granular_class={s:groups[s] for s in symbols}, overlap_parents=taxonomy['overlap_parents'],
        broad_allocation_groups=None, group_status='Taxonomy evidence only; allocation groups not selected or frozen.',
        candidate_contracts={s:{k:metadata[s][k] for k in ('candidate_id','duplicate_review_group','isin')}
                             for s in symbols},
        admission='admitted_at_close[t] is known after close t; earliest execution t+1. Requires253 observations, prior63 raw-dollar median>=5m/min>=0.5m, one duplicate representative.',
        exact_admission_cross_checks=verified_dates, exclusions=pool['exclusions'])
    return values, recipe, dict(reader.used)


def reuse_review():
    searches = {}
    for term in ('inflation', 'economic', 'financial', 'momentum', 'risk-parity', 'prices-adjusted'):
        result = subprocess.run([sys.executable, '-X', 'utf8', str(REPO/'scripts/check_strategy_assets.py'),
            '--search', term], cwd=REPO, check=True, capture_output=True, text=True, encoding='utf8')
        searches[term] = {k:v['sha256'] for k,v in json.loads(result.stdout).items()}
    from systematic_trading.research.strategy_assets import load_registry
    registry = load_registry()
    selected = ('prices-adjusted-v1', 'activity-raw-v1', 'economic-context-v1', 'financial-context-v1',
                'risk-parity-volatility-v1', 'm1-selection-v1')
    return dict(stage='input preparation only; no new registered or monitored composite',
        searched=searches, pinned_inputs={k:registry['assets'][k]['sha256'] for k in selected},
        reuse_reviews=[
            dict(inputs=['prices-adjusted-v1','activity-raw-v1'], decision='Reuse GovernedInputs and existing full-pool admission; no source archives read as prices.'),
            dict(inputs=['economic-context-v1','financial-context-v1'], decision='Reuse verified EconomicInputs and original feature providers, preserving13-row CPI readiness and explicit historical availability.'),
            dict(inputs=['m1-selection-v1','risk-parity-volatility-v1'], decision='Inspected for later construction; no momentum targets, risk sizing, model or returns computed in this preparation.'),
            dict(inputs=['economic-context-v1'], decision='New seven-contiguous-month inflation-pressure signal; old CPI13-row provider is incompatible with this shorter acceleration definition and remains unchanged.')],
        new_signal_contract=dict(id=PRESSURE_ID, provider='scripts/prepare_macro_weather_study.py:inflation_pressure',
            kind='signal', upstream_catalog=ECONOMIC_PIN, series=['CPIAUCSL','CPILFESL'],
            units='annualized decimal rate difference; composite is equal mean of headline/core',
            definition='(CPI_t/CPI_t-3)^4-1 minus ((CPI_t-3/CPI_t-6)^4-1), within the exact same vintage.',
            window='All seven consecutive monthly levels required; paired sources must have identical endpoint and vintage.',
            cadence='Monthly decision states; no daily historical release reconstruction.',
            availability=f'archive_daily before{FIRST_SEEN_FROM}; actual first_seen from that decision date.',
            missing='Unavailable on any missing, stale, untimely or inconsistent required observation; never fill.',
            fit='No fitting or labels in feature construction.',
            monitor=dict(status='research-only prepared, not registered for tracking',
                fields=['value','source_endpoints','decision_cutoff','availability_policy','missing_reasons','published_hashes'],
                effectiveness='insufficient; forward calibration and net contribution not measured',
                before_tracking='Register immutable signal/provider and demand-linked monitor before any composite tracking.')))


def prepare():
    if (OUT/'input-receipt.json').exists():
        raise FileExistsError('Input receipt already sealed; use --verify')
    if WORK.exists() and any(WORK.iterdir()):
        raise FileExistsError('Partial preparation exists; preserve and inspect before a new attempt')
    review = reuse_review()
    values, recipe, price_files = pool_arrays()
    states, economic_sources = macro_states()
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(WORK/'inputs.npz', **values)
    write_json(WORK/'recipe.json', recipe)
    gzwrite(WORK/'monthly-features.json.gz', states)
    gzwrite(WORK/'economic-sources.json.gz', economic_sources)
    write_json(OUT/'reuse-review.json', review)
    code = [Path(__file__), REPO/'src/systematic_trading/recorders/economics.py',
        REPO/'src/systematic_trading/research/economic_leading_features.py',
        REPO/'src/systematic_trading/research/economic_financial.py',
        REPO/'src/systematic_trading/research/etf_expansion.py',
        REPO/'src/systematic_trading/research/governed_inputs.py',
        REPO/'src/systematic_trading/research/candidate_pool.py',
        REPO/'src/systematic_trading/research/etf_admission.py',
        REPO/'src/systematic_trading/live/trading_calendar.py',
        REPO/'src/systematic_trading/research/strategy_assets.json']
    readiness = {key:sum(bool(row[key]) for row in states.values()) for key in
                 ('leading_ready','context_ready','financial_ready')}
    readiness['new_inflation_pressure_ready'] = sum(row['inflation_pressure']['ready'] for row in states.values())
    ready = [d for d,r in states.items() if r['leading_ready'] and r['inflation_pressure']['ready']]
    files = [WORK/'inputs.npz', WORK/'recipe.json', WORK/'monthly-features.json.gz',
             WORK/'economic-sources.json.gz', OUT/'reuse-review.json']
    receipt = dict(study=OUT.name, prepared_at=datetime.now(UTC).isoformat(),
        status='verified inputs only; model and executable portfolio protocol not frozen',
        price_pin=PRICE_PIN, economic_pin=ECONOMIC_PIN, price_files=price_files,
        source_references={str(p.relative_to(REPO)):sha256(p) for p in (CANDIDATES,TAXONOMY)},
        source_code={str(p.relative_to(REPO)):sha256(p) for p in code},
        artifacts={str(p.relative_to(REPO)):sha256(p) for p in files},
        candidates=54, supported=52, risky=51, bills_symbol='BIL',
        start=START, through=THROUGH, sessions=len(values['days']), monthly_decisions=len(states),
        monthly_readiness=readiness, leading_and_pressure_ready_dates=ready,
        unavailable_inflation_dates=[d for d,r in states.items() if not r['inflation_pressure']['ready']],
        economic_snapshots_verified=len(economic_sources), exclusions=recipe['exclusions'],
        no_return_labels=True, no_fitted_models=True, no_portfolio_performance=True,
        promotion_eligible=False, limitations=[
            'All price histories are audited reconstructed adjusted vintages, not certified historical dissemination.',
            'Current-cohort membership is retrospective; supported pool is not a historical security-master reconstruction.',
            'Historical macro inputs use exact ALFRED daily archives; actual first capture is not backdated.',
            'The new pressure signal preserves missing October2025 CPI; it is unavailable Jan-Jun2026. Original13-row context remains unavailable throughDec2026.',
            'No historical intraday release timing or consensus surprise data; US indicators do not describe every foreign economy.',
            'December1 macro decision state has no executable price observation in this November30 price batch.',
            'Dynamic allocation may retain declared monthly forecasts; it cannot claim unobserved historical daily macro updates.',
            'Input preparation confers no monitoring, allocation, promotion or broker authority.'])
    write_json(OUT/'input-receipt.json', receipt)
    print(json.dumps({k:receipt[k] for k in ('status','supported','sessions','monthly_decisions',
        'monthly_readiness','unavailable_inflation_dates','economic_snapshots_verified')}, ensure_ascii=False))


def verify():
    receipt = read(OUT/'input-receipt.json')
    for path, expected in {**receipt['source_references'], **receipt['source_code'], **receipt['artifacts']}.items():
        if sha256(REPO/path) != expected:
            raise ValueError('Prepared input/source changed: '+path)
    values, recipe, files = pool_arrays()
    if files != receipt['price_files'] or recipe != read(WORK/'recipe.json'):
        raise ValueError('Re-read price input lineage differs')
    with np.load(WORK/'inputs.npz') as saved:
        if set(saved.files) != set(values) or any(not np.array_equal(saved[k], v, equal_nan=True)
            if np.issubdtype(v.dtype, np.number) else not np.array_equal(saved[k], v)
            for k,v in values.items()):
            raise ValueError('Prepared arrays do not reproduce')
    checked_document(ECONOMIC_PIN['root'], ECONOMIC_PIN['batch'], 'catalog.json')
    with gzip.open(WORK/'economic-sources.json.gz', 'rt', encoding='utf8') as stream:
        sources = json.load(stream)
    for source in sources.values():
        snapshot = checked_document(source['root'], source['batch'], 'snapshot.json')
        if snapshot['series']['id'] != source['series'] or snapshot['vintage'] != source['vintage']:
            raise ValueError('Economic source identity differs')
    states, exact_sources = macro_states()
    with gzip.open(WORK/'monthly-features.json.gz', 'rt', encoding='utf8') as stream:
        if states != json.load(stream) or exact_sources != sources:
            raise ValueError('Prepared macro states do not reproduce')
    print(json.dumps(dict(status='verified', supported=52, price_files=len(files),
                         economic_sources=len(sources), monthly_states=len(states))))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    verify() if args.verify else prepare()
