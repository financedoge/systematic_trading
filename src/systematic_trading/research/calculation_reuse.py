"""Reuse validated numerical results only across identity-only catalog changes."""
from copy import deepcopy
from datetime import UTC, datetime
import json
from pathlib import Path

from systematic_trading.market_data.analytics_store import digest, encode


def numerical_provenance(provenance):
    value = deepcopy(provenance)
    # These are catalog identities, not model batches, availability, or hashes.
    value.pop('batch', None)
    for family in ('m1_14', 'broadtrend', 'core_mf_58'):
        if family in value:
            value[family].pop('batch', None)
    return value


def numerical_revision(config, provenance, definitions, sota, fx_version, code):
    return digest(encode(dict(contract=1, config=config, inputs=numerical_provenance(provenance),
                              definitions=[d.to_dict() for d in definitions], sota=sota.to_dict(),
                              fx_version=fx_version, code=code)))


def reusable_publication(analytics, source, current, key, inputs, active_keys):
    if not current:
        return None
    prior = json.loads(current['provenance'])
    if (prior.get('numerical_revision') != key
            or numerical_provenance(prior.get('inputs', {})) != numerical_provenance(inputs)):
        return None
    documents = analytics.pinned_rows('documents', source, current['version'])
    if len(documents) != current['document_count']:
        raise ValueError('Reusable calculation document count differs from its publication')
    indexed = {row['point_key']: row for row in documents}
    for strategy in active_keys:
        if 'detail/'+strategy not in indexed or 'report/'+strategy not in indexed:
            return None
        detail = json.loads(indexed['detail/'+strategy]['payload'])
        # Retained results must retain their executable evidence and recipe too.
        if not detail.get('artifact_path') or not Path(detail['artifact_path']).is_dir():
            return None
    observations = analytics.pinned_rows('observations', source, current['version'])
    if len(observations) != current['observation_count']:
        raise ValueError('Reusable calculation observation count differs from its publication')
    metadata = {'workspace', 'source_id', 'version', 'ingested_at'}
    clean = lambda rows: [{k: v for k, v in row.items() if k not in metadata} for row in rows]
    origin = prior.get('reuse', {}).get('calculated_revision', current['version'])
    receipt = dict(contract=1, calculated_revision=origin, previous_publication=current['version'],
                   numerical_revision=key, original_batch=prior.get('reuse', {}).get('original_batch', prior['inputs']['batch']),
                   verified_batch=inputs['batch'], revalidated_at=datetime.now(UTC).isoformat(),
                   reason='Consumed audited inputs and executable contract are unchanged; catalog identity only.')
    # Preserve computedAt, original bundle lineage and observation availability.
    documents = clean(documents)
    documents.append(dict(point_key='calculation-revalidation', media_type='application/json', payload=encode(receipt)))
    documents = [row for row in documents[:-1] if row['point_key'] != 'calculation-revalidation'] + documents[-1:]
    return clean(observations), documents, prior, receipt
