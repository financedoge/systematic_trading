"""Report sealed budget/cadence/sensitivity research without selecting new models."""
from __future__ import annotations

from datetime import UTC, date, datetime
import html
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

import research_macro_budget_duration_v2 as st
from macro_budget_duration_core import GROUPS
from report_macro_weather import adapter, load_result, periods, write_csv
from report_sota_budget import HEADERS, attribution, metric_row, number, pct, table, trade_outcomes


COLORS = ['#27435b', '#087f88', '#bc7528', '#9260a7', '#b84750', '#689044']
LABELS = {'old_strategic': 'Earlier strategic control', 'seven_sleeves': 'Seven economic budgets',
          'availability_only': 'Matched duration availability', 'duration_2pct': 'Seven budgets + 2% sensitivity cap',
          'duration_1_5pct': '1.5% cap diagnostic', 'duration_3pct': '3% cap diagnostic'}


def replay_target(replay, weights, indices, events):
    compact, economic, _ = replay.run(weights, indices, 5, 0, detailed=True)
    return st.result_audit(compact, economic, weights, indices, events, replay, 0)


def comparisons(surface, selected):
    pairs = []
    for timing in st.TIMINGS:
        pairs.extend([('seven_sleeves__'+timing, 'old_strategic__'+timing),
                      ('duration_2pct__'+timing, 'availability_only__'+timing),
                      ('availability_only__'+timing, 'seven_sleeves__'+timing)])
    for arm in st.HEADLINE:
        pairs.extend([(arm+'__quarterly', arm+'__monthly'), (selected[arm], arm+'__monthly')])
    out = {}
    for candidate, control in dict.fromkeys(pairs):
        rows = {}
        for scenario in surface[candidate]:
            rows[scenario] = {}
            for era in surface[candidate][scenario]['windows']:
                a = surface[candidate][scenario]['windows'][era]
                b = surface[control][scenario]['windows'][era]
                rows[scenario][era] = {k: a[k]-b[k] for k in ('cagr', 'sharpe', 'max_drawdown', 'annual_turnover')}
        out[candidate+' minus '+control] = rows
    return out


def cross_guards(surface, selected):
    pairs = []
    for arm, control in [('seven_sleeves', 'old_strategic'), ('duration_2pct', 'availability_only')]:
        for timing in dict.fromkeys(['monthly', selected[arm].split('__')[1]]):
            pairs.append((arm+'__'+timing, control+'__'+timing))
    output = {}
    for candidate, control in pairs:
        checks = {}
        for scenario in ('5-0', '10-0', '5-1'):
            a = surface[candidate][scenario]['windows']['evaluation']
            b = surface[control][scenario]['windows']['evaluation']
            checks[scenario] = (st.parent.guarded(a, b, .05 if scenario == '5-0' else 0)
                                and (scenario == '5-0' or a['sharpe'] > b['sharpe']))
        output[candidate+' minus '+control] = dict(cases=checks, passed=all(checks.values()),
            chronological_sharpe_differences={era: surface[candidate]['5-0']['windows'][era]['sharpe']-surface[control]['5-0']['windows'][era]['sharpe']
                for era in ('early', 'later', '2023', '2024', '2025', '2026')})
    return output


def duration_candidate_verdict(guards, selected):
    comparison = selected['duration_2pct']+' minus availability_only__'+selected['duration_2pct'].split('__')[1]
    return comparison, 'guarded_development_advantage' if guards[comparison]['passed'] else 'not_established'


def bootstrap(curves, pairs, window):
    output = {}
    for candidate, control in dict.fromkeys(pairs):
        paths = [curves[n]['paths'] for n in (control, candidate)]
        days = [[r['date'] for r in p] for p in paths]
        if days[0] != days[1]:
            raise ValueError('Paired bootstrap dates differ')
        mask = (np.array(days[0]) >= window[0]) & (np.array(days[0]) <= window[1])
        returns = np.array([np.array([r['nav'] for r in p])/np.r_[1e6, [r['nav'] for r in p[:-1]]]-1 for p in paths]).T[mask]
        rng = np.random.default_rng(20261202)
        samples = []
        for _ in range(2000):
            starts = rng.integers(0, len(returns), int(np.ceil(len(returns)/20)))
            indices = ((starts[:, None]+np.arange(20)) % len(returns)).ravel()[:len(returns)]
            sample = returns[indices]
            mean, std = sample.mean(axis=0), sample.std(axis=0, ddof=1)
            sr = np.divide(mean, std, out=np.zeros(2), where=std > 1e-12)*np.sqrt(252)
            samples.append([sr[1]-sr[0], 252*(mean[1]-mean[0])])
        output[candidate+' minus '+control] = dict(sharpe_difference_95=np.quantile(np.array(samples)[:, 0], [.025, .975]),
            annualized_mean_return_difference_95=np.quantile(np.array(samples)[:, 1], [.025, .975]))
    result = dict(window=window, paired=True, circular=True, block_sessions=20, draws=2000,
        seed=20261202, comparisons=output,
        caveat='Conditional on frozen choices and reused historical sample; no lifetime-search adjustment or fresh holdout claim.')
    st.write(st.OUT/'uncertainty.json', result)
    return result


