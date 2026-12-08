"""Pure portfolio and response helpers for the separately sealed macro study.

Only verified arrays and frozen causal states enter these functions. There are no
source reads, live registry writes, replay execution or strategy selection here.
Rows of returned target arrays use that row's completed close; execution is no
earlier than the following session. Monthly macro forecasts, including unready
ones, are carried without reaching backward to a more convenient observation.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import date
from hashlib import sha256
import json

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from systematic_trading.live.trading_calendar import next_us_trading_day

VERSION = 'macro-weather-hierarchical-portfolios-v1'
GROUPS = {
    'equities': ('EEM', 'EFA', 'EWA', 'EWC', 'EWG', 'EWH', 'EWJ', 'EWT', 'EWU',
        'EWY', 'IAT', 'IBB', 'INDA', 'ITA', 'IWM', 'MCHI', 'MDY', 'SOXX', 'SPY',
        'VGK', 'XLB', 'XLC', 'XLE', 'XLI', 'XLK', 'XLP', 'XLU', 'XLV', 'XLY'),
    'nominal_sovereign': ('IEF', 'TLT', 'SHY', 'IGOV'),
    'credit': ('HYG', 'LQD', 'IBND', 'EMB', 'LEMB'),
    'mixed_securitized': ('AGG', 'MBB'),
    'inflation_linked': ('TIP',),
    'precious_metals': ('GLD', 'SLV', 'PPLT'),
    'other_commodities': ('CORN', 'CPER', 'DBA', 'DBB', 'DBC', 'USO', 'WEAT'),
}
GROUP_NAMES = tuple(GROUPS)
ZONES = ('growth_up_inflation_up', 'growth_up_inflation_down',
         'growth_down_inflation_up', 'growth_down_inflation_down')
START = '2020-01-02'
CONTRACT = dict(version=VERSION, groups=GROUPS, cash_reference='BIL',
    portfolio_start=START, covariance_rows=63, covariance_annualization=252,
    covariance_ddof=1, covariance_diagonal_shrinkage=.1, covariance_diagonal_floor=1e-10,
    weighted_erc='Positive coordinate descent; actual risk-fraction tolerance 1e-10.',
    momentum_sessions=126, momentum_width=2, momentum_minimum=0.,
    momentum_tie_break='Ticker ascending', response_minimum_rows=24,
    response_zone_pseudocount=12, response_ridge_alpha=1.,
    response_labels='Adjacent monthly open-to-next-open less observed BIL; next causal state zone.',
    response_boundary='Entry admission at prior close; end open precedes current known close.',
    response_ridge='Changes between interval endpoint states; complete subset, training-only scale.',
    macro_cadence='Retain latest scheduled monthly forecast, even if unready.',
    macro_group_scores='Current admitted-member mean of frozen monthly active expectations; insufficient members contribute zero.',
    macro_tilt='Average seven-group tied ranks mapped to [0.75,1.25], normalized as risk quotas.',
    empty_momentum_group='Use unfiltered basket covariance; retain its entire capital in cash.',
    missing_group='Reserve 1/7 nominal cash; available group allocator scaled by available_count/7.',
    gross_ceiling=.98, final_name_cap=.45, cap_excess='Cash, no redistribution',
    early_exit='None', actual_risk='Final capped weights against current 63-return asset covariance.')


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
        allow_nan=False).encode('utf8')).hexdigest()


def _month(day):
    value = date.fromisoformat(day)
    return value.year*12+value.month


def _inputs(a):
    symbols = [str(x) for x in a['symbols']]
    days = [str(x) for x in a['days']]
    if len(set(symbols)) != len(symbols) or len(set(days)) != len(days) or days != sorted(days):
        raise ValueError('Unique symbols and increasing unique price sessions required')
    if 'BIL' not in symbols:
        raise ValueError('Observed BIL reference is required')
    shape = (len(days), len(symbols))
    opens = np.asarray(a['open'], dtype=float)
    closes = np.asarray(a['close'], dtype=float)
    admitted = np.asarray(a['admitted_at_close'], dtype=bool)
    if any(item.shape != shape for item in (opens, closes, admitted)):
        raise ValueError('Price and admission arrays must align with dates/symbols')
    return symbols, days, opens, closes, admitted


def covariance(returns):
    """Phase-1 definition, applied separately to assets and current group baskets."""
    values = np.asarray(returns, dtype=float)
    if values.ndim != 2 or values.shape[0] != 63 or not values.shape[1]:
        raise ValueError('Covariance requires 63 complete aligned return rows')
    if not np.isfinite(values).all():
        raise ValueError('Missing covariance observations; imputation is prohibited')
    centered = values-values.mean(axis=0)
    sample = (252/62)*centered.T@centered
    return .9*sample+.1*np.diag(np.diag(sample))+1e-10*np.eye(values.shape[1])


def risk_contributions(weights, matrix):
    weights = np.asarray(weights, dtype=float)
    variance = float(weights@matrix@weights)
    if not np.isfinite(variance) or variance < 0:
        raise ValueError('Invalid portfolio variance')
    return weights*(matrix@weights)/variance if variance > 0 else np.zeros_like(weights)


def weighted_erc(matrix, quotas):
    """Solve positive weighted risk budgets, checking actual risk fractions."""
    covariance_matrix = np.asarray(matrix, dtype=float)
    quotas = np.asarray(quotas, dtype=float)
    count = len(quotas)
    if (not count or covariance_matrix.shape != (count, count)
            or not np.isfinite(covariance_matrix).all() or not np.isfinite(quotas).all()
            or np.any(quotas <= 0) or not np.allclose(covariance_matrix, covariance_matrix.T,
                atol=1e-12, rtol=1e-12)):
        raise ValueError('Finite symmetric covariance and positive aligned quotas required')
    if np.any(np.diag(covariance_matrix) <= 0):
        raise ValueError('Positive covariance diagonal required')
    # Cholesky rejects invalid matrices without relying on coordinate convergence.
    np.linalg.cholesky(covariance_matrix)
    quota = quotas/quotas.sum()
    scaled = covariance_matrix/float(np.diag(covariance_matrix).mean())
    x = np.sqrt(quota/np.diag(scaled))
    for iteration in range(1, 10001):
        for i in range(count):
            diagonal = scaled[i, i]
            cross = float(scaled[i]@x-diagonal*x[i])
            root = np.sqrt(cross*cross+4*diagonal*quota[i])
            x[i] = 2*quota[i]/(root+cross) if cross >= 0 else (root-cross)/(2*diagonal)
        weights = x/x.sum()
        if np.max(np.abs(risk_contributions(weights, covariance_matrix)-quota)) < 1e-10:
            return weights, iteration
    raise ValueError('Weighted ERC did not meet actual risk-fraction tolerance')


def rank_quotas(scores, *, ready):
    """Return seven positive quotas; exact ties receive their average rank."""
    values = np.asarray([scores[group] for group in GROUP_NAMES], dtype=float)
    if not np.isfinite(values).all():
        raise ValueError('Finite scores required, including zeros for insufficient evidence')
    ranks = np.full(7, 3.)
    if ready:
        for value in np.unique(values):
            mask = values == value
            ranks[mask] = np.count_nonzero(values < value)+(np.count_nonzero(mask)-1)/2
    multipliers = .75+ranks/6*.5
    quota = multipliers/multipliers.sum()
    return dict(scores=dict(zip(GROUP_NAMES, values.tolist(), strict=True)),
        ranks=dict(zip(GROUP_NAMES, ranks.tolist(), strict=True)),
        multipliers=dict(zip(GROUP_NAMES, multipliers.tolist(), strict=True)),
        quotas=dict(zip(GROUP_NAMES, quota.tolist(), strict=True)), macro_ready=bool(ready))


def _zone(row):
    if not row.get('state_ready'):
        return None
    growth, inflation = row.get('growth_label'), row.get('inflation_label')
    if growth not in (0, 1) or inflation not in (0, 1):
        raise ValueError('Ready causal state requires binary growth/inflation labels')
    return f"growth_{'up' if growth else 'down'}_inflation_{'up' if inflation else 'down'}"


def _probabilities(forecast):
    if not forecast['ready']:
        return None
    value = forecast['probabilities']
    if not isinstance(value, dict) or set(value) != set(ZONES):
        raise ValueError('Ready forecast must supply all four zone probabilities')
    probabilities = np.array([value[z] for z in ZONES], dtype=float)
    if (not np.isfinite(probabilities).all() or (probabilities < 0).any()
            or abs(float(probabilities.sum())-1) > 1e-10):
        raise ValueError('Invalid joint forecast probabilities')
    return {zone:float(value[zone]) for zone in ZONES}


def _ridge(rows):
    complete = [row for row in rows if row['changes'] is not None]
    output = dict(ready=False, count=len(complete), minimum_count=24, alpha=1.,
        predictors=['change_growth_score', 'change_inflation_acceleration'],
        coefficients_per_training_std=None, intercept=None, scaler_mean=None,
        scaler_scale=None, r_squared=None, first_entry=None, last_end=None)
    if len(complete) < 24:
        return output
    x = np.array([row['changes'] for row in complete], dtype=float)
    y = np.array([row['excess_return'] for row in complete], dtype=float)
    scaler = StandardScaler().fit(x)
    transformed = scaler.transform(x)
    model = Ridge(alpha=1.).fit(transformed, y)
    residual = y-model.predict(transformed)
    total = float(np.sum((y-y.mean())**2))
    output.update(ready=True, coefficients_per_training_std=model.coef_.tolist(),
        intercept=float(model.intercept_), scaler_mean=scaler.mean_.tolist(),
        scaler_scale=scaler.scale_.tolist(),
        r_squared=1-float(residual@residual)/total if total > 0 else None,
        first_entry=complete[0]['entry'], last_end=complete[-1]['end'])
    return output


def conditional_response(a, states, forecasts, decision):
    """Fit the declared descriptive response using completed labels only.

    Conditional returns require the next state; ridge additionally requires both
    endpoint scores. The smaller ridge sample and all zone/episode counts remain
    visible. An end open on the cutoff date is eligible because it precedes that
    day's close. The current decision open is never available at its prior close.
    """
    symbols, days, opens, _, admitted = _inputs(a)
    if decision not in states or decision not in forecasts:
        raise ValueError('The scheduled monthly state and forecast are required')
    cutoff = states[decision]['known_through']
    if cutoff >= decision or forecasts[decision]['known_through'] != cutoff:
        raise ValueError('Monthly response cutoff does not match state/forecast')
    probability = _probabilities(forecasts[decision])
    by_day = {day:i for i,day in enumerate(days)}
    bil = symbols.index('BIL')
    known = sorted(d for d in states if d <= decision and states[d]['known_through'] <= cutoff)
    intervals, training = [], {symbol:[] for symbol in symbols if symbol != 'BIL'}
    skipped = dict(calendar_gap=0, outside_published_prices=0, incomplete_end_open=0,
        next_state_unready=0, cash_price_missing=0)
    for origin, target in zip(known, known[1:]):
        if _month(target)-_month(origin) != 1:
            skipped['calendar_gap'] += 1
            continue
        if target > cutoff:
            skipped['incomplete_end_open'] += 1
            continue
        if origin not in by_day or target not in by_day or by_day[origin] == 0:
            skipped['outside_published_prices'] += 1
            continue
        zone = _zone(states[target])
        if zone is None:
            skipped['next_state_unready'] += 1
            continue
        start, end = by_day[origin], by_day[target]
        cash = opens[[start, end], bil]
        if not np.isfinite(cash).all() or (cash <= 0).any():
            skipped['cash_price_missing'] += 1
            continue
        changes = None
        scores = [states[d].get(key) for d in (origin, target)
                  for key in ('growth_score', 'inflation_acceleration')]
        if all(x is not None and np.isfinite(float(x)) for x in scores):
            changes = [float(scores[2]-scores[0]), float(scores[3]-scores[1])]
        interval = dict(entry=origin, end=target, zone=zone,
            label_known_through=states[target]['known_through'],
            entry_admission_known_through=days[start-1],
            cash_return=float(cash[1]/cash[0]-1), changes=changes)
        interval_index = len(intervals)
        intervals.append(interval)
        for j,symbol in enumerate(symbols):
            if symbol == 'BIL' or not admitted[start-1, j]:
                continue
            pair = opens[[start, end], j]
            if not np.isfinite(pair).all() or (pair <= 0).any():
                continue
            training[symbol].append(dict(**interval, interval_index=interval_index,
                excess_return=float(pair[1]/pair[0]-1-interval['cash_return'])))
    per_symbol = {}
    for symbol,rows in training.items():
        count = len(rows)
        mean = float(np.mean([row['excess_return'] for row in rows])) if rows else None
        counts = {zone:sum(row['zone'] == zone for row in rows) for zone in ZONES}
        episodes = {zone:0 for zone in ZONES}
        previous = None
        for row in rows:
            if previous is None or previous['zone'] != row['zone'] or previous['end'] != row['entry']:
                episodes[row['zone']] += 1
            previous = row
        ready = count >= 24
        means = {zone:(sum(row['excess_return'] for row in rows if row['zone'] == zone)
            +12*mean)/(counts[zone]+12) for zone in ZONES} if ready else None
        expected = sum(probability[z]*means[z] for z in ZONES) if ready and probability else None
        per_symbol[symbol] = dict(ready=ready, count=count, minimum_count=24,
            unconditional_mean=mean, zone_counts=counts, zone_episode_counts=episodes,
            absent_zones=[z for z in ZONES if counts[z] == 0], pseudocount=12,
            shrunk_zone_means=means, expected_excess_return=expected,
            active_excess_return=float(expected-mean) if expected is not None else 0.,
            first_entry=rows[0]['entry'] if rows else None,
            last_end=rows[-1]['end'] if rows else None,
            last_label_cutoff=rows[-1]['label_known_through'] if rows else None,
            example_indices=[row['interval_index'] for row in rows],
            training_sha256=_digest(rows), ridge=_ridge(rows))
    result = dict(version=VERSION, decision=decision, known_through=cutoff,
        forecast_ready=bool(forecasts[decision]['ready']), probabilities=probability,
        forecast_model_hash=forecasts[decision].get('model_hash'),
        intervals=intervals, skipped=skipped, symbols=per_symbol,
        interpretation='Descriptive associations; no causal response or calibrated forecast claim.')
    result['response_hash'] = _digest(result)
    return result


def prepare_responses(a, states, forecasts):
    """Convenience entry point; no response sees a future completed interval."""
    if set(states) != set(forecasts):
        raise ValueError('States and forecasts must cover the same scheduled decisions')
    return {day:conditional_response(a, states, forecasts, day) for day in sorted(states)}


def _group_indexes(symbols, recipe):
    index = {symbol:i for i,symbol in enumerate(symbols)}
    supported = {symbol for members in GROUPS.values() for symbol in members}
    if set(symbols)-supported-{'BIL'}:
        raise ValueError('Symbol outside the frozen supported group contract')
    if recipe.get('supported_symbols') is not None and set(recipe['supported_symbols']) != set(symbols):
        raise ValueError('Recipe supported universe and price arrays disagree')
    taxonomy = recipe.get('granular_class', {})
    for symbol in symbols:
        if symbol in taxonomy and (str(taxonomy[symbol]).startswith('equity_') != (symbol in GROUPS['equities'])):
            raise ValueError('Equity group conflicts with pinned granular taxonomy')
    return {group:[index[symbol] for symbol in members if symbol in index]
            for group,members in GROUPS.items()}


def _geometry(eligible, group_indexes, symbols, returns, asset_matrix, momentum, *, filtered):
    """Current basket histories for covariance; never a backfilled strategy NAV."""
    positions = {j:i for i,j in enumerate(eligible)}
    groups, baskets = {}, []
    for name in GROUP_NAMES:
        members = [j for j in group_indexes[name] if j in positions]
        if not members:
            groups[name] = dict(admitted=[], selected=[], covariance_members=[],
                within_weights=[], covariance_weights=[], empty_reason='no_admitted_member',
                within_solver_iterations=0, covariance_solver_iterations=0)
            continue
        selected = members
        if filtered:
            selected = sorted((j for j in members if momentum[j] > 0),
                key=lambda j:(-momentum[j], symbols[j]))[:2]
        reference = selected if selected else members
        locations = [positions[j] for j in reference]
        relative, iterations = weighted_erc(asset_matrix[np.ix_(locations, locations)],
            np.ones(len(locations)))
        baskets.append(returns[:, locations]@relative)
        groups[name] = dict(admitted=[symbols[j] for j in members],
            selected=[symbols[j] for j in selected], covariance_members=[symbols[j] for j in reference],
            within_weights=relative.tolist() if selected else [],
            covariance_weights=relative.tolist(),
            empty_reason=None if selected else 'no_positive_momentum',
            within_solver_iterations=iterations if selected else 0,
            covariance_solver_iterations=iterations)
    available = [name for name in GROUP_NAMES if groups[name]['admitted']]
    group_matrix = covariance(np.column_stack(baskets)) if baskets else None
    return dict(groups=groups, available=available, covariance=group_matrix)


def _allocate(geometry, quotas, symbols, eligible, asset_matrix):
    weights = np.zeros(len(symbols))
    uncapped = np.zeros(len(symbols))
    names = geometry['available']
    capital, group_rc, iterations = np.array([]), np.array([]), 0
    if names:
        relative, iterations = weighted_erc(geometry['covariance'], [quotas[name] for name in names])
        capital = relative*len(names)/7
        group_rc = risk_contributions(relative, geometry['covariance'])
    index = {symbol:i for i,symbol in enumerate(symbols)}
    groups, parked = {}, 0.
    for name in GROUP_NAMES:
        details = dict(geometry['groups'][name])
        position = names.index(name) if name in names else None
        share = float(capital[position]) if position is not None else 0.
        covariance_rc = float(group_rc[position]) if position is not None else None
        for symbol,within in zip(details['selected'], details['within_weights'], strict=True):
            uncapped[index[symbol]] = .98*share*within
        empty_cash = .98*share if details['empty_reason'] == 'no_positive_momentum' else 0.
        parked += empty_cash
        details.update(risk_quota=float(quotas[name]), capital_before_gross=share,
            planned_capital=.98*share, covariance_risk_fraction=covariance_rc,
            parked_momentum_cash=empty_cash,
            reserved_missing_cash=.98/7 if position is None else 0.)
        groups[name] = details
    weights[:] = np.minimum(uncapped, .45)
    asset_rc = np.zeros(len(symbols))
    variance = 0.
    if eligible:
        active = weights[eligible]
        variance = float(active@asset_matrix@active)
        asset_rc[eligible] = risk_contributions(active, asset_matrix)
    for name,details in groups.items():
        positions = [index[symbol] for symbol in GROUPS[name] if symbol in index]
        details.update(actual_target_weight=float(weights[positions].sum()),
            actual_risk_fraction=float(asset_rc[positions].sum()),
            cap_cash=float((uncapped[positions]-weights[positions]).sum()))
    missing_cash = .98*(7-len(names))/7
    cap_cash = float((uncapped-weights).sum())
    cash = float(1-weights.sum())
    if abs(cash-(.02+missing_cash+parked+cap_cash)) > 1e-10:
        raise ValueError('Cash decomposition failed; an empty budget was reallocated')
    return weights, dict(groups=groups, available_group_count=len(names),
        group_solver_iterations=iterations, group_quotas=dict(quotas), gross=float(weights.sum()),
        cash=cash, base_cash=.02, reserved_missing_group_cash=missing_cash,
        parked_momentum_cash=parked, cap_cash=cap_cash,
        cap_binding=[symbols[j] for j in np.flatnonzero(uncapped > .45)],
        actual_risk_contributions={symbols[j]:float(asset_rc[j]) for j in eligible},
        annualized_variance=variance, covariance_rows=63 if eligible else 0)


def prepare_targets(a, recipe, features, states, forecasts):
    """Return strategic/momentum/macro daily close targets plus model/weight audits.

    ``weights[arm][t]`` uses close t and the latest scheduled macro decision no
    later than session t+1. The final row is retained as a pending target even
    when the verified price batch does not contain its execution session.
    """
    symbols, days, _, closes, admitted = _inputs(a)
    if set(features) != set(states) or set(states) != set(forecasts):
        raise ValueError('Features, causal states and forecasts must align by monthly decision')
    schedule = sorted(states)
    if len({_month(day) for day in schedule}) != len(schedule):
        raise ValueError('At most one scheduled decision per calendar month')
    for day in schedule:
        cutoff = states[day]['known_through']
        if cutoff >= day or any(rows[day]['known_through'] != cutoff for rows in (features, forecasts)):
            raise ValueError('Monthly source cutoff mismatch')
    groups = _group_indexes(symbols, recipe)
    response = prepare_responses(a, states, forecasts)
    monthly = {day:dict(response=response[day], forecast_ready=forecasts[day]['ready'],
        probabilities=_probabilities(forecasts[day]), first_target_close=None, first_target=None)
        for day in schedule}
    arrays = {arm:np.zeros((len(days), len(symbols))) for arm in ('strategic', 'momentum', 'macro')}
    daily = []
    for t,day in enumerate(days):
        signal = days[t+1] if t+1 < len(days) else str(next_us_trading_day(date.fromisoformat(day)))
        source_index = bisect_right(schedule, signal)-1
        source = schedule[source_index] if source_index >= 0 else None
        if source is not None and states[source]['known_through'] > day:
            raise ValueError('Selected scheduled forecast is unavailable at current close')
        forecast = forecasts[source] if source else None
        ready = bool(forecast and forecast['ready'])
        record = dict(index=t, known_through=day, signal_session=signal,
            ready=False, reason='before_portfolio_start', macro_source=source,
            macro_known_through=states[source]['known_through'] if source else None,
            macro_forecast_ready=ready, macro_probabilities=_probabilities(forecast) if forecast else None,
            macro_carry_age_days=(date.fromisoformat(signal)-date.fromisoformat(source)).days if source else None,
            arms={})
        if signal < START:
            daily.append(record)
            continue
        if t < 126:
            record['reason'] = 'insufficient_price_warmup'
            daily.append(record)
            continue
        eligible = [j for j,symbol in enumerate(symbols) if symbol != 'BIL' and admitted[t, j]]
        history = closes[t-63:t+1, eligible]
        momentum_prices = closes[[t-126, t]][:, eligible]
        if (not np.isfinite(history).all() or np.any(history <= 0)
                or not np.isfinite(momentum_prices).all() or np.any(momentum_prices <= 0)):
            raise ValueError('Admitted asset has missing/nonpositive required prices; no fill')
        returns = history[1:]/history[:-1]-1
        asset_matrix = covariance(returns) if eligible else np.zeros((0, 0))
        momentum = np.zeros(len(symbols))
        momentum[eligible] = momentum_prices[1]/momentum_prices[0]-1
        strategic = _geometry(eligible, groups, symbols, returns, asset_matrix, momentum, filtered=False)
        selected = _geometry(eligible, groups, symbols, returns, asset_matrix, momentum, filtered=True)
        scores = {}
        for group in GROUP_NAMES:
            members = strategic['groups'][group]['admitted']
            active = [response[source]['symbols'][symbol]['active_excess_return'] for symbol in members] if source else []
            scores[group] = float(np.mean(active)) if active else 0.
        tilt = rank_quotas(scores, ready=ready)
        uniform = {group:1/7 for group in GROUP_NAMES}
        for arm,geometry,quotas in (('strategic', strategic, uniform),
                ('momentum', selected, uniform), ('macro', selected, tilt['quotas'])):
            weights, diagnostics = _allocate(geometry, quotas, symbols, eligible, asset_matrix)
            arrays[arm][t] = weights
            record['arms'][arm] = diagnostics
        record.update(ready=True, reason='completed_close_only',
            admitted=[symbols[j] for j in eligible],
            momentum126={symbols[j]:float(momentum[j]) for j in eligible}, macro_tilt=tilt,
            response_hash=response[source]['response_hash'] if source else None)
        if source and monthly[source]['first_target_close'] is None:
            monthly[source].update(first_target_close=day,
                first_target=dict(signal_session=signal, arms=record['arms'], macro_tilt=tilt))
        daily.append(record)
    return dict(version=VERSION, contract=CONTRACT, contract_sha256=_digest(CONTRACT),
        symbols=symbols, days=days, weights=arrays, monthly=monthly, daily=daily)
