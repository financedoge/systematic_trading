"""Inspectable report for sealed SOTA budget research; no selection or app writes."""
from __future__ import annotations

import argparse
from collections import deque
import csv
from datetime import UTC, date, datetime
from decimal import Decimal as D
import html
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import research_sota_budget as st
from systematic_trading.backtest.accounting import quantize_money as qm
from systematic_trading.backtest.engine import DailyBacktestEngine
from systematic_trading.domain.portfolio import AllocationTarget, CashBalance
from systematic_trading.research.momentum_replay import usd_instruments


def table(headers, rows):
    return '<div class="scroll"><table><thead><tr>' + ''.join('<th>'+html.escape(str(h))+'</th>' for h in headers) + '</tr></thead><tbody>' + ''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in row)+'</tr>' for row in rows) + '</tbody></table></div>'


def pct(value):
    return 'n/a' if value is None else f'{value:.2%}'


def number(value, digits=3):
    return 'n/a' if value is None else f'{value:,.{digits}f}'


def metric_row(name, metric):
    return [name, pct(metric['cumulative']), pct(metric['cagr']), number(metric['sharpe']),
            pct(metric['max_drawdown']), pct(metric['mean_exposure']), number(metric['annual_turnover'], 2), number(metric['fees_usd'], 0)]


HEADERS = ['Policy', 'Net return', 'Net CAGR', 'Sharpe', 'Max drawdown', 'Mean exposure', 'Annual turnover x', 'Fees USD']


def windows(protocol):
    return dict(calibration=tuple(protocol['calibration']), evaluation=tuple(protocol['evaluation']),
        early=('2021-01-04', '2022-12-31'), middle=('2023-01-01', '2024-12-31'), later=('2025-01-01', protocol['end']),
        **{str(year): (f'{year}-01-01', min(f'{year}-12-31', protocol['end'])) for year in range(2021, 2027)})


def load_result(surface, name, scenario='5-0'):
    receipt = surface[name][scenario]
    path = st.ROOT / receipt['path']
    if st.digest(path) != receipt['sha256']:
        raise ValueError('Changed result: ' + str(path))
    return st.gzread(path)


def control_replay(study, targets):
    """Use the same app engine for control fees, fills, cash and net performance."""
    instruments = {**study.members, **{s: usd_instruments()[s] for s in ('URTH', 'BIL')}}
    indices = range(study.start, len(study.days))
    sessions = [date.fromisoformat(study.days[i]) for i in indices]
    prices = {}
    for field in ('open', 'close'):
        prices[field] = [{**study.prices[field][i], **{s: qm(D(str(study.a[s.lower()+'_'+field][i])))
                          for s in ('URTH', 'BIL')}} for i in range(len(study.days))]
    fill_days = iter(sorted(targets))
    fills = []

    class CapturingEngine(DailyBacktestEngine):
        def _apply_orders(self, **kwargs):
            day = next(fill_days)
            before = {s: p.quantity for s, p in kwargs['positions'].items()}
            super()._apply_orders(**kwargs)
            after = {s: p.quantity for s, p in kwargs['positions'].items()}
            for symbol in sorted(set(before) | set(after)):
                quantity = after.get(symbol, 0) - before.get(symbol, 0)
                if quantity:
                    price = kwargs['execution_prices'][symbol]
                    fills.append(dict(date=day, symbol=symbol, quantity=quantity, price=str(price),
                        fee=str(qm(qm(abs(quantity)*price)*D('.0005')))))

    result = CapturingEngine().run(trade_dates=sessions, instruments=instruments,
        initial_cash=[CashBalance(currency='USD', amount=study.initial_cash)],
        daily_prices={d: prices['close'][i] for i, d in zip(indices, sessions)},
        daily_rebalance_prices={d: prices['close'][i-1] for i, d in zip(indices, sessions)},
        daily_execution_prices={d: prices['open'][i] for i, d in zip(indices, sessions)},
        daily_fx_to_cnh={d: {'USD': D(1)} for d in sessions},
        target_schedule={date.fromisoformat(d): [AllocationTarget(symbol=s, target_weight=D(str(w)),
             sleeve='budget-control', rationale='Declared benchmark control') for s, w in row.items()]
             for d, row in targets.items()}, transaction_cost_bps=D(5))
    byday = {}
    for fill in fills:
        byday.setdefault(fill['date'], []).append(fill)
    cash, held, paths = study.initial_cash, {}, []
    for point in result.nav_series:
        day = str(point.trade_date)
        index = study.day_index[day]
        opening_nav = cash + sum(q * prices['open'][index][s] for s, q in held.items())
        fees, turnover = 0., 0.
        for fill in byday.get(day, []):
            symbol, quantity = fill['symbol'], fill['quantity']
            notional, fee = qm(abs(quantity)*D(fill['price'])), D(fill['fee'])
            cash -= notional*(1 if quantity > 0 else -1)+fee
            held[symbol] = held.get(symbol, 0)+quantity
            fees += float(fee)
            turnover += float(notional/opening_nav)
        if cash != point.cash_cnh:
            raise ValueError('Control cash bridge differs from shared engine')
        paths.append(dict(date=day, nav=float(point.nav_cnh), cash=float(point.cash_cnh), fees=fees,
                          turnover=turnover, exposure=float(point.gross_exposure_cnh/point.nav_cnh)))
    return dict(paths=paths, fills=fills)


