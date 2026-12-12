"""Durable global monitoring membership; independent of account resets and funding."""
from datetime import UTC, datetime
import json

from systematic_trading.execution.locks import ORDER_CONNECTION_LOCK
from systematic_trading.market_data.analytics_store import digest, encode
from systematic_trading.portfolio.strategy_allocation import control_state, scope_for, allocation_contract_issue
from systematic_trading.research.strategy_catalog import registered_strategy_definition, strategy_definition_read_scope

SCOPE = 'strategy-monitoring-v1'


def membership(settings, store):
    config = json.loads(settings.strategy_monitoring_config_path.read_text(encoding='utf8'))
    reader = getattr(store, 'strategy_control_state', None)
    saved = reader(SCOPE) if reader else None
    saved = saved or dict(revision=0, overrides={})
    keys = set(config.get('monitored_strategy_ids', []))
    for key, row in saved['overrides'].items():
        (keys.add if row['lifecycle']=='monitored' else keys.discard)(key)
    return dict(saved, monitored=sorted(keys))


def effective_config(settings, store):
    config = json.loads(settings.strategy_monitoring_config_path.read_text(encoding='utf8'))
    state = membership(settings, store)
    config.update(monitored_strategy_ids=state['monitored'], membership_revision=state['revision'],
        monitoring_generations={key:row['generation'] for key,row in state['overrides'].items()})
    return config


def required_generation(state, key):
    return state['overrides'].get(key, {}).get('generation', 0)


def replay_supported(key):
    try:
        d = registered_strategy_definition(key)
        return (d.universe_key in ('multi_asset','multi_asset_14') and d.scheduler=='static_monthly') or (
            d.key=='broadtrend_full_pool_v1' and d.universe_key=='broadtrend_51_v1' and d.scheduler=='monthly_capital_daily_signals') or (
            d.key=='phase3_r3_core_mf_ensemble_v1' and d.universe_key=='core_mf_58_v1' and d.scheduler=='static_monthly')
    except ValueError:
        return False


def archive_blocker(store, key, settings=None):
    roles = control_state(store)
    if key == roles['sota_key']:
        return 'Choose another SOTA before archiving this strategy.'
    if any(r['strategy_key']==key for r in roles['active']['allocations']):
        return 'Remove this strategy from the active allocation before archiving it.'
    pending = (roles.get('pending') or {}).get('change', {})
    if key==pending.get('sota_key') or any(r['strategy_key']==key for r in pending.get('allocations') or []):
        return 'Cancel or complete the pending allocation change before archiving this strategy.'
    if settings is not None:
        from systematic_trading.research.strategy_dependencies import membership_preflight
        try:
            membership_preflight(settings, store, [k for k in membership(settings, store)['monitored'] if k != key])
        except ValueError as exc:
            return str(exc)
    return None


def change_membership(settings, store, *, key, lifecycle, expected_revision, event_id, operator, reason, retirement_review_sha256=None):
    if lifecycle not in {'monitored','archived'} or not operator.strip() or not reason.strip():
        raise ValueError('A lifecycle, operator and reason are required.')
    # Replay is a prerequisite for starting monitoring, not for stopping it.
    # Historical-only members must still pass all archive/dependency guards below.
    if lifecycle == 'monitored' and not replay_supported(key):
        raise ValueError('This historical artifact has no supported replay definition. It cannot be monitored yet.')
    request_hash = digest(encode([key,lifecycle,expected_revision,operator,reason,retirement_review_sha256]))
    with ORDER_CONNECTION_LOCK:
        for previous in store.strategy_control_events(SCOPE):
            if previous['event_id']==event_id:
                if previous['request_hash']!=request_hash:
                    raise ValueError('Idempotency key was used for a different change.')
                return membership(settings, store)
        state = membership(settings, store)
        if state['revision']!=expected_revision:
            raise ValueError('Strategy membership changed. Refresh and try again.')
        if (key in state['monitored'])==(lifecycle=='monitored'):
            return state
        roles=control_state(store)
        if lifecycle=='archived' and (issue:=archive_blocker(store,key,settings)):
            raise ValueError(issue)
        from systematic_trading.research.strategy_dependencies import require_retirement_review
        retirement_review = require_retirement_review(settings, store, key) if lifecycle == 'archived' else None
        if retirement_review_sha256 and (not retirement_review or retirement_review['review_sha256'] != retirement_review_sha256):
            raise ValueError('Strategy retirement impact changed. Refresh and review again.')
        from systematic_trading.research.strategy_dependencies import membership_preflight
        requested = set(state['monitored'])
        (requested.add if lifecycle == 'monitored' else requested.discard)(key)
        dependency_receipt = membership_preflight(settings, store, requested)
        now=datetime.now(UTC).isoformat()
        overrides=dict(state['overrides'], **{key:dict(lifecycle=lifecycle,generation=state['revision']+1,changed_at=now)})
        if membership_preflight(settings, store, requested) != dependency_receipt:
            raise ValueError('Strategy dependencies changed during lifecycle review. Refresh and try again.')
        if retirement_review and require_retirement_review(settings, store, key) != retirement_review:
            raise ValueError('Strategy retirement impact changed. Refresh and review again.')
        from systematic_trading.research.strategy_assets import SCOPE as ASSET_SCOPE
        store.commit_strategy_control(SCOPE,expected_revision,dict(overrides=overrides),
            dict(event_id=event_id,request_hash=request_hash,kind='monitoring_'+lifecycle,at=now,
                 strategy_key=key,operator=operator,reason=reason,dependencies=dependency_receipt,
                 retirement_review=retirement_review),
            guard_revisions={scope_for(store):roles['revision'],
                ASSET_SCOPE:dependency_receipt['asset_plan']['lifecycle_revision']})
        return membership(settings,store)


