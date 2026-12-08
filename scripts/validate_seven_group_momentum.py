"""Bounded independent native accounting checks for the sealed within-group momentum study."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path
import shutil

import research_seven_group_momentum_v2 as study
from validate_sota_budget import equal_account
from systematic_trading.research.momentum_replay import (
    checked_files, freeze_usd_bundle, native_parity, run_usd_reference,
)


def cases(selection):
    names = [selection['arms'][arm]['selected'] for arm in ('baseline', 'rank', 'linear')]
    return tuple((name, 5, 0) for name in names)+((names[-1], 20, 1),)


def replay_contract(result, replay):
    """Keep original targets and size from the immediately preceding close."""
    decisions = {}
    dates = [str(day) for day in replay.days]
    for day, row in result['schedule'].items():
        index = replay.a['days'].tolist().index(day)
        if (row['reference_session'] != str(replay.a['days'][index-1])
                or row['known_through'] >= row['signal_session']
                or row['signal_session'] > day):
            raise ValueError('Original decision or execution reference timing mismatch')
        decisions[day] = dict(signal_session=row['signal_session'], known_through=row['known_through'],
            targets=[dict(**target, sleeve='within-group-momentum-research',
                rationale='Original frozen causal target; completed pre-execution close sizing',
                hold_horizon_months=12) for target in row['targets']])
    quotes = {symbol:{str(day):dict(open=str(replay.open[day][symbol]),
        close=str(replay.close[day][symbol]), reference=str(replay.reference[day][symbol]))
        for day in replay.days} for symbol in replay.symbols}
    return decisions, quotes, dates


def native():
    protocol = study.verify()
    study.verify_targets()
    from systematic_trading.config import AppSettings
    if AppSettings().lean_runtime_backend != 'native':
        raise ValueError('Native Windows LEAN is required; no Docker fallback')
    selection = study.read(study.OUT/'selection.json')
    if (selection['calibration_sha256'] != study.digest(study.OUT/'calibration.json')
            or selection['protocol_sha256'] != study.digest(study.OUT/'protocol.json')):
        raise ValueError('Training selection lineage mismatch')
    surface = study.read(study.OUT/'grid-results.json')
    if sum(len(cases) for cases in surface.values()) != 480:
        raise ValueError('Complete declared evaluation surface is required')
    contract = study.WORK/'native-contract'
    if contract.exists():
        checked_files(contract, 'input_manifest.json')
    else:
        contract.mkdir(parents=True)
        shutil.copytree(study.ROOT/'src/systematic_trading', contract/'source/systematic_trading',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        study.write(contract/'protocol.json', dict(initial_cash_usd=protocol['initial_cash_usd'],
                                                  limitations=protocol['limitations']))
        study.write(contract/'input_manifest.json', {p.relative_to(contract).as_posix():study.digest(p)
                    for p in sorted(contract.rglob('*')) if p.is_file()})
    study.initialize()
    replay = study._WORKER[2]
    receipts = []
    for name, cost, delay in cases(selection):
        evidence = surface[name][f'{cost}-{delay}']
        result_path = study.ROOT/evidence['path']
        if study.digest(result_path) != evidence['sha256']:
            raise ValueError('Selected result changed: '+str(result_path))
        result = study.gzread(result_path)
        decisions, quotes, sessions = replay_contract(result, replay)
        key = f'{name}__c{cost}d{delay}'
        bundle = study.WORK/'native-bundles'/key
        freeze_usd_bundle(bundle, contract, study.read(study.parent.parent.WORK/'recipe.json'), decisions, quotes, sessions, cost)
        if (study.read(bundle/'decisions.json') != decisions or study.read(bundle/'quotes.json') != quotes
                or D(study.read(bundle/'spec.json')['transaction_cost_bps']) != D(cost)):
            raise ValueError('Existing native bundle argument identity differs')
        oracle = run_usd_reference(bundle)
        comparison = equal_account(result, oracle)
        run_path = study.WORK/'native'/key
        previous_attempt = None
        if run_path.exists() and study.read(run_path/'run.json')['status'] != 'succeeded':
            failed = study.read(run_path/'run.json')
            previous_attempt = dict(path=str(run_path/'run.json'),
                sha256=study.digest(run_path/'run.json'),
                status=failed['status'], error=failed.get('error'),
                resolution='Identical sealed bundle retried with approved outer-sandbox escalation; '
                           'native AppContainer isolation retained.')
            # Preserve the outer-sandbox failure. The explicit second attempt
            # uses the identical sealed bundle with native isolation unchanged.
            run_path = study.WORK/'native'/(key+'__attempt2')
        receipt = native_parity(bundle, run_path, None, cpus='2')
        if receipt['status'] != 'succeeded':
            raise ValueError('Native validation did not succeed')
        receipts.append(dict(case=key, status=receipt['status'], comparison=comparison,
            input_result_sha256=study.digest(result_path),
            bundle_manifest_sha256=study.digest(bundle/'manifest.json'),
            run_receipt=str(run_path/'run.json'), run_receipt_sha256=study.digest(run_path/'run.json'),
            previous_attempt=previous_attempt))
        print('Native accounting passed', key, 'fills', comparison['fills'], flush=True)
    study.verify()
    study.write(study.OUT/'native-validation.json', dict(completed_at=datetime.now(UTC).isoformat(),
        status='passed', cases=receipts, validator_sha256=study.digest(Path(__file__)),
        reused_comparison_helper_sha256=study.digest(study.ROOT/'scripts/validate_sota_budget.py'),
        implementation_seal_sha256=study.digest(study.IMPLEMENTATION_SEAL),
        grid_sha256=study.digest(study.OUT/'grid-results.json'),
        scope='Original frozen targets passed unchanged to the standard app and independent native engines; '
              'exact fills, fees, cash, NAV and final positions. Accounting validation, not independent signal derivation.',
        retention='Four bounded native bundles and outputs are disposable after compact verified receipts/findings '
                  'are retained and normal dependency retirement preflight passes.'))


if __name__ == '__main__':
    native()
