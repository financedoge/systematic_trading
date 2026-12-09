import json
import os

import pytest

from systematic_trading.storage.artifact_retention import (
    fingerprint, inventory, record_retirement, retirement_for_path, retirements_for_paths,
    validate_manifest, active_research_metadata,
)


def candidate(tmp_path):
    root = tmp_path / 'tracked_strategies'
    target = root / ('a' * 64)
    target.mkdir(parents=True)
    (target / 'run.json').write_text(json.dumps({'run_id': 'historical', 'status': 'succeeded'}))
    (target / 'data.bin').write_bytes(b'payload')
    row = dict(path=str(target), reason='Superseded complete calculation', inventory=inventory(root, target))
    manifest = dict(guard={'revision': 7}, allowed_root=str(root), protected_paths=[], candidates=[row])
    manifest['manifest_sha256'] = fingerprint(manifest)
    return root, target, manifest


def test_stale_controls_and_changed_files_prevent_deletion(tmp_path):
    root, target, plan = candidate(tmp_path)
    assert validate_manifest(plan, {'revision': 7}, root)
    with pytest.raises(ValueError, match='state changed'):
        validate_manifest(plan, {'revision': 8}, root)
    (target / 'data.bin').write_bytes(b'new content')
    with pytest.raises(ValueError, match='target changed'):
        validate_manifest(plan, {'revision': 7}, root)


def test_protected_nested_model_and_tampered_manifest_rejected(tmp_path):
    root, target, plan = candidate(tmp_path)
    plan['protected_paths'] = [str(target / 'model')]
    with pytest.raises(ValueError, match='manifest changed'):
        validate_manifest(plan, plan['guard'], root)
    plan['manifest_sha256'] = fingerprint({k:v for k,v in plan.items() if k != 'manifest_sha256'})
    with pytest.raises(ValueError, match='protected'):
        validate_manifest(plan, plan['guard'], root)


def test_cross_root_and_linked_directory_rejected(tmp_path):
    root, target, plan = candidate(tmp_path)
    outside = tmp_path / 'unrelated'
    outside.mkdir()
    with pytest.raises(ValueError, match='inside'):
        inventory(root, outside)
    try:
        (target / 'escape').symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip('Symlinks unavailable for this Windows identity')
    with pytest.raises(ValueError, match='Reparse'):
        inventory(root, target)


def test_hard_link_contents_not_counted_as_exclusively_reclaimable(tmp_path):
    root, target, plan = candidate(tmp_path)
    os.link(target / 'data.bin', tmp_path / 'retained.bin')
    summary = inventory(root, target)
    assert summary['exclusive_content_bytes'] == summary['logical_bytes'] - len(b'payload')
    assert summary['receipts'][0]['payload']['run_id'] == 'historical'


def test_receipt_cannot_claim_existing_target_deleted_and_lookup_is_explicit(tmp_path):
    root, target, plan = candidate(tmp_path)
    row = plan['candidates'][0]
    record_retirement(tmp_path, plan, row, status='intent')
    assert retirement_for_path(tmp_path, str(target / 'run')) is None
    with pytest.raises(ValueError, match='still exists'):
        record_retirement(tmp_path, plan, row, status='retired')
    for path in target.iterdir():
        path.unlink()
    target.rmdir()
    receipt = record_retirement(tmp_path, plan, row, status='retired')
    before = receipt.read_bytes()
    record_retirement(tmp_path, plan, row, status='retired')
    assert receipt.read_bytes() == before
    assert retirement_for_path(tmp_path, str(target / 'model'))['reason'] == row['reason']


def test_batched_retirements_scan_once_preserve_ancestor_order_and_see_new_receipts(tmp_path, monkeypatch):
    directory = tmp_path / 'maintenance/retirements'
    directory.mkdir(parents=True)
    parent = tmp_path / 'retired'
    child = parent / 'model'
    other = tmp_path / 'other'

    def receipt(path, reason, status='retired'):
        (directory / (fingerprint(str(path)) + '.v1.retired.json')).write_text(json.dumps(
            dict(path=str(path), at='2026-11-17', reason=reason, status=status, manifest_sha256='a'*64)))

    receipt(parent, 'parent')
    receipt(child, 'child')
    receipt(other, 'pending', status='intent')
    (directory / ('f'*64 + '.v1.retired.json')).write_text('unrelated malformed receipt')
    scandir, calls = os.scandir, []

    def counted(path):
        calls.append(path)
        return scandir(path)

    monkeypatch.setattr(os, 'scandir', counted)
    paths = [str(child / 'fit'), str(parent / 'run'), str(other)]
    actual = retirements_for_paths(tmp_path, paths)
    assert len(calls) == 1
    assert [actual[p]['reason'] if actual[p] else None for p in paths] == ['child', 'parent', None]
    receipt(other, 'new')
    assert retirement_for_path(tmp_path, str(other))['reason'] == 'new'
    (directory / (fingerprint(str(child)) + '.v1.retired.json')).write_text('corrupt')
    with pytest.raises(ValueError):
        retirements_for_paths(tmp_path, paths)


