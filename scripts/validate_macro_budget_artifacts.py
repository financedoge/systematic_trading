"""Read-only independent identities for frozen daily budget/duration artifacts."""
from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

import research_macro_budget_duration_v2 as st


def inspect(arrays, tapes, audit, old):
    days, symbols = arrays['days'].tolist(), arrays['symbols'].tolist()
    if len(symbols) != 52 or len(audit) != len(days) or set(tapes) != set(st.MODELS):
        raise ValueError('Full input/target inventory mismatch')
    np.testing.assert_array_equal(tapes['old_strategic'], old)
    checked, active, missing = 0, 0, 0
    maxima = dict(target_norm=0., duration_equation_error=0., group_risk_error=0.)
    for i, (day, row) in enumerate(zip(days, audit, strict=True)):
        if row['day'] != day:
            raise ValueError('Daily audit alignment mismatch')
        matrix = np.asarray(row['exposure_matrix'], float)
        mapping = np.asarray(row['mapping_ready'], bool)
        if matrix.shape != (52, 7) or not np.isfinite(matrix).all() or np.any(matrix < 0):
            raise ValueError('Invalid exposure matrix')
        np.testing.assert_allclose(matrix.sum(axis=1), mapping.astype(float), atol=1e-10)
        for j, symbol in enumerate(symbols):
            evidence = row['mapping_sources'][symbol]
            if mapping[j] and evidence.get('as_of'):
                decision = date.fromisoformat(day)
                public = date.fromisoformat(evidence['public_date'])
                report = date.fromisoformat(evidence['as_of'])
                if not public < decision or not 0 <= (decision-report).days <= 180 or (decision-public).days > 120:
                    raise ValueError('Mixed-fund mapping point-in-time/age gate failed')
        bonds, ready = np.asarray(row['bond_mask'], bool), np.asarray(row['duration_ready'], bool)
        norms = np.array([v if v is not None else np.nan for v in row['duration_norm']], float)
        if np.any(~np.isfinite(norms[ready])) or np.any(norms[ready] < 0) or np.any(ready & ~bonds):
            raise ValueError('Invalid ready duration observations')
        for j, symbol in enumerate(symbols):
            if not ready[j]:
                continue
            entry = row['duration_sources'][symbol]
            source = entry.get('source', entry)
            if not source or not source.get('monetary_unit_verified'):
                raise ValueError('Missing qualified monetary units')
            public, report = date.fromisoformat(source['public_date']), date.fromisoformat(source['as_of'])
            decision = date.fromisoformat(day)
            if not public < decision or not 0 <= (decision-report).days <= 180 or (decision-public).days > 120:
                raise ValueError('Duration point-in-time/age gate failed')
        base = np.asarray(tapes['seven_sleeves'][i], float)
        expected_availability = base.copy()
        expected_availability[bonds & ~ready] = 0
        np.testing.assert_array_equal(tapes['availability_only'][i], expected_availability)
        known = bonds & ready
        before = float(expected_availability[known]@norms[known])
        for name, cap in [('duration_1_5pct', .015), ('duration_2pct', .02), ('duration_3pct', .03)]:
            expected = expected_availability.copy()
            expected[known] *= min(1., cap/before) if before > 0 else 1.
            actual = np.asarray(tapes[name][i], float)
            error = float(np.max(np.abs(expected-actual)))
            maxima['duration_equation_error'] = max(maxima['duration_equation_error'], error)
            np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-12)
            norm = float(actual[known]@norms[known])
            if norm > cap+1e-12:
                raise ValueError('Frozen duration cap failed')
            if name == 'duration_2pct':
                maxima['target_norm'] = max(maxima['target_norm'], norm)
        if day >= st.START:
            active += before > .02+1e-12
            missing += bool(np.any(base[bonds & ~ready] > 0))
        for name in st.MODELS:
            weights = np.asarray(tapes[name][i], float)
            if (weights.shape != (52,) or not np.isfinite(weights).all() or np.any(weights < 0)
                    or weights.max() > .45+1e-12 or weights.sum() > .98+1e-12
                    or weights[symbols.index('BIL')] != 0 or np.any(weights[~arrays['admitted_at_close'][i]] > 0)):
                raise ValueError('Target admission/name/gross/cash benchmark contract failed')
            if name != 'old_strategic' and np.any(weights[~mapping] > 0):
                raise ValueError('Unqualified group exposure used')
            if day < st.START or not np.any(weights):
                continue
            indices = np.flatnonzero(weights > 0)
            history = arrays['close'][i-62:i+1, indices]/arrays['close'][i-63:i, indices]-1
            # Independent sample/shrink calculation, without the allocation helper.
            sigma = np.atleast_2d(np.cov(history, rowvar=False, ddof=1))*252
            sigma = .9*sigma+.1*np.diag(np.diag(sigma))+1e-10*np.eye(len(indices))
            w = weights[indices]
            variance = float(w@sigma@w)
            contribution = w*(sigma@w)/variance if variance > 0 else np.zeros(len(w))
            group = matrix[indices].T@contribution
            recorded = np.array(row['models'][name]['achieved_group_risk'], float)
            error = float(np.max(np.abs(group-recorded)))
            maxima['group_risk_error'] = max(maxima['group_risk_error'], error)
            np.testing.assert_allclose(group, recorded, atol=1e-9, rtol=0)
            checked += 1
    return dict(rows=len(days), symbols=len(symbols), model_risk_identities=checked,
        primary_cap_active_sessions=active, primary_missing_duration_sessions=missing,
        maximum_errors=maxima, old_target_exact=True,
        checks=['Qualified exposure sums and full52 inventory', 'Strict historical publication and180/120day ages',
            'Verified monetary units and nonnegative sensitivity norms', 'Matched missing-data cash and all three independent cap equations',
            'Full-target dated admission, gross/name limits and BIL exclusion', 'Independent shrunk covariance Euler group-risk identity'])


def main():
    st.verify_targets()
    arrays = dict(np.load(st.parent.WORK/'inputs.npz', allow_pickle=False))
    tapes = dict(np.load(st.WORK/'targets.npz', allow_pickle=False))
    old = np.load(st.parent.WORK/'targets.npz', allow_pickle=False)['strategic']
    result = inspect(arrays, tapes, st.gzread(st.WORK/'target-audit.json.gz'), old)
    st.write(st.OUT/'artifact-validation.json', dict(status='passed', completed_at=datetime.now(UTC).isoformat(),
        validator_sha256=st.digest(Path(__file__)), target_receipt_sha256=st.digest(st.OUT/'target-receipt.json'), **result))
    print('Independent artifact validation passed:', result, flush=True)


if __name__ == '__main__':
    main()
