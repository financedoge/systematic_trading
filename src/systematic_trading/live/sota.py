from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Sequence

from pydantic import BaseModel, Field

from systematic_trading.data.analytics import realized_volatility_from_bars
from systematic_trading.domain.enums import Currency, OrderEnvironment, OrderType
from systematic_trading.domain.execution import TradeProposal
from systematic_trading.domain.market import Instrument, PriceBar
from systematic_trading.domain.portfolio import AllocationTarget, CashBalance, PortfolioPosition
from systematic_trading.execution.broker import InteractiveBrokersAdapter
from systematic_trading.execution.window import attach_execution_deadline
from systematic_trading.live.trading_calendar import next_us_trading_day
from systematic_trading.portfolio.beta import BetaInstrumentState, RiskParityBetaSleeve
from systematic_trading.portfolio.proposals import RebalanceProposalBuilder
from systematic_trading.research import current_sota_definition, instruments_for_definition, instantiate_overlays
from systematic_trading.signals.base import SignalContext, TargetOverlay
from systematic_trading.storage.interfaces import TradingStore


class AccountPositionInput(BaseModel):
    symbol: str
    quantity: int = Field(ge=0)
    average_cost: Decimal = Field(default=Decimal("0"), ge=0)
    currency: Currency = Currency.USD


class LiveAccountSnapshotInput(BaseModel):
    observation_kind: str = "legacy"
    as_of: date | None = None
    captured_at: datetime | None = None
    cash: list[CashBalance] = Field(default_factory=list)
    positions: list[AccountPositionInput] = Field(default_factory=list)


class SotaLiveRebalancePlan(BaseModel):
    strategy_key: str
    strategy_name: str
    decision_date: date
    intended_trade_date: date
    environment: OrderEnvironment
    eligible_symbols: list[str]
    target_count: int
    validation_issues: list[str] = Field(default_factory=list)
    queued: bool = False
    proposal: TradeProposal


def load_account_snapshot(path: Path) -> LiveAccountSnapshotInput:
    return LiveAccountSnapshotInput.model_validate_json(Path(path).read_text(encoding="utf-8"))


