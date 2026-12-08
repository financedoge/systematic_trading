"""Classify completed exploratory outputs; never delete or mutate app state."""
from datetime import UTC, datetime
import research_macro_budget_duration_v2 as st


def close():
    st.verify_targets()
    required = ['findings.json', 'focused-validation.json', 'artifact-validation.json',
        'baseline-validation.json', 'native-validation.json', 'independent-review.json',
        'evidence-assessment.json', 'dependency-impact.json', 'weakest.json', 'index.html']
    if any(not (st.OUT/name).is_file() for name in required):
        raise ValueError('Required compact findings/validation missing')
    if st.read(st.OUT/'native-validation.json')['status'] != 'passed':
        raise ValueError('Independent native accounting incomplete')
    if st.read(st.OUT/'artifact-validation.json')['status'] != 'passed':
        raise ValueError('Artifact identity validation incomplete')
    if st.read(st.OUT/'dependency-impact.json')['inspection']['issues']:
        raise ValueError('Dependency issues remain unresolved')
    surface = st.read(st.OUT/'grid-results.json')
    if len(surface) != 24 or sum(len(v) for v in surface.values()) != 144:
        raise ValueError('Declared experiment surface incomplete')
    generated = []
    for name in ('calibration', 'grid', 'native', 'native-bundles', 'native-contract'):
        folder = st.WORK/name
        files = [p for p in folder.rglob('*') if p.is_file()] if folder.exists() else []
        generated.append(dict(path=str(folder.relative_to(st.ROOT)), files=len(files),
            logical_bytes=sum(p.stat().st_size for p in files)))
    standalone = [p.name for p in st.WORK.iterdir() if p.is_file()]
    st.write(st.OUT/'closure-20261203.json', dict(schema_version=1, completed_at=datetime.now(UTC).isoformat(),
        study=st.STUDY, status='completed_exploratory_research', deleted=False,
        compact_evidence={name: st.digest(st.OUT/name) for name in required},
        immutable_protocol_sha256=st.digest(st.OUT/'protocol.json'),
        original_implementation_seal_sha256=st.digest(st.OUT/'implementation-seal.json'),
        reviewed_numerical_amendment_sha256=st.digest(st.AMENDMENT),
        implementation_seal_sha256=st.digest(st.IMPLEMENTATION_SEAL),
        registered_strategy_or_runtime_changes=False, promotion_or_execution_authority=False,
        generated_folders_classified_for_guarded_retirement=generated,
        generated_standalone_files_classified_for_guarded_retirement=standalone,
        retained='Compact reports/charts/findings, protocol/recipes and both implementation versions, original failure, source/publication provenance, validation and closure evidence.',
        protected_reusable_inputs=['var/governance/macro-duration-20261202-v1',
            'var/published/macro-group-exposures-v1/batch-20261202',
            'var/research/macro-duration-source-20261202-v1', 'var/research/macro-group-source-20261202-v1',
            'Referenced existing SEC registry/bulk prefixes; canonical audited price histories; all sole WRDS source copies.'],
        upstream_demand='This consumer research round is complete. Parent exploratory output retirement remains governed by its existing closure plus fresh checks for other active/protected consumers; frozen lineage files are not edited to fake release.',
        maintenance_followup='Apply explicit closure classifications during normal stopped-startup maintenance with fresh active-job, dependency, operational/promotion and resolved-path checks. Running-package CLOSED_STUDIES registry was deliberately not changed.',
        conditions='Classification only, not a deletion receipt. Preserve monitored/funded/pending/promotion, canonical data and broker/approval/reconciliation evidence. Emit target-specific receipts for any later retirement.',
        reproduction='After intentional retirement, rerunning on a newly audited batch is new evidence; full duplicate native source/output backups are not required.'))
    print('Exploratory outputs classified for governed retirement; no deletion or runtime change.', flush=True)


if __name__ == '__main__':
    close()