def withholding(arrays, replay, tapes, selected, attributes, bounds):
    output = {}
    for arm in st.HEADLINE:
        name = selected[arm]
        timing = name.split('__')[1]
        original = np.column_stack([tapes[arm], np.zeros(len(arrays['days']))])
        indices, events = st.adoption_indices(original, arrays['days'].tolist(), st.START, timing)
        cases = {'mixed_funds': ['AGG', 'DBC', 'DBA']}
        for label, era in [('training', 'calibration'), ('retrospective', 'evaluation')]:
            leaders = [r['symbol'] for r in attributes[name][era] if r['invested_sessions'] and r['symbol'] not in ('BIL', 'URTH')][:3]
            cases.update({label+'_top1': leaders[:1], label+'_top3': leaders[:3]})
        output[name] = {}
        for label, removed in cases.items():
            weights = original.copy()
            for symbol in removed:
                weights[:, replay.symbols.index(symbol)] = 0
            result = replay_target(replay, weights, indices, events)
            output[name][label] = dict(removed=removed,
                rule='Leave withheld target capital in cash; retain every other target and adoption date. No refit, reranking or rescaling.',
                windows={key: st.stats(result, *period) for key, period in bounds.items()})
    st.write(st.OUT/'winner-stress.json', output)
    return output


def comparison_chart(curves, selected, window):
    fig, axes = plt.subplots(2, 1, figsize=(13, 7), sharex=True, gridspec_kw={'height_ratios': [2, 1]})
    for arm, color in zip(st.HEADLINE, COLORS):
        name = selected[arm]
        paths = curves[name]['paths']
        days, nav = np.array([r['date'] for r in paths]), np.array([r['nav'] for r in paths])
        ix = np.flatnonzero((days >= window[0]) & (days <= window[1]))
        opening = nav[ix[0]-1] if ix[0] else 1e6
        wealth = np.r_[1, nav[ix]/opening]
        dates = [date.fromisoformat(d) for d in days[ix]]
        axes[0].plot(dates, wealth[1:], color=color, label=LABELS[arm]+' | '+name.split('__')[1])
        axes[1].plot(dates, 100*(wealth/np.maximum.accumulate(wealth)-1)[1:], color=color)
    axes[0].legend(fontsize=8)
    axes[0].set_ylabel('Net wealth, start = 1')
    axes[1].set_ylabel('Drawdown %')
    for ax in axes:
        ax.grid(alpha=.15)
    fig.suptitle('Training-selected policies | 5 bp per side, next-open execution')
    fig.tight_layout()
    fig.savefig(st.OUT/'comparison.png', dpi=145)
    plt.close(fig)


def daily_states(data, result, arm, tapes, audit):
    rows, adopted = [], np.zeros(len(data.symbols))
    for i, path in enumerate(result['paths']):
        day = path['date']
        absolute = data.day_index[day]
        source = audit[absolute-1]
        held_source = audit[absolute]
        if day in result['schedule']:
            adopted = np.array([float(next((r['target_weight'] for r in result['schedule'][day]['targets'] if r['symbol'] == s), 0)) for s in data.symbols])
        target = tapes[arm][absolute-1]
        held = np.array([result['audit'][i]['held_weights'].get(s, 0) for s in data.symbols[:-1]])
        exposure = np.array(source['exposure_matrix'], float)
        ready = np.array(source['duration_ready'], bool)
        bonds = np.array(source['bond_mask'], bool)
        norm = np.array([v if v is not None else 0 for v in source['duration_norm']], float)
        known = bonds & ready
        missing = bonds & ~ready
        held_ready = np.array(held_source['duration_ready'], bool)
        held_norm = np.array([v if v is not None else 0 for v in held_source['duration_norm']], float)
        held_known, held_missing = bonds & held_ready, bonds & ~held_ready
        group_target = exposure.T@target
        group_held = np.array(held_source['exposure_matrix'], float).T@held
        model = source['models'][arm]
        duration = model.get('duration') or {}
        rows.append(dict(date=day, source_close=source['day'], held_risk_known_through=held_source['day'], target=target.tolist(), adopted=adopted[:-1].tolist(),
            held=held.tolist(), group_target=group_target.tolist(), group_held=group_held.tolist(),
            target_cash=1-float(target.sum()), held_cash=1-float(held.sum()),
            target_unmapped_weight=float(target[~np.array(source['mapping_ready'], bool)].sum()),
            held_unmapped_weight=float(held[~np.array(held_source['mapping_ready'], bool)].sum()),
            group_risk=model.get('achieved_group_risk'),
            target_stress100bp_norm=float(target[known]@norm[known]),
            held_stress100bp_norm=float(held[held_known]@held_norm[held_known]),
            held_prior_close_stress100bp_norm=float(held[known]@norm[known]),
            held_missing_duration_weight=float(held[held_missing].sum()),
            target_missing_duration_weight=float(target[missing].sum()),
            scale=duration.get('scaling', 1.), cap_cash=duration.get('cap_cash', 0.),
            missing_duration_cash=duration.get('missing_duration_cash', 0.),
            held_cap_breach=bool(float(held[held_known]@held_norm[held_known]) > .02+1e-12) if arm == 'duration_2pct' else None,
            known_rate_norm_is_partial=bool(np.any(held[held_missing] > 1e-12)),
            unknown_mapping_not_assigned_to_cash=True))
    return rows


