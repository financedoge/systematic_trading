"""Read-only geometry failure reproduction; no fits, allocation or backtest."""
from datetime import UTC, date, datetime
import traceback
import numpy as np
import research_seven_group_momentum as study
from systematic_trading.live.trading_calendar import next_us_trading_day


def main():
    study.verify_scores()
    paths = [study.parent.parent.WORK/'inputs.npz', study.parent.WORK/'qualified-inputs.npz', study.WORK/'scores.npz']
    arrays, inputs, scores = [dict(np.load(path, allow_pickle=False)) for path in paths]
    cache = study.portfolio.ProjectionCache()
    names = arrays['symbols'].tolist()
    score_indices = np.flatnonzero(scores['parent_row_index'] >= 0)
    checked = 0
    for index, day in enumerate(arrays['days']):
        nextday = str(next_us_trading_day(date.fromisoformat(str(day))))
        if nextday < study.START:
            continue
        s = int(score_indices[index])
        A, mapped = inputs['exposures'][index], inputs['mapping_ready'][index]
        admitted = arrays['admitted_at_close'][index]
        eligible = admitted & mapped & np.array([name not in ('BIL', 'URTH') for name in names])
        available = scores['ready'][s].any(axis=1)
        masks = []
        if not np.array_equal(available, eligible):
            masks.append(('score_available', available))
        for model, spec in study.SURFACE['models'].items():
            if spec['kind'] == 'selected':
                selected, _ = study.portfolio.select_union(names, A, scores[spec['score']][s],
                    scores['ready'][s], admitted, mapped, width=spec['width'])
                masks.append((model, selected))
        for model, selected in masks:
            checked += 1
            try:
                cache.project(A[selected])
            except ValueError as error:
                directory = study.WORK/'diagnostics'
                directory.mkdir(exist_ok=True)
                path = directory/'projection-failure.npz'
                profiles, counts = np.unique(A[selected], axis=0, return_counts=True)
                np.savez_compressed(path, exposures=A[selected], profiles=profiles, counts=counts,
                    selected_indices=np.flatnonzero(selected), symbols=np.asarray(names)[selected])
                receipt = dict(recorded_at=datetime.now(UTC).isoformat(), known_through=str(day),
                    signal_session=nextday, model=model, index=index, score_index=s,
                    selected_symbols=np.asarray(names)[selected].tolist(), geometry=A[selected],
                    canonical_profiles=profiles, multiplicity=counts, error=str(error),
                    traceback=traceback.format_exc(), checked=checked, cache_hits=cache.hits, cache_misses=cache.misses,
                    inputs={str(p.relative_to(study.ROOT)):study.digest(p) for p in paths},
                    diagnostic_source_sha256=study.digest(__file__),
                    original_seal_sha256=study.digest(study.IMPLEMENTATION_SEAL),
                    protocol_sha256=study.digest(study.OUT/'protocol.json'),
                    score_receipt_sha256=study.digest(study.OUT/'score-receipt.json'),
                    exact_geometry=dict(path=str(path.relative_to(study.ROOT)),sha256=study.digest(path)),
                    numerical_targets_written=False, portfolio_outcomes=False)
                study.write(study.OUT/'projection-failure.json', receipt)
                print(study.clean(receipt), flush=True)
                return
        if index % 100 == 0:
            print(dict(day=str(day), checked=checked, unique_geometries=cache.misses), flush=True)
    raise RuntimeError('Original failure was not reproduced')


if __name__ == '__main__':
    main()
