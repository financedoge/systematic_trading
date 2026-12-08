"""Read-only statistical report from sealed model scores and fit receipts.

No refitting, model selection or portfolio calculation. Figures and compact
report artifacts are disposable derivatives of the separately hashed evidence.
"""
from __future__ import annotations

from datetime import UTC, datetime
import csv
import html
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from seven_group_momentum_models import FACTORS, GROUPS, RANK_RECIPES, RIDGE_LAMBDAS


PERIODS = {"warmup": ("2012-01-03", "2019-12-31"),
           "training": ("2020-01-02", "2022-12-31"),
           "evaluation": ("2023-01-03", "2026-11-30"),
           "early": ("2023-01-03", "2024-12-31"),
           "later": ("2025-01-01", "2026-11-30")}
GROUP_LABELS = ("Rates", "Credit", "Equity", "Metals / inflation-linked",
                "Industrial commodities", "Energy", "Food")


def _mean(values):
    values = [float(x) for x in values if x is not None and np.isfinite(x)]
    return float(np.mean(values)) if values else None


def summarize_walkforward(rows, *, periods=None):
    """Equal origin averages; maturity must lie inside the period, not just origin."""
    periods = PERIODS if periods is None else periods
    result = {}
    for period, (start, end) in periods.items():
        selected = [row for row in rows if start <= row["origin"] <= end
                    and row["label_known_through"] <= end]
        result[period] = {}
        for recipe in (*RANK_RECIPES, *RIDGE_LAMBDAS):
            result[period][recipe] = {}
            for group in GROUPS:
                subset = [row for row in selected if row["recipe"] == recipe and row["group"] == group]
                learned = [row for row in subset if row["learned"]]
                result[period][recipe][group] = dict(
                    informative_origins=len(subset), unique_etf_origins=len({(r["origin"], s) for r in subset for s in r["members"]}),
                    group_label_rows=sum(r["member_count"] for r in subset),
                    rank_ic=_mean(r["rank_ic"] for r in subset),
                    rank_ic_origins=sum(r["rank_ic"] is not None for r in subset),
                    paired_ordering=_mean(r["paired_ordering"] for r in subset),
                    paired_origins=sum(r["paired_ordering"] is not None for r in subset),
                    min_members=min((r["member_count"] for r in subset), default=None),
                    max_members=max((r["member_count"] for r in subset), default=None),
                    learned_origins=len(learned), fallback_origins=sum(r["fallback"] for r in subset),
                    learned_rank_ic=_mean(r["rank_ic"] for r in learned),
                    learned_mse=_mean(r["prediction_mse"] for r in learned),
                    learned_null_mse=_mean(r["null_mse"] for r in learned))
    return result


def summarize_fits(monthly):
    result = {}
    for recipe in RIDGE_LAMBDAS:
        fits = [(day, row[recipe]) for day, row in sorted(monthly.items()) if row[recipe]["ready"]]
        train = [(day, fit) for day, fit in fits if day <= "2022-12-31"]
        latest = fits[-1] if fits else None
        result[recipe] = dict(first_ready_close=fits[0][0] if fits else None,
            ready_monthly_fits=len(fits), unready_monthly_fits=len(monthly)-len(fits),
            first_replay_fit=dict(day="2019-12-31", fit=monthly["2019-12-31"][recipe])
                if "2019-12-31" in monthly else None,
            last_training_fit=dict(day=train[-1][0], fit=train[-1][1]) if train else None,
            latest_fit=dict(day=latest[0], fit=latest[1]) if latest else None,
            maximum_normal_equation_residual=max((fit["normal_equation_residual"] for _, fit in fits), default=None),
            mean_effective_coefficient_change_l2=_mean(fit.get("effective_coefficient_change_l2") for _, fit in fits))
    return result


