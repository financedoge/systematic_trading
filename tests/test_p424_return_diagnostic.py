import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from audit_p424_return_diagnostic import factor_state,positive

def test_null_factor_boundary_is_not_open_ended():
    assert factor_state('2025-01-01',[dict(datadate='2024-01-01',thrudate=None,trfd='1')])=='missing'

def test_overlap_is_not_silently_selected():
    row=dict(datadate='2024-01-01',thrudate='2900-01-01',trfd='1')
    assert factor_state('2025-01-01',[row,row])=='overlap'
    assert factor_state('2025-01-01',[row])=='one_positive_factor'

def test_invalid_scalars_remain_unsupported():
    for value in [None,0,-1,'NaN','Infinity']:
        assert not positive(value)
        assert factor_state('2025-01-01',[dict(datadate='2024-01-01',thrudate='2025-01-01',trfd=value)])=='invalid_factor'

def test_interval_boundaries_are_inclusive_without_ns_date_coercion():
    row=dict(datadate='2024-01-01',thrudate='2900-01-01',trfd='1')
    assert factor_state('2023-12-31',[row])=='missing'
    assert factor_state('2900-01-01',[row])=='one_positive_factor'
