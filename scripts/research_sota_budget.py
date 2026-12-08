"""Finite SOTA budget experiment; immutable protocol, causal replay, no app writes."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
import gzip
import hashlib
import json
import os
from pathlib import Path

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[name] = '1'

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'research/sota-budget-20261201-v1'
WORK = ROOT / 'var/research/sota-budget-20261201-v1'
SCENARIOS = [(5, 0), (10, 0), (20, 0), (5, 1), (10, 1), (20, 1)]
TRAIN_SCENARIOS = [(5, 0), (10, 0), (5, 1)]
TIMINGS = ['monthly', 'fixed21', '0.10', '0.20']
_STUDY = None


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def clean(value):
    if isinstance(value, np.ndarray):
        return clean(value.tolist())
    if isinstance(value, np.generic):
        return clean(value.item())
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [clean(v) for v in value]
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clean(data), indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf8')


def gzread(path):
    with gzip.open(path, 'rt', encoding='utf8') as stream:
        return json.load(stream)


def gzwrite(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, 'wt', encoding='utf8') as stream:
        json.dump(clean(data), stream, separators=(',', ':'), allow_nan=False)


def cells():
    result = {}
    for method in ('parent', 'erc'):
        for holding in ('scheduled', 'latch', 'restore'):
            for gate in (('treasury_exempt',) if holding == 'scheduled' else ('treasury_exempt', 'uniform')):
                for timing in TIMINGS:
                    key = '__'.join((method, holding, gate, timing))
                    result[key] = dict(method=method, holding=holding, timing=timing, gate=gate)
    return result


BASELINE = 'parent__scheduled__treasury_exempt__monthly'
DIAGNOSTIC = 'parent__restore__treasury_exempt__monthly'


def freeze():
    path = OUT/'protocol.json'
    if path.exists():
        raise FileExistsError('Protocol already frozen')
    receipt = read(OUT/'input-receipt.json')
    reuse = read(OUT/'reuse-review.json')
    p = dict(schema_version=1, study=OUT.name, frozen_at=datetime.now(UTC).isoformat(),
        parent_key=receipt['key'], price_pin=receipt['price_pin'], symbols=receipt['symbols'],
        start=receipt['parent_start'], end=receipt['end'], initial_cash_usd=1_000_000,
        calibration=['2018-01-02', '2020-12-31'], evaluation=['2021-01-04', receipt['end']],
        scenarios=SCENARIOS, calibration_scenarios=TRAIN_SCENARIOS, cells=cells(),
        baseline=BASELINE, diagnostic=DIAGNOSTIC,
        protocol_document='docs/sota-budget-research-20261201.md',
        protocol_document_sha256=digest(ROOT/'docs/sota-budget-research-20261201.md'),
        input_receipt_sha256=digest(OUT/'input-receipt.json'),
        composite_inputs=reuse['direct_parent_inputs'], reuse_reviews=[reuse],
        new_components={
            'sota-momentum20-gate-v1': dict(kind='signal', basis='audited adjusted close',
                provider='scripts/sota_budget_core.py:momentum_mask',
                reused_definition='systematic_trading.signals.trend:TimeSeriesMomentumOverlay._momentum',
                inputs={'prices-adjusted-v1': reuse['inherited_pins']['prices-adjusted-v1']},
                parameters=dict(lookback_sessions=20, threshold=0, treasury_exempt=['IEF', 'TLT']),
                cadence='completed daily close; next open plus registered delay',
                availability='21 strictly prior supported closes; no same-close fill',
                missing='fail; never forward fill',
                monitoring_contract='Per-ETF return, eligibility, gate flips, exits/reentries, source cutoff and matched net marginal outcomes. App-owned registration required before tracking.'),
            'sota-covariance63-v1': dict(kind='signal', basis='audited adjusted close returns',
                provider='scripts/sota_budget_core.py:allocate',
                inputs={'prices-adjusted-v1': reuse['inherited_pins']['prices-adjusted-v1']},
                parameters=dict(lookback_returns=63, diagonal_shrinkage=.1, annualization=252, ridge=1e-10),
                cadence='daily theoretical allocation; adopted by frozen schedule',
                availability='64 completed prior closes', missing='fail; no substitution',
                monitoring_contract='Covariance conditioning, ERC residual, cap binding, realized exposures and missingness; no NAV-derived health verdict.')},
        sample_claim='retrospective_development; histories previously inspected',
        limitations=receipt['limitations'] + ['No leverage or volatility scaling; zero cash interest.',
            'Parent-to-ERC replaces final sizing tilts, not just inverse volatility.',
            'Uniform gate and mapped Treasury exemption are distinct declared adaptations.'],
        selection=dict(primary_sharpe_increment=.05, cagr_tolerance=.005, drawdown_tolerance=.02,
            stress_cases=['10-0', '5-1'], rule='Training-only qualifiers against original SOTA; highest primary Sharpe, lower turnover, stable cell name; otherwise original SOTA.'))
    write(path, p)
    print('Protocol frozen', p['frozen_at'], digest(path), len(p['cells']), 'cells', flush=True)


def seal():
    if (OUT/'implementation-seal.json').exists():
        raise FileExistsError('Preserve implementation seal')
    files = [ROOT/'scripts'/name for name in ('research_sota_budget.py', 'sota_budget_core.py',
             'sota_budget_replay.py', 'prepare_sota_budget_study.py', 'build_sota_budget_targets.py',
             'research_cash_relative_retest.py', 'run_class_volatility_screen.py', 'run_range_breakout.py')]
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    write(OUT/'implementation-seal.json', dict(sealed_at=datetime.now(UTC).isoformat(),
        protocol_sha256=digest(OUT/'protocol.json'), target_receipt_sha256=digest(OUT/'target-receipt.json'),
        sources={str(f.relative_to(ROOT)): digest(f) for f in files}, runtime_sources=calculation_code_hashes()))
    print('Implementation sealed', flush=True)


def verify():
    p = read(OUT/'protocol.json')
    if digest(ROOT/p['protocol_document']) != p['protocol_document_sha256']:
        raise ValueError('Frozen protocol document changed')
    if digest(OUT/'input-receipt.json') != p['input_receipt_sha256']:
        raise ValueError('Input receipt changed')
    for path, expected in read(OUT/'input-receipt.json')['inputs'].items():
        if digest(path) != expected:
            raise ValueError('Pinned input changed: '+path)
    return p


def verify_implementation():
    p = verify()
    s = read(OUT/'implementation-seal.json')
    if digest(OUT/'protocol.json') != s['protocol_sha256'] or digest(OUT/'target-receipt.json') != s['target_receipt_sha256']:
        raise ValueError('Protocol/target receipt changed')
    if digest(WORK/'targets.json.gz') != read(OUT/'target-receipt.json')['sha256']:
        raise ValueError('Daily target tape changed')
    for path, expected in s['sources'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Research implementation changed: '+path)
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    if calculation_code_hashes() != s['runtime_sources']:
        raise ValueError('Runtime source dependency changed')
    return p


def init():
    global _STUDY
    from sota_budget_replay import Study
    _STUDY = Study(dict(np.load(WORK/'inputs.npz')), read(WORK/'monthly.json'),
                   gzread(WORK/'targets.json.gz'), read(WORK/'recipe.json'))


def stats(result, start, end):
    from research_cash_relative_retest import metric
    rows = result['paths']
    return metric([r['date'] for r in rows], [r['nav'] for r in rows], start, end,
        fees=[r['fees'] for r in rows], turnover=[r['turnover'] for r in rows],
        exposure=[r['exposure'] for r in rows])


def job(task):
    name, options, cost, delay, until, folder = task
    if _STUDY is None:
        init()
    result = _STUDY.run(**options, cost=cost, delay=delay, until=until)
    file = WORK/folder/f'{name}__c{cost}d{delay}.json.gz'
    if folder == 'calibration':
        saved = dict(paths=result['paths'])
    else:
        saved = result
    gzwrite(file, saved)
    end = until or read(OUT/'protocol.json')['end']
    windows = {'calibration': ('2018-01-02', '2020-12-31')}
    if folder != 'calibration':
        windows.update(evaluation=('2021-01-04', end), early=('2021-01-04', '2022-12-31'),
            middle=('2023-01-01', '2024-12-31'), later=('2025-01-01', end),
            **{str(y): (f'{y}-01-01', min(end, f'{y}-12-31')) for y in range(2021, 2027)})
    return name, f'{cost}-{delay}', dict(path=str(file.relative_to(ROOT)), sha256=digest(file),
        fills=len(result['fills']), windows={w: stats(result, *bounds) for w, bounds in windows.items()})


def passes(a, b, improvement):
    return (a['sharpe'] >= b['sharpe']+improvement and a['cagr'] >= b['cagr']-.005
            and a['max_drawdown'] <= b['max_drawdown']+.02)


def choose(surface, names):
    eligible = []
    for name in names:
        primary = surface[name]['5-0']['windows']['calibration']
        if not passes(primary, surface[BASELINE]['5-0']['windows']['calibration'], .05):
            continue
        if all(passes(surface[name][s]['windows']['calibration'], surface[BASELINE][s]['windows']['calibration'], 0.)
               and surface[name][s]['windows']['calibration']['sharpe'] > surface[BASELINE][s]['windows']['calibration']['sharpe']
               for s in ('10-0', '5-1')):
            eligible.append(name)
    ordered = sorted(eligible, key=lambda k: (-surface[k]['5-0']['windows']['calibration']['sharpe'],
        surface[k]['5-0']['windows']['calibration']['annual_turnover'], k))
    return dict(selected=ordered[0] if ordered else BASELINE, eligible=ordered, fallback=not bool(ordered))


def run_grid(stage, workers):
    p = verify_implementation()
    filename = OUT/('calibration.json' if stage == 'calibration' else 'grid-results.json')
    surface = read(filename) if filename.exists() else {}
    if stage == 'evaluation':
        selection = read(OUT/'selection.json')
        if digest(OUT/'calibration.json') != selection['calibration_sha256']:
            raise ValueError('Training surface changed after selection')
    scenarios = TRAIN_SCENARIOS if stage == 'calibration' else SCENARIOS
    jobs = []
    for name, options in p['cells'].items():
        for cost, delay in scenarios:
            if f'{cost}-{delay}' in surface.get(name, {}):
                old = surface[name][f'{cost}-{delay}']
                if digest(ROOT/old['path']) != old['sha256']:
                    raise ValueError('Saved scenario changed')
                continue
            jobs.append((name, options, cost, delay, '2020-12-31' if stage == 'calibration' else None,
                         'calibration' if stage == 'calibration' else 'grid'))
    with ProcessPoolExecutor(max_workers=workers, initializer=init) as pool:
        for i, (name, scenario, row) in enumerate(pool.map(job, jobs), 1):
            surface.setdefault(name, {})[scenario] = row
            write(filename, surface)
            if i % 6 == 0 or i == 1:
                print(stage, i, '/', len(jobs), name, scenario, flush=True)
    if stage == 'calibration':
        if (OUT/'selection.json').exists():
            raise FileExistsError('Selection sealed already; do not reseal')
        write(OUT/'selection.json', dict(selected_at=datetime.now(UTC).isoformat(),
            calibration_sha256=digest(filename), protocol_sha256=digest(OUT/'protocol.json'),
            scheduled=choose(surface, [k for k, v in p['cells'].items() if v['holding'] == 'scheduled' and k != BASELINE]),
            restoring=choose(surface, [k for k, v in p['cells'].items() if v['holding'] == 'restore']),
            diagnostic=DIAGNOSTIC, rule=p['selection']))
        print('Training selections sealed', read(OUT/'selection.json'), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['freeze', 'seal', 'verify', 'calibration', 'evaluation'])
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    if args.stage in ('calibration', 'evaluation'):
        run_grid(args.stage, args.workers)
    else:
        {'freeze': freeze, 'seal': seal, 'verify': verify_implementation}[args.stage]()
