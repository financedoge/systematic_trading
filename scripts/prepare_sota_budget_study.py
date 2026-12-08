"""Pin current SOTA inputs for a finite, isolated budget-management study.

Only read-only local app/analytics calls are made. Existing executable recipes,
publications, monitoring membership and execution state are never changed.
Run once to prepare; repeat with --verify to verify the sealed source receipts.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import requests

from systematic_trading.lean.contracts import sha256, write_json
from systematic_trading.research.momentum_replay import checked_files, read_json, verify_usd_bundle


REPO = Path(__file__).resolve().parents[1]
OUT = REPO / 'research/sota-budget-20261201-v1'
WORK = REPO / 'var/research/sota-budget-20261201-v1'
EXPECTED_KEY = 'research_fr25_14_v1'
API = 'http://127.0.0.1:8000/api/v1'


def get_json(path):
    response = requests.get(API + path, timeout=90)
    response.raise_for_status()
    return response.json()


def role_receipt(payload):
    """Keep research role identity, excluding broker account and positions."""
    state = payload['state']
    return dict(revision=state['revision'], sota_key=state['sota_key'],
                active_version=state['active']['version'],
                allocations=state['active']['allocations'],
                pending=state['pending'] is not None)


def command_json(script, *args):
    result = subprocess.run([sys.executable, '-X', 'utf8', str(REPO / 'scripts' / script), *args],
                            cwd=REPO, check=False, capture_output=True, text=True, encoding='utf8')
    if result.returncode not in (0, 1):
        raise RuntimeError(f'{script} failed: {result.stderr}')
    return result.returncode, json.loads(result.stdout)


def present(reader, name):
    return name in reader.manifest or (reader.parent is not None and present(reader.parent, name))


def prepare():
    if (OUT / 'input-receipt.json').exists():
        raise FileExistsError('Input receipt already sealed; use --verify or a new study version.')
    from systematic_trading.config import AppSettings
    from systematic_trading.market_data.analytics_store import AnalyticsStore
    from systematic_trading.research.candidate_pool import audited_bar
    from systematic_trading.research.governed_inputs import GovernedInputs
    from systematic_trading.research.strategy_assets import demand, load_registry
    from systematic_trading.research.strategy_catalog import registered_strategy_definition

    role = role_receipt(get_json('/portfolio/strategy-control?summary=true'))
    if role['sota_key'] != EXPECTED_KEY:
        raise ValueError('Current SOTA changed; review the study scope before preparing inputs.')
    detail = get_json('/strategies/' + role['sota_key'])
    definition = registered_strategy_definition(role['sota_key']).to_dict()
    if detail['strategy_definition'] != definition or not detail['is_sota']:
        raise ValueError('Published SOTA definition and current registered contract differ.')
    parent = (REPO / detail['artifact_path']).resolve()
    if not parent.is_relative_to((REPO / 'var/tracked_strategies').resolve()):
        raise ValueError('Unexpected parent artifact location.')
    checked_files(parent, 'input_manifest.json')
    bundle = parent / 'bundles' / role['sota_key']
    verify_usd_bundle(bundle)
    spec, worker = read_json(bundle / 'spec.json'), read_json(parent / 'worker.json')
    if spec['recipe'] != definition:
        raise ValueError('Parent executable recipe and published definition differ.')
    if spec['input_manifest_sha256'] != sha256(parent / 'input_manifest.json'):
        raise ValueError('Bundle does not bind the verified parent input manifest.')
    if spec['protocol_sha256'] != sha256(parent / 'protocol.json'):
        raise ValueError('Bundle parent protocol differs.')
    source = detail['input_provenance']
    analytics = AnalyticsStore.from_settings(AppSettings())
    publication = analytics.publication('governance/catalog', source['batch'])
    if not publication or publication['version'] != source['batch']:
        raise ValueError('SOTA pinned price publication is unavailable.')
    latest = analytics.latest('governance/catalog')
    # The listed-universe publisher can advance a different catalog identity
    # without changing the completed SOTA publication. Pin the actual report's
    # immutable inputs; retain the latest global catalog as separate evidence.
    latest_provenance = json.loads(latest['provenance']) if latest else {}
    pin = dict(root=json.loads(publication['provenance'])['root'], batch=publication['version'])
    reader = GovernedInputs(Path(pin['root']), pin['batch'])
    symbols = sorted(worker['bars'])
    if symbols != sorted(source['universe']):
        raise ValueError('Worker and published SOTA universes differ.')
    days = [r['trade_date'] for r in worker['bars']['SPY']]
    if days != sorted(set(days)) or days[-1] != source['price_through']:
        raise ValueError('Parent date grid is not the published unique date grid.')
    fields = ('trade_date', 'open', 'high', 'low', 'close', 'volume')
    for symbol in symbols:
        rows = reader.rows(symbol, days[0], days[-1])
        if [r['trade_date'] for r in rows] != days:
            raise ValueError('Missing common-grid price dates: ' + symbol)
        for raw, name in ((False, 'bars'), (True, 'raw_bars')):
            expected = [audited_bar(r, raw=raw) for r in rows]
            if [{k: r[k] for k in fields} for r in expected] != [
                    {k: r[k] for k in fields} for r in worker[name][symbol]]:
                raise ValueError('Worker differs from governed publication: ' + symbol + '/' + name)

    arrays = dict(days=np.array(days), symbols=np.array(symbols))
    for field in ('open', 'high', 'low', 'close'):
        arrays[field] = np.array([[float(worker['bars'][s][i][field]) for s in symbols]
                                  for i in range(len(days))])
        arrays['raw_' + field] = np.array([[float(worker['raw_bars'][s][i][field]) for s in symbols]
                                           for i in range(len(days))])
    arrays['volume'] = np.array([[worker['raw_bars'][s][i]['volume'] for s in symbols]
                                 for i in range(len(days))])
    benchmarks = {}
    for symbol in ('URTH', 'BIL'):
        available = present(reader, f'bars/{symbol}.jsonl.gz')
        rows = {r['trade_date']: r for r in reader.rows(symbol, days[0], days[-1])} if available else {}
        for field in ('open', 'high', 'low', 'close'):
            arrays[symbol.lower() + '_' + field] = np.array([
                rows[d].get('adjusted_' + field) if d in rows and rows[d].get('adjusted_' + field) is not None
                else np.nan for d in days], dtype=float)
        missing = [d for d in days if d >= spec['start_date'] and (d not in rows or any(
            rows[d].get('adjusted_' + f) is None for f in ('open', 'high', 'low', 'close')))]
        benchmarks[symbol] = dict(published=available, rows=len(rows),
                                  missing_replay_dates=missing,
                                  complete_from_parent_start=not missing)
    if not benchmarks['URTH']['complete_from_parent_start']:
        raise ValueError('URTH parent benchmark has incomplete governed coverage.')

    # Verified parent USD snapshots; no nearest-vintage substitution is performed.
    usd = source['usd']
    usd_root = Path(usd['root'])
    if sha256(usd_root / 'manifest.json') != usd['batch']:
        raise ValueError('USD input manifest differs.')
    checked_files(usd_root, 'manifest.json')
    if read_json(usd_root / 'snapshots.json') != worker['usd']['snapshots']:
        raise ValueError('Worker USD vintage snapshots differ from publication.')

    _, impact = command_json('check_strategy_dependencies.py', '--key', role['sota_key'], '--action', 'modify')
    if impact['issues']:
        raise ValueError('Existing strategy dependency contracts do not validate.')
    registry = load_registry()
    inherited = demand([role['sota_key']], registry)
    searches = {}
    for term in ('momentum', 'financial', 'volatility', 'covariance', 'budget', 'prices'):
        code, found = command_json('check_strategy_assets.py', '--search', term)
        if code:
            raise ValueError('Asset search failed: ' + term)
        searches[term] = {key: row['sha256'] for key, row in found.items()}
    review = dict(search_terms=list(searches), search_results=searches,
                  inspected_assets=sorted(inherited['contracts']), inherited_pins=inherited['contracts'],
                  direct_parent_inputs=registry['composites'][role['sota_key']],
                  decision='Reuse every frozen FR25 signal/model provider and published price basis. '
                           'Study-only covariance allocation and virtual budgets are new construction policies; '
                           'do not alter or migrate the active composite.',
                  parent_reuse_review=registry['reuse_reviews'][role['sota_key']])
    if role_receipt(get_json('/portfolio/strategy-control?summary=true')) != role:
        raise ValueError('SOTA/allocation roles changed during input verification.')

    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(WORK / 'inputs.npz', **arrays)
    write_json(WORK / 'monthly.json', read_json(bundle / 'decisions.json'))
    write_json(WORK / 'recipe.json', spec['recipe'])
    write_json(WORK / 'parent-reference.json', dict(parent=str(parent), bundle=str(bundle),
               definition=definition, source=source,
               parent_spec={k:v for k,v in spec.items() if k != 'recipe'},
               parent_detail_summary={k:detail[k] for k in (
                   'strategy_id', 'name', 'start_date', 'end_date', 'accounting_currency',
                   'annualized_return', 'sharpe', 'max_drawdown', 'observations', 'warnings')}))
    write_json(OUT / 'dependency-impact.json', impact)
    write_json(OUT / 'reuse-review.json', review)
    baseline_oracle = parent / 'python' / (role['sota_key'] + '.json')
    input_paths = [parent / 'worker.json', parent / 'input_manifest.json', parent / 'protocol.json', baseline_oracle,
                   bundle / 'manifest.json', bundle / 'spec.json', bundle / 'decisions.json',
                   WORK / 'inputs.npz', WORK / 'monthly.json', WORK / 'recipe.json', WORK / 'parent-reference.json',
                   OUT / 'dependency-impact.json', OUT / 'reuse-review.json']
    receipt = dict(schema_version=1, study=OUT.name, captured_at=datetime.now(UTC).isoformat(),
                   role=role, key=role['sota_key'], parent=str(parent), bundle=str(bundle), price_pin=pin,
                   baseline_oracle=str(baseline_oracle),
                   latest_global_catalog=dict(version=latest['version'],
                       cutoff=latest_provenance.get('cutoff'), published_at=str(latest['published_at'])) if latest else None,
                   parent_calculation_status=detail['calculation_status'],
                   history_start=days[0], parent_start=spec['start_date'], end=days[-1],
                   symbols=symbols, observations=len(days), benchmarks=benchmarks,
                   source_sha256={str(Path(__file__).resolve()): sha256(Path(__file__))},
                   inputs={str(p.resolve()): sha256(p) for p in input_paths},
                   verified_governed_files=reader.used,
                   parent_financial_pin=worker['economic']['pin'], parent_usd_pin=usd,
                   limitations=[
                       'Historical adjusted prices are reconstructed vintages; publication availability remains uncertified.',
                       'Historical macro uses explicit archive_daily assumptions; actual first_seen applies prospectively.',
                       'Daily theoretical targets require a separately declared historical monthly macro carry policy.',
                       'USD research accounting uses whole adjusted units and no FX; no claim about CNH realized PnL.',
                       'Previously inspected history is retrospective; no untouched holdout claim.',
                       'This current-SOTA scope has 14 candidates, not a full-pool new-universe study.',
                       'Missing benchmark observations remain NaN; no filled or substituted prices.'])
    write_json(OUT / 'input-receipt.json', receipt)
    verify()
    print(json.dumps(dict(role=role, parent=str(parent), price_pin=pin,
                          history_start=days[0], parent_start=spec['start_date'], end=days[-1],
                          symbols=symbols, observations=len(days),
                          benchmark_complete={k:v['complete_from_parent_start'] for k,v in benchmarks.items()}), indent=2))


def verify():
    receipt = read_json(OUT / 'input-receipt.json')
    for name in ('source_sha256', 'inputs'):
        for path, expected in receipt[name].items():
            if sha256(Path(path)) != expected:
                raise ValueError('Sealed study input changed: ' + path)
    parent = Path(receipt['parent'])
    checked_files(parent, 'input_manifest.json')
    verify_usd_bundle(Path(receipt['bundle']))
    from systematic_trading.research.governed_inputs import GovernedInputs
    reader = GovernedInputs(Path(receipt['price_pin']['root']), receipt['price_pin']['batch'])
    for symbol in [*receipt['symbols'], *(k for k,v in receipt['benchmarks'].items() if v['published'])]:
        reader.rows(symbol, receipt['history_start'], receipt['end'])
    if reader.used != receipt['verified_governed_files']:
        raise ValueError('Verified governed source hashes changed.')
    print('Verified sealed parent, governed prices and isolated study input hashes.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    verify() if args.verify else prepare()