def aggregate_forecast_errors(rows, *, periods=None):
    """Average saved member-weighted MSE equally over groups, then origins.

    Rank-unit fallback cannot be compared to return labels and is excluded.
    This summarizes existing causal predictions; it fits no new estimator.
    """
    periods = PERIODS if periods is None else periods
    output = {}
    for period, (start, end) in periods.items():
        output[period] = {}
        for recipe in RIDGE_LAMBDAS:
            eligible = [r for r in rows if r["recipe"] == recipe and start <= r["origin"] <= end
                        and r["label_known_through"] <= end]
            selected = [r for r in eligible if r["learned"]]
            identities = [(r["origin"], r["group"]) for r in selected]
            if len(set(identities)) != len(identities):
                raise ValueError("Duplicate saved origin/group forecast-error record")
            origins = sorted({r["origin"] for r in selected})
            daily = []
            for origin in origins:
                groups = [r for r in selected if r["origin"] == origin]
                errors = np.array([[r["prediction_mse"], r["null_mse"]] for r in groups], dtype=float)
                if not np.isfinite(errors).all() or np.any(errors < 0):
                    raise ValueError("Learned return-error diagnostics must be finite nonnegative values")
                daily.append(errors.mean(axis=0))
            mse, null = np.mean(daily, axis=0).tolist() if daily else (None, None)
            output[period][recipe] = dict(window=[start, end], distinct_origins=len(origins),
                informative_group_origins=len(selected), fallback_group_origins_excluded=sum(r["fallback"] for r in eligible),
                unique_etf_origins=len({(r["origin"], symbol) for r in selected for symbol in r["members"]}),
                expanded_group_label_rows=sum(r["member_count"] for r in selected),
                equal_date_group_mse=mse, equal_date_group_zero_forecast_mse=null,
                relative_zero_forecast_r_squared=1-mse/null if null is not None and null > 0 else None,
                weighting="Existing A-weighted member MSE, equal informative groups within each origin, equal origins.",
                interpretation="Negative relative R-squared means worse squared forecast error than a zero within-group relative-return forecast.")
    return output


def _number(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}"


def _table(headers, rows):
    head = "".join("<th>"+html.escape(str(x))+"</th>" for x in headers)
    body = "".join("<tr>"+"".join("<td>"+html.escape(str(x))+"</td>" for x in row)+"</tr>" for row in rows)
    return '<div class="scroll model-scroll"><table><thead><tr>'+head+"</tr></thead><tbody>"+body+"</tbody></table></div>"


def latest_rank_rows(latest, symbols, exposures, admitted, mapped, scores, ready, selection, surface):
    """Diagnostic ranking of the saved latest scores, with no allocation or refit."""
    from seven_group_momentum_portfolio import select_union
    if [row["symbol"] for row in latest] != list(map(str, symbols)):
        raise ValueError("Latest rank table identity differs from published symbol order")
    winners = {}
    selected = {}
    for family in ("rank", "linear"):
        selected[family] = selection["families"][family]["selected"]
        spec = surface["models"][selected[family].split("__")[0]]
        union, audit = select_union(symbols, exposures, scores[spec["score"]], ready, admitted, mapped,
                                    width=spec["width"])
        winners[family] = dict(union=union, groups=audit["group_winner_matrix"])
    rows = []
    for j, item in enumerate(latest):
        for g, group in enumerate(GROUPS):
            grouped = item["groups"].get(group)
            ranks = grouped["ranks"] if grouped and grouped["ranks"] is not None else [None]*5
            row = dict(date=item["day"], symbol=item["symbol"], group=group,
                exposure=float(exposures[j, g]), group_member=bool(exposures[j, g] > 0),
                admitted_at_close=bool(admitted[j]), mapping_ready=bool(mapped[j]),
                feature_ready_all5=all(item["raw_features"][f] is not None for f in FACTORS),
                score_ready=bool(ready[j, g]), cash_reference=item["symbol"] in ("BIL", "URTH"),
                fit_known_through=item["ridge_fit_close"])
            row.update({"raw_"+f: item["raw_features"][f] for f in FACTORS})
            row.update({"rank_"+f: ranks[k] for k, f in enumerate(FACTORS)})
            row.update({"score_"+name: float(values[j, g]) if ready[j, g] else None for name, values in scores.items()})
            row.update({"fit_ready_"+name: value for name, value in item["ridge_ready"].items()})
            for family in ("rank", "linear"):
                row[family+"_selected_policy"] = selected[family]
                row[family+"_group_winner"] = bool(winners[family]["groups"][j, g])
                row[family+"_whole_etf_union"] = bool(winners[family]["union"][j])
                row[family+"_carried_exposure"] = bool(exposures[j, g] > 0
                    and winners[family]["union"][j] and not winners[family]["groups"][j, g])
            rows.append(row)
    return rows


