"""Read pinned governance artifacts without substituting unsupported price bases."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
from threading import RLock
from typing import Mapping

import numpy as np

from systematic_trading.lean.contracts import sha256
from systematic_trading.research.constituent_signals import WINDOW, cohort_features
from systematic_trading.research.sector_hhi import causal_ema


class GovernedInputs:
    def __init__(self, root: Path, batch: str):
        self.root = root
        if sha256(root / 'manifest.json') != batch:
            raise ValueError('Governed batch manifest mismatch')
        self.batch = batch
        self.manifest = json.loads((root / 'manifest.json').read_text(encoding='utf8'))
        self.used = {}
        self._lock = RLock()
        self._checked_paths: dict[str, tuple[Path, str]] = {}
        self._audit_cache: dict[str, tuple[str, dict]] = {}
        self._full_rows_cache: dict[str, tuple[str, list[dict]]] = {}
        self.parent = None
        if 'parent.json' in self.manifest:
            parent = json.loads(self.checked('parent.json').read_text(encoding='utf8'))
            if parent['batch'] == batch:
                raise ValueError('Cyclic governed parent')
            self.parent = GovernedInputs(Path(parent['root']), parent['batch'])

    def fork(self) -> GovernedInputs:
        """Create a lightweight thread-local view sharing decoded caches with isolated ``used`` tracking."""
        clone = GovernedInputs.__new__(GovernedInputs)
        clone.root = self.root
        clone.batch = self.batch
        clone.manifest = self.manifest
        clone.used = {k: v for k, v in self.used.items() if k.endswith('parent.json')}
        clone._lock = self._lock
        clone._checked_paths = self._checked_paths
        clone._audit_cache = self._audit_cache
        clone._full_rows_cache = self._full_rows_cache
        clone.parent = self.parent.fork() if self.parent is not None else None
        return clone

    def _has_relative(self, relative: str) -> bool:
        if relative in self.manifest:
            return True
        if self.parent is not None:
            return self.parent._has_relative(relative)
        return False

    def checked(self, relative):
        if relative not in self.manifest and self.parent is not None:
            path = self.parent.checked(relative)
            key = relative if relative in self.parent.used else 'parent/' + relative
            self.used['parent/' + relative] = self.parent.used[key]
            return path
        path = self.root / relative
        if relative not in self.manifest or sha256(path) != self.manifest[relative]:
            raise ValueError('Changed or unmanifested governed input: ' + relative)
        digest_val = self.manifest[relative]
        self.used[relative] = digest_val
        with self._lock:
            self._checked_paths[relative] = (path, digest_val)
        return path

    def audit(self, symbol):
        rel = f'audits/{symbol}.json'
        path = self.checked(rel)
        digest_val = self.used.get(rel) or self.used.get('parent/' + rel)
        with self._lock:
            cached = self._audit_cache.get(symbol)
        if cached is not None and cached[0] == digest_val:
            return dict(cached[1])
        parsed = json.loads(path.read_text(encoding='utf8'))
        with self._lock:
            self._audit_cache[symbol] = (digest_val, parsed)
        return dict(parsed)

    def rows(self, symbol, start, end):
        rel = f'bars/{symbol}.jsonl.gz'
        path = self.checked(rel)
        digest_val = self.used.get(rel) or self.used.get('parent/' + rel)
        with self._lock:
            cached = self._full_rows_cache.get(symbol)
        if cached is not None and cached[0] == digest_val:
            full_rows = cached[1]
        else:
            with gzip.open(path, 'rt', encoding='utf8') as stream:
                full_rows = [json.loads(line) for line in stream]
            dates = [r['trade_date'] for r in full_rows]
            if dates != sorted(set(dates)):
                raise ValueError('Duplicate or unsorted governed dates: ' + symbol)
            with self._lock:
                self._full_rows_cache[symbol] = (digest_val, full_rows)
        return [r for r in full_rows if start <= r['trade_date'] <= end]

    def prefetch(self, symbols, *, audits: bool = False, max_workers: int | None = None) -> None:
        """Concurrently verify, decompress, and cache requested symbols before sequential family loads."""
        with self._lock:
            todo = [
                sym for sym in dict.fromkeys(symbols)
                if (self._has_relative(f'bars/{sym}.jsonl.gz') and sym not in self._full_rows_cache)
                or (audits and self._has_relative(f'audits/{sym}.json') and sym not in self._audit_cache)
            ]
        if not todo:
            return
        workers = min(max_workers or 8, os.cpu_count() or 1, len(todo))
        def _load(sym: str) -> None:
            local = self.fork()
            if local._has_relative(f'bars/{sym}.jsonl.gz'):
                local.rows(sym, '1900-01-01', '9999-12-31')
            if audits and local._has_relative(f'audits/{sym}.json'):
                local.audit(sym)
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='governed-prefetch') as pool:
                list(pool.map(_load, todo))
        else:
            for sym in todo:
                _load(sym)


def verify_used_files(root: Path, batch: str, used_files: Mapping[str, str], *, max_workers: int = 8) -> None:
    """Cryptographically re-verify a recorded set of governed files in parallel without gunzipping rows."""
    checker = GovernedInputs(root, batch)
    items = sorted(used_files.items())
    if not items:
        return

    def _check_one(item: tuple[str, str]) -> None:
        recorded_key, expected_digest = item
        rel = recorded_key
        while rel.startswith('parent/'):
            rel = rel[len('parent/'):]
        local = checker.fork()
        local.checked(rel)
        if local.used.get(recorded_key) != expected_digest:
            raise ValueError('Governed input changed or provenance mismatch: ' + recorded_key)

    workers = min(max_workers, os.cpu_count() or 1, len(items))
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='governed-verify') as pool:
            list(pool.map(_check_one, items))
    else:
        for item in items:
            _check_one(item)


def etf_bar(row):
    """Keep the prior strategy's adjusted-price/split-adjusted-volume convention."""
    fields = {key: row['adjusted_' + key] for key in ('open', 'high', 'low', 'close')}
    if any(v is None or not np.isfinite(v) or v <= 0 for v in fields.values()):
        raise ValueError('Unsupported adjusted ETF bar')
    volume = row['source_volume']
    if volume is None or not np.isfinite(volume) or volume <= 0:
        raise ValueError('Unsupported ETF source volume')
    return dict(trade_date=row['trade_date'], **{k: str(v) for k, v in fields.items()}, volume=int(volume))


