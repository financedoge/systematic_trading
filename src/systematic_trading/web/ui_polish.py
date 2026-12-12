"""Shared non-destructive UI polish: scrollable tables, sticky headers, pagination & quick-jump."""
from __future__ import annotations

import json

UI_POLISH_CSS = r"""
body>header{box-sizing:border-box!important;min-height:68px!important;height:auto!important;padding:16px 26px!important;flex-direction:row!important}
body>header h1{font-size:17px!important;letter-spacing:.01em!important;margin:0!important;color:#fff!important}
body>header .actions{display:flex;flex-wrap:wrap;gap:8px!important}
body>header .button{font-size:13px!important;min-height:34px!important;padding:7px 11px!important}
#execution-slippage-table,#execution-missed-table,#orders-table,#targets-table,#broker-records,
#broker-portfolio,#reconciliation-table,#auto-portfolio-drift,#performance-periods,#live-pnl-table,
#pnl-table,#holdings-table,.sc-scroll,.decay-table-scroll,#order-audit-history,#research-recorder-status,
#economic-coverage,.st-table-scroll{
  max-height:440px;overflow-y:auto;overflow-x:auto;scrollbar-width:thin;
}
#service-cards{max-height:620px;overflow-y:auto;padding-right:4px;scrollbar-width:thin}
:is(.table-wrap,.table-scroll,.order-scroll,.sc-scroll,.cp-scroll,.decay-table-scroll,.st-table-scroll,
#execution-slippage-table,#execution-missed-table,#orders-table,#targets-table,#broker-records,
#broker-portfolio,#reconciliation-table,#auto-portfolio-drift,#performance-periods,#live-pnl-table,
#pnl-table,#holdings-table) thead th{
  position:sticky;top:0;z-index:3;background:#f7f9fc;box-shadow:inset 0 -1px 0 var(--line,#dfe6ee);
}
#usdModelDetails,#economicModelDetails,#rollingProvenance,#backup-roots,#economic-evidence,
#positioning-evidence,#energy-evidence,#issuer-evidence,#governed-audit,#governed-actions,#warnings{
  max-height:320px;overflow:auto;box-sizing:border-box;scrollbar-width:thin;
}
#economic-evidence,#positioning-evidence,#energy-evidence,#issuer-evidence{
  padding:12px 18px;margin:8px 18px 16px;background:#f8fafd;border:1px solid var(--line,#dfe6ee);border-radius:8px;
}
.signal-decay{margin-bottom:18px!important}
#live-pnl-panel h3,#issuer-panel h3{padding:12px 20px 4px;margin:0}
#auto-portfolio-alignment,#auto-portfolio-valuation{padding:4px 20px}
#governed-panel details>label,#governed-catalog-count,#governed-actions-load{margin-left:16px}
#automation-events table,#health-table{table-layout:auto}
th.num,td.num,th.sc-num,td.sc-num{text-align:right}
.st-quick-jump{
  position:sticky;top:0;z-index:15;display:flex;flex-wrap:wrap;align-items:center;gap:6px;
  padding:8px 12px;margin:0 0 16px;background:rgba(255,255,255,.95);backdrop-filter:blur(6px);
  border:1px solid var(--line,#dfe6ee);border-radius:10px;box-shadow:0 2px 6px rgba(19,36,59,.06);
}
.st-quick-jump-label{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:var(--muted,#65748a);margin-right:4px}
.st-jump-pill{
  border:1px solid var(--line,#dfe6ee);background:#f7f9fc;color:var(--text,#1b2b42);
  border-radius:999px;padding:4px 10px;font-size:12px;font-weight:600;min-height:28px;cursor:pointer;
}
.st-jump-pill:hover{background:#e9eff8;border-color:#b6c5dc}
.st-jump-compact{margin-left:auto;background:#edf2fb;border-color:#c6d5ee;color:#23488e}
.st-jump-compact[aria-pressed="true"]{background:#23488e;border-color:#23488e;color:#fff}
.st-panel-collapsed>:not(.panel-head):not(h2):not(.st-panel-head-bar){display:none!important}
.st-panel-toggle{
  margin-left:auto;border:1px solid var(--line,#dfe6ee);background:#fff;color:var(--muted,#65748a);
  border-radius:6px;padding:2px 8px;font-size:11px;font-weight:600;min-height:24px;cursor:pointer;
}
.st-panel-toggle:hover{background:#f3f6fb;color:var(--text,#1b2b42)}
.st-pager-bar{
  display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;
  padding:7px 12px;background:#f8fafd;border-top:1px solid var(--line,#dfe6ee);
  font-size:12px;color:var(--muted,#65748a);
}
.st-pager-bar[hidden]{display:none!important}
.st-pager-left,.st-pager-right{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.st-pager-filter{
  border:1px solid var(--line,#dfe6ee);border-radius:6px;padding:4px 8px;font-size:12px;
  min-height:28px;min-width:170px;background:#fff;color:var(--text,#1b2b42);
}
.st-pager-size{
  border:1px solid var(--line,#dfe6ee);border-radius:6px;padding:3px 6px;font-size:12px;
  min-height:28px;background:#fff;color:var(--text,#1b2b42);
}
.st-pager-btn{
  border:1px solid var(--line,#dfe6ee);border-radius:6px;padding:3px 9px;font-size:12px;
  font-weight:600;min-height:28px;background:#fff;color:var(--text,#1b2b42);cursor:pointer;
}
.st-pager-btn:hover:not(:disabled){background:#edf2fb;border-color:#b6c5dc}
.st-pager-btn:disabled{opacity:.45;cursor:default}
@media(max-width:650px){body>header{padding:14px!important;align-items:flex-start!important;flex-direction:column!important;gap:10px!important}}
"""

