"""Inventory, validate and receipt superseded tracked workspaces; no deletion here."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import file_digest, sha256
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from psycopg import sql
from psycopg.types.json import Jsonb
from systematic_trading.config import AppSettings
from systematic_trading.market_data.analytics_store import AnalyticsStore
from systematic_trading.portfolio.strategy_allocation import control_state
from systematic_trading.research.strategy_lifecycle import membership
from systematic_trading.runtime_io import atomic_json, exclusive_lock
from systematic_trading.storage.artifact_retention import (
    REVISION, canonical, fingerprint, inventory, record_retirement, retirement_for_path, retirements_for_paths,
    validate_manifest, CLOSED_STUDIES, DISPOSABLE_STUDY_FOLDERS, active_research_metadata,
)
from systematic_trading.storage.postgres import PostgresStore

PATH_REVISION = re.compile(r"tracked_strategies[\\/]+([0-9a-f]{64})")


def publish_retirement_receipt(settings,path):
    record=json.loads(path.read_text(encoding='utf8'))
    if record['status']!='retired':raise ValueError('Only successful retirements enter the serving registry')
    compact={k:v for k,v in record.items() if k!='inventory'}
    compact['inventory']={k:v for k,v in record['inventory'].items() if k not in ('receipts','compact_findings')}
    compact['receipt_path']=str(path.resolve())
    with path.open('rb') as stream:compact['receipt_sha256']=file_digest(stream,'sha256').hexdigest()
    identifier=fingerprint([record['path'],record['manifest_sha256']])
    with PostgresStore.from_settings(settings)._connect() as connection:
        previous=connection.execute("SELECT receipt_id FROM native_analytics.retirements WHERE payload->>'path'=%s "
            "AND payload->>'manifest_sha256'=%s LIMIT 1",(record['path'],record['manifest_sha256'])).fetchone()
        if previous:return False
        connection.execute('INSERT INTO native_analytics.retirements(receipt_id,payload) VALUES (%s,%s)',
            (identifier,Jsonb(compact)))
    return True


def scan_operational_references(settings, specs, *, max_workers=4):
    """Scan operational JSON/JSONB columns once per column across all marker specs."""
    results = {name: set() for name in specs}
    if not specs:
        return results
    with PostgresStore.from_settings(settings)._connect() as c:
        columns = c.execute(
            "SELECT table_schema,table_name,column_name FROM information_schema.columns "
            "WHERE data_type IN ('json','jsonb') AND table_schema IN ('core','events','execution','portfolio')"
        ).fetchall()
    if not columns:
        return results

    ordered = [(name, pattern, marker) for name, (pattern, marker) in specs.items()]
    like_any = [f"%{marker}%" for _, _, marker in ordered]

    def _scan_column(col):
        col_ident = sql.Identifier(col['column_name'])
        schema_ident = sql.Identifier(col['table_schema'])
        table_ident = sql.Identifier(col['table_name'])
        branches = []
        params = [like_any]
        for name, pattern, marker in ordered:
            branches.append(
                sql.SQL("SELECT %s AS key, (regexp_matches(txt,%s,'g'))[1] AS ref FROM matched WHERE txt LIKE %s")
            )
            params.extend([name, pattern, f"%{marker}%"])
        query = (
            sql.SQL(
                "WITH matched AS MATERIALIZED ("
                "SELECT {column}::text AS txt FROM {schema}.{table} WHERE {column}::text LIKE ANY(%s)"
                ") SELECT DISTINCT sub.key, sub.ref FROM ("
            ).format(column=col_ident, schema=schema_ident, table=table_ident)
            + sql.SQL(" UNION ALL ").join(branches)
            + sql.SQL(") AS sub")
        )
        local = {name: set() for name in specs}
        with PostgresStore.from_settings(settings)._connect() as conn:
            for row in conn.execute(query, params):
                key = row['key'] if isinstance(row, dict) else row[0]
                ref = row['ref'] if isinstance(row, dict) else row[1]
                local[key].add(ref)
        return local

    worker_count = min(max(1, int(max_workers)), len(columns))
    if worker_count <= 1:
        partials = [_scan_column(col) for col in columns]
    else:
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            partials = list(pool.map(_scan_column, columns))
    for part in partials:
        for name, vals in part.items():
            results[name].update(vals)
    return results


def protection(settings, *, precomputed_ops=None):
    store = PostgresStore.from_settings(settings)
    analytics = AnalyticsStore.from_settings(settings)
    member = membership(settings, store)
    control = control_state(store)
    publications = [dict(version=p['version'],at=p['published_at']) for p in analytics.publications('tracked-strategies/calculations')]
    if len(publications) < 2:
        raise ValueError("Need two verified complete publications before pruning")
    revisions = {row['version'] for row in publications[:2]}
    if precomputed_ops is not None and 'tracked_strategies' in precomputed_ops:
        operational = set(precomputed_ops['tracked_strategies'])
    else:
        operational = scan_operational_references(settings, {'tracked_strategies': (PATH_REVISION.pattern, 'tracked_strategies')})['tracked_strategies']
    revisions.update(operational)
    for version in publications[:2]:
        docs = analytics.pinned_rows('documents','tracked-strategies/calculations',version['version'])
        for d in docs:
            value = json.loads(d['payload'])
            if isinstance(value, dict) and value.get('lifecycle') == 'archived':
                continue
            revisions.update(PATH_REVISION.findall(canonical(value)))
    state_path = settings.data_dir / 'run/strategy-compute.json'
    compute = json.loads(state_path.read_text(encoding='utf8')) if state_path.exists() else {}
    if compute.get('revision'):
        revisions.add(compute['revision'])
    # Active studies may carry code/input paths in their frozen protocols.
    research_evidence={}
    for path in active_research_metadata(ROOT/'research'):
        content=path.read_text(encoding='utf8')
        research_evidence[str(path.resolve())]=fingerprint(content)
        revisions.update(PATH_REVISION.findall(content))
    guard = dict(membership_revision=member['revision'], monitored=member['monitored'],
                 control_revision=control['revision'], sota=control['sota_key'],
                 active=control['active'], pending=control.get('pending'),
                 publications=[r['version'] for r in publications[:2]],
                 compute_revision=compute.get('revision'), operational_pins=sorted(operational),
                 active_research_metadata=research_evidence,
                 protected_revisions=sorted(revisions))
    return guard, publications


def plan(settings, destination, *, max_candidates=0, base_protection=None, emit=True):
    guard, publications = deepcopy(base_protection) if base_protection is not None else protection(settings)
    allowed = (settings.data_dir / 'tracked_strategies').resolve()
    complete = {p['version'] for p in publications}
    protected = [str(allowed / r) for r in guard['protected_revisions']]
    candidates = []
    cutoff = (datetime.now(UTC) - timedelta(days=7)).timestamp()
    for directory in sorted(allowed.iterdir()):
        if not directory.is_dir() or not REVISION.fullmatch(directory.name) or str(directory) in protected:
            continue
        if directory.name not in complete and directory.stat().st_mtime >= cutoff:
            continue
        summary = inventory(allowed, directory)
        candidates.append(dict(path=str(directory), reason='Superseded complete calculation' if directory.name in complete
                               else 'Unused calculation attempt older than seven days', inventory=summary))
        if max_candidates > 0 and len(candidates) >= max_candidates:
            break
    manifest = dict(schema_version=1, created_at=datetime.now(UTC).isoformat(), allowed_root=str(allowed),
                    guard=guard, protected_paths=protected, candidates=candidates)
    manifest['manifest_sha256'] = fingerprint(manifest)
    atomic_json(destination, manifest)
    summary_payload = dict(manifest=str(destination.resolve()), scope='tracked', candidates=len(candidates), protected=len(protected),
                         logical_gib=round(sum(c['inventory']['logical_bytes'] for c in candidates)/1024**3, 3),
                         exclusive_content_gib=round(sum(c['inventory']['exclusive_content_bytes'] for c in candidates)/1024**3, 3))
    if emit:
        print(canonical(summary_payload))
    return summary_payload


def closed_protection(settings, *, precomputed_ops=None, base_protection=None):
    if base_protection is not None:
        guard,_ = deepcopy(base_protection)
    elif precomputed_ops is not None:
        guard,_ = protection(settings, precomputed_ops=precomputed_ops)
    else:
        guard,_ = protection(settings)
    root=(settings.data_dir/'research').resolve()
    protected=[]
    evidence={}
    references=[]
    for path in (ROOT/'config').glob('*.json'):
        content=path.read_text(encoding='utf8');references.append(content)
        evidence[str(path.resolve())]=fingerprint(content)
    analytics=AnalyticsStore.from_settings(settings)
    for revision in guard['protected_revisions']:
        publication=analytics.publication('tracked-strategies/calculations',revision)
        if publication:references.append(canonical(publication))
    for path in active_research_metadata(ROOT/'research'):
        protected.append(str(root/path.parent.name))
        content=path.read_text(encoding='utf8')
        evidence[str(path.resolve())]=fingerprint(content)
        references.append(content)
    for study in CLOSED_STUDIES:
        if any(study in value for value in references):protected.append(str(root/study))
    # Execution and portfolio JSON references pin a whole selected study. Old
    # research registry rows deliberately do not, per the operator's waiver.
    if precomputed_ops is not None and 'closed_studies' in precomputed_ops:
        protected.extend(str(root/r) for r in precomputed_ops['closed_studies'])
    else:
        with PostgresStore.from_settings(settings)._connect() as c:
            columns=c.execute("SELECT table_schema,table_name,column_name FROM information_schema.columns "
                "WHERE data_type IN ('json','jsonb') AND table_schema IN ('core','events','execution','portfolio')").fetchall()
            pattern='('+'|'.join(sorted(CLOSED_STUDIES))+')'
            for col in columns:
                query=sql.SQL("SELECT DISTINCT (regexp_matches({column}::text,%s,'g'))[1] AS study FROM {schema}.{table} "
                    "WHERE {column}::text LIKE %s").format(column=sql.Identifier(col['column_name']),
                    schema=sql.Identifier(col['table_schema']),table=sql.Identifier(col['table_name']))
                protected.extend(str(root/r['study']) for r in c.execute(query,(pattern,'%research%')))
    guard['active_study_protocols']=evidence
    guard['protected_studies']=sorted(set(protected))
    findings_by_study={}
    for study in sorted(CLOSED_STUDIES):
        study_root=root/study
        if str(study_root) in protected:continue
        findings=[p for p in study_root.glob('*.json') if p.name in
            {'report.json','analysis.json','statistics.json','summary.json','grid_summary.json','acceptance.json'}]
        if not (study_root/'protocol.json').is_file() or not findings:continue
        findings_by_study[study]={str(p.resolve()):sha256(p.read_bytes()).hexdigest()
            for p in [study_root/'protocol.json',*findings]}
    guard['retained_study_findings']=findings_by_study
    return guard,root,sorted(set(protected))


def closed_plan(settings,destination,*,max_candidates=0,precomputed_ops=None,base_protection=None,emit=True):
    guard,root,protected=closed_protection(settings,precomputed_ops=precomputed_ops,base_protection=base_protection)
    candidates=[]
    for study in sorted(CLOSED_STUDIES):
        if str(root/study) in protected:continue
        # Keep the declared recipe and at least one retained result before
        # considering any generated leaf of a completed study.
        if study not in guard['retained_study_findings']:continue
        for name in sorted(DISPOSABLE_STUDY_FOLDERS):
            directory=root/study/name
            if not directory.is_dir():continue
            summary=inventory(root,directory)
            # Preserve compact final findings that live inside a run directory,
            # alongside the retained top-level protocol/runners/reports.
            compact=[]
            for path in directory.rglob('*.json'):
                if path.name not in {'analysis.json','summary.json','grid_summary.json','acceptance.json','statistics.json','gate.json','replay_validation.json'}:
                    continue
                if path.stat().st_size>5*1024**2:raise ValueError('Review large study summary before retirement: '+str(path))
                raw=path.read_text(encoding='utf8')
                compact.append(dict(path=str(path.relative_to(directory)),payload=json.loads(raw)))
            summary['compact_findings']=compact
            candidates.append(dict(path=str(directory),reason='Completed exploratory study; findings and rerun recipe retained; exact replay waived',inventory=summary))
            if max_candidates>0 and len(candidates)>=max_candidates:break
        if max_candidates>0 and len(candidates)>=max_candidates:break
    manifest=dict(schema_version=1,scope='closed_studies',created_at=datetime.now(UTC).isoformat(),allowed_root=str(root),
        guard=guard,protected_paths=sorted(set(protected)),candidates=candidates)
    manifest['manifest_sha256']=fingerprint(manifest);atomic_json(destination,manifest)
    summary_payload=dict(manifest=str(destination.resolve()),scope='closed_studies',candidates=len(candidates),protected=sorted(set(protected)),
        exclusive_content_gib=sum(r['inventory']['exclusive_content_bytes'] for r in candidates)/1024**3)
    if emit:
        print(canonical(summary_payload))
    return summary_payload


def operational_references(settings,pattern,marker):
    return scan_operational_references(settings,{'ref':(pattern,marker)})['ref']


def ancillary_protection(settings,scope,*,precomputed_ops=None,base_protection=None):
    from systematic_trading.research.governed_inputs import GovernedInputs
    from systematic_trading.lean.contracts import sha256
    if base_protection is not None:
        guard,publications=deepcopy(base_protection)
    elif precomputed_ops is not None:
        guard,publications=protection(settings,precomputed_ops=precomputed_ops)
    else:
        guard,publications=protection(settings)
    analytics=AnalyticsStore.from_settings(settings)
    root=(settings.data_dir/('governance' if scope=='governance' else 'tracked_models')).resolve()
    texts=[];evidence={}
    for path in [*(ROOT/'config').glob('*.json'),*active_research_metadata(ROOT/'research')]:
        text=path.read_text(encoding='utf8');texts.append(text);evidence[str(path)]=fingerprint(text)
    for p in publications[:2]:
        texts.append(canonical(analytics.publication('tracked-strategies/calculations',p['version'])))
        texts.extend(r['payload'] for r in analytics.pinned_rows('documents','tracked-strategies/calculations',p['version'])
            if r.get('media_type')=='application/json')
    # Execution-pinned older calculations can retain their own model or data
    # vintages even when the current calculation has moved to a newer revision.
    for revision in guard['protected_revisions']:
        publication=analytics.publication('tracked-strategies/calculations',revision)
        if publication:
            texts.append(canonical(publication))
    for source_id in ('strategy-serving','strategy-promotion'):
        publication=analytics.latest(source_id)
        if publication:
            texts.append(canonical(publication))
            texts.extend(r['payload'] for r in analytics.pinned_rows('documents',source_id,publication['version'])
                if r.get('media_type')=='application/json')
    if scope=='models':
        pattern=r'tracked_models[\\/]+([a-f0-9]{64})'
        pins=set(precomputed_ops['tracked_models']) if (precomputed_ops is not None and 'tracked_models' in precomputed_ops) else operational_references(settings,pattern,'tracked_models')
        for value in texts:pins.update(re.findall(pattern,value))
        protected={str(root/p) for p in pins}
        guard['protected_models']=sorted(pins)
    else:
        export_path=settings.data_dir/'maintenance/windows-cutover/native-export.json'
        final_export=settings.data_dir/'maintenance/windows-cutover/native-export-final.json'
        protected_export=settings.data_dir/'maintenance/windows-cutover/native-export-final-v2.json'
        if protected_export.exists():final_export=protected_export
        if final_export.exists():export_path=final_export
        export=json.loads(export_path.read_text(encoding='utf8'))
        catalogs={p['version']:p for p in analytics.publications('governance/catalog')}
        batches=set(export['catalogs'])
        latest_cat=analytics.latest('governance/catalog')
        if latest_cat and latest_cat.get('version'):
            batches.add(latest_cat['version'])
        live_recent=0
        for pub in analytics.publications('governance/catalog'):
            ver=pub.get('version')
            if not ver:
                continue
            try:
                pub_root=Path(json.loads(pub.get('provenance') or '{}').get('root',''))
            except (ValueError,TypeError):
                continue
            if (pub_root/'manifest.json').is_file():
                batches.add(ver)
                live_recent+=1
                if live_recent>=2:
                    break
        batch_ops=set(precomputed_ops['batch']) if (precomputed_ops is not None and 'batch' in precomputed_ops) else operational_references(settings,r'([a-f0-9]{64})','batch')
        batches.update(batch_ops & catalogs.keys())
        direct=set(precomputed_ops['governance']) if (precomputed_ops is not None and 'governance' in precomputed_ops) else operational_references(settings,r'governance[\\/]+((?:listed|research)-\d{4}-\d{2}-\d{2}-[a-f0-9]{12})','governance')
        for value in texts:
            batches.update(set(re.findall(r'[a-f0-9]{64}',value)) & catalogs.keys())
            direct.update(re.findall(r'governance[\\/]+((?:listed|research)-\d{4}-\d{2}-\d{2}-[a-f0-9]{12})',value))
        direct_paths=[str(root/name) for name in direct]
        retired_direct=retirements_for_paths(settings.data_dir,direct_paths)
        protected={p for p in direct_paths if Path(p).exists() or retired_direct.get(p) is None}
        live_batches=set()
        for batch in batches:
            if batch not in catalogs:continue
            batch_root=Path(json.loads(catalogs[batch]['provenance'])['root'])
            if not (batch_root/'manifest.json').is_file() and retirement_for_path(settings.data_dir,str(batch_root)) is not None:
                continue
            reader=GovernedInputs(batch_root,batch)
            live_batches.add(batch)
            while reader:
                protected.add(str(reader.root.resolve()));reader=reader.parent
        protected_manifests={}
        for p in sorted(protected):
            mp=Path(p)/'manifest.json'
            if mp.is_file():
                protected_manifests[p]=sha256(mp)
            elif not Path(p).exists() and retirement_for_path(settings.data_dir,p) is None:
                raise FileNotFoundError('Unretired protected governance directory missing: '+str(mp))
        guard.update(export_plan_sha256=export['sha256'],export_plan_path=str(export_path.resolve()),protected_governance_batches=sorted(live_batches),
            protected_governance_manifests=protected_manifests)
    guard['active_protocols_and_config']=evidence
    return guard,root,sorted(protected)


def ancillary_plan(settings,destination,scope,*,max_candidates=0,precomputed_ops=None,base_protection=None,emit=True):
    from systematic_trading.lean.contracts import sha256
    guard,root,protected=ancillary_protection(settings,scope,precomputed_ops=precomputed_ops,base_protection=base_protection)
    known={p['version'] for p in AnalyticsStore.from_settings(settings).publications('governance/catalog')} if scope=='governance' else None
    candidates=[]
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or str(directory) in protected:continue
        if scope=='governance':
            if not re.fullmatch(r'(listed|research)-\d{4}-\d{2}-\d{2}-[a-f0-9]{12}',directory.name):continue
            if not (directory/'manifest.json').exists() or sha256(directory/'manifest.json') not in known:continue
        elif not REVISION.fullmatch(directory.name) or not (directory/'complete.json').exists():continue
        summary=inventory(root,directory,receipt_payload=scope!='governance')
        candidates.append(dict(path=str(directory),reason='Superseded unreferenced '+scope+' projection; canonical active dependencies retained',inventory=summary))
        if emit:
            print(canonical(dict(inventoried=directory.name,files=summary['file_count'])),flush=True)
        if max_candidates>0 and len(candidates)>=max_candidates:break
    manifest=dict(schema_version=1,scope=scope,created_at=datetime.now(UTC).isoformat(),allowed_root=str(root),guard=guard,
        protected_paths=protected,candidates=candidates)
    manifest['manifest_sha256']=fingerprint(manifest);atomic_json(destination,manifest)
    summary_payload=dict(manifest=str(destination.resolve()),scope=scope,candidates=len(candidates),protected=len(protected),
        logical_gib=sum(r['inventory']['logical_bytes'] for r in candidates)/1024**3,
        exclusive_content_gib=sum(r['inventory']['exclusive_content_bytes'] for r in candidates)/1024**3)
    if emit:
        print(canonical(summary_payload),flush=True)
    return summary_payload


def plan_all(settings,manifest_dir,*,max_candidates=0,prefix='startup'):
    """Plan all 4 retention scopes in a single DB JSONB scan and shared protection pass."""
    manifest_dir=Path(manifest_dir)
    manifest_dir.mkdir(parents=True,exist_ok=True)
    closed_pattern='('+'|'.join(sorted(CLOSED_STUDIES))+')'
    ops=scan_operational_references(settings,{
        'tracked_strategies':(PATH_REVISION.pattern,'tracked_strategies'),
        'closed_studies':(closed_pattern,'research'),
        'tracked_models':(r'tracked_models[\\/]+([a-f0-9]{64})','tracked_models'),
        'batch':(r'([a-f0-9]{64})','batch'),
        'governance':(r'governance[\\/]+((?:listed|research)-\d{4}-\d{2}-\d{2}-[a-f0-9]{12})','governance'),
    })
    base=protection(settings,precomputed_ops=ops)
    token=uuid4().hex
    summaries=[
        plan(settings,manifest_dir/f'{prefix}-tracked-{token}.json',max_candidates=max_candidates,base_protection=base,emit=False),
        ancillary_plan(settings,manifest_dir/f'{prefix}-models-{token}.json','models',max_candidates=max_candidates,precomputed_ops=ops,base_protection=base,emit=False),
        closed_plan(settings,manifest_dir/f'{prefix}-closed_studies-{token}.json',max_candidates=max_candidates,precomputed_ops=ops,base_protection=base,emit=False),
        ancillary_plan(settings,manifest_dir/f'{prefix}-governance-{token}.json','governance',max_candidates=max_candidates,precomputed_ops=ops,base_protection=base,emit=False),
    ]
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'plan-all', 'verify', 'intent', 'record'])
    parser.add_argument('--manifest', type=Path, required=False)
    parser.add_argument('--manifest-dir', type=Path, required=False)
    parser.add_argument('--target')
    parser.add_argument('--scope',choices=['tracked','closed_studies','governance','models'],default='tracked')
    parser.add_argument('--max-candidates',type=int,default=0,help='Bound planned candidates per invocation (0 = unlimited).')
    args = parser.parse_args()
    settings = AppSettings()
    if args.action == 'plan-all':
        if not args.manifest_dir:
            raise ValueError('--manifest-dir is required for plan-all')
        with exclusive_lock(settings.data_dir / 'run/research-retention.lock'):
            summaries = plan_all(settings, args.manifest_dir, max_candidates=args.max_candidates)
        print(canonical(dict(manifests=summaries)), flush=True)
        return
    if not args.manifest:
        raise ValueError('--manifest is required')
    if args.action == 'plan':
        with exclusive_lock(settings.data_dir / 'run/research-retention.lock'):
            if args.scope in ('governance','models'):ancillary_plan(settings,args.manifest,args.scope,max_candidates=args.max_candidates)
            else:(closed_plan if args.scope=='closed_studies' else plan)(settings, args.manifest, max_candidates=args.max_candidates)
        return
    manifest = json.loads(args.manifest.read_text(encoding='utf8'))
    if manifest.get('manifest_sha256') != fingerprint({k:v for k,v in manifest.items() if k != 'manifest_sha256'}):
        raise ValueError('Retirement manifest changed')
    if args.action == 'verify':
        if manifest.get('scope') in ('governance','models'):
            guard,root,_=ancillary_protection(settings,manifest['scope'])
            if manifest['scope']=='governance':
                completed=Path(guard['export_plan_path']).with_suffix('.completed.json')
                if not completed.exists() or json.loads(completed.read_text())['plan_sha256']!=guard['export_plan_sha256']:
                    raise ValueError('Verified native data export must finish before governance retirement')
            validate_manifest(manifest,guard,root)
        elif manifest.get('scope')=='closed_studies':
            guard,_,_=closed_protection(settings)
            # Retained findings are derived from sealed files; compare the file
            # inventory independently of those copied compact summaries.
            stripped=json.loads(json.dumps(manifest))
            for candidate in stripped['candidates']:candidate['inventory'].pop('compact_findings',None)
            stripped['manifest_sha256']=fingerprint({k:v for k,v in stripped.items() if k!='manifest_sha256'})
            validate_manifest(stripped,guard,settings.data_dir/'research')
        else:
            guard, _ = protection(settings)
            validate_manifest(manifest, guard, settings.data_dir / 'tracked_strategies')
        print(canonical(dict(verified=True, manifest_sha256=manifest['manifest_sha256'])))
    else:
        matches = [r for r in manifest['candidates'] if r['path'] == args.target]
        if len(matches) != 1:
            raise ValueError('Target is not uniquely selected by manifest')
        receipt=record_retirement(settings.data_dir, manifest, matches[0], status='retired' if args.action == 'record' else 'intent')
        if args.action=='record':publish_retirement_receipt(settings,receipt)


if __name__ == '__main__':
    main()
