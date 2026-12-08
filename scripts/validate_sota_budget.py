"""Exact SOTA baseline and native accounting checks for the sealed budget study."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path
import shutil

import research_sota_budget as study
from systematic_trading.backtest.accounting import quantize_money as qm
from systematic_trading.research.momentum_replay import (
    checked_files, freeze_usd_bundle, native_parity, run_usd_reference,
)


FIELDS = ('date', 'symbol', 'quantity', 'price', 'fee')


def standard_fills(rows):
    return [{key: row[key] for key in FIELDS} for row in rows]


def equal_account(result, oracle, *, exact=True):
    actual, expected = standard_fills(result['fills']), standard_fills(oracle['fills'])
    if actual != expected:
        index = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b), None)
        raise ValueError(f'Fill/fee mismatch: first={index}, counts={len(actual)}/{len(expected)}')
    differences = []
    cash_difference = D(0)
    for actual, expected in zip(result['paths'], oracle['nav'], strict=True):
        if actual['date'] != expected['date']:
            raise ValueError('NAV date mismatch')
        differences.append(abs(D(str(actual['nav']))-D(expected['nav'])))
        cash_difference = max(cash_difference, abs(D(str(actual['cash']))-D(expected['cash'])))
    maximum = max(differences, default=D(0))
    tolerance = D(0) if exact else D('.01')
    if maximum > tolerance or cash_difference > tolerance:
        raise ValueError(f'NAV/cash mismatch: {maximum}/{cash_difference}')
    final_positions = {s:int(q) for s,q in result['audit'][-1]['quantities'].items() if q}
    if final_positions != {s:int(q) for s,q in oracle['final_positions'].items() if q}:
        raise ValueError('Final positions mismatch')
    return dict(exact_fills_fees=True, fills=len(result['fills']), observations=len(result['paths']),
                max_nav_difference_usd=str(maximum), max_cash_difference_usd=str(cash_difference),
                final_positions=final_positions, final_nav_usd=str(result['paths'][-1]['nav']))


def baseline():
    protocol = study.verify_implementation()
    study.init()
    result = study._STUDY.run(**protocol['cells'][study.BASELINE], cost=5, delay=0)
    pinned = study.read(study.OUT/'input-receipt.json')
    oracle = study.read(pinned['baseline_oracle'])
    comparison = equal_account(result, oracle)
    path = study.WORK/'validation/baseline.json.gz'
    study.gzwrite(path, result)
    study.write(study.OUT/'baseline-validation.json', dict(
        completed_at=datetime.now(UTC).isoformat(), status='passed', case=study.BASELINE,
        comparison=comparison, protocol_sha256=study.digest(study.OUT/'protocol.json'),
        implementation_seal_sha256=study.digest(study.OUT/'implementation-seal.json'),
        validator_sha256=study.digest(Path(__file__)),
        parent_oracle=pinned['baseline_oracle'], parent_oracle_sha256=study.digest(pinned['baseline_oracle']),
        result=str(path), result_sha256=study.digest(path)))
    print('Exact original SOTA baseline parity:', comparison, flush=True)


def targets_for_orders(result):
    """Encode requested final quantities to validate accounting independently.

    This does not re-derive the strategy's signals. Desired, not necessarily
    filled, quantities retain the account engine's funding/clipping behavior.
    """
    positions, cash, decisions = {}, D(str(result['initial_cash'])), {}
    by_day = {}
    for fill in result['fills']:
        by_day.setdefault(fill['date'], []).append(fill)
    for row in result['paths']:
        day = row['date']
        if day in result['schedule']:
            schedule = result['schedule'][day]
            ref = {s:D(value) for s,value in schedule['reference'].items()}
            nav = cash+sum(qm(quantity*ref[s]) for s,quantity in positions.items())
            if nav != D(schedule['nav_reference']):
                raise ValueError('Recorded original-reference NAV does not reconcile: ' + day)
            targets = []
            for symbol in sorted(positions.keys() | schedule['desired'].keys()):
                current_q = positions.get(symbol, 0)
                desired = schedule['desired'].get(symbol, 0)
                delta = desired-current_q
                price = qm(ref[symbol])
                current = qm(current_q*price)
                offset = D('.25') if delta > 0 else D('-.25') if delta < 0 else D(0)
                target = D(0) if desired == 0 else current+(D(delta)+offset)*price
                targets.append(dict(symbol=symbol, target_weight=str(target/nav),
                    sleeve='sota-budget-accounting-check', rationale='Exact requested-order accounting validation'))
            if any(D(t['target_weight']) < 0 for t in targets) or sum(D(t['target_weight']) for t in targets) > 1:
                raise ValueError('Requested-order encoding exceeds unlevered account budget')
            decisions[day] = dict(signal_session=day, known_through=schedule['known_through'], targets=targets)
        for fill in by_day.get(day, []):
            quantity, symbol = fill['quantity'], fill['symbol']
            positions[symbol] = positions.get(symbol, 0)+quantity
            cash -= qm(abs(quantity)*D(fill['price']))*(1 if quantity > 0 else -1)+D(fill['fee'])
            if positions[symbol] == 0:
                del positions[symbol]
    return decisions


def default_cases(selection):
    names = list(dict.fromkeys([study.BASELINE, selection['scheduled']['selected'],
                               selection['restoring']['selected']]))
    for fallback in (study.DIAGNOSTIC, 'erc__scheduled__treasury_exempt__monthly'):
        if len(names) >= 3:
            break
        if fallback not in names:
            names.append(fallback)
    stressed = selection['restoring']['selected']
    if stressed == study.BASELINE:
        stressed = study.DIAGNOSTIC
    return [(name, 5, 0) for name in names[:3]]+[(stressed, 20, 1)]


def native(cases=None):
    protocol = study.verify_implementation()
    baseline_receipt = study.read(study.OUT/'baseline-validation.json')
    if baseline_receipt['status'] != 'passed' or baseline_receipt['implementation_seal_sha256'] != study.digest(study.OUT/'implementation-seal.json'):
        raise ValueError('Current implementation requires exact original-SOTA baseline validation first')
    from systematic_trading.config import AppSettings
    if AppSettings().lean_runtime_backend != 'native':
        raise ValueError('Native Windows LEAN required; Docker is not an allowed fallback')
    selection = study.read(study.OUT/'selection.json')
    if selection['calibration_sha256'] != study.digest(study.OUT/'calibration.json'):
        raise ValueError('Training selection changed')
    surface = study.read(study.OUT/'grid-results.json')
    cases = cases or default_cases(selection)
    if not 1 <= len(cases) <= 4 or len(set(cases)) != len(cases):
        raise ValueError('Use one to four distinct bounded native cases')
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
    study.init()
    replay = study._STUDY
    sessions = replay.days[replay.start:]
    receipts = []
    for name, cost, delay in cases:
        if name not in protocol['cells'] or (cost, delay) not in study.SCENARIOS:
            raise ValueError('Unregistered native case')
        evidence = surface[name][f'{cost}-{delay}']
        result_path = study.ROOT/evidence['path']
        if study.digest(result_path) != evidence['sha256']:
            raise ValueError('Changed selected result: ' + str(result_path))
        result = study.gzread(result_path)
        key = f'{name}__c{cost}d{delay}'
        decisions = targets_for_orders(result)
        # Delayed trades retain their ORIGINAL signal close reference. Using
        # the immediately preceding execution close here changes requested sizes.
        quotes = {symbol:{day:dict(
                    open=str(replay.prices['open'][i][symbol]),
                    close=str(replay.prices['close'][i][symbol]),
                    reference=result['schedule'][day]['reference'][symbol] if day in result['schedule']
                              else str(replay.prices['close'][i-1][symbol]))
                    for i,day in enumerate(replay.days) if i >= replay.start} for symbol in replay.symbols}
        bundle = study.WORK/'native-bundles'/key
        freeze_usd_bundle(bundle, contract, study.read(study.WORK/'recipe.json'), decisions, quotes, sessions, cost)
        if (study.read(bundle/'decisions.json') != decisions or study.read(bundle/'quotes.json') != quotes
                or D(study.read(bundle/'spec.json')['transaction_cost_bps']) != D(cost)):
            raise ValueError('Existing native bundle argument identity differs')
        oracle = run_usd_reference(bundle)
        comparison = equal_account(result, oracle)
        run_path = study.WORK/'native'/key
        receipt = native_parity(bundle, run_path, None, cpus='2')
        if receipt['status'] != 'succeeded':
            raise ValueError('Native validation did not succeed')
        receipts.append(dict(case=key, status=receipt['status'], comparison=comparison,
                             input_result_sha256=study.digest(result_path),
                             bundle_manifest_sha256=study.digest(bundle/'manifest.json'),
                             run_receipt=str(run_path/'run.json'),
                             run_receipt_sha256=study.digest(run_path/'run.json')))
        print('Native accounting passed', key, 'fills', comparison['fills'], flush=True)
    study.verify_implementation()
    study.write(study.OUT/'native-validation.json', dict(
        completed_at=datetime.now(UTC).isoformat(), status='passed', cases=receipts,
        validator_sha256=study.digest(Path(__file__)),
        implementation_seal_sha256=study.digest(study.OUT/'implementation-seal.json'),
        scope='Independent native orders, fills, fees, cash and NAV; exact requested-order encoding is also '
              'checked against the standard app engine. This validates accounting, not independent signal derivation.',
        retention='The bounded native contract/bundles and run outputs are disposable study artifacts after '
                  'compact verified receipts/findings are retained and normal dependency retirement preflight passes.'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('baseline', 'native'))
    parser.add_argument('--case', action='append', help='Explicit registered cell:cost:delay; at most four')
    args = parser.parse_args()
    chosen = None
    if args.case:
        chosen = [(name, int(cost), int(delay)) for name,cost,delay in (value.rsplit(':', 2) for value in args.case)]
    baseline() if args.stage == 'baseline' else native(chosen)
