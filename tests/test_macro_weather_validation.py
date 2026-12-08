"""The native bridge must preserve the phase2 delayed-reference convention."""
from datetime import date
from decimal import Decimal
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from validate_macro_weather import replay_contract


def test_delayed_native_bridge_keeps_target_and_uses_execution_previous_close():
    days = [date(2020, 1, 2), date(2020, 1, 3)]
    replay = SimpleNamespace(a={'days':np.array(['2019-12-31', '2020-01-02', '2020-01-03'])},
        days=days, symbols=['SPY'],
        open={days[0]:{'SPY':Decimal('102')}, days[1]:{'SPY':Decimal('110')}},
        close={days[0]:{'SPY':Decimal('105')}, days[1]:{'SPY':Decimal('112')}},
        reference={days[0]:{'SPY':Decimal('100')}, days[1]:{'SPY':Decimal('105')}})
    result = {'schedule':{'2020-01-03':dict(signal_session='2020-01-02',
        known_through='2019-12-31', reference_session='2020-01-02',
        targets=[dict(symbol='SPY', target_weight='0.400000000001')])}}
    decisions, quotes, sessions = replay_contract(result, replay)
    assert decisions['2020-01-03']['known_through'] == '2019-12-31'
    assert decisions['2020-01-03']['targets'][0]['target_weight'] == '0.400000000001'
    assert quotes['SPY']['2020-01-03']['reference'] == '105'
    assert sessions == ['2020-01-02', '2020-01-03']
    result['schedule']['2020-01-03']['reference_session'] = '2019-12-31'
    with pytest.raises(ValueError, match='reference timing'):
        replay_contract(result, replay)
