"""Versioned numerical amendment; preserve the original protocol and v1 seal."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
import time
import sys
from zoneinfo import ZoneInfo

import numpy as np

import research_macro_weather as parent
from systematic_trading.live.trading_calendar import next_us_trading_day


ROOT = Path(__file__).resolve().parents[1]
STUDY = 'macro-budget-duration-20261202-v1'
OUT = ROOT/'research'/STUDY
WORK = ROOT/'var/research'/STUDY
IMPLEMENTATION_SEAL = OUT/'implementation-seal-v2.json'
AMENDMENT = OUT/'implementation-amendment-v2.json'
START = '2020-01-02'
MODELS = ARMS = ('old_strategic', 'seven_sleeves', 'availability_only',
                 'duration_2pct', 'duration_1_5pct', 'duration_3pct')
HEADLINE = ('old_strategic', 'seven_sleeves', 'duration_2pct')
CAPS = {'availability_only':None, 'duration_2pct':.02, 'duration_1_5pct':.015, 'duration_3pct':.03}
BOND_SYMBOLS = ('IEF', 'TLT', 'SHY', 'IGOV', 'AGG', 'MBB', 'HYG', 'LQD', 'IBND', 'EMB', 'LEMB', 'TIP')
SCENARIOS, TRAIN_SCENARIOS = parent.SCENARIOS, parent.TRAIN_SCENARIOS
read, write, gzread, gzwrite, digest, clean, stats = (
    parent.read, parent.write, parent.gzread, parent.gzwrite, parent.digest, parent.clean, parent.stats)
result_audit = parent.result_audit
_WORKER = None
TIMINGS = {
    'monthly': dict(base='monthly', threshold=None),
    'quarterly': dict(base='quarterly', threshold=None),
    'quarterly_l1_0.10': dict(base='quarterly', threshold=.10),
    'quarterly_l1_0.20': dict(base='quarterly', threshold=.20),
}
CADENCE_CONTRACT = dict(version='macro-budget-duration-cadence-v1',
    policies=TIMINGS, distance='Full target L1, including residual cash, versus last adopted target.',
    trigger='Strictly exceeds threshold; numerical equality tolerance 1e-12.',
    quarterly='Mandatory adoption for first eligible execution session in January, April, July and October.',
    initial='Adopt at the completed close immediately preceding the common replay start.',
    signal_horizon='Unchanged by execution cadence; no three-month forecasting or response label conversion.',
    theoretical_target='Same completed-close daily target tape across every timing policy.',
    execution='Next session open or one extra session, frozen original target, size at prior execution close.',
    terminal='Retain a pending terminal decision using the next supported US equity session.')


def scheduled_boundary(known_through, signal_session, base):
    """Calendar execution period, using the actual next eligible session."""
    close, signal = date.fromisoformat(known_through), date.fromisoformat(signal_session)
    if signal <= close:
        raise ValueError('Signal session must follow completed close')
    if base == 'monthly':
        return (close.year, close.month) != (signal.year, signal.month)
    if base == 'quarterly':
        return (close.year, (close.month-1)//3) != (signal.year, (signal.month-1)//3)
    raise ValueError('Unsupported calendar base')


def adoption_indices(weights, days, start, timing):
    """Select close rows only; never modify targets or forecasting horizons."""
    if timing not in TIMINGS:
        raise ValueError('Unsupported cadence policy')
    days = list(map(str, days))
    matrix = np.asarray(weights, dtype=float)
    if (days != sorted(set(days)) or start not in days or days.index(start) == 0
            or matrix.ndim != 2 or matrix.shape[0] != len(days)
            or not np.isfinite(matrix).all() or np.any(matrix < 0)
            or np.any(matrix.sum(axis=1) > 1+1e-12)):
        raise ValueError('Aligned long-only target rows and prior-close replay warmup required')
    first, policy = days.index(start)-1, TIMINGS[timing]
    anchor, indices, events = None, [], []
    for index in range(first, len(days)):
        day = days[index]
        signal = days[index+1] if index+1 < len(days) else str(next_us_trading_day(date.fromisoformat(day)))
        calendar = scheduled_boundary(day, signal, policy['base'])
        latest = np.append(matrix[index], max(0., 1-float(matrix[index].sum())))
        distance = None if anchor is None else float(np.abs(latest-anchor).sum())
        dynamic = (anchor is not None and policy['threshold'] is not None
                   and distance > policy['threshold']+1e-12)
        if anchor is None or calendar or dynamic:
            indices.append(index)
            events.append(dict(index=index, known_through=day, signal_session=signal,
                calendar=calendar, calendar_base=policy['base'], dynamic=dynamic,
                initial=anchor is None, distance=distance, threshold=policy['threshold']))
            anchor = latest.copy()
    return indices, events


def verify_parent():
    """Verify pinned published prices and saved evidence without any new fit."""
    receipt = parent.verify_inputs()
    parent.verify()
    parent.verify_targets()
    surface = parent.read(parent.OUT/'grid-results.json')
    baseline = surface['strategic__monthly']['5-0']
    baseline_path = ROOT/baseline['path']
    if parent.digest(baseline_path) != baseline['sha256']:
        raise ValueError('Saved old-strategic baseline changed')
    paths = [parent.OUT/name for name in ('input-receipt.json', 'protocol.json',
             'implementation-seal.json', 'target-receipt.json', 'grid-results.json', 'closure-20261202.json',
             'controls.json', 'report-manifest.json')]
    if parent.digest(parent.OUT/'controls.json') != parent.read(parent.OUT/'report-manifest.json')['artifacts']['controls.json']:
        raise ValueError('Saved matched benchmark controls changed')
    paths += [parent.WORK/name for name in ('inputs.npz', 'recipe.json', 'targets.npz', 'target-audit.json.gz')]
    paths.append(baseline_path)
    a = np.load(parent.WORK/'inputs.npz', allow_pickle=False)
    if len(a['symbols']) != 52 or 'BIL' not in a['symbols']:
        raise ValueError('Full supported parent cohort is required')
    return dict(parent_study=parent.OUT.name, price_pin=receipt['price_pin'],
        start=str(a['days'][0]), through=str(a['days'][-1]), observations=len(a['days']),
        symbols=a['symbols'].tolist(), parent_baseline=baseline['path'],
        verified_files={str(path.relative_to(ROOT)):parent.digest(path) for path in paths},
        shared_price_histories=receipt['price_files'], limitations=receipt['limitations'])


def prepare():
    if (OUT/'protocol.json').exists():
        raise ValueError('A frozen study must not be replaced by preparation scaffolding')
    verified = verify_parent()
    pin = dict(schema_version=1, study=STUDY, status='active_preparation',
        verified_at=datetime.now(UTC).isoformat(), **verified,
        source_sha256=parent.digest(Path(__file__)),
        use='Reference existing immutable files; no duplicated source, prices or output trees.',
        protection='Active research demand overrides the parent closure classification for required files. '
            'Keep this pins manifest in active_research_metadata until this new study closes.',
        protected_paths=[str(parent.WORK), verified['price_pin']['root']],
        retirement_scope='The existing maintenance guard protects referenced closed studies as whole folders; '
            'this temporary broader protection requires no runtime registry change. No deletion performed.',
        new_targets_generated=False, portfolio_performance_calculated=False)
    parent.write(OUT/'active-input-pins.json', pin)
    from systematic_trading.storage.artifact_retention import active_research_metadata
    if OUT/'active-input-pins.json' not in active_research_metadata(ROOT/'research'):
        raise ValueError('Active input pin is not discoverable by retention guards')
    parent.write(OUT/'scaffold-plan.json', dict(schema_version=1, study=STUDY,
        status='draft_not_frozen', models=MODELS, cadence=CADENCE_CONTRACT,
        proposed_cells=[model+'__'+timing for model in MODELS for timing in TIMINGS],
        proposed_scenarios=parent.SCENARIOS,
        unchanged_price_history=verified['price_pin'],
        interface=dict(inputs='Existing parent inputs.npz/recipe.json, hash checked; duration provider unresolved.',
            provider='prepare_targets(arrays, recipe, *, duration_inputs, contract) -> weights + daily audit',
            weights='dict of three Nx52 arrays indexed by completed close; identical tape reused across timings.',
            daily='Per-close membership, sleeve mapping/budgets, covariance/risk shares, cash and duration provenance.',
            old_control='Reuse saved old strategic tape exactly and reconcile monthly baseline before comparison.',
            replay='run_range_breakout.Replay with 52 candidates plus nonselectable URTH; shared app accounting.',
            accounting='Reuse research_macro_weather.result_audit; retain original target and pre-execution references.',
            validation='Separate new native validator; reuse standard reference/native APIs, no sealed source edits.'),
        pending_before_freeze=['Final user seven-sleeve membership and budgets',
            'Historically available duration input coverage and missing-data rule',
            'Duration-adjustment mathematical definition, boundaries and monitoring',
            'Primary timing, training-only selector guards, evaluation dates and sample-reuse disclosure',
            'Root review, actual-time protocol freeze and source seal'],
        constraints=['No new real-data targets, fits or portfolio performance in preparation',
            'No calendar-induced forecast/return-label horizon change',
            'No changes to parent closure, source seals or runtime package',
            'No registration, allocation, broker or approval changes'],
        input_pin_sha256=parent.digest(OUT/'active-input-pins.json')))
    print('Preparation only: full52 parent inputs valid; active pins recorded; 24 proposed cells; no new targets/performance.', flush=True)


def verify_inputs():
    receipt = read(OUT/'input-receipt.json')
    for group in ('artifacts', 'sources', 'published_files'):
        for path, expected in receipt[group].items():
            if digest(ROOT/path) != expected:
                raise ValueError('Qualified input/source changed: '+path)
    verify_parent()
    return receipt


def prepare_inputs(exposure_publication=None, duration_publication=None):
    """Align already published observations; no target, fit or replay is run."""
    if (OUT/'protocol.json').exists():
        raise ValueError('Cannot replace qualified inputs after protocol freeze')
    if (OUT/'input-receipt.json').exists():
        verify_inputs()
        print('Existing qualified inputs verified; no regeneration.', flush=True)
        return
    import macro_group_exposures as group
    import macro_duration_inputs as duration
    import macro_budget_duration_core_v2 as core
    from systematic_trading.live.trading_calendar import us_equity_market_close
    prepare()
    verified = verify_parent()
    exposure_publication = Path(exposure_publication or group.DEFAULT_PUBLICATION).resolve()
    duration_publication = Path(duration_publication or duration.DEFAULT_PUBLICATION).resolve()
    group_receipt = group.verify_publication(exposure_publication)
    if tuple(group.GROUPS) != core.GROUPS:
        raise ValueError('Published exposure group order differs from allocator')
    a = dict(np.load(parent.WORK/'inputs.npz', allow_pickle=False))
    days, symbols = a['days'].tolist(), a['symbols'].tolist()
    dated_duration = duration.prepare_duration(days, symbols, publication=duration_publication)
    shape = a['close'].shape
    exposures, mapping_ready, audit = np.zeros((*shape, 7)), np.zeros(shape, bool), []
    bond_mask = np.array([symbol in BOND_SYMBOLS for symbol in symbols])
    for index, day in enumerate(days):
        close_at = datetime.fromisoformat(day+'T'+str(us_equity_market_close(date.fromisoformat(day)))).replace(
            tzinfo=ZoneInfo('America/New_York'))
        exposures[index], mapping_ready[index], provenance = group.resolve_exposures(
            symbols, close_at, publication_path=exposure_publication)
        detail = dated_duration['diagnostics'][index]
        if detail['day'] != day:
            raise ValueError('Duration reader returned misaligned close audit')
        audit.append(dict(day=day, mapping_reasons=[row['reason'] for row in provenance],
            mapping_sources={symbol:row for symbol,row in zip(symbols, provenance, strict=True)},
            duration_sources={symbol:detail['per_symbol'][symbol] for symbol in BOND_SYMBOLS}))
    values, ready = dated_duration['stress100bp_norm'], dated_duration['ready']
    if (values.shape != shape or ready.shape != shape or not np.isfinite(values[ready]).all()
            or np.any(values[ready] < 0) or np.any(np.isfinite(values[~ready]))
            or np.any(exposures[~mapping_ready] != 0)):
        raise ValueError('Qualified input alignment/readiness contract failed')
    WORK.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(WORK/'qualified-inputs.npz', exposures=exposures, mapping_ready=mapping_ready,
        duration_norm=values, duration_ready=ready, bond_mask=bond_mask)
    gzwrite(WORK/'input-audit.json.gz', audit)
    publications = dict(exposures=group_receipt, duration=dated_duration['publication'])
    published_files = {}
    for path, info in ((exposure_publication, group_receipt), (duration_publication, dated_duration['publication'])):
        for name in ('manifest.json', *info['files']):
            published_files[str((path/name).relative_to(ROOT))] = digest(path/name)
        if (path/'publication-receipt.json').exists():
            published_files[str((path/'publication-receipt.json').relative_to(ROOT))] = digest(path/'publication-receipt.json')
    pins = read(OUT/'active-input-pins.json')
    pins['published_inputs'] = publications
    pins['protected_paths'].extend([str(exposure_publication), str(duration_publication)])
    write(OUT/'active-input-pins.json', pins)
    paths = (WORK/'qualified-inputs.npz', WORK/'input-audit.json.gz', OUT/'active-input-pins.json')
    sources = [Path(__file__), ROOT/'scripts/macro_duration_inputs.py', ROOT/'scripts/macro_group_exposures.py']
    write(OUT/'input-receipt.json', dict(schema_version=1, completed_at=datetime.now(UTC).isoformat(),
        price_pin=verified['price_pin'], publications=publications, groups=core.GROUPS,
        symbols=symbols, observations=len(days), start=days[0], through=days[-1], bond_symbols=BOND_SYMBOLS,
        artifacts={**verified['verified_files'], **{str(p.relative_to(ROOT)):digest(p) for p in paths}},
        sources={str(p.relative_to(ROOT)):digest(p) for p in sources}, published_files=published_files,
        mapping_ready_rows={symbol:int(mapping_ready[:,j].sum()) for j,symbol in enumerate(symbols)},
        duration_ready_rows={symbol:int(ready[:,j].sum()) for j,symbol in enumerate(symbols) if symbol in BOND_SYMBOLS},
        reuse_reviews=[dict(inspected='macro-weather-20261202-v1', decision='Reuse exact audited price/admission inputs, '
            'old strategic targets, saved matched benchmark metrics, full covariance primitive and app replay; no refit of prior macro models.'),
            dict(inspected='risk-parity-volatility-v1 / macro-weather hierarchical provider',
                 decision='New full-covariance asset risk-budget projection and entropy allocation; prior hierarchical provider remains immutable.'),
            dict(inspected='Existing duration/holdings/commodity asset searches',
                 decision='No compatible governed historical provider; consume separately audited published SEC group and key-rate input versions.',
                 pinned_publications=publications)],
        limitations=[*verified['limitations'], 'New taxonomy and full asset ERC are a joint construction change.',
            'Current supported ETF cohort and already inspected historical returns are reused.',
            'Static mandates are economic budget conventions, not historically observed factor exposures.',
            'USD key-rate sensitivity norm is neither effective duration nor a signed parallel-loss forecast.',
            'Unqualified foreign monetary units remain missing; matched availability control isolates exclusion/cash effects.'],
        new_targets_generated=False, portfolio_performance_calculated=False))
    verify_inputs()
    print('Qualified published inputs aligned and pinned; no new targets, fits or portfolio performance.', flush=True)


def freeze():
    if (OUT/'protocol.json').exists():
        raise FileExistsError('Preserve the existing frozen protocol')
    receipt = verify_inputs()
    import macro_budget_duration_core_v2 as core
    import macro_duration_inputs as duration
    contract = getattr(core, 'CONTRACT', None)
    if not contract or contract.get('status') != 'reviewed':
        raise ValueError('Core contract must finish root review before freezing')
    document = ROOT/'docs/macro-budget-duration-research-20261202.md'
    write(OUT/'protocol.json', dict(schema_version=1, study=STUDY,
        frozen_at=datetime.now(UTC).isoformat(), hypothesis_document=str(document.relative_to(ROOT)),
        hypothesis_document_sha256=digest(document), input_receipt_sha256=digest(OUT/'input-receipt.json'),
        active_input_pins_sha256=digest(OUT/'active-input-pins.json'),
        price_pin=receipt['price_pin'], published_inputs=receipt['publications'],
        initial_cash_usd=1_000_000, start=START, end='2026-11-30',
        calibration=[START, '2022-12-31'], evaluation=['2023-01-03', '2026-11-30'],
        models=MODELS, arms=MODELS, headline=HEADLINE, timings=TIMINGS, scenarios=SCENARIOS,
        calibration_scenarios=TRAIN_SCENARIOS,
        cells={model+'__'+timing:dict(model=model, timing=timing) for model in MODELS for timing in TIMINGS},
        construction=contract, cadence=CADENCE_CONTRACT, caps=CAPS,
        components=dict(
            mapping=dict(asset_id='sec-economic-budget-exposures-v1', publication=receipt['publications']['exposures'],
                provider='scripts/macro_group_exposures.py', provider_sha256=digest(ROOT/'scripts/macro_group_exposures.py'),
                monitoring='Readiness, source/publication age, identity, units, classified/unknown coverage and latest-unready gaps.'),
            duration=dict(duration.CONTRACT, publication=receipt['publications']['duration'],
                provider='scripts/macro_duration_inputs.py', provider_sha256=digest(ROOT/'scripts/macro_duration_inputs.py')),
            portfolio=dict(asset_id=core.VERSION, provider='scripts/macro_budget_duration_core.py',
                provider_sha256=digest(ROOT/'scripts/macro_budget_duration_core.py'),
                monitoring='Projection and actual group-RC errors, cap/missing cash, latest theoretical versus adopted target '
                           'and actual held sensitivity norm, including unmapped and missing-duration held exposure.')),
        selection=dict(comparator='Same-model monthly', primary_sharpe_increment=.05,
            cagr_sacrifice=.005, max_drawdown_increase=.02, strict_stress_cases=['10-0', '5-1'],
            rule='Highest guarded calibration Sharpe, lower turnover, stable identifier; else monthly.',
            duration_threshold_selection=False),
        availability=dict(maximum_report_age_days=180, maximum_publication_age_days=120,
            rule='Latest eligible report and latest eligible revision; newest unready blocks older fallback; '
                 'public date strictly precedes completed target close; no extra session lag.'),
        reuse_reviews=receipt['reuse_reviews'], limitations=receipt['limitations'],
        sample_claim='Repeated previously inspected historical development sample; not fresh discovery.',
        runtime_mutation=False, promotion_eligible=False))
    print('Protocol frozen', digest(OUT/'protocol.json'), '24 cells/144 evaluation scenarios', flush=True)


def verify_protocol():
    protocol = read(OUT/'protocol.json')
    if (digest(ROOT/protocol['hypothesis_document']) != protocol['hypothesis_document_sha256']
            or digest(OUT/'input-receipt.json') != protocol['input_receipt_sha256']
            or digest(OUT/'active-input-pins.json') != protocol['active_input_pins_sha256']):
        raise ValueError('Frozen hypothesis or input receipt changed')
    receipt = read(OUT/'input-receipt.json')
    for group in ('artifacts', 'sources', 'published_files'):
        for path, expected in receipt[group].items():
            if digest(ROOT/path) != expected:
                raise ValueError('Prepared/published input or source changed: '+path)
    return protocol


def verify_amendment():
    import research_macro_budget_duration as original
    original.verify()
    amendment = read(AMENDMENT)
    if (amendment['protocol_sha256'] != digest(OUT/'protocol.json')
            or amendment['original_implementation_seal_sha256'] != digest(OUT/'implementation-seal.json')):
        raise ValueError('Original protocol/source lineage changed after numerical amendment')
    for path, expected in amendment['replacement_sources'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Versioned replacement source changed: '+path)
    for path, expected in amendment['failure_evidence'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Original numerical failure evidence changed: '+path)
    return amendment


def amend():
    if AMENDMENT.exists():
        raise FileExistsError('Preserve the original implementation amendment')
    import research_macro_budget_duration as original
    import macro_budget_duration_core as core_v1
    import macro_budget_duration_core_v2 as core_v2
    original.verify()
    old_math = {k:v for k,v in core_v1.CONTRACT.items() if k != 'version'}
    new_math = {k:v for k,v in core_v2.CONTRACT.items() if k not in ('version', 'numerical_amendment')}
    if old_math != new_math or (OUT/'target-receipt.json').exists() or (OUT/'calibration.json').exists():
        raise ValueError('Only a mathematically identical pre-outcome implementation amendment is permitted')
    evidence = [OUT/'target-attempt1-failure.json', OUT/'target-attempt1-diagnosis.json']
    replacements = [Path(__file__), ROOT/'scripts/macro_budget_duration_core_v2.py']
    write(AMENDMENT, dict(schema_version=1, authorized_at=datetime.now(UTC).isoformat(),
        kind='implementation-only numerical correction before portfolio outcomes',
        authorization='Root reviewed and authorized the v2 mechanism and support-restricted convex entropy solution.',
        protocol_sha256=digest(OUT/'protocol.json'),
        original_implementation_seal_sha256=digest(OUT/'implementation-seal.json'),
        failure_evidence={str(p.relative_to(ROOT)):digest(p) for p in evidence},
        replacement_sources={str(p.relative_to(ROOT)):digest(p) for p in replacements},
        replaced_provider=dict(original='scripts/macro_budget_duration_core.py', original_version=core_v1.VERSION,
            replacement='scripts/macro_budget_duration_core_v2.py', replacement_version=core_v2.VERSION),
        mathematical_contract_unchanged=True, strategy_parameters_unchanged=True,
        qualified_inputs_unchanged=True, portfolio_outcomes_observed=False,
        reason='The2020-05-11 projected convex-hull point forces the pure-energy profile to zero. '
               'SLSQP initialized on an unrestricted LP vertex incorrectly reports incompatible inequalities.',
        remedy='Maximize each profile mass under the fixed projected vector; average supporting LP witnesses for '
               'a relative-interior start; remove only numerically forced-zero profiles; rank-reduce supported '
               'equalities; certify the same full-asset entropy optimum using primal residual and primal-dual/KKT checks.',
        preservation='Original protocol, qualified inputs, failed seal, v1 sources and failed geometry remain unchanged.'))
    verify_amendment()
    print('Immutable v2 implementation amendment saved; mathematical choices unchanged.', flush=True)


def seal():
    if IMPLEMENTATION_SEAL.exists():
        raise FileExistsError('Preserve existing implementation seal')
    verify_protocol()
    verify_amendment()
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    import scipy
    source_names = ('research_macro_budget_duration_v2.py', 'macro_budget_duration_core_v2.py',
        'macro_duration_inputs.py', 'macro_group_exposures.py', 'research_macro_weather.py',
        'macro_weather_portfolio.py', 'run_range_breakout.py', 'research_cash_relative_retest.py')
    write(IMPLEMENTATION_SEAL, dict(sealed_at=datetime.now(UTC).isoformat(),
        protocol_sha256=digest(OUT/'protocol.json'),
        amendment_sha256=digest(AMENDMENT),
        original_implementation_seal_sha256=digest(OUT/'implementation-seal.json'),
        sources={str((ROOT/'scripts'/name).relative_to(ROOT)):digest(ROOT/'scripts'/name) for name in source_names},
        numerical_environment=dict(python=sys.version, numpy=np.__version__, scipy=scipy.__version__),
        runtime_sources=calculation_code_hashes()))
    print('Source seal saved; no new target or portfolio outcome calculated.', flush=True)


def verify():
    protocol = verify_protocol()
    verify_amendment()
    seal = read(IMPLEMENTATION_SEAL)
    if (seal['amendment_sha256'] != digest(AMENDMENT)
            or seal['original_implementation_seal_sha256'] != digest(OUT/'implementation-seal.json')):
        raise ValueError('Versioned implementation amendment lineage changed')
    if seal['protocol_sha256'] != digest(OUT/'protocol.json'):
        raise ValueError('Protocol changed after implementation seal')
    for path, expected in seal['sources'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Sealed source changed: '+path)
    from systematic_trading.research.tracked_runtime import calculation_code_hashes
    import scipy
    if seal['numerical_environment'] != dict(python=sys.version, numpy=np.__version__, scipy=scipy.__version__):
        raise ValueError('Sealed numerical environment changed')
    if calculation_code_hashes() != seal['runtime_sources']:
        raise ValueError('Runtime calculation source changed')
    return protocol


def verify_targets():
    verify()
    receipt = read(OUT/'target-receipt.json')
    if receipt['implementation_seal_sha256'] != digest(IMPLEMENTATION_SEAL):
        raise ValueError('Target source seal differs')
    for path, expected in receipt['artifacts'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Sealed target/audit changed: '+path)
    return receipt


def prepare_target_arrays(a, inputs, input_audit, old_tape):
    """One causal tape per model; timing does not enter portfolio construction."""
    import macro_budget_duration_core_v2 as core
    days, symbols = a['days'].tolist(), a['symbols'].tolist()
    shape = a['close'].shape
    if (old_tape.shape != shape or inputs['exposures'].shape != (*shape, 7)
            or any(inputs[key].shape != shape for key in ('mapping_ready', 'duration_norm', 'duration_ready'))
            or inputs['bond_mask'].shape != (len(symbols),) or len(input_audit) != len(days)):
        raise ValueError('Qualified inputs must align exactly with full price dates/symbols')
    weights = {model:np.zeros(shape) for model in MODELS}
    weights['old_strategic'][:] = old_tape
    audit = []
    for index, day in enumerate(days):
        signal = days[index+1] if index+1 < len(days) else str(next_us_trading_day(date.fromisoformat(day)))
        common = input_audit[index]
        if common['day'] != day:
            raise ValueError('Input-audit close date mismatch')
        matrix = inputs['exposures'][index]
        models = {}
        record = dict(common, index=index, known_through=day, signal_session=signal,
            exposure_matrix=matrix, mapping_ready=inputs['mapping_ready'][index],
            duration_norm=inputs['duration_norm'][index], duration_ready=inputs['duration_ready'][index],
            admitted=a['admitted_at_close'][index], bond_mask=inputs['bond_mask'], models=models)
        if signal < START:
            audit.append(record)
            continue
        eligible = np.flatnonzero(a['admitted_at_close'][index] & inputs['mapping_ready'][index]
                                 & np.array([symbol != 'BIL' for symbol in symbols]))
        if index < 63:
            raise ValueError('Insufficient causal covariance history')
        prices = a['close'][index-63:index+1, eligible]
        if not np.isfinite(prices).all() or np.any(prices <= 0):
            raise ValueError('Missing admitted covariance history; no imputation')
        returns = prices[1:]/prices[:-1]-1
        local, diagnostics = core.allocate(returns, matrix[eligible])
        weights['seven_sleeves'][index, eligible] = local
        cov = diagnostics.pop('covariance')
        base = weights['seven_sleeves'][index]
        models['seven_sleeves'] = dict(diagnostics, symbols=[symbols[j] for j in eligible], target=base)
        old = core.original_strategic_target(old_tape[index])
        old_members = np.flatnonzero((a['admitted_at_close'][index] | (old > 0))
            & np.array([symbol != 'BIL' for symbol in symbols]))
        old_prices = a['close'][index-63:index+1, old_members]
        if not np.isfinite(old_prices).all() or np.any(old_prices <= 0):
            raise ValueError('Missing old-control covariance history; no imputation')
        old_cov = core.covariance(old_prices[1:]/old_prices[:-1]-1) if len(old_members) else np.zeros((0, 0))
        old_rc = core.risk_contributions(old[old_members], old_cov) if len(old_members) else np.array([])
        old_group_rc = matrix[old_members].T@old_rc
        unmapped = ~inputs['mapping_ready'][index, old_members]
        unmapped_rc = float(old_rc[unmapped].sum())
        models['old_strategic'] = dict(target=old, cash=float(1-old.sum()), gross=float(old.sum()),
            achieved_group_risk=old_group_rc, group_risk_error=None,
            unmapped_asset_risk=unmapped_rc, unmapped_capital=float(old[old_members][unmapped].sum()),
            group_risk_and_unmapped_total=float(old_group_rc.sum()+unmapped_rc),
            reason='Exact earlier hierarchical control; missing new mappings remain unassigned risk, never cash.')
        for model, cap in CAPS.items():
            adjusted, duration = core.duration_overlay(base, inputs['bond_mask'], inputs['duration_norm'][index],
                                                       inputs['duration_ready'][index], cap=cap)
            weights[model][index] = adjusted
            actual_rc = core.risk_contributions(adjusted[eligible], cov) if len(eligible) else np.array([])
            achieved = matrix[eligible].T@actual_rc
            duration.pop('availability_only_weights')
            models[model] = dict(target=adjusted, cash=float(1-adjusted.sum()), gross=float(adjusted.sum()),
                achieved_group_risk=achieved,
                group_risk_error=achieved-diagnostics['projection']['desired_group_risk'], duration=duration)
        audit.append(record)
    return weights, audit


def targets():
    if (OUT/'target-receipt.json').exists():
        verify_targets()
        return
    verify()
    started = time.perf_counter()
    a = dict(np.load(parent.WORK/'inputs.npz', allow_pickle=False))
    inputs = dict(np.load(WORK/'qualified-inputs.npz', allow_pickle=False))
    old = np.load(parent.WORK/'targets.npz', allow_pickle=False)['strategic']
    tapes, audit = prepare_target_arrays(a, inputs, gzread(WORK/'input-audit.json.gz'), old)
    for model, values in tapes.items():
        if (values.shape != a['close'].shape or not np.isfinite(values).all() or np.any(values < 0)
                or np.max(values) > .45+1e-12 or np.any(values.sum(axis=1) > .98+1e-12)
                or np.any(values[~a['admitted_at_close']] > 1e-12)
                or np.any(values[:,a['symbols'].tolist().index('BIL')] > 0)):
            raise ValueError('Full-pool target/admission/cap contract failed: '+model)
    if not np.array_equal(tapes['old_strategic'], old):
        raise ValueError('Old strategic target was changed')
    np.savez_compressed(WORK/'targets.npz', **tapes)
    gzwrite(WORK/'target-audit.json.gz', audit)
    verify()
    write(OUT/'target-receipt.json', dict(completed_at=datetime.now(UTC).isoformat(),
        implementation_seal_sha256=digest(IMPLEMENTATION_SEAL),
        artifacts={str(path.relative_to(ROOT)):digest(path) for path in (WORK/'targets.npz', WORK/'target-audit.json.gz')},
        decisions=len(a['days']), symbols=len(a['symbols']), models=MODELS,
        exact_old_strategic_target=True, elapsed_seconds=time.perf_counter()-started,
        portfolio_performance_calculated=False))
    print('Six causal target tapes sealed; no portfolio performance calculated.', flush=True)


def initialize(until=None):
    global _WORKER
    from run_range_breakout import Replay
    a = dict(np.load(parent.WORK/'inputs.npz', allow_pickle=False))
    tapes = dict(np.load(WORK/'targets.npz', allow_pickle=False))
    if until:
        n = int(np.searchsorted(a['days'], until, side='right'))
        a = {k:v[:n] if k != 'symbols' and len(v) == len(a['days']) else v for k,v in a.items()}
        tapes = {k:v[:n] for k,v in tapes.items()}
    replay = Replay(a, read(parent.WORK/'recipe.json'), START)
    _WORKER = a, tapes, replay


def replay_case(name, cost, delay):
    a, tapes, replay = _WORKER
    model, timing = name.split('__')
    weights = np.column_stack([tapes[model], np.zeros(len(a['days']))])
    indices, events = adoption_indices(weights, a['days'].tolist(), START, timing)
    compact, economic, count = replay.run(weights, indices, cost, delay, detailed=True)
    result = parent.result_audit(compact, economic, weights, indices, events, replay, delay)
    result.update(arm=model, model=model, timing=timing, cost=cost, delay=delay, initial_cash=1_000_000)
    return result, count


def baseline():
    verify_targets()
    initialize()
    result, _ = replay_case('old_strategic__monthly', 5, 0)
    previous = read(parent.OUT/'grid-results.json')['strategic__monthly']['5-0']
    if digest(ROOT/previous['path']) != previous['sha256']:
        raise ValueError('Old baseline source result changed')
    oracle = gzread(ROOT/previous['path'])
    from validate_sota_budget import equal_account
    comparison = equal_account(result, oracle['economic'])
    write(OUT/'baseline-validation.json', dict(status='passed', completed_at=datetime.now(UTC).isoformat(),
        comparison=comparison, parent_result=previous,
        implementation_seal_sha256=digest(IMPLEMENTATION_SEAL)))
    print('Exact saved old-strategic monthly baseline passed.', flush=True)


def job(task):
    name, cost, delay, stage = task
    result, count = replay_case(name, cost, delay)
    file = WORK/('calibration' if stage == 'calibration' else 'grid')/f'{name}__c{cost}d{delay}.json.gz'
    gzwrite(file, dict(paths=result['paths']) if stage == 'calibration' else result)
    end = result['paths'][-1]['date']
    windows = dict(calibration=(START, '2022-12-31'),
                   **{str(year):(f'{year}-01-01', f'{year}-12-31') for year in range(2020, 2023)})
    if stage == 'evaluation':
        windows.update(evaluation=('2023-01-03', end), early=('2023-01-03','2024-12-31'), later=('2025-01-01',end),
                       **{str(y):(f'{y}-01-01', min(end, f'{y}-12-31')) for y in range(2023,2027)})
    return name, f'{cost}-{delay}', dict(path=str(file.relative_to(ROOT)), sha256=digest(file), fills=count,
        adoptions=len(result['adoptions']), pending=len(result['pending']),
        windows={key:stats(result,*bounds) for key,bounds in windows.items()})


def select_timing(surface, model):
    control = surface[model+'__monthly']
    passing = []
    for timing in TIMINGS:
        if timing == 'monthly':
            continue
        name = model+'__'+timing
        rows = surface[name]
        if not parent.guarded(rows['5-0']['windows']['calibration'], control['5-0']['windows']['calibration'], .05):
            continue
        if all(parent.guarded(rows[key]['windows']['calibration'], control[key]['windows']['calibration'], 0)
               and rows[key]['windows']['calibration']['sharpe'] > control[key]['windows']['calibration']['sharpe']
               for key in ('10-0', '5-1')):
            passing.append(name)
    ordered = sorted(passing, key=lambda name:(-surface[name]['5-0']['windows']['calibration']['sharpe'],
        surface[name]['5-0']['windows']['calibration']['annual_turnover'], name))
    return dict(selected=ordered[0] if ordered else model+'__monthly', eligible=ordered, fallback=not bool(ordered))


def run_grid(stage, workers):
    protocol = verify()
    verify_targets()
    proof = read(OUT/'baseline-validation.json')
    if proof['status'] != 'passed' or proof['implementation_seal_sha256'] != digest(IMPLEMENTATION_SEAL):
        raise ValueError('Exact old-strategic baseline must pass before comparisons')
    destination = OUT/('calibration.json' if stage == 'calibration' else 'grid-results.json')
    surface = read(destination) if destination.exists() else {}
    if stage == 'calibration' and (OUT/'selection.json').exists():
        raise FileExistsError('Training selection is already sealed')
    if stage == 'evaluation':
        selection = read(OUT/'selection.json')
        if (selection['calibration_sha256'] != digest(OUT/'calibration.json')
                or selection['protocol_sha256'] != digest(OUT/'protocol.json')):
            raise ValueError('Training selection lineage changed')
    scenarios = TRAIN_SCENARIOS if stage == 'calibration' else SCENARIOS
    tasks = []
    for name in protocol['cells']:
        for cost, delay in scenarios:
            existing = surface.get(name, {}).get(f'{cost}-{delay}')
            if existing:
                if digest(ROOT/existing['path']) != existing['sha256']:
                    raise ValueError('Saved scenario changed')
            else:
                tasks.append((name, cost, delay, stage))
    with ProcessPoolExecutor(max_workers=workers, initializer=initialize,
            initargs=('2022-12-31' if stage == 'calibration' else None,)) as pool:
        for index,(name, scenario, row) in enumerate(pool.map(job, tasks), 1):
            surface.setdefault(name, {})[scenario] = row
            write(destination, surface)
            print(stage, index, '/', len(tasks), name, scenario, flush=True)
    verify()
    if stage == 'calibration':
        write(OUT/'selection.json', dict(selected_at=datetime.now(UTC).isoformat(),
            calibration_sha256=digest(destination), protocol_sha256=digest(OUT/'protocol.json'),
            arms={model:select_timing(surface, model) for model in MODELS},
            headline=list(HEADLINE), duration_threshold_selection=False))
        print('Training timing selections sealed; duration cap remains ex-ante2%.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('prepare', 'inputs', 'verify-inputs', 'freeze', 'amend', 'seal', 'verify',
                                        'targets', 'baseline', 'calibration', 'evaluation'))
    parser.add_argument('--workers', type=int, choices=range(1, 5), default=4)
    parser.add_argument('--exposure-publication', type=Path)
    parser.add_argument('--duration-publication', type=Path)
    args = parser.parse_args()
    if args.stage in ('calibration', 'evaluation'):
        run_grid(args.stage, args.workers)
    elif args.stage == 'inputs':
        prepare_inputs(args.exposure_publication, args.duration_publication)
    else:
        {'prepare':prepare, 'verify-inputs':verify_inputs, 'freeze':freeze, 'amend':amend, 'seal':seal,
         'verify':verify, 'targets':targets, 'baseline':baseline}[args.stage]()
