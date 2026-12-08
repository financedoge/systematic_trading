"""Causal within-group ranks and partially pooled monthly ridge research models.

Pure calculations on a caller-verified, published panel. No provider downloads,
application writes, portfolio selection or outcome-based parameter search occur.
The caller must freeze its protocol before invoking historical preparation.
"""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import json

import numpy as np

from systematic_trading.live.trading_calendar import next_us_trading_day


VERSION = "seven-group-momentum-models-v1"
GROUPS = ("rate", "credit", "equity", "precious_metals_inflation_linked",
          "industrial_commodities", "energy_commodities", "food_commodities")
FACTORS = ("r21", "r63", "r126", "skip12_1", "short_minus_long")
RANK_RECIPES = tuple("rank_" + name for name in FACTORS) + ("rank_mean5",)
RIDGE_LAMBDAS = {"ridge_l001": .001, "ridge_l01": .01, "ridge_l1": .1}
RECIPES = RANK_RECIPES + tuple(RIDGE_LAMBDAS)
CONTRACT = dict(version=VERSION, groups=GROUPS, factors=FACTORS,
    price_basis="Published adjusted closes/opens; no filling or online price inputs.",
    factor_definitions=["C[t]/C[t-21]-1", "C[t]/C[t-63]-1", "C[t]/C[t-126]-1",
        "C[t-21]/C[t-252]-1", "(C[t]/C[t-21]-1)-(C[t]/C[t-252]-1)"],
    fifth_interpretation="Short-minus-long reversal/redundancy diagnostic; algebraically -(1+R21)*skip12_1.",
    readiness="All five factors require complete positive finite close windows; common253-close history, "
              "point-in-time admission and qualified mapping. BIL/URTH are not candidates.",
    ranks="Within each positive exposure group: average ties, (rank-1)/(n-1)-.5; singleton neutral0.",
    label="Monthly origin close t; ETF adjusted open[t+22]/open[t+1]-1 minus matching BIL return; "
          "21 sessions, complete positive finite open coverage. Original origin memberships frozen.",
    training_window="Trailing60 calendar months of monthly-origin dates at fit close; no gap extension.",
    embargo="Label end index <= fit close index-21; additional21 sessions after label maturity.",
    minimum_training="24 distinct informative monthly origins; groups with fewer than2 valid labels contribute no rows.",
    weighting="Each origin equally, each informative group equally, each member proportional to A_ig within group; total weight1.",
    centering="Demean existing ranked X and BIL-excess y under the within-origin/group weights. "
              "If any original ready member lacks required label opens, exclude the entire origin/group; "
              "never survivor-reweight or rerank. Inference demeans under current group weights.",
    architecture="5 shared plus7x5 group deviations; effective beta_g=shared+deviation_g; no intercept or extra standardization.",
    ridge_objective="sum(normalized_weight*(y-Xbeta)^2)+lambda*sum(all40coefficients^2)",
    lambdas=RIDGE_LAMBDAS,
    fit_cadence="At the close preceding the first session of each month; hold coefficients between fits; earliest execution next open.",
    fallback="Unready ridge fit uses equal mean of five ranks, explicitly flagged; never silently carries an older fit.",
    score_units="Rank recipes centered-rank units; ready ridge predicts within-group relative21-session excess return; fallback rank units.",
    inference="No absolute positive-score gate. Whole-ETF union and portfolio allocation belong to a separate provider.",
    monitoring=["feature and group readiness", "fit known-through and origin/label maturity cutoffs",
        "distinct dates/group rows/unique ETF-date counts", "missingness and fallback",
        "weighted factor correlations and condition number", "shared/effective group coefficients and drift",
        "training-fit versus causal walk-forward label diagnostics"],
    limitations="ETF/group rows and overlapping labels are dependent; row count is not an independent sample size. "
                "Date/group centering removes common BIL return: forecasts concern relative group returns, not absolute alpha.")

