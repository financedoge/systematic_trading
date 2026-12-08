"""Read-only calculation progress shared by Strategies and System."""

CALCULATION_PROGRESS_HTML = r'''
<style>
  #calculation-progress { margin-bottom: 18px; }
  #calculation-progress .cp-head { padding: 14px 16px; border-bottom: 1px solid var(--line-soft); display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
  #calculation-progress h2 { margin: 0; font-size: 16px; }
  #calculation-progress h3 { margin: 0; font-size: 14px; }
  #calculation-progress .cp-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  #calculation-progress button { padding: 6px 10px; border: 1px solid var(--line); background: white; color: var(--text); cursor: pointer; }
  #calculation-progress .cp-body { padding: 14px 16px; }
  #calculation-progress .cp-copy { margin: 7px 0; color: var(--muted); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
  #calculation-progress .cp-badge { display: inline-block; border-radius: 5px; background: #eef2f7; color: #526079; padding: 3px 8px; font-size: 12px; white-space: nowrap; }
  #calculation-progress [data-tone="active"] { background: #eaf1ff; color: var(--focus); }
  #calculation-progress [data-tone="good"] { background: #e6f4ef; color: var(--good); }
  #calculation-progress [data-tone="warning"] { background: #fff3df; color: #835108; }
  #calculation-progress [data-tone="error"] { background: #fff0ed; color: #a83232; }
  #calculation-progress[data-confirmed="false"] .cp-stage-list li,
  #calculation-progress[data-confirmed="false"] #cp-jobs .cp-badge,
  #calculation-progress[data-confirmed="false"] #cp-lanes .cp-badge { background: #eef2f7; color: #526079; }
  #calculation-progress .cp-warning { border-left: 3px solid #c58d37; padding: 7px 10px; background: #fff8eb; color: #835108; white-space: pre-line; }
  #calculation-progress progress { width: 100%; height: 10px; accent-color: var(--focus); }
  #calculation-progress .cp-stage-list { display: flex; flex-wrap: wrap; list-style: none; padding: 0; margin: 12px 0 16px; gap: 6px; }
  #calculation-progress .cp-stage-list li { border: 1px solid var(--line); border-radius: 6px; padding: 6px 8px; font-size: 12px; line-height: 1.5; }
  #calculation-progress .cp-stage-list .cp-copy { margin: 2px 0 0; }
  #calculation-progress .cp-scroll { overflow: auto; max-height: 420px; border: 1px solid var(--line); border-radius: 7px; }
  #calculation-progress table { border-collapse: collapse; width: 100%; min-width: 560px; font-size: 12px; table-layout: auto; }
  #calculation-progress th, #calculation-progress td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--line-soft); white-space: normal; vertical-align: top; }
  #calculation-progress th { background: #f8fafc; color: var(--muted); position: sticky; top: 0; }
  #calculation-progress td:first-child { width: 34%; }
  #calculation-progress .cp-lanes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-top: 12px; }
  #calculation-progress .cp-lane { border: 1px solid var(--line); border-radius: 7px; padding: 12px; min-width: 0; }
  #calculation-progress details { border-top: 1px solid var(--line-soft); margin-top: 16px; padding-top: 12px; }
  #calculation-progress summary { cursor: pointer; font-size: 13px; color: var(--focus); }
  #calculation-progress [hidden] { display: none !important; }
  @media(max-width:700px) { #calculation-progress .cp-lanes { grid-template-columns: 1fr; } }
</style>
<section id="calculation-progress" class="panel" aria-labelledby="cp-heading">
  <div class="cp-head">
    <h2 id="cp-heading">Strategy calculation progress</h2>
    <div class="cp-actions"><span id="cp-status" class="cp-badge" role="status">Loading</span><button type="button" id="cp-refresh">Refresh status</button></div>
  </div>
  <div class="cp-body">
    <p id="cp-current" class="cp-copy">Reading application calculation status…</p>
    <p id="cp-request" class="cp-copy" hidden></p>
    <p id="cp-issue" class="cp-copy cp-warning" role="status" hidden></p>
    <div id="cp-research" hidden>
      <progress id="cp-stage-bar" max="100" aria-label="Strategy refresh steps completed"></progress>
      <p id="cp-stage-count" class="cp-copy"></p>
      <ol id="cp-stages" class="cp-stage-list" aria-label="Strategy refresh steps"></ol>
    </div>
    <div id="cp-calculation" hidden>
      <h3 id="cp-phase">Calculation queue</h3>
      <p id="cp-calculation-message" class="cp-copy cp-warning" hidden></p>
      <p id="cp-queue-count" class="cp-copy"></p>
      <progress id="cp-queue-bar" max="100" aria-label="Calculation groups completed"></progress>
      <p id="cp-queue-note" class="cp-copy">Counts show completed work, not time remaining. Groups can contain several strategies; verified publication follows calculation.</p>
      <div class="cp-scroll" tabindex="0" role="region" aria-label="Calculation queue" aria-describedby="cp-queue-note">
        <table><thead><tr><th scope="col">Calculation / strategies</th><th scope="col">State</th><th scope="col">Elapsed</th><th scope="col">Details</th></tr></thead><tbody id="cp-jobs"></tbody></table>
      </div>
    </div>
    <p id="cp-freshness" class="cp-copy"></p>
    <p id="cp-updated" class="cp-copy"></p>
    <details>
      <summary>Account and archive service progress</summary>
      <div id="cp-lanes" class="cp-lanes"></div>
    </details>
  </div>
</section>
<script id="calculation-progress-script">
(() => {
  const get = id => document.getElementById(id);
  const text = (id, value) => { get(id).textContent = value ?? ''; };
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const stamp = value => {
    const date = new Date(value);
    return value && Number.isFinite(date.getTime()) ? date.toLocaleString() : 'Not recorded';
  };
  const duration = value => {
    if (value == null || !Number.isFinite(Number(value))) return '—';
    const seconds = Math.max(0, Math.floor(Number(value)));
    if (seconds < 60) return `${seconds}s`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
    return `${Math.floor(seconds / 3600)}h ${Math.floor(seconds % 3600 / 60)}m`;
  };
  const title = value => String(value || 'unknown').replaceAll('_', ' ').replaceAll('-', ' ').replace(/^./, c => c.toUpperCase());
  const tone = state => ['running','preparing','publishing'].includes(state) ? 'active' : ['completed','published'].includes(state) ? 'good' : ['failed'].includes(state) ? 'error' : ['waiting','stopped','stale','cancelled','interrupted'].includes(state) ? 'warning' : 'muted';
  const badge = (label, state) => `<span class="cp-badge" data-tone="${tone(state)}">${esc(label)}</span>`;
  const list = value => Array.isArray(value) ? value : [];
  const count = value => Array.isArray(value) ? value.length : Number.isFinite(Number(value)) ? Number(value) : 0;
  function elapsed(row, observedAt) {
    if (row.elapsed_seconds != null) return duration(row.elapsed_seconds);
    const started = Date.parse(row.started_at);
    const end = Date.parse(row.finished_at || observedAt);
    return Number.isFinite(started) && Number.isFinite(end) ? duration((end - started) / 1000) : '—';
  }
  function steps(rows, observedAt) {
    return list(rows).map(row => `<li data-tone="${tone(row.state)}"${row.state === 'running' ? ' aria-current="step"' : ''}><strong>${esc(row.name || row.id)}</strong> · ${esc(title(row.state))}${row.started_at ? ' · ' + esc(elapsed(row, observedAt)) : ''}${row.message ? `<p class="cp-copy">${esc(row.message)}</p>` : ''}</li>`).join('');
  }
  function setBar(id, completed, total) {
    const element = get(id);
    element.hidden = !(total > 0);
    if (total > 0) element.value = Math.max(0, Math.min(100, completed / total * 100));
    else element.removeAttribute('value');
  }
  function render(state) {
    get('calculation-progress').dataset.confirmed = 'true';
    const progress = state.progress || {}, lanes = progress.lanes || {}, research = lanes.research;
    const observed = progress.observed_at;
    const disabled = state.enabled === false;
    const phase = research?.state || (disabled ? 'stopped' : 'unknown');
    text('cp-status', research ? title(phase) : disabled ? 'Unavailable' : 'Progress unavailable');
    get('cp-status').dataset.tone = tone(phase);
    const active = list(research?.steps).filter(row => row.state === 'running').map(row => row.name || row.id);
    const summary = progress.summary || (research ? `${active.length ? 'Now: ' + active.join(', ') : 'Strategy refresh: ' + title(phase)}.` : 'No calculation progress has been reported by the application worker.');
    text('cp-current', summary + (research ? ` Started ${stamp(research.started_at)} · elapsed ${elapsed(research, observed)} · last step update ${duration(research.update_age_seconds)} ago.` : ''));
    get('cp-request').hidden = !progress.refresh_pending;
    text('cp-request', progress.refresh_pending ? `Another refresh is queued${progress.refresh_requested_at ? ' since ' + stamp(progress.refresh_requested_at) : ''}; the application will process it after the current pass.` : '');
    const issues = [...Object.entries(state.errors || {}).map(([key, value]) => `${title(key)}: ${value}`), ...Object.entries(state.deferred || {}).map(([key, value]) => `${title(key)}: ${value}`)];
    if (state.research_running === false && research) issues.unshift('Strategy worker is stopped. Listed work is the last reported state.');
    else if (state.research_stale && !state.research_initializing) issues.unshift('Strategy refresh is overdue. Listed progress is the last reported work; completion is not confirmed.');
    text('cp-issue', issues.join('\n'));
    get('cp-issue').hidden = !issues.length;
    get('cp-research').hidden = !research;
    if (research) {
      setBar('cp-stage-bar', count(research.completed), count(research.total));
      text('cp-stage-count', `${count(research.completed)} of ${count(research.total)} refresh steps complete · ${count(research.active)} running · ${count(research.queued)} queued · ${count(research.waiting)} waiting · ${count(research.failed)} failed. Steps have different durations.`);
      get('cp-stages').innerHTML = steps(research.steps, observed);
    }
    const calculation = progress.calculation;
    get('cp-calculation').hidden = !calculation;
    if (calculation) {
      const jobs = list(calculation.jobs), completed = jobs.filter(row => row.status === 'completed').length;
      const running = jobs.filter(row => row.status === 'running').length, queued = jobs.filter(row => row.status === 'queued').length;
      const failed = jobs.filter(row => row.status === 'failed').length, waiting = jobs.filter(row => row.status === 'waiting').length;
      const historical = calculation.current === false || calculation.stale || state.research_running === false;
      const prefix = historical ? 'Last reported calculation' : 'Calculation queue';
      text('cp-phase', `${prefix} · ${title(calculation.state === 'interrupted' ? 'interrupted' : calculation.phase)}${calculation.outcome ? ' · ' + title(calculation.outcome) : ''}`);
      const calculationMessage = [calculation.message, calculation.error].filter(Boolean).join(' · ');
      text('cp-calculation-message', calculationMessage);
      get('cp-calculation-message').hidden = !calculationMessage;
      text('cp-queue-count', `${completed} of ${jobs.length} groups complete · ${running} ${historical ? 'previously running' : 'running'} · ${queued} queued · ${waiting} waiting · ${failed} failed. Elapsed ${elapsed(calculation, observed)}. Updated ${stamp(calculation.updated_at)}.`);
      setBar('cp-queue-bar', completed, jobs.length);
      const emptyMessage = ['unchanged','reused','disabled'].includes(calculation.outcome) ? 'No replay groups were needed for this pass.' : ['failed','waiting','interrupted'].includes(calculation.state) ? 'No replay groups were reported before this calculation stopped or began waiting.' : 'No replay queue details have been reported for this calculation yet.';
      get('cp-jobs').innerHTML = jobs.map(row => `<tr><td><strong>${esc(row.label || row.key)}</strong>${row.dependency_only ? '<div class="cp-copy">Required strategy dependency</div>' : ''}${list(row.strategy_names).length ? `<div class="cp-copy">${esc(row.strategy_names.join(', '))}</div>` : ''}</td><td>${badge(historical && row.status === 'running' ? 'Last seen running' : title(row.status), historical && row.status === 'running' ? 'stale' : row.status)}</td><td>${esc(elapsed(row, calculation.finished_at || observed))}</td><td>${esc(row.message || (row.status === 'queued' ? 'Waiting for earlier work or available capacity.' : ''))}</td></tr>`).join('') || `<tr><td colspan="4">${esc(emptyMessage)}</td></tr>`;
    }
    text('cp-freshness', state.strategy_freshness_message || 'Published-result freshness is reported separately from calculation progress.');
    text('cp-updated', `Status checked ${stamp(observed)} · every 5s. Last strategy refresh ended ${stamp(research?.finished_at || state.research_completed_at)}. Times use your browser’s time zone.`);
    get('cp-lanes').innerHTML = [['operations','Account calculations'],['archives','Data and archives']].map(([key,label]) => {
      const lane = lanes[key];
      return `<section class="cp-lane"><h3>${label} ${badge(lane ? title(lane.state) : 'Not reported', lane?.state)}</h3>${lane ? `<p class="cp-copy">${count(lane.completed)} of ${count(lane.total)} steps complete · ${count(lane.queued)} queued · elapsed ${esc(elapsed(lane, observed))}. Last update ${esc(stamp(lane.updated_at))}.</p><ol class="cp-stage-list">${steps(lane.steps, observed)}</ol>` : '<p class="cp-copy">Waiting for application status.</p>'}</section>`;
    }).join('');
  }
  let loading = false;
  async function refresh() {
    if (loading) return;
    loading = true;
    get('cp-refresh').disabled = true;
    try {
      const response = await fetch('/api/v1/analytics/status', {cache:'no-store', headers:{'Accept':'application/json'}, signal:AbortSignal.timeout(8000)});
      if (!response.ok) throw Error(`HTTP ${response.status}`);
      render(await response.json());
    } catch (_) {
      get('calculation-progress').dataset.confirmed = 'false';
      text('cp-status', 'Status unavailable');
      get('cp-status').dataset.tone = 'warning';
      text('cp-current', 'Could not refresh calculation status. Any steps and queue below are the last received snapshot; current activity is unconfirmed.');
      text('cp-updated', 'Refresh failed · retrying every 5s.');
      get('cp-stage-bar').hidden = true;
      get('cp-queue-bar').hidden = true;
      get('cp-request').hidden = true;
    } finally {
      loading = false;
      get('cp-refresh').disabled = false;
    }
  }
  get('cp-refresh').addEventListener('click', refresh);
  refresh();
  setInterval(refresh, 5000);
})();
</script>
'''
