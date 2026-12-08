"""Read-only progress views; completion never establishes data or trading readiness."""
from copy import deepcopy
from datetime import datetime


JOB_LABELS = {
    'governed-publication': 'Audit and publish price histories',
    'research-etf-recorder': 'Refresh ETF source histories',
    'listed-daily-recorder': 'Refresh listed daily prices',
    'strategy-fx': 'Publish observed strategy FX',
    'tracked-strategies': 'Calculate tracked strategies',
    'strategy-serving': 'Publish strategy reports',
    'signal-decay': 'Calculate signal health',
    'economic-recorder': 'Refresh economic observations',
    'positioning-recorder': 'Refresh positioning observations',
    'energy-recorder': 'Refresh energy observations',
    'issuer-etf-recorder': 'Refresh issuer ETF observations',
    'research-history': 'Import research history',
    'account-history': 'Import account history',
    'execution-benchmarks': 'Import execution benchmarks',
    'fx-observations': 'Import FX observations',
    'transactional-history': 'Import transaction history',
    'dashboard-serving': 'Publish account dashboard',
    'lean-history': 'Import engine validation history',
    'market-raw': 'Import raw market observations',
}


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
        return result if result.tzinfo else None
    except (TypeError, ValueError):
        return None


def seconds_since(value, now):
    try:
        return max(0, (now - timestamp(value)).total_seconds())
    except (TypeError, ValueError):
        return None


def progress_snapshot(lanes, compute, *, now, running, refresh_pending=False, requested_at=None):
    """Detach mutable worker state and never label another attempt's receipt active."""
    views = deepcopy(lanes)
    for name, lane in views.items():
        end = timestamp(lane.get('finished_at')) or now
        lane['elapsed_seconds'] = seconds_since(lane.get('started_at'), end)
        lane['update_age_seconds'] = seconds_since(lane.get('updated_at'), now)
        if lane['state'] == 'running' and not running.get(name, False):
            lane['state'] = 'stopped'
            lane['message'] = 'Worker stopped before this refresh finished.'
        steps = lane.get('steps', [])
        for step in steps:
            end = timestamp(step.get('finished_at')) or now
            step['elapsed_seconds'] = seconds_since(step.get('started_at'), end)
            if step['state'] == 'running' and lane['state'] == 'stopped':
                step['state'] = 'stopped'
        lane['total'] = len(steps)
        lane['completed'] = sum(s['state'] == 'completed' for s in steps)
        for key, state in [('active', 'running'), ('queued', 'queued'), ('failed', 'failed'), ('waiting', 'waiting')]:
            lane[key] = [s['id'] for s in steps if s['state'] == state]
    calculation = deepcopy(compute) if isinstance(compute, dict) else None
    if calculation:
        # Telemetry is replaceable operational state. A damaged but parseable
        # receipt must never take down service health or the independent watchdog.
        raw_jobs = calculation.get('jobs', [])
        invalid = not isinstance(raw_jobs, list) or any(not isinstance(j, dict) for j in raw_jobs)
        calculation['jobs'] = [j for j in raw_jobs if isinstance(j, dict)] if isinstance(raw_jobs, list) else []
        for job in calculation['jobs']:
            job['label'] = str(job.get('label') or job.get('key') or 'Unnamed calculation')
            if not isinstance(job.get('status'), str):
                job['status'] = 'unknown'
                invalid = True
        if not isinstance(calculation.get('phase'), str):
            calculation['phase'] = 'unknown'
            invalid = True
        if invalid:
            calculation['message'] = 'Some calculation progress fields are unreadable; activity is unconfirmed.'
        tracked = next((s for s in views.get('research', views.get('all', {})).get('steps', [])
                        if s['id'].split(':')[0] == 'tracked-strategies'), {})
        start = calculation.get('started_at')
        # Timestamps in both records are app-owned UTC ISO strings. Parse rather
        # than compare text so legacy offsets cannot attach an old receipt.
        step_start, compute_start = timestamp(tracked.get('started_at')), timestamp(start)
        current = bool(step_start and compute_start and step_start <= compute_start <= now)
        step_end = timestamp(tracked.get('finished_at'))
        if step_end and current:
            current = compute_start <= step_end
        calculation['current'] = current
        phase = calculation.get('phase')
        terminal = phase in {'complete', 'failed', 'waiting', 'deferred', 'unchanged'}
        calculation['state'] = ('completed' if phase in {'complete', 'unchanged'} else phase) if terminal else 'running'
        if not terminal and (not current or tracked.get('state') != 'running'):
            calculation['state'] = 'interrupted'
            calculation['message'] = 'Previous calculation did not finish; awaiting a new attempt.'
        if invalid:
            calculation.update(current=False, state='unknown',
                message='Some calculation progress fields are unreadable; activity is unconfirmed.')
        end = (timestamp(calculation.get('updated_at')) or now) if terminal else now
        calculation['elapsed_seconds'] = seconds_since(start, end)
        calculation['update_age_seconds'] = seconds_since(calculation.get('updated_at'), now)
        jobs = calculation.get('jobs') or []
        for job in jobs:
            end = now
            if job.get('finished_at'):
                end = timestamp(job['finished_at']) or now
            job['elapsed_seconds'] = seconds_since(job.get('started_at'), end)
            if job.get('status') == 'running' and calculation['state'] != 'running':
                job['status'] = calculation['state']
        calculation['total'] = len(jobs)
        calculation['completed_count'] = sum(j.get('status') == 'completed' for j in jobs)
    result = dict(lanes=views, calculation=calculation, refresh_pending=refresh_pending,
                  refresh_requested_at=requested_at, observed_at=now.isoformat())
    result['summary'] = progress_summary(result)
    return result


def progress_summary(progress):
    lane = progress.get('lanes', {}).get('research', progress.get('lanes', {}).get('all', {}))
    if not lane:
        return 'Calculation progress is awaiting the first refresh.'
    message = f"Research refresh: {lane['completed']}/{lane['total']} steps completed; {lane['state']}."
    active = [s['name'] for s in lane.get('steps', []) if s['state'] == 'running']
    if active:
        message += ' Current: ' + ', '.join(active) + '.'
    calculation = progress.get('calculation') or {}
    if calculation.get('current'):
        jobs = calculation.get('jobs') or []
        if jobs:
            message += f" Replays: {calculation['completed_count']}/{len(jobs)} complete"
            active_jobs = [j['label'] for j in jobs if j.get('status') == 'running']
            if active_jobs:
                message += '; running ' + ', '.join(active_jobs)
            message += '.'
        if calculation.get('phase'):
            message += ' Phase: ' + calculation['phase'].replace('_', ' ') + '.'
    if progress.get('refresh_pending'):
        message += ' Another refresh is requested.'
    return message
