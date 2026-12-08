"""Versioned projection cache; selection and allocation reuse frozen v1 math."""
from copy import deepcopy
import numpy as np
import seven_group_momentum_portfolio as original
import seven_group_momentum_projection_v2 as projection

VERSION = 'seven-group-momentum-portfolio-v2'
GROUPS, WIDTHS, parent_core = original.GROUPS, original.WIDTHS, original.parent_core
select_union = original.select_union
original_unfiltered_target = original.original_unfiltered_target
CONTRACT = dict(original.CONTRACT, version=VERSION,
    allocation='Frozen v1 selection/ERC/caps; versioned conditional entropy Newton polish, same acceptance certificates.',
    numerical_projection=projection.CONTRACT)


class ProjectionCache(original.ProjectionCache):
    def __init__(self, maximum_entries=2048):
        super().__init__(maximum_entries)
        self.polished_geometries = 0

    def project(self, exposures):
        A = parent_core._exposures(exposures)
        if len(A) == 0:
            return projection.project_risk_budgets(A)
        profiles, inverse, counts = np.unique(A, axis=0, return_inverse=True, return_counts=True)
        key = (profiles.shape, profiles.tobytes(), counts.tobytes())
        if key in self.entries:
            canonical = self.entries.pop(key)
            self.entries[key] = canonical
            self.hits += 1
        else:
            canonical = projection.project_risk_budgets(np.repeat(profiles, counts, axis=0))
            self.entries[key] = deepcopy(canonical)
            self.misses += 1
            self.polished_geometries += int(canonical.get('entropy_polish_iterations', 0) > 0)
            if len(self.entries) > self.maximum_entries:
                self.entries.popitem(last=False)
        result = deepcopy(canonical)
        offsets = np.r_[0, np.cumsum(counts)[:-1]]
        result['asset_budgets'] = canonical['asset_budgets'][offsets][inverse].copy()
        result['projected_group_risk'] = A.T@result['asset_budgets']
        result['projection_error'] = result['projected_group_risk']-result['desired_group_risk']
        return result


def allocate_selected(returns, exposures, selected, *, gross=.98, name_cap=.45, projection_cache=None):
    cache = ProjectionCache() if projection_cache is None else projection_cache
    return original.allocate_selected(returns, exposures, selected, gross=gross,
        name_cap=name_cap, projection_cache=cache)