def controls(study, bounds):
    values = {}
    start = study.days[study.start]
    for symbol in [*study.symbols, 'URTH', 'BIL', 'cash']:
        result = control_replay(study, {start: {} if symbol == 'cash' else {symbol: '1'}})
        values[symbol] = dict(recipe='Single initial 100% target; fees and whole-unit affordability leave residual cash.' if symbol != 'cash' else 'Uninvested zero-interest USD cash.',
            windows={key: st.stats(result, *period) for key, period in bounds.items()})
    targets = {}
    for day in study.monthly:
        if start <= day <= study.days[-1]:
            i = study.day_index[day]
            momentum = study.a['close'][i-1]/study.a['close'][i-127]-1
            chosen = sorted((j for j in range(len(momentum)) if momentum[j] > 0),
                            key=lambda j: (-momentum[j], study.symbols[j]))[:6]
            targets[day] = {study.symbols[j]: str(D('.98')/6) for j in chosen}
    result = control_replay(study, targets)
    values['simple_momentum'] = dict(recipe='Monthly top six positive 126-session adjusted-price momentum; six equal slots of 0.98/6; empty slots stay cash. No financial forecast or restoration.',
        windows={key: st.stats(result, *period) for key, period in bounds.items()})
    st.write(st.OUT/'controls.json', values)
    return values


def invested_sleeves(study, result):
    """Predeclared daily capital denominator; not exact time-weighted returns."""
    byday = {}
    for fill in result['fills']:
        byday.setdefault(fill['date'], []).append(fill)
    held = np.zeros(len(study.symbols))
    returns, capital = [], []
    for row in result['paths']:
        i = study.day_index[row['date']]
        denominator = held*np.array([float(study.prices['close'][i-1][s]) for s in study.symbols])
        for fill in byday.get(row['date'], []):
            j = study.index[fill['symbol']]
            if fill['quantity'] > 0:
                denominator[j] += float(qm(D(fill['quantity'])*D(fill['price'])))
            held[j] += fill['quantity']
        pnl = np.array(row['contribution'])
        if np.any((denominator <= 0) & (abs(pnl) > .01)):
            raise ValueError('Contribution without invested capital')
        daily = np.divide(pnl, denominator, out=np.zeros_like(pnl), where=denominator > 0)
        if np.any(daily <= -1):
            raise ValueError('Invalid compounded invested-sleeve return')
        returns.append(daily)
        capital.append(denominator)
    return np.asarray(returns), np.asarray(capital)


def attribution(study, result, bounds):
    days = np.array([r['date'] for r in result['paths']])
    nav = np.array([r['nav'] for r in result['paths']])
    pnl = np.array([r['contribution'] for r in result['paths']])
    sleeve, capital = invested_sleeves(study, result)
    output = {}
    for key, (start, end) in bounds.items():
        ix = np.flatnonzero((days >= start) & (days <= end))
        opening = nav[ix[0]-1] if ix[0] else float(study.initial_cash)
        values = pnl[ix].sum(axis=0)
        net, positive = values.sum(), np.maximum(values, 0).sum()
        output[key] = []
        for j, symbol in enumerate(study.symbols):
            exposed = int((capital[ix, j] > 0).sum())
            output[key].append(dict(symbol=symbol, net_pnl=float(values[j]), opening_nav_pp=float(values[j]/opening*100),
                share_net=float(values[j]/net) if abs(net) > 1 else None,
                share_positive=float(max(values[j], 0)/positive) if positive else None,
                invested_sessions=exposed, invested_sleeve_return=float(np.expm1(np.log1p(sleeve[ix, j]).sum())) if exposed else None))
        output[key].sort(key=lambda r: (-r['net_pnl'], r['symbol']))
    return output


def trade_outcomes(fills, symbol, start, end, closing_price):
    inventory, realized = deque(), []
    for fill in fills:
        if fill['symbol'] != symbol or fill['date'] > end:
            continue
        quantity = fill['quantity']
        price, fee = float(fill['price']), float(fill['fee'])/abs(quantity)
        if quantity > 0:
            inventory.append(dict(quantity=quantity, price=price, fee=fee, date=fill['date']))
        else:
            remaining = -quantity
            while remaining:
                if not inventory:
                    raise ValueError('FIFO inventory exhausted')
                lot = inventory[0]
                amount = min(remaining, lot['quantity'])
                if fill['date'] >= start:
                    realized.append(dict(entry=lot['date'], exit=fill['date'], quantity=amount,
                        entry_price=lot['price'], exit_price=price, net_pnl=amount*(price-lot['price']-fee-lot['fee']),
                        net_return=(price-fee)/(lot['price']+lot['fee'])-1, reason=fill['reason']))
                lot['quantity'] -= amount
                remaining -= amount
                if not lot['quantity']:
                    inventory.popleft()
    opened = [dict(entry=lot['date'], mark_date=end, quantity=lot['quantity'], entry_price=lot['price'], mark=closing_price,
        net_unrealized_pnl=lot['quantity']*(closing_price-lot['price']-lot['fee']),
        net_return=closing_price/(lot['price']+lot['fee'])-1, exit_fee='Not charged: position still open') for lot in inventory]
    return dict(realized=realized, open=opened)


