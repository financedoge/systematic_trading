"""App-owned monitored strategy calculations and immutable native LEAN evidence.

No broker, proposal persistence, agent scheduler, or production promotion path.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import inspect
import json
import math
from pathlib import Path
from statistics import stdev
from time import perf_counter

from systematic_trading.backtest.accounting import quantize_money
from systematic_trading.backtest.comparison import build_signal_diagnostics
from systematic_trading.backtest.reporting import build_backtest_report_data
from systematic_trading.lean.contracts import sha256, verify_bundle
from systematic_trading.lean.registry import register_run
from systematic_trading.lean.runner import run_bundle, run_python_bundle
from systematic_trading.lean.strategy import targets_for_day
from systematic_trading.live.trading_calendar import is_us_trading_day
from systematic_trading.market_data.analytics_store import digest, encode
from systematic_trading.research import instruments_for_definition
from systematic_trading.research.strategy_catalog import (
    registered_strategy_definition, risk_parity_definition, rolling_xgboost_1y_definition,
    etf_activity_lag20_definition,
)
from systematic_trading.research.rolling_tracking import definition_training_spec, prepare_model_schedule
from systematic_trading.research.tracked_inputs import load_tracked_inputs
from systematic_trading.research.compute import (
    CalculationProgress, available_resources, parallel_results, frozen_input, prepare_in_process,
)

SOURCE = "tracked-strategies/calculations"


def next_session(day):
    day = date.fromisoformat(str(day)) + timedelta(days=1)
    while not is_us_trading_day(day):
        day += timedelta(days=1)
    return day


def retain_archived_reports(documents, observations, previous, keys, dependency_only):
    """Internal benchmark replay must not resume an archived public report."""
    dependency_only = set(dependency_only)
    documents = [d for d in documents if d['point_key'].split('/', 1)[-1] not in dependency_only]
    observations = [r for r in observations if r.get('entity') not in dependency_only]
    archive_keys = []
    for key, (detail, report) in previous.items():
        if key in keys:
            continue
        detail = dict(detail, lifecycle='archived')
        report = dict(report, monitoring=dict(report.get('monitoring', {}), lifecycle='archived'))
        documents.extend([dict(point_key='detail/'+key, media_type='application/json', payload=encode(detail)),
                          dict(point_key='report/'+key, media_type='application/json', payload=encode(report))])
        archive_keys.append(key)
    return documents, observations, archive_keys


CALCULATION_PACKAGES = ("research", "lean", "signals", "portfolio", "backtest")
CALCULATION_EXTRA_SOURCES = (
    "recorders/economics.py", "runtime_io.py", "presentation/templates.py", "live/trading_calendar.py",
    "presentation/assets/backtest/reporting_html_template.html",
    "research/fr25_lifecycle_conditional_parameters.json",
    "research/fr25_lifecycle_inputs.json",
    "research/broadtrend_models_v1.json",
    "research/strategy_dependencies.json",
    "research/strategy_assets.json",
)


def calculation_code_hashes():
    """Hash every calculation-relevant source file.

    The file set is derived from package contents instead of a hand-maintained
    name list, so a new calculation module cannot be left out of the revision
    identity and silently fail to invalidate a published calculation.
    """
    root = Path(__file__).resolve().parents[1]
    paths: list[Path] = []
    for folder in CALCULATION_PACKAGES:
        found = [p for p in (root / folder).rglob("*.py") if "__pycache__" not in p.parts]
        if not any(p.is_file() for p in found):
            raise ValueError(f"Calculation package is empty or missing: {folder}")
        paths.extend(found)
    paths.extend(root / name for name in CALCULATION_EXTRA_SOURCES)
    missing = sorted(str(p.relative_to(root)) for p in paths if not p.is_file())
    if missing:
        raise ValueError("Calculation source is missing: " + ", ".join(missing))
    return {str(p.relative_to(root)): sha256(p) for p in sorted(paths)}


_LOADED_CODE_HASHES = calculation_code_hashes()


def calculation_revision(config, inputs, definitions):
    if calculation_code_hashes() != _LOADED_CODE_HASHES:
        raise ValueError("Calculation source changed; restart the application before calculating the new version")
    return digest(encode(dict(runtime_contract=2, config=config, provenance=inputs["provenance"],
        definitions=[d.to_dict() for d in definitions], code=_LOADED_CODE_HASHES)))


def verified_run(bundle, output, image, engine="lean", *, cpus="2", memory=None):
    if engine not in ("lean", "python"):
        raise ValueError("Unsupported tracked calculation engine")
    from systematic_trading.runtime_io import exclusive_lock
    with exclusive_lock(output.with_name(output.name + ".lock")):
        return _verified_attempt(bundle, output, image, engine, cpus=cpus, memory=memory)


def _verified_attempt(bundle, output, image, engine, *, cpus, memory):
    from systematic_trading.research.run_recovery import select_attempt, record_failure
    verify_bundle(bundle)
    output, state_path, state = select_attempt(output, bundle, engine)
    if not (output / "run.json").exists():
        try:
            if engine == "lean":
                run_bundle(bundle=bundle, output=output, image=image, cpus=cpus, memory=memory)
            else:
                run_python_bundle(bundle=bundle, output=output)
        except Exception as exc:
            record_failure(state_path, state, output, exc)
            raise
    verified = verify_bundle(bundle)
    receipt = json.loads((output / "run.json").read_text(encoding="utf8"))
    if receipt["status"] != "succeeded" or receipt["manifest_sha256"] != sha256(bundle / "manifest.json"):
        raise ValueError("Tracked native run is incomplete or changed; keep last publication")
    for name, expected in receipt["artifacts"].items():
        path = (output / name).resolve()
        if not path.is_relative_to(output.resolve()) or sha256(path) != expected:
            raise ValueError("Tracked run artifact changed: " + name)
    inventory = {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file() and p.name != "run.json"}
    if inventory != set(receipt["artifacts"]):
        raise ValueError("Tracked run artifact inventory changed")
    if engine == "lean":
        parity = json.loads((output / "parity.json").read_text(encoding="utf8"))
        if not parity["passed"] or parity["differences"]:
            raise ValueError("Tracked LEAN parity failed")
    elif receipt.get("engine") != "python":
        raise ValueError("Python calculation receipt has a different engine")
    from systematic_trading.runtime_io import atomic_json
    if not state.get("complete_receipt_sha256"):
        atomic_json(state_path, dict(state, attempt=str(output.resolve()), complete_receipt_sha256=sha256(output / "run.json")))
    return json.loads((output / "economic.json").read_text(encoding="utf8")), verified, dict(receipt, artifact_path=str(output.resolve()))


def report_result(economic, quotes, initial, anchor):
    """Use actual simulated fills, never requested orders, for daily held weights."""
    fills = {}
    for fill in economic["fills"]:
        fills.setdefault(fill["date"], []).append(dict(symbol=fill["symbol"],
            side="buy" if fill["quantity"] > 0 else "sell", quantity=abs(fill["quantity"])))
    proposals = [dict(as_of=d, intended_trade_date=d, known_through=row["known_through"],
                      targets=row["targets"], orders=fills.get(d, [])) for d, row in economic["decisions"].items()]
    nav = [dict(trade_date=anchor, nav_cnh=initial, cash_cnh=initial, gross_exposure_cnh="0")]
    nav += [dict(trade_date=r["date"], nav_cnh=r["nav"], cash_cnh=r["cash"],
                 gross_exposure_cnh=str(Decimal(r["nav"]) - Decimal(r["cash"]))) for r in economic["nav"]]
    end = economic["nav"][-1]["date"]
    positions = [dict(symbol=s, quantity=n, market_price=quotes[s][end]["close"])
                 for s, n in economic["final_positions"].items() if n]
    return dict(nav_series=nav, proposals=proposals, final_snapshot=dict(nav_cnh=nav[-1]["nav_cnh"], positions=positions))


def buy_hold_benchmark(rows, fx, sessions, initial, anchor, cost_bps):
    by_day = {r["trade_date"]: r for r in rows}
    if any(day not in by_day for day in [anchor, *sessions]):
        raise ValueError("URTH benchmark is missing audited sessions")
    if any(not Decimal(by_day[d][k]).is_finite() or Decimal(by_day[d][k]) <= 0
           for d in [anchor, *sessions] for k in ("open", "close")):
        raise ValueError("URTH benchmark has unsupported adjusted prices")
    opening = quantize_money(Decimal(by_day[sessions[0]]["open"]) * Decimal(fx[anchor]))
    cash, cost = Decimal(initial), Decimal(cost_bps) / 10000
    quantity = int(cash / (opening * (1 + cost)))
    cash -= quantity * opening + quantize_money(quantity * opening * cost)
    return [dict(trade_date=anchor, nav_cnh=float(initial))] + [dict(trade_date=d,
        nav_cnh=float(cash + quantity * quantize_money(Decimal(by_day[d]["close"]) * Decimal(fx[d])))) for d in sessions]


def latest_allocation(definition, inputs, economic, quotes, models=None, usd_models=None, economic_models=None):
    known = inputs["provenance"]["price_through"]
    hypothetical_day = next_session(known)
    latest = targets_for_day(inputs["latest_bars"], hypothetical_day, definition=definition, base_tree_models=models,
        usd_models=usd_models, economic_models=economic_models, raw_rows=inputs.get('raw_bars'))
    last_day = max(economic["decisions"])
    scheduled = {t["symbol"]: float(t["target_weight"]) for t in economic["decisions"][last_day]["targets"]}
    target = {t.symbol: float(t.target_weight) for t in latest}
    end = economic["nav"][-1]
    nav = Decimal(end["nav"])
    instruments = instruments_for_definition(definition)
    holdings, countries, currencies = [], {}, {}
    for s in sorted(instruments):
        quantity = economic["final_positions"].get(s, 0)
        value = quantity * Decimal(quotes[s][end["date"]]["close"])
        holdings.append(dict(symbol=s, quantity=quantity, value_cnh=float(value), weight=float(value / nav),
            target_weight=target.get(s, 0), scheduled_weight=scheduled.get(s, 0)))
        country = str(instruments[s].country)
        countries[country] = countries.get(country, 0) + float(value)
        currencies["CNH"] = currencies.get("CNH", 0) + float(value)
    holdings.append(dict(symbol="Cash", quantity=None, value_cnh=float(end["cash"]), weight=float(Decimal(end["cash"])/nav),
        target_weight=1-sum(target.values()), scheduled_weight=1-sum(scheduled.values())))
    rebalance = hypothetical_day
    while rebalance.month == date.fromisoformat(known).month:
        rebalance = next_session(rebalance)
    return dict(holdings=holdings, targets=[t.model_dump(mode="json") for t in latest],
        valuation_date=end["date"], target_known_through=known, target_session=str(hypothetical_day),
        last_rebalance=last_day, next_rebalance=str(rebalance), nav_cnh=float(nav),
        cash_cnh=float(end["cash"]), gross_exposure_cnh=float(nav-Decimal(end["cash"])),
        country_exposure_cnh=countries, currency_exposure_cnh=currencies,
        notes="Held weights follow filled monthly rebalances and daily marks. Latest signal targets are indicative until the next scheduled rebalance; no order is placed.")


class CalculationDeferred(RuntimeError):
    """The calculation could not start because another artifact job holds the lock.

    This is a transient waiting state, not a calculation failure: the last
    complete publication is retained and the next refresh retries.
    """


def refresh_tracked_strategies(settings, store, analytics):
    from systematic_trading.runtime_io import LockUnavailable, exclusive_lock
    # A second caller must not overwrite the active calculator's receipt while
    # waiting for the shared backup/retention lock. This lock owns telemetry only.
    entered = False
    try:
        with exclusive_lock(settings.data_dir / 'run/strategy-compute.lock'):
            entered = True
            return _refresh_with_progress(settings, store, analytics)
    except LockUnavailable as exc:
        if entered:
            raise
        raise CalculationDeferred('Another strategy calculation is running; its progress is retained.') from exc


def _refresh_with_progress(settings, store, analytics):
    from systematic_trading.runtime_io import LockUnavailable, exclusive_lock
    progress = CalculationProgress(settings.data_dir / 'run/strategy-compute.json')
    entered = False
    try:
        with exclusive_lock(settings.data_dir / "run/research-retention.lock"):
            entered = True
            return _refresh_tracked_strategies(settings, store, analytics, progress=progress)
    except LockUnavailable as exc:
        if entered:
            # A native-run output lock is already owned by another process: that
            # is a real stuck or concurrent calculation, so report it as failure.
            progress.fail(exc)
            raise
        # Backup/retention currently owns the artifact lock. Wait for the next
        # refresh instead of raising an operator-visible calculation error.
        deferred = CalculationDeferred(
            "Tracked calculation is waiting for the backup/retention artifact lock; "
            "the last complete results are retained and the next refresh retries")
        progress.fail(deferred, waiting=True)
        raise deferred from exc
    except Exception as exc:
        progress.fail(exc)
        raise


def _optional_shared_reader(analytics):
    catalog_pub = analytics.latest("governance/catalog") if analytics is not None else None
    if not catalog_pub or "provenance" not in catalog_pub:
        return None
    try:
        root = Path(json.loads(catalog_pub["provenance"])["root"])
    except (TypeError, ValueError, KeyError):
        return None
    if not (root / "manifest.json").is_file():
        return None
    from systematic_trading.research.governed_inputs import GovernedInputs
    return GovernedInputs(root, catalog_pub["version"])


def _call_with_reader(fn, settings, analytics, config, *, reader=None):
    if reader is not None and "reader" in inspect.signature(fn).parameters:
        return fn(settings, analytics, config, reader=reader)
    return fn(settings, analytics, config)


def _refresh_tracked_strategies(settings, store, analytics, *, progress=None):
    progress = progress or CalculationProgress(settings.data_dir / 'run/strategy-compute.json')
    compute = progress.data
    from systematic_trading.research.strategy_lifecycle import effective_config
    from systematic_trading.research.usd_monitored import USD_KEYS
    config = effective_config(settings,store)
    if config.get("schema_version") != 2:
        progress.finish('disabled', message='Tracked calculation requires monitoring schema version 2.')
        return False
    p = config["calculation"]
    from systematic_trading.research.usd_monitored import feature_reuse_enabled
    feature_reuse_enabled(p)  # Validate the rollback switch before preparing any inputs/jobs.
    keys = list(dict.fromkeys(config["monitored_strategy_ids"]))
    from systematic_trading.research.strategy_dependencies import calculation_plan
    from systematic_trading.portfolio.strategy_allocation import sota_definition
    selected_sota = sota_definition(store)
    dependency_plan = calculation_plan(keys, selected_sota.key)
    from systematic_trading.research.strategy_assets import live_plan as asset_demand, load_registry as asset_registry
    asset_plan = asset_demand(settings, store)
    definitions = [registered_strategy_definition(k) for k in [*keys, *dependency_plan['dependency_only']]]
    from systematic_trading.research import broadtrend
    broadtrend_definitions = [d for d in definitions if d.key == broadtrend.KEY]
    definitions = [d for d in definitions if d.key != broadtrend.KEY]
    from systematic_trading.research import core_mf_strategy
    core_mf_definitions = [d for d in definitions if d.key == core_mf_strategy.KEY]
    definitions = [d for d in definitions if d.key != core_mf_strategy.KEY]
    from systematic_trading.research.fr25_lifecycle_conditional import KEY as FR25_CONDITIONAL_KEY
    conditional_definitions = [d for d in definitions if d.key == FR25_CONDITIONAL_KEY]
    definitions = [d for d in definitions if d.key != FR25_CONDITIONAL_KEY]
    if any(d.universe_key not in ("multi_asset", "multi_asset_14") or d.scheduler != "static_monthly" for d in definitions):
        raise ValueError("Tracked definitions must implement the monthly multi-asset contract")
    requested_definitions = [*definitions, *conditional_definitions, *broadtrend_definitions, *core_mf_definitions]
    # The 14-candidate family shares one universe, one model recipe and one set of pinned inputs.
    # A new 14-ETF recipe must join this set, or it is prepared against the 12-ETF pool and fails.
    m1_family = {'research_m1_14_v1', 'research_fr25_14_v1', 'research_fr25_alpha_tilt_5_v1'}
    m1_definitions = [d for d in definitions if d.key in m1_family]
    definitions = [d for d in definitions if d.key not in m1_family]
    usd_definitions = [d for d in definitions if d.key in USD_KEYS]
    definitions = [d for d in definitions if d.key not in USD_KEYS]
    sota = selected_sota
    risk = replace(risk_parity_definition(), universe_key="multi_asset")
    all_definitions = {d.key: d for d in [risk, *definitions]} if definitions else {}
    def queue_row(key, label, members):
        return dict(key=key, label=label, strategy_keys=[d.key for d in members],
            strategy_names=[getattr(d, 'name', d.key) for d in members],
            dependency_only=all(d.key not in keys for d in members))
    queue = [queue_row(d.key, getattr(d, 'name', d.key), [d]) for d in all_definitions.values()]
    for key, label, members in (
            ('usd', 'USD strategy family', usd_definitions),
            ('m1', 'M1 / FR25 strategy family', m1_definitions),
            ('conditional', 'Conditional FR25 strategy', conditional_definitions),
            ('broadtrend', 'BroadTrend strategy', broadtrend_definitions),
            ('core_mf_58', 'Core-MF 58-ETF strategy', core_mf_definitions)):
        if members:
            queue.append(queue_row(key, label, members))
    if not broadtrend_definitions and 'broadtrend-signals-v1' in asset_plan['jobs']:
        queue.append(dict(key='broadtrend', label='Shared BroadTrend signals',
            strategy_keys=[], strategy_names=[], dependency_only=True))
    if not core_mf_definitions and 'core-mf-ensemble-58-signals-v1' in asset_plan['jobs']:
        queue.append(dict(key='core_mf_58', label='Shared Core-MF 58-ETF signals',
            strategy_keys=[], strategy_names=[], dependency_only=True))
    progress.queue(queue)
    progress('loading_inputs')
    shared_reader = _optional_shared_reader(analytics)
    if shared_reader is not None:
        from systematic_trading.research import current_sota_definition
        from systematic_trading.research.strategy_catalog import m1_14_definition
        prefetch_symbols: list[str] = [*instruments_for_definition(current_sota_definition()), "URTH"]
        if m1_definitions:
            prefetch_symbols.extend([*instruments_for_definition(m1_14_definition()), "URTH"])
        if 'broadtrend-signals-v1' in asset_plan['jobs']:
            prefetch_symbols.extend(broadtrend.model_pack()['models'].keys())
        if 'core-mf-ensemble-58-signals-v1' in asset_plan['jobs']:
            prefetch_symbols.extend(core_mf_strategy.SUPPORTED_58_ETF_POOL)
        need_audits = bool(
            m1_definitions
            or 'broadtrend-signals-v1' in asset_plan['jobs']
            or 'core-mf-ensemble-58-signals-v1' in asset_plan['jobs']
        )
        shared_reader.prefetch(prefetch_symbols, audits=need_audits)
    has_usd = any(a.startswith('usd-ridge-') for a in asset_plan['jobs'])
    if definitions:
        inputs = _call_with_reader(load_tracked_inputs, settings, analytics, config,
            reader=shared_reader.fork() if shared_reader is not None else None)
    else:
        from systematic_trading.research.usd_monitored import load_inputs
        from systematic_trading.research.tracked_inputs import publish_observed_fx
        publish_observed_fx(settings, analytics)
        inputs=dict(_call_with_reader(load_inputs, settings, analytics, config,
            reader=shared_reader.fork() if shared_reader is not None else None), fx={})
    inputs['provenance']['dependencies'] = dependency_plan['receipt']
    inputs['provenance']['strategy_assets'] = asset_plan
    usd_models = None
    if has_usd:
        from systematic_trading.research.usd_data import load_usd, refresh_usd
        from systematic_trading.research.usd_tracking import prepare_usd_schedule
        from systematic_trading.live.trading_calendar import next_us_trading_day
        snapshots, _ = load_usd(analytics)
        known_dates = {r['known_through'] for r in snapshots}
        needed = [r['trade_date'] for r in inputs['latest_bars']['SPY'] if r['trade_date'] >= '2019-02-28'
            and next_us_trading_day(date.fromisoformat(r['trade_date'])).month != date.fromisoformat(r['trade_date']).month]
        needed.append(inputs['provenance']['price_through'])
        for known in sorted(set(needed)):
            if known not in known_dates or known == inputs['provenance']['price_through']:
                refresh_usd(settings, analytics, known)
        snapshots, inputs['provenance']['usd'] = load_usd(analytics)
    if any(o.kind == 'economic_ridge' for d in requested_definitions for o in d.overlays):
        from systematic_trading.research.economic_tracking import economic_inputs
        inputs['economic'] = economic_inputs(analytics,inputs['latest_bars'],p['start'])
        inputs['provenance']['economic'] = inputs['economic']['provenance']
    m1_inputs = None
    if m1_definitions:
        from systematic_trading.research.m1_monitoring import load_inputs as load_m1_inputs
        m1_inputs = _call_with_reader(load_m1_inputs, settings, analytics, config,
            reader=shared_reader.fork() if shared_reader is not None else None)
        if m1_inputs['provenance']['batch'] != inputs['provenance']['batch']:
            raise ValueError('Candidate and parent price publications differ')
        if any(d.key in {'research_fr25_14_v1', 'research_fr25_alpha_tilt_5_v1'} for d in m1_definitions):
            from systematic_trading.research.fr25_tracking import economic_inputs as financial_inputs
            m1_inputs['financial']=financial_inputs(analytics,m1_inputs['bars'],p['start'])
            m1_inputs['provenance']['financial']=m1_inputs['financial']['provenance']
        inputs['provenance']['m1_14'] = m1_inputs['provenance']
    if conditional_definitions:
        from systematic_trading.research.fr25_lifecycle_conditional import verified_input_provenance
        inputs["provenance"]["fr25_conditional"] = verified_input_provenance()
    broadtrend_inputs = None
    if 'broadtrend-signals-v1' in asset_plan['jobs']:
        broadtrend_inputs = _call_with_reader(broadtrend.load_inputs, settings, analytics, config,
            reader=shared_reader.fork() if shared_reader is not None else None)
        if broadtrend_inputs['provenance']['batch'] != inputs['provenance']['batch']:
            raise ValueError('BroadTrend and parent price publications differ')
        inputs['provenance']['broadtrend'] = broadtrend_inputs['provenance']
    core_mf_inputs = None
    if 'core-mf-ensemble-58-signals-v1' in asset_plan['jobs']:
        core_mf_inputs = _call_with_reader(core_mf_strategy.load_inputs, settings, analytics, config,
            reader=shared_reader.fork() if shared_reader is not None else None)
        if core_mf_inputs['provenance']['batch'] != inputs['provenance']['batch']:
            raise ValueError('Core-MF 58 and parent price publications differ')
        inputs['provenance']['core_mf_58'] = core_mf_inputs['provenance']
    needs_fx_bridge = bool(usd_definitions or m1_definitions)
    fx_publication=analytics.latest('governance/fx-usd-cnh') if needs_fx_bridge else None
    revision=digest(encode([calculation_revision(config, inputs, requested_definitions),
        selected_sota.to_dict(),(fx_publication or {}).get('version')]))
    current = analytics.latest(SOURCE)
    if current and current["version"] == revision:
        progress.finish('unchanged', revision=revision, message='Inputs and code are unchanged; current publication retained.')
        return False
    def validate_publication():
        if analytics.latest("governance/catalog")["version"] != inputs["provenance"]["batch"]:
            raise ValueError("Audited batch changed during calculation; retry against the new publication")
        if effective_config(settings,store)!=config:
            raise ValueError('Monitoring changed during calculation; catch-up must replay the current membership')
        if sota_definition(store)!=selected_sota:
            raise ValueError('SOTA changed during calculation; refresh matched benchmarks')
        if calculation_plan(keys, selected_sota.key) != dependency_plan:
            raise ValueError('Strategy dependencies changed during calculation; retain the last complete publication')
        if asset_demand(settings, store) != asset_plan:
            raise ValueError('Strategy asset demand changed during calculation; retain the last complete publication')
        if calculation_code_hashes()!=_LOADED_CODE_HASHES:
            raise ValueError("Calculation implementation changed before publication")
        if needs_fx_bridge and analytics.latest('governance/fx-usd-cnh') != fx_publication:
            raise ValueError('Observed FX publication changed during calculation; retry CNH conversion')
        if conditional_definitions and verified_input_provenance() != inputs["provenance"]["fr25_conditional"]:
            raise ValueError("Conditional input files changed before publication")
        if broadtrend_inputs is not None:
            if shared_reader is not None and getattr(broadtrend.load_inputs, '__module__', '') == broadtrend.__name__:
                from systematic_trading.research.governed_inputs import verify_used_files
                broadtrend.model_pack()
                verify_used_files(shared_reader.root, inputs['provenance']['batch'], inputs['provenance']['broadtrend']['governed_files'])
            elif broadtrend.load_inputs(settings, analytics, config)['provenance'] != inputs['provenance']['broadtrend']:
                raise ValueError('BroadTrend governed inputs changed before publication')
        if core_mf_inputs is not None:
            if shared_reader is not None and getattr(core_mf_strategy.load_inputs, '__module__', '') == core_mf_strategy.__name__:
                from systematic_trading.research.governed_inputs import verify_used_files
                verify_used_files(shared_reader.root, inputs['provenance']['batch'], inputs['provenance']['core_mf_58']['files'])
            elif core_mf_strategy.load_inputs(settings, analytics, config)['provenance'] != inputs['provenance']['core_mf_58']:
                raise ValueError('Core-MF 58 governed inputs changed before publication')
        if inputs.get('economic'):
            from systematic_trading.research.economic_tracking import economic_inputs
            if economic_inputs(analytics,inputs['latest_bars'],p['start'])['provenance'] != inputs['provenance']['economic']:
                raise ValueError('Economic decision inputs changed during calculation; retry publication')
        if m1_inputs and m1_inputs.get('financial'):
            from systematic_trading.research.fr25_tracking import economic_inputs as financial_inputs
            if financial_inputs(analytics,m1_inputs['bars'],p['start'])['provenance']!=m1_inputs['financial']['provenance']:
                raise ValueError('FR25 financial inputs changed during calculation; retry publication')

    from systematic_trading.research.calculation_reuse import numerical_revision, reusable_publication
    numerical_key = numerical_revision(config, inputs['provenance'], requested_definitions,
        selected_sota, (fx_publication or {}).get('version'), _LOADED_CODE_HASHES)
    reuse = reusable_publication(analytics, SOURCE, current, numerical_key, inputs['provenance'], keys)
    if reuse is not None:
        observations, documents, prior, receipt = reuse
        progress('validating_reuse', revision=revision)
        validate_publication()
        progress('publishing')
        published = analytics.publish(SOURCE, revision, observations, documents,
            provenance=dict(prior, inputs=inputs['provenance'], numerical_revision=numerical_key, reuse=receipt))
        progress.finish('reused', reused=True, reuse=receipt)
        return published
    progress('preparing_models', revision=revision)
    if has_usd:
        usd_models = prepare_usd_schedule(inputs['latest_bars'], snapshots)
    root = settings.data_dir / "tracked_strategies" / revision
    from systematic_trading.storage.artifact_budget import admit
    storage_budget=admit(settings)
    resources = available_resources(max(1,len(all_definitions)), p.get("engine", "lean"))
    progress("preparing_models", resources=resources, storage_budget=storage_budget)
    schedules, model_receipts = {}, {}
    for definition in all_definitions.values():
        recipe = definition_training_spec(definition)
        if recipe and recipe['version'] not in schedules:
            schedules[recipe['version']], model_receipts[recipe['version']] = prepare_model_schedule(
                settings, inputs, definition, p['start'], _LOADED_CODE_HASHES)
    economics, results, receipts, quotes_by_key = {}, {}, {}, {}
    days = [r["trade_date"] for r in next(iter(inputs["bars"].values()))]
    sessions = [d for d in days if d >= p["start"]]
    anchor = days[days.index(sessions[0])-1]
    jobs = {}
    preparation = root / "preparation"
    usd_input = frozen_input(preparation / 'usd.models.json', usd_models) if usd_models else None
    shared = frozen_input(preparation / "inputs.json", {k:inputs[k] for k in ("bars", "fx", "provenance")})
    model_inputs = {}
    progress("preparing_bundles")
    for key, definition in all_definitions.items():
        bundle, output = root / "datasets" / key, root / "runs" / key
        tree = any(o.kind == "decision_tree" for o in definition.overlays)
        recipe = definition_training_spec(definition)
        models = schedules[recipe['version']] if recipe else inputs['models'] if tree else None
        model_key = recipe["version"] if recipe else "base"
        if models is not None and model_key not in model_inputs:
            model_inputs[model_key] = frozen_input(preparation / (model_key+".models.json"), models)
        frozen_input(preparation / (key+".json"), dict(inputs=shared, models=model_inputs.get(model_key) if models is not None else None,
            usd_models=usd_input if any(o.kind == 'usd_ridge' for o in definition.overlays) else None,
            bundle=str(bundle.resolve()), spec=dict(strategy="registered", strategy_definition=definition.to_dict(), mode="shared",
                    start_date=p["start"], end_date=sessions[-1], warmup_start=p["warmup_start"],
                    initial_cash_cnh=p["initial_cash_cnh"], transaction_cost_bps=p["transaction_cost_bps"],
                    slippage_bps=p["slippage_bps"], base_tree_model_schedule=tree or recipe is not None,
                    usd_model_schedule=any(o.kind == 'usd_ridge' for o in definition.overlays),
                    fixed_model_from=p["fixed_model_from"] if tree else None,
                    fx_policy="legacy_carry_max7", limitations=p["limitations"])))
        jobs[key] = (bundle, output)
    started = perf_counter()
    def prepare(key):
        prepare_in_process(preparation / (key+".json"))
    for key, _ in parallel_results(jobs, prepare, resources["preparation_workers"]):
        progress.append('prepared', key)
    compute["preparation_wall_seconds"] = perf_counter()-started
    def calculate(key):
        progress.job(key, 'running')
        if effective_config(settings,store)!=config:
            raise ValueError('Monitoring changed during calculation; discard this batch and replay the current membership')
        bundle, output = jobs[key]
        return verified_run(bundle, output, p["image"], p.get("engine", "lean"),
            cpus=str(resources["cpus_per_run"]))
    started = perf_counter()
    progress("running_backtests")
    for key, (economic, _, receipt) in parallel_results(jobs, calculate, resources["workers"]):
        bundle, output = jobs[key]
        transactional = getattr(store, "transactional_store", store)
        if transactional.__class__.__name__ == "PostgresStore" and p.get("engine", "lean") == "lean":
            register_run(transactional, Path(receipt["artifact_path"]))
        quotes = json.loads((bundle / "quotes.json").read_text(encoding="utf8"))
        economics[key], receipts[key], quotes_by_key[key] = economic, receipt, quotes
        results[key] = report_result(economic, quotes, p["initial_cash_cnh"], anchor)
        (root / (key + ".json")).write_text(encode(results[key]), encoding="utf8")
        progress.append('completed', key)
        progress.job(key, 'completed')
    compute["backtest_wall_seconds"] = perf_counter()-started
    progress("building_reports")
    urth = buy_hold_benchmark(inputs["urth"], inputs["fx"], sessions, p["initial_cash_cnh"], anchor, p["transaction_cost_bps"]) if definitions else []
    documents, observations = [], []
    for definition in definitions:
        key = definition.key
        recipe = definition_training_spec(definition)
        signal_name = ('Rolling XGBoost and lag-20 activity' if recipe else
            'Lag-20 activity tilt' if key != sota.key else 'SOTA allocation and alpha overlays')
        prices = {s: {d: float(q["close"]) for d, q in values.items()} for s, values in quotes_by_key[key].items()}
        for s in prices:
            prices[s][anchor] = float(quantize_money(Decimal(next(r for r in inputs["bars"][s] if r["trade_date"] == anchor)["close"])*Decimal(inputs["fx"][anchor])))
        attribution_baseline = risk.key if key == sota.key or sota.key not in results else sota.key
        diagnostics = build_signal_diagnostics(baseline=results[attribution_baseline], candidate=results[key],
            prices_by_symbol={s: {date.fromisoformat(d): v for d, v in rows.items()} for s, rows in prices.items()},
            split_date=date.fromisoformat(p["fixed_model_from"]), signal_name=signal_name)
        extra_benchmarks = [dict(id='urth', name='URTH · MSCI World', nav_series=urth)]
        if sota.key in results:
            extra_benchmarks.append(dict(id='sota', name='Current SOTA · matched model history', nav_series=results[sota.key]['nav_series']))
        if key.endswith('_usd_v1') and key.removesuffix('_usd_v1') in results:
            parent_key = key.removesuffix('_usd_v1')
            extra_benchmarks.append(dict(id=parent_key, name='Same strategy before USD', nav_series=results[parent_key]['nav_series']))
        if recipe:
            for control, label in ((etf_activity_lag20_definition(), 'ETF activity lag-20 · frozen SOTA tree'),
                    (rolling_xgboost_1y_definition(activity=False), 'Rolling 1y XGBoost · without activity')):
                if control.key in results:
                    extra_benchmarks.append(dict(id=control.key, name=label, nav_series=results[control.key]['nav_series']))
        report, warnings = build_backtest_report_data(result=results[key], result_path=root / (key+".json"),
            split_date=p["fixed_model_from"], benchmark_name="Risk parity · matched ETF universe",
            benchmark_nav_series=results[risk.key]["nav_series"],
            extra_benchmarks=extra_benchmarks,
            market_prices=prices, market_fx_rates={d: 1.0 for d in [anchor, *sessions]}, signal_diagnostics=diagnostics)
        current_allocation = latest_allocation(definition, inputs, economics[key], quotes_by_key[key],
            schedules[recipe['version']] if recipe else None, usd_models=usd_models)
        from systematic_trading.research.strategy_diagram import decision_diagrams
        report.update(title=definition.name, database="Published audited histories / ClickHouse",
            signalBenchmark="Risk parity" if attribution_baseline == risk.key else "Current SOTA",
            modelRegime=('Monthly XGBoost refits on one trailing calendar year throughout the history' if recipe else
                '2016–2022 causal annual fits; deployed frozen tree from 2023'),
            splitLabel='2023 comparison boundary' if recipe else 'Deployed frozen model begins',
            sampleLabels=({'in_sample': '2016–2022 reconstruction', 'out_of_sample': '2023 onward reconstruction'} if recipe else
                {'in_sample': 'Causal reconstruction', 'out_of_sample': 'Frozen model'}),
            currentAllocation=current_allocation, strategyDefinition=definition.to_dict(),
            decisionDiagrams=decision_diagrams(definition),
            monitoring=dict(lifecycle="monitored", method=config["method"], artifactEndDate=sessions[-1],
                generation=config.get('monitoring_generations',{}).get(key,0),
                monitoredThrough=sessions[-1], calculationOwner="application", computedAt=datetime.now(UTC).isoformat(),
                engine=p.get("engine", "lean"),
                priceThrough=inputs["provenance"]["price_through"], revision=revision, prospectiveStart=p["prospective_start"],
                prospectiveObservations=sum(d >= p["prospective_start"] for d in sessions)),
            warnings=[*warnings, *p["limitations"], current_allocation["notes"],
                "The first chart point is initial capital before the first simulated trade.",
                "CNH weights are adjusted-unit accounting exposures; the underlying ETFs quote in USD."])
        if recipe:
            from systematic_trading.research.rolling_report import rolling_model_report
            report['modelTraining'] = rolling_model_report(definition, inputs, schedules[recipe['version']],
                model_receipts[recipe['version']], current_allocation, usd_models=usd_models)
            report['warnings'] += [
                'The candidate was selected after inspecting the historical study. Prospective tracking starts 2026-09-28; historical improvements do not establish future performance.',
                'ETF activity lag-20 is a separate allocation overlay after the model tilt. It measures adjusted-price × source-volume activity, not net fund flows or audited raw turnover.']
        if any(o.kind == 'usd_ridge' for o in definition.overlays):
            from systematic_trading.research.usd_tracking import usd_prediction
            from systematic_trading.domain.market import PriceBar
            histories = {s: [PriceBar.model_validate(r) for r in rows] for s, rows in inputs['latest_bars'].items()}
            prediction = usd_prediction(usd_models, histories, date.fromisoformat(current_allocation['target_session']))
            report['usdModel'] = dict(version=usd_models['version'], **prediction,
                receipt=usd_input, batch=inputs['provenance']['usd']['batch'],
                explanation='Separate U1 per-ETF ridge after the complete parent: short/older momentum, volatility and USD21/USD63. Monthly expanding fits use at least 60 completed months, labels strictly before fit close. Rank tilt 12%, final change bounded by 3 percentage points; preserves cash and selections. USD is a predictive input, not a currency hedge.')
            report['warnings'] += [
                'USD selected by the operator on 2026-10-02. Historical incremental U1-minus-price-only gain was about 14 bp/year over 30 months; interval includes zero and Holm p=1. Historical results are not prospective evidence.',
                '45% is an inverse-volatility base cap, not a final portfolio cap. Pool reallocation can exceed it. The USD layer cannot increase an inherited weight above 45%.',
                *inputs['provenance']['usd']['limitations']]
        if inputs["provenance"]["first_missing_fx"]:
            report["warnings"].append("Valuation stops before missing supported FX on " + inputs["provenance"]["first_missing_fx"])
        if sota.key not in results:
            report['warnings'].append('Current SOTA uses USD accounting. No matched full-history CNH SOTA comparison is available; see its USD report. Risk parity remains the primary benchmark.')
        summary = report["summary"]
        nav = [float(r["nav_cnh"]) for r in results[key]["nav_series"]]
        volatility = stdev([b/a-1 for a, b in zip(nav, nav[1:])])*math.sqrt(252)
        detail = dict(strategy_id=key, name=definition.name, is_sota=key == sota.key, lifecycle="monitored",
            monitoring_generation=config.get('monitoring_generations',{}).get(key,0),accounting_currency='CNH',
            app_tracking=True, report_available=True, report_url=f"/api/v1/strategies/{key}/report",
            artifact_path=str(root), artifact_end_date=sessions[-1], start_date=sessions[0], end_date=sessions[-1],
            observations=len(sessions), initial_nav_cnh=float(p["initial_cash_cnh"]),
            final_nav_cnh=current_allocation["nav_cnh"], total_return=summary["totalReturn"],
            annualized_return=summary["annualizedReturn"], annualized_volatility=volatility,
            sharpe=summary["sharpe"], max_drawdown=summary["maxDrawdown"],
            calmar=summary["annualizedReturn"]/abs(summary["maxDrawdown"]) if summary["maxDrawdown"] else None,
            allocation=current_allocation["holdings"], holdings=current_allocation["holdings"],
            current_allocation=current_allocation, monitoring_method=config["method"], monitoring_notes=config["notes"],
            promotion_eligible=False, execution_enabled=False, strategy_definition=definition.to_dict(),
            nav_series=results[key]["nav_series"], benchmark_series=results[risk.key]["nav_series"],
            warnings=report["warnings"], input_provenance=inputs["provenance"], lean_receipts=receipts,
            model_training=report.get('modelTraining'), usd_model=report.get('usdModel'))
        documents += [dict(point_key="detail/"+key, media_type="application/json", payload=encode(detail)),
                      dict(point_key="report/"+key, media_type="application/json", payload=encode(report))]
        observations += [dict(point_key=key+"/"+row["trade_date"], family="tracked_strategy_nav", entity=key,
            observed_at=row["trade_date"], available_at=datetime.now(UTC).isoformat(), payload=encode(row)) for row in results[key]["nav_series"]]
        observations += [dict(point_key=key+"/allocation", family="tracked_strategy_allocation", entity=key,
            observed_at=current_allocation["target_known_through"], available_at=datetime.now(UTC).isoformat(), payload=encode(current_allocation))]
    prepared_usd=None
    if usd_definitions:
        progress('replaying_usd_strategies')
        progress.job('usd', 'running')
        from systematic_trading.research.usd_monitored import calculate as calculate_usd
        defer_usd=selected_sota.universe_key!='multi_asset'
        if defer_usd and not any(d.key==selected_sota.key for d in m1_definitions):
            raise ValueError('Current SOTA must be calculated by its own monitored family')
        usd_kwargs=dict(economic_inputs=inputs.get('economic'),defer_reports=defer_usd,
            progress=lambda message: progress.job('usd', 'running', message=message))
        if shared_reader is not None and 'reader' in inspect.signature(calculate_usd).parameters:
            usd_kwargs['reader']=shared_reader.fork()
        usd_result=calculate_usd(settings,analytics,config,usd_definitions,
            selected_sota,root,_LOADED_CODE_HASHES,**usd_kwargs)
        if defer_usd:
            prepared_usd=usd_result;usd_provenance=prepared_usd['inputs']['provenance']
        else:
            usd_documents,usd_observations,usd_provenance=usd_result
            documents.extend(usd_documents);observations.extend(usd_observations)
        if usd_provenance['usd'] != inputs['provenance']['usd']:
            raise ValueError('USD publication changed during calculation')
        progress.job('usd', 'completed', message='Replay finished; cross-pool reports pending.' if defer_usd else 'Replay and reports complete.')
    if m1_definitions:
        progress('replaying_m1_14')
        progress.job('m1', 'running')
        from systematic_trading.research.m1_monitoring import calculate as calculate_m1
        candidate_documents,candidate_observations,candidate_provenance = calculate_m1(
            settings,analytics,config,m1_definitions,selected_sota,root,_LOADED_CODE_HASHES,m1_inputs,
            progress=lambda message: progress.job('m1', 'running', message=message))
        documents.extend(candidate_documents);observations.extend(candidate_observations)
        if candidate_provenance['usd'] != inputs['provenance']['usd']:
            raise ValueError('Candidate USD publication changed during calculation')
        progress.job('m1', 'completed', message='Replay and reports complete.')
    if conditional_definitions:
        progress("replaying_fr25_conditional")
        progress.job('conditional', 'running')
        from systematic_trading.research.fr25_lifecycle_monitoring import calculate_monitored
        cond_documents, cond_observations, cond_provenance = calculate_monitored(
            settings, analytics, config, conditional_definitions, selected_sota, root,
            _LOADED_CODE_HASHES, inputs)
        documents.extend(cond_documents)
        observations.extend(cond_observations)
        if cond_provenance.get("manifest_sha256") != inputs["provenance"]["fr25_conditional"]["manifest_sha256"]:
            raise ValueError("Conditional candidate provenance changed")
        progress.job('conditional', 'completed')
    peer_docs = tuple(documents)
    tail_tasks = []
    if prepared_usd is not None:
        def _run_usd_cross_pool():
            from systematic_trading.research.usd_monitored import complete_cross_pool_reports
            usd_docs, usd_obs, _ = complete_cross_pool_reports(prepared_usd, root / 'm1_14', m1_inputs)
            progress.job('usd', 'completed', message='Replay and cross-pool reports complete.')
            return usd_docs, usd_obs
        tail_tasks.append(('usd', 'building_cross_pool_reports', _run_usd_cross_pool))
    if broadtrend_inputs is not None:
        def _run_broadtrend():
            progress.job('broadtrend', 'running')
            if broadtrend_definitions:
                from systematic_trading.research.broadtrend_monitoring import calculate as calculate_broadtrend
                bt_docs, bt_obs, _ = calculate_broadtrend(settings, config, root, broadtrend_inputs, peer_docs)
            else:
                from systematic_trading.research.strategy_asset_monitoring import broadtrend_publication
                signal_data = broadtrend.signal_history(broadtrend_inputs, cost_bp=float(p['transaction_cost_bps']))
                asset_doc, bt_obs = broadtrend_publication(signal_data, broadtrend_inputs['provenance'], cost_bp=float(p['transaction_cost_bps']))
                bt_docs = [asset_doc]
            progress.job('broadtrend', 'completed')
            return bt_docs, bt_obs
        tail_tasks.append(('broadtrend', 'replaying_broadtrend', _run_broadtrend))
    if core_mf_inputs is not None:
        def _run_core_mf():
            progress.job('core_mf_58', 'running')
            if core_mf_definitions:
                from systematic_trading.research.core_mf_monitoring import calculate as calculate_core_mf
                cmf_docs, cmf_obs, _ = calculate_core_mf(settings, config, root, core_mf_inputs, peer_docs)
            else:
                from systematic_trading.research.strategy_asset_monitoring import core_mf_publication
                signal_data = core_mf_strategy.signal_history(core_mf_inputs, cost_bp=float(p['transaction_cost_bps']))
                asset_doc, cmf_obs = core_mf_publication(signal_data, core_mf_inputs['provenance'], cost_bp=float(p['transaction_cost_bps']))
                cmf_docs = [asset_doc]
            progress.job('core_mf_58', 'completed')
            return cmf_docs, cmf_obs
        tail_tasks.append(('core_mf_58', 'replaying_core_mf_58', _run_core_mf))
    if len(tail_tasks) > 1:
        progress('replaying_tail_families')
        with ThreadPoolExecutor(max_workers=len(tail_tasks), thread_name_prefix='tail-family') as pool:
            futures = [(key, pool.submit(fn)) for key, _, fn in tail_tasks]
            for _, fut in futures:
                task_docs, task_obs = fut.result()
                documents.extend(task_docs)
                observations.extend(task_obs)
    elif len(tail_tasks) == 1:
        _, phase_name, fn = tail_tasks[0]
        progress(phase_name)
        task_docs, task_obs = fn()
        documents.extend(task_docs)
        observations.extend(task_obs)
    progress('validating_publication')
    documents, observations, archive_keys = retain_archived_reports(
        documents, observations, published_strategies(analytics), keys, dependency_plan['dependency_only'])
    from systematic_trading.research.strategy_asset_monitoring import retain_idle_assets
    documents.extend(retain_idle_assets(analytics, asset_plan, documents))
    # Commit all strategies and benchmarks together. Readers retain the previous
    # complete version on failure; an incomplete native run never becomes NAV.
    validate_publication()
    documents.append(dict(point_key="catalog", media_type="application/json", payload=encode([*keys,*archive_keys])))
    from systematic_trading.research.strategy_dependencies import load_registry
    documents.append(dict(point_key='dependencies', media_type='application/json',
        payload=encode(dict(plan=dependency_plan, registry=load_registry()))))
    documents.append(dict(point_key='strategy-assets', media_type='application/json',
        payload=encode(dict(plan=asset_plan, registry=asset_registry()))))
    progress('publishing')
    published = analytics.publish(SOURCE, revision, observations, documents,
        provenance=dict(owner="application", inputs=inputs["provenance"], config=config, numerical_revision=numerical_key,
                        native_runs={k: r["run_id"] for k, r in receipts.items()}, model_training=model_receipts,
                        compute=compute))
    progress.finish('published')
    (root / "compute.json").write_text(encode(compute), encoding="utf8")
    from systematic_trading.runtime_io import atomic_json
    atomic_json(settings.data_dir/'run/research-retention.pending.json',dict(
        revision=revision,queued_at=datetime.now(UTC).isoformat(),
        reason='Successful publication; retire unreferenced predecessors at the next stopped startup'))
    return published


def published_strategies(analytics):
    catalog = analytics.document(SOURCE, "catalog")
    if not catalog:
        return {}
    publication = catalog[1]
    result = {}
    for key in json.loads(catalog[0]["payload"]):
        detail, dp = analytics.document(SOURCE, "detail/"+key)
        report, rp = analytics.document(SOURCE, "report/"+key)
        if dp["version"] != publication["version"] or rp["version"] != publication["version"]:
            raise ValueError("Tracked publication changed while reading")
        result[key] = (json.loads(detail["payload"]), json.loads(report["payload"]))
    return result
