/* history.js - a page's own version control (01.12), like git: the commits of a system page or a test plan
   (src/history.ts, GET /api/history?page=). A closed "History" card under the page: one commit a row (its message,
   the note typed with it, who and when); a row opens to its diff against the commit before it, lines taken away in
   red and lines added in green. Developers revert a commit (take back what it changed, as a new commit) or restore
   the whole page as it was at that commit.
     WXHistory.mount(el, { page: 'system:<id>' | 'plan:<id>', dev, onChange })   -> { reload() }
   onChange runs after a revert or restore, to load the page again. */
(function () {
  const esc = (s) => WX.esc(s);
  const CSS = `
.wxh > summary { cursor: pointer; list-style: none; display: flex; align-items: baseline; gap: 10px; }
.wxh > summary::-webkit-details-marker { display: none; }
.wxh > summary::after { content: '⌄'; color: var(--muted); margin-left: auto; transition: transform 160ms var(--ease, ease); }
.wxh[open] > summary::after { transform: rotate(180deg); }
.wxh-list { margin-top: 12px; }
.wxh-c { border-top: 1px solid var(--line); }
.wxh-c > button { all: unset; box-sizing: border-box; width: 100%; cursor: pointer; display: grid; grid-template-columns: 1fr auto; gap: 2px 14px;
  padding: 10px 4px; border-radius: 8px; }
.wxh-c > button:hover { background: var(--fill-2); }
.wxh-c > button:focus-visible { outline: 2px solid var(--accent); }
.wxh-m { font-weight: 650; font-size: 14px; }
.wxh-n { grid-column: 1; color: var(--text); font-size: 13px; font-style: italic; }
.wxh-w { grid-column: 1; color: var(--muted); font-size: 12px; }
.wxh-id { grid-row: 1; grid-column: 2; color: var(--muted); font: 12px ui-monospace, Consolas, monospace; }
.wxh-d { padding: 4px 4px 14px; }
.wxh-diff { font: 12px/1.55 ui-monospace, Consolas, monospace; border-radius: 10px; box-shadow: inset 0 0 0 1px var(--line); overflow: auto; max-height: 420px; }
.wxh-diff div { padding: 1px 10px; white-space: pre-wrap; word-break: break-word; }
.wxh-diff .a { background: color-mix(in srgb, var(--ok) 16%, transparent); }
.wxh-diff .r { background: color-mix(in srgb, var(--bad) 16%, transparent); }
.wxh-diff .k { color: var(--muted); }
.wxh-diff .gap { color: var(--muted); font-style: italic; }
.wxh-act { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; align-items: center; }`;

  // ---- a page as lines, so two versions compare line by line
  const val = (v) => v === null || v === undefined || v === '' ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v);
  const textLines = (label, s) => String(s || '').split(/\r?\n/).map((l) => `${label} │ ${l}`);
  const fields = (o) => Object.entries(o || {}).filter(([, v]) => v !== '' && v !== null && v !== undefined).map(([k, v]) => `${k}: ${val(v)}`).join(' · ');
  function linesOf(page, s) {
    if (!s) return [];
    if (page.startsWith('system:')) return [
      `Kind: ${val(s.kind)}`, `Vehicle: ${val(s.vehicle)}`,
      `Compressor: ${s.compressor ? `${s.compressor} × ${s.count}` : '—'}`,
      ...textLines('Customer requirements', s.reqs), ...textLines('Budget', s.budget),
      ...(s.updates || []).slice().reverse().map((u) => `Update ${String(u.at || '').slice(0, 16).replace('T', ' ')} ${u.by || ''} │ ${String(u.text || '').replace(/\s*\n\s*/g, ' ⏎ ')}`)];
    const d = s.data || {}, out = [`Title: ${val(s.title)}`, `System: ${val(s.system)}`, `Project: ${val(s.project)}`];
    for (const [k, v] of Object.entries(d.settings || {})) out.push(`Settings › ${k}: ${val(v)}`);
    (d.days || []).forEach((day, i) => {
      const n = day.name || `Day ${i + 1}`;
      out.push(`${n}${day.date ? ' · ' + day.date : ''}`);
      for (const st of day.steps || []) out.push(`${n} › step │ ${fields(st)}`);
      for (const r of day.runs || []) out.push(`${n} › test │ ${fields(r)}`);
      for (const [k, v] of Object.entries(day)) if (!['name', 'date', 'steps', 'runs'].includes(k)) out.push(`${n} › ${k}: ${val(v)}`);
    });
    return out;
  }
  // Longest common subsequence: ' ' same, '-' taken away, '+' added
  function diff(a, b) {
    const n = a.length, m = b.length, L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    const out = [];
    let i = 0, j = 0;
    while (i < n && j < m) {
      if (a[i] === b[j]) { out.push([' ', a[i]]); i++; j++; }
      else if (L[i + 1][j] >= L[i][j + 1]) out.push(['-', a[i++]]);
      else out.push(['+', b[j++]]);
    }
    while (i < n) out.push(['-', a[i++]]);
    while (j < m) out.push(['+', b[j++]]);
    return out;
  }
  function diffHtml(page, before, after) {
    const d = diff(linesOf(page, before), linesOf(page, after));
    if (!d.some((x) => x[0] !== ' ')) return '<div class="gap">No visible change.</div>';
    const keep = d.map((x, i) => x[0] !== ' ' || d.slice(Math.max(0, i - 2), i + 3).some((y) => y[0] !== ' '));
    let html = '', skipped = 0;
    d.forEach((x, i) => {
      if (!keep[i]) { skipped++; return; }
      if (skipped) { html += `<div class="gap">… ${skipped} unchanged line${skipped > 1 ? 's' : ''}</div>`; skipped = 0; }
      html += `<div class="${x[0] === '+' ? 'a' : x[0] === '-' ? 'r' : 'k'}">${x[0]} ${esc(x[1])}</div>`;
    });
    if (skipped) html += `<div class="gap">… ${skipped} unchanged line${skipped > 1 ? 's' : ''}</div>`;
    return html;
  }

  function mount(el, opt) {
    if (!document.getElementById('wxh-css')) { const s = document.createElement('style'); s.id = 'wxh-css'; s.textContent = CSS; document.head.appendChild(s); }
    el.innerHTML = `<details class="card wxh"><summary><h2 style="display:inline;margin:0">History</h2><span class="muted" data-k="n"></span></summary>
      <div class="wxh-list" data-k="list"><p class="muted">Loading…</p></div></details>`;
    const q = (k) => el.querySelector(`[data-k="${k}"]`), det = el.querySelector('details');
    let C = [], loaded = false;

    async function reload() {
      try { C = (await WX.api('/api/history?page=' + encodeURIComponent(opt.page))).commits; }
      catch (x) { q('list').innerHTML = `<p class="muted">Could not load the history: ${esc(x.message || x)}</p>`; return; }
      q('n').textContent = C.length ? `${C.length} commit${C.length > 1 ? 's' : ''} · last ${C[0].by ? C[0].by + ', ' : ''}${WX.when(C[0].at)}` : 'no commits yet';
      if (!det.open) return;
      loaded = true;
      q('list').innerHTML = C.length ? C.map((c) => `<div class="wxh-c" data-c="${c.id}"><button type="button" aria-expanded="false">
          <span class="wxh-m">${esc(c.msg)}</span><span class="wxh-id">#${c.id}</span>
          ${c.note ? `<span class="wxh-n">${esc(c.note)}</span>` : ''}<span class="wxh-w">${esc(c.by || '—')} · ${WX.when(c.at)}</span></button></div>`).join('')
        : '<p class="muted">No commits yet: the first save starts the history.</p>';
    }
    async function open(row) {
      const b = row.querySelector('button'), was = row.querySelector('.wxh-d');
      if (was) { was.remove(); b.setAttribute('aria-expanded', 'false'); return; }
      b.setAttribute('aria-expanded', 'true');
      const d = document.createElement('div'); d.className = 'wxh-d'; d.innerHTML = '<p class="muted">Loading…</p>'; row.appendChild(d);
      let r;
      try { r = await WX.api('/api/history/' + row.dataset.c); } catch (x) { d.innerHTML = `<p class="muted">${esc(x.message || x)}</p>`; return; }
      const first = !r.parent, newest = +row.dataset.c === C[0]?.id;
      d.innerHTML = `<div class="wxh-diff">${diffHtml(opt.page, r.parent, r.snap)}</div>` + (opt.dev ? `<div class="wxh-act">
          ${first ? '' : '<button class="btn" data-a="undo" title="Take back only what this commit changed, as a new commit">Revert this commit</button>'}
          ${newest ? '' : '<button class="btn" data-a="restore" title="Put the whole page back as it was right after this commit, as a new commit">Restore this version</button>'}
          ${first && newest ? '' : '<input data-a="note" placeholder="Note (optional)" style="flex:1;min-width:160px">'}</div>` : '');
      d.querySelectorAll('button[data-a]').forEach((x) => x.onclick = async () => {
        const how = x.dataset.a === 'undo' ? `Revert #${row.dataset.c}?` : `Put the page back as it was at #${row.dataset.c}?`;
        if (!confirm(how + ' It goes in as a new commit, so it can be taken back too.')) return;
        x.disabled = true;
        try {
          const res = await fetch(`/api/history/${row.dataset.c}/revert`, { method: 'POST', headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ mode: x.dataset.a, note: d.querySelector('[data-a="note"]')?.value || '' }) });
          const j = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(j.message || j.error || res.statusText);
          WX.toast('Done: commit #' + j.commit); await reload(); if (opt.onChange) opt.onChange();
        } catch (e) { WX.toast('Not done: ' + (e.message || e)); x.disabled = false; }
      });
    }
    det.addEventListener('toggle', () => { if (det.open && !loaded) reload(); });
    q('list').addEventListener('click', (e) => { const b = e.target.closest('.wxh-c > button'); if (b) open(b.parentElement); });
    reload();
    return { reload };
  }
  window.WXHistory = { mount };
})();