REUSE_REVIEWS = [
    dict(asset="prices-adjusted-v1", pin="95820f8d59b4b1a0dde448f7d99f1956d29a1a2fe1cd91144b4a28516ab6b17c",
         decision="Reuse audited adjusted price semantics and separately pinned publication; extend model warmup from the same batch."),
    dict(asset="m1-selection-v1", pin="6d69d9d053b30906da639e2913717043bd1aab3627136a7cbe223d2d53250f2f",
         decision="Reuse adjusted21/63/126 endpoint returns; new explicit group ranks, skip12-1 and reversal diagnostic. Existing volume blend incompatible."),
    dict(asset="fr25-selection-v1", pin="58bae506608804c64ffc0c06c3a0e23539e8466b37a1cf8c99c4fb9036a7515c",
         decision="Inspected; financial-ridge rank blend/14-fund gate incompatible with within-seven-group momentum."),
    dict(asset="usd-ridge-12-v1", pin="812d254c869e81d081bf3331017dae642d7f23482bde0e2820200ad8aae4d111",
         decision="Inspected; USD context, labels and restricted universe incompatible; no duplicate input pipeline."),
    dict(asset="usd-ridge-14-v1", pin="414f8dab5b9afe0e326c07e1f03eb57c13c1c4d9ee7e8d3275dcbc536904e780",
         decision="Inspected; USD context, labels and restricted universe incompatible."),
    dict(asset="economic-ridge-v1", pin="faf9bbf9b8de8f36aeb518ee21504e1dc159cd7ab634907a0212e7b531649402",
         decision="Inspected; expanding economic-context forecast incompatible. New isolated versioned partially pooled21-session group-relative ridge."),
]


def month_id(day):
    day = date.fromisoformat(str(day))
    return day.year * 12 + day.month - 1


def _calendar(days):
    days = np.asarray(days).astype(str)
    if days.ndim != 1 or len(days) == 0 or any(a >= b for a, b in zip(days[:-1], days[1:])):
        raise ValueError("Strictly increasing unique daily session calendar required")
    for day in days:
        date.fromisoformat(day)
    return days


def monthly_origins(days):
    """Monthly execution's previous close; terminal pending month is calendar-only."""
    days = _calendar(days)
    following = np.concatenate([days[1:], [str(next_us_trading_day(date.fromisoformat(days[-1])))]] )
    return np.flatnonzero(np.array([month_id(a) != month_id(b) for a, b in zip(days, following)]))


def _complete_windows(values, length):
    valid = np.isfinite(values) & (values > 0)
    missing = np.vstack([np.zeros((1, values.shape[1]), dtype=np.int64), np.cumsum(~valid, axis=0)])
    result = np.zeros_like(valid)
    if len(values) >= length:
        result[length-1:] = missing[length:] - missing[:-length] == 0
    return result