def test_closed_study_scope_cannot_retire_protocol_or_active_study(tmp_path):
    root=tmp_path/'research'
    target=root/'selection-width-timing-20261015-v1'/'bundles';target.mkdir(parents=True)
    (target/'blob').write_bytes(b'disposable')
    row=dict(path=str(target),inventory=inventory(root,target))
    plan=dict(scope='closed_studies',guard={'revision':1},allowed_root=str(root),protected_paths=[],candidates=[row])
    plan['manifest_sha256']=fingerprint(plan)
    assert validate_manifest(plan,plan['guard'],root)
    plan['protected_paths']=[str(target.parent)]
    plan['manifest_sha256']=fingerprint({k:v for k,v in plan.items() if k!='manifest_sha256'})
    with pytest.raises(ValueError,match='protected'):validate_manifest(plan,plan['guard'],root)
    plan['protected_paths']=[]
    (target.parent/'protocol').mkdir()
    plan['candidates']=[dict(path=str(target.parent/'protocol'),inventory=inventory(root,target.parent/'protocol'))]
    plan['manifest_sha256']=fingerprint({k:v for k,v in plan.items() if k!='manifest_sha256'})
    with pytest.raises(ValueError,match='allowlisted'):validate_manifest(plan,plan['guard'],root)


def test_governance_receipt_seals_manifest_without_copying_large_inventory(tmp_path):
    root=tmp_path/'governance'
    target=root/'research-2026-10-12-0123456789ab'
    target.mkdir(parents=True)
    (target/'manifest.json').write_text(json.dumps({'data.csv':'a'*64}))
    (target/'data.csv').write_text('published')
    summary=inventory(root,target,receipt_payload=False)
    assert summary['receipts'][0]['sha256']
    assert 'payload' not in summary['receipts'][0]
    plan=dict(scope='governance',guard={'export':'verified'},allowed_root=str(root),
        protected_paths=[],candidates=[dict(path=str(target),inventory=summary)])
    plan['manifest_sha256']=fingerprint(plan)
    assert validate_manifest(plan,plan['guard'],root)
    plan['protected_paths']=[str(target)]
    plan['manifest_sha256']=fingerprint({k:v for k,v in plan.items() if k!='manifest_sha256'})
    with pytest.raises(ValueError,match='protected'):
        validate_manifest(plan,plan['guard'],root)


def test_model_scope_cannot_delete_shared_fit_cache(tmp_path):
    root=tmp_path/'tracked_models'
    target=root/'fits';target.mkdir(parents=True)
    (target/'fit.json').write_text('{}')
    plan=dict(scope='models',guard={},allowed_root=str(root),protected_paths=[],
        candidates=[dict(path=str(target),inventory=inventory(root,target))])
    plan['manifest_sha256']=fingerprint(plan)
    with pytest.raises(ValueError,match='revision'):
        validate_manifest(plan,{},root)


def test_new_study_metadata_is_protected_without_hardcoded_study_names(tmp_path):
    active=tmp_path/'new-research';active.mkdir()
    closed=tmp_path/'selection-width-timing-20261015-v1';closed.mkdir()
    names=('protocol.json','input-manifest.json','incumbent-provenance.json','recipe.json')
    for name in (*names,'results.json'):
        (active/name).write_text('{}')
        (closed/name).write_text('{}')
    assert active_research_metadata(tmp_path)==sorted(active/name for name in names)


