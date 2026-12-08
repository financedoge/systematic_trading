"""Whole-ETF within-group momentum selection; pure, research-only portfolio math.

Mixed ETFs are inseparable securities. Group rankings select a union of complete
ETF exposure rows; allocation reuses the pinned seven-budget v2 optimizer.
No price acquisition, fitting, recurring service, execution or publication occurs.
"""
from __future__ import annotations

import math
from collections import OrderedDict
from copy import deepcopy
import numpy as np

import macro_budget_duration_core_v2 as parent_core

VERSION = "seven-group-momentum-portfolio-v1"
GROUPS = parent_core.GROUPS
WIDTHS = ("top2", "top_half")
CONTRACT = dict(version=VERSION, status="reviewed_pre_outcome", groups=GROUPS,
    widths={"top2":"min(2, ready candidate count)", "top_half":"ceil(ready candidate count / 2), minimum1 when any candidate"},
    scores="One finite scalar per ETF/group; higher is better; upstream fixed factors or frozen causal model.",
    candidates="Published price/liquidity admission AND qualified mapping AND group-specific score readiness; BIL/URTH excluded.",
    membership="Every strictly positive qualified exposure fraction; no fitted membership cutoff or fractional sleeve trades.",
    ties="Descending exact score, then ascending lexical ticker; fixed width, no rank jitter.",
    union="Keep whole ETF if selected in any group, preserving its entire original exposure row.",
    carry_through="A union winner may retain exposure in another group where it lost or had no ready score; explicitly audited.",
    allocation="Unchanged macro-budget-duration-core-v2 projection, maximum entropy and weighted ERC over selected whole ETF rows.",
    positivity="Pure cross-sectional ordering; no absolute-positive-momentum gate.",
    missing="No score imputation or old-score fallback here. No ready candidates means no group winner; report group coverage and cash.",
    monitoring="Per-group score/rank/readiness/selection counts, union carry-through, pre/post-selection group coverage, projection errors, concentration, cash and turnover.",
    baseline="Exact saved unfiltered seven_sleeves targets; never recomputed through selection.",
    projection_cache="Bounded LRU keyed by exact unique exposure profiles and counts; no rounding. Parent v2 solves canonical rows once, asset budgets remapped to original ETF order; no source monkeypatch.")


def _aligned(symbols, exposures, scores, score_ready, admitted, mapping_ready):
    names = tuple(map(str, symbols))
    n = len(names)
    if len(set(names)) != n:
        raise ValueError("Unique aligned ticker identities are required")
    A = np.asarray(exposures, dtype=float)
    values = np.asarray(scores, dtype=float)
    ready = np.asarray(score_ready, dtype=bool)
    admitted = np.asarray(admitted, dtype=bool)
    mapped = np.asarray(mapping_ready, dtype=bool)
    if A.shape != (n,7) or values.shape != A.shape or ready.shape != A.shape or admitted.shape != (n,) or mapped.shape != (n,):
        raise ValueError("Aligned ETF x seven-group scores/exposures and ETF admission flags required")
    if np.any(ready & ~np.isfinite(values)):
        raise ValueError("A ready score must be finite; no silent substitution")
    parent_core._exposures(A[mapped])
    eligible = admitted & mapped & np.array([name not in ("BIL","URTH") for name in names])
    return names, A, values, ready, eligible


def select_union(symbols, exposures, scores, score_ready, admitted, mapping_ready, *, width):
    """Return whole-ETF selection mask and group-specific causal audit.

Inputs are a single completed-close snapshot. Upstream providers own score
lookbacks, fitting, labels and availability. This function cannot read the future.
"""
    if width not in WIDTHS:
        raise ValueError("Width must be a declared top2 or top_half rule")
    names,A,values,ready,eligible = _aligned(symbols,exposures,scores,score_ready,admitted,mapping_ready)
    n = len(names)
    candidate = eligible[:,None] & (A>0) & ready
    chosen = np.zeros((n,7),dtype=bool)
    ranks = np.zeros((n,7),dtype=int)
    group_audit = {}
    for g,group in enumerate(GROUPS):
        members = sorted(np.flatnonzero(candidate[:,g]), key=lambda j:(-values[j,g],names[j]))
        k = min(2,len(members)) if width == "top2" else math.ceil(len(members)/2)
        for rank,j in enumerate(members,1):
            ranks[j,g] = rank
        chosen[members[:k],g] = True
        group_audit[group] = dict(candidate_count=len(members),selected_count=k,
            ranked_symbols=[names[j] for j in members], selected_symbols=[names[j] for j in members[:k]],
            score_values={names[j]:float(values[j,g]) for j in members},
            minimum_selected_score=float(values[members[k-1],g]) if k else None)
    selected = chosen.any(axis=1)
    available_before = np.any(A[eligible]>0,axis=0)
    available_after = np.any(A[selected]>0,axis=0)
    carry = selected[:,None] & (A>0) & ~chosen
    carry_lost = carry & candidate
    carry_missing = carry & ~ready
    per_asset = []
    for j,name in enumerate(names):
        per_asset.append(dict(symbol=name,eligible=bool(eligible[j]),selected=bool(selected[j]),
            won_groups=[GROUPS[g] for g in np.flatnonzero(chosen[j])],
            carried_lost_groups=[GROUPS[g] for g in np.flatnonzero(carry_lost[j])],
            carried_unready_score_groups=[GROUPS[g] for g in np.flatnonzero(carry_missing[j])],
            ranks={GROUPS[g]:int(ranks[j,g]) for g in np.flatnonzero(ranks[j])},
            exposures={GROUPS[g]:float(A[j,g]) for g in np.flatnonzero(A[j]>0)} if eligible[j] else {}))
    audit = dict(version=VERSION,width=width,groups=group_audit,assets=per_asset,
        selected_symbols=[names[j] for j in np.flatnonzero(selected)],
        selected_indices=np.flatnonzero(selected),eligible_indices=np.flatnonzero(eligible),
        candidate_matrix=candidate,group_winner_matrix=chosen,ranks=ranks,
        available_groups_before=available_before,available_groups_after=available_after,
        groups_lost_after_selection=[GROUPS[g] for g in np.flatnonzero(available_before & ~available_after)],
        carried_lost_group_exposures=int(carry_lost.sum()),carried_unready_group_exposures=int(carry_missing.sum()),
        whole_etf_union=True,absolute_momentum_filter=False)
    return selected,audit