def _save_figure(fig, path):
    fig.savefig(path, dpi=145, bbox_inches="tight")
    plt.close(fig)


def _ic_figure(summary, recipe, path):
    recipes = (*RANK_RECIPES, recipe)
    values = np.array([[summary["evaluation"][r][g]["rank_ic"]
                        if summary["evaluation"][r][g]["rank_ic"] is not None else np.nan
                        for r in recipes] for g in GROUPS])
    fig, ax = plt.subplots(figsize=(11, 4.7))
    cmap = plt.get_cmap("RdBu_r").copy()
    cmap.set_bad("#e6e6e6")
    plot = ax.imshow(values, cmap=cmap, vmin=-.5, vmax=.5, aspect="auto")
    ax.set_xticks(range(len(recipes)), [r.replace("rank_", "") for r in recipes], rotation=25, ha="right")
    ax.set_yticks(range(7), GROUP_LABELS)
    for g in range(7):
        for k in range(len(recipes)):
            ax.text(k, g, _number(values[g, k]) if np.isfinite(values[g, k]) else "n/a", ha="center", va="center", fontsize=8)
    ax.set_title("Chronological evaluation: mean within-group rank IC (at least 3 members)")
    fig.colorbar(plot, ax=ax, label="Average monthly rank IC")
    _save_figure(fig, path)


def _coefficient_figure(monthly, recipe, path):
    rows = [(day, row[recipe]) for day, row in sorted(monthly.items()) if row[recipe]["ready"]]
    fig, axes = plt.subplots(4, 2, figsize=(12, 10), sharex=True)
    if rows:
        dates = np.array([day for day, _ in rows], dtype="datetime64[D]")
        for g, ax in enumerate(axes.ravel()):
            values = np.array([fit["effective_group_coefficients"][g] if g < 7
                               else fit["shared_coefficients"] for _, fit in rows])
            for k, factor in enumerate(FACTORS):
                ax.plot(dates, values[:, k], label=factor, lw=1)
            ax.axvline(np.datetime64("2023-01-03"), color="#333", ls="--", lw=.7)
            ax.axhline(0, color="#999", lw=.5)
            ax.set_title(GROUP_LABELS[g] if g < 7 else "Shared coefficients")
            ax.grid(alpha=.18)
        axes[0, 0].legend(fontsize=7, ncol=2)
    else:
        axes[0, 0].text(.1, .5, "No qualified learned fit; rank fallback only")
    fig.suptitle(recipe+": held monthly effective group coefficients (return units)")
    fig.tight_layout()
    _save_figure(fig, path)


def _correlation_figure(fits, recipe, path):
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    for ax, key, title in zip(axes, ("last_training_fit", "latest_fit"), ("Last training-period fit", "Latest fit")):
        row = fits[recipe][key]
        if not row:
            ax.text(.15, .5, "No ready fit")
            ax.set_axis_off()
            continue
        matrix = np.array([[np.nan if v is None else v for v in line] for line in row["fit"]["factor_correlations"]])
        ax.imshow(matrix, vmin=-1, vmax=1, cmap="RdBu_r")
        ax.set_xticks(range(5), FACTORS, rotation=35, ha="right", fontsize=8)
        ax.set_yticks(range(5), FACTORS, fontsize=8)
        ax.set_title(title+"\n"+row["day"])
        for i in range(5):
            for j in range(5):
                ax.text(j, i, f"{matrix[i,j]:.2f}" if np.isfinite(matrix[i,j]) else "n/a", ha="center", va="center", fontsize=8)
    fig.suptitle("Weighted training feature correlations; fifth factor is a redundancy diagnostic")
    fig.tight_layout()
    _save_figure(fig, path)


