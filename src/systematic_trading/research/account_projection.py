"""Bounded serving views over immutable account captures; audit history stays intact."""
import json
from pathlib import Path

from systematic_trading.market_data.analytics_store import digest, encode

CONTRACT = 1


def capture_metadata(path, payload, version):
    from systematic_trading.web.api import _snapshot_capture_time, _account_snapshot_date, NY, utc
    from systematic_trading.live.sota import LiveAccountSnapshotInput
    result = dict(path=str(path), version=version)
    try:
        snapshot = LiveAccountSnapshotInput.model_validate(payload)
        as_of = snapshot.as_of or _account_snapshot_date(path)
        result.update(as_of=str(as_of) if as_of else None,
                      captured_at=_snapshot_capture_time(path, snapshot).isoformat(),
                      funded=any(p.quantity > 0 for p in snapshot.positions),
                      backdated=bool(as_of and snapshot.captured_at is not None
                                     and utc(snapshot.captured_at).astimezone(NY).date() != as_of))
    except (ValueError, TypeError) as exc:
        result['error'] = str(exc)
    return result


def selected_names(entries):
    valid = [(name, item) for name, item in entries.items() if 'error' not in item]
    latest = max(valid, key=lambda pair: (pair[1]['as_of'] or '', pair[1]['captured_at'], pair[0]), default=None)
    daily, funded = {}, {}
    for name, item in sorted(valid, key=lambda pair: (pair[1]['captured_at'], pair[0])):
        if item['as_of'] and not item['backdated']:
            daily[item['as_of']] = name
            # Preserve tracking start even if the day's last capture is all cash.
            if item['funded']:
                funded[item['as_of']] = name
    return latest[0] if latest else None, sorted(set(daily.values()) | set(funded.values()))


def documents(entries):
    latest, daily = selected_names(entries)
    values = {}
    for name in set(daily) | ({latest} if latest else set()):
        item = entries[name]
        raw = Path(item['path']).read_bytes()
        if digest(raw) != item['version']:
            raise ValueError('Account projection source hash changed: ' + name)
        values[name] = dict(path=item['path'], snapshot=json.loads(raw.decode('utf-8-sig')))
    selection = dict(contract=CONTRACT, snapshots=[values[name] for name in daily],
                     backdated=[name for name, item in sorted(entries.items(), key=lambda p: (p[1].get('captured_at', ''), p[0]))
                                if item.get('backdated')],
                     warnings=[f"Could not read analytical account snapshot {name}: {item['error']}"
                               if 'error' in item else f"Could not infer account snapshot date for {item['path']}."
                               for name, item in entries.items() if 'error' in item or not item.get('as_of')])
    return [dict(point_key=key, media_type='application/json', payload=encode(value)) for key, value in (
        ('capture-index', dict(contract=CONTRACT, entries=entries)),
        ('daily', selection), ('latest', dict(contract=CONTRACT, snapshot=values.get(latest))))]
