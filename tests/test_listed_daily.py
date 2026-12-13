import json
from datetime import UTC, datetime, timedelta

from systematic_trading.lean.contracts import sha256
from systematic_trading.recorders import listed_daily as module
from systematic_trading.research import governed_refresh
from test_governed_refresh import governed


def prepare(governed):
    settings, analytics, fetch, written = governed
    settings = settings.model_copy(update={'governed_refresh_enabled': True})
    publication = analytics.latest('governance/catalog')
    root = settings.data_dir / 'original'
    catalog = [dict(symbol=s, name=s+' Example ETF', rows=140, last='2026-08-03',
        requested_cutoff='2026-08-03', status='review', listing_boundary={'date': '2026-01-02'})
        for s in ('URTH', 'X')]
    governed_refresh._write(root, 'catalog.json', catalog)
    governed_refresh._write(root, 'manifest.json', {p.relative_to(root).as_posix():sha256(p)
        for p in root.rglob('*') if p.is_file() and p.name != 'manifest.json'})
    analytics.publish('governance/catalog', sha256(root/'manifest.json'), [], provenance=json.loads(publication['provenance']))
    return settings, analytics, fetch, written


def test_full_catalog_queue_is_bounded_and_resumes_other_symbols(governed):
    settings, analytics, fetch, written = prepare(governed)
    now = datetime(2026, 8, 4, 22, tzinfo=UTC)
    assert module.refresh_listed_daily(settings, analytics, now=now, fetch=fetch, batch_size=1)
    state = module.load_state(settings)['symbols']
    assert state['URTH']['status'] == 'published' and 'X' not in state
    assert module.refresh_listed_daily(settings, analytics, now=now, fetch=fetch, batch_size=1)
    assert module.load_state(settings)['symbols']['X']['status'] == 'published'
    assert not module.refresh_listed_daily(settings, analytics, now=now, fetch=fetch, batch_size=1)


def test_one_failed_identity_does_not_block_peer_publication(governed):
    settings, analytics, fetch, written = prepare(governed)
    def changed(symbol, now):
        raw = json.loads(fetch(symbol, now))
        if symbol == 'URTH':
            raw['chart']['result'][0]['meta']['currency'] = 'CAD'
        return json.dumps(raw).encode()
    assert module.refresh_listed_daily(settings, analytics, now=datetime(2026, 8, 4, 22, tzinfo=UTC), fetch=changed)
    state = module.load_state(settings)['symbols']
    assert state['URTH']['status'] == 'quarantined'
    assert state['X']['status'] == 'published'
    assert all(s == 'X' for _, _, s, _ in written)


def test_equity_can_refresh_without_erasing_prior_conflicts(governed):
    settings, analytics, fetch, written = prepare(governed)
    root = settings.data_dir / 'original'
    old = json.loads((root/'audits/URTH.json').read_text())
    old.update(status='review', conflict_dates=42, volume_conflict_pairs=3)
    governed_refresh._write(root, 'audits/URTH.json', old)
    governed_refresh._write(root, 'manifest.json', {p.relative_to(root).as_posix():sha256(p)
        for p in root.rglob('*') if p.is_file() and p.name != 'manifest.json'})
    analytics.publish('governance/catalog', sha256(root/'manifest.json'), [], provenance={'root':str(root)})
    def equity(symbol, now):
        data = json.loads(fetch(symbol, now))
        data['chart']['result'][0]['meta']['instrumentType'] = 'EQUITY'
        return json.dumps(data).encode()
    assert module.refresh_listed_daily(settings, analytics, now=datetime(2026, 8, 4, 22, tzinfo=UTC), fetch=equity)
    latest = analytics.latest('governance/catalog')
    published = json.loads((module.Path(json.loads(latest['provenance'])['root'])/'audits/URTH.json').read_text())
    assert published['status'] == 'review'
    assert published['previous_audit']['conflict_dates'] == 42


