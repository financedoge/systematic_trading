const assert = require('node:assert/strict');
const vm = require('node:vm');
const html = require('node:fs').readFileSync(0, 'utf8');
const elements = new Map();
const get = id => {
  if (!elements.has(id)) elements.set(id, {textContent:'', innerHTML:'', dataset:{}, hidden:false, attrs:{},
    setAttribute(key, value) {this.attrs[key] = value}, removeAttribute(key) {delete this.attrs[key]},
    addEventListener(_, handler) {this.click = handler}});
  return elements.get(id);
};
const observed = '2026-12-01T04:05:00Z';
const research = {state:'running', started_at:'2026-12-01T04:00:00Z', updated_at:observed,
  elapsed_seconds:300, update_age_seconds:20, completed:1, total:3, active:1, queued:1, failed:0, waiting:0,
  steps:[{id:'prices', name:'Check audited prices', state:'completed'},
    {id:'tracked', name:'Calculate strategies', state:'running', started_at:'2026-12-01T04:01:00Z'},
    {id:'serving', name:'Publish reports', state:'queued'}]};
const calculation = {phase:'replaying', started_at:'2026-12-01T04:01:00Z', updated_at:observed,
  jobs:[{key:'completed',label:'Base replay',status:'completed',started_at:'2026-12-01T04:01:00Z',finished_at:'2026-12-01T04:02:00Z'},
    {key:'running',label:'<img src=x onerror="bad()">',strategy_names:['FR25','M1'],status:'running',started_at:'2026-12-01T04:02:00Z'},
    {key:'queued',label:'Required benchmark',dependency_only:true,status:'queued'}]};
let payload = {research_running:true, strategy_stale:true, strategy_freshness_message:'Expected Nov 30; NAV Nov 27',
  progress:{observed_at:observed, summary:'Research refresh: 1/3 steps completed; running.', refresh_pending:true, refresh_requested_at:observed,
    lanes:{research, operations:{...research, state:'completed', active:0, completed:3, queued:0}}, calculation}};
let tick, requests = 0, fail = false, pending;
const context = {document:{getElementById:get}, Date, Number, AbortSignal,
  fetch:async (url, options) => {
    requests++;
    assert.equal(url, '/api/v1/analytics/status');
    assert.equal(options.cache, 'no-store');
    if (pending) await pending;
    if (fail) throw Error('offline');
    return {ok:true,json:async () => payload};
  }, setInterval:(fn, ms) => {assert.equal(ms, 5000); tick = fn}};