UI_POLISH_JS = r"""
(() => {
  if (typeof window === 'undefined' || typeof document === 'undefined' || typeof MutationObserver === 'undefined') return;
  const PAGE = __PAGE_NAME__;
  const DEFAULT_SIZE = (PAGE === 'trading' || PAGE === 'system') ? 25 : 50;
  const TABLE_IDS = [
    'execution-slippage-table', 'execution-missed-table', 'pnl-table', 'holdings-table',
    'auto-portfolio-drift', 'broker-portfolio', 'reconciliation-table', 'gateway-order-table',
    'orders-table', 'targets-table', 'broker-records', 'golden-table', 'raw-table',
    'issuer-positions', 'energy-reference-rows', 'positioning-records', 'contributionTable',
    'health-table', 'strategy-list', 'signal-asset-rows', 'decay-rows',
    'holdings', 'comparison', 'country', 'currency'
  ];
  const pagerState = new Map();
  let scheduled = false;

  const getState = (id) => {
    let st = pagerState.get(id);
    if (!st) {
      st = { query: '', page: 1, pageSize: DEFAULT_SIZE, openSummaries: new Set() };
      pagerState.set(id, st);
    }
    return st;
  };

  function ensureScrollWrapper(table) {
    const parent = table.parentElement;
    if (!parent) return table;
    if (parent.matches('.table-wrap,.table-scroll,.order-scroll,.sc-scroll,.cp-scroll,.decay-table-scroll,.st-table-scroll')) {
      return parent;
    }
    if (parent.matches('section,.panel,main,article') || parent.id === 'platform-health-details') {
      const wrap = document.createElement('div');
      wrap.className = 'st-table-scroll';
      parent.insertBefore(wrap, table);
      wrap.appendChild(table);
      return wrap;
    }
    return parent;
  }

  function ensurePagerBar(anchor, id, st, onUpdate) {
    const next = anchor.nextElementSibling;
    if (next && next.classList.contains('st-pager-bar') && next.dataset.pagerFor === id) {
      return next;
    }
    const bar = document.createElement('div');
    bar.className = 'st-pager-bar';
    bar.dataset.pagerFor = id;

    const left = document.createElement('div');
    left.className = 'st-pager-left';
    const input = document.createElement('input');
    input.type = 'search';
    input.className = 'st-pager-filter';
    input.placeholder = 'Filter rows…';
    input.setAttribute('aria-label', 'Filter ' + id);
    input.value = st.query;
    input.addEventListener('input', () => {
      st.query = input.value;
      st.page = 1;
      onUpdate();
    });
    const status = document.createElement('span');
    status.className = 'st-pager-status';
    left.append(input, status);

    const right = document.createElement('div');
    right.className = 'st-pager-right';
    const sizeSelect = document.createElement('select');
    sizeSelect.className = 'st-pager-size';
    sizeSelect.setAttribute('aria-label', 'Rows per page for ' + id);
    for (const optVal of [25, 50, 100, 0]) {
      const opt = document.createElement('option');
      opt.value = String(optVal);
      opt.textContent = optVal === 0 ? 'All' : String(optVal) + ' / page';
      if (optVal === st.pageSize) opt.selected = true;
      sizeSelect.appendChild(opt);
    }
    sizeSelect.addEventListener('change', () => {
      st.pageSize = Number(sizeSelect.value);
      st.page = 1;
      onUpdate();
    });

    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'st-pager-btn st-pager-prev';
    prevBtn.textContent = 'Prev';
    prevBtn.addEventListener('click', () => {
      if (st.page > 1) { st.page -= 1; onUpdate(); }
    });

    const nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'st-pager-btn st-pager-next';
    nextBtn.textContent = 'Next';
    nextBtn.addEventListener('click', () => {
      st.page += 1;
      onUpdate();
    });

    right.append(sizeSelect, prevBtn, nextBtn);
    bar.append(left, right);
    anchor.insertAdjacentElement('afterend', bar);
    return bar;
  }

  function applyPagination(items, anchor, id) {
    const st = getState(id);
    const q = st.query.trim().toLowerCase();
    const existing = anchor.nextElementSibling;
    const hasBar = existing && existing.classList.contains('st-pager-bar') && existing.dataset.pagerFor === id;

    if (items.length <= 12 && !q) {
      for (const el of items) el.hidden = false;
      if (hasBar) existing.hidden = true;
      return;
    }

    const bar = ensurePagerBar(anchor, id, st, () => applyPagination(items, anchor, id));
    const matched = q ? items.filter((el) => (el.textContent || '').toLowerCase().includes(q)) : items;
    const total = matched.length;
    const pageSize = st.pageSize === 0 ? Math.max(1, total) : st.pageSize;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    if (st.page > totalPages) st.page = totalPages;
    const startIdx = (st.page - 1) * pageSize;
    const endIdx = Math.min(total, startIdx + pageSize);
    const visibleSet = new Set(matched.slice(startIdx, endIdx));

    for (const el of items) {
      el.hidden = !visibleSet.has(el);
    }

    bar.hidden = false;
    const status = bar.querySelector('.st-pager-status');
    const prevBtn = bar.querySelector('.st-pager-prev');
    const nextBtn = bar.querySelector('.st-pager-next');
    if (status) {
      status.textContent = total === 0
        ? '0 matching rows (of ' + items.length + ')'
        : (startIdx + 1) + '–' + endIdx + ' of ' + total + (q ? ' filtered' : '') + ' · Page ' + st.page + '/' + totalPages;
    }
    if (prevBtn) prevBtn.disabled = st.page <= 1;
    if (nextBtn) nextBtn.disabled = st.page >= totalPages;
  }

  function enhanceTableTarget(id) {
    const host = document.getElementById(id);
    if (!host) return;
    const table = host.tagName === 'TABLE'
      ? host
      : (host.tagName === 'TBODY' ? host.closest('table') : host.querySelector('table'));
    if (!table || !table.tBodies || !table.tBodies.length) return;
    const tbody = table.tBodies[0];
    const rows = Array.from(tbody.rows);
    if (!rows.length) return;
    if (rows.length === 1 && rows[0].cells.length === 1) {
      const anchor0 = ensureScrollWrapper(table);
      const next0 = anchor0.nextElementSibling;
      if (next0 && next0.classList.contains('st-pager-bar') && next0.dataset.pagerFor === id) next0.hidden = true;
      return;
    }
    const anchor = ensureScrollWrapper(table);
    applyPagination(rows, anchor, id);
  }

  function enhanceAuditHistory() {
    const host = document.getElementById('order-audit-history');
    if (!host) return;
    const st = getState('order-audit-history');
    const details = Array.from(host.children).filter((c) => c.tagName === 'DETAILS');
    for (const det of details) {
      const key = (det.querySelector('summary')?.textContent || '').trim();
      if (key && st.openSummaries.has(key) && !det.open) det.open = true;
      if (!det.dataset.stBound) {
        det.dataset.stBound = '1';
        det.addEventListener('toggle', () => {
          if (!key) return;
          if (det.open) st.openSummaries.add(key);
          else st.openSummaries.delete(key);
        });
      }
    }
    if (details.length > 0) {
      applyPagination(details, host, 'order-audit-history');
    }
  }

  function buildQuickJump() {
    const main = document.querySelector('main');
    if (!main || main.querySelector('.st-quick-jump')) return;
    const panels = Array.from(main.querySelectorAll(':scope > section.panel, :scope > .panel, :scope > div > section.panel'))
      .filter((p) => !p.hidden && p.querySelector('h2'));
    if (panels.length < 4) return;

    const nav = document.createElement('nav');
    nav.className = 'st-quick-jump';
    nav.setAttribute('aria-label', 'Section quick jump');
    const lbl = document.createElement('span');
    lbl.className = 'st-quick-jump-label';
    lbl.textContent = 'Jump to';
    nav.appendChild(lbl);

    panels.forEach((panel, idx) => {
      const h2 = panel.querySelector('h2');
      const title = (h2?.textContent || '').trim().slice(0, 32);
      if (!title) return;
      const pill = document.createElement('button');
      pill.type = 'button';
      pill.className = 'st-jump-pill';
      pill.textContent = title;
      pill.addEventListener('click', () => {
        panel.classList.remove('st-panel-collapsed');
        panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
      nav.appendChild(pill);

      const head = panel.querySelector(':scope > .panel-head');
      if (head && !head.querySelector('.st-panel-toggle')) {
        const tbtn = document.createElement('button');
        tbtn.type = 'button';
        tbtn.className = 'st-panel-toggle';
        tbtn.textContent = 'Collapse';
        tbtn.addEventListener('click', () => {
          const collapsed = panel.classList.toggle('st-panel-collapsed');
          tbtn.textContent = collapsed ? 'Expand' : 'Collapse';
        });
        head.appendChild(tbtn);
      }
      if (idx === 0) panel.dataset.stPrimaryPanel = '1';
    });

    const compactBtn = document.createElement('button');
    compactBtn.type = 'button';
    compactBtn.className = 'st-jump-pill st-jump-compact';
    compactBtn.setAttribute('aria-pressed', 'false');
    compactBtn.textContent = 'Compact view';
    compactBtn.addEventListener('click', () => {
      const nextCompact = compactBtn.getAttribute('aria-pressed') !== 'true';
      compactBtn.setAttribute('aria-pressed', String(nextCompact));
      compactBtn.textContent = nextCompact ? 'Expand all' : 'Compact view';
      panels.forEach((panel, idx) => {
        if (idx < 2) return;
        panel.classList.toggle('st-panel-collapsed', nextCompact);
        const tbtn = panel.querySelector(':scope > .panel-head .st-panel-toggle');
        if (tbtn) tbtn.textContent = nextCompact ? 'Expand' : 'Collapse';
      });
    });
    nav.appendChild(compactBtn);

    const strategyControls = document.getElementById('strategy-controls');
    if (strategyControls && strategyControls.parentElement === main) {
      strategyControls.insertAdjacentElement('afterend', nav);
    } else {
      main.prepend(nav);
    }
  }

  function runAll() {
    scheduled = false;
    for (const id of TABLE_IDS) enhanceTableTarget(id);
    enhanceAuditHistory();
  }

  function scheduleRun() {
    if (scheduled) return;
    scheduled = true;
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(runAll);
    else setTimeout(runAll, 16);
  }

  function init() {
    buildQuickJump();
    runAll();
    const root = document.querySelector('main') || document.body;
    if (!root) return;
    const obs = new MutationObserver((records) => {
      for (const rec of records) {
        const t = rec.target;
        if (t instanceof Element && (t.closest('.st-pager-bar') || t.closest('.st-quick-jump'))) continue;
        scheduleRun();
        break;
      }
    });
    obs.observe(root, { childList: true, subtree: true });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
"""


def with_ui_polish(html: str, page: str) -> str:
    """Attach shared scrollable table styles, non-destructive pagination, and quick-jump bar."""
    if 'id="application-ui-polish-style"' in html:
        return html
    style_tag = f'<style id="application-ui-polish-style">{UI_POLISH_CSS}</style>'
    script_body = UI_POLISH_JS.replace("__PAGE_NAME__", json.dumps(page))
    script_tag = f'<script id="application-ui-polish-script">{script_body}</script>'
    if "</head>" in html:
        html = html.replace("</head>", style_tag + "</head>", 1)
    else:
        html = style_tag + html
    if "</body>" in html:
        html = html.replace("</body>", script_tag + "</body>", 1)
    else:
        html = html + script_tag
    return html