def inspections(study, name, result, attributes, bounds):
    records = []
    days = np.array([r['date'] for r in result['paths']])
    for era in ('calibration', 'evaluation', *(str(y) for y in range(2021, 2027))):
        candidates = [r for r in attributes[era] if r['invested_sessions'] and r['symbol'] != 'BIL']
        if not candidates:
            records.append(dict(era=era, symbol=None, reason='No risky ETF invested in this period'))
            continue
        weak = min(candidates, key=lambda r: (r['invested_sleeve_return'], r['symbol']))
        symbol, j = weak['symbol'], study.index[weak['symbol']]
        start, end = bounds[era]
        ix = np.flatnonzero((days >= start) & (days <= end))
        ai = np.array([study.day_index[str(days[i])] for i in ix])
        dates = [date.fromisoformat(str(days[i])) for i in ix]
        fills = [f for f in result['fills'] if f['symbol'] == symbol and start <= f['date'] <= end]
        daily = []
        for i, absolute in zip(ix, ai):
            audit, path = result['audit'][i], result['paths'][i]
            quantity = audit['quantities'].get(symbol, 0)
            price = study.a['close'][absolute, j]
            daily.append(dict(date=str(days[i]), adjusted_close=float(price), raw_volume=int(study.a['volume'][absolute, j]),
                momentum20=audit['momentum'][j], gate_allowed=audit['allowed'][j], virtual_weight=audit['virtual_budget'][j],
                adopted_weight=audit['adopted_budget'][j], held_weight=quantity*float(study.prices['close'][absolute][symbol])/path['nav'],
                held_quantity=quantity, rebuild=audit['rebuild'], restore_signal=audit['restore_signal'][j],
                net_contribution=path['contribution'][j], actual_execution=audit['executed']))
        fig, axes = plt.subplots(5, 1, figsize=(14, 12), sharex=True, gridspec_kw={'height_ratios': [3, 1, 1.3, 1.5, 1]})
        axes[0].plot(dates, [r['adjusted_close'] for r in daily], lw=1.2, color='#24364b', label='Audited adjusted close')
        for side, marker, color in ((1, '^', '#087e8b'), (-1, 'v', '#c44141')):
            selected = [f for f in fills if f['quantity']*side > 0]
            axes[0].scatter([date.fromisoformat(f['date']) for f in selected], [float(f['price']) for f in selected],
                            marker=marker, color=color, s=36, label='Buy fill' if side > 0 else 'Sell fill', zorder=4)
        axes[0].legend(ncol=3, fontsize=8)
        axes[0].set_ylabel('Adjusted USD')
        axes[1].bar(dates, [r['raw_volume']/1e6 for r in daily], color='#a2b2c2', width=1.1)
        axes[1].set_ylabel('Raw volume, m')
        axes[2].plot(dates, [100*r['momentum20'] for r in daily], color='#6454a4', lw=1)
        axes[2].axhline(0, color='#6b7280', lw=.8)
        axes[2].fill_between(dates, 0, 1, where=[not r['gate_allowed'] for r in daily], transform=axes[2].get_xaxis_transform(), color='#edb6a7', alpha=.3)
        axes[2].set_ylabel('20-session %')
        if result['holding'] == 'scheduled':
            axes[2].text(.01, .91, 'Diagnostic only: selected policy has no daily momentum exit',
                         transform=axes[2].transAxes, fontsize=8, va='top', bbox=dict(facecolor='white', alpha=.85, edgecolor='none'))
        elif result['gate'] == 'treasury_exempt' and symbol in ('IEF', 'TLT'):
            axes[2].text(.01, .91, 'Treasury exemption: negative momentum does not exit this asset',
                         transform=axes[2].transAxes, fontsize=8, va='top', bbox=dict(facecolor='white', alpha=.85, edgecolor='none'))
        for field, label, style in [('virtual_weight', 'Virtual', '-'), ('adopted_weight', 'Last adopted', ':'), ('held_weight', 'Actual held', '--')]:
            axes[3].plot(dates, [100*r[field] for r in daily], label=label, linestyle=style, lw=1)
        axes[3].legend(ncol=3, fontsize=8)
        axes[3].set_ylabel('Weight %')
        axes[4].step(dates, [r['held_quantity'] for r in daily], where='post', color='#087e8b')
        axes[4].set_ylabel('Held units')
        for ax in axes:
            ax.grid(alpha=.15)
        fig.suptitle(f'{era}: {symbol} | weakest exposed risky ETF\nCapital-weighted invested-sleeve proxy {weak["invested_sleeve_return"]:.2%}; NAV contribution {weak["opening_nav_pp"]:.2f} pp', fontsize=12)
        fig.tight_layout()
        chart = f'weakest-{era}-{symbol}.png'
        fig.savefig(st.OUT/chart, dpi=140)
        plt.close(fig)
        actual_end = str(days[ix[-1]])
        record = dict(era=era, policy=name, symbol=symbol, criterion=st.read(st.OUT/'denominator-method.json'),
            attribution=weak, start=str(days[ix[0]]), end=actual_end, chart=chart,
            protection='No stop loss. Momentum gate is disabled for scheduled policy; otherwise next-open execution plus declared delay. IEF/TLT exemption applies only in treasury_exempt cases.',
            fills=fills, outcomes=trade_outcomes(result['fills'], symbol, start, actual_end, float(study.a['close'][ai[-1], j])), daily=daily)
        st.write(st.OUT/f'weakest-{era}.json', record)
        with (st.OUT/f'weakest-{era}.csv').open('w', newline='', encoding='utf8') as stream:
            fields = [key for key in daily[0] if key != 'actual_execution']
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
            writer.writeheader(); writer.writerows(daily)
        records.append({key: value for key, value in record.items() if key not in ('daily', 'outcomes', 'fills', 'criterion')})
    st.write(st.OUT/'weakest.json', records)
    return records