def risk_chart(rows):
    dates = [date.fromisoformat(r['date']) for r in rows]
    fig, axes = plt.subplots(4, 1, figsize=(14, 12), sharex=True)
    labels = [*GROUPS, 'Cash', 'Unmapped held/target']
    colors = ['#27435b', '#458aad', '#52a6a0', '#9dc7b2', '#cab460', '#bf8154', '#995d7f', '#d8dfe6', '#b64646']
    for ax, field, cash, missing, title in [(axes[0], 'group_target', 'target_cash', 'target_unmapped_weight', 'Latest theoretical capital %'),
                                           (axes[1], 'group_held', 'held_cash', 'held_unmapped_weight', 'Actual held capital %')]:
        values = np.array([[*r[field], r[cash], r[missing]] for r in rows])
        if np.max(np.abs(values.sum(axis=1)-1)) > 1e-8:
            raise ValueError('Group capital including unclassified exposure does not sum to NAV')
        ax.stackplot(dates, 100*values.T, labels=labels, colors=colors, linewidth=0)
        ax.set_ylabel(title)
        ax.set_ylim(0, 100)
    axes[0].legend(ncol=3, fontsize=7, loc='upper center', bbox_to_anchor=(.5, 1.38))
    for field, label, style in [('target_stress100bp_norm', 'Theoretical known-bond norm', '-'),
                                ('held_stress100bp_norm', 'Held known-bond norm', '--')]:
        axes[2].plot(dates, [100*r[field] for r in rows], label=label, lw=1, ls=style)
    axes[2].axhline(2, color='#bc4949', lw=.7, label='2% target cap')
    axes[2].set_ylabel('100bp rate norm, NAV %')
    axes[2].legend(fontsize=8)
    for field, label in [('missing_duration_cash', 'Cash from missing duration'), ('cap_cash', 'Cash from sensitivity cap'),
                        ('held_missing_duration_weight', 'Held bonds with unavailable duration')]:
        axes[3].plot(dates, [100*r[field] for r in rows], label=label, lw=1)
    axes[3].set_ylabel('NAV %')
    axes[3].legend(fontsize=8)
    for ax in axes:
        ax.grid(alpha=.15)
    fig.suptitle('Selected 2% policy | virtual targets, actual holdings and incomplete rate coverage', y=.995)
    fig.tight_layout()
    fig.savefig(st.OUT/'allocation-and-rate-risk.png', dpi=145)
    plt.close(fig)