def build_sota_live_rebalance_plan(
    *,
    store: TradingStore,
    broker: InteractiveBrokersAdapter,
    account_snapshot: LiveAccountSnapshotInput,
    decision_date: date | None = None,
    intended_trade_date: date | None = None,
    environment: OrderEnvironment = OrderEnvironment.PAPER,
    order_type: OrderType = OrderType.TWAP,
    queue: bool = False,
    lookback_bars: int = 63,
    max_weight: Decimal = Decimal("0.45"),
    cash_reserve_weight: Decimal = Decimal("0.02"),
    target_decision_date: date | None = None,
    target_proposal: TradeProposal | None = None,
    definition=None,
    explicit_targets=None,
    allocation_receipt=None,
    reuse_proposal_intent=False,
    decision_session=None,
    valuation_instruments=None,
) -> SotaLiveRebalancePlan:
    if definition is None:
        from systematic_trading.portfolio.strategy_allocation import control_state
        active = control_state(store)['active']
        if active['version'] != 'legacy':
            from systematic_trading.live.allocated_plan import build_allocated_plan
            return build_allocated_plan(store=store, broker=broker, account_snapshot=account_snapshot,
                decision_date=decision_date, intended_trade_date=intended_trade_date, environment=environment,
                order_type=order_type, queue=queue, target_decision_date=target_decision_date,
                target_proposal=target_proposal, reuse_proposal_intent=reuse_proposal_intent)
        definition = current_sota_definition()
    overlays = instantiate_overlays(definition)
    instruments = instruments_for_definition(definition)
    pricing_instruments = dict(valuation_instruments or instruments)
    if any(pricing_instruments.get(s) != i for s, i in instruments.items()):
        raise ValueError('Valuation universe must contain identical strategy instruments')
    needs_raw = any(s.kind in ('audited_etf_activity', 'core_mf_ensemble_58') for s in definition.overlays)
    allow_zero_volume = (
        any(s.kind == 'core_mf_ensemble_58' for s in definition.overlays)
        and not any(s.kind == 'audited_etf_activity' for s in definition.overlays)
    )
    if needs_raw and not broker.settings.require_governed_decision_inputs:
        raise ValueError('Audited activity execution requires published governed inputs')
    bars_by_symbol = {} if broker.settings.require_governed_decision_inputs else {
        symbol: store.list_price_bars(symbol, end_date=decision_date or account_snapshot.as_of)
        for symbol in instruments
    }
    input_receipt, execution_marks = {"policy": "explicit_legacy_stored_inputs"}, None
    if broker.settings.require_governed_decision_inputs:
        from systematic_trading.portfolio.decision_inputs import DecisionInputSession
        decision_session = decision_session or DecisionInputSession(
            broker.settings, decision_date or account_snapshot.as_of)
        bars_by_symbol, execution_marks, input_receipt, raw_bars = decision_session.load(
            instruments, raw_activity=needs_raw, allow_zero_volume=allow_zero_volume
        )
        if set(pricing_instruments) != set(instruments):
            execution_marks, valuation_receipt = decision_session.marks(pricing_instruments)
            input_receipt['valuation_inputs'] = valuation_receipt
        for overlay, spec in zip(overlays, definition.overlays, strict=True):
            if spec.kind in ('audited_etf_activity', 'core_mf_ensemble_58'):
                overlay.raw = raw_bars
    effective_decision_date = decision_date or account_snapshot.as_of or _latest_trade_date(bars_by_symbol)
    latest_available_trade_date = _latest_trade_date(bars_by_symbol)
    if latest_available_trade_date < effective_decision_date:
        raise ValueError(
            f"Latest SOTA market data is {latest_available_trade_date}; cannot build {effective_decision_date} "
            "live rebalance until market data is current."
        )
    bars_by_symbol = {
        symbol: [bar for bar in bars if bar.trade_date <= effective_decision_date]
        for symbol, bars in bars_by_symbol.items()
    }
    trade_dates = sorted({bar.trade_date for bars in bars_by_symbol.values() for bar in bars})
    if not trade_dates:
        raise ValueError("No stored price bars are available for the SOTA universe.")
    effective_intended_trade_date = intended_trade_date or next_us_trading_day(effective_decision_date)

    target_date = target_decision_date or effective_decision_date
    if target_date > effective_decision_date:
        raise ValueError("Target decision date cannot be later than the valuation date.")
    if explicit_targets is not None:
        targets, eligible_symbols = explicit_targets, sorted(t.symbol for t in explicit_targets)
    elif target_proposal is not None:
        if target_proposal.sleeve != definition.sleeve_name or not target_proposal.targets:
            raise ValueError("Active target proposal must belong to the current strategy and contain targets.")
        target_date = target_proposal.target_as_of or target_proposal.as_of
        if target_date > effective_decision_date:
            raise ValueError("Active strategy targets are future-dated.")
        targets = target_proposal.targets
        eligible_symbols = sorted(target.symbol for target in targets)
        if any(target.symbol not in instruments or target.target_weight < 0 for target in targets) or sum(target.target_weight for target in targets) > 1:
            raise ValueError("Active strategy target weights are invalid.")
    else:
        if any(o.kind == 'rolling_model' for o in definition.overlays):
            from systematic_trading.live.strategy_models import bind_rolling_model
            input_receipt['rolling_model'] = bind_rolling_model(broker.settings, definition,
                input_receipt.get('batch'), overlays,
                {s: [b for b in bars if b.trade_date <= target_date] for s, bars in bars_by_symbol.items()},
                next_us_trading_day(target_date))
        if any(o.kind == 'usd_ridge' for o in definition.overlays):
            from systematic_trading.research.usd_tracking import published_live_schedule
            schedule, usd_receipt = published_live_schedule(broker.settings, definition, input_receipt.get('batch'))
            input_receipt['usd'] = usd_receipt
            for overlay, spec in zip(overlays, definition.overlays, strict=True):
                if spec.kind == 'usd_ridge':
                    overlay.schedule = schedule
        if any(o.kind == 'economic_ridge' for o in definition.overlays):
            from systematic_trading.research.economic_tracking import published_live_schedule
            schedule, economic_receipt = published_live_schedule(broker.settings, definition, input_receipt.get('batch'))
            input_receipt['economic'] = economic_receipt
            for overlay, spec in zip(overlays, definition.overlays, strict=True):
                if spec.kind == 'economic_ridge':
                    overlay.schedule = schedule
        if any(o.kind == 'financial_rank_selection' for o in definition.overlays):
            from systematic_trading.research.fr25_tracking import published_live_schedule
            schedule, financial_receipt = published_live_schedule(broker.settings, definition, input_receipt.get('batch'))
            input_receipt['financial'] = financial_receipt
            for overlay, spec in zip(overlays, definition.overlays, strict=True):
                if spec.kind == 'financial_rank_selection':
                    overlay.schedule = schedule
        revisions = {input_receipt[k]['calculation_revision'] for k in ('rolling_model','usd','economic','financial')
                     if k in input_receipt and 'calculation_revision' in input_receipt[k]}
        if len(revisions) > 1:
            raise ValueError('Model publications changed while preparing the proposal; retry from one calculation')
        targets, eligible_symbols = _sota_targets_as_of(
            instruments=instruments,
            bars_by_symbol={symbol: [bar for bar in bars if bar.trade_date <= target_date] for symbol, bars in bars_by_symbol.items()},
            trade_dates=[day for day in trade_dates if day <= target_date],
            decision_date=target_date,
            sleeve_name=definition.sleeve_name,
            overlays=overlays,
            lookback_bars=lookback_bars,
            max_weight=max_weight,
            cash_reserve_weight=cash_reserve_weight,
        )
    prices = _latest_prices(bars_by_symbol, effective_decision_date)
    if execution_marks is not None:
        prices = {s: Decimal(mark["close"]) for s, mark in execution_marks.items()
                  if mark["trade_date"] == str(effective_decision_date)}
        if set(prices) != set(pricing_instruments):
            raise ValueError("Incomplete audited raw execution marks for the decision session")
    fx_to_cnh = _latest_fx_to_cnh(
        store=store,
        currencies=_required_currencies(pricing_instruments, account_snapshot),
        decision_date=effective_decision_date,
    )
    positions = _portfolio_positions(
        account_snapshot=account_snapshot,
        instruments=pricing_instruments,
        prices=prices,
    )
    cash = account_snapshot.cash or [CashBalance(currency=Currency.CNH, amount=Decimal("0"))]
    builder = RebalanceProposalBuilder(
        environment=environment,
        order_type=order_type,
        execution_start_time=broker.settings.execution_twap_start_time,
        execution_end_time=broker.settings.execution_twap_end_time,
    )
    proposal = builder.build(
        as_of=effective_decision_date,
        intended_trade_date=effective_intended_trade_date,
        sleeve=definition.sleeve_name,
        positions=positions,
        cash=cash,
        instruments=pricing_instruments,
        prices=prices,
        fx_to_cnh=fx_to_cnh,
        targets=targets,
    )
    proposal = attach_execution_deadline(proposal, broker.settings)
    from systematic_trading.portfolio.context import portfolio_context
    from systematic_trading.market_data.analytics_store import digest, encode
    from dataclasses import asdict
    input_receipt = dict(input_receipt, fx_to_cnh={str(c): str(v) for c,v in fx_to_cnh.items()},
                         strategy_definition=asdict(definition),
                         target_source_inputs=target_proposal.input_provenance if target_proposal else None)
    if allocation_receipt is not None:
        input_receipt['allocation'] = allocation_receipt
    from systematic_trading.execution.registry import proposal_registry
    registry = proposal_registry(broker.settings, pricing_instruments)
    if registry is not None:
        input_receipt['execution_registry'] = registry.receipt(pricing_instruments)
    input_receipt["receipt_sha256"] = digest(encode(input_receipt))
    proposal = proposal.model_copy(update={"input_provenance": input_receipt,
        "portfolio_context": portfolio_context(store).model_dump(mode="json")})
    proposal = proposal.model_copy(update={"target_as_of": target_date,
        "target_source_proposal_id": target_proposal.proposal_id if target_proposal else None})
    validation_issues = broker.validate_orders(proposal.orders)
    queued = False
    if queue:
        if validation_issues:
            raise ValueError("Cannot queue proposal with validation issues: " + "; ".join(validation_issues))
        store.save_proposal(proposal)
        queued = True

    return SotaLiveRebalancePlan(
        strategy_key=definition.key,
        strategy_name=definition.name,
        decision_date=effective_decision_date,
        intended_trade_date=effective_intended_trade_date,
        environment=environment,
        eligible_symbols=eligible_symbols,
        target_count=len(targets),
        validation_issues=validation_issues,
        queued=queued,
        proposal=proposal,
    )