const script = html.match(/<script id="calculation-progress-script">([\s\S]*?)<\/script>/)[1];
vm.runInNewContext(script, context);
const flush = () => new Promise(resolve => setImmediate(resolve));
(async () => {
  await flush();
  assert.equal(get('cp-status').textContent, 'Running');
  assert.equal(get('cp-research').hidden, false);
  assert.equal(get('cp-calculation').hidden, false);
  assert.equal(get('cp-stage-bar').value, 1 / 3 * 100);
  assert.equal(get('cp-queue-bar').value, 1 / 3 * 100);
  assert.match(get('cp-current').textContent, /elapsed 5m 0s · last step update 20s ago/);
  assert.match(get('cp-stage-count').textContent, /1 of 3 refresh steps complete/);
  assert.match(get('cp-queue-count').textContent, /1 running · 1 queued/);
  assert.match(get('cp-request').textContent, /Another refresh is queued/);
  assert.match(get('cp-stages').innerHTML, /aria-current="step"/);
  assert.match(get('cp-jobs').innerHTML, /&lt;img src=x onerror=&quot;bad\(\)&quot;&gt;/);
  assert.ok(!get('cp-jobs').innerHTML.includes('<img'));
  assert.match(get('cp-jobs').innerHTML, /Required strategy dependency/);
  assert.match(get('cp-jobs').innerHTML, /FR25, M1/);
  assert.match(get('cp-freshness').textContent, /Expected Nov 30/);

  payload = {...payload, errors:{'tracked-strategies':'<script>bad()</script>'},
    progress:{...payload.progress, refresh_pending:false, lanes:{research:{...research,state:'failed',active:0,failed:1}},
      calculation:{...calculation, phase:'failed', jobs:calculation.jobs.map(row => row.status === 'running' ? {...row,status:'failed',message:'<script>bad()</script>'} : row)}}};
  await tick();
  assert.equal(get('cp-status').textContent, 'Failed');
  assert.equal(get('cp-request').hidden, true);
  assert.equal(get('cp-issue').hidden, false);
  assert.match(get('cp-issue').textContent, /<script>bad\(\)<\/script>/);
  assert.match(get('cp-jobs').innerHTML, /&lt;script&gt;bad\(\)&lt;\/script&gt;/);
  assert.match(get('cp-queue-count').textContent, /1 failed/);
  assert.equal(get('cp-queue-bar').value, 1 / 3 * 100, 'Failures do not imply successful completion');

  payload = {...payload, errors:{}, deferred:{'tracked-strategies':'Waiting for backup lock'},
    progress:{...payload.progress, lanes:{research:{...research,state:'waiting',active:0,waiting:1}}, calculation:null}};
  await tick();
  assert.equal(get('cp-status').textContent, 'Waiting');
  assert.match(get('cp-issue').textContent, /Waiting for backup lock/);
  assert.equal(get('cp-calculation').hidden, true, 'A new waiting pass must not reuse a previous calculation queue');

  payload = {...payload, research_running:false, deferred:{}, progress:{...payload.progress,
    lanes:{research:{...research,state:'stopped'}}, calculation:{...calculation,current:false}}};
  await tick();
  assert.match(get('cp-phase').textContent, /Last reported calculation/);
  assert.match(get('cp-jobs').innerHTML, /Last seen running/);
  assert.match(get('cp-issue').textContent, /worker is stopped/);

  const lastRows = get('cp-jobs').innerHTML;
  fail = true;
  await tick();
  assert.equal(get('cp-status').textContent, 'Status unavailable');
  assert.equal(get('cp-stage-bar').hidden, true);
  assert.equal(get('cp-queue-bar').hidden, true);
  assert.match(get('cp-current').textContent, /last received snapshot/);
  assert.equal(get('cp-jobs').innerHTML, lastRows, 'Keep the last received queue with an explicit unconfirmed label');
  assert.equal(get('calculation-progress').dataset.confirmed, 'false', 'Unconfirmed work must lose active styles');

  fail = false;
  payload = {enabled:false};
  await tick();
  assert.equal(get('cp-status').textContent, 'Unavailable');
  assert.equal(get('cp-calculation').hidden, true);
  assert.equal(get('cp-research').hidden, true);

  payload = {progress:{observed_at:observed, calculation:{state:'failed',phase:'failed',error:'Input hashes differ',jobs:[]}}};
  await tick();
  assert.match(get('cp-calculation-message').textContent, /Input hashes differ/);
  assert.equal(get('cp-calculation-message').hidden, false);
  assert.match(get('cp-jobs').innerHTML, /before this calculation stopped/);
  assert.equal(get('cp-queue-bar').hidden, true);
  payload.progress.calculation = {state:'completed',phase:'complete',outcome:'unchanged',jobs:[]};
  await tick();
  assert.match(get('cp-jobs').innerHTML, /No replay groups were needed/);
  assert.equal(get('cp-calculation-message').hidden, true);

  payload = {research_running:true, progress:{observed_at:observed,lanes:{research:{...research,state:'completed',completed:3,active:0,queued:0,finished_at:observed}},
    calculation:{...calculation,phase:'complete',outcome:'published',finished_at:observed,jobs:calculation.jobs.map(row => ({...row,status:'completed',finished_at:observed}))}}};
  await get('cp-refresh').click();
  assert.equal(get('cp-stage-bar').value, 100);
  assert.equal(get('cp-stage-bar').hidden, false);
  assert.equal(get('cp-queue-bar').value, 100);
  assert.match(get('cp-phase').textContent, /Published/);
  assert.equal(get('calculation-progress').dataset.confirmed, 'true');

  let release;
  pending = new Promise(resolve => {release = resolve});
  const before = requests;
  const activeRequest = tick();
  await tick();
  assert.equal(requests, before + 1, 'Polling must never overlap');
  assert.equal(get('cp-refresh').disabled, true);
  release();
  await activeRequest;
  assert.equal(get('cp-refresh').disabled, false);
})().catch(error => {console.error(error); process.exitCode = 1});