def test_listed_refresh_preserves_admission_and_prior_review(governed):
    settings, analytics, fetch, _ = prepare(governed)
    root = settings.data_dir / 'original'
    audit = json.loads((root/'audits/URTH.json').read_text())
    admission = dict(symbol='URTH', name='URTH Example ETF', isin='TESTID',
        inception='2026-01-02', listing_date='2026-01-02', required_start='2026-01-02',
        captured_at='2026-08-03T22:00:00+00:00', issuer_sha256='original-evidence-hash')
    audit.update(status='review', research_recorder=admission, conflict_dates=42)
    governed_refresh._write(root, 'audits/URTH.json', audit)
    governed_refresh._write(root, 'manifest.json', {p.relative_to(root).as_posix():sha256(p)
        for p in root.rglob('*') if p.is_file() and p.name != 'manifest.json'})
    analytics.publish('governance/catalog', sha256(root/'manifest.json'), [], provenance={'root':str(root)})
    assert module.refresh_listed_daily(settings, analytics, now=datetime(2026,8,4,22,tzinfo=UTC), fetch=fetch)
    latest = analytics.latest('governance/catalog')
    published = json.loads((module.Path(json.loads(latest['provenance'])['root'])/'audits/URTH.json').read_text())
    assert published['research_recorder'] == admission
    assert published['status'] == 'review'
    assert published['previous_audit']['conflict_dates'] == 42


def test_transport_failure_retries_without_publishing_or_bypassing_audit(governed):
    settings, analytics, fetch, written = prepare(governed)
    now = datetime(2026, 8, 4, 22, tzinfo=UTC)
    original = analytics.latest('governance/catalog')['version']
    calls = []

    def unavailable(symbol, at):
        calls.append(symbol)
        raise module.ChartAcquisitionError('provider timed out', retryable=True)

    assert not module.refresh_listed_daily(settings, analytics, now=now, fetch=unavailable)
    assert analytics.latest('governance/catalog')['version'] == original
    assert not written
    receipt = module.load_state(settings)['symbols']['URTH']
    assert receipt['status'] == 'retry_pending'
    assert receipt['retry_at'] == (now + timedelta(minutes=15)).isoformat()
    assert not module.refresh_listed_daily(settings, analytics, now=now + timedelta(minutes=14), fetch=unavailable)
    assert len(calls) == 2

    def changed_identity(symbol, at):
        raw = json.loads(fetch(symbol, at))
        raw['chart']['result'][0]['meta']['currency'] = 'CAD'
        return json.dumps(raw).encode()

    retry = now + timedelta(minutes=15)
    assert not module.refresh_listed_daily(settings, analytics, now=retry, fetch=changed_identity)
    receipt = module.load_state(settings)['symbols']['URTH']
    assert receipt['status'] == 'quarantined'
    assert receipt['retry_at'] == (retry + timedelta(hours=6)).isoformat()
    assert analytics.latest('governance/catalog')['version'] == original


def test_permanent_acquisition_failure_keeps_long_cooldown(governed):
    settings, analytics, _, written = prepare(governed)
    now = datetime(2026, 8, 4, 22, tzinfo=UTC)

    def unavailable(symbol, at):
        raise module.ChartAcquisitionError('HTTP Error 404', retryable=False)

    assert not module.refresh_listed_daily(settings, analytics, now=now, fetch=unavailable)
    receipt = module.load_state(settings)['symbols']['URTH']
    assert receipt['status'] == 'quarantined'
    assert receipt['retry_at'] == (now + timedelta(hours=6)).isoformat()
    assert not written


def test_acquisition_budget_yields_to_calculations_and_resumes_queue(governed, monkeypatch):
    settings, analytics, fetch, _ = prepare(governed)
    now = datetime(2026, 8, 4, 22, tzinfo=UTC)
    clock = iter([0, 121])
    monkeypatch.setattr(module, 'monotonic', lambda: next(clock))
    assert module.refresh_listed_daily(settings, analytics, now=now, fetch=fetch)
    state = module.load_state(settings)['symbols']
    assert state['URTH']['status'] == 'published'
    assert 'X' not in state
    monkeypatch.setattr(module, 'monotonic', lambda: 0)
    assert module.refresh_listed_daily(settings, analytics, now=now, fetch=fetch)
    assert module.load_state(settings)['symbols']['X']['status'] == 'published'


