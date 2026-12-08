"""Bounded reuse of pure features within one verified input/decision scope.

No global cache or data access. Only exact frozen PriceBar windows are reusable;
unsupported input shapes and exhausted budgets take the original calculation.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import date
from decimal import Decimal, getcontext
import os
import sys
from threading import get_ident
from typing import Callable, TypeVar

from systematic_trading.domain.market import PriceBar

T = TypeVar("T")
_SIGNALS = tuple(getcontext().flags)


class _Uncacheable(Exception):
    pass


def _parameters(value, budget=None):
    budget = [512] if budget is None else budget
    budget[0] -= 1
    if budget[0] < 0:
        raise _Uncacheable
    if value is None:
        return None
    if type(value) in (str, int, bool):
        if isinstance(value, str) and len(value) > 4096:
            raise _Uncacheable
        return type(value), value
    if type(value) is float:
        return float, value.hex()
    if type(value) is Decimal:
        return Decimal, value.as_tuple()
    if isinstance(value, Mapping):
        return tuple((_parameters(k, budget), _parameters(v, budget)) for k, v in value.items())
    if isinstance(value, (tuple, list)):
        return tuple(_parameters(item, budget) for item in value)
    raise _Uncacheable


def _decimal_key(context):
    return (context.prec, context.rounding, context.Emin, context.Emax, context.capitals,
            context.clamp, tuple(context.traps[s] for s in _SIGNALS), tuple(context.flags[s] for s in _SIGNALS))


def _size(value, seen=None, budget=None):
    """Conservative shallow-container accounting; reject large result structures."""
    seen = set() if seen is None else seen
    budget = [4096] if budget is None else budget
    if id(value) in seen:
        return 0
    seen.add(id(value))
    budget[0] -= 1
    if budget[0] < 0:
        raise _Uncacheable
    total = sys.getsizeof(value)
    if isinstance(value, dict):
        total += sum(_size(k, seen, budget) + _size(v, seen, budget) for k, v in value.items())
    elif isinstance(value, (tuple, list)):
        total += sum(_size(item, seen, budget) for item in value)
    return total


class FeatureWorkspace:
    """Single-use, single-thread decision workspace; never retain it on a service."""

    def __init__(self, *, as_of: date, input_identity: str, max_results: int = 128,
                 max_bars: int = 20000, max_window_items: int = 30000,
                 max_sequence_items: int = 50000, max_result_bytes: int = 512 * 1024):
        if not input_identity or any(v < 0 for v in (max_results, max_bars, max_window_items,
                                                   max_sequence_items, max_result_bytes)):
            raise ValueError("Workspace requires an input identity and nonnegative budgets")
        self._as_of, self._input_identity = as_of, input_identity
        self._limits = max_results, max_bars, max_window_items, max_sequence_items, max_result_bytes
        self._results, self._bars, self._windows, self._sequences = {}, {}, {}, {}
        self._window_items = self._sequence_items = self._result_bytes = 0
        self._owner = None
        self._closed = False
        self.hits = self.misses = self.bypasses = 0
        self.peak_results = self.peak_bars = self.peak_result_bytes = 0

    @property
    def as_of(self):
        return self._as_of

    @property
    def input_identity(self):
        return self._input_identity

    def __enter__(self):
        if self._owner is not None or self._closed:
            raise RuntimeError("Feature workspace cannot be reused or nested")
        self._owner = (os.getpid(), get_ident())
        return self

    def __exit__(self, *_):
        self._results.clear()
        self._bars.clear()
        self._windows.clear()
        self._sequences.clear()
        self._window_items = self._sequence_items = self._result_bytes = 0
        self._owner = None
        self._closed = True

    def _check_scope(self, as_of):
        if self._closed or self._owner != (os.getpid(), get_ident()):
            raise RuntimeError("Feature workspace must be used in its owning thread/scope")
        if as_of != self.as_of:
            raise ValueError("Feature workspace belongs to a different decision date")

    def _window(self, bars):
        if type(bars) not in (tuple, list) or len(bars) > 2048:
            raise _Uncacheable
        immutable = type(bars) is tuple
        previous = self._sequences.get(id(bars)) if immutable else None
        if previous is not None:
            return previous[1]
        if any(type(bar) is not PriceBar for bar in bars):
            raise _Uncacheable
        identities = tuple(id(bar) for bar in bars)
        token = self._windows.get(identities)
        if token is None:
            additions = {id(bar): bar for bar in bars if id(bar) not in self._bars}
            if (len(self._windows) >= 256 or len(self._bars) + len(additions) > self._limits[1]
                    or self._window_items + len(bars) > self._limits[2]):
                raise _Uncacheable
            token = len(self._windows)
            self._windows[identities] = token
            self._bars.update(additions)  # Prevent identity recycling for this entire scope.
            self._window_items += len(bars)
            self.peak_bars = max(self.peak_bars, len(self._bars))
        if (immutable and len(self._sequences) < 256
                and self._sequence_items + len(bars) <= self._limits[3]):
            self._sequences[id(bars)] = bars, token
            self._sequence_items += len(bars)
        return token

    def get(self, *, provider: Callable, as_of: date, windows: Sequence[Sequence[PriceBar]],
            parameters, calculate: Callable[[], T]) -> T:
        self._check_scope(as_of)
        context = getcontext()
        try:
            if len(windows) > 64 or self._limits[0] == 0:
                raise _Uncacheable
            key = (provider, _decimal_key(context), _parameters(parameters),
                   tuple(self._window(rows) for rows in windows))
        except _Uncacheable:
            self.bypasses += 1
            return calculate()
        if key in self._results:
            value, flags = self._results[key]
            for signal, flag in zip(_SIGNALS, flags, strict=True):
                context.flags[signal] = flag
            self.hits += 1
            return deepcopy(value)
        self.misses += 1
        result = calculate()  # Exceptions are never cached.
        flags = tuple(context.flags[signal] for signal in _SIGNALS)
        try:
            size = _size((key, result, flags))
            if (len(self._results) >= self._limits[0] or size > 65536
                    or self._result_bytes + size > self._limits[4]):
                raise _Uncacheable
            self._results[key] = deepcopy(result), flags
            self._result_bytes += size
            self.peak_results = max(self.peak_results, len(self._results))
            self.peak_result_bytes = max(self.peak_result_bytes, self._result_bytes)
        except _Uncacheable:
            self.bypasses += 1
        return result

    def stats(self):
        return dict(hits=self.hits, misses=self.misses, bypasses=self.bypasses,
                    peak_results=self.peak_results, peak_bar_references=self.peak_bars,
                    peak_result_bytes=self.peak_result_bytes, retained_results=len(self._results),
                    retained_bar_references=len(self._bars), retained_windows=len(self._windows),
                    retained_sequences=len(self._sequences), closed=self._closed)
