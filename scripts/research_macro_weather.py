"""Frozen, finite macro-weather research driver; no app or execution mutations."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal as D
import gzip
import hashlib
import json
import os
from pathlib import Path
import time

for _variable in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_variable] = '1'

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'research/macro-weather-20261202-v1'
WORK = ROOT/'var/research/macro-weather-20261202-v1'
ARMS = ('strategic', 'momentum', 'macro')
TIMINGS = ('monthly', '0.10', '0.20')
SCENARIOS = ((5, 0), (10, 0), (20, 0), (5, 1), (10, 1), (20, 1))
TRAIN_SCENARIOS = ((5, 0), (10, 0), (5, 1))
START = '2020-01-02'
_WORKER = None


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def clean(value):
    if isinstance(value, (np.ndarray, np.generic)):
        return clean(value.tolist() if isinstance(value, np.ndarray) else value.item())
    if isinstance(value, dict):
        return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value, (tuple, list)):
        return [clean(v) for v in value]
    if isinstance(value, D):
        return str(value)
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clean(data), sort_keys=True, indent=2, allow_nan=False)+'\n', encoding='utf8')


def gzwrite(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(clean(data), sort_keys=True, separators=(',', ':'),
                                              allow_nan=False).encode('utf8'), mtime=0))


def gzread(path):
    return json.loads(gzip.decompress(Path(path).read_bytes()))


def verify_inputs():
    receipt = read(OUT/'input-receipt.json')
    for group in ('artifacts', 'source_code', 'source_references'):
        for relative, expected in receipt[group].items():
            if digest(ROOT/relative) != expected:
                raise ValueError('Prepared input/source changed: ' + relative)
    from systematic_trading.research.governed_inputs import GovernedInputs
    reader = GovernedInputs(Path(receipt['price_pin']['root']), receipt['price_pin']['batch'])
    a = np.load(WORK/'inputs.npz', allow_pickle=False)
    for symbol in [*a['symbols'].tolist(), 'URTH']:
        reader.audit(symbol)
        reader.rows(symbol, receipt['start'], receipt['through'])
    if reader.used != receipt['price_files']:
        raise ValueError('Prepared governed price hash inventory differs')
    return receipt


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Preserve frozen protocol; use a new study version to change it')
    receipt = verify_inputs()
    reuse = read(OUT/'reuse-review.json')
    import macro_weather_models as model
    import macro_weather_portfolio as portfolio
    if not callable(getattr(portfolio, 'prepare_targets', None)) or not getattr(portfolio, 'CONTRACT', None):
        raise ValueError('Finalized portfolio provider and immutable contract are required before freezing')
    final_reviews = [*reuse['reuse_reviews'],
        dict(inspected_assets=['m1-selection-v1'],
             decision='Reuse adjusted-history momentum semantics; the new within-group top-two construction '
                      'uses positive126-session price returns without volume or financial-rank blending. '
                      'Do not reuse the M1 trained selection as if it were this distinct signal.'),
        dict(inspected_assets=['risk-parity-volatility-v1'],
             decision='Existing inverse-volatility provider is incompatible with full-covariance seven-group '
                      'risk budgeting. Use the new isolated portfolio provider with the phase1 '
                      '63-return/10%-diagonal-shrink covariance contract; preserve existing asset pins.'),
        dict(inspected_assets=['economic-ridge-v1'],
             inspected_pins={'economic-ridge-v1':reuse['searched']['economic']['economic-ridge-v1']},
             decision='The existing economic return-ridge recipe is incompatible with next-sign logistic '
                      'forecasts and shrunk conditional returns. New separately governed research state, '
                      'forecast and response providers reuse original-vintage inputs, not its frozen fit.')]
    protocol = dict(schema_version=1, study=OUT.name, frozen_at=datetime.now(UTC).isoformat(),
        hypothesis_document='docs/macro-weather-research-20261202.md',
        hypothesis_document_sha256=digest(ROOT/'docs/macro-weather-research-20261202.md'),
        input_receipt_sha256=digest(OUT/'input-receipt.json'),
        price_pin=receipt['price_pin'], economic_pin=receipt['economic_pin'],
        start=START, end=receipt['through'], initial_cash_usd=1_000_000,
        calibration=[START, '2022-12-31'], evaluation=['2023-01-03', receipt['through']],
        arms=list(ARMS), timings=list(TIMINGS), scenarios=SCENARIOS, calibration_scenarios=TRAIN_SCENARIOS,
        cells={arm+'__'+timing:dict(arm=arm, timing=timing) for arm in ARMS for timing in TIMINGS},
        headline=[arm+'__monthly' for arm in ARMS],
        composite_inputs=reuse['pinned_inputs'], reuse_reviews=final_reviews,
        components=dict(inflation_pressure=reuse['new_signal_contract'],
            state_and_forecast=dict(model.CONTRACT, provider='scripts/macro_weather_models.py',
                monitoring_contract='Availability, original state normalization, matured labels, probabilities, '
                                    'Brier/transition evidence and forecast parameters; no inferred NAV health.'),
            portfolio=dict(portfolio.CONTRACT, provider='scripts/macro_weather_portfolio.py')),
        timing_contract='Monthly plus strict L1 threshold from latest theoretical target to last adopted target, including residual cash.',
        execution_contract='Next open or one extra session; target frozen at original decision; '
                           'size with actual cash/quantities and last completed close before execution; whole adjusted units.',
        selection=dict(primary_sharpe_increment=.05, cagr_sacrifice=.005, max_drawdown_increase=.02,
                       stress_cases=['10-0', '5-1'], comparison='Same-arm monthly',
                       rule='Training-only guarded highest primary Sharpe, lower turnover, then timing; else monthly.'),
        no_phase1_overlay=True, sample_claim='Previously inspected history; retrospective development evidence.',
        limitations=receipt['limitations'], promotion_eligible=False)
    write(OUT/'protocol.json', protocol)
    print('Protocol frozen', protocol['frozen_at'], digest(OUT/'protocol.json'), '9 cells/54 evaluation scenarios', flush=True)


def seal():
    if (OUT/'implementation-seal.json').exists():
        raise FileExistsError('Preserve existing implementation seal')
    verify_protocol()
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    paths = [ROOT/'scripts'/name for name in ('research_macro_weather.py', 'macro_weather_models.py',
             'macro_weather_portfolio.py', 'prepare_macro_weather_study.py', 'sota_budget_core.py',
             'run_range_breakout.py', 'research_cash_relative_retest.py')]
    write(OUT/'implementation-seal.json', dict(sealed_at=datetime.now(UTC).isoformat(),
          protocol_sha256=digest(OUT/'protocol.json'),
          sources={str(p.relative_to(ROOT)):digest(p) for p in paths}, runtime_sources=calculation_code_hashes()))
    print('Implementation sealed; no models or portfolio results calculated.', flush=True)


def verify_protocol():
    p = read(OUT/'protocol.json')
    if digest(ROOT/p['hypothesis_document']) != p['hypothesis_document_sha256']:
        raise ValueError('Frozen hypothesis document changed')
    if digest(OUT/'input-receipt.json') != p['input_receipt_sha256']:
        raise ValueError('Prepared input receipt changed')
    for relative, expected in read(OUT/'input-receipt.json')['artifacts'].items():
        if digest(ROOT/relative) != expected:
            raise ValueError('Prepared input changed: '+relative)
    return p


def verify():
    p = verify_protocol()
    seal = read(OUT/'implementation-seal.json')
    if seal['protocol_sha256'] != digest(OUT/'protocol.json'):
        raise ValueError('Protocol changed after implementation seal')
    for relative, expected in seal['sources'].items():
        if digest(ROOT/relative) != expected:
            raise ValueError('Sealed implementation changed: '+relative)
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    if calculation_code_hashes() != seal['runtime_sources']:
        raise ValueError('Shared calculation source changed')
    return p


def verify_targets():
    verify()
    receipt = read(OUT/'target-receipt.json')
    if receipt['implementation_seal_sha256'] != digest(OUT/'implementation-seal.json'):
        raise ValueError('Target/implementation seal mismatch')
    for relative, expected in receipt['artifacts'].items():
        if digest(ROOT/relative) != expected:
            raise ValueError('Target/model artifact changed: '+relative)
    return receipt


def targets():
    if (OUT/'target-receipt.json').exists():
        verify_targets()
        return
    verify()
    import macro_weather_models as model
    import macro_weather_portfolio as portfolio
    started = time.perf_counter()
    features = gzread(WORK/'monthly-features.json.gz')
    identity = digest(WORK/'monthly-features.json.gz')
    states = model.build_causal_states(features, input_identity=identity)
    forecasts = model.forecast_states(states, input_identity=identity)
    a = dict(np.load(WORK/'inputs.npz', allow_pickle=False))
    print('Causal monthly states/forecasts ready; preparing three daily portfolio target tapes.', flush=True)
    prepared = portfolio.prepare_targets(a, read(WORK/'recipe.json'), features, states, forecasts)
    if set(prepared['weights']) != set(ARMS):
        raise ValueError('Portfolio arm inventory differs')
    for arm, values in prepared['weights'].items():
        values = np.asarray(values, float)
        if values.shape != a['close'].shape or not np.isfinite(values).all() or (values < 0).any():
            raise ValueError('Invalid full-pool target tape '+arm)
        if np.max(values) > .45+1e-12 or np.any(values.sum(axis=1) > .98+1e-12):
            raise ValueError('Target name/gross cap exceeded '+arm)
        if np.any(values[~a['admitted_at_close']] > 1e-12):
            raise ValueError('Target violates dated admission '+arm)
        if np.any(values[:,a['symbols'].tolist().index('BIL')] != 0):
            raise ValueError('BIL must remain a separate benchmark')
    gzwrite(WORK/'states.json.gz', states)
    gzwrite(WORK/'forecasts.json.gz', forecasts)
    gzwrite(WORK/'monthly-response.json.gz', prepared['monthly'])
    gzwrite(WORK/'target-audit.json.gz', prepared['daily'])
    np.savez_compressed(WORK/'targets.npz', **prepared['weights'])
    verify()
    paths = [WORK/name for name in ('states.json.gz', 'forecasts.json.gz', 'monthly-response.json.gz',
                                    'target-audit.json.gz', 'targets.npz')]
    write(OUT/'target-receipt.json', dict(completed_at=datetime.now(UTC).isoformat(),
        implementation_seal_sha256=digest(OUT/'implementation-seal.json'),
        artifacts={str(path.relative_to(ROOT)):digest(path) for path in paths},
        decisions=len(a['days']), symbols=len(a['symbols']), monthly_states=len(states),
        ready_forecasts=sum(row['ready'] for row in forecasts.values()),
        elapsed_seconds=time.perf_counter()-started, portfolio_performance_calculated=False))
    print('Target/model artifacts sealed; no portfolio performance calculated.', flush=True)


def adoption_indices(weights, days, start, timing):
    """Close-time adoption; a monthly event or strict full-target L1 threshold."""
    from systematic_trading.live.trading_calendar import next_us_trading_day
    days = list(map(str, days))
    first = days.index(start)-1
    threshold = None if timing == 'monthly' else float(timing)
    if timing not in TIMINGS or first < 0:
        raise ValueError('Invalid timing/start')
    anchor, indices, events = None, [], []
    for t in range(first, len(days)):
        nextday = days[t+1] if t+1 < len(days) else str(next_us_trading_day(date.fromisoformat(days[t])))
        latest = np.append(weights[t], max(0., 1-float(weights[t].sum())))
        distance = None if anchor is None else float(np.abs(latest-anchor).sum())
        monthly = nextday[:7] != days[t][:7]
        if anchor is None or monthly or (threshold is not None and distance > threshold+1e-12):
            indices.append(t)
            events.append(dict(index=t, known_through=days[t], signal_session=nextday,
                               monthly=monthly, distance=distance))
            anchor = latest.copy()
    return indices, events


def initialize(until=None):
    global _WORKER
    from run_range_breakout import Replay
    a = dict(np.load(WORK/'inputs.npz', allow_pickle=False))
    tapes = dict(np.load(WORK/'targets.npz', allow_pickle=False))
    if until:
        n = int(np.searchsorted(a['days'], until, side='right'))
        a = {k:v[:n] if k != 'symbols' and len(v) == len(a['days']) else v for k,v in a.items()}
        tapes = {k:v[:n] for k,v in tapes.items()}
    replay = Replay(a, read(WORK/'recipe.json'), START)
    _WORKER = (a, tapes, replay)


def result_audit(compact, economic, weights, indices, events, replay, delay):
    symbols = replay.symbols
    fills_by_day = {}
    for fill in economic['fills']:
        fills_by_day.setdefault(fill['date'], []).append(fill)
    quantities = np.zeros(len(symbols), dtype=np.int64)
    cash, paths, audit, schedule = D(1_000_000), [], [], {}
    for index, event in zip(indices, events, strict=True):
        execution = index+1+delay
        if execution >= len(replay.a['days']):
            continue
        day = str(replay.a['days'][execution])
        schedule[day] = dict(**event, reference_session=str(replay.a['days'][execution-1]),
                            targets=[dict(symbol=s, target_weight=str(round(float(w), 12)))
                                     for s,w in zip(symbols,weights[index],strict=True) if w > 0])
    previous_close = np.array(list(replay.reference[replay.days[0]].values()), float)
    for t, day in enumerate(replay.days):
        ds = str(day)
        close = np.array([float(replay.close[day][s]) for s in symbols])
        contribution = quantities*(close-previous_close)
        for fill in fills_by_day.get(ds, []):
            j = symbols.index(fill['symbol'])
            quantity, price, fee = fill['quantity'], D(fill['price']), D(fill['fee'])
            quantities[j] += quantity
            cash -= D(quantity)*price+fee
            contribution[j] += quantity*(close[j]-float(price))-float(fee)
        row = economic['nav'][t]
        if D(row['cash']) != cash or abs(float(cash)+quantities@close-float(row['nav'])) > .02:
            raise ValueError('Independent daily cash/quantity audit failed')
        paths.append(dict(date=ds, nav=float(row['nav']), cash=float(cash),
                          fees=float(compact['fees'][t]), turnover=float(compact['turnover'][t]),
                          exposure=float(compact['exposure'][t]), contribution=contribution.tolist()))
        audit.append(dict(date=ds, quantities={s:int(q) for s,q in zip(symbols,quantities,strict=True) if q},
                          held_weights={s:float(q*price/float(row['nav'])) for s,q,price in zip(symbols,quantities,close,strict=True) if q}))
        previous_close = close
    pending = [dict(**event, extra_delay=delay) for index,event in zip(indices,events,strict=True)
               if index+1+delay >= len(replay.a['days'])]
    if abs(sum(sum(r['contribution']) for r in paths)-(paths[-1]['nav']-1_000_000)) > .05:
        raise ValueError('Full-period constituent contribution reconciliation failed')
    economic['final_positions'] = audit[-1]['quantities']
    return dict(paths=paths, fills=economic['fills'], audit=audit, schedule=schedule,
                adoptions=events, pending=pending, economic=economic, symbols=symbols)


def stats(result, start, end):
    from research_cash_relative_retest import metric
    rows = result['paths']
    return metric([r['date'] for r in rows], [r['nav'] for r in rows], start, end,
                  fees=[r['fees'] for r in rows], turnover=[r['turnover'] for r in rows],
                  exposure=[r['exposure'] for r in rows])


def job(task):
    name, cost, delay, stage = task
    a, tapes, replay = _WORKER
    arm, timing = name.split('__')
    weights = np.column_stack([tapes[arm], np.zeros(len(a['days']))])
    indices, events = adoption_indices(weights, a['days'].tolist(), START, timing)
    compact, economic, count = replay.run(weights, indices, cost, delay, detailed=True)
    result = result_audit(compact, economic, weights, indices, events, replay, delay)
    result.update(arm=arm, timing=timing, cost=cost, delay=delay, initial_cash=1_000_000)
    file = WORK/('calibration' if stage == 'calibration' else 'grid')/f'{name}__c{cost}d{delay}.json.gz'
    gzwrite(file, dict(paths=result['paths']) if stage == 'calibration' else result)
    end = result['paths'][-1]['date']
    windows = dict(calibration=(START, '2022-12-31'))
    if stage == 'evaluation':
        windows.update(evaluation=('2023-01-03', end), early=('2023-01-03','2024-12-31'), later=('2025-01-01',end),
                       **{str(y):(f'{y}-01-01', min(end, f'{y}-12-31')) for y in range(2023,2027)})
    return name, f'{cost}-{delay}', dict(path=str(file.relative_to(ROOT)), sha256=digest(file),
             fills=count, adoptions=len(indices), pending=len(result['pending']),
             windows={k:stats(result,*bounds) for k,bounds in windows.items()})


def guarded(candidate, control, increment):
    return (candidate['sharpe'] >= control['sharpe']+increment and candidate['cagr'] >= control['cagr']-.005
            and candidate['max_drawdown'] <= control['max_drawdown']+.02)


def select_timing(surface, arm):
    baseline = surface[arm+'__monthly']
    passing = []
    for timing in TIMINGS[1:]:
        name = arm+'__'+timing
        primary = surface[name]['5-0']['windows']['calibration']
        if not guarded(primary, baseline['5-0']['windows']['calibration'], .05):
            continue
        if all(guarded(surface[name][s]['windows']['calibration'], baseline[s]['windows']['calibration'], 0.)
               and surface[name][s]['windows']['calibration']['sharpe'] > baseline[s]['windows']['calibration']['sharpe']
               for s in ('10-0','5-1')):
            passing.append(name)
    ordered = sorted(passing, key=lambda name:(-surface[name]['5-0']['windows']['calibration']['sharpe'],
        surface[name]['5-0']['windows']['calibration']['annual_turnover'], name))
    return dict(selected=ordered[0] if ordered else arm+'__monthly', eligible=ordered, fallback=not bool(ordered))


def run_grid(stage, workers):
    p = verify()
    verify_targets()
    destination = OUT/('calibration.json' if stage == 'calibration' else 'grid-results.json')
    surface = read(destination) if destination.exists() else {}
    if stage == 'calibration' and (OUT/'selection.json').exists():
        raise FileExistsError('Training selections are already sealed')
    if stage == 'evaluation':
        selection = read(OUT/'selection.json')
        if selection['calibration_sha256'] != digest(OUT/'calibration.json'):
            raise ValueError('Training surface changed after selection')
    scenarios = TRAIN_SCENARIOS if stage == 'calibration' else SCENARIOS
    tasks = []
    for name in p['cells']:
        for cost,delay in scenarios:
            existing = surface.get(name,{}).get(f'{cost}-{delay}')
            if existing:
                if digest(ROOT/existing['path']) != existing['sha256']:
                    raise ValueError('Saved scenario changed')
                continue
            tasks.append((name,cost,delay,stage))
    with ProcessPoolExecutor(max_workers=workers, initializer=initialize,
                             initargs=('2022-12-31' if stage == 'calibration' else None,)) as pool:
        for i,(name,scenario,row) in enumerate(pool.map(job,tasks),1):
            surface.setdefault(name,{})[scenario] = row
            write(destination,surface)
            print(stage,i,'/',len(tasks),name,scenario,flush=True)
    verify()
    if stage == 'calibration':
        write(OUT/'selection.json',dict(selected_at=datetime.now(UTC).isoformat(),
            calibration_sha256=digest(destination),protocol_sha256=digest(OUT/'protocol.json'),
            arms={arm:select_timing(surface,arm) for arm in ARMS}, headline=p['headline']))
        print('Training timing selections sealed.',flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('freeze','seal','verify','targets','calibration','evaluation'))
    parser.add_argument('--workers', type=int, choices=range(1,5), default=4)
    args = parser.parse_args()
    if args.stage in ('calibration','evaluation'):
        run_grid(args.stage,args.workers)
    else:
        {'freeze':freeze,'seal':seal,'verify':verify,'targets':targets}[args.stage]()
