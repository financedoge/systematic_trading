"""Diagnostic-only, single-threaded feature tracing/reuse. Never imported by app.

One scope is one target decision over an immutable worker input generation. Full
ordered windows of frozen PriceBar identities distinguish inputs; strong refs
prevent identity recycling. Different-but-equal bar objects deliberately miss.
No reuse crosses dates, input generations or provider implementations.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal, getcontext
from functools import wraps
import hashlib
import inspect
import sys
import time

from systematic_trading.domain.market import PriceBar


def freeze(value):
    if isinstance(value, Decimal):
        return ("Decimal", value.as_tuple())
    if isinstance(value, float):
        return ("float", value.hex())
    if isinstance(value, dict):
        return tuple((freeze(k), freeze(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    return value


def decimal_state():
    context = getcontext()
    return (context.prec, context.rounding, context.Emin, context.Emax, context.capitals,
            context.clamp, tuple(context.traps.items()), tuple(context.flags.items()))


class FeatureProbe:
    def __init__(self, mode, *, max_entries=512, max_bars=20000):
        self.mode = mode
        self.max_entries, self.max_bars = max_entries, max_bars
        self.rows = defaultdict(Counter)
        self.consumers = defaultdict(Counter)
        self.callers = defaultdict(Counter)
        self.sources = {}
        self.active = False
        self.consumer = "unknown"
        self.stack = []
        self.entries = {}
        self.bars = {}
        self.windows = {}
        self.max_live_entries = self.max_live_bars = self.max_scope_bytes = 0
        self.scopes = 0

    @contextmanager
    def decision(self, day):
        if self.active:
            raise RuntimeError("Nested diagnostic decision scopes are not supported")
        self.active, self.day = True, day
        self.entries, self.bars, self.windows = {}, {}, {}
        try:
            yield
        finally:
            self.max_live_entries = max(self.max_live_entries, len(self.entries))
            self.max_live_bars = max(self.max_live_bars, len(self.bars))
            if self.mode in ("trace", "verify"):
                self.max_scope_bytes = max(self.max_scope_bytes, self.retained_bytes())
            self.entries.clear()
            self.bars.clear()
            self.windows.clear()
            self.active = False
            self.scopes += 1

    def retained_bytes(self):
        seen = set()
        def size(value):
            if id(value) in seen or isinstance(value, PriceBar):
                return 0
            seen.add(id(value))
            total = sys.getsizeof(value)
            if isinstance(value, dict):
                total += sum(size(k) + size(v) for k, v in value.items())
            elif isinstance(value, (tuple, list)):
                total += sum(size(v) for v in value)
            return total
        return size(self.entries) + size(self.bars) + size(self.windows)

    def window(self, bars):
        # SignalContext supplies immutable tuples of frozen PriceBar objects.
        # Intern each tuple once in this scope; never intern a mutable list.
        immutable = type(bars) is tuple
        previous = self.windows.get(id(bars)) if immutable else None
        if previous is not None:
            return previous[1]
        ids = []
        for bar in bars:
            if type(bar) is not PriceBar:
                raise TypeError("Diagnostic identity reuse requires frozen PriceBar inputs")
            token = id(bar)
            self.bars[token] = bar
            ids.append(token)
        if len(self.bars) > self.max_bars:
            raise ValueError("Diagnostic scope exceeded its retained-bar bound")
        result = tuple(ids)
        if immutable and len(self.windows) < self.max_entries:
            self.windows[id(bars)] = bars, result
        return result

    def key(self, name, args, kwargs):
        if name == "technical":
            symbol, context = kwargs["symbol"], kwargs["context"]
            return (symbol, context.as_of, self.window(context.bars_by_symbol.get(symbol, ())),
                    freeze(kwargs.get("valuation_scores") or {}), freeze(kwargs.get("macro_scores") or {}))
        if name == "activity":
            adjusted, raw, spec = args
            return (tuple((s, self.window(rows)) for s, rows in adjusted.items()),
                    tuple((s, self.window(rows)) for s, rows in raw.items()), spec.model_dump_json())
        if name in ("trend_momentum", "trend_ratio"):
            symbol, context, *parameters = args
            return (symbol, context.as_of, self.window(context.bars_by_symbol.get(symbol, ())), tuple(parameters))
        return self.window(args[0]), freeze(kwargs)

    def wrap(self, name, function):
        self.sources[name] = dict(provider=function.__module__ + ":" + function.__qualname__,
                                 sha256=hashlib.sha256(inspect.getsource(function).encode()).hexdigest())
        @wraps(function)
        def call(*args, **kwargs):
            if not self.active:
                return function(*args, **kwargs)
            wrapper_start = time.perf_counter()
            row = self.rows[name]
            row["calls"] += 1
            self.consumers[name][self.consumer] += 1
            if self.mode == "trace":
                self.callers[name][sys._getframe(1).f_code.co_qualname] += 1
            key = (name, self.day, decimal_state(), self.key(name, args, kwargs))
            previous = self.entries.get(key)
            row["duplicates" if previous is not None else "unique"] += 1
            caching = self.mode != "trace"
            if previous is not None and caching and self.mode != "verify":
                value, flags = previous
                getcontext().flags = flags
                row["hits"] += 1
                result = deepcopy(value)
            else:
                self.stack.append(0.0)
                started = time.perf_counter()
                try:
                    result = function(*args, **kwargs)
                    flags = getcontext().flags.copy()
                finally:
                    elapsed = time.perf_counter() - started
                    child = self.stack.pop()
                    row["body_seconds"] += elapsed
                    row["exclusive_body_seconds"] += elapsed - child
                    if previous is not None:
                        row["duplicate_body_seconds"] += elapsed
                        row["duplicate_exclusive_seconds"] += elapsed - child
                row["executions"] += 1
                if previous is not None:
                    if freeze(result) != freeze(previous[0]) or flags != previous[1]:
                        raise AssertionError((name, self.day, "Repeated inputs produced different values/flags"))
                    row["verified_duplicates"] += 1
                elif len(self.entries) < self.max_entries:
                    self.entries[key] = deepcopy(result), flags
                else:
                    row["capacity_bypasses"] += 1
            if self.stack:
                self.stack[-1] += time.perf_counter() - wrapper_start
            return result
        return call

    @contextmanager
    def installed(self):
        from systematic_trading.backtest import stored
        from systematic_trading.research import candidate_pool
        from systematic_trading.signals import decision_tree, library, trend

        patches = []
        def patch(module, name, replacement):
            patches.append((module, name, getattr(module, name)))
            setattr(module, name, replacement)
        if self.mode != "baseline":
            wrapped = self.wrap("technical", library.compute_signal_features)
            patch(library, "compute_signal_features", wrapped)
            patch(decision_tree, "compute_signal_features", wrapped)
        if self.mode in ("trace", "shared", "verify"):
            for module, attr, name in [
                (candidate_pool, "audited_activity_features", "activity"),
                (trend, "_volatility_ratio", "trend_ratio"),
                (stored, "realized_volatility_from_bars", "base_volatility"),
            ]:
                patch(module, attr, self.wrap(name, getattr(module, attr)))
        if self.mode == "trace":
            for module, attr, name in [(trend, "_momentum", "trend_momentum"),
                                       (library, "_realized_volatility", "library_volatility"),
                                       (trend, "_realized_volatility", "trend_volatility")]:
                patch(module, attr, self.wrap(name, getattr(module, attr)))
        original = stored._target_schedule
        @wraps(original)
        def schedule(**kwargs):
            frame = sys._getframe(1)
            definition = frame.f_locals.get("definition")
            old = self.consumer
            self.consumer = definition.key if definition is not None else kwargs["sleeve_name"]
            try:
                return original(**kwargs)
            finally:
                self.consumer = old
        patch(stored, "_target_schedule", schedule)
        try:
            yield
        finally:
            for module, name, original in reversed(patches):
                setattr(module, name, original)

    def report(self):
        return dict(functions={name: dict(row, consumers=dict(self.consumers[name]),
                                         callers=dict(self.callers[name])) for name, row in self.rows.items()},
                    source_contracts=self.sources, decision_scopes=self.scopes,
                    max_live_entries=self.max_live_entries, max_live_bar_references=self.max_live_bars,
                    max_retained_bytes_excluding_bar_data=self.max_scope_bytes,
                    final_entries=len(self.entries), final_bar_references=len(self.bars))
