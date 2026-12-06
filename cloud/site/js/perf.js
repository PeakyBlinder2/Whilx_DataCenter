/* perf.js - the Performance window: "how long did it take?" on the logged runs of a system.

   Ask a deflate or an inflate between two pressures; every logged run of the system that went through them comes
   back with the time that part took in that very run (read off the run's own pressure curve, GET
   /api/systems/<id>/runs). The answer leads: the median time; then a table, one run a row and one detail a column
   (its time in bold with a bar against the slowest). Runs that cover only part of the range get their own table below. A run's log specs (name, purpose, tire size) can be
   edited from its row (PUT /api/logs/<id>/specs).

     WXPerf.mount(el, {me, system})          a system page: that system
     WXPerf.mount(el, {me, systems: [...]})  the Logs tab: a system picker first
     WXPerf.editLog(me, id, onSaved, focus)  the log specs sheet alone (the Logs table's ✎; focus 'campaign')
     WXPerf.campField(el, current, names)    a campaign picker: an existing one, or "New campaign…" for a new name;
                                             .value() is the one picked ('' = unchanged)
     WXPerf.tireField(el, {tire, tire_l}, tires)  a tire picker: the tires listed so far (size · L, GET /api/tires), or
                                             "New tire…" (size + L); .value() -> {tire, tire_l, isNew, changed} or null
     WXPerf.tires()                          the list, [{size, tire_l, logs}]
   A missing tire size or volume shows in red; anyone signed in fills it in (Yuval 29.11). Anyone moves a log to
   another campaign, or a new one (GET /api/campaigns: every campaign a log is in).
*/
(function () {
  const css = `
.wxp-ask { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 4px 0 18px; }
.wxp-seg { display: inline-flex; padding: 3px; border-radius: 12px; background: var(--field); }
.wxp-seg button { font: inherit; font-weight: 700; font-size: 13px; border: 0; background: transparent; color: var(--muted);
  padding: 7px 14px; border-radius: 9px; cursor: pointer; transition: background-color 160ms var(--wxp-ease), color 160ms var(--wxp-ease); }
.wxp-seg button[aria-pressed="true"] { background: var(--panel); color: var(--text); box-shadow: 0 1px 3px rgba(0,0,0,.12); }
.wxp-psi { position: relative; display: inline-flex; align-items: center; }
.wxp-psi[hidden] { display: none; }
.wxp-psi input { width: 6.6em; padding-right: 38px; font-variant-numeric: tabular-nums; font-weight: 600; }
.wxp-psi span { position: absolute; right: 11px; font-size: 11px; font-weight: 700; color: var(--text-3); pointer-events: none; }
.wxp-arrow { color: var(--text-3); font-weight: 700; }
.wxp-ask select { width: auto; max-width: 240px; }
.wxp-out { animation: wxp-in 180ms var(--wxp-ease); }
@keyframes wxp-in { from { opacity: 0; transform: translateY(4px); } }
.wxp-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 14px; margin: 2px 0 16px; }
.wxp-big { font-size: 44px; line-height: 1; font-weight: 800; letter-spacing: -0.03em; font-variant-numeric: tabular-nums; }
.wxp-big small { font-size: 17px; font-weight: 700; letter-spacing: 0; color: var(--muted); margin-left: 3px; }
.wxp-head .muted { font-size: 13px; }
.wxp-sec { display: flex; align-items: baseline; gap: 10px; margin: 22px 0 8px; }
.wxp-sec:first-child { margin-top: 0; }
.wxp-sec h3 { margin: 0; font-size: 14px; letter-spacing: -0.01em; }
.wxp-sec span { font-size: 12px; color: var(--muted); }
.wxp-wrap { overflow-x: auto; border-radius: 14px; background: var(--fill); }
table.wxp-t { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
.wxp-t th { text-align: left; font-size: 11px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: .06em;
  padding: 10px 12px; border-bottom: 1px solid var(--line-2); white-space: nowrap; }
.wxp-t td { padding: 10px 12px; border-bottom: 1px solid var(--line); vertical-align: middle; white-space: nowrap; }
.wxp-t tr:last-child td { border-bottom: 0; }
.wxp-t tbody tr { cursor: pointer; transition: background-color 160ms var(--wxp-ease); }
.wxp-t tbody tr:hover td { background: var(--hover); }
.wxp-t .n { text-align: right; }
.wxp-t td.log { white-space: normal; min-width: 12em; max-width: 22em; font-weight: 600; }
.wxp-time { font-size: 20px; font-weight: 800; letter-spacing: -0.02em; }
.wxp-time small { font-size: 11px; font-weight: 700; color: var(--muted); margin-left: 2px; letter-spacing: 0; }
.wxp-bar { width: 5.5em; height: 4px; border-radius: 4px; background: var(--fill-2); margin-top: 5px; overflow: hidden; }
.wxp-bar i { display: block; height: 100%; border-radius: 4px; background: linear-gradient(90deg, var(--accent-lo), var(--accent-hi)); }
.wxp-sub { display: block; font-size: 11px; color: var(--muted); }
.wxp-edit { font: inherit; border: 0; background: transparent; color: var(--muted); cursor: pointer; padding: 4px 7px;
  border-radius: 8px; transition: transform 120ms var(--wxp-ease), background-color 120ms var(--wxp-ease); }
.wxp-edit:hover { background: var(--fill-2); color: var(--text); }
.wxp-edit:active { transform: scale(0.94); }
.wxp-miss { color: #d13b52; font-weight: 700; }
.wxp-t td.wxp-misscell { background: color-mix(in srgb, #d13b52 9%, transparent); }
.wxp-part .wxp-wrap { background: transparent; border: 1px dashed var(--line-2); }
.wxp-note { font-size: 12px; color: var(--text-3); margin: 14px 0 0; max-width: 80ch; }
.wxp-empty { padding: 18px 0 4px; color: var(--muted); }
dialog.wxp-dlg { border: 0; padding: 22px 24px; border-radius: 20px; width: min(440px, calc(100vw - 32px)); color: var(--text);
  background: var(--panel); box-shadow: 0 24px 60px -18px rgba(0,0,0,.45); }
dialog.wxp-dlg[open] { animation: wxp-pop 200ms var(--wxp-ease); }
dialog.wxp-dlg::backdrop { background: rgba(0,0,0,.28); }
@keyframes wxp-pop { from { opacity: 0; transform: scale(0.96); } }
.wxp-dlg h3 { margin: 0 0 4px; font-size: 17px; letter-spacing: -0.01em; }
.wxp-dlg p { margin: 0 0 14px; font-size: 12px; color: var(--muted); }
.wxp-dlg label { display: flex; flex-direction: column; gap: 5px; font-size: 12px; font-weight: 600; color: var(--muted); margin-bottom: 12px; }
.wxp-dlg .row { justify-content: flex-end; gap: 8px; margin-top: 6px; }
.wxp-camp { display: grid; grid-template-columns: 1fr auto; gap: 6px; align-items: center; }
.wxp-camp select { grid-column: 1 / -1; }
.wxp-camp [hidden] { display: none; }
.wxp-camp .wxp-back { font: inherit; font-size: 12px; font-weight: 700; border: 0; background: transparent; color: var(--muted);
  cursor: pointer; padding: 6px 8px; border-radius: 8px; }
.wxp-camp .wxp-back:hover { background: var(--fill-2); color: var(--text); }
.wxp-camp input { box-shadow: inset 0 0 0 1.5px color-mix(in srgb, var(--accent) 70%, transparent); }
.wxp-tire { display: grid; grid-template-columns: 1fr 6.5em auto; gap: 6px; align-items: center; }
.wxp-tire select { grid-column: 1 / -1; }
.wxp-tire [hidden] { display: none; }
.wxp-tire input { box-shadow: inset 0 0 0 1.5px color-mix(in srgb, var(--accent) 70%, transparent); }
.wxp-tire.wxp-tmiss select { box-shadow: inset 0 0 0 1.5px #d13b52; color: #d13b52; font-weight: 700; }
.wxp-tire .wxp-back { font: inherit; font-size: 12px; font-weight: 700; border: 0; background: transparent; color: var(--muted);
  cursor: pointer; padding: 6px 8px; border-radius: 8px; }
.wxp-tire .wxp-back:hover { background: var(--fill-2); color: var(--text); }
@media (max-width: 640px) { .wxp-big { font-size: 36px; } }
@media (prefers-reduced-motion: reduce) { .wxp-out, dialog.wxp-dlg[open] { animation: none; } }
:root { --wxp-ease: cubic-bezier(0.23, 1, 0.32, 1); }`;
  let styled = false;
  const E = (s) => WX.esc(s);
  const psi = (x) => (x == null || isNaN(x)) ? '' : (Math.round(x * 10) / 10).toString();
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  function time(s) {                         // under a minute in seconds, else m:ss min
    if (s == null) return '';
    if (s < 59.95) return `${(Math.round(s * 10) / 10).toFixed(s < 10 ? 1 : 0)}<small>s</small>`;
    const v = Math.round(s), m = Math.floor(v / 60);
    return `${m}:${String(v % 60).padStart(2, '0')}<small>min</small>`;
  }
  const plain = (s) => time(s).replace(/<[^>]+>/g, ' ').trim();
  const CUSTOM = '__custom_l__';
  const median = (xs) => { const s = xs.slice().sort((a, b) => a - b), n = s.length; return n ? (n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2) : null; };
  // A run's time made comparable: for the whole asked range (span, PSI), at the run's own average rate over the part it
  // was read on, and, when a tire T {L} is asked, on that tire: the rate in PSI*L/min holds, so the time scales with the
  // volume. -> {t [s], rate [PSI/min], part, scaled}, or null (no volume to scale from).
  function comparable(r, span, T) {
    const read = Math.abs(r.to - r.from);
    if (!(read > 0) || !(r.secs > 0)) return null;
    let t = r.secs * span / read, rate = read / r.secs * 60;
    const scaled = !!T && !(Math.abs(T.L - r.tire_l) < 0.05);
    if (T) { if (!(r.tire_l > 0)) return null; t *= T.L / r.tire_l; rate *= r.tire_l / T.L; }
    return { t, rate, part: Math.abs(read - span) > 0.01, scaled };
  }

  function mount(el, opt) {
    if (!styled) { const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st); styled = true; }
    const me = opt.me || {}, canEdit = true;      // anyone signed in edits a log's specs (Yuval 29.11)
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem('wx_perf_ask') || '{}') || {}; } catch (e) { /* none */ }
    let kind = saved.kind === 'inflate' ? 'inflate' : 'deflate', last = null;
    const systems = opt.systems || null;
    el.innerHTML = `<form class="wxp-ask">
        ${systems ? `<select data-k="sys" aria-label="System">${systems.map(s => `<option value="${E(s.id)}">${E(s.id)}</option>`).join('')}</select>` : ''}
        <div class="wxp-seg" role="group" aria-label="Run"><button type="button" data-kind="deflate">Deflate</button><button type="button" data-kind="inflate">Inflate</button></div>
        <label class="wxp-psi"><input data-k="from" type="number" step="0.5" inputmode="decimal" placeholder="From" aria-label="From, PSI" required><span>PSI</span></label>
        <span class="wxp-arrow">→</span>
        <label class="wxp-psi"><input data-k="to" type="number" step="0.5" inputmode="decimal" placeholder="To" aria-label="To, PSI" required><span>PSI</span></label>
        <select data-k="tire" aria-label="Tire" title="The tire the times are for: each run's own, or one tire (time scales with the volume)"><option value="">Tire as logged</option></select>
        <label class="wxp-psi" data-k="cl" hidden><input data-k="custom" type="number" min="1" max="2000" step="0.5" inputmode="decimal" placeholder="Volume" aria-label="Custom tire volume, litres"><span>L</span></label>
        <button class="btn primary" type="submit">Find</button></form><div data-k="out"></div>`;
    const q = (k) => el.querySelector(`[data-k="${k}"]`), out = q('out');
    if (saved.from != null) q('from').value = saved.from;
    if (saved.to != null) q('to').value = saved.to;
    // the tire the times are for: '' = each run's own, a tire of the list, or a custom volume (CUSTOM)
    let tires = [];
    if (saved.tl) q('custom').value = saved.tl;
    function fillTires() {
      const s = q('tire'), want = saved.tire || '';
      s.innerHTML = '<option value="">Tire as logged</option>'
        + tires.map(t => `<option value="${E(t.size)}">${E(t.size)} · ${+t.tire_l} L</option>`).join('')
        + `<option value="${CUSTOM}">Custom volume…</option>`;
      s.value = want === CUSTOM || tires.some(t => t.size === want) ? want : '';
      q('cl').hidden = s.value !== CUSTOM;
    }
    function asked() {                         // -> {L, label} or null (each run's own tire)
      const v = q('tire').value;
      if (v === CUSTOM) { const L = Number(q('custom').value); return L >= 1 && L <= 2000 ? { L, label: `${L} L` } : null; }
      const t = tires.find(x => x.size === v);
      return t ? { L: +t.tire_l, label: `${t.size} · ${+t.tire_l} L` } : null;
    }
    function keep() {
      try { localStorage.setItem('wx_perf_ask', JSON.stringify(saved = { ...saved, kind, from: q('from').value, to: q('to').value,
        sys: systems ? q('sys').value : saved.sys, tire: q('tire').value, tl: q('custom').value })); } catch (e) { /* not kept */ }
    }
    q('tire').onchange = () => { q('cl').hidden = q('tire').value !== CUSTOM; if (q('tire').value === CUSTOM) q('custom').focus(); keep(); if (last) draw(); };
    q('custom').oninput = () => { keep(); if (last) draw(); };
    if (!opt.editOnly) tireNames().then(t => { tires = t.filter(x => x.size && x.tire_l > 0); fillTires(); if (last) draw(); });
    if (systems && saved.sys && systems.some(s => s.id === saved.sys)) q('sys').value = saved.sys;
    const seg = () => el.querySelectorAll('.wxp-seg button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.kind === kind)));
    seg();
    el.querySelectorAll('.wxp-seg button').forEach(b => b.onclick = () => {
      if (kind === b.dataset.kind) return;
      kind = b.dataset.kind; seg();
      const f = q('from').value, t = q('to').value;           // the other direction: the levels swap with it
      if (f !== '' && t !== '' && (kind === 'inflate' ? +t < +f : +t > +f)) { q('from').value = t; q('to').value = f; }
      if (f !== '' && t !== '') find();
    });
    el.querySelector('form').onsubmit = (e) => { e.preventDefault(); find(); };
    if (systems) q('sys').onchange = () => q('from').value !== '' && q('to').value !== '' && find();

    // One run a row, one detail a column: its time (bold, a bar against the slowest), when, which log, unit, tire,
    // the unit's temperature, what it really performed and in how long, the part it was read on, its rate.
    // rows carry .c (comparable(): the time for the asked range on the asked tire); top: the slowest of both tables
    function table(rows, a, b, T, top) {
      const measured = (r) => { const w = [];
        if (!r.c || r.c.part) w.push(`over ${psi(r.from)} → ${psi(r.to)}`);
        if (r.c && r.c.scaled) w.push(`on ${Math.round(r.tire_l)} L`);
        return w.length ? `<span class="wxp-sub">measured ${plain(r.secs)} ${w.join(' ')}</span>` : ''; };
      return `<div class="wxp-wrap"><table class="wxp-t"><thead><tr>
          <th>Time ${psi(a)} → ${psi(b)}${T ? ` · ${E(T.label)}` : ''}</th>
          <th>Date</th><th>Start</th><th>Log</th><th>Unit</th><th>Tire</th><th class="n">Volume</th><th class="n">Unit °C</th>
          <th>Performed</th><th class="n">Run time</th><th class="n" title="Average rate over the part read${T ? ', on the asked tire' : ''}">PSI/min here</th>${canEdit ? '<th></th>' : ''}</tr></thead><tbody>
        ${rows.map(r => `<tr data-log="${E(r.log_id)}" title="Open the log">
          ${r.c ? `<td><span class="wxp-time">${time(r.c.t)}</span>${top ? `<div class="wxp-bar"><i style="width:${Math.max(4, Math.round(r.c.t / top * 100))}%"></i></div>` : ''}${measured(r)}</td>`
            : `<td class="wxp-misscell"><span class="wxp-miss">volume missing</span>${measured(r)}</td>`}
          <td>${E(r.date)}</td><td>${E((r.at || '').slice(0, 5))}</td>
          <td class="log">${E(r.log)}</td>
          <td>${E(r.unit_name || r.unit)}${r.unit_name && r.unit_name !== r.unit ? `<span class="wxp-sub">${E(r.unit)}</span>` : ''}</td>
          ${r.tire ? `<td>${E(r.tire)}</td>` : `<td class="wxp-misscell"><span class="wxp-miss">missing</span></td>`}
          ${r.tire_l ? `<td class="n">${Math.round(r.tire_l)} L</td>` : `<td class="n wxp-misscell"><span class="wxp-miss">missing</span></td>`}
          <td class="n">${WX.num(r.temp, 1)}</td>
          <td>${psi(r.p0)} → ${psi(r.p1)} PSI</td><td class="n">${plain(r.flow)}</td>
          <td class="n"><b>${WX.num(r.c ? r.c.rate : r.psi_min, 1)}</b></td>
          ${canEdit ? `<td class="n"><button class="wxp-edit" type="button" data-edit="${E(r.log_id)}" title="Edit the log's name, purpose and tire" aria-label="Edit log specs">✎</button></td>` : ''}
        </tr>`).join('')}</tbody></table></div>`;
    }

    async function find() {
      const sys = systems ? q('sys').value : opt.system, from = q('from').value, to = q('to').value;
      if (!sys || from === '' || to === '') return;
      keep();
      let r;
      try { r = await WX.api(`/api/systems/${encodeURIComponent(sys)}/runs?kind=${kind}&from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`); }
      catch (x) { out.innerHTML = `<div class="wxp-empty">${E(x.message || x)}</div>`; return; }
      last = r;
      draw();
    }

    function draw() {
      const r = last, T = asked(), span = Math.abs(r.to - r.from), on = T ? ` on ${E(T.label)}` : '';
      const withC = (x) => ({ ...x, c: comparable(x, span, T) });
      const full = r.full.map(withC), part = r.partial.map(withC);
      const ft = full.filter(x => x.c).map(x => x.c.t), pt = part.filter(x => x.c).map(x => x.c.t), all = [...ft, ...pt];
      const top = Math.max(0, ...all), lo = Math.min(...all), hi = Math.max(...all);
      const spread = (xs) => xs.length > 1 ? ` · fastest ${plain(Math.min(...xs))}, slowest ${plain(Math.max(...xs))}` : '';
      let h;
      if (ft.length) {
        const logs = new Set(full.filter(x => x.c).map(x => x.log_id)).size;
        h = `<div class="wxp-head"><span class="wxp-big">${time(median(ft))}</span>
             <span class="muted">${ft.length > 1 ? 'median' : 'took'} for ${psi(r.from)} → ${psi(r.to)} PSI${on} · ${plural(ft.length, 'run')} in ${plural(logs, 'log')}${spread(ft)}</span>
             ${pt.length ? `<span class="muted">· all ${all.length} runs, ${pt.length} extrapolated: median ${plain(median(all))}, ${plain(lo)} to ${plain(hi)}</span>` : ''}</div>`;
      } else if (pt.length) {
        h = `<div class="wxp-head"><span class="wxp-big">${time(median(pt))}</span>
             <span class="muted">extrapolated ${pt.length > 1 ? 'median ' : ''}for ${psi(r.from)} → ${psi(r.to)} PSI${on} · ${plural(pt.length, 'run')} that covered part of it${spread(pt)}</span></div>`;
      } else h = `<div class="wxp-empty">${full.length || part.length ? `No run here has a tire volume to scale to ${E(T ? T.label : '')}: fill it in with ✎.`
        : `No logged ${r.kind} of ${E(r.system)} went from ${psi(r.from)} to ${psi(r.to)} PSI.`}</div>`;
      if (full.length)
        h += `<div class="wxp-sec"><h3>Went all the way</h3><span>${plural(full.length, 'run')}</span></div>${table(full, r.from, r.to, T, top)}`;
      if (part.length)
        h += `<div class="wxp-part"><div class="wxp-sec"><h3>Covers part of it</h3><span>${plural(part.length, 'run')} · extrapolated to ${psi(r.from)} → ${psi(r.to)} at each run's own rate over the part it covers</span></div>
          ${table(part, r.from, r.to, T, top)}</div>`;
      h += `<p class="wxp-note">Read off each run's own pressure curve. A run counts as going all the way when it stopped within ${r.slack_psi} PSI of a level; a partial run covers at least ${r.partial_min.psi} PSI or ${Math.round(r.partial_min.frac * 100)} % of the range (first guesses), and its time is extrapolated at its average rate over that part. A tire other than the logged one scales the time by its volume (the rate in PSI·L/min holds). Only units whose system is set are here.</p>`;
      out.innerHTML = `<div class="wxp-out">${h}</div>`;
      out.querySelectorAll('tr[data-log]').forEach(d => d.onclick = (e) => {
        const ed = e.target.closest('[data-edit]');
        if (ed) { e.stopPropagation(); edit(ed.dataset.edit); return; }
        location.href = '/log.html?id=' + encodeURIComponent(d.dataset.log);
      });
    }

    async function edit(id, focus) {         // the log's specs: name, purpose, tire, system, campaign (PUT /api/logs/<id>/specs)
      let row, sys, camps, tl;
      try {
        [row, sys, camps, tl] = await Promise.all([WX.api('/api/logs/' + encodeURIComponent(id)).then(j => j.row),
          systems || WX.api('/api/systems').then(j => j.systems), campaignNames(), tireNames()]);
      } catch (x) { WX.toast(x.message || x); return; }
      const U = row.units || [], vol = row.tire_l || (U.find(u => u.tire_l) || {}).tire_l || '';
      const cur = (U.find(u => u.perf_system) || {}).perf_system || '';
      const d = document.createElement('dialog');
      d.className = 'wxp-dlg';
      d.innerHTML = `<form method="dialog"><h3>Log specs</h3><p>${E(row.date)} ${E((row.start || '').slice(0, 5))} · ${E(row.title || row.file || id)}</p>
        <label>Name<input data-f="name" maxlength="120" value="${E(row.name || '')}" placeholder="${E(row.title || '')}"></label>
        <label>Campaign<span data-k="camp"></span></label>
        <label>Purpose<textarea data-f="purpose" rows="3" maxlength="2000">${E(row.purpose || '')}</textarea></label>
        <label>Tire${U.length > 1 ? ' (every unit of the log)' : ''}<span data-k="tire"></span></label>
        <label>System${U.length > 1 ? ' (every unit of the log)' : ''}<select data-f="perf_system"><option value="">${cur ? '' : 'Not set'}</option>
          ${sys.map(s => `<option value="${E(s.id)}"${s.id === cur ? ' selected' : ''}>${E(s.id)}</option>`).join('')}</select></label>
        <div class="wxp-miss" data-k="err" style="font-size:12px;min-height:1em"></div>
        <div class="row"><button class="btn" value="cancel" type="button" data-k="cancel">Cancel</button><button class="btn primary" type="submit">Save</button></div></form>`;
      document.body.appendChild(d);
      const camp = campField(d.querySelector('[data-k="camp"]'), row.campaign || '', camps);
      const tire = tireField(d.querySelector('[data-k="tire"]'), { tire: row.tire || '', tire_l: vol || null }, tl);
      d.addEventListener('close', () => d.remove());
      d.querySelector('[data-k="cancel"]').onclick = () => d.close();
      d.querySelector('form').onsubmit = async (e) => {    // the tire size and volume are asked for (the browser checks them)
        e.preventDefault();
        const body = {};
        d.querySelectorAll('[data-f]').forEach(i => body[i.dataset.f] = i.value.trim());
        if (camp.value()) body.campaign = camp.value();            // only a move: the campaign it is in stays as it was
        const tv = tire.value(), errEl = d.querySelector('[data-k="err"]');
        if (!tv) { errEl.textContent = 'Pick the tire (its size and volume), or add a new one.'; return; }
        try {
          if (tv.isNew) await WX.api('/api/tires', { method: 'POST', body: JSON.stringify({ size: tv.tire, tire_l: tv.tire_l }) });
        } catch (x) { errEl.textContent = 'The new tire was not added: ' + (x.message || x); return; }
        if (tv.changed) { body.tire = tv.tire; body.tire_l = tv.tire_l; }
        try {
          await WX.api('/api/logs/' + encodeURIComponent(id) + '/specs', { method: 'PUT', body: JSON.stringify(body) });
          d.close();
          WX.toast(body.campaign ? `Saved · moved to ${body.campaign}` : 'Saved');
          if (opt.onSaved) opt.onSaved(id);
          if (last) find();
        } catch (x) { d.querySelector('[data-k="err"]').textContent = 'Not saved: ' + (x.message || x); }
      };
      d.showModal();
      (focus === 'campaign' ? d.querySelector('[data-k="camp"] select') : focus === 'tire' ? d.querySelector('[data-k="tire"] select')
        : d.querySelector('[data-f="name"]')).focus();
    }

    if (opt.editOnly) { edit(opt.editOnly, opt.focus); return; }
    if (q('from').value !== '' && q('to').value !== '') find();
  }
  // the sheet alone, for the Logs table: WXPerf.editLog(me, id, onSaved, focus)
  function editLog(me, id, onSaved, focus) {
    const host = document.createElement('div');
    host.hidden = true;
    document.body.appendChild(host);
    mount(host, { me, system: '', onSaved, editOnly: id, focus });
  }

  // ---- campaigns: every campaign a log is in; a new one is a new name (it exists once a log is in it)
  const NEWC = '__new_campaign__';
  async function campaignNames() {
    try { return ((await WX.api('/api/campaigns')).campaigns || []).map(c => c.name); } catch (x) { return []; }
  }
  function campField(el, current, names, opts) {
    const o = opts || {}, blank = o.blank || '';               // blank: a first option meaning "unchanged" (the upload's "As in the log")
    el.classList.add('wxp-camp');
    el.innerHTML = `<select aria-label="Campaign"></select><input maxlength="80" placeholder="Name of the new campaign" aria-label="Name of the new campaign" hidden>
      <button type="button" class="wxp-back" hidden>Back to the list</button>`;
    const [s, i, b] = [el.querySelector('select'), el.querySelector('input'), el.querySelector('button')];
    const list = [...new Set([...names, current].filter(Boolean))].sort((a, c) => a.localeCompare(c));
    s.innerHTML = (blank ? `<option value="">${E(blank)}</option>` : current ? '' : '<option value="">None</option>')
      + list.map(c => `<option${c === current && !blank ? ' selected' : ''}>${E(c)}</option>`).join('')
      + `<option value="${NEWC}">New campaign…</option>`;
    const typing = (on) => { s.hidden = on; i.hidden = b.hidden = !on; if (on) { i.value = ''; i.focus(); } else { s.value = blank ? '' : current; s.focus(); } };
    s.onchange = () => { if (s.value === NEWC) typing(true); };
    b.onclick = () => typing(false);
    i.onkeydown = (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); typing(false); } };
    return {
      value() {
        const v = (i.hidden ? s.value : i.value).replace(/\s+/g, ' ').trim().slice(0, 80);
        return v && v !== NEWC && v !== current ? v : '';
      },
    };
  }
  // ---- tires: the tires listed so far, a size and its volume (GET /api/tires); "New tire…" adds one
  const NEWT = '__new_tire__', tkey = (s) => String(s || '').replace(/\s+/g, '').toUpperCase();
  async function tireNames() {
    try { return (await WX.api('/api/tires')).tires || []; } catch (x) { return []; }
  }
  function tireField(el, cur, tires) {
    cur = cur || {};
    el.classList.add('wxp-tire');
    el.innerHTML = `<select aria-label="Tire: size and volume"></select>
      <input maxlength="60" placeholder="Size, e.g. 315/80 R22.5" aria-label="New tire's size" hidden>
      <input type="number" min="1" max="2000" step="0.5" inputmode="decimal" placeholder="Litres" aria-label="New tire's volume in litres" hidden>
      <button type="button" class="wxp-back" hidden>List</button>`;
    const [s, sz, L, b] = [el.querySelector('select'), ...el.querySelectorAll('input'), el.querySelector('button')];
    const list = tires.map(t => ({ size: t.size, tire_l: t.tire_l }));
    if (cur.tire && !list.some(t => tkey(t.size) === tkey(cur.tire))) list.push({ size: cur.tire, tire_l: cur.tire_l });
    list.sort((a, c) => a.size.localeCompare(c.size));
    const miss = !cur.tire || !cur.tire_l;
    s.innerHTML = (cur.tire ? '' : `<option value="">${cur.tire_l ? `Size missing · ${+cur.tire_l} L` : 'Missing: pick the tire'}</option>`)
      + list.map(t => `<option value="${E(t.size)}"${tkey(t.size) === tkey(cur.tire) ? ' selected' : ''}>${E(t.size)}${t.tire_l ? ` · ${+t.tire_l} L` : ''}</option>`).join('')
      + `<option value="${NEWT}">New tire…</option>`;
    el.classList.toggle('wxp-tmiss', miss);
    const typing = (on) => { s.hidden = on; sz.hidden = L.hidden = b.hidden = !on;
      if (on) { sz.value = ''; L.value = ''; sz.focus(); } else { s.value = cur.tire ? (list.find(t => tkey(t.size) === tkey(cur.tire)) || {}).size : ''; s.focus(); } };
    s.onchange = () => { if (s.value === NEWT) typing(true); else el.classList.toggle('wxp-tmiss', !s.value); };
    b.onclick = () => typing(false);
    [sz, L].forEach(i => i.onkeydown = (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); typing(false); } });
    return {
      value() {
        let t;
        if (!sz.hidden) {
          const size = sz.value.replace(/\s+/g, ' ').trim().slice(0, 60), v = Number(L.value);
          if (!size || !(v >= 1 && v <= 2000)) return null;
          t = { tire: size, tire_l: Math.round(v * 10) / 10, isNew: true };
        } else {
          const o = list.find(x => x.size === s.value);
          if (!o || !o.tire_l) return null;
          t = { tire: o.size, tire_l: +o.tire_l, isNew: false };
        }
        t.changed = tkey(t.tire) !== tkey(cur.tire) || t.tire_l !== +cur.tire_l;
        return t;
      },
    };
  }
  window.WXPerf = { mount, editLog, campField, campaignNames, tireField, tires: tireNames };
})();
