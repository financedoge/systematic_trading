"""Verify the implemented feature workspace against frozen audited decisions.

Read-only serial comparisons, or isolated native preparation into new diagnostic
roots. Never modifies the reference publication or invokes broker operations.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time

from profile_shared_features import load_inputs, digest, peak_memory, sha256, PUBLICATION, REPO

OUTPUT = REPO / "var/maintenance/shared-feature-implementation-20261118"


def serial(args):
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    usd, expected, days, manifests = load_inputs(args.root, args.days)
    enabled = args.mode == "enabled"
    usd.targets_worker(days[0], reuse_features=enabled)
    stats, results = [], []
    started, cpu = time.perf_counter(), time.process_time()
    for day in days:
        counters = {}
        results.append(usd.targets_worker(day, reuse_features=enabled, feature_diagnostics=counters))
        stats.append(counters)
    wall, cpu = time.perf_counter() - started, time.process_time() - cpu
    cases = 0
    for day, values in results:
        for key, value in values.items():
            if value != expected[key][day]:
                raise AssertionError((day, key, args.mode))
            cases += 1
    if enabled and any(not row['closed'] or any(row[k] for k in
            ('retained_results', 'retained_bar_references', 'retained_windows', 'retained_sequences')) for row in stats):
        raise AssertionError('Workspace retained data after decision')
    result = dict(mode=args.mode, wall_seconds=wall, cpu_seconds=cpu, peak_working_set_bytes=peak_memory(),
        identical_target_cases=cases, output_sha256=digest(results), first_day=days[0], last_day=days[-1],
        workspace=dict(hits=sum(row.get('hits', 0) for row in stats), misses=sum(row.get('misses', 0) for row in stats),
            bypasses=sum(row.get('bypasses', 0) for row in stats),
            peak_results=max(row.get('peak_results', 0) for row in stats),
            peak_bar_references=max(row.get('peak_bar_references', 0) for row in stats),
            peak_result_bytes=max(row.get('peak_result_bytes', 0) for row in stats), all_closed=True),
        input_manifest_sha256=sha256(args.root / 'input_manifest.json'), bundle_manifest_sha256=manifests,
        code_hashes=calculation_code_hashes())
    result_path = args.result or args.output / (args.mode + '.json')
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k not in ('code_hashes', 'bundle_manifest_sha256')}), flush=True)


def native(args):
    from systematic_trading.lean.contracts import write_json
    from systematic_trading.research.momentum_replay import checked_files
    from systematic_trading.research.native_usd_preparation import prepare
    checked_files(args.root, 'input_manifest.json')
    data = json.loads((args.root / 'worker.json').read_text())
    protocol = json.loads((args.root / 'protocol.json').read_text())
    rows = []
    for enabled in (False, True):
        root = args.output / ('native-enabled' if enabled else 'native-disabled')
        root.mkdir(parents=True, exist_ok=False)
        shutil.copytree(REPO / 'src/systematic_trading', root / 'source/systematic_trading',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        write_json(root / 'worker.json', dict(data, feature_reuse_enabled=enabled))
        write_json(root / 'protocol.json', protocol)
        write_json(root / 'input_manifest.json', {p.relative_to(root).as_posix(): sha256(p)
                   for p in root.rglob('*') if p.is_file()})
        receipt = {}
        economic = prepare(root, start=protocol['config']['calculation']['start'],
            cost=protocol['config']['calculation']['transaction_cost_bps'], max_workers=args.workers, receipt=receipt)
        checked_files(root, 'input_manifest.json')
        decisions = 0
        for key, result in economic.items():
            expected = json.loads((args.root / 'python' / (key + '.json')).read_text())
            comparable = lambda r: {k: v for k, v in r.items() if k != 'elapsed_seconds'}
            if comparable(expected) != comparable(result):
                raise AssertionError(('economic replay changed', key, enabled))
            old = json.loads((args.root / 'bundles' / key / 'decisions.json').read_text())
            actual = json.loads((root / 'bundles' / key / 'decisions.json').read_text())
            if old != actual:
                raise AssertionError(('decisions changed', key, enabled))
            decisions += len(actual)
        rows.append(dict(enabled=enabled, receipt=receipt, identical_decisions=decisions,
                         identical_complete_economic_outputs=len(economic), root=str(root)))
        (args.output / 'native-parity.json').write_text(json.dumps(rows, indent=2) + '\n')
        print(json.dumps(rows[-1]), flush=True)


def latest(args):
    # Each interpreter imports exactly one source generation. The old executable
    # bundle remains immutable; both legs read the same verified worker inputs.
    code = '''
import json, sys
from pathlib import Path
from systematic_trading.lean.strategy import targets_for_day
from systematic_trading.research.momentum_replay import checked_files
from systematic_trading.research.strategy_catalog import StrategyDefinition
from systematic_trading.research.tracked_runtime import next_session
import systematic_trading.lean.strategy as source
root = Path(sys.argv[1])
checked_files(root, 'input_manifest.json')
data = json.loads((root / 'worker.json').read_text())
day = next_session(data['bars']['SPY'][-1]['trade_date'])
results = {}
for value in data['definitions']:
    definition = StrategyDefinition.from_dict(value)
    needs_rolling = any(o.kind in ('rolling_model', 'financial_rank_selection') for o in definition.overlays)
    targets = targets_for_day(data['bars'], day, definition=definition,
        base_tree_models=data['rolling'] if needs_rolling else None,
        usd_models=data['usd'], economic_models=data['economic'], raw_rows=data['raw_bars'])
    results[definition.key] = [t.model_dump(mode='json') for t in targets]
Path(sys.argv[2]).write_text(json.dumps(dict(day=str(day), targets=results, source=source.__file__), indent=2))
'''
    rows = []
    for name, source in (('frozen', args.root / 'source'), ('current', REPO / 'src')):
        result = args.output / ('latest-' + name + '.json')
        subprocess.run([sys.executable, '-c', code, str(args.root.resolve()), str(result.resolve())],
                       env=dict(os.environ, PYTHONPATH=str(source.resolve())), cwd=REPO, check=True)
        rows.append(json.loads(result.read_text()))
        if not Path(rows[-1]['source']).resolve().is_relative_to(source.resolve()):
            raise AssertionError('Incorrect imported source generation')
    if rows[0]['day'] != rows[1]['day'] or rows[0]['targets'] != rows[1]['targets']:
        raise AssertionError('Latest targets changed')
    summary = dict(day=rows[0]['day'], identical_strategies=len(rows[0]['targets']),
                   output_sha256=digest(rows[0]['targets']), sources=[r['source'] for r in rows])
    (args.output / 'latest-parity.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=REPO / 'var/tracked_strategies' / PUBLICATION / 'm1_14')
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--days', type=int, default=131)
    parser.add_argument('--mode', choices=['enabled', 'disabled', 'native', 'latest'])
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--result', type=Path)
    args = parser.parse_args()
    if args.days < 1 or args.workers < 1:
        raise ValueError('Days and workers must be positive')
    args.output.mkdir(parents=True, exist_ok=True)
    if args.mode == 'native':
        native(args)
    elif args.mode == 'latest':
        latest(args)
    elif args.mode:
        serial(args)
    else:
        rows = []
        for i, mode in enumerate(['disabled', 'enabled', 'enabled', 'disabled']):
            result = args.output / f'{i}-{mode}.json'
            subprocess.run([sys.executable, __file__, '--root', str(args.root.resolve()), '--mode', mode,
                '--days', str(args.days), '--result', str(result.resolve())], check=True, cwd=REPO)
            rows.append(json.loads(result.read_text()))
        if len({r['output_sha256'] for r in rows}) != 1:
            raise AssertionError('Mode outputs differ')
        means = {mode: statistics.mean(r['wall_seconds'] for r in rows if r['mode'] == mode)
                 for mode in ('disabled', 'enabled')}
        summary = dict(legs=rows, mean_wall_seconds=means, elapsed_reduction=1-means['enabled']/means['disabled'])
        (args.output / 'implemented-abba.json').write_text(json.dumps(summary, indent=2) + '\n')
        print(json.dumps({k: v for k, v in summary.items() if k != 'legs'}), flush=True)


if __name__ == '__main__':
    main()