def weakest(data, name, result, attributes, bounds, daily, audit):
    days = np.array([r['date'] for r in result['paths']])
    records = []
    for era, window in bounds.items():
        candidates = [r for r in attributes[era] if r['invested_sessions'] and r['symbol'] not in ('BIL', 'URTH')]
        if not candidates:
            records.append(dict(era=era, symbol=None, reason='No exposed risky ETF'))
            continue
        weak = min(candidates, key=lambda r: (r['invested_sleeve_return'], r['symbol']))
        symbol, start, end = weak['symbol'], *window
        j = data.index[symbol]
        ix = np.flatnonzero((days >= start) & (days <= end))
        rows = []
        for i in ix:
            day = str(days[i])
            absolute = data.day_index[day]
            source, state = audit[absolute-1], daily[i]
            rows.append(dict(date=day, adjusted_close=float(data.a['close'][absolute, j]),
                raw_volume=float(data.a['raw_volume'][absolute, j]), theoretical_weight=state['target'][j],
                adopted_weight=state['adopted'][j], held_weight=state['held'][j],
                held_quantity=result['audit'][i]['quantities'].get(symbol, 0),
                admitted=bool(data.a['admitted_at_close'][absolute-1, j]), mapping_ready=source['mapping_ready'][j],
                exposure_row=source['exposure_matrix'][j], duration_ready=source['duration_ready'][j],
                duration_norm=source['duration_norm'][j], duration_source=source['duration_sources'].get(symbol),
                target_cap_scale=state['scale'], portfolio_held_norm=state['held_stress100bp_norm'],
                portfolio_missing_duration=state['held_missing_duration_weight'],
                net_contribution=result['paths'][i]['contribution'][j], actual_execution=result['schedule'].get(day)))
        fills = [f for f in result['fills'] if f['symbol'] == symbol and start <= f['date'] <= end]
        outcomes = trade_outcomes(result['fills'], symbol, start, end, rows[-1]['adjusted_close'])
        fig, axes = plt.subplots(6, 1, figsize=(14, 13), sharex=True, gridspec_kw={'height_ratios': [3, 1, 1.6, 1, 1.2, 1]})
        dates = [date.fromisoformat(r['date']) for r in rows]
        axes[0].plot(dates, [r['adjusted_close'] for r in rows], color=COLORS[0], lw=1, label='Audited adjusted close')
        for side, marker, color in [(1, '^', COLORS[1]), (-1, 'v', '#b64143')]:
            chosen = [f for f in fills if side*f['quantity'] > 0]
            axes[0].scatter([date.fromisoformat(f['date']) for f in chosen], [float(f['price']) for f in chosen], marker=marker, color=color, s=24, label='Buy' if side > 0 else 'Sell')
        axes[0].legend(fontsize=8)
        axes[0].set_ylabel('Adjusted USD')
        axes[1].bar(dates, [r['raw_volume']/1e6 for r in rows], color='#a1b2c3', width=1.1)
        axes[1].set_ylabel('Raw volume, m')
        for field, label, style in [('theoretical_weight', 'Latest theoretical', '-'), ('adopted_weight', 'Last adopted', ':'), ('held_weight', 'Actual held', '--')]:
            axes[2].plot(dates, [100*r[field] for r in rows], label=label, ls=style, lw=1)
        axes[2].legend(fontsize=8, ncol=3)
        axes[2].set_ylabel('ETF weight %')
        for field, label in [('admitted', 'Price/liquidity admitted'), ('mapping_ready', 'Mapping ready'), ('duration_ready', 'Duration ready (bonds only)')]:
            axes[3].step(dates, [int(r[field]) for r in rows], where='post', label=label, lw=.8)
        axes[3].step(dates, [int(r['target_cap_scale'] < 1-1e-12) for r in rows], where='post', label='Portfolio target cap active', lw=.8, ls=':')
        axes[3].legend(fontsize=7, ncol=2)
        axes[3].set_ylabel('Input states')
        axes[4].plot(dates, [100*r['portfolio_held_norm'] for r in rows], label='Portfolio known-bond norm')
        axes[4].axhline(2, color='#b64143', lw=.6, label='2% target cap')
        axes[4].plot(dates, [100*r['duration_norm'] if r['duration_norm'] is not None else np.nan for r in rows], label='ETF decision-known norm', ls=':', lw=.8)
        axes[4].legend(fontsize=8)
        axes[4].set_ylabel('100bp rate norm %')
        axes[5].step(dates, [r['held_quantity'] for r in rows], where='post', color=COLORS[0])
        axes[5].set_ylabel('Adjusted units')
        for ax in axes:
            ax.grid(alpha=.15)
        fig.suptitle(f'{symbol} | {era} | {name}\nWeakest invested-sleeve net proxy {pct(weak["invested_sleeve_return"])}; contribution {weak["opening_nav_pp"]:.2f} NAV pp | no stop overlay', fontsize=11)
        fig.tight_layout()
        filename = f'weakest-{era}.png'
        fig.savefig(st.OUT/filename, dpi=140)
        plt.close(fig)
        st.write(st.OUT/f'weakest-{era}.json', dict(policy=name, window=window, criterion=weak, daily=rows,
            fills=fills, trade_outcomes=outcomes, protection='No stop, intraday protection or emergency override. Adopted calendar/L1 targets only. Duration caps theoretical targets, not guaranteed held risk.'))
        write_csv(st.OUT/f'weakest-{era}.csv', [{k: v for k, v in r.items() if k not in ('duration_source', 'actual_execution')} for r in rows])
        records.append(dict(era=era, chart=filename, policy=name, **weak))
    st.write(st.OUT/'weakest.json', records)
    return records


