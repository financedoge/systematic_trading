"""Declarative strategy experiment specifications (P4.1)."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tomllib
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from systematic_trading.market_data.analytics_store import digest, encode

SUPPORTED_52_ETF_POOL: tuple[str, ...] = (
    "AGG",
    "BIL",
    "CORN",
    "CPER",
    "DBA",
    "DBB",
    "DBC",
    "EEM",
    "EFA",
    "EMB",
    "EWA",
    "EWC",
    "EWG",
    "EWH",
    "EWJ",
    "EWT",
    "EWU",
    "EWY",
    "GLD",
    "HYG",
    "IAT",
    "IBB",
    "IBND",
    "IEF",
    "IGOV",
    "INDA",
    "ITA",
    "IWM",
    "LEMB",
    "LQD",
    "MBB",
    "MCHI",
    "MDY",
    "PPLT",
    "SHY",
    "SLV",
    "SOXX",
    "SPY",
    "TIP",
    "TLT",
    "USO",
    "VGK",
    "WEAT",
    "XLB",
    "XLC",
    "XLE",
    "XLI",
    "XLK",
    "XLP",
    "XLU",
    "XLV",
    "XLY",
)

ORTHOGONAL_ONBOARDED_6_ETFS: tuple[str, ...] = (
    "CTA",
    "DBMF",
    "KMLM",
    "QUAL",
    "SGOV",
    "USMV",
)

SUPPORTED_58_ETF_POOL: tuple[str, ...] = tuple(
    sorted((*SUPPORTED_52_ETF_POOL, *ORTHOGONAL_ONBOARDED_6_ETFS))
)

LEVERAGED_INVERSE_ETF_BLOCKLIST: frozenset[str] = frozenset(
    {
        "TQQQ",
        "SQQQ",
        "UPRO",
        "SPXU",
        "SSO",
        "SDS",
        "QLD",
        "QID",
        "TNA",
        "TZA",
        "TMF",
        "TMV",
        "SOXL",
        "SOXS",
        "LABU",
        "LABD",
        "NUGT",
        "DUST",
        "JNUG",
        "JDST",
        "UVXY",
        "SVXY",
        "BOIL",
        "KOLD",
        "UCO",
        "SCO",
        "DDM",
        "DXD",
        "FAS",
        "FAZ",
        "SH",
        "PSQ",
        "DOG",
        "RWM",
        "TBF",
        "TBT",
        "NTSX",
        "NTSI",
        "NTSE",
        "RSSB",
        "GDE",
        "PSLDX",
    }
)

FIXED_REBALANCE_MODES: frozenset[str] = frozenset({"monthly", "weekly", "biweekly", "quarterly"})
DYNAMIC_REBALANCE_MODES: frozenset[str] = frozenset({"l1_drift", "max_asset_drift", "monthly_or_l1_drift"})


class MandateSpec(BaseModel):
    long_only: bool = True
    max_gross_exposure: float = 1.0
    max_single_risky_weight: float = 0.35
    allow_leveraged_etfs: bool = False
    base_currency: Literal["USD"] = "USD"

    @model_validator(mode="after")
    def _validate_mandate(self) -> "MandateSpec":
        if not self.long_only:
            raise ValueError("Mandate enforces long_only=True; short selling is disallowed.")
        if self.allow_leveraged_etfs:
            raise ValueError("Mandate enforces allow_leveraged_etfs=False; leveraged/inverse ETFs are disallowed.")
        if not (0.0 < self.max_gross_exposure <= 1.0):
            raise ValueError("max_gross_exposure must be in (0.0, 1.0]; margin leverage is disallowed.")
        if not (0.0 < self.max_single_risky_weight <= 1.0):
            raise ValueError("max_single_risky_weight must be in (0.0, 1.0].")
        return self


class DataSpec(BaseModel):
    governed_root: str | None = None
    governed_batch: str | None = None
    start_date: date = date(2012, 1, 3)
    end_date: date = date(2026, 11, 30)
    universe_symbols: list[str] = Field(default_factory=lambda: list(SUPPORTED_52_ETF_POOL))
    allow_subset_universe: bool = False
    subset_rationale: str = ""
    min_adjusted_history_sessions: int = 253
    min_raw_activity_sessions: int = 63
    min_median_dollar_volume_63d: float = 5_000_000.0
    min_daily_dollar_volume_63d: float = 500_000.0
    recorder_config_path: str | None = "config/research-etf-recorders.json"

    @model_validator(mode="after")
    def _validate_data(self) -> "DataSpec":
        normalized = [s.strip().upper() for s in self.universe_symbols if s.strip()]
        if not normalized:
            raise ValueError("universe_symbols cannot be empty.")
        if len(set(normalized)) != len(normalized):
            raise ValueError("universe_symbols must not contain duplicates.")
        self.universe_symbols = normalized
        blocked = sorted(set(normalized) & LEVERAGED_INVERSE_ETF_BLOCKLIST)
        if blocked:
            raise ValueError(f"Disallowed leveraged/inverse ETF symbols in universe: {blocked}")
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be strictly after start_date.")
        if not self.allow_subset_universe:
            missing = sorted(set(SUPPORTED_52_ETF_POOL) - set(normalized))
            if missing:
                raise ValueError(
                    "Full supported 52-ETF candidate pool is required unless allow_subset_universe=True "
                    f"with rationale. Missing: {missing}"
                )
        elif not self.subset_rationale.strip():
            raise ValueError("subset_rationale is required when allow_subset_universe=True.")
        if self.min_adjusted_history_sessions < 2 or self.min_raw_activity_sessions < 1:
            raise ValueError("History admission requirements must be positive.")
        if self.min_median_dollar_volume_63d < 0 or self.min_daily_dollar_volume_63d < 0:
            raise ValueError("Liquidity floors must be non-negative.")
        return self


class CashSweepSpec(BaseModel):
    enabled: bool = True
    sweep_symbol: str = "BIL"
    fallback_sweep_symbol: str | None = "SGOV"
    cash_reserve: float = 0.01
    include_zero_cash_ablation: bool = True

    @model_validator(mode="after")
    def _validate_sweep(self) -> "CashSweepSpec":
        self.sweep_symbol = self.sweep_symbol.strip().upper()
        if not self.sweep_symbol or self.sweep_symbol in LEVERAGED_INVERSE_ETF_BLOCKLIST:
            raise ValueError(f"Invalid sweep_symbol: {self.sweep_symbol!r}")
        if self.fallback_sweep_symbol is not None:
            fb = self.fallback_sweep_symbol.strip().upper()
            if not fb or fb in LEVERAGED_INVERSE_ETF_BLOCKLIST:
                raise ValueError(f"Invalid fallback_sweep_symbol: {self.fallback_sweep_symbol!r}")
            self.fallback_sweep_symbol = fb
        if not (0.0 <= self.cash_reserve < 0.25):
            raise ValueError("cash_reserve must be in [0.0, 0.25).")
        return self


class RebalanceCandidateSpec(BaseModel):
    name: str
    mode: Literal["monthly", "weekly", "biweekly", "quarterly", "l1_drift", "max_asset_drift", "monthly_or_l1_drift"]
    drift_threshold: float = 0.15
    min_sessions_between_trades: int = 5

    @model_validator(mode="after")
    def _validate_rebalance(self) -> "RebalanceCandidateSpec":
        if not self.name.strip():
            raise ValueError("Rebalance candidate name cannot be empty.")
        if self.drift_threshold <= 0.0 or self.drift_threshold > 2.0:
            raise ValueError("drift_threshold must be in (0.0, 2.0].")
        if self.min_sessions_between_trades < 1:
            raise ValueError("min_sessions_between_trades must be >= 1.")
        return self


class FrictionSpec(BaseModel):
    mode: Literal["tiered_adv", "flat_bps"] = "tiered_adv"
    flat_cost_bps: float = 5.0
    tier1_adv_usd: float = 500_000_000.0
    tier2_adv_usd: float = 50_000_000.0
    tier1_half_spread_bps: float = 2.0
    tier2_half_spread_bps: float = 4.5
    tier3_half_spread_bps: float = 8.5
    impact_coeff: float = 0.10
    max_impact_bps: float = 50.0
    max_adv_participation: float = 0.05
    account_capital_usd: float = 150_000.0
    integer_shares: bool = True
    cost_multipliers: list[float] = Field(default_factory=lambda: [1.0, 1.5, 2.0])
    execution_delays: list[int] = Field(default_factory=lambda: [1, 2])

    @model_validator(mode="after")
    def _validate_friction(self) -> "FrictionSpec":
        if self.account_capital_usd <= 0:
            raise ValueError("account_capital_usd must be positive.")
        if self.flat_cost_bps < 0 or self.tier1_half_spread_bps < 0 or self.tier2_half_spread_bps < 0 or self.tier3_half_spread_bps < 0:
            raise ValueError("Cost bps must be non-negative.")
        if self.tier1_adv_usd <= self.tier2_adv_usd or self.tier2_adv_usd <= 0:
            raise ValueError("Require tier1_adv_usd > tier2_adv_usd > 0.")
        if not self.cost_multipliers or any(m <= 0 for m in self.cost_multipliers):
            raise ValueError("cost_multipliers must be positive.")
        if not self.execution_delays or any(d < 1 for d in self.execution_delays):
            raise ValueError("execution_delays must be >= 1 session (causal next-open or later).")
        return self


class SelectionGuardrailsSpec(BaseModel):
    min_excess_sharpe: float = 0.0
    min_excess_cagr: float = -0.005
    max_drawdown: float = 0.25
    max_annual_turnover: float | None = None


class WalkForwardSpec(BaseModel):
    mode: Literal["expanding", "rolling"] = "expanding"
    warmup_sessions: int = 253
    min_train_sessions: int = 756
    test_sessions: int = 252
    rolling_train_sessions: int = 1260
    purge_sessions: int = 21
    holdout_start: date | None = None
    guardrails: SelectionGuardrailsSpec = Field(default_factory=SelectionGuardrailsSpec)

    @model_validator(mode="after")
    def _validate_wf(self) -> "WalkForwardSpec":
        if self.warmup_sessions < 0 or self.purge_sessions < 0:
            raise ValueError("warmup_sessions and purge_sessions must be non-negative.")
        if self.min_train_sessions < 63 or self.test_sessions < 21:
            raise ValueError("min_train_sessions >= 63 and test_sessions >= 21 required.")
        if self.rolling_train_sessions < self.min_train_sessions:
            raise ValueError("rolling_train_sessions must be >= min_train_sessions.")
        return self


class SignalCandidateSpec(BaseModel):
    name: str
    family: str
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_signal(self) -> "SignalCandidateSpec":
        if not self.name.strip() or not self.family.strip():
            raise ValueError("Signal candidate requires non-empty name and family.")
        return self


class ExperimentSpec(BaseModel):
    schema_version: Literal[1] = 1
    experiment_id: str
    title: str
    hypothesis: str
    mandate: MandateSpec = Field(default_factory=MandateSpec)
    data: DataSpec = Field(default_factory=DataSpec)
    cash_sweep: CashSweepSpec = Field(default_factory=CashSweepSpec)
    signal_candidates: list[SignalCandidateSpec]
    rebalance_candidates: list[RebalanceCandidateSpec]
    allow_single_rebalance_mode: bool = False
    max_grid_cells: int = 24
    walk_forward: WalkForwardSpec = Field(default_factory=WalkForwardSpec)
    friction: FrictionSpec = Field(default_factory=FrictionSpec)

    @model_validator(mode="after")
    def _validate_experiment(self) -> "ExperimentSpec":
        if not self.experiment_id.strip():
            raise ValueError("experiment_id is required.")
        if not self.signal_candidates:
            raise ValueError("At least one signal_candidate is required.")
        if not self.rebalance_candidates:
            raise ValueError("At least one rebalance_candidate is required.")
        sig_names = [c.name for c in self.signal_candidates]
        if len(set(sig_names)) != len(sig_names):
            raise ValueError("signal_candidates names must be unique.")
        reb_names = [c.name for c in self.rebalance_candidates]
        if len(set(reb_names)) != len(reb_names):
            raise ValueError("rebalance_candidates names must be unique.")
        total_cells = len(self.signal_candidates) * len(self.rebalance_candidates)
        if total_cells > self.max_grid_cells:
            raise ValueError(
                f"Grid size {total_cells} exceeds max_grid_cells={self.max_grid_cells}; keep search bounded."
            )
        modes = {c.mode for c in self.rebalance_candidates}
        if not self.allow_single_rebalance_mode:
            if not (modes & FIXED_REBALANCE_MODES) or not (modes & DYNAMIC_REBALANCE_MODES):
                raise ValueError(
                    "rebalance_candidates must evaluate both a fixed-interval mode and a dynamic drift mode "
                    "(or explicitly set allow_single_rebalance_mode=True)."
                )
        return self


def spec_fingerprint(spec: ExperimentSpec) -> str:
    """Return canonical SHA-256 hex digest of an ExperimentSpec."""
    return digest(encode(spec.model_dump(mode="json")))


def load_experiment_spec(path: Path) -> tuple[ExperimentSpec, str]:
    """Load and validate an ExperimentSpec from TOML, JSON, or YAML."""
    resolved = Path(path)
    raw_text = resolved.read_text(encoding="utf-8")
    suffix = resolved.suffix.lower()
    if suffix == ".toml":
        payload = tomllib.loads(raw_text)
    elif suffix == ".json":
        payload = json.loads(raw_text)
    elif suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as exc:
            raise ImportError("PyYAML is not installed; use .toml or .json experiment specs.") from exc
        payload = yaml.safe_load(raw_text)
    else:
        raise ValueError(f"Unsupported experiment spec format: {suffix}")
    spec = ExperimentSpec.model_validate(payload)
    return spec, spec_fingerprint(spec)
