"""Input warmup must preserve gaps and reject changed publication lineage."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import prepare_seven_group_momentum as preparation


def test_missing_observation_invalidates_every_overlapping_history_window():
    valid=np.array([[False,True],[True,True],[True,False],[True,True],[True,True],[True,True]])
    result=preparation.complete(valid,3)
    np.testing.assert_array_equal(result,np.array([
        [False,False],[False,False],[False,False],[True,False],[True,False],[True,True]]))


def test_prelisting_history_cannot_be_filled_by_later_observations():
    valid=np.array([[False],[False],[True],[True],[True]])
    np.testing.assert_array_equal(preparation.complete(valid,3).ravel(),[False,False,False,False,True])


def test_changed_model_input_is_rejected_before_any_price_reader(tmp_path,monkeypatch):
    monkeypatch.setattr(preparation,'OUT',tmp_path)
    monkeypatch.setattr(preparation,'ROOT',tmp_path)
    (tmp_path/'model-inputs.npz').write_bytes(b'changed')
    preparation.write(tmp_path/'model-input-receipt.json',dict(contract=preparation.CONTRACT,
        artifacts={'model-inputs.npz':'wrongsha'},source_pins={},parent_pins={}))
    with pytest.raises(ValueError,match='lineage changed'):
        preparation.verify()


def test_new_contract_cannot_reuse_old_model_receipt(tmp_path,monkeypatch):
    monkeypatch.setattr(preparation,'OUT',tmp_path)
    preparation.write(tmp_path/'model-input-receipt.json',dict(contract={'version':'other'}))
    with pytest.raises(ValueError,match='contract changed'):
        preparation.verify()