def evidence(protocol, selection, findings):
    policy = st.ROOT/'config/research-evidence-policy-v1.json'
    refs = {'protocol.json': ['protocol', 'strategy_recipe'], 'input-receipt.json': ['published_input_verification'],
        'selection.json': ['selection'], 'grid-results.json': ['net_results', 'cost_delay', 'chronology'],
        'controls.json': ['matched_controls'], 'uncertainty.json': ['uncertainty'],
        'risk-summary.json': ['decay_stability'], 'weakest.json': ['weakest_inspections'],
        'native-validation.json': ['independent_validation']}
    dossier = dict(schema_version=1, policy_version='research-evidence-v1', policy_sha256=st.digest(policy),
        study_id=protocol['study'], candidate_id=selection['arms']['duration_2pct']['selected'], purpose='retain_research',
        sample=dict(windows=[dict(role=k, start=protocol[k][0], end=protocol[k][1], prior_use='previously_inspected') for k in ('calibration', 'evaluation')],
            selection_basis='training_only', claim='retrospective_development', recipe_frozen_at=protocol['frozen_at'],
            observations_captured_after_freeze=False, trial_count=24,
            prior_search_and_multiplicity='24 cells, six cost/delay cases; three main choices and three diagnostics. Earlier SOTA and macro studies inspected this history. Lifetime search count unknown.',
            label_boundary_and_overlap='No predictive labels fitted this round. Completed-close63-return covariance and historically public age-gated filings; continuous account across split. Bootstrap conditional on fixed choices.'),
        inputs=dict(publication_batch=protocol['price_pin']['batch'], price_basis='dividend_split_adjusted', activity_basis='audited_raw',
            historical_availability='reconstructed_or_unknown', historical_membership='retrospective_or_unknown', full_supported_pool=True,
            limitations_and_missing_policy='Full52 supported candidates,51 risky. Published adjusted/raw histories; independently qualified SEC filing batches. Current-cohort taxonomy, retrospective historical source capture and unresolved foreign DV01 units disclosed. Missing mappings inadmissible; missing duration parks bond target cash.'),
        fixed_and_dynamic_evaluated=True, preregistered_net_rule=str(protocol['selection']),
        net_verdict='guarded_advantage' if findings['net_verdict'] == 'guarded_development_advantage' else 'not_established',
        decay=[dict(signal='Strategic economic risk budgets and dated bond sensitivity', status='not_applicable', horizons=[21, 63], half_life_sessions=None,
            method_uncertainty_and_caveats='No predictive alpha lifetime asserted. Quarterly/monthly/threshold timing, input-age/readiness, annual and two-era net outcomes, neighboring caps and paired block bootstrap assess stability.',
            cadence_and_delay_interpretation='Same daily target tape across four timings;5/10/20bp and next-open/one extra session. Cap applies theoretical target, actual held exposure may drift.')],
        coverage_gaps=['No prospective observations or monitored app-owned composite.', 'Foreign bond monetary units unresolved; incomplete held risk reported separately.',
            'Seven groups are budget conventions, not independent economic factors; first-order norm excludes convexity/spread/currency risks.'],
        prospective_plan_or_gap='Future tracking requires separately governed registered app-owned inputs, model and portfolio version, plus prospective evidence under existing controls.',
        operator_disposition='Finite research only; no promotion, allocation, tracking or broker authorization.',
        artifacts=[dict(path=str((st.OUT/name).relative_to(st.ROOT)), sha256=st.digest(st.OUT/name), roles=roles) for name, roles in refs.items() if (st.OUT/name).exists()])
    st.write(st.OUT/'evidence-dossier.json', dossier)
    from systematic_trading.research.evidence_review import assess
    st.write(st.OUT/'evidence-assessment.json', assess(dossier, st.ROOT, policy))


