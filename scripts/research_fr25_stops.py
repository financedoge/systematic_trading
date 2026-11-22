"""Finite, research-only per-holding FR25 trailing stops; no broker mutations."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from decimal import Decimal as D
import json
import os
from pathlib import Path
import time

for variable in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[variable] = '1'

import numpy as np
import pandas as pd
import requests

from research_cash_relative_retest import digest, gzread, gzwrite, metric, read, write
from systematic_trading.backtest.accounting import CashLedger, FxConverter, quantize_money
from systematic_trading.backtest.engine import DailyBacktestEngine
from systematic_trading.domain.portfolio import AllocationTarget, CashBalance
from systematic_trading.research.momentum_replay import checked_files, verify_usd_bundle

REPO = Path(__file__).resolve().parents[1]
OUT = REPO/'research/fr25-stops-20261122-v1'
WORK = REPO/'var/research/fr25-stops-20261122-v1'
KEY = 'research_fr25_14_v1'
START = '2018-01-02'
FIXED = [f'fixed-{x:g}' for x in (.03, .05, .075, .10, .15, .20)]
ADAPTIVE = [f'adaptive-{h}-{k:g}' for h in (21, 63, 252, 1260) for k in (.75, 1., 1.5)]
SCENARIOS = [(5, 0), (10, 0), (20, 0), (5, 1), (10, 1), (20, 1)]


def prepare():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Preserve sealed protocol; use targets or run')
    from systematic_trading.config import AppSettings
    from systematic_trading.market_data.analytics_store import AnalyticsStore
    from systematic_trading.research.governed_inputs import GovernedInputs
    from systematic_trading.research.candidate_pool import audited_bar
    from systematic_trading.research.strategy_assets import demand, load_registry
    from systematic_trading.research.strategy_dependencies import inspection
    from systematic_trading.storage import create_trading_store
    app = requests.get('http://127.0.0.1:8000/api/v1/strategies/'+KEY, timeout=60)
    app.raise_for_status()
    detail = app.json()
    parent = REPO/detail['artifact_path']
    checked_files(parent, 'input_manifest.json')
    bundle = parent/'bundles'/KEY
    verify_usd_bundle(bundle)
    worker = read(parent/'worker.json')
    settings = AppSettings()
    publication = AnalyticsStore.from_settings(settings).publication(
        'governance/catalog', detail['input_provenance']['batch'])
    if not publication or publication['version'] != detail['input_provenance']['batch']:
        raise ValueError('The app publication is unavailable')
    pin = dict(root=json.loads(publication['provenance'])['root'], batch=publication['version'])
    reader = GovernedInputs(Path(pin['root']), pin['batch'])
    symbols = sorted(worker['bars'])
    days = [r['trade_date'] for r in worker['bars']['SPY']]
    fields = ('trade_date', 'open', 'high', 'low', 'close', 'volume')
    for s in symbols:
        rows = reader.rows(s, days[0], days[-1])
        for raw, name in ((False, 'bars'), (True, 'raw_bars')):
            expected = [audited_bar(r, raw=raw) for r in rows]
            if [{k:r[k] for k in fields} for r in expected] != [{k:r[k] for k in fields} for r in worker[name][s]]:
                raise ValueError('Worker differs from governed publication: '+s+'/'+name)
    urth = reader.rows('URTH', days[0], days[-1])
    urth = {r['trade_date']:r for r in urth}
    if any(d not in urth for d in days if d>=START):
        raise ValueError('Benchmark coverage differs')
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    a = {f:np.array([[float(worker['bars'][s][i][f]) for s in symbols] for i in range(len(days))])
         for f in ('open', 'high', 'low', 'close')}
    a.update(days=np.array(days), symbols=np.array(symbols),
             volume=np.array([[worker['raw_bars'][s][i]['volume'] for s in symbols] for i in range(len(days))]),
             urth_open=np.array([urth[d]['adjusted_open'] if d in urth else np.nan for d in days]),
             urth_close=np.array([urth[d]['adjusted_close'] if d in urth else np.nan for d in days]))
    np.savez_compressed(WORK/'inputs.npz', **a)
    write(WORK/'monthly.json', read(bundle/'decisions.json'))
    write(WORK/'recipe.json', read(bundle/'spec.json')['recipe'])
    # Reference the protected worker once; do not duplicate model/source bundles.
    source_files = [Path(__file__), REPO/'scripts/research_cash_relative_retest.py',
                    *sorted((REPO/'src/systematic_trading').rglob('*.py'))]
    inputs = {str(p.resolve()):digest(p) for p in [parent/'worker.json', parent/'input_manifest.json',
              WORK/'inputs.npz', WORK/'monthly.json', WORK/'recipe.json']}
    assets = demand([KEY])
    reg = load_registry()
    p = dict(study=OUT.name, registered_at=pd.Timestamp.now(tz='UTC').isoformat(),
             start=START, end=days[-1], parent=str(parent), price_pin=pin,
             protocol_document_sha256=digest(REPO/'docs/fr25-stop-rotation-20261122.md'),
             fixed=FIXED, adaptive=ADAPTIVE, scenarios=SCENARIOS,
             source_sha256={str(f.relative_to(REPO)):digest(f) for f in source_files},
             inputs=inputs, verified_governed_files=reader.used,
             reuse_reviews=[dict(searched='stop / FR25 composite', inspected=assets['contracts'],
                  incompatible={'broadtrend-signals-v1':reg['assets']['broadtrend-signals-v1']['sha256']},
                  decision='Reuse FR25 providers; separate backward-only trailing-distance research function')],
             limitations=['Reconstructed adjusted price vintages; historical dissemination uncertified.',
               'Previously studied histories: chronological validation is not untouched OOS.',
               'Monthly financial/USD forecast fallback with refreshed price ranks; no daily macro refit.',
               'USD whole adjusted units, zero cash yield, daily-close stops, full next-open gaps.',
               'Timing-only test on all 14 allocated FR25 candidates; no broader-pool transfer claim.'])
    write(OUT/'dependency-impact.json', inspection(settings, create_trading_store(settings), key=KEY, action='modify'))
    write(OUT/'protocol.json', p)
    print('Pinned', pin['batch'], days[0], days[-1], 'symbols', len(symbols), flush=True)


def validate():
    p = read(OUT/'protocol.json')
    for path, expected in p['inputs'].items():
        if digest(Path(path)) != expected:
            raise ValueError('Input changed: '+path)
    amendments = read(OUT/'source-amendments.json') if (OUT/'source-amendments.json').exists() else {}
    for path, expected in p['source_sha256'].items():
        if path in amendments:
            amendment = amendments[path]
            if amendment['original_sha256'] != expected:
                raise ValueError('Invalid source amendment lineage')
            expected = amendment['corrected_sha256']
        if digest(REPO/path) != expected:
            raise ValueError('Source changed: '+path)
    if digest(REPO/'docs/fr25-stop-rotation-20261122.md') != p['protocol_document_sha256']:
        raise ValueError('Protocol changed')
    return p


def target_init(parent):
    from systematic_trading.research import usd_monitored as m
    from systematic_trading.live.trading_calendar import next_us_trading_day
    m.worker_init(parent)
    m._WORK['definitions'] = [d for d in m._WORK['definitions'] if d['key'] == KEY]
    m._WORK['days'].append(str(next_us_trading_day(date.fromisoformat(m._WORK['days'][-1]))))


def target_job(day):
    from systematic_trading.research import usd_monitored as m
    _, rows = m.targets_worker(day, allow_monthly_fallback=True, selection_diagnostics=True)
    row = rows[KEY]
    return day, dict(known_through=row['known_through'],
                    weights={t['symbol']:t['target_weight'] for t in row['targets']},
                    selection=row['selection']['observation'])


def targets():
    p = validate()
    if (OUT/'target-receipt.json').exists():
        if digest(WORK/'targets.json.gz') != read(OUT/'target-receipt.json')['sha256']:
            raise ValueError('Target tape changed')
        return
    a = dict(np.load(WORK/'inputs.npz'))
    from systematic_trading.live.trading_calendar import next_us_trading_day
    days = [d for d in a['days'].tolist() if d >= START]
    days.append(str(next_us_trading_day(date.fromisoformat(days[-1]))))
    tape = {}
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=2, initializer=target_init, initargs=(p['parent'],)) as pool:
        for i, (day, row) in enumerate(pool.map(target_job, days, chunksize=8), 1):
            tape[day] = row
            if i % 100 == 0:
                print('Daily ranking', i, '/', len(days), 'seconds', round(time.perf_counter()-started), flush=True)
    monthly = read(WORK/'monthly.json')
    checked = 0
    for d, row in monthly.items():
        if d in tape:
            if tape[d]['weights'] != {t['symbol']:t['target_weight'] for t in row['targets']}:
                raise ValueError('Monthly target parity failed: '+d)
            checked += 1
    gzwrite(WORK/'targets.json.gz', tape)
    write(OUT/'target-receipt.json', dict(sha256=digest(WORK/'targets.json.gz'), decisions=len(tape),
         exact_monthly_targets=checked, elapsed_seconds=time.perf_counter()-started))
    print('Exact monthly target parity', checked, flush=True)


def thresholds(close):
    """At row t only closes <=t enter; simulator uses row t-1 to test t."""
    frame = pd.DataFrame(close)
    drawdown = 1-frame/frame.rolling(21, min_periods=21).max()
    result = {'monthly':np.full(close.shape, np.nan)}
    for name in FIXED:
        result[name] = np.full(close.shape, float(name.split('-')[1]))
    for h in (21, 63, 252, 1260):
        q = drawdown.rolling(h, min_periods=h).quantile(.90).to_numpy()
        for k in (.75, 1., 1.5):
            result[f'adaptive-{h}-{k:g}'] = np.clip(q*k, .03, .25)
    return result


class Study:
    def __init__(self):
        from systematic_trading.research.momentum_replay import usd_instruments
        self.a = dict(np.load(WORK/'inputs.npz'))
        self.days = self.a['days'].tolist()
        self.symbols = self.a['symbols'].tolist()
        self.tape = gzread(WORK/'targets.json.gz')
        self.monthly = read(WORK/'monthly.json')
        self.levels = thresholds(self.a['close'])
        self.members = {s:v for s,v in usd_instruments(read(WORK/'recipe.json')).items() if s in self.symbols}
        self.prices = {f:[{s:quantize_money(D(str(self.a[f][i,j]))) for j,s in enumerate(self.symbols)}
                         for i in range(len(self.days))] for f in ('open', 'close')}
        self.start = self.days.index(START)
        self.converter = FxConverter({'USD':D(1)})

    def run(self, policy, cost=5, delay=0, *, switches=None, cash_exit=False, until=None, removed=()):
        """Path-dependent stops use actual fills; accounting delegates to app primitives."""
        from systematic_trading.domain.execution import OrderRequest
        engine = DailyBacktestEngine()
        ledger = CashLedger([CashBalance(currency='USD', amount=D(1_000_000))])
        positions = {}
        peak, stop, banned = {}, {}, set()
        fills, events, paths, audits, schedule = [], [], [], [], {}
        pending = None
        deferred_monthly = None
        end = len(self.days) if until is None else int(np.searchsorted(self.a['days'], until, side='right'))
        running = policy
        previous_nav = D(1_000_000)
        previous_close = self.prices['close'][self.start-1]
        cumulative = np.zeros(len(self.symbols))
        for t in range(self.start-1, end):
            day = self.days[t]
            closing, opening = self.prices['close'][t], self.prices['open'][t]
            fee_today, turnover, contribution = 0., 0., np.zeros(len(self.symbols))
            before_q = {s:p.quantity for s,p in positions.items()}
            if t >= self.start:
                for s,q in before_q.items():
                    contribution[self.symbols.index(s)] = float(q*(closing[s]-previous_close[s]))
            if pending is not None and pending['due'] == t:
                row = pending
                pending = deferred_monthly
                deferred_monthly = None
                reference = self.prices['close'][t-1]
                cash = ledger.total_in_cnh(self.converter)
                nav_ref = cash+sum(p.quantity*reference[s] for s,p in positions.items())
                for s,p in positions.items():
                    p.market_price = reference[s]
                if row['kind'] == 'monthly':
                    targets = [AllocationTarget(symbol=s, target_weight=D(w), sleeve='fr25-stop-research',
                                 rationale='Frozen monthly FR25 with stop exclusions') for s,w in row['weights'].items()
                               if s not in removed]
                    orders = engine._proposal_builder.build(as_of=date.fromisoformat(day),
                        intended_trade_date=date.fromisoformat(day), sleeve='fr25-stop-research',
                        positions=list(positions.values()), cash=ledger.snapshot(), instruments=self.members,
                        prices=reference, fx_to_cnh={'USD':D(1)}, targets=targets).orders
                else:
                    orders = []
                    for old,new,budget in row['replacements']:
                        if old in positions:
                            orders.append(OrderRequest(symbol=old, side='sell', quantity=positions[old].quantity,
                                currency='USD', reference_price=reference[old], order_type='market',
                                notional_cnh=positions[old].quantity*reference[old], rationale='Trailing stop exit'))
                        if new is not None and new not in removed:
                            qty = int(D(budget)/reference[new])
                            if qty:
                                orders.append(OrderRequest(symbol=new, side='buy', quantity=qty,
                                    currency='USD', reference_price=reference[new], order_type='market',
                                    notional_cnh=qty*reference[new], rationale='Fresh-rank slot replacement'))
                # Target encoding for independent replay of these exact requested quantities.
                desired = {s:p.quantity for s,p in positions.items()}
                for o in orders:
                    desired[o.symbol] = desired.get(o.symbol, 0)+(o.quantity if o.side.value=='buy' else -o.quantity)
                open_nav = cash+sum(p.quantity*opening[s] for s,p in positions.items())
                engine._apply_orders(orders=orders, positions=positions, ledger=ledger, instruments=self.members,
                                     converter=self.converter, execution_prices=opening,
                                     transaction_cost_rate=D(cost)/10000)
                after_q = {s:p.quantity for s,p in positions.items()}
                for s in sorted(set(before_q)|set(after_q)):
                    qty = after_q.get(s,0)-before_q.get(s,0)
                    if not qty:
                        continue
                    fee = quantize_money(quantize_money(abs(qty)*opening[s])*D(cost)/10000)
                    fills.append(dict(date=day, known_through=row['known'], symbol=s, quantity=qty,
                                      price=str(opening[s]), fee=str(fee), reason=row['kind']))
                    fee_today += float(fee)
                    turnover += float(abs(qty)*opening[s]/open_nav)
                    signed_notional = quantize_money(abs(qty)*opening[s])*(1 if qty>0 else -1)
                    contribution[self.symbols.index(s)] += float(qty*closing[s]-signed_notional-fee)
                for s in list(stop):
                    if s not in positions:
                        stop.pop(s); peak.pop(s)
                for s in positions:
                    if s not in peak:
                        j = self.symbols.index(s)
                        peak[s] = float(opening[s])
                        dist = self.levels[running][t-1,j]
                        stop[s] = peak[s]*(1-dist) if np.isfinite(dist) else 0.
                schedule[day] = dict(known_through=row['known'], kind=row['kind'],
                    desired=desired, nav_reference=str(nav_ref), reference={s:str(v) for s,v in reference.items()})
            cash = ledger.total_in_cnh(self.converter)
            nav = quantize_money(cash+sum(p.quantity*closing[s] for s,p in positions.items()))
            if t >= self.start:
                if abs(float(nav-previous_nav)-contribution.sum()) > .03:
                    raise ValueError('Daily contribution/cash reconciliation failed '+day)
                cumulative += contribution
                paths.append(dict(date=day, nav=float(nav), cash=float(cash), fees=fee_today,
                    turnover=turnover, exposure=float((nav-cash)/nav), contribution=contribution.tolist()))
                previous_nav, previous_close = nav, closing
            # Each daily tape row is keyed by next executable session, known at this close.
            nextday = self.days[t+1] if t+1<len(self.days) else max(self.tape)
            if nextday not in self.tape or self.tape[nextday]['known_through'] != day:
                raise ValueError('Missing/incorrect causal daily ranking '+day)
            monthly = nextday in self.monthly or t == self.start-1
            if monthly:
                pending_exits = [r[0] for r in pending.get('replacements',[])] if pending else []
                banned.clear()
                banned.update(pending_exits)
            if switches and nextday in switches:
                running = switches[nextday]
            if running not in self.levels:
                raise ValueError('Unknown policy '+running)
            hits = sorted(s for s in positions if running!='monthly' and float(closing[s])<=stop.get(s,0))
            if pending is None or monthly:
                banned.update(hits)
                row = self.tape[nextday]
                if monthly:
                    weights = dict(row['weights'])
                    for s in banned:
                        weights[s] = '0'
                    monthly_order = dict(kind='monthly', due=t+1+delay, known=day, weights=weights)
                    if pending is None:
                        pending = monthly_order
                    else:
                        deferred_monthly = monthly_order
                    events.append(dict(date=day, policy=running, kind='monthly', stopped=hits, excluded=sorted(banned)))
                elif hits:
                    remaining = set(positions)-set(hits)
                    eligible = [s for s in row['selection']['eligible'] if s not in banned]
                    if len(eligible)<4:
                        eligible = [s for s in eligible if s in ('IEF','TLT','GLD')]
                    replacements = []
                    for s in hits:
                        new = next((x for x in eligible if x not in remaining), None) if not cash_exit else None
                        budget = min(positions[s].quantity*closing[s], nav*D('.45'))
                        replacements.append((s,new,str(budget)))
                        if new is not None:
                            remaining.add(new)
                    pending = dict(kind='stop', due=t+1+delay, known=day, replacements=replacements)
                    events.append(dict(date=day, policy=running, kind='stop', stopped=hits,
                        replacements=replacements, excluded=sorted(banned), eligible=eligible))
            for s in positions:
                j = self.symbols.index(s)
                peak[s] = max(peak.get(s,float(closing[s])), float(closing[s]))
                dist = self.levels[running][t,j]
                if running!='monthly' and not np.isfinite(dist):
                    raise ValueError('Insufficient adaptive history')
                if np.isfinite(dist):
                    stop[s] = max(stop.get(s,0), peak[s]*(1-dist))
            if t>=self.start:
                audits.append(dict(date=day, policy=running, quantities={s:p.quantity for s,p in positions.items()},
                                   stops=dict(stop), excluded=sorted(banned)))
        if abs(cumulative.sum()-(paths[-1]['nav']-1_000_000))>.10:
            raise ValueError('Full contribution reconciliation failed')
        return dict(paths=paths, fills=fills, events=events, audit=audits, pending=pending,
                    schedule=schedule, policy=policy, cost=cost, delay=delay, cash_exit=cash_exit)


def stats(result, start, end):
    rows = result['paths']
    return metric([r['date'] for r in rows], [r['nav'] for r in rows], start, end,
                  fees=[r['fees'] for r in rows], turnover=[r['turnover'] for r in rows],
                  exposure=[r['exposure'] for r in rows])


def select(grid, surface):
    passing = {}
    for name in grid:
        passing[name] = all(
            surface[name][scenario]['sharpe'] >= surface['monthly'][scenario]['sharpe']+(.05 if scenario=='5-0' else 1e-12)
            and surface[name][scenario]['cagr'] >= surface['monthly'][scenario]['cagr']-.005
            and surface[name][scenario]['max_drawdown'] <= surface['monthly'][scenario]['max_drawdown']+.02
            for scenario in ('5-0', '10-0', '5-1'))
    eligible = []
    for i,name in enumerate(grid):
        neighbors = [grid[j] for j in (i-1,i+1) if 0<=j<len(grid)
                     and (name.startswith('fixed') or grid[j].split('-')[1]==name.split('-')[1])]
        if passing[name] and any(passing[n] for n in neighbors):
            eligible.append(name)
    if not eligible:
        return dict(selected='monthly', passing=passing, eligible=[])
    best = max(surface[n]['5-0']['sharpe'] for n in eligible)
    plateau = [n for n in eligible if surface[n]['5-0']['sharpe']>=best-.02]
    chosen = min(plateau, key=lambda n:(surface[n]['5-0']['annual_turnover'], n))
    return dict(selected=chosen, passing=passing, eligible=eligible)


def run():
    p = validate()
    if digest(WORK/'targets.json.gz') != read(OUT/'target-receipt.json')['sha256']:
        raise ValueError('Target tape changed')
    study = Study()
    # Each fixed candidate is replayed once; selectors can read only earlier windows.
    surface = {}
    for name in ['monthly', *FIXED, *ADAPTIVE]:
        surface[name] = {}
        for cost,delay in ((5,0),(10,0),(5,1)):
            key = f'{name}-c{cost}d{delay}'
            path = WORK/'grid'/(key+'.json.gz')
            result = gzread(path) if path.exists() else study.run(name,cost,delay)
            if not path.exists():
                # Keep only compact paths for unselected grid candidates.
                gzwrite(path, dict(paths=result['paths']))
            surface[name][f'{cost}-{delay}'] = {str(y):stats(result,f'{y-3}-01-01',f'{y-1}-12-31') for y in range(2021,2027)}
        print('Grid',name,flush=True)
    switches = {'fixed':{}, 'adaptive':{}}
    selections = {}
    for year in range(2021,2027):
        fold = {name:{s:years[str(year)] for s,years in scenarios.items()} for name,scenarios in surface.items()}
        selections[str(year)] = {family:select(grid,fold) for family,grid in [('fixed',FIXED),('adaptive',ADAPTIVE)]}
        activation = min(d for d in study.monthly if d>=f'{year}-01-01')
        for family in switches:
            switches[family][activation] = selections[str(year)][family]['selected']
    write(OUT/'selection.json', dict(folds=selections, switches=switches, training_surface=surface,
                                    target_sha256=digest(WORK/'targets.json.gz')))
    summaries = {}
    for name in ('monthly','fixed','adaptive','fixed_cash','adaptive_cash'):
        family = name.split('_')[0]
        summaries[name] = {}
        for cost,delay in SCENARIOS:
            result = study.run('monthly',cost,delay,switches=switches.get(family),cash_exit=name.endswith('_cash'))
            gzwrite(WORK/'selected'/f'{name}-c{cost}d{delay}.json.gz', result)
            windows = {'evaluation':('2021-01-01',p['end']), 'pre2023':('2021-01-01','2022-12-31'),
                       'since2023':('2023-01-01',p['end']), 'recent':('2026-10-01',p['end']),
                       **{str(y):(f'{y}-01-01',min(f'{y}-12-31',p['end'])) for y in range(2021,2027)}}
            summaries[name][f'{cost}-{delay}'] = {k:stats(result,*v) for k,v in windows.items()}
            print('Selected',name,cost,delay,summaries[name][f'{cost}-{delay}']['evaluation']['sharpe'],flush=True)
    write(OUT/'summary.json', summaries)



if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['prepare', 'targets', 'run'])
    args = parser.parse_args()
    globals()[args.stage]()
