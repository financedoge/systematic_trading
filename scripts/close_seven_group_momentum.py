"""Read-only dependency preflight and completed exploratory-output classification.

No deletion, lifecycle membership change or runtime registry edit is performed.
The closure stage is invoked only after all declared results and reviews exist.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import importlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
STUDY='seven-group-momentum-20261203-v1'
OUT=ROOT/'research'/STUDY


def active_driver():
    name='research_seven_group_momentum_v2' if (ROOT/'scripts/research_seven_group_momentum_v2.py').is_file() else 'research_seven_group_momentum'
    return importlib.import_module(name)


def preflight():
    """Capture registry contracts and live protected-consumer inspection, read only."""
    receipts={}
    for label,extra in [('contracts',['--contracts-only']),('inspection',[])]:
        command=[sys.executable,str(ROOT/'scripts/check_strategy_dependencies.py'),*extra]
        process=subprocess.run(command,cwd=ROOT,text=True,capture_output=True,check=False)
        if process.returncode:
            raise RuntimeError('Read-only dependency preflight failed: '+process.stderr+' '+process.stdout)
        receipts[label]=json.loads(process.stdout)
    if receipts['contracts'].get('issues') or receipts['inspection']['issues']:
        raise ValueError('Dependency issues remain unresolved')
    module=active_driver()
    module.write(OUT/'dependency-impact.json',dict(captured_at=datetime.now(UTC).isoformat(),
        purpose='Read-only dependency inspection before classifying this completed exploratory consumer; no executable strategy, publisher or lifecycle changes.',
        commands=['scripts/check_strategy_dependencies.py --contracts-only','scripts/check_strategy_dependencies.py'],
        **receipts,mutated=False,deleted=False))
    print('Read-only contracts/protected-consumer dependency inspection passed.',flush=True)


def validate_surface(protocol,calibration,grid,duration):
    expected=set(protocol['cells'])
    train={f'{cost}-{delay}' for cost,delay in protocol['calibration_scenarios']}
    later={f'{cost}-{delay}' for cost,delay in protocol['scenarios']}
    if set(calibration)!=expected or any(set(rows)!=train for rows in calibration.values()):
        raise ValueError('Declared calibration surface is incomplete')
    if set(grid)!=expected or any(set(rows)!=later for rows in grid.values()):
        raise ValueError('Declared later surface is incomplete')
    if (len(duration['results'])!=3 or any(set(rows)!=later for rows in duration['results'].values())
            or sum(map(len,duration['results'].values()))!=protocol['paired_duration']['cases']):
        raise ValueError('Three selected-policy paired duration diagnostics are incomplete')
    return dict(cells=len(expected),calibration_cases=len(expected)*len(train),
        evaluation_cases=len(expected)*len(later),paired_duration_cases=protocol['paired_duration']['cases'])


def close():
    study=active_driver()
    study.verify_targets()
    destination=OUT/'closure-20261203.json'
    if destination.exists():
        raise FileExistsError('Closure is append-only; never overwrite a completed receipt')
    required=['findings.json','focused-validation.json','independent-scores-validation.json',
        'independent-targets-validation.json','baseline-validation.json','native-validation.json',
        'independent-review.json','evidence-assessment.json','dependency-impact.json','weakest.json',
        'index.html','model-diagnostics-summary.json','latest-rank-table.csv','overfit-audit.json']
    absent=[name for name in required if not (OUT/name).is_file()]
    if absent:
        raise ValueError('Required compact evidence is missing: '+', '.join(absent))
    for name in ('focused-validation.json','independent-scores-validation.json','independent-targets-validation.json',
                 'baseline-validation.json','native-validation.json'):
        if study.read(OUT/name).get('status')!='passed':
            raise ValueError('Required validation incomplete: '+name)
    review=study.read(OUT/'independent-review.json')
    if review.get('status')!='passed' and review.get('passed') is not True:
        raise ValueError('Independent review is incomplete')
    assessment=study.read(OUT/'evidence-assessment.json')
    if assessment.get('integrity_and_claim_issues') or any(assessment.get('authority',{}).values()):
        raise ValueError('Evidence integrity/claim or research-only authority contract failed')
    impact=study.read(OUT/'dependency-impact.json')
    if impact['inspection']['issues'] or impact.get('contracts',{}).get('issues'):
        raise ValueError('Dependency issues remain unresolved')
    protocol=study.read(OUT/'protocol.json')
    calibration=study.read(OUT/'calibration.json');grid=study.read(OUT/'grid-results.json')
    duration=study.read(OUT/'paired-duration.json')
    counts=validate_surface(protocol,calibration,grid,duration)
    selection=study.read(OUT/'selection.json')
    if (selection['protocol_sha256']!=study.digest(OUT/'protocol.json')
            or selection['calibration_sha256']!=study.digest(OUT/'calibration.json')
            or duration['selection_sha256']!=study.digest(OUT/'selection.json')):
        raise ValueError('Training selection or paired-duration lineage changed')
    for surface in (calibration,grid,duration['results']):
        for cases in surface.values():
            for row in cases.values():
                if study.digest(ROOT/row['path'])!=row['sha256']:
                    raise ValueError('Saved scenario changed before closure')
    folders=[]
    for path in sorted(study.WORK.iterdir()):
        if path.is_dir():
            files=[p for p in path.rglob('*') if p.is_file()]
            folders.append(dict(path=str(path.relative_to(ROOT)),files=len(files),logical_bytes=sum(p.stat().st_size for p in files)))
    standalone=[dict(path=str(p.relative_to(ROOT)),logical_bytes=p.stat().st_size,sha256=study.digest(p))
        for p in sorted(study.WORK.iterdir()) if p.is_file()]
    lineage={name:study.digest(OUT/name) for name in ('protocol.json','implementation-seal.json','score-receipt.json','target-receipt.json')}
    for attribute in ('AMENDMENT','IMPLEMENTATION_SEAL'):
        path=getattr(study,attribute,None)
        if path is not None:
            lineage[str(Path(path).relative_to(ROOT))]=study.digest(path)
    study.write(destination,dict(schema_version=1,study=STUDY,completed_at=datetime.now(UTC).isoformat(),
        status='completed_exploratory_research',deleted=False,registered_strategy_or_runtime_changes=False,
        promotion_or_execution_authority=False,surface=counts,compact_evidence={name:study.digest(OUT/name) for name in required},
        immutable_lineage=lineage,
        generated_folders_classified_for_guarded_retirement=folders,
        generated_standalone_files_classified_for_guarded_retirement=standalone,
        retained='Compact findings, latest rank/fit summaries, charts and inspection states, exact protocol/recipes/source seals, original numerical failure and amendment, validation and closure evidence.',
        protected_reusable_inputs=['Canonical published adjusted/raw price history batch and publication audit lineage.',
            'var/published/macro-group-exposures-v1/batch-20261202',
            'var/governance/macro-duration-20261202-v1',
            'var/research/macro-duration-source-20261202-v1','var/research/macro-group-source-20261202-v1',
            'Every sole retained WRDS extract and its query/source provenance; all active/protected consumers.'],
        active_input_pin_disposition='This research consumer is complete; its immutable pins are retained as historical lineage. Do not rewrite sealed pins. Fresh consumer checks and reviewed closure classification govern later release; this file itself performs no release or deletion.',
        upstream_demand='Parent-study closures remain unchanged. Their source publications remain reusable; any generated parent output still required by another active or promotion consumer remains protected.',
        maintenance_followup='Apply explicit closure classifications in normal stopped-startup housekeeping with fresh active-job, dependency, operational/promotion and resolved-path checks. Running-package CLOSED_STUDIES registry remains unchanged.',
        conditions='Classification only. Protect monitored/funded/pending strategies, canonical histories and broker/approval/reconciliation evidence; emit target-specific receipts for any later retirement.',
        reproduction='Exact reproduction after intentional retirement is not promised. A later run on a new audited batch is new evidence; do not duplicate bulky source/native outputs for backup.'))
    print('Completed exploratory outputs classified; no deletion, runtime or authority change.',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('preflight','close'))
    args=parser.parse_args()
    preflight() if args.stage=='preflight' else close()