def _readiness_figure(days, diagnostics, path):
    counts = np.asarray(diagnostics["group_counts"], dtype=int)
    mask = days >= "2020-01-02"
    fig, ax = plt.subplots(figsize=(11, 4))
    for g, name in enumerate(GROUP_LABELS):
        ax.plot(days[mask].astype("datetime64[D]"), counts[mask, g], label=name, lw=.9)
    ax.axhline(2, color="#777", lw=.6, ls="--")
    ax.set(title="Qualified within-group choices at each close", ylabel="Ready ETFs",
           xlabel="Whole ETFs may appear in several groups")
    ax.legend(ncol=3, fontsize=8)
    ax.grid(alpha=.2)
    _save_figure(fig, path)


def report_model_diagnostics(study):
    """Return summary, embeddable HTML and artifact paths from saved evidence."""
    receipt = study.read(study.OUT/"score-receipt.json")
    for path, expected in receipt["artifacts"].items():
        if study.digest(study.ROOT/path) != expected:
            raise ValueError("Model evidence hash changed: "+path)
    selection = study.read(study.OUT/"selection.json")
    selected_name = selection["families"]["linear"]["selected"]
    model_name = selected_name.split("__")[0]
    recipe = study.SURFACE["models"][model_name]["score"]
    if recipe not in RIDGE_LAMBDAS:
        raise ValueError("Training-selected linear policy must identify a frozen ridge recipe")
    audit = study.gzread(study.WORK/"model-audit.json.gz")
    with np.load(study.WORK/"scores.npz", allow_pickle=False) as arrays:
        days = arrays["days"].astype(str)
        symbols = arrays["symbols"].astype(str)
        latest_scores = {name: arrays[name][-1].copy() for name in (*RANK_RECIPES, *RIDGE_LAMBDAS)}
        latest_ready = arrays["ready"][-1].copy()
        readiness = {}
        for name in RIDGE_LAMBDAS:
            mask = arrays["ready_"+name].astype(bool)
            readiness[name] = {period: dict(days=int(((days >= start) & (days <= end)).sum()),
                learned_days=int(mask[(days >= start) & (days <= end)].sum()),
                fallback_days=int((~mask[(days >= start) & (days <= end)]).sum()))
                for period, (start, end) in PERIODS.items()}
    model_inputs = study.WORK/"model-inputs.npz"
    input_receipt = study.read(study.OUT/"model-input-receipt.json")
    input_key = str(model_inputs.relative_to(study.ROOT))
    if study.digest(model_inputs) != input_receipt["artifacts"][input_key]:
        raise ValueError("Published model input panel changed before latest-rank diagnostics")
    with np.load(model_inputs, allow_pickle=False) as arrays:
        if not np.array_equal(arrays["symbols"].astype(str), symbols) or str(arrays["days"][-1]) != days[-1]:
            raise ValueError("Latest source/score panel identity mismatch")
        latest_rows = latest_rank_rows(audit["latest"], symbols, arrays["exposures"][-1],
            arrays["admitted_at_close"][-1], arrays["mapping_ready"][-1], latest_scores,
            latest_ready, selection, study.SURFACE)
    csv_path = study.OUT/"latest-rank-table.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(latest_rows[0]))
        writer.writeheader()
        writer.writerows(latest_rows)
    summary = dict(selected_linear_policy=selected_name, selected_recipe=recipe,
        walkforward=summarize_walkforward(audit["walkforward"]), fits=summarize_fits(audit["monthly"]),
        aggregate_forecast_errors=aggregate_forecast_errors(audit["walkforward"]),
        readiness=readiness, latest=audit["latest"],
        interpretations=["Training-fit metrics reuse the fitted labels and are optimistic; walk-forward metrics use only models fitted before the label.",
            "2023–2026 is chronological development evidence on a repeatedly researched sample, not a new untouched holdout.",
            "Mean rank IC needs at least3 group members;2-member groups have a separate paired-ordering diagnostic; singleton groups provide no cross-sectional evidence.",
            "Mixed ETF rows, overlapping21-session labels and successive rolling fits are dependent. No independent-row p-values are reported.",
            "A group with no historical contrasts borrows the shared coefficient; a nonzero effective coefficient does not prove group-specific estimation.",
            "The 24-origin readiness minimum applies to the pooled model, not separately to every group. "
            "A ready pooled fit may have only a few informative commodity origins; the first replay, end-training and latest snapshots expose those counts.",
            "The short-minus-long factor is an explicit reversal/redundancy diagnostic; correlations and coefficients cannot establish independent causal effects.",
            "Forecasts are centered relative group returns; common BIL return cancels after centering. Rank fallback uses rank units, so return MSE excludes fallback."])
    figures = {"ic": "model-factor-ic.png", "coefficients": "model-coefficients.png",
               "correlations": "model-collinearity.png", "readiness": "model-choice-counts.png"}
    _ic_figure(summary["walkforward"], recipe, study.OUT/figures["ic"])
    _coefficient_figure(audit["monthly"], recipe, study.OUT/figures["coefficients"])
    _correlation_figure(summary["fits"], recipe, study.OUT/figures["correlations"])
    _readiness_figure(days, audit["diagnostics"], study.OUT/figures["readiness"])
    rows = []
    for g, group in enumerate(GROUPS):
        for name in (*RANK_RECIPES, recipe):
            a = summary["walkforward"]["training"][name][group]
            b = summary["walkforward"]["evaluation"][name][group]
            rows.append([GROUP_LABELS[g], name, _number(a["rank_ic"]), a["rank_ic_origins"],
                _number(b["rank_ic"]), b["rank_ic_origins"], _number(b["paired_ordering"]), b["paired_origins"], b["fallback_origins"]])
    fragment = "<h2>Factor and learned-model diagnostics</h2><p>"+html.escape(" ".join(summary["interpretations"]))+"</p>"
    fragment += _table(["Group", "Recipe", "Training walk-forward IC", "Dates", "Evaluation IC", "Dates", "Two-member ordering", "Pair dates", "Fallback dates"], rows)
    fit_rows = []
    for name in RIDGE_LAMBDAS:
        item = summary["fits"][name]
        fit_rows.append([name, item["first_ready_close"], item["ready_monthly_fits"],
            readiness[name]["training"]["fallback_days"], readiness[name]["evaluation"]["fallback_days"],
            _number(item["mean_effective_coefficient_change_l2"], 5)])
    fragment += "<h3>Monthly learning readiness</h3>"+_table(["Recipe", "First learned fit close", "Ready fits", "Training fallback days", "Evaluation fallback days", "Mean coefficient drift L2"], fit_rows)
    in_sample = []
    snapshot_labels = dict(first_replay_fit="First replay fit", last_training_fit="End-training fit", latest_fit="Latest fit")
    forecast_comparison = []
    summary["in_sample_snapshots"] = []
    for label in snapshot_labels:
        saved = summary["fits"][recipe][label]
        if saved and saved["fit"]["ready"]:
            fit = saved["fit"]
            summary["in_sample_snapshots"].append(dict(snapshot=label, fit_close=saved["day"],
                distinct_training_origins=fit["training_dates"], mse=fit["training_mse"],
                zero_forecast_mse=fit["training_null_mse"], relative_zero_forecast_r_squared=fit["training_r_squared"],
                interpretation="In-sample training-window fit; optimistic and not a held-out forecast score."))
            forecast_comparison.append([snapshot_labels[label]+" — in sample", saved["day"], fit["training_dates"],
                _number(fit["training_mse"], 7), _number(fit["training_null_mse"], 7),
                _number(100*fit["training_r_squared"], 2)+"%" if fit["training_r_squared"] is not None else "—"])
            for g, group in enumerate(GROUPS):
                row = saved["fit"]["group_training_diagnostics"][group]
                group_dates = saved["fit"]["group_distinct_dates"][group]
                if group_dates != row["dates"]:
                    raise ValueError("Saved group training-origin counts disagree")
                in_sample.append([snapshot_labels[label], saved["day"], GROUP_LABELS[g],
                    saved["fit"]["training_dates"], group_dates, saved["fit"]["group_rows"][group],
                    _number(row["rank_ic"]), row["rank_ic_dates"],
                    _number(row["paired_ordering"]), row["paired_dates"], _number(row["mse"], 6)])
    for period in ("training", "evaluation"):
        errors = summary["aggregate_forecast_errors"][period][recipe]
        forecast_comparison.append([period.title()+" — walk-forward", " to ".join(errors["window"]),
            errors["distinct_origins"], _number(errors["equal_date_group_mse"], 7),
            _number(errors["equal_date_group_zero_forecast_mse"], 7),
            _number(100*errors["relative_zero_forecast_r_squared"], 2)+"%"
                if errors["relative_zero_forecast_r_squared"] is not None else "—"])
    fragment += "<h3>Relative-return forecast errors</h3><p>These averages use equal monthly origins and equal informative groups "
    fragment += "within each origin, retaining the original exposure-weighted member errors. Negative relative R² means the "
    fragment += "forecast is worse than predicting zero within-group relative return. Rank fallback is excluded because its units differ. "
    fragment += "In-sample rows describe each fitted rolling training window; walk-forward rows describe the stated chronological windows. "
    fragment += "They are different samples, and positive ranking evidence does not establish calibrated return forecasts.</p>"
    fragment += _table(["Evidence", "Fit close / forecast window", "Distinct origins", "Forecast MSE", "Zero-forecast MSE", "Relative R²"], forecast_comparison)
    fragment += "<h3>In-sample fit diagnostic — optimistic, not walk-forward</h3>"+_table(
        ["Snapshot", "Fit close", "Group", "Pooled distinct origins", "Group distinct origins", "Group-label rows",
         "Fit rank IC", "IC origins", "Paired ordering", "Pair origins", "Fit MSE"], in_sample)
    fragment += "".join('<figure><img alt="'+html.escape(key)+'" src="'+name+'"></figure>' for key, name in figures.items())
    raw_rows, rank_rows = [], []
    for item in audit["latest"]:
        raw_rows.append([item["symbol"], *[_number(item["raw_features"][f], 4) for f in FACTORS]])
        for group, row in item["groups"].items():
            rank_rows.append([item["symbol"], group, _number(row["exposure"]), row["ready"],
                *[_number(value) for value in (row["ranks"] if row["ranks"] is not None else [None]*5)],
                *[_number(row["scores"][name], 5) for name in ("rank_mean5", *RIDGE_LAMBDAS)]])
    fragment += "<h3>Latest raw momentum features: "+html.escape(str(days[-1]))+"</h3>"+_table(["ETF", *FACTORS], raw_rows)
    fragment += "<h3>Latest group ranks and learned scores</h3>"+_table(
        ["ETF", "Group", "Exposure", "Ready", *FACTORS, "Mean5", *RIDGE_LAMBDAS], rank_rows)
    fragment += "<p>All latest values are completed-close diagnostics, earliest executable next session. "
    fragment += "Missing group mappings have no group rows; no current exposure is backfilled. Latest forecast readiness is recorded in the downloadable JSON.</p>"
    summary_path = study.OUT/"model-diagnostics-summary.json"
    html_path = study.OUT/"model-diagnostics.html"
    study.write(summary_path, summary)
    html_path.write_text('<!doctype html><meta charset="utf-8"><title>Momentum model diagnostics</title>'
        '<style>body{font:15px system-ui;max-width:1200px;margin:30px auto;padding:0 16px;color:#243342}'
        '.model-scroll{overflow-x:auto}table{border-collapse:collapse;font-size:12px;width:100%}'
        'th,td{padding:7px;border-bottom:1px solid #ddd;text-align:right;white-space:nowrap}'
        'th:first-child,td:first-child{text-align:left}img{max-width:100%;height:auto}figure{margin:22px 0}</style>'+fragment,
        encoding="utf8")
    files = [summary_path, html_path, csv_path, *[study.OUT/name for name in figures.values()]]
    manifest = dict(created_at=datetime.now(UTC).isoformat(), source="saved scores, fit receipts and labels only; no refit",
        score_receipt_sha256=study.digest(study.OUT/"score-receipt.json"),
        model_input_receipt_sha256=study.digest(study.OUT/"model-input-receipt.json"),
        selection_sha256=study.digest(study.OUT/"selection.json"), symbols=len(symbols),
        artifacts={str(path.relative_to(study.ROOT)): study.digest(path) for path in files})
    study.write(study.OUT/"model-report-manifest.json", manifest)
    return dict(summary=summary, html=fragment, figures=figures,
        paths=[str(path) for path in files], manifest=manifest)
