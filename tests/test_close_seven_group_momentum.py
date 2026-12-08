"""Closure cannot claim completeness or perform lifecycle/deletion side effects."""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import close_seven_group_momentum as closure


def complete_surface():
    train=((5,0),(10,0),(5,1));later=((5,0),(10,0),(20,0),(5,1),(10,1),(20,1))
    cells={f'cell{i}':{} for i in range(80)}
    protocol=dict(cells=cells,calibration_scenarios=train,scenarios=later,paired_duration=dict(cases=18))
    calibration={name:{f'{a}-{b}':{} for a,b in train} for name in cells}
    grid={name:{f'{a}-{b}':{} for a,b in later} for name in cells}
    duration=dict(results={f'headline{i}':{f'{a}-{b}':{} for a,b in later} for i in range(3)})
    return protocol,calibration,grid,duration


def test_surface_counts_require_every_declared_case():
    result=closure.validate_surface(*complete_surface())
    assert result==dict(cells=80,calibration_cases=240,evaluation_cases=480,paired_duration_cases=18)


@pytest.mark.parametrize('part,message',[(1,'calibration'),(2,'later'),(3,'paired duration')])
def test_missing_case_cannot_close(part,message):
    values=deepcopy(complete_surface())
    surface=values[part]['results'] if part==3 else values[part]
    next(iter(surface.values())).pop('5-0')
    with pytest.raises(ValueError,match=message):
        closure.validate_surface(*values)


def test_no_closure_receipt_without_compact_review_evidence(tmp_path,monkeypatch):
    monkeypatch.setattr(closure,'OUT',tmp_path)
    monkeypatch.setattr(closure,'active_driver',lambda:SimpleNamespace(verify_targets=lambda:None))
    with pytest.raises(ValueError,match='evidence is missing'):
        closure.close()
    assert not list(tmp_path.iterdir())


def test_existing_closure_is_never_rewritten(tmp_path,monkeypatch):
    monkeypatch.setattr(closure,'OUT',tmp_path)
    monkeypatch.setattr(closure,'active_driver',lambda:SimpleNamespace(verify_targets=lambda:None))
    path=tmp_path/'closure-20261203.json';path.write_text('original')
    with pytest.raises(FileExistsError,match='append-only'):
        closure.close()
    assert path.read_text()=='original'