def write_sota_live_plan_artifacts(plan: SotaLiveRebalancePlan, output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"sota_live_rebalance_{plan.decision_date.isoformat()}_{plan.proposal.proposal_id}"
    json_path = output_dir / f"{stem}.json"
    markdown_path = output_dir / f"{stem}.md"
    json_path.write_text(json.dumps(plan.model_dump(mode="json"), indent=2), encoding="utf-8")
    markdown_path.write_text(_live_plan_markdown(plan), encoding="utf-8")
    return json_path, markdown_path


def _sota_targets_as_of(
    *,
    instruments: Mapping[str, Instrument],
    bars_by_symbol: Mapping[str, Sequence[PriceBar]],
    trade_dates: Sequence[date],
    decision_date: date,
    sleeve_name: str,
    overlays: Sequence[TargetOverlay],
    lookback_bars: int,
    max_weight: Decimal,
    cash_reserve_weight: Decimal,
) -> tuple[list[AllocationTarget], list[str]]:
    max_required_history = max(
        [lookback_bars, *[getattr(overlay, "lookback_bars", lookback_bars) for overlay in overlays]]
    )
    states: list[BetaInstrumentState] = []
    for symbol, instrument in instruments.items():
        history = [bar for bar in bars_by_symbol.get(symbol, []) if bar.trade_date <= decision_date]
        if not history or history[-1].trade_date != decision_date or history[-1].volume == 0:
            continue
        if len(history) < max_required_history + 1:
            continue
        volatility = realized_volatility_from_bars(history[-(lookback_bars + 1) :])
        if volatility <= Decimal("0"):
            continue
        states.append(BetaInstrumentState(instrument=instrument, realized_volatility=volatility))
    if len(states) < 2:
        raise ValueError("At least two SOTA universe instruments need enough point-in-time history.")

    sleeve = RiskParityBetaSleeve(name=sleeve_name, max_weight=max_weight)
    investable_weight = Decimal("1") - cash_reserve_weight
    targets = [
        target.model_copy(update={"target_weight": target.target_weight * investable_weight})
        for target in sleeve.generate_targets(states)
    ]
    eligible_instruments = {state.instrument.symbol: state.instrument for state in states}
    context = SignalContext(
        # SignalContext excludes its as_of session. A completed-close decision
        # therefore uses the next session, exactly as the shared backtest does.
        as_of=next_us_trading_day(decision_date),
        instruments=eligible_instruments,
        bars_by_symbol=bars_by_symbol,
        trade_dates=trade_dates,
    )
    from systematic_trading.signals.base import apply_target_overlays
    targets = apply_target_overlays(targets, overlays, context)
    return targets, sorted(eligible_instruments)


def _latest_trade_date(bars_by_symbol: Mapping[str, Sequence[PriceBar]]) -> date:
    dates = [bar.trade_date for bars in bars_by_symbol.values() for bar in bars]
    if not dates:
        raise ValueError("No stored price bars are available for the SOTA universe.")
    return max(dates)


def _latest_prices(
    bars_by_symbol: Mapping[str, Sequence[PriceBar]],
    decision_date: date,
) -> dict[str, Decimal]:
    prices: dict[str, Decimal] = {}
    for symbol, bars in bars_by_symbol.items():
        eligible = [bar for bar in bars if bar.trade_date <= decision_date]
        if eligible and eligible[-1].trade_date == decision_date and eligible[-1].volume > 0:
            prices[symbol] = eligible[-1].close
    return prices


def _required_currencies(
    instruments: Mapping[str, Instrument],
    account_snapshot: LiveAccountSnapshotInput,
) -> set[Currency]:
    currencies = {Currency.CNH}
    currencies.update(instrument.quote_currency for instrument in instruments.values())
    currencies.update(balance.currency for balance in account_snapshot.cash)
    return currencies


def _latest_fx_to_cnh(
    *,
    store: TradingStore,
    currencies: set[Currency],
    decision_date: date,
) -> dict[Currency, Decimal]:
    fx_to_cnh: dict[Currency, Decimal] = {Currency.CNH: Decimal("1")}
    for currency in sorted(currencies):
        if currency == Currency.CNH:
            continue
        rates = store.list_fx_rates(currency, end_date=decision_date)
        if not rates:
            raise ValueError(f"Missing {currency}/CNH FX rate on or before {decision_date}.")
        if rates[-1].rate_date != decision_date:
            raise ValueError(f"Stale {currency}/CNH FX rate for {decision_date}.")
        fx_to_cnh[currency] = rates[-1].rate
    return fx_to_cnh


def _portfolio_positions(
    *,
    account_snapshot: LiveAccountSnapshotInput,
    instruments: Mapping[str, Instrument],
    prices: Mapping[str, Decimal],
) -> list[PortfolioPosition]:
    positions: list[PortfolioPosition] = []
    for position in account_snapshot.positions:
        symbol = position.symbol.upper()
        if symbol not in instruments:
            raise ValueError(f"{symbol} is not in the SOTA all-weather ETF universe.")
        if symbol not in prices:
            raise ValueError(f"Missing latest price for existing position {symbol}.")
        instrument = instruments[symbol]
        positions.append(
            PortfolioPosition(
                symbol=symbol,
                quantity=position.quantity,
                average_cost=position.average_cost,
                market_price=prices[symbol],
                currency=instrument.quote_currency,
                country=instrument.country,
            )
        )
    return positions


def _live_plan_markdown(plan: SotaLiveRebalancePlan) -> str:
    orders = sorted(plan.proposal.orders, key=lambda order: (order.side.value, order.symbol))
    targets = sorted(plan.proposal.targets, key=lambda target: target.target_weight, reverse=True)
    lines = [
        "# SOTA Live Rebalance Plan",
        "",
        f"- Strategy: {plan.strategy_name}",
        f"- Decision date: {plan.decision_date}",
        f"- Intended trade date: {plan.intended_trade_date}",
        f"- Environment: {plan.environment.value}",
        f"- Proposal ID: {plan.proposal.proposal_id}",
        f"- Queued: {'yes' if plan.queued else 'no'}",
        f"- Eligible universe count: {len(plan.eligible_symbols)}",
        f"- Target count: {plan.target_count}",
        f"- Order count: {len(orders)}",
        "",
        "## Validation",
        "",
    ]
    if plan.validation_issues:
        lines.extend(f"- {issue}" for issue in plan.validation_issues)
    else:
        lines.append("- No local broker validation issues.")
    lines.extend(
        [
            "",
            "## Target Weights",
            "",
            "| Symbol | Target Weight | Rationale |",
            "| --- | ---: | --- |",
        ]
    )
    for target in targets:
        lines.append(f"| {target.symbol} | {_fmt_pct(target.target_weight)} | {target.rationale} |")
    lines.extend(
        [
            "",
            "## Paper Order Preview",
            "",
            "| Symbol | Side | Quantity | Type | Ref Price | Notional CNH |",
            "| --- | --- | ---: | --- | ---: | ---: |",
        ]
    )
    for order in orders:
        lines.append(
            f"| {order.symbol} | {order.side.value} | {order.quantity} | {order.order_type.value} | "
            f"{order.reference_price:.4f} | {order.notional_cnh:.2f} |"
        )
    lines.extend(
        [
            "",
            "## Operating Notes",
            "",
            "- This artifact is a pre-trade plan. IB submission is intentionally separate from proposal generation.",
            "- Signals use the decision-date close; TWAP paper orders are intended for the next market session open window.",
            "- Paper routing should only be enabled after TWS or IB Gateway account, position, cash, and open-order reconciliation passes.",
            "- Live routing remains disabled until the paper process is stable and explicitly switched in configuration.",
        ]
    )
    return "\n".join(lines) + "\n"


def _fmt_pct(value: Decimal) -> str:
    return f"{value:.2%}"