def test_new_protocol_dependency_is_pinned_and_changes_invalidate_retirement(tmp_path,monkeypatch):
    from scripts import retire_research_artifacts as cli
    from types import SimpleNamespace
    from contextlib import nullcontext
    study=tmp_path/'research'/'new-study';study.mkdir(parents=True)
    protocol=study/'protocol.json'
    protocol.write_text(json.dumps({'input':'var/tracked_strategies/'+'c'*64+'/bundle'}))
    analytics=SimpleNamespace(publications=lambda source:[dict(version='a'*64,published_at='1'),dict(version='b'*64,published_at='0')],
        pinned_rows=lambda *args:[])
    store=SimpleNamespace(_connect=lambda:nullcontext(SimpleNamespace(execute=lambda *args:SimpleNamespace(fetchall=lambda:[]))))
    monkeypatch.setattr(cli,'ROOT',tmp_path)
    monkeypatch.setattr(cli.PostgresStore,'from_settings',lambda settings:store)
    monkeypatch.setattr(cli.AnalyticsStore,'from_settings',lambda settings:analytics)
    monkeypatch.setattr(cli,'membership',lambda *args:dict(revision=1,monitored=[]))
    monkeypatch.setattr(cli,'control_state',lambda store:dict(revision=1,sota_key='sota',active={},pending=None))
    settings=SimpleNamespace(data_dir=tmp_path/'var')
    guard,_=cli.protection(settings)
    assert 'c'*64 in guard['protected_revisions']
    protocol.write_text(json.dumps({'input':'var/tracked_strategies/'+'d'*64+'/bundle'}))
    changed,_=cli.protection(settings)
    assert changed!=guard and 'd'*64 in changed['protected_revisions']


def test_governance_protection_ignores_receipted_retired_direct_references_and_fails_on_unreceipted(tmp_path, monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace
    from scripts import retire_research_artifacts as cli

    data_dir = tmp_path / 'var'
    gov_root = data_dir / 'governance'
    intact_dir = gov_root / 'listed-2026-12-07-111111111111'
    quarantine_dir = gov_root / 'listed-2026-12-07-222222222222'
    retired_dir = gov_root / 'listed-2026-12-07-600ca251d212'
    intact_dir.mkdir(parents=True)
    quarantine_dir.mkdir(parents=True)
    (intact_dir / 'manifest.json').write_text('{}', encoding='utf-8')
    intact_batch = sha256((intact_dir / 'manifest.json').read_bytes()).hexdigest()

    export_dir = data_dir / 'maintenance/windows-cutover'
    export_dir.mkdir(parents=True)
    (export_dir / 'native-export-final-v2.json').write_text(
        json.dumps({'sha256': 'e' * 64, 'catalogs': [intact_batch]}),
        encoding='utf-8',
    )
    record_retirement(
        data_dir,
        {'manifest_sha256': 'f' * 64, 'guard': {}},
        {'path': str(retired_dir), 'reason': 'retired governance batch', 'inventory': {}},
        status='retired',
    )

    (tmp_path / 'config').mkdir()
    (tmp_path / 'research').mkdir()
    cat_pub = {'version': intact_batch, 'provenance': json.dumps({'root': str(intact_dir)})}
    analytics = SimpleNamespace(
        publications=lambda source: [cat_pub] if source == 'governance/catalog' else [],
        latest=lambda source: cat_pub if source == 'governance/catalog' else None,
        pinned_rows=lambda *args: [],
    )
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    monkeypatch.setattr(cli, 'protection', lambda _s: (dict(protected_revisions=[]), []))
    monkeypatch.setattr(cli.AnalyticsStore, 'from_settings', lambda _s: analytics)

    direct_refs = {'listed-2026-12-07-600ca251d212', 'listed-2026-12-07-222222222222'}
    monkeypatch.setattr(
        cli,
        'operational_references',
        lambda _s, _p, marker: set(direct_refs) if marker == 'governance' else set(),
    )

    settings = SimpleNamespace(data_dir=data_dir)
    guard, _, protected = cli.ancillary_protection(settings, 'governance')
    assert str(intact_dir.resolve()) in protected
    assert str(quarantine_dir) in protected
    assert str(retired_dir) not in protected
    assert str(intact_dir.resolve()) in guard['protected_governance_manifests']
    assert str(retired_dir) not in guard['protected_governance_manifests']

    # An unreceipted missing direct reference must still fail closed.
    direct_refs.add('listed-2026-12-07-999999999999')
    with pytest.raises(FileNotFoundError, match='Unretired protected governance directory missing'):
        cli.ancillary_protection(settings, 'governance')