def uncertainty(curves, baseline, evaluation):
    result = {}
    base_days = np.array([r['date'] for r in curves[baseline]['paths']])
    selected = (base_days >= evaluation[0]) & (base_days <= evaluation[1])
    data = {}
    for name, curve in curves.items():
        if [r['date'] for r in curve['paths']] != base_days.tolist():
            raise ValueError('Bootstrap needs identical paired sessions')
        nav = np.r_[1_000_000, [r['nav'] for r in curve['paths']]]
        data[name] = (nav[1:]/nav[:-1]-1)[selected]
    for name in curves:
        if name == baseline:
            continue
        paired = np.column_stack((data[baseline], data[name]))
        count = len(paired)
        result[name] = {}
        for block in (21, 63, 126):
            rng = np.random.default_rng(20261202+block)
            differences = []
            for _ in range(2000):
                starts = rng.integers(count, size=(count+block-1)//block)
                ix = ((starts[:, None]+np.arange(block)) % count).ravel()[:count]
                sample = paired[ix]
                mean = sample.mean(axis=0)
                vol = sample.std(axis=0, ddof=1)
                sharpe = np.divide(mean, vol, out=np.zeros_like(mean), where=vol > 1e-12)*np.sqrt(252)
                differences.append([sharpe[1]-sharpe[0], 252*(mean[1]-mean[0])])
            array = np.array(differences)
            result[name][str(block)] = dict(sharpe_difference_95=np.quantile(array[:, 0], [.025, .975]).tolist(),
                annualized_mean_return_difference_95=np.quantile(array[:, 1], [.025, .975]).tolist(), draws=2000, seed=20261202+block)
    payload = dict(comparisons=result, baseline=baseline, window=evaluation, paired=True, circular_blocks=True,
        selection_corrected=False, interpretation='Conditional on fixed training selections. Diagnostic cells remain diagnostic. Not lifetime-search-adjusted, not an untouched holdout test.')
    st.write(st.OUT/'uncertainty.json', payload)
    return payload


def winner_stress(study, curves, attributes, protocol, bounds):
    results = {}
    for name, result in curves.items():
        results[name] = {}
        for label, window in [('training', 'calibration'), ('retrospective', 'evaluation')]:
            leaders = [r['symbol'] for r in attributes[name][window] if r['invested_sessions'] and r['symbol'] != 'BIL'][:3]
            for count in (1, 3):
                excluded = leaders[:count]
                stressed = study.run(**protocol['cells'][name], cost=5, delay=0, removed=excluded)
                if result['events'] != stressed['events']:
                    raise ValueError('Withholding altered theoretical adoptions')
                results[name][f'{label}_top{count}'] = dict(excluded=excluded,
                    windows={key: st.stats(stressed, *period) for key, period in bounds.items()})
    st.write(st.OUT/'winner-stress.json', results)
    return results


def comparison_chart(curves, headlines, evaluation, *, filename='comparison.png', title='SOTA budget reconstruction and holding memory | 5 bp, next open'):
    fig, axes = plt.subplots(2, 1, figsize=(14, 7.5), sharex=True, gridspec_kw={'height_ratios': [2, 1]})
    plotted = set()
    for (label, name), color in zip(headlines.items(), ['#24364b', '#087e8b', '#bb7423']):
        if name in plotted:
            continue
        plotted.add(name)
        rows = curves[name]['paths']; days = np.array([r['date'] for r in rows]); nav = np.array([r['nav'] for r in rows])
        ix = np.flatnonzero((days >= evaluation[0]) & (days <= evaluation[1]))
        initial = nav[ix[0]-1] if ix[0] else 1e6
        path = np.r_[1., nav[ix]/initial]
        dates = [date.fromisoformat(d) for d in days[ix]]
        axes[0].plot(dates, path[1:], label=label, color=color, lw=1.4)
        axes[1].plot(dates, (path/np.maximum.accumulate(path)-1)[1:]*100, color=color, lw=1)
    axes[0].legend(); axes[0].set_ylabel('Net wealth, evaluation start = 1'); axes[1].set_ylabel('Drawdown %')
    for ax in axes:
        ax.grid(alpha=.15)
    fig.suptitle(title, fontsize=14)
    fig.tight_layout(); fig.savefig(st.OUT/filename, dpi=150); plt.close(fig)


def artifact_exports(surface, curves):
    rows = []
    for name, scenarios in surface.items():
        for scenario, receipt in scenarios.items():
            for window, metric in receipt['windows'].items():
                rows.append(dict(cell=name, scenario=scenario, window=window, **metric))
    with (st.OUT/'all-results.csv').open('w', newline='', encoding='utf8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    for name, result in curves.items():
        with (st.OUT/f'fills-{name}.csv').open('w', newline='', encoding='utf8') as stream:
            fields = ['date', 'known_through', 'symbol', 'quantity', 'price', 'fee', 'reason']
            writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(result['fills'])


def evidence(protocol, selection, findings):
    policy = st.ROOT/'config/research-evidence-policy-v1.json'
    references = {
        'protocol.json': ['protocol', 'strategy_recipe'], 'input-receipt.json': ['published_input_verification'],
        'selection.json': ['selection'], 'grid-results.json': ['net_results', 'cost_delay', 'chronology'],
        'controls.json': ['matched_controls'], 'uncertainty.json': ['uncertainty'],
        'mechanism-comparisons.json': ['decay_stability'], 'weakest.json': ['weakest_inspections'],
        'baseline-validation.json': ['independent_validation'], 'native-validation.json': ['independent_validation'],
    }
    dossier = dict(schema_version=1, policy_version='research-evidence-v1', policy_sha256=st.digest(policy),
        study_id=protocol['study'], candidate_id=selection['restoring']['selected'], purpose='retain_research',
        sample=dict(windows=[dict(role=key, start=protocol[key][0], end=protocol[key][1], prior_use='previously_inspected')
                    for key in ('calibration', 'evaluation')], selection_basis='training_only', claim='retrospective_development',
            recipe_frozen_at=protocol['frozen_at'], observations_captured_after_freeze=False, trial_count=40,
            prior_search_and_multiplicity='40 preregistered cells, six friction scenarios; existing FR25 and earlier research history already inspected. Lifetime search count unknown. Later cells are diagnostics, not selection inputs.',
            label_boundary_and_overlap='Parent model label completion/embargo remain frozen. New gate/covariance/virtual state use past closes and no forward labels. Continuous ledger across boundary; paired circular bootstrap accounts for serial dependence conditionally.'),
        inputs=dict(publication_batch=protocol['price_pin']['batch'], price_basis='dividend_split_adjusted', activity_basis='audited_raw',
            historical_availability='reconstructed_or_unknown', historical_membership='retrospective_or_unknown', full_supported_pool=False,
            limitations_and_missing_policy='Operator explicitly requested current SOTA original14 before full-pool macro research. No full-pool transfer claim. Audited reconstructed prices; exact pinned monthly macro fallback; no input fill.'),
        fixed_and_dynamic_evaluated=True, preregistered_net_rule=str(protocol['selection']),
        net_verdict=findings['net_verdict'],
        decay=[dict(signal='20-session momentum gate, covariance sizing and budget restoration', status='not_applicable', horizons=[1, 20, 21, 63],
                    half_life_sessions=None, method_uncertainty_and_caveats='This study evaluates an allocation/state-management policy, not a raw-score alpha decay curve. IC and exponential half-life are not asserted. Matched exit-only/restoring and sizing controls, annual net outcomes and delay stresses provide the alternative evidence.',
                    cadence_and_delay_interpretation='Monthly, fixed21, and target-L1 .10/.20 controls, next-open and one extra session, 5/10/20bp. No gate lookback tuning.')],
        coverage_gaps=['Current-SOTA original14 scope is operator-authorized; general full-supported-pool validator flag is retained honestly. Follow-on macro study covers full supported pool.',
                       'No app-owned registered composite, prospective evidence or promotion approval for these research variants.'],
        prospective_plan_or_gap='No prospective observation claim; any future tracked recipe requires a separately frozen registered app-owned implementation and normal promotion controls.',
        operator_disposition='Authorized finite current-SOTA research followed by full-pool macro hypothesis. Research completion does not change SOTA, funding, approval or broker authority.',
        artifacts=[dict(path=str((st.OUT/name).relative_to(st.ROOT)), sha256=st.digest(st.OUT/name), roles=roles)
                   for name, roles in references.items() if (st.OUT/name).exists()])
    st.write(st.OUT/'evidence-dossier.json', dossier)
    from systematic_trading.research.evidence_review import assess
    st.write(st.OUT/'evidence-assessment.json', assess(dossier, st.ROOT, policy))


def report():
    protocol = st.verify_implementation()
    if not (st.OUT/'denominator-method.json').exists():
        raise ValueError('Weakest criterion must be declared before outcomes')
    selection, surface = st.read(st.OUT/'selection.json'), st.read(st.OUT/'grid-results.json')
    if selection['calibration_sha256'] != st.digest(st.OUT/'calibration.json'):
        raise ValueError('Calibration changed after selection')
    if set(surface) != set(protocol['cells']) or any(set(v) != {f'{c}-{d}' for c, d in st.SCENARIOS} for v in surface.values()):
        raise ValueError('All 40 cells and six scenarios must finish before report')
    st.init(); study = st._STUDY; bounds = windows(protocol)
    headlines = {'Unchanged SOTA': st.BASELINE, 'Training-selected scheduled reconstruction': selection['scheduled']['selected'],
                 'Training-selected exit/restoration': selection['restoring']['selected']}
    names = list(dict.fromkeys([*headlines.values(), st.DIAGNOSTIC]))
    matched = []
    for name in names:
        if protocol['cells'][name]['holding'] == 'restore':
            matched.append(name.replace('__restore__', '__latch__'))
    names = list(dict.fromkeys(names+matched))
    curves = {name: load_result(surface, name) for name in names}
    attributes = {name: attribution(study, result, bounds) for name, result in curves.items()}
    st.write(st.OUT/'attribution.json', attributes)
    artifact_exports(surface, curves)
    comparison_chart(curves, headlines, protocol['evaluation'])
    comparison_chart(curves, {'Unchanged SOTA': st.BASELINE,
        'Paper-style restoration (unselected diagnostic)': st.DIAGNOSTIC,
        'Matched exits, cash until rebuild': st.DIAGNOSTIC.replace('__restore__', '__latch__')},
        protocol['evaluation'], filename='section52-diagnostic.png',
        title='Section 5.2 mechanism diagnostic | fixed parent sizing, monthly rebuilds, Treasury exemption')
    weak_name = selection['restoring']['selected']
    weak = inspections(study, weak_name, curves[weak_name], attributes[weak_name], bounds)
    benchmarks = controls(study, bounds)
    uncertainty_result = uncertainty(curves, st.BASELINE, protocol['evaluation'])
    stress_names = list(dict.fromkeys(headlines.values()))
    stresses = winner_stress(study, {k: curves[k] for k in stress_names}, attributes, protocol, bounds)
    mechanisms = []
    for name, options in protocol['cells'].items():
        references = []
        if options['holding'] == 'restore':
            references.append(('restoration_minus_matched_latch', name.replace('__restore__', '__latch__')))
        if options['holding'] in ('latch', 'restore'):
            references.append(('gate_policy_minus_same_allocator_schedule', '__'.join((options['method'], 'scheduled', 'treasury_exempt', options['timing']))))
        if options['method'] == 'erc' and options['timing'] == 'monthly':
            references.append(('monthly_final_sizing_erc_minus_parent', name.replace('erc__', 'parent__', 1)))
        for label, reference in references:
            for scenario in surface[name]:
                for window in bounds:
                    a, b = surface[name][scenario]['windows'][window], surface[reference][scenario]['windows'][window]
                    mechanisms.append(dict(comparison=label, candidate=name, control=reference, scenario=scenario, window=window,
                        delta_sharpe=a['sharpe']-b['sharpe'], delta_cagr=a['cagr']-b['cagr'], delta_drawdown=a['max_drawdown']-b['max_drawdown'],
                        delta_turnover=a['annual_turnover']-b['annual_turnover'], delta_fees=a['fees_usd']-b['fees_usd']))
    st.write(st.OUT/'mechanism-comparisons.json', mechanisms)
    native_path = st.OUT/'native-validation.json'
    native = st.read(native_path) if native_path.exists() else {'status': 'pending'}
    baseline = st.read(st.OUT/'baseline-validation.json') if (st.OUT/'baseline-validation.json').exists() else {'status': 'pending'}
    validated = native.get('status') == baseline.get('status') == 'passed'
    checks = {}
    for label, name in headlines.items():
        checks[label] = dict(cell=name, differs_from_parent=name != st.BASELINE,
            passes_evaluation_guard_by_scenario={scenario: name != st.BASELINE and st.passes(row['windows']['evaluation'], surface[st.BASELINE][scenario]['windows']['evaluation'], .05 if scenario == '5-0' else 1e-12)
                for scenario, row in surface[name].items()})
    advantage = any(v['differs_from_parent'] and all(v['passes_evaluation_guard_by_scenario'][s] for s in ('5-0', '10-0', '5-1')) for v in checks.values())
    verdict = 'inconclusive' if not validated else 'guarded_advantage' if advantage else 'not_established'
    findings = dict(generated_at=datetime.now(UTC).isoformat(), validation='passed' if validated else 'pending', net_verdict=verdict,
        headlines=headlines, checks=checks, diagnostic=st.DIAGNOSTIC, weakest_policy=weak_name,
        interpretation='No candidate selected using evaluation. A fallback selection retains the original SOTA; fixed paper-style restoration remains an unselected diagnostic.',
        deployment_authority=False, report_source_sha256=st.digest(Path(__file__)),
        execution_incident='A transient Windows OSError 22 interrupted grid-summary writing at 237 recorded receipts after the calculations completed. The valid summary was retained and the same sealed runner resumed the last three receipts; no parameters, source seal or thresholds changed.')
    st.write(st.OUT/'findings.json', findings)
    evidence(protocol, selection, findings)

    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>SOTA budget reconstruction research</title><style>body{font:15px/1.6 system-ui,sans-serif;margin:0;background:#f3f5f7;color:#172b41}main{max-width:1400px;margin:auto;padding:36px}h1{font-size:34px;line-height:1.2}h2{margin-top:38px;border-top:1px solid #cdd5df;padding-top:20px}p{max-width:1100px}.card{background:white;border:1px solid #d9e0e8;border-radius:10px;padding:22px;margin:20px 0}.status{background:#e8eef5;padding:14px;border-left:5px solid #087e8b}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #dce3ea;text-align:left;padding:9px;white-space:nowrap}th{background:#e9eef4}img{max-width:100%;height:auto}details{background:white;padding:12px;margin:10px 0;border:1px solid #dce3ea}summary{cursor:pointer;font-weight:600}a{color:#096e8a}.flow{display:flex;gap:10px;flex-wrap:wrap}.flow span{background:#e9f3f4;padding:12px;border-radius:6px;flex:1;min-width:160px}code{font-size:12px;overflow-wrap:anywhere}.small{color:#52677d;font-size:13px}</style></head><body><main>',
        '<p class="small">SYSTEMATIC TRADING · FINITE RESEARCH · CURRENT SOTA ORIGINAL14</p><h1>Regular budgets and virtual holding memory</h1>',
        f'<p>Frozen {html.escape(protocol["frozen_at"])}. Evaluation {protocol["evaluation"][0]} through {protocol["end"]}. Audited adjusted ETF histories; USD whole-unit accounting. All history was previously inspected.</p>',
        f'<div class="status"><strong>Validation: {"passed" if validated else "pending — no final verdict"}.</strong> Research verdict: {html.escape(verdict)}. No monitored strategy, allocation or broker authority changed.</div>',
        '<p>The experiment separates final allocation, rebuilding cadence and exit/restoration. A shadow ledger alone adds no return. The mechanism of interest is retaining an exited asset’s theoretical budget and restoring it after momentum recovers.</p>',
        '<h2>Three frozen report choices</h2>',
        '<p>'+('Neither scheduled reconstruction nor restoration qualified under the training return, drawdown and friction guards. Both frozen selectors retained the original SOTA; no later winner was substituted.' if selection['scheduled']['fallback'] and selection['restoring']['fallback'] else 'Choices below were frozen using calibration only, before evaluating subsequent dates.')+'</p>',
        table(['Role', 'Frozen selected cell', 'Training fallback'], [[label, name, 'yes' if name == st.BASELINE and label != 'Unchanged SOTA' else 'no'] for label, name in headlines.items()]),
        table(HEADERS, [metric_row(label, surface[name]['5-0']['windows']['evaluation']) for label, name in headlines.items()]),
        '<img src="comparison.png" alt="Net wealth and drawdown for training-selected policies">',
        '<p>Repeated selections of the parent are shown explicitly; identical chart lines are drawn once. Primary case is 5 bp one-way cost, next-session open. The reported Sharpe uses zero-interest USD cash as the risk-free reference.</p>',
        '<h2>Complete decision flow</h2><div class="flow"><span>Published adjusted prices + frozen parent model inputs</span><span>Current FR25 positive membership, final gross and 45% cap</span><span>Exact parent sizing or 63-return covariance ERC</span><span>Monthly / fixed21 / L1 budget adoption</span><span>20-session momentum gate; IEF/TLT exemption or uniform sensitivity</span><span>Actual next-open orders, fees and cash affordability</span></div>',
        '<p>Between rebuilds the virtual vector—including cash and exited assets—drifts without actual fees. Rebuilding replaces that vector. Daily exits leave proceeds in cash. Restoration requires a newly positive gate and a retained positive budget; survivor units stay fixed. The actual account remains separate. No volatility target, leverage or stop loss is added.</p>',
        '<p>For target-change rebuilding, compare the fresh unmasked theoretical vector with the last adopted vector, including cash. It is not a comparison with held weights or the drifted shadow. The fixed21 phase starts January 4, 2016; no phase search occurred.</p>',
        '<p>Covariance ERC uses 63 past returns, 10% diagonal shrinkage and a numerical ridge. Proportional cap redistribution can break exact equal risk contributions; each allocation event records its residual. Replacing final sizing also replaces the parent’s downstream sizing tilts.</p>',
        '<h2>Requested section 5.2 diagnostic</h2><p>This predeclared parent/monthly/Treasury-exempt restoration is shown even if it did not qualify in training. It is not substituted for the selected policy.</p>',
        table(HEADERS, [metric_row('Original SOTA', surface[st.BASELINE]['5-0']['windows']['evaluation']),
            metric_row('Paper-style restoration — unselected diagnostic', surface[st.DIAGNOSTIC]['5-0']['windows']['evaluation']),
            metric_row('Matched exits held in cash until rebuild', surface[st.DIAGNOSTIC.replace('__restore__', '__latch__')]['5-0']['windows']['evaluation'])]),
        '<img src="section52-diagnostic.png" alt="Predeclared section 5.2 restoration and matched cash-exit diagnostic">',
        '<h2>Chronology, costs and delays</h2>']
    for window in bounds:
        parts.append('<details><summary>'+html.escape(window)+'</summary>'+table(HEADERS, [metric_row(label, surface[name]['5-0']['windows'][window]) for label, name in headlines.items()])+'</details>')
    parts.append(table(['Role', 'Cost bp / extra delay', 'CAGR', 'Sharpe', 'Max DD', 'Pass evaluation guards'],
        [[label, scenario, pct(r['windows']['evaluation']['cagr']), number(r['windows']['evaluation']['sharpe']), pct(r['windows']['evaluation']['max_drawdown']), checks[label]['passes_evaluation_guard_by_scenario'][scenario]]
         for label, name in headlines.items() for scenario, r in surface[name].items()]))
    parts += ['<h2>Matched mechanism comparisons</h2><p>Restoration minus latch isolates the restoration policy with identical gates and rebuilding. Monthly ERC minus parent uses matched adoption dates. Dynamic allocator differences include endogenous event timing.</p>',
        table(['Comparison', 'Candidate', 'Control', 'Δ Sharpe', 'Δ CAGR', 'Δ drawdown', 'Δ annual turnover'],
            [[r['comparison'], r['candidate'], r['control'], number(r['delta_sharpe']), pct(r['delta_cagr']), pct(r['delta_drawdown']), number(r['delta_turnover'], 2)]
             for r in mechanisms if r['scenario'] == '5-0' and r['window'] == 'evaluation' and r['candidate'] in names]),
        '<h2>Paired conditional uncertainty</h2><p>2,000 seeded circular paired block draws at 21, 63 and 126 sessions. These intervals condition on the fixed policies; they do not adjust for lifetime search or turn reused history into untouched validation.</p>',
        table(['Candidate minus SOTA', 'Block sessions', '95% Δ Sharpe', '95% annualized Δ mean return'],
            [[name, block, ' to '.join(number(x) for x in value['sharpe_difference_95']), ' to '.join(pct(x) for x in value['annualized_mean_return_difference_95'])]
             for name, blocks in uncertainty_result['comparisons'].items() for block, value in blocks.items()]),
        '<h2>Benchmarks and simple controls</h2><p>Controls use the same app engine, whole adjusted units, next-open execution and 5 bp fees. Buy-and-hold targets 100% once; affordability leaves residual cash. The simple monthly momentum control uses six equal slots and leaves missing slots in cash.</p>',
        table(HEADERS, [metric_row(name, value['windows']['evaluation']) for name, value in benchmarks.items()]),
        '<h2>Winner dependence</h2><p>Top one/three training and retrospective ETF contributors are withheld into cash. Other theoretical targets and adoption dates remain unchanged; surviving quantities at later rebuilds still respond to the altered account NAV. Retrospective exclusions are sensitivity tests, not causal claims about a theme.</p>',
        table(['Policy', 'Leader definition', 'Excluded', 'CAGR', 'Sharpe', 'Max DD'],
            [[name, key, ', '.join(value['excluded']), pct(value['windows']['evaluation']['cagr']), number(value['windows']['evaluation']['sharpe']), pct(value['windows']['evaluation']['max_drawdown'])]
             for name, cases in stresses.items() for key, value in cases.items()]),
        '<h2>All ETF attribution</h2>']
    for name, eras in attributes.items():
        parts.append('<details><summary>'+html.escape(name)+'</summary>'+table(['ETF', 'Net P&L USD', 'Opening NAV pp', 'Share net gains', 'Share positive P&L', 'Invested sessions', 'Invested-sleeve proxy'],
            [[r['symbol'], number(r['net_pnl'], 0), number(r['opening_nav_pp'], 2), pct(r['share_net']), pct(r['share_positive']), r['invested_sessions'], pct(r['invested_sleeve_return'])] for r in eras['evaluation']])+'</details>')
    parts += ['<h2>Weakest risky ETF inspections</h2>',
        '<p>Policy: '+html.escape(weak_name)+'. Rank exposed risky ETFs by the lowest compounded daily net contribution divided by prior-close held value plus executed buy notional. This is a capital-weighted daily invested-sleeve proxy, not exact time-weighted return. No-capital days contribute zero; cash/BIL are excluded. The denominator was declared before outcomes. NAV contribution is shown separately.</p>',
        '<p><a href="denominator-method.json">Dated denominator declaration</a>. Charts show audited adjusted prices and raw volume, momentum, shadow/adopted/actual weights, actual fills and units. JSON includes exact dates and FIFO realized/open lots. Momentum is a gate, not a stop; overnight gaps remain.</p>']
    for row in weak:
        if row['symbol'] is None:
            parts.append('<p>'+html.escape(row['era']+': '+row['reason'])+'</p>'); continue
        parts.append(f'<details><summary>{html.escape(row["era"]+": "+row["symbol"])} — sleeve proxy {pct(row["attribution"]["invested_sleeve_return"])}; contribution {row["attribution"]["opening_nav_pp"]:.2f} pp</summary><img src="{row["chart"]}" alt="Weakest ETF price, volume, gate and holding states"><p><a href="weakest-{row["era"]}.json">Exact daily states, fills and FIFO outcomes</a> · <a href="weakest-{row["era"]}.csv">Daily CSV</a></p></details>')
    parts += ['<h2>Complete preregistered grid</h2><p>All 40 cells × six frictions. Evaluation values are diagnostic and never replace the training-selected choices.</p>',
        '<details><summary>Expand 240 primary evaluation rows</summary>'+table(['Cell', 'Cost / delay', *HEADERS[1:]],
            [[name, scenario, *metric_row('', row['windows']['evaluation'])[1:]] for name, scenarios in surface.items() for scenario, row in scenarios.items()])+'</details>',
        '<h2>Validation, limitations and evidence</h2><p>Exact original-parent replay and native order accounting are separate checks. Native replay validates encoded requested orders, fills, fees, cash and NAV; it does not independently derive the strategy’s signals.</p>',
        '<p>Run provenance: a transient Windows OSError 22 interrupted summary writing at 237 receipts. The valid JSON was retained and the same sealed runner resumed the remaining three receipts. Parameters, thresholds and source seal were unchanged.</p>',
        '<p>The generic evidence validator retains a full-pool scope flag because this operator-authorized first experiment deliberately uses current SOTA original14. It does not establish transfer to the broader universe. App-owned registration and prospective evidence are separate future requirements.</p>',
        '<ul>'+''.join('<li>'+html.escape(x)+'</li>' for x in protocol['limitations'])+'</ul>',
        '<p>No fees/cost ceilings or IC proxy vetoes were used. Research signals are not certified historically disseminated observations merely because price files are audited. Actual cash has zero interest; BIL is shown separately.</p>',
        '<p>'+ ' · '.join(f'<a href="{file}">{label}</a>' for file, label in [('protocol.json', 'Protocol'), ('selection.json', 'Training seal'), ('all-results.csv', 'All results CSV'), ('grid-results.json', 'All windows JSON'), ('attribution.json', 'All ETF attribution'), ('mechanism-comparisons.json', 'Matched effects'), ('uncertainty.json', 'Uncertainty'), ('controls.json', 'Controls'), ('winner-stress.json', 'Winner stress'), ('native-validation.json', 'Native accounting'), ('baseline-validation.json', 'Exact parent'), ('evidence-dossier.json', 'Evidence dossier'), ('evidence-assessment.json', 'Evidence assessment'), ('findings.json', 'Compact findings')])+'</p>',
        '</main></body></html>']
    (st.OUT/'index.html').write_text('\n'.join(parts), encoding='utf8')
    manifest = {p.name: st.digest(p) for p in st.OUT.iterdir() if p.is_file() and p.name != 'report-manifest.json'}
    st.write(st.OUT/'report-manifest.json', manifest)
    print('Report generated', st.OUT/'index.html', 'validation', findings['validation'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['report'], nargs='?', default='report')
    parser.parse_args()
    report()
