"""Build causal daily FR25 targets for the isolated budget study; no portfolio run."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
import gzip
import json
import os
from pathlib import Path
import sys
import time
import traceback

for _name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_name] = '1'

from prepare_sota_budget_study import OUT, REPO, WORK, verify
from systematic_trading.lean.contracts import sha256, write_json
from systematic_trading.research.momentum_replay import read_json


KEY = 'research_fr25_14_v1'


def initialize(parent):
    from systematic_trading.live.trading_calendar import next_us_trading_day
    from systematic_trading.research import usd_monitored as model
    model.worker_init(parent)
    model._WORK['definitions'] = [d for d in model._WORK['definitions'] if d['key'] == KEY]
    if len(model._WORK['definitions']) != 1:
        raise ValueError('Expected precisely one preserved FR25 definition')
    model._WORK['days'].append(str(next_us_trading_day(date.fromisoformat(model._WORK['days'][-1]))))


def compute(day):
    from systematic_trading.research import usd_monitored as model
    from systematic_trading.research.usd_tracking import FIRST_FIT, select_snapshot
    try:
        _, rows = model.targets_worker(day, allow_monthly_fallback=True, selection_diagnostics=True)
        result = rows[KEY]
        data = model._WORK
        known = result['known_through']
        cutoff = max(d for d in data['days'] if d[:7] < day[:7])
        models = data['economic']['models']
        source = day if day in models else None
        if source is None:
            candidates = [d for d, row in models.items() if d <= day and row['known_through'] == cutoff]
            if len(candidates) != 1:
                raise ValueError('Ambiguous/missing financial monthly source')
            source = candidates[0]
        financial = models[source]
        usd = None
        if known >= FIRST_FIT:
            snapshot = select_snapshot(data['usd']['snapshots'], known,
                                       monthly_fallback=cutoff if known != cutoff else None)
            usd = dict(fit_close=cutoff, source_known_through=snapshot['known_through'],
                       vintage=snapshot['vintage_date'], carried=snapshot['known_through'] != known,
                       age_days=(date.fromisoformat(known)-date.fromisoformat(snapshot['known_through'])).days)
        return day, dict(signal_session=result['signal_session'], known_through=known,
                         weights={t['symbol']:t['target_weight'] for t in result['targets']},
                         targets=result['targets'], selection=result['selection']['observation'],
                         selection_details=result['selection'],
                         macro_provenance=dict(
                             policy='exact_else_previous_monthly; source dates preserved; no daily macro refit',
                             financial_source_session=source,
                             financial_known_through=financial['known_through'],
                             financial_carried=source != day, financial_ready=financial['ready'],
                             financial_availability=financial.get('availability'),
                             financial_last_label_end=financial.get('last_label_end'),
                             financial_age_days=(date.fromisoformat(known)-date.fromisoformat(financial['known_through'])).days,
                             usd=usd))
    except Exception as exc:
        raise RuntimeError('Daily target failed on ' + day + ': ' + str(exc)) from exc


def implementation_hashes():
    """Hash actual loaded calculation modules; excludes unrelated new research files."""
    paths = {Path(module.__file__).resolve() for name, module in list(sys.modules.items())
             if name.startswith('systematic_trading') and getattr(module, '__file__', '').endswith('.py')}
    paths.update((Path(__file__).resolve(), REPO/'scripts/prepare_sota_budget_study.py'))
    return {str(p):sha256(p) for p in sorted(paths)}


def build(workers):
    target_path, receipt_path = WORK/'targets.json.gz', OUT/'target-receipt.json'
    if target_path.exists() or receipt_path.exists():
        raise FileExistsError('Preserve existing target evidence; use --verify or a new study version.')
    verify()
    pinned = read_json(OUT/'input-receipt.json')
    monthly = read_json(WORK/'monthly.json')
    if pinned['key'] != KEY:
        raise ValueError('Prepared SOTA key differs')
    initialize(pinned['parent'])
    from systematic_trading.research import usd_monitored as model
    days = [d for d in model._WORK['days'] if d >= pinned['parent_start']]
    # Exercise early, USD-enabled and latest paths before freezing loaded code.
    pilots = sorted({days[0], next(d for d in days if d >= '2024-04-01'), days[-1]})
    for d in pilots:
        compute(d)
    sources = implementation_hashes()
    started = time.perf_counter()
    tape = {}
    print(f'Building {len(days)} causal daily targets with {workers} workers; three pilots passed.', flush=True)
    with ProcessPoolExecutor(max_workers=workers, initializer=initialize, initargs=(pinned['parent'],)) as pool:
        for i, (day, row) in enumerate(pool.map(compute, days, chunksize=8), 1):
            tape[day] = row
            if i % 100 == 0 or i == len(days):
                print('Daily targets', i, '/', len(days), 'elapsed seconds', round(time.perf_counter()-started), flush=True)
    checks = []
    for day, row in monthly.items():
        if day not in tape:
            raise ValueError('Monthly decision missing from daily tape: ' + day)
        expected = {t['symbol']:t['target_weight'] for t in row['targets']}
        actual = tape[day]
        if expected != actual['weights'] or row['known_through'] != actual['known_through']:
            raise ValueError('Exact monthly target-string parity failed: ' + day)
        checks.append(day)
    for path, expected in sources.items():
        if sha256(Path(path)) != expected:
            raise ValueError('Calculation source changed during daily target generation: ' + path)
    verify()
    raw = json.dumps(tape, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf8')
    target_path.write_bytes(gzip.compress(raw, mtime=0))
    receipt = dict(schema_version=1, key=KEY, completed_at=datetime.now(UTC).isoformat(),
                   target_file=str(target_path), sha256=sha256(target_path),
                   input_receipt_sha256=sha256(OUT/'input-receipt.json'),
                   decisions=len(tape), first=min(tape), last=max(tape),
                   last_known_through=tape[max(tape)]['known_through'],
                   exact_monthly_targets=len(checks), monthly_dates=checks,
                   source_sha256=sources, workers=workers, elapsed_seconds=time.perf_counter()-started,
                   source_policies=dict(financial='Exact frozen decision else prior completed monthly decision',
                                        usd='Exact frozen prior-close snapshot else prior completed monthly snapshot',
                                        prices='New completed prior-close observations only'),
                   financial_carried=sum(r['macro_provenance']['financial_carried'] for r in tape.values()),
                   financial_unready=sum(not r['macro_provenance']['financial_ready'] for r in tape.values()),
                   usd_active=sum(r['macro_provenance']['usd'] is not None for r in tape.values()),
                   usd_carried=sum(bool((r['macro_provenance']['usd'] or {}).get('carried')) for r in tape.values()),
                   performance_calculated=False)
    write_json(receipt_path, receipt)
    print('Target tape sealed; exact monthly parity:', len(checks), 'compressed bytes:', target_path.stat().st_size, flush=True)


def verify_targets():
    verify()
    receipt = read_json(OUT/'target-receipt.json')
    if sha256(OUT/'input-receipt.json') != receipt['input_receipt_sha256']:
        raise ValueError('Prepared input receipt changed')
    if sha256(Path(receipt['target_file'])) != receipt['sha256']:
        raise ValueError('Target tape changed')
    for path, expected in receipt['source_sha256'].items():
        if sha256(Path(path)) != expected:
            raise ValueError('Target calculation implementation changed: ' + path)
    print('Target receipt, source and tape verified.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, choices=range(2, 5), default=4)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    try:
        verify_targets() if args.verify else build(args.workers)
    except Exception:
        failure = WORK / ('target-failure-' + datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ') + '.json')
        write_json(failure, dict(at=datetime.now(UTC).isoformat(), traceback=traceback.format_exc(),
                                runner_sha256=sha256(Path(__file__))))
        raise
