import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from audit_p424_assembled_diagnostic import compare,indexed

def row(**changes):
    return dict(dict(gvkey='001',iid='01',anchor_date='2025-01-03',datadate='2025-01-02',curcdd='USD',prccd='100',ajexdi='1',prcstd=3,trfd='1'),**changes)

def test_duplicate_keys_are_not_overwritten():
    with pytest.raises(ValueError):indexed([row(),row()])

def test_missing_and_conflicting_records_are_counted():
    result=compare([row(),row(datadate='2025-01-01')],[row(prccd='101',trfd=None)])
    assert result['component_only_keys']==1
    assert result['field_mismatches']=={'prccd':1}
    assert result['assembled_missing_or_invalid_factors']==1