def report():
    protocol = st.verify()
    st.verify_targets()
    selection = st.read(st.OUT/'selection.json')
    surface = st.read(st.OUT/'grid-results.json')
    if selection['calibration_sha256'] != st.digest(st.OUT/'calibration.json'):
        raise ValueError('Training selection changed')
    if set(surface) != set(protocol['cells']) or any(set(c) != {f'{x}-{y}' for x, y in st.SCENARIOS} for c in surface.values()):
        raise ValueError('Complete 144-case surface required')
    for cases in surface.values():
        for item in cases.values():
            if st.digest(st.ROOT/item['path']) != item['sha256']:
                raise ValueError('Saved evaluation result changed')
    st.initialize()
    arrays, tapes, replay = st._WORKER
    data, bounds = adapter(arrays, replay), periods(protocol)
    audit = st.gzread(st.WORK/'target-audit.json.gz')
    selected = {arm: selection['arms'][arm]['selected'] for arm in st.MODELS}
    names = list(dict.fromkeys([*selected.values(), *[arm+'__monthly' for arm in st.MODELS], *[arm+'__quarterly' for arm in st.HEADLINE],
        'availability_only__'+selected['duration_2pct'].split('__')[1]]))
    curves = {name: load_result(surface, name) for name in names}
    attribute_names = list(dict.fromkeys([selected[arm] for arm in st.HEADLINE]+[arm+'__monthly' for arm in st.HEADLINE]))
    attributes = {name: attribution(data, curves[name], bounds) for name in attribute_names}
    st.write(st.OUT/'attribution.json', attributes)
    controls_path = st.parent.OUT/'controls.json'
    controls = st.read(controls_path)
    # Same pinned price batch, replay start, fees, calendar controls and windows.
    if any(era not in controls['current_SOTA']['windows'] for era in bounds):
        raise ValueError('Parent benchmark windows differ')
    st.write(st.OUT/'controls.json', dict(source=str(controls_path.relative_to(st.ROOT)), source_sha256=st.digest(controls_path),
        reuse='Exact earlier controls: same input pin, replay/accounting and windows. Incumbent positions carried into evaluation, not reset.', values=controls))
    comparison_chart(curves, selected, protocol['evaluation'])
    stresses = withholding(arrays, replay, tapes, selected, attributes, bounds)
    pairs = [('seven_sleeves__monthly', 'old_strategic__monthly'), ('duration_2pct__monthly', 'availability_only__monthly')]
    pairs += [(arm+'__quarterly', arm+'__monthly') for arm in st.HEADLINE]
    if selected['duration_2pct'] != 'duration_2pct__monthly':
        pairs.append((selected['duration_2pct'], 'duration_2pct__monthly'))
    uncertainty = bootstrap(curves, pairs, protocol['evaluation'])
    risk_summary = {}
    daily = None
    for arm in st.HEADLINE:
        name = selected[arm]
        rows = daily_states(data, curves[name], arm, tapes, audit)
        st.gzwrite(st.WORK/f'risk-states-{name}.json.gz', rows)
        risk_summary[name] = {}
        for era, (start, end) in bounds.items():
            r = [x for x in rows if start <= x['date'] <= end]
            risk_summary[name][era] = dict(sessions=len(r),
                mean_group_capital=np.mean([x['group_held'] for x in r], axis=0),
                mean_theoretical_group_risk=np.mean([x['group_risk'] for x in r], axis=0),
                **{'mean_'+k: float(np.mean([x[k] for x in r])) for k in ('target_cash', 'held_cash', 'target_unmapped_weight',
                    'held_unmapped_weight', 'target_stress100bp_norm', 'held_stress100bp_norm', 'held_missing_duration_weight', 'missing_duration_cash', 'cap_cash')},
                target_cap_active_sessions=sum(x['scale'] < 1-1e-12 for x in r),
                held_cap_breach_sessions=sum(x['held_cap_breach'] is True for x in r),
                maximum_known_held_norm=max(x['held_stress100bp_norm'] for x in r))
        if arm == 'duration_2pct':
            daily = rows
            risk_chart(rows)
    st.write(st.OUT/'risk-summary.json', dict(groups=GROUPS, values=risk_summary,
        scope='Rate norms are reported on qualified known bond exposure only; missing held exposure is separate. Group risk is prior-close theoretical; held group capital and rate norm use current-close-known inputs.'))
    weak = weakest(data, selected['duration_2pct'], curves[selected['duration_2pct']], attributes[selected['duration_2pct']], bounds, daily, audit)
    write_csv(st.OUT/'all-results.csv', [dict(cell=name, scenario=scenario, window=era, **metric)
        for name, cases in surface.items() for scenario, row in cases.items() for era, metric in row['windows'].items()])
    for arm in st.HEADLINE:
        write_csv(st.OUT/f'fills-{selected[arm]}.csv', curves[selected[arm]]['fills'])
    native = st.read(st.OUT/'native-validation.json') if (st.OUT/'native-validation.json').exists() else {'status': 'pending'}
    guards = cross_guards(surface, selected)
    duration_comparison, duration_verdict = duration_candidate_verdict(guards, selected)
    findings = dict(generated_at=datetime.now(UTC).isoformat(), validation=native['status'],
        selected_timing=selected, main_choices=list(st.HEADLINE), comparisons=comparisons(surface, selected),
        sample_claim='Retrospective chronological development on reused history; no fresh holdout or structural superiority claim.',
        duration_claim='Verified USD key-rate sensitivity norm, not complete issuer effective duration. Foreign-unit ambiguity remains missing.',
        net_verdict=duration_verdict,
        candidate_verdict_comparison=duration_comparison,
        per_hypothesis_verdicts={key: 'guarded_development_advantage' if value['passed'] else 'not_established' for key, value in guards.items()},
        cross_model_guards=guards,
        model_and_taxonomy_changed_together=True, deployment_authority=False,
        report_source_sha256=st.digest(Path(__file__)))
    st.write(st.OUT/'findings.json', findings)
    evidence(protocol, selection, findings)
    build_html(protocol, surface, selected, controls, risk_summary, stresses, weak, uncertainty, findings)
    files = [p for p in st.OUT.iterdir() if p.is_file() and p.name != 'report-manifest.json']
    st.write(st.OUT/'report-manifest.json', dict(generated_at=datetime.now(UTC).isoformat(), artifacts={p.name: st.digest(p) for p in files}))
    print('Report complete', st.OUT/'index.html', native['status'], flush=True)


