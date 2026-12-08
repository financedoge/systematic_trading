"""Finite SOTA budget/holding study; app accounting, no runtime registrations."""
from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from typing import Any

import numpy as np

from sota_budget_core import allocate, drift_budget, momentum_mask, rebuild_due
from systematic_trading.backtest.accounting import CashLedger, FxConverter, quantize_money
from systematic_trading.backtest.engine import DailyBacktestEngine
from systematic_trading.domain.execution import OrderRequest
from systematic_trading.domain.portfolio import AllocationTarget, CashBalance
from systematic_trading.research.momentum_replay import usd_instruments


class Study:
    """Replay immutable close signals with independently delayed executions.

    Required input arrays are days, symbols, open and close; all price arrays
    align to days x symbols. Tape rows are keyed by their next-open session and
    contain known_through plus either weights or the app's targets list. Monthly
    is the exact parent decision dictionary. No nearest signal fallback occurs.

    Shadow ownership begins at the adoption close and drifts close-to-close,
    including during a delayed actual entry. This is an ideal *virtual* book;
    actual holdings earn next-open fills and pay all costs separately.
    """

    def __init__(self, inputs, monthly, tape, recipe, start="2016-01-04", *, initial_cash=1_000_000):
        self.a = dict(inputs)
        self.days = [str(x) for x in self.a["days"]]
        self.symbols = [str(x) for x in self.a["symbols"]]
        if not self.days or self.days != sorted(set(self.days)) or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("Unique ordered sessions and unique symbols required")
        self.index = {s: j for j, s in enumerate(self.symbols)}
        self.day_index = {d: t for t, d in enumerate(self.days)}
        self.start = self.day_index[start]
        if self.start < 64:
            raise ValueError("Study requires 64 warmup closes before first execution")
        shape = (len(self.days), len(self.symbols))
        for field in ("open", "close"):
            values = np.asarray(self.a[field], dtype=float)
            if values.shape != shape or not np.isfinite(values).all() or (values <= 0).any():
                raise ValueError("Unsupported or misaligned " + field + " prices")
            self.a[field] = values
        self.initial_cash = D(str(initial_cash))
        if not self.initial_cash.is_finite() or self.initial_cash <= 0:
            raise ValueError("Positive initial cash required")
        self.monthly, self.tape, self.recipe = monthly, tape, recipe
        instruments = usd_instruments(recipe)
        if not set(self.symbols) <= set(instruments):
            raise ValueError("Declared universe missing from frozen instrument recipe")
        self.members = {s: instruments[s] for s in self.symbols}
        self.converter = FxConverter({"USD": D(1)})
        self.prices = {f: [{s: quantize_money(D(str(self.a[f][t, j])))
                           for j, s in enumerate(self.symbols)} for t in range(len(self.days))]
                       for f in ("open", "close")}
        self._allocations: dict[tuple[str, int], tuple[np.ndarray, dict[str, Any], dict[str, str]]] = {}
        self._gates: dict[tuple[str, int], np.ndarray] = {}

    def _weights(self, row):
        if "weights" in row:
            weights = {s: str(w) for s, w in row["weights"].items()}
        else:
            targets = row["targets"]
            weights = {x["symbol"]: str(x["target_weight"]) for x in targets}
            if len(weights) != len(targets):
                raise ValueError("Duplicate target symbol")
        if set(weights) != set(self.symbols):
            raise ValueError("Full parent target universe required; no silent zero fill")
        decimal = {s: D(w) for s, w in weights.items()}
        if any(not w.is_finite() or w < 0 or w > D(".45") for w in decimal.values()) or sum(decimal.values()) > 1:
            raise ValueError("Invalid capped long-only parent target")
        return weights

    def _signal(self, t):
        nextday = self.days[t + 1] if t + 1 < len(self.days) else None
        if nextday is None:
            following = [d for d, row in self.tape.items() if row.get("known_through") == self.days[t] and d > self.days[t]]
            if len(following) != 1:
                raise ValueError("Exact terminal next-session signal required")
            nextday = following[0]
        row = self.tape.get(nextday)
        if row is None or row.get("known_through") != self.days[t] or nextday <= self.days[t]:
            raise ValueError("Missing or noncausal target tape at " + self.days[t])
        if row.get("signal_session", nextday) != nextday:
            raise ValueError("Signal session and target key disagree")
        return nextday, row

    def _allocation(self, t, method, row):
        key = (method, t)
        if key not in self._allocations:
            original = self._weights(row)
            parent = np.array([float(original[s]) for s in self.symbols])
            weights, diagnostics = allocate(parent, self.a["close"][:t + 1], method)
            strings = original if method == "parent" else {s: str(weights[j]) for j, s in enumerate(self.symbols)}
            full = np.append(weights, max(0., 1. - weights.sum()))
            self._allocations[key] = full, diagnostics, strings
        return self._allocations[key]

    def _gate(self, t, gate):
        key = (gate, t)
        if key not in self._gates:
            exemption = ("IEF", "TLT") if gate == "treasury_exempt" else ()
            self._gates[key] = momentum_mask(self.symbols, self.a["close"][:t + 1], exemption)
        return self._gates[key]

    def run(self, method="parent", holding="scheduled", timing="monthly", gate="treasury_exempt",
            cost=5, delay=0, until=None, removed=()):
        """Generate one continuous account; no state resets at calendar folds."""
        if method not in ("parent", "erc") or holding not in ("scheduled", "latch", "restore"):
            raise ValueError("Unregistered method or holding policy")
        if gate not in ("treasury_exempt", "uniform") or delay not in (0, 1):
            raise ValueError("Unregistered gate or delay")
        removed = frozenset(removed)
        if not removed <= set(self.symbols):
            raise ValueError("Winner-withholding symbols must belong to the declared universe")
        threshold = None if timing in ("monthly", "fixed21") else float(timing)
        if threshold is not None and threshold not in (.10, .20):
            raise ValueError("Unregistered rebuilding threshold")
        cost_rate = D(str(cost)) / 10000
        if not cost_rate.is_finite() or cost_rate < 0 or cost_rate >= 1:
            raise ValueError("Invalid transaction cost")
        end = len(self.days) if until is None else int(np.searchsorted(self.days, until, side="right"))
        if end <= self.start:
            raise ValueError("No evaluation sessions")
        engine = DailyBacktestEngine()
        ledger = CashLedger([CashBalance(currency="USD", amount=self.initial_cash)])
        positions = {}
        planned = {}
        paths, fills, events, audits, schedule = [], [], [], [], {}
        previous_nav, previous_close = self.initial_cash, self.prices["close"][self.start - 1]
        shadow, anchor, previous_allowed = None, None, None
        cumulative = np.zeros(len(self.symbols))
        for t in range(self.start - 1, end):
            day = self.days[t]
            closing, opening = self.prices["close"][t], self.prices["open"][t]
            before = {s: p.quantity for s, p in positions.items()}
            contribution = np.zeros(len(self.symbols))
            fee_today, turnover = 0., 0.
            if t >= self.start:
                for s, quantity in before.items():
                    contribution[self.index[s]] = float(quantity * (closing[s] - previous_close[s]))
            row = planned.pop(t, None)
            executed = None
            if row is not None:
                # Frozen signal reference, not the close immediately preceding
                # a delayed execution. Account quantities/cash are execution state.
                reference = self.prices["close"][row["known_index"]]
                cash_before = ledger.total_in_cnh(self.converter)
                nav_ref = quantize_money(cash_before + sum(p.quantity * reference[s] for s, p in positions.items()))
                for s, position in positions.items():
                    position.market_price = reference[s]
                orders = []
                exits, restorations = [], []
                if row["rebuild"]:
                    targets = [AllocationTarget(symbol=s, target_weight=D(row["weights"][s]),
                               sleeve="sota-budget-research", rationale="Frozen budget rebuild") for s in self.symbols]
                    orders = engine._proposal_builder.build(as_of=date.fromisoformat(row["known"]),
                        intended_trade_date=date.fromisoformat(day), sleeve="sota-budget-research",
                        positions=list(positions.values()), cash=ledger.snapshot(), instruments=self.members,
                        prices=reference, fx_to_cnh={"USD": D(1)}, targets=targets).orders
                elif holding != "scheduled":
                    for j, s in enumerate(self.symbols):
                        if not row["allowed"][j] and s in positions:
                            quantity = positions[s].quantity
                            orders.append(OrderRequest(symbol=s, side="sell", quantity=quantity, currency="USD",
                                reference_price=reference[s], order_type="market", notional_cnh=quantity * reference[s],
                                rationale="Nonpositive 20-session momentum exit"))
                            exits.append(s)
                        elif holding == "restore" and row["restore"][j] and s not in positions and s not in removed:
                            weight = min(.45, row["virtual_budget"][j])
                            quantity = int(quantize_money(nav_ref * D(str(weight))) / reference[s])
                            if quantity:
                                orders.append(OrderRequest(symbol=s, side="buy", quantity=quantity, currency="USD",
                                    reference_price=reference[s], order_type="market", notional_cnh=quantity * reference[s],
                                    rationale="Positive momentum restores retained virtual budget"))
                                restorations.append(s)
                if orders or row["rebuild"]:
                    desired = {s: p.quantity for s, p in positions.items()}
                    for order in orders:
                        desired[order.symbol] = desired.get(order.symbol, 0) + (order.quantity if order.side.value == "buy" else -order.quantity)
                    open_nav = cash_before + sum(p.quantity * opening[s] for s, p in positions.items())
                    engine._apply_orders(orders=orders, positions=positions, ledger=ledger, instruments=self.members,
                        converter=self.converter, execution_prices=opening, transaction_cost_rate=cost_rate)
                    after = {s: p.quantity for s, p in positions.items()}
                    for s in sorted(set(before) | set(after)):
                        quantity = after.get(s, 0) - before.get(s, 0)
                        if not quantity:
                            continue
                        notional = quantize_money(abs(quantity) * opening[s])
                        fee = quantize_money(notional * cost_rate)
                        reason = "rebuild" if row["rebuild"] else "exit" if quantity < 0 else "restore"
                        fills.append(dict(date=day, known_through=row["known"], symbol=s, quantity=quantity,
                                          price=str(opening[s]), fee=str(fee), reason=reason))
                        fee_today += float(fee)
                        turnover += float(notional / open_nav)
                        signed_notional = notional * (1 if quantity > 0 else -1)
                        contribution[self.index[s]] += float(quantity * closing[s] - signed_notional - fee)
                    if holding != "scheduled" and not row["rebuild"]:
                        for s in set(before) - set(exits):
                            if after.get(s, 0) != before[s]:
                                raise ValueError("Off-rebuild survivor was resized")
                    executed = dict(known_through=row["known"], kind="rebuild" if row["rebuild"] else "gate",
                        desired=desired, nav_reference=str(nav_ref), reference={s: str(v) for s, v in reference.items()},
                        exits=exits, restorations=restorations)
                    schedule[day] = executed
            cash = ledger.total_in_cnh(self.converter)
            nav = quantize_money(cash + sum(p.quantity * closing[s] for s, p in positions.items()))
            if cash < 0 or nav <= 0:
                raise ValueError("Unlevered account invariant failed")
            if t >= self.start:
                if abs(float(nav - previous_nav) - contribution.sum()) > .03:
                    raise ValueError("Daily contribution/cash reconciliation failed " + day)
                cumulative += contribution
                paths.append(dict(date=day, nav=float(nav), cash=float(cash), fees=fee_today,
                    turnover=turnover, exposure=float((nav - cash) / nav), contribution=contribution.tolist()))
                previous_nav, previous_close = nav, closing

            nextday, signal = self._signal(t)
            if nextday in self.monthly:
                parent_monthly = self.monthly[nextday]
                if parent_monthly.get("known_through") != day or self._weights(signal) != self._weights(parent_monthly):
                    raise ValueError("Daily and exact monthly parent target mismatch")
                signal = parent_monthly  # Preserve the exact original decimal strings.
            latest, diagnostics, strings = self._allocation(t, method, signal)
            if shadow is not None:
                shadow = drift_budget(shadow, self.a["close"][t] / self.a["close"][t - 1] - 1)
            allowed = self._gate(t, gate)
            periodic = ((t + 1 - self.start) % 21 == 0) if timing == "fixed21" else nextday in self.monthly
            do_rebuild = rebuild_due(nextday, [nextday] if periodic else [], latest, anchor, threshold)
            distance = None if anchor is None else float(np.abs(latest - anchor).sum())
            if do_rebuild:
                shadow, anchor = latest.copy(), latest.copy()
            restoration = (np.zeros(len(self.symbols), dtype=bool) if previous_allowed is None
                           else (~previous_allowed & allowed & (shadow[:-1] > 0)))
            actual_weights = {s: strings[s] if s not in removed and (holding == "scheduled" or allowed[j]) else "0"
                              for j, s in enumerate(self.symbols)} if do_rebuild else None
            plan = dict(known=day, known_index=t, signal_session=nextday, due=t + 1 + delay,
                rebuild=do_rebuild, weights=actual_weights, virtual_budget=shadow.tolist(),
                allowed=allowed.tolist(), restore=restoration.tolist())
            if plan["due"] in planned:
                raise ValueError("Execution plan collision; do not overwrite queued signals")
            planned[plan["due"]] = plan
            if do_rebuild:
                events.append(dict(date=day, execution_session=nextday, kind="rebuild", distance=distance,
                    latest=latest.tolist(), virtual_budget=shadow.tolist(), allocation=diagnostics))
            previous_allowed = allowed.copy()
            if t >= self.start:
                audits.append(dict(date=day, quantities={s: p.quantity for s, p in positions.items()},
                    virtual_budget=shadow.tolist(), adopted_budget=anchor.tolist(), allowed=allowed.tolist(),
                    momentum=(self.a["close"][t] / self.a["close"][t - 20] - 1).tolist(),
                    rebuild=do_rebuild, restore_signal=restoration.tolist(), executed=executed))
        if abs(cumulative.sum() - (paths[-1]["nav"] - float(self.initial_cash))) > .10:
            raise ValueError("Full contribution reconciliation failed")
        return dict(paths=paths, fills=fills, events=events, audit=audits, schedule=schedule,
            pending=[planned[t] for t in sorted(planned)], policy=f"{method}-{holding}-{timing}-{gate}",
            method=method, holding=holding, timing=timing, gate=gate, cost=cost, delay=delay,
            initial_cash=float(self.initial_cash), symbols=self.symbols, removed=sorted(removed))