class ProjectionCache:
    """Cache only invariant geometry, never returns, scores or asset identity."""
    def __init__(self, maximum_entries=2048):
        if maximum_entries < 1:
            raise ValueError("Positive bounded cache capacity required")
        self.maximum_entries=maximum_entries
        self.entries=OrderedDict()
        self.hits=0
        self.misses=0

    def project(self, exposures):
        A=parent_core._exposures(exposures)
        if len(A)==0:
            return parent_core.project_risk_budgets(A)
        profiles,inverse,counts=np.unique(A,axis=0,return_inverse=True,return_counts=True)
        key=(profiles.shape,profiles.tobytes(),counts.tobytes())
        if key in self.entries:
            canonical=self.entries.pop(key);self.entries[key]=canonical;self.hits+=1
        else:
            canonical=parent_core.project_risk_budgets(np.repeat(profiles,counts,axis=0))
            self.entries[key]=deepcopy(canonical);self.misses+=1
            if len(self.entries)>self.maximum_entries:
                self.entries.popitem(last=False)
        result=deepcopy(canonical)
        offsets=np.r_[0,np.cumsum(counts)[:-1]]
        result['asset_budgets']=canonical['asset_budgets'][offsets][inverse].copy()
        result['projected_group_risk']=A.T@result['asset_budgets']
        result['projection_error']=result['projected_group_risk']-result['desired_group_risk']
        return result


def _allocate_cached(history, matrix, cache, gross, name_cap):
    """Exact parent allocation equations with a supplied certified projection."""
    projection=cache.project(matrix)
    budgets=projection['asset_budgets']
    active=np.flatnonzero(budgets>1e-12)
    weights,before_cap=np.zeros(len(matrix)),np.zeros(len(matrix))
    covariance_matrix=parent_core.covariance(history) if len(matrix) else np.zeros((0,0))
    iterations=0
    available_count=int(projection['available'].sum())
    if len(active):
        relative,iterations=parent_core.weighted_erc(covariance_matrix[np.ix_(active,active)],budgets[active])
        before_cap[active]=relative*gross*available_count/7
        weights=np.minimum(before_cap,name_cap)
    before_rc=parent_core.risk_contributions(before_cap,covariance_matrix) if len(matrix) else np.array([])
    actual_rc=parent_core.risk_contributions(weights,covariance_matrix) if len(matrix) else np.array([])
    group_rc=matrix.T@actual_rc
    expected_before=matrix.T@before_rc
    if len(active) and np.max(np.abs(expected_before-projection['projected_group_risk']))>1e-8:
        raise ValueError('Cached weighted ERC failed projected group-risk reconciliation')
    return weights,dict(projection=projection,covariance=covariance_matrix,weights_before_cap=before_cap,
        asset_risk_contributions=actual_rc,achieved_group_risk=group_rc,
        group_risk_error=group_rc-projection['desired_group_risk'],uncapped_group_risk=expected_before,
        nominal_equal_group_budget=np.full(7,1/7),annualized_variance=float(weights@covariance_matrix@weights),
        erc_iterations=iterations,gross=float(weights.sum()),cash=float(1-weights.sum()),base_cash=1-gross,
        reserved_missing_group_cash=gross*(7-available_count)/7,cap_cash=float((before_cap-weights).sum()))


def allocate_selected(returns, exposures, selected, *, gross=.98, name_cap=.45, projection_cache=None):
    """Reuse parent math exactly; unselected ETF weight remains zero."""
    history,A,mask = np.asarray(returns,dtype=float),np.asarray(exposures,dtype=float),np.asarray(selected,dtype=bool)
    if mask.ndim != 1 or A.shape != (len(mask),7) or history.shape != (63,len(mask)):
        raise ValueError("Aligned63-return history, exposures and selection mask required")
    if not np.isfinite(history[:,mask]).all():
        raise ValueError("Selected covariance history must be complete; no imputation")
    if not 0<gross<=1 or not 0<name_cap<=1:
        raise ValueError("Unlevered gross and name caps required")
    if projection_cache is None:
        local,diagnostics=parent_core.allocate(history[:,mask],A[mask],gross=gross,name_cap=name_cap)
    else:
        local,diagnostics=_allocate_cached(history[:,mask],A[mask],projection_cache,gross,name_cap)
    weights=np.zeros(len(mask));weights[mask]=local
    return weights,dict(diagnostics,selected_indices=np.flatnonzero(mask),
        selected_exposures=A[mask].copy(),full_target=weights.copy(),parent_core_version=parent_core.VERSION)


def original_unfiltered_target(saved_target):
    return parent_core.original_strategic_target(saved_target)