def require_monitored(settings, store, keys):
    state=membership(settings,store)
    missing=sorted(set(keys)-set(state['monitored']))
    if missing:
        raise ValueError('Allocation is restricted to monitored strategies: '+', '.join(missing))
    from systematic_trading.research.strategy_dependencies import validate_required, benchmark_recipes, load_registry
    registry = load_registry()
    benchmarks = {b for key in keys for b in benchmark_recipes(key, control_state(store)['sota_key'], registry)}
    validate_required([*keys, *benchmarks], registry)
    from systematic_trading.research.strategy_assets import live_plan
    live_plan(settings, store)
    return state


def calculation_ready(detail, state, through=None):
    key=detail['strategy_id']
    from systematic_trading.research.strategy_dependencies import contract_issue
    return (key in state['monitored'] and detail.get('lifecycle')=='monitored'
        and detail.get('current_signal_available', True)
        and detail.get('monitoring_generation',0)==required_generation(state,key)
        and detail.get('app_tracking',False) and (through is None or detail.get('end_date','')>=through)
        and contract_issue(key) is None)


@strategy_definition_read_scope()
def decorate_catalog(payload, settings, store):
    state=membership(settings,store)
    through=payload.get('expected_through')
    present={r['strategy_id'] for r in payload['strategies']}
    for key in set(state['monitored'])-present:
        definition=registered_strategy_definition(key)
        payload['strategies'].append(dict(strategy_id=key,name=definition.name,lifecycle='monitored',
            app_tracking=False,report_available=False,report_url=None,allocation=[],
            accounting_currency='USD' if key in {'research_fallback_f3_v1','research_economic_context_ridge_v1','research_m1_14_v1','research_fr25_14_v1','research_fr25_alpha_tilt_5_v1','fr25_lifecycle_conditional_v1','broadtrend_full_pool_v1','phase3_r3_core_mf_ensemble_v1'} else 'CNH'))
    from systematic_trading.storage.artifact_retention import retirements_for_paths
    artifact_paths = [row['artifact_path'] for row in payload['strategies'] if row.get('artifact_path')]
    retirements = retirements_for_paths(settings.data_dir, artifact_paths) if artifact_paths else {}
    for row in payload['strategies']:
        key=row['strategy_id'];ready=calculation_ready(row,state,through)
        # Monitoring a new pool does not extend the separately guarded broker
        # allocation contract. The 14-ETF recipe is observation-only for now.
        issue = allocation_contract_issue(registered_strategy_definition(key), settings) if key in state['monitored'] else None
        allocation_supported = issue is None
        row.update(lifecycle='monitored' if key in state['monitored'] else 'archived',
            calculation_status='Current' if ready else 'Catching up' if key in state['monitored'] else 'Paused',
            allocation_ready=ready and allocation_supported,can_restore=replay_supported(key),archive_blocker=archive_blocker(store,key,settings))
        from systematic_trading.research.strategy_dependencies import contract_issue
        dependency_issue = contract_issue(key) if replay_supported(key) else None
        row['dependency_issue'] = dependency_issue
        if dependency_issue and key in state['monitored']:
            row.update(calculation_status='Dependency blocked', allocation_ready=False,
                allocation_unavailable_reason=dependency_issue)
        if key in state['monitored'] and row.get('current_signal_available') is False:
            row['calculation_status'] = 'Historical only'
        retirement = retirements.get(row.get('artifact_path'))
        if retirement:
            row.update(artifact_retirement=retirement, exact_replay_available=False,
                       artifact_status='Detailed workspace retired; historical published report retained')
        if not allocation_supported:
            row['allocation_unavailable_reason']=issue
    payload['membership_revision']=state['revision']
    return payload