def build_html(protocol, surface, selected, controls, risk, stresses, weak, uncertainty, findings):
    old = surface['old_strategic__monthly']['5-0']['windows']['evaluation']
    new = surface['seven_sleeves__monthly']['5-0']['windows']['evaluation']
    duration = surface['duration_2pct__monthly']['5-0']['windows']['evaluation']
    availability = surface['availability_only__monthly']['5-0']['windows']['evaluation']
    chunks = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>Seven economic budgets and bond sensitivity</title><style>body{font:15px/1.55 system-ui,sans-serif;color:#24364b;background:#f4f7fa;margin:0}main{max-width:1220px;margin:auto;padding:35px 22px}h1{font-size:32px;line-height:1.2}h2{margin-top:42px}a{color:#087f88}img{width:100%;height:auto;background:white}table{border-collapse:collapse;width:100%;background:white;font-size:13px}th,td{padding:9px 10px;border-bottom:1px solid #dce5ec;text-align:right}th:first-child,td:first-child{text-align:left}th{background:#e6eef4}.scroll{overflow-x:auto}.note{background:#e5eff2;padding:18px;border-left:4px solid #087f88}code{overflow-wrap:anywhere}details{margin:15px 0}summary{cursor:pointer;font-weight:600}</style><main>',
        '<p>QIS research · December 2, 2026 · retrospective development evidence</p><h1>Seven economic budgets, quarterly timing and explicit bond sensitivity</h1>',
        '<p class="note">Three main choices: the exact earlier strategic control, the operator’s seven-group allocation, and that allocation with a 2% NAV rate-sensitivity cap. The availability-only and neighboring-cap arms are diagnostics. No macro forecast or active strategy was changed.</p>',
        '<p><strong>Result:</strong> The new monthly construction raises net CAGR from '+pct(old['cagr'])+' to '+pct(new['cagr'])+', but its Sharpe improvement does not meet the frozen0.05 requirement. The2% cap changes matched-availability CAGR from '+pct(availability['cagr'])+' to '+pct(duration['cagr'])+' and drawdown from '+pct(availability['max_drawdown'])+' to '+pct(duration['max_drawdown'])+'. Neither cross-model performance claim passes. Quarterly looks better in the later period, but training selected monthly for every model. No incumbent change is justified by this round.</p>',
        '<p>All 52 candidates are inspected; BIL is a separate benchmark. Dated mixed-fund look-through and bond sensitivities must pass publication, identity, unit and age gates. Quarterly policies use the same daily targets as monthly policies. Fixed and target-change schedules are tested after fees and execution delays.</p>',
        '<p><a href="protocol.json">Frozen protocol</a> · <a href="selection.json">Training selections</a> · <a href="all-results.csv">All 144 evaluation cases / eras</a> · <a href="native-validation.json">Independent native validation</a> · <a href="risk-summary.json">Risk and coverage audit</a> · <a href="findings.json">Findings</a></p>',
        '<p>A <a href="implementation-amendment-v2.json">versioned numerical correction</a> handles forced-zero exposure profiles in the entropy optimizer. It preserves the frozen objective and choices; the first run stopped before writing targets or portfolio outcomes. The <a href="target-attempt1-failure.json">original failure</a> and original source seal are retained.</p>',
        '<h2>Training-selected policies</h2>',
        table(HEADERS, [metric_row(selected[arm], surface[selected[arm]]['5-0']['windows']['evaluation']) for arm in st.HEADLINE]),
        '<p>Evaluation: January 3, 2023–November 30, 2026. 5 bp per side, next-open execution. Sharpe uses daily net returns and a zero risk-free rate, consistently with the existing app replay. BIL is compared separately. Timing was chosen only on 2020–22 with Sharpe, return, drawdown and stress-case guards against monthly execution.</p><img src="comparison.png" alt="Selected policy net wealth and drawdown"><p><a href="comparison.png">Open full-size chart</a></p>',
        '<h2>Monthly, quarterly and dynamic timing</h2>']
    for arm in st.HEADLINE:
        chunks += ['<h3>'+html.escape(LABELS[arm])+'</h3>', table(HEADERS, [metric_row(t, surface[arm+'__'+t]['5-0']['windows']['evaluation']) for t in st.TIMINGS])]
    duration_timing = selected['duration_2pct'].split('__')[1]
    chunks += ['<h2>Separate duration control from missing-data cash</h2>',
        '<p>The following arms use the same execution policy: '+html.escape(duration_timing)+'. The cap threshold was fixed before outcomes; the 1.5% and 3% cases do not select a new threshold. Missing-duration targets remain cash in every duration-qualified arm.</p>',
        table(HEADERS, [metric_row(LABELS[arm], surface[arm+'__'+duration_timing]['5-0']['windows']['evaluation']) for arm in ('seven_sleeves', 'availability_only', 'duration_1_5pct', 'duration_2pct', 'duration_3pct')]),
        '<p>Bond-sleeve rate sensitivity is 100 × the sum of absolute verified USD key-rate DV01 divided by fund NAV. This is a conservative first-order magnitude for adverse tenor moves, not a signed parallel-shock loss or issuer effective duration. It covers bond ETFs; commodity collateral and equity rate exposure are outside this cap. Convexity, option/prepayment, spread, currency and stale-position risks remain. Ambiguous foreign-currency units are missing, never converted by assumption. Released capital remains zero-yield ledger cash; BIL is a separate benchmark.</p>',
        '<img src="allocation-and-rate-risk.png" alt="Theoretical and held group capital, sensitivity and missing-data cash"><p><a href="allocation-and-rate-risk.png">Open full-size chart</a></p>',
        '<h3>Risk budgets after feasibility constraints and caps</h3><p>Mean theoretical Euler risk shares in evaluation, expressed under the new seven-group mapping. Equal requested budgets may be infeasible with the admitted liquid instruments; the bond cap then changes those shares again. These are risk contributions, not invested capital or independent factor betas.</p>',
        table(['Group', 'New requested quota', 'Earlier control risk', 'Seven-group risk', '2% cap risk'],
            [[g, pct(1/7), *[pct(risk[selected[a]]['evaluation']['mean_theoretical_group_risk'][i]) for a in st.HEADLINE]] for i, g in enumerate(GROUPS)]),
        table(['Selected policy', 'Mean held cash', 'Cash from missing duration', 'Cash from cap', 'Held bonds missing duration', 'Mean known held norm', 'Cap-active target sessions', 'Held cap-breach sessions'],
            [[selected[a], pct(risk[selected[a]]['evaluation']['mean_held_cash']), pct(risk[selected[a]]['evaluation']['mean_missing_duration_cash']), pct(risk[selected[a]]['evaluation']['mean_cap_cash']), pct(risk[selected[a]]['evaluation']['mean_held_missing_duration_weight']), pct(risk[selected[a]]['evaluation']['mean_held_stress100bp_norm']), risk[selected[a]]['evaluation']['target_cap_active_sessions'], risk[selected[a]]['evaluation']['held_cap_breach_sessions']] for a in st.HEADLINE]),
        '<p>The cap constrains proposed targets. Held exposure can drift between executions, including after a newly published sensitivity observation. Missing held duration makes the reported known-bond norm incomplete. There is no emergency risk-breach trade or intraday stop.</p>',
        '<h2>Chronological robustness and cost/delay</h2>']
    for era in ('calibration', '2020', '2021', '2022', 'early', 'later', '2023', '2024', '2025', '2026'):
        chunks += ['<details><summary>'+era+'</summary>', table(HEADERS, [metric_row(selected[a], surface[selected[a]]['5-0']['windows'][era]) for a in st.HEADLINE]), '</details>']
    for a in st.HEADLINE:
        chunks += ['<details><summary>'+html.escape(selected[a])+' · all costs and delays</summary>', table(HEADERS, [metric_row(s, r['windows']['evaluation']) for s, r in surface[selected[a]].items()]), '</details>']
    chunks += ['<h2>Matched controls and winner dependence</h2>', table(HEADERS, [metric_row(n, controls[n]['windows']['evaluation']) for n in ('cash', 'BIL', 'URTH', 'equal_weight', 'current_SOTA')]),
        '<p><a href="controls.json">All individual buy-and-hold controls</a> · <a href="attribution.json">Full ETF attribution</a> · <a href="winner-stress.json">Training and retrospective winner withholding</a> · <a href="uncertainty.json">Paired 20-session block bootstrap</a></p>']
    for a in st.HEADLINE:
        n = selected[a]
        chunks += ['<details><summary>'+html.escape(n)+' · withholding</summary>', table(HEADERS, [metric_row(label+' ('+', '.join(r['removed'])+')', r['windows']['evaluation']) for label, r in stresses[n].items()]), '</details>']
    chunks += [table(['Comparison', 'Sharpe difference 95% interval', 'Annual mean return difference 95% interval'], [[n, ' to '.join(number(v) for v in r['sharpe_difference_95']), ' to '.join(pct(v) for v in r['annualized_mean_return_difference_95'])] for n, r in uncertainty['comparisons'].items()]),
        '<p>These intervals are conditional on frozen choices and reused history; they do not correct the full research search or establish untouched out-of-sample confidence. Withholding retains other weights and adoption dates, leaving removed capital in cash.</p>',
        '<h2>Weakest risky ETF inspections</h2><p>Lowest net compounded invested-sleeve proxy among exposed risky ETFs, with alphabetical ties. BIL, URTH, cash and never-held assets are excluded. The denominator is prior-close held value plus executed buy notional; zero while idle. This is not exact sleeve time-weighted performance. Exact dates, source states, fills and FIFO trade outcomes accompany each chart.</p>',
        table(['Window', 'ETF', 'Net invested proxy', 'NAV contribution pp', 'Inspection'], [[r['era'], r.get('symbol'), pct(r.get('invested_sleeve_return')), number(r.get('opening_nav_pp'), 2), r.get('chart', '')] for r in weak])]
    for r in weak:
        if r.get('chart'):
            chunks += ['<details'+(' open' if r['era'] == 'evaluation' else '')+'><summary>'+html.escape(r['era']+' · '+r['symbol'])+'</summary><img src="'+r['chart']+'" alt="Weakest ETF detailed inspection"><p><a href="'+r['chart']+'">Full-size chart</a> · <a href="weakest-'+r['era']+'.json">Daily states, exact fills and trade outcomes</a> · <a href="weakest-'+r['era']+'.csv">Daily CSV</a></p></details>']
    chunks += ['<h2>Interpretation and practical limits</h2><p>The new allocator changes both taxonomy and construction: equal requested group risk is projected onto feasible ETF exposures, then maximum-entropy asset budgets feed full-covariance ERC. It is not an isolated relabeling test. Requested group risk, feasible group risk, post-cap risk and actual capital are different quantities. Mixed funds can make equal group quotas infeasible.</p>',
        '<p>Group attribution is a mandate convention, not seven independent economic factors. Equity energy/materials funds remain equity; TIP remains in precious-metals/inflation-linked budgets while its rate sensitivity is capped. Government-guaranteed MBS remains in rates with its residual option/spread risks. No new macro predictor, three-month horizon, commodity supply-shock rule or momentum filter was tested in this round.</p>',
        '<p>Validation: '+html.escape(findings['validation'])+'. Native checks reconcile exact portfolio accounting, not independent signal estimation. Research remains paper-first and ineligible for promotion without additional evidence and operator approval. Existing SOTA, registry, execution and broker controls are unchanged.</p>',
        '<p><a href="../../docs/macro-budget-duration-research-20261202.md">Research design and fixed decisions</a> · <a href="report-manifest.json">Report hashes</a></p></main></html>']
    (st.OUT/'index.html').write_text('\n'.join(chunks), encoding='utf8')


if __name__ == '__main__':
    report()