def diagnostic_features(close, volume, adjusted, sectors, weights, accepted):
    """Backward-only same-cohort HHI stencils, with genuine raw dollar activity."""
    out = cohort_features(close, volume, adjusted, sectors, weights, accepted)
    valid = (np.isfinite(close) & (close > 0) & np.isfinite(volume) & (volume >= 0)
             & np.isfinite(adjusted) & (adjusted > 0)).all(axis=0) & accepted
    if out['values'] is None:
        return out, valid
    for label, activity in [('dollar', close[:, valid] * volume[:, valid]), ('shares', volume[:, valid])]:
        totals = np.column_stack([activity[:, sectors[valid] == i].sum(axis=1) for i in range(11)])
        total = totals.sum(axis=1)
        if np.any(total <= 0):
            raise ValueError('No observed sector activity')
        hhi = ((totals / total[:, None]) ** 2).sum(axis=1)
        smooth = causal_ema(hhi, 10)
        out['values'].update({label+'_hhi': float(hhi[-1]), label+'_d1': float(hhi[-1]-hhi[-2]),
            label+'_d2': float(hhi[-1]-2*hhi[-2]+hhi[-3]), label+'_ema': float(smooth[-1]),
            label+'_ema_d1': float((smooth[-1]-smooth[-11])/10),
            label+'_ema_d2': float((smooth[-1]-2*smooth[-11]+smooth[-21])/100)})
    return out, valid


def fixed_cohort_return(initial, final, weights, selected):
    """No forward survivor reweighting: missing any selected endpoint invalidates the label."""
    if not selected.any():
        return None
    a, b, w = initial[selected], final[selected], weights[selected]
    if not (np.isfinite(a).all() and np.isfinite(b).all() and (a > 0).all() and (b > 0).all()):
        return None
    return float(np.average(b/a-1, weights=w))


def complete_windows(values):
    valid = np.isfinite(values) & (values > 0)
    counts = np.vstack([np.zeros((1, values.shape[1]), dtype=int), valid.cumsum(axis=0)])
    out = np.zeros_like(valid)
    out[WINDOW-1:] = counts[WINDOW:] - counts[:-WINDOW] == WINDOW
    return out