def raw_factors(close):
    prices = np.asarray(close, dtype=float)
    if prices.ndim != 2:
        raise ValueError("Close matrix must be days by symbols")
    result = np.full((*prices.shape, 5), np.nan)
    ready = np.zeros(result.shape, dtype=bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        for k, lag in enumerate((21, 63, 126)):
            ready[:, :, k] = _complete_windows(prices, lag+1)
            result[lag:, :, k] = prices[lag:] / prices[:-lag] - 1
        complete = _complete_windows(prices, 253)
        ready[:, :, 3:] = complete[:, :, None]
        if len(prices) > 252:
            result[252:, :, 3] = prices[231:-21] / prices[:-252] - 1
            result[252:, :, 4] = result[252:, :, 0] - (prices[252:] / prices[:-252] - 1)
    ready &= np.isfinite(result)
    result[~ready] = np.nan
    return result, ready


def centered_ranks(values):
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or not np.isfinite(values).all() or len(values) == 0:
        raise ValueError("Finite nonempty one-dimensional ranking values required")
    if len(values) == 1:
        return np.zeros(1)
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    starts = np.r_[0, np.cumsum(counts)[:-1]]
    average_zero_based = starts + (counts-1)/2
    return average_zero_based[inverse]/(len(values)-1) - .5


def build_features(panel):
    days = _calendar(panel["days"])
    symbols = np.asarray(panel["symbols"]).astype(str)
    close = np.asarray(panel["close"], dtype=float)
    shape = (len(days), len(symbols))
    exposures = np.asarray(panel["exposures"], dtype=float)
    admitted = np.asarray(panel["admitted_at_close"], dtype=bool)
    mapped = np.asarray(panel["mapping_ready"], dtype=bool)
    if (close.shape != shape or admitted.shape != shape or mapped.shape != shape
            or exposures.shape != (*shape, 7) or len(set(symbols)) != len(symbols)):
        raise ValueError("Aligned daily prices, admission, exposures and mapping required")
    if (not np.isfinite(exposures).all() or np.any(exposures < 0)
            or np.any(np.abs(exposures.sum(axis=2)[mapped]-1) > 1e-10)
            or np.any(exposures[~mapped] != 0)):
        raise ValueError("Qualified exposure rows sum to one; missing rows remain zero")
    raw, raw_ready = raw_factors(close)
    eligible = raw_ready.all(axis=2) & admitted & mapped
    eligible[:, np.isin(symbols, ["BIL", "URTH"])] = False
    ready = eligible[:, :, None] & (exposures > 0)
    ranked = np.full((*shape, 7, 5), np.nan)
    centered = np.full_like(ranked, np.nan)
    counts = ready.sum(axis=1)
    for t in range(len(days)):
        for g in range(7):
            ids = np.flatnonzero(ready[t, :, g])
            if len(ids) == 0:
                continue
            weights = exposures[t, ids, g]
            weights = weights/weights.sum()
            ranks = np.column_stack([centered_ranks(raw[t, ids, k]) for k in range(5)])
            ranked[t, ids, g] = ranks
            centered[t, ids, g] = ranks - weights @ ranks
    return dict(days=days, symbols=symbols, raw=raw, raw_ready=raw_ready,
                ranked=ranked, centered=centered, ready=ready, group_counts=counts,
                exposures=exposures, origins=monthly_origins(days))


def build_labels(open_prices, days, symbols, origins, *, horizon=21):
    """Labels are an outcome artifact; fit admission separately checks maturity."""
    days = _calendar(days)
    prices = np.asarray(open_prices, dtype=float)
    symbols = list(np.asarray(symbols).astype(str))
    origins = np.asarray(origins, dtype=int)
    if prices.shape != (len(days), len(symbols)) or symbols.count("BIL") != 1 or horizon != 21:
        raise ValueError("Aligned published opens, unique BIL and frozen21-session horizon required")
    if np.any(origins < 0) or np.any(origins >= len(days)) or np.any(np.diff(origins) <= 0):
        raise ValueError("Ordered unique origin indices required")
    bil = symbols.index("BIL")
    values = np.full((len(origins), len(symbols)), np.nan)
    end_indices = origins + horizon + 1
    start_indices = origins + 1
    ready = np.zeros_like(values, dtype=bool)
    for j, (start, end) in enumerate(zip(start_indices, end_indices)):
        if end >= len(days):
            continue
        valid = np.all(np.isfinite(prices[start:end+1]) & (prices[start:end+1] > 0), axis=0)
        if not valid[bil]:
            continue
        ready[j] = valid
        returns = prices[end, valid]/prices[start, valid]-1
        values[j, valid] = returns-(prices[end, bil]/prices[start, bil]-1)
    return dict(origins=origins, start_indices=start_indices, end_indices=end_indices,
                values=values, ready=ready, horizon=horizon)


def _group_rows(features, labels, j, exclusions=None):
    t = int(labels["origins"][j])
    groups = []
    for g in range(7):
        ids = np.flatnonzero(features["ready"][t, :, g])
        if len(ids) < 2:
            if exclusions is not None:
                exclusions.append(dict(origin_index=t, group=g, reason="fewer_than2_origin_members"))
            continue
        if not labels["ready"][j, ids].all():
            if exclusions is not None:
                exclusions.append(dict(origin_index=t, group=g, reason="incomplete_origin_group_labels",
                    missing_symbol_indices=ids[~labels["ready"][j, ids]].tolist()))
            continue
        weights = features["exposures"][t, ids, g]
        weights = weights/weights.sum()
        ranks = features["ranked"][t, ids, g]
        excess = labels["values"][j, ids]
        x = ranks - weights @ ranks
        y = excess - weights @ excess
        groups.append(dict(group=g, symbols=ids, x=x, y=y, weights=weights))
    return groups


def training_rows(features, labels, fit_index, *, months=60, embargo=21, min_dates=24):
    days = features["days"]
    if not 0 <= fit_index < len(days) or months != 60 or embargo != 21 or min_dates != 24:
        raise ValueError("Frozen60-month/21-session embargo/24-date minimum required")
    fit_month = month_id(days[fit_index])
    candidates = [j for j, t in enumerate(labels["origins"])
        if fit_month-59 <= month_id(days[t]) <= fit_month
        and labels["end_indices"][j] <= fit_index-embargo]
    exclusions = []
    informative = [(j, _group_rows(features, labels, j, exclusions)) for j in candidates]
    informative = [(j, groups) for j, groups in informative if groups]
    x, y, weights, raw_x, groups_index, observations = [], [], [], [], [], []
    for j, groups in informative:
        for row in groups:
            g = row["group"]
            design = np.zeros((len(row["y"]), 40))
            design[:, :5] = row["x"]
            design[:, 5+5*g:10+5*g] = row["x"]
            x.append(design)
            raw_x.append(row["x"])
            y.append(row["y"])
            weights.append(row["weights"] / len(groups) / len(informative))
            groups_index.extend([g]*len(row["y"]))
            observations.extend((int(labels["origins"][j]), int(s), g) for s in row["symbols"])
    origins = [int(labels["origins"][j]) for j, _ in informative]
    ends = [int(labels["end_indices"][j]) for j, _ in informative]
    return dict(x=np.vstack(x) if x else np.empty((0, 40)),
        raw_x=np.vstack(raw_x) if raw_x else np.empty((0, 5)),
        y=np.concatenate(y) if y else np.empty(0),
        weights=np.concatenate(weights) if weights else np.empty(0),
        groups=np.asarray(groups_index, dtype=int), observations=observations,
        ready=len(informative) >= min_dates, candidate_origin_count=len(candidates),
        origin_indices=origins, label_end_indices=ends, dates=len(informative),
        excluded_origin_groups=exclusions,
        known_through=str(days[fit_index]), maturity_cutoff_index=fit_index-embargo,
        window_first_month_id=fit_month-59, window_last_month_id=fit_month)


def _correlation(x, y, weights=None):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if len(x) < 2:
        return None
    w = np.ones(len(x))/len(x) if weights is None else np.asarray(weights, dtype=float)
    w = w/w.sum()
    x, y = x-w@x, y-w@y
    denom = np.sqrt((w@(x*x))*(w@(y*y)))
    return float((w@(x*y))/denom) if denom > 1e-16 else None


def _hash_rows(rows):
    h = sha256()
    for key in ("x", "y", "weights"):
        h.update(np.asarray(rows[key], dtype="<f8").tobytes())
    h.update(json.dumps(rows["observations"], separators=(",", ":")).encode())
    return h.hexdigest()


def _training_group_diagnostics(rows, fitted):
    observations = np.asarray(rows["observations"], dtype=int)
    result = {}
    for g, name in enumerate(GROUPS):
        group_mask = rows["groups"] == g
        if not group_mask.any():
            result[name] = dict(dates=0, rows=0, rank_ic=None, rank_ic_dates=0,
                paired_ordering=None, paired_dates=0, mse=None, null_mse=None)
            continue
        ic, paired = [], []
        for t in np.unique(observations[group_mask, 0]):
            mask = group_mask & (observations[:, 0] == t)
            pred, actual, w = fitted[mask], rows["y"][mask], rows["weights"][mask]
            if len(pred) >= 3:
                value = _correlation(centered_ranks(pred), centered_ranks(actual), w)
                if value is not None:
                    ic.append(value)
            else:
                paired.append(float(np.sign(pred[1]-pred[0])*np.sign(actual[1]-actual[0])))
        w = rows["weights"][group_mask]
        w = w/w.sum()
        result[name] = dict(dates=int(len(np.unique(observations[group_mask, 0]))),
            rows=int(group_mask.sum()), rank_ic=float(np.mean(ic)) if ic else None,
            rank_ic_dates=len(ic), paired_ordering=float(np.mean(paired)) if paired else None,
            paired_dates=len(paired), mse=float(w@((fitted[group_mask]-rows["y"][group_mask])**2)),
            null_mse=float(w@(rows["y"][group_mask]**2)))
    return result


def fit_ridge(rows, lam, days):
    if lam not in RIDGE_LAMBDAS.values():
        raise ValueError("Only frozen ridge lambdas are allowed")
    meta = dict(ready=bool(rows["ready"]), reason="ready" if rows["ready"] else "fewer_than24_informative_origins",
        lambda_value=lam, known_through=rows["known_through"], training_dates=rows["dates"],
        candidate_origin_count=rows["candidate_origin_count"], row_count=len(rows["y"]),
        unique_etf_dates=len(set((t, s) for t, s, _ in rows["observations"])),
        origins=[str(days[t]) for t in rows["origin_indices"]],
        label_ends=[str(days[t]) for t in rows["label_end_indices"]],
        maturity_cutoff_index=rows["maturity_cutoff_index"],
        maturity_cutoff_day=str(days[rows["maturity_cutoff_index"]]) if rows["maturity_cutoff_index"] >= 0 else None,
        window_first_month_id=rows["window_first_month_id"], window_last_month_id=rows["window_last_month_id"],
        training_rows_sha256=_hash_rows(rows), fallback="rank_mean5" if not rows["ready"] else None,
        excluded_origin_group_counts={reason: sum(r["reason"] == reason for r in rows["excluded_origin_groups"])
            for reason in ("fewer_than2_origin_members", "incomplete_origin_group_labels")},
        incomplete_origin_groups=[dict(origin=str(days[r["origin_index"]]), group=GROUPS[r["group"]],
            missing_symbol_indices=r["missing_symbol_indices"]) for r in rows["excluded_origin_groups"]
            if r["reason"] == "incomplete_origin_group_labels"],
        group_rows={GROUPS[g]: int(np.sum(rows["groups"] == g)) for g in range(7)},
        group_distinct_dates={GROUPS[g]: len(set(t for t, _, k in rows["observations"] if k == g)) for g in range(7)})
    if not rows["ready"]:
        return meta
    x, y, w = rows["x"], rows["y"], rows["weights"]
    gram = x.T@(w[:, None]*x)
    lhs = gram + lam*np.eye(40)
    rhs = x.T@(w*y)
    beta = np.linalg.solve(lhs, rhs)
    stationarity = float(np.max(np.abs(lhs@beta-rhs)))
    if not np.isfinite(beta).all() or stationarity > 1e-10:
        raise ValueError("Ridge normal-equation certificate failed")
    fitted = x@beta
    residual_mse = float(w@((y-fitted)**2))
    null_mse = float(w@(y*y))
    corr = [[_correlation(rows["raw_x"][:, i], rows["raw_x"][:, j], w) for j in range(5)] for i in range(5)]
    effective = beta[:5][None, :] + beta[5:].reshape(7, 5)
    meta.update(shared_coefficients=beta[:5].tolist(), group_deviations=beta[5:].reshape(7, 5).tolist(),
        effective_group_coefficients=effective.tolist(), coefficients=beta.tolist(),
        factor_correlations=corr, design_rank=int(np.linalg.matrix_rank(gram, tol=1e-12)),
        penalized_condition_number=float(np.linalg.cond(lhs)), normal_equation_residual=stationarity,
        training_weight_sum=float(w.sum()), training_mse=residual_mse, training_null_mse=null_mse,
        training_r_squared=1-residual_mse/null_mse if null_mse > 1e-20 else None,
        training_prediction_correlation=_correlation(fitted, y, w),
        group_training_diagnostics=_training_group_diagnostics(rows, fitted),
        training_objective=residual_mse + lam*float(beta@beta))
    return meta


def predict_ridge(features, index, fit):
    result = np.full(features["ready"].shape[1:], np.nan)
    ready = features["ready"][index]
    if not fit["ready"]:
        result[ready] = features["ranked"][index][ready].mean(axis=1)
    else:
        beta = np.asarray(fit["effective_group_coefficients"], dtype=float)
        for g in range(7):
            ids = np.flatnonzero(ready[:, g])
            result[ids, g] = features["centered"][index, ids, g]@beta[g]
    return result


def _walkforward_rows(features, labels, scores, ridge_ready, model_known_through):
    result = []
    for j, origin in enumerate(labels["origins"]):
        end = int(labels["end_indices"][j])
        if end >= len(features["days"]):
            continue
        for group in _group_rows(features, labels, j):
            g, ids, y, w = group["group"], group["symbols"], group["y"], group["weights"]
            for recipe in RECIPES:
                prediction = scores[recipe][origin, ids, g]
                prediction = prediction-w@prediction
                learned = recipe in RIDGE_LAMBDAS and bool(ridge_ready[recipe][origin])
                result.append(dict(origin=str(features["days"][origin]),
                    label_start=str(features["days"][labels["start_indices"][j]]),
                    label_known_through=str(features["days"][end]), group=GROUPS[g], recipe=recipe,
                    members=[str(features["symbols"][s]) for s in ids], member_count=len(ids),
                    source_fit_close=model_known_through[origin] if recipe in RIDGE_LAMBDAS else None,
                    learned=learned, fallback=recipe in RIDGE_LAMBDAS and not learned,
                    score_units="relative_return" if learned else "centered_rank",
                    correlation=_correlation(prediction, y, w) if len(ids) >= 3 else None,
                    rank_ic=_correlation(centered_ranks(prediction), centered_ranks(y), w) if len(ids) >= 3 else None,
                    paired_ordering=(float(np.sign(prediction[1]-prediction[0])*np.sign(y[1]-y[0]))
                        if len(ids) == 2 else None),
                    prediction_mse=float(w@((prediction-y)**2)) if learned else None,
                    null_mse=float(w@(y*y)),
                    raw_mean_excess_return=float(w@labels["values"][j, ids])))
    return result


def _latest_table(features, scores, ridge_ready, model_known_through):
    t = len(features["days"])-1
    result = []
    for s, symbol in enumerate(features["symbols"]):
        groups = {}
        for g, name in enumerate(GROUPS):
            exposure = float(features["exposures"][t, s, g])
            if exposure <= 0:
                continue
            ready = bool(features["ready"][t, s, g])
            groups[name] = dict(exposure=exposure, ready=ready,
                ranks=features["ranked"][t, s, g].tolist() if ready else None,
                scores={recipe: float(scores[recipe][t, s, g]) if ready else None for recipe in RECIPES})
        result.append(dict(symbol=str(symbol), day=str(features["days"][t]),
            raw_features={name: float(features["raw"][t, s, k]) if features["raw_ready"][t, s, k] else None
                for k, name in enumerate(FACTORS)}, groups=groups,
            ridge_fit_close=model_known_through[t],
            ridge_ready={name: bool(mask[t]) for name, mask in ridge_ready.items()}))
    return result


def prepare_scores(panel, *, input_identity=None):
    """Historical calculation: caller must verify inputs and freeze before calling."""
    features = build_features(panel)
    days, symbols = features["days"], features["symbols"]
    labels = build_labels(panel["open"], days, symbols, features["origins"])
    scores = {name: features["ranked"][:, :, :, k].copy() for k, name in enumerate(RANK_RECIPES[:5])}
    scores["rank_mean5"] = features["ranked"].mean(axis=3)
    for name in RIDGE_LAMBDAS:
        scores[name] = np.full(features["ready"].shape, np.nan)
    ridge_ready = {name: np.zeros(len(days), dtype=bool) for name in RIDGE_LAMBDAS}
    monthly, fits, previous = {}, {}, {}
    origins = set(map(int, features["origins"]))
    model_known_through = [None]*len(days)
    latest_fit_day = None
    for t, day in enumerate(days):
        if t in origins:
            rows = training_rows(features, labels, t)
            fits = {name: fit_ridge(rows, lam, days) for name, lam in RIDGE_LAMBDAS.items()}
            for name, fit in fits.items():
                if fit["ready"] and name in previous:
                    fit["effective_coefficient_change_l2"] = float(np.linalg.norm(
                        np.asarray(fit["effective_group_coefficients"])-previous[name]))
                else:
                    fit["effective_coefficient_change_l2"] = None
                if fit["ready"]:
                    previous[name] = np.asarray(fit["effective_group_coefficients"])
            monthly[str(day)] = fits
            latest_fit_day = str(day)
        model_known_through[t] = latest_fit_day
        for name in RIDGE_LAMBDAS:
            fit = fits.get(name, dict(ready=False))
            scores[name][t] = predict_ridge(features, t, fit)
            ridge_ready[name][t] = fit["ready"]
    walkforward = _walkforward_rows(features, labels, scores, ridge_ready, model_known_through)
    return dict(days=days, symbols=symbols, scores=scores, ready=features["ready"],
        features=features["raw"], feature_ready=features["raw_ready"], feature_names=FACTORS,
        ridge_ready=ridge_ready, monthly=monthly, walkforward=walkforward,
        latest=_latest_table(features, scores, ridge_ready, model_known_through),
        diagnostics=dict(version=VERSION, input_identity=input_identity, recipes=RECIPES,
            first_day=str(days[0]), last_day=str(days[-1]), origin_count=len(origins),
            group_counts=features["group_counts"], model_known_through=model_known_through,
            feature_ready_count=features["ready"].any(axis=2).sum(axis=1),
            raw_factor_correlation_note="Short-minus-long is algebraically dependent on R21 and skip12-1; nonlinear ranks retain strong redundancy.",
            outcome_diagnostics="Walkforward labels are descriptive realized outcomes; no future labels enter feature construction or fit admission."))
