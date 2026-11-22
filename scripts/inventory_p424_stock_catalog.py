"""Bounded local source inventory. No network, bars, action rows, or licensed rows output."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

REPO = Path('D:/projects/systematic_trading')
sys.path.insert(0, str(REPO / 'src'))
from systematic_trading.research.governed_inputs import GovernedInputs

ROOT = REPO / 'var/governance/listed-2026-11-03-51dad8709493'
BATCH = 'ebffbedaaf8ae35bd5654887f83459156abff13d12537b2bd614e593c64ee77d'
ARCHIVES = Path('D:/systematic_trading_data/source-archives/wrds')

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('Review output exists; choose a new output path')
    reader = GovernedInputs(ROOT, BATCH)
    catalog = json.loads(reader.checked('catalog.json').read_text(encoding='utf8'))
    policy = json.loads(reader.checked('policy.json').read_text(encoding='utf8'))
    audits = {}
    keep = ('symbol','status','first','last','rows','raw_rows','raw_volume_rows','expected_sessions',
            'internal_gaps','raw_internal_coverage_complete','adjusted_internal_coverage_complete',
            'identity_status','historical_available_at','full_listing_history_certified',
            'raw_tape_certified','listing_boundary','tail_status')
    for symbol in ('A','AAPL','CSL'):
        audit = reader.audit(symbol)
        audits[symbol] = {key:audit.get(key) for key in keep}
    dated = [row for row in catalog if row.get('first') and row.get('last')]
    manifest_refs = []
    for folder in sorted(ARCHIVES.iterdir()):
        path = folder / 'manifest.json'
        if not path.is_file():
            continue
        manifest = json.loads(path.read_text(encoding='utf8'))
        queries = manifest.get('queries', [])
        manifest_refs.append({
            'root': str(folder), 'manifest_path': str(path), 'manifest_sha256': digest(path),
            **{key:manifest.get(key) for key in ('status','started_at','completed_at','source_release',
                'historical_availability_certified','read_only','tls')},
            'queries': [{key:query.get(key) for key in ('name','path','rows','captured_at','sha256',
                        'response_sha256')} | {'query_sha256':hashlib.sha256(
                            query.get('query','').encode()).hexdigest()} for query in queries],
        })
    daily_fields = 'permno hdrcusip permco siccd nasdissuno yyyymmdd sharetype securitytype securitysubtype usincflg issuertype primaryexch conditionaltype tradingstatusflg dlycaldt dlydelflg dlyprc dlyprcflg dlycap dlycapflg dlyprevprc dlyprevprcflg dlyprevdt dlyprevcap dlyprevcapflg dlyret dlyretx dlyreti dlyretmissflg dlyretdurflg dlyorddivamt dlynonorddivamt dlyfacprc dlydistretflg dlyvol dlyclose dlylow dlyhigh dlybid dlyask dlyopen dlynumtrd dlymmcnt dlyprcvol dlycumfacpr dlycumfacshr cusip ticker exchangetier shrout'.split()
    identity_fields = 'permno secinfostartdt secinfoenddt securitybegdt securityenddt securityhdrflg hdrcusip hdrcusip9 cusip cusip9 primaryexch conditionaltype exchangetier tradingstatusflg securitynm shareclass usincflg issuertype securitytype securitysubtype sharetype securityactiveflg delactiontype delstatustype delreasontype delpaymenttype ticker tradingsymbol permco siccd naics icbindustry uesindustry nasdcompno nasdissuno issuernm'.split()
    out = {
        'inventory_version':1, 'generated_at':datetime.now(timezone.utc).isoformat(),
        'scope':'Read-only source qualification inventory; no strategy or market-data publication; no licensed source rows.',
        'governed': {
            'root':str(ROOT),'batch':BATCH,'checked_files':reader.used,
            'catalog_shape':'list of per-symbol audit metadata; heterogeneous keys',
            'catalog_fields':sorted({key for row in catalog for key in row}),
            'entries':len(catalog), 'statuses':dict(Counter(row.get('status','missing') for row in catalog)),
            'dated_entries':len(dated), 'union_first':min(row['first'] for row in dated),
            'union_last':max(row['last'] for row in dated),
            'identity_statuses':dict(Counter(row.get('identity_status','missing') for row in catalog)),
            'full_listing_history_certified_count':sum(row.get('full_listing_history_certified') is True for row in catalog),
            'non_null_historical_available_at_count':sum(row.get('historical_available_at') is not None for row in catalog),
            'policy':policy,'bounded_audits':audits,
            'limitations':[
                'Date extrema describe a union, not full cohort coverage over the interval.',
                'Governed does not mean unrestricted admission: audit status, dated identity, price basis, availability and listing history gates still apply.',
                'Long adjusted prices use a back-adjusted Yahoo price convention, not a dividend reinvestment total-return index.',
                'Raw price and volume reconstruction is not tape-certified. No full bars or action files were read for this inventory.',
            ],
        },
        'wrds_manifest_refs':manifest_refs,
        'retained_crsp':{
            'broad':{
                'archive':'alpha33-20261107T154857395500Z', 'table':'crsp_a_stock.dsf_v2',
                'window':['2025-02-28','2025-05-30'],'daily_chunks':28,
                'fields':'permno dlycaldt cusip ticker dlyopen dlyclose dlyprc dlyprcflg dlyretmissflg'.split(),
                'holdings_identity_rows':2755,'signal_identity_rows':2816,
                'limitation':'Short price-only extract: no actual return, volume or action amount fields.',
            },
            'pilot':{
                'archive':'pilot-20261107T141349139724Z','table':'crsp_a_stock.dsf_v2',
                'window':['2024-02-27','2025-02-28'],'rows':2783,'permnos':11,'sessions':253,
                'fields':daily_fields,'positive_delisting_examples':0,
                'aggregate_flags':{'dlydelflg':{'N':2783},'dlyprcflg':{'TR':2559,'BA':224},
                    'dlyretmissflg':{'NA':2783},'dlyretdurflg':{'D1':2145,'D3':517,'D4':55,'D2':66},
                    'dlydistretflg':{'NO':2755,'C1':28}},
                'nonzero_ordinary_dividend_rows':28,'nonzero_nonordinary_dividend_rows':0,
                'limitation':'Narrow source-inspection pilot, no standalone action/delisting extract and no delisting-positive row. Does not qualify a long full-cohort return panel.',
            },
            'identity_table':'crsp_a_stock.stksecurityinfohist','identity_fields':identity_fields,
            'verification_performed_this_session':{
                'alpha33_complete':'All 31 query payload compressed hashes, decompressed hashes, row counts and supporting manifest files passed.',
                'pilot':'All 5 query payload compressed hashes, decompressed hashes, row counts and supporting manifest files passed.',
                'other_archives':'Manifest inventory only; access metadata receipts use an older schema and were not all payload-verified.'},
            'source_release':None,'historical_availability_certified':False,
            'global_coverage':'Existing access discovery searched crsp% and taq% only. No evidence of Compustat Global entitlement or a retained broad global stock return panel.',
        },
        'publication_refs':[
            {'path':str(REPO/'research/p421-coverage-20261104-v1/pins.json'),'role':'Existing broad governed batch pin'},
            {'source':'governance/research/p421-alpha33-pilot-20261108-v2',
             'version':'5b39b062720d3bb163a6a2e2ec57dd3b193d2f102a19f175ac445d18a796dfb2',
             'rows':173702,'securities':2734,'sessions':64,'independent_overlap_rows':144312,
             'single_source_audited_rows':29390,
             'projection':str(REPO/'var/research/p421-alpha33-pilot-20261108-v2/audited-crsp-projection.json.gz'),
             'limitation':'Raw-price publication for short Alpha33 pilot; not long total-return history.'},
            {'source':'governance/pilots/p421-crsp-daily-v1',
             'version':'b7fd82745c01aba59eb50aad4c5172b128294d639dc1ed3b392cbf99fde3ae38',
             'observations':2277,'documents':2,'active_catalog_admission':False,
             'limitation':'Nine uniquely joined ticker pilot; historical available_at null.'},
        ],
        'official_return_semantics':[
            {'url':'https://wrds-www.wharton.upenn.edu/documents/2084/Webinar.pdf','claim':'WRDS maps CIZ StkDlySecurityData to DSF_V2 (slide 27).'},
            {'url':'https://www.crsp.org/wp-content/uploads/guides/CRSP_US_Stock_%26_Indexes_Database_Guide_Flat_File_Format_2.0.pdf',
             'claim':'Pages 16-17: DlyRet is total return; DlyRetx excludes ordinary dividends; DlyRetI is income return from ordinary dividends. Ordinary/nonordinary dividend amounts are already used in return calculation. DlyDelFlg Y identifies a delisting-return row. Page 31: NA is nonmissing; D1 is one calendar day, D* one trading day; DlyPrcFlg distinguishes closing trade TR and bid/ask BA.'},
            {'url':'https://www.crsp.org/wp-content/uploads/appendix/FlagType_MU.html',
             'claim':'DelistConvDaily: daily delisting fields are conventionally stored on the trading day immediately after the delisting date, not necessarily the payment date. DelistConvSlicing: an additional name interval covers post-delist time to payment.'},
            {'url':'https://www.crsp.org/crsp_pdf/crsp-us-stock-indexes-databases-siz-to-ciz-executive-summary/',
             'claim':'CIZ monthly returns compound daily returns with dividends reinvested on ex-dates; legacy monthly holding-period returns used month-end reinvestment. Daily-compounding convention also changes delisting return treatment.'},
        ],
        'followup_qualification_contract':{
            'decision':'Do not start a strategy test or large extract until the frozen cohort identity and source gap report is complete.',
            'identity':[
                'Use the full frozen original holdings cohort and dated CUSIP9-to-PERMNO identity intervals at both report and decision dates; preserve unmatched, ambiguous, changed-identity and unavailable cases.',
                'Retained US identities are partial evidence only. Discover relevant global schema/table metadata and licensing first; do not infer unavailable global observations from a CRSP-only search.',
            ],
            'bounded_next_extract':[
                'Pin cohort, date windows, PERMNO set, expected counts, source/table release or explicitly unknown release, capture time, exact SQL/parameters and both compressed/decompressed checksums.',
                'Request explicit daily return, income, dividend amount, factor, volume and flag columns from crsp_a_stock.dsf_v2, plus dated security identity history. Preserve vendor rows including post-delist payoff rows; do not filter only current active US listings or require a positive trade close/open for every valid return.',
                'Confirm actual exposed distribution and delisting table names/schema from metadata, then obtain bounded event receipts needed to reconcile at least one split, ordinary and nonordinary dividend, security change and delisting. Existing pilot has no positive delisting example.',
                'Handle windows with prior observation support and complete terminal-event treatment; do not truncate at the last exchange price or silently assign zero to unknown delisting return.',
            ],
            'return_contract':[
                'Treat CIZ DlyRet as the vendor total-return series, including rows marked DlyDelFlg Y; do not add cash dividends or append legacy DLRET a second time.',
                'Use event tables to audit attribution and economic continuity, not to duplicate payments already in DlyRet. If an event or return is missing, retain explicit missingness and fail qualification rather than guess.',
                'Retain DlyRetMissFlg and DlyRetDurFlg. NA means available; D2-D4 can represent ordinary weekend/holiday one-trading-period returns, so D1-only is invalid.',
                'Distinguish observed trade prices, bid/ask prices, vendor total returns, and reconstructed adjusted prices. Qualify each separately; no silent basis substitution.',
            ],
            'publication_gate':'Retained source archives are for inspection/reconciliation. Audit and publish a pinned, hashed, supported continuous input version before any historical strategy calculation; capture time alone never certifies historical availability.',
        },
    }
    args.output.write_text(json.dumps(out,indent=2,sort_keys=True)+'\n',encoding='utf8')
    print(json.dumps({'output':str(args.output),'sha256':digest(args.output),'catalog_entries':len(catalog),
                      'archive_manifests':len(manifest_refs),'bounded_audits':list(audits)}))

if __name__ == '__main__':
    main()