def test_listed_daily_fetches_chunk_concurrently(governed):
    from threading import Barrier, Lock
    settings, analytics, fetch, written = governed
    settings = settings.model_copy(update={'governed_refresh_enabled': True})
    root = settings.data_dir / 'original'
    days, _ = governed_refresh.governed_sessions("2026-01-02", "2026-08-04")
    sorted_days = sorted(days)
    for sym in ('Y', 'Z'):
        rows = [dict(symbol=sym, trade_date=d, **{"adjusted_" + f: 100 + i * .1 for f in ("open", "high", "low", "close")},
                     raw_close=100 + i * .1, source_volume=1000) for i, d in enumerate(sorted_days[:-1])]
        governed_refresh._rows(root, f"bars/{sym}.jsonl.gz", rows)
        governed_refresh._write(root, f"audits/{sym}.json", dict(symbol=sym, name=sym + " Example ETF", status="audited_with_limitations"))
    catalog = [dict(symbol=s, name=s + ' Example ETF', rows=140, last='2026-08-03',
                    requested_cutoff='2026-08-03', status='review', listing_boundary={'date': '2026-01-02'})
               for s in ('URTH', 'X', 'Y', 'Z')]
    governed_refresh._write(root, 'catalog.json', catalog)
    governed_refresh._write(root, 'manifest.json', {p.relative_to(root).as_posix(): sha256(p)
        for p in root.rglob('*') if p.is_file() and p.name != 'manifest.json'})
    analytics.publish('governance/catalog', sha256(root / 'manifest.json'), [], provenance={'root': str(root)})

    barrier = Barrier(3)
    lock = Lock()
    active = 0
    peak = 0

    def concurrent_fetch(symbol, now):
        nonlocal active, peak
        if symbol != 'URTH':
            with lock:
                active += 1
                peak = max(peak, active)
            barrier.wait(timeout=5)
            with lock:
                active -= 1
        return fetch(symbol, now)

    now = datetime(2026, 8, 4, 22, tzinfo=UTC)
    assert module.refresh_listed_daily(settings, analytics, now=now, fetch=concurrent_fetch, fetch_workers=4)
    state = module.load_state(settings)['symbols']
    assert all(state[s]['status'] == 'published' for s in ('URTH', 'X', 'Y', 'Z'))
    assert peak == 3
    assert len(written) == 8


def test_repeated_identical_quarantine_backs_off_exponentially_up_to_168h_and_resets_on_new_error(governed):
    settings, analytics, _, _ = prepare(governed)
    now = datetime(2026, 8, 4, 22, tzinfo=UTC)
    current_error = 'HTTP Error 404'

    def failing(symbol, at):
        raise module.ChartAcquisitionError(current_error, retryable=False)

    # First quarantine -> 6h, streak 1
    assert not module.refresh_listed_daily(settings, analytics, now=now, fetch=failing)
    rec = module.load_state(settings)['symbols']['URTH']
    assert rec['status'] == 'quarantined'
    assert rec['quarantine_streak'] == 1
    assert rec['retry_at'] == (now + timedelta(hours=6)).isoformat()

    # Repeated identical errors -> 12h, 24h, 48h, 96h, 168h cap, 168h cap
    t = now + timedelta(hours=6)
    for expected_streak, expected_hours in [(2, 12), (3, 24), (4, 48), (5, 96), (6, 168), (7, 168)]:
        assert not module.refresh_listed_daily(settings, analytics, now=t, fetch=failing)
        rec = module.load_state(settings)['symbols']['URTH']
        assert rec['quarantine_streak'] == expected_streak
        assert rec['retry_at'] == (t + timedelta(hours=expected_hours)).isoformat()
        t = t + timedelta(hours=expected_hours)

    # Different quarantine error resets streak back to 1 (6h)
    current_error = 'HTTP Error 410'
    assert not module.refresh_listed_daily(settings, analytics, now=t, fetch=failing)
    rec = module.load_state(settings)['symbols']['URTH']
    assert rec['quarantine_streak'] == 1
    assert rec['error'] == 'HTTP Error 410'
    assert rec['retry_at'] == (t + timedelta(hours=6)).isoformat()
