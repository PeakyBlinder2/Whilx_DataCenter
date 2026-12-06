/* planner.js - the Test Planner page (30.11). /planner.html: the library (?system= / ?project= filter it);
   /planner.html?id=N: one plan. A plan is days of steps (Inflate, Deflate, Idle, Drive) plus the logs measured on
   each day; PlanEngine (plan_engine.js) gives every step its time (the system's map) and Ah (the compressors' current
   points). Saves go to /api/plans/<id> with the edited_at they started from (409: someone saved in between). */
(function () {
  const $ = (s, el = document) => el.querySelector(s), esc = WX.esc, E = PlanEngine, num = E.num;
  const q = new URLSearchParams(location.search);
  const TYPES = ['Inflate', 'Deflate', 'Idle', 'Drive'];
  const SET = [   // the plan's settings: key, label, default
    ['tire_l', 'Tire volume (L)', ''], ['temp_c', 'Unit temperature (°C)', ''], ['pack_ah', 'Pack capacity (Ah)', ''], ['pack_v', 'Pack voltage (V)', ''],
    ['low', 'Mark a day below (%)', 20], ['amp_inf', 'Inflate current if no points (A)', 6], ['amp_def', 'Deflate current (A)', 0.67],
    ['amp_idle', 'Idle current (A)', 0.13], ['amp_drive', 'Drive current (A)', 0.13]];
  // The battery card (Yuval 30.11): the packs of systems already built, and the flight limit. A pack over 160 Wh
  // (Ah x V) may not fly, so a multi-day plan abroad must fit a pack at or under it.
  const REFS = [['Stellantis', 3.2], ['Egged', 24]];
  const FLY_WH = 160;
  let ME, RATES = { systems: {}, labels: {}, sets: {} }, CUR = {}, FIT = {}, SYS = [], PRJ = [], P = null, ui = { day: 0, dirty: false, conflict: null, edit: q.get('edit') === '1' };   // edit: false = the clean read view (06.12)

  // ---------- numbers shown
  const fx = (x, d = 1) => (isFinite(x) ? Number(x).toFixed(d) : '—');
  const dur = (s) => { if (!isFinite(s)) return '—'; s = Math.round(s); if (s < 90) return s + ' s';
    const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), r = s % 60;
    return h ? `${h} h ${String(m).padStart(2, '0')} min` : `${m}:${String(r).padStart(2, '0')} min`; };
  const PEN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M14 6l4 4"/></svg>';
  const TRASH = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/></svg>';
  const tile = (big, small, warn) => `<div class="card tile${warn ? ' warn' : ''}"><b>${big}</b><span>${small}</span></div>`;

  // ---------- the model of the plan's system
  function setOf(sys) {
    const s = (RATES.sets || {})[sys]; if (s && s.compressor) return s;
    const m = /(\d+)\s*×\s*(.+)$/.exec((RATES.labels || {})[sys] || '');   // "Polaris & Stellantis · 2 × BD-07"
    return m ? { count: +m[1], compressor: m[2].trim() } : { count: 1, compressor: '' };
  }
  function ctx() {
    const set = setOf(P.system);
    return { maps: (RATES.systems || {})[P.system] || null, set, points: CUR[set.compressor] || [], fit: FIT[set.compressor] || null, settings: P.data.settings };
  }

  // ---------- load
  async function boot() {
    ME = await WX.start('planner');
    const [r, c, s, p] = await Promise.all([
      fetch('/api/blob/perf/rates.json').then((x) => (x.ok ? x.json() : null)).catch(() => null),
      WX.api('/api/plans/currents').catch(() => ({ currents: {} })),
      WX.api('/api/systems').catch(() => ({ systems: [] })),
      WX.api('/api/projects').catch(() => ({ projects: [] }))]);
    if (r) RATES = r;
    CUR = c.currents || {}; FIT = c.fits || {}; SYS = s.systems || []; PRJ = p.projects || [];
    if (q.get('id')) await openPlan(+q.get('id')); else await library();
  }

  // ---------- the library
  async function library() {
    const sys = q.get('system') || '', prj = q.get('project') || '';
    const { plans } = await WX.api(`/api/plans?system=${encodeURIComponent(sys)}&project=${encodeURIComponent(prj)}`);
    const pname = (id) => (PRJ.find((x) => x.id === id) || {}).title || id;
    $('#app').innerHTML = `<div class="pl-head">${WX.PLAN_LOGO(52)}<div><h1>Test Planner</h1></div></div>
      <p class="sub">Plan a test day by day: inflates, deflates, idle and driving. Times come from the system's measured maps, Ah from the compressors' current points.</p>
      <div class="pl-filters">
        <select id="fSys" aria-label="System"><option value="">Every system</option>${SYS.map((x) => `<option${x.id === sys ? ' selected' : ''}>${esc(x.id)}</option>`).join('')}</select>
        <select id="fPrj" aria-label="Project"><option value="">Every project</option>${PRJ.map((x) => `<option value="${esc(x.id)}"${x.id === prj ? ' selected' : ''}>${esc(x.title)}</option>`).join('')}</select>
        <span class="space"></span><button class="btn primary" id="newB">+ New plan</button></div>
      <div class="pgrid">${plans.length ? plans.map((x) => `<a class="card plcard" href="/planner.html?id=${x.id}">
          <b>${esc(x.title)}</b><div>${x.system ? `<span class="pill acc">${esc(x.system)}</span>` : ''}${x.project ? `<span class="pill">${esc(pname(x.project))}</span>` : ''}</div>
          <span class="meta">Saved by ${esc(x.edited_by)} · ${WX.when(x.edited_at)}</span></a>`).join('')
        : `<div class="card empty">No plans ${sys || prj ? 'here ' : ''}yet. Press <b>+ New plan</b>.</div>`}</div>`;
    const go = () => { const u = new URLSearchParams(); if ($('#fSys').value) u.set('system', $('#fSys').value); if ($('#fPrj').value) u.set('project', $('#fPrj').value);
      location.search = u.toString(); };
    $('#fSys').onchange = go; $('#fPrj').onchange = go;
    $('#newB').onclick = () => newDialog(plans, sys, prj);
    if (q.get('new')) newDialog(plans, sys, prj);   // "+ New plan" on a system's or a project's page
  }
  function newDialog(plans, sys, prj) {
    const d = $('#nd'), proj = PRJ.find((x) => x.id === prj);
    $('#ndSys').innerHTML = `<option value="">None yet</option>` + SYS.map((x) => `<option${x.id === (sys || (proj && proj.system)) ? ' selected' : ''}>${esc(x.id)}</option>`).join('');
    $('#ndPrj').innerHTML = `<option value="">None</option>` + PRJ.map((x) => `<option value="${esc(x.id)}"${x.id === prj ? ' selected' : ''}>${esc(x.title)}</option>`).join('');
    $('#ndFrom').innerHTML = `<option value="">A blank plan</option>` + plans.map((x) => `<option value="${x.id}">A copy of ${esc(x.title)}</option>`).join('');
    $('#ndTitle').value = '';
    $('#ndPrj').onchange = () => { const p = PRJ.find((x) => x.id === $('#ndPrj').value); if (p && p.system) $('#ndSys').value = p.system; };
    $('#ndX').onclick = () => d.close();
    $('#ndF').onsubmit = async (e) => {
      e.preventDefault();
      const b = { title: $('#ndTitle').value.trim(), system: $('#ndSys').value, project: $('#ndPrj').value };
      if ($('#ndFrom').value) b.from = +$('#ndFrom').value;
      else { const m = (RATES.systems[b.system] || {}).inflate || {};
        b.data = { settings: Object.fromEntries(SET.map(([k, , v]) => [k, k === 'tire_l' ? (m.tire_l_med || '') : v])), days: [{ name: 'Day 1', steps: [], runs: [] }] }; }
      try { const r = await WX.api('/api/plans', { method: 'POST', body: JSON.stringify(b) }); location.href = '/planner.html?edit=1&id=' + r.id; }
      catch (err) { WX.toast(String(err.message || err)); }
    };
    d.showModal(); $('#ndTitle').focus();
  }

  // ---------- one plan
  async function openPlan(id) {
    const { plan } = await WX.api('/api/plans/' + id);
    P = plan; P.data.settings = P.data.settings || {}; P.data.days = P.data.days || [];
    P.data.days.forEach((d) => { d.steps = d.steps || []; d.runs = d.runs || []; });
    if (!P.data.days.length) P.data.days.push({ name: 'Day 1', steps: [], runs: [] });
    ui.day = Math.min(+(sessionStorage.getItem('pl-day-' + id) || 0), P.data.days.length - 1);
    if (q.get('edit')) { q.delete('edit'); history.replaceState(null, '', '?' + q.toString()); }   // a reload opens the read view
    render();
  }
  // the compressor's fit as Engineering gives it (src/eng.ts currentFit), for the context chip
  function fitText(fit) {
    if (!fit || !(fit.cont || fit.peak)) return '';
    const eq = (f) => f.form === 'constant' ? fx(f.a, 1) + ' A' : `${fx(f.a, 1)} ${f.b < 0 ? '−' : '+'} ${fx(Math.abs(f.b), 3)}·PSI${f.form === 'psi_temp' ? ` ${f.c < 0 ? '−' : '+'} ${fx(Math.abs(f.c), 3)}·°C` : ''}`;
    return ` · fit: continuous ${fit.cont ? eq(fit.cont) : '—'} · peak ${fit.peak ? eq(fit.peak) : '—'}`;
  }

  const D = () => P.data.days[ui.day];
  function stateText() { return ui.dirty ? 'Unsaved changes' : `Saved by ${esc(P.edited_by)} · ${WX.when(P.edited_at)}`; }

  function render() {
    const c = ctx(), set = c.set, m = c.maps, pts = c.points;
    const temps = [...new Set(pts.map((x) => x.temp_c))];
    document.title = P.title + ' · Test Planner';
    $('#app').innerHTML = `
      <div class="ed-top"><a href="/planner.html${P.system ? '?system=' + encodeURIComponent(P.system) : ''}">← All plans</a>
        <input class="ed-title" id="title" value="${esc(P.title)}" aria-label="Plan title" maxlength="120">
        <span class="ed-state${ui.dirty ? ' dirty' : ''}" id="state">${stateText()}</span>
        ${ui.edit ? '' : `<button class="btn ico" id="edit" title="Edit this plan">${PEN}Edit</button>`}
        <button class="btn" id="csv">CSV</button><button class="btn" id="copy">Copy</button>
        ${ui.edit && (ME.mode === 'developer' || P.by === ME.name) ? `<button class="btn ico danger" id="del">${TRASH}Delete</button>` : ''}
        ${ui.edit ? `<input class="ed-note" id="note" placeholder="Note (optional)" aria-label="A note for this save" maxlength="500" value="${esc(ui.note || '')}">
        <button class="btn primary" id="save">Save</button><button class="btn" id="done" title="Save if needed, then back to the clean view">Done</button>` : ''}</div>
      ${ui.conflict ? `<div class="card banner" role="alert"><span>${esc(ui.conflict.by)} saved this plan ${WX.when(ui.conflict.at)}, after you opened it.</span><span class="space"></span>
        <button class="btn" id="theirs">Load theirs</button><button class="btn primary" id="mine">Save mine over it</button></div>` : ''}
      <div class="ed-ctx">
        <select id="sys" aria-label="System"><option value="">No system</option>${SYS.map((x) => `<option${x.id === P.system ? ' selected' : ''}>${esc(x.id)}</option>`).join('')}</select>
        <select id="prj" aria-label="Project"><option value="">No project</option>${PRJ.map((x) => `<option value="${esc(x.id)}"${x.id === P.project ? ' selected' : ''}>${esc(x.title)}</option>`).join('')}</select>
        ${m ? `<span class="chip">Maps: <b>${esc((RATES.labels || {})[P.system] || P.system)}</b></span>` : `<span class="chip warn">No measured maps for this system: type the times</span>`}
        ${set.compressor ? (pts.length ? `<span class="chip" title="From Engineering › Compressors: a straight-line fit of its points, read at any pressure and temperature (also past the points measured)">Current: <b>${set.count} × ${esc(set.compressor)}</b> · ${pts.length} points at ${temps.map((t) => fx(t, 0) + ' °C').join(', ')}${fitText(c.fit)}</span>`
          : `<span class="chip warn">No current points for ${esc(set.compressor)} (Engineering › Compressors): inflate uses the plan's current</span>`) : ''}
      </div>
      <div class="tiles band" id="tot"></div>
      <section class="card bat band" id="bat"></section>
      <div class="ed-grid">
        <aside class="side">
          <section class="card"><h2>Days</h2><div class="days" id="days"></div>
            <div class="row" style="margin-top:10px"><button class="btn" id="addDay">+ Add day</button><span class="space"></span>${P.data.days.length > 1 ? '<button class="btn" id="rmDay">Remove this day</button>' : ''}</div></section>
          <section class="card"><h2>Settings</h2><div class="set">${SET.map(([k, l]) => `<span>${l}</span><input data-set="${k}" value="${esc(P.data.settings[k] ?? '')}" inputmode="decimal" aria-label="${l}">`).join('')}</div>
            <p class="hint">Inflate and deflate times: the system's map from the step's pressures, for the tire volume (and the temperature when the map has a clear effect). Inflate Ah: the compressors' current at each pressure. Other steps draw the current set here for their time.</p></section>
        </aside>
        <section class="card" id="day"></section>
      </div>`;
    $('#app').classList.toggle('ro', !ui.edit);
    renderDays(); renderDay(); recalc(); wire(); lock($('#app'));
    // the plan's History (js/history.js): one card kept across renders, so it stays open
    if (!ui.hist || ui.histId !== P.id) { ui.histEl = document.createElement('div'); ui.histEl.style.marginTop = '16px'; ui.histId = P.id;
      ui.hist = WXHistory.mount(ui.histEl, { page: 'plan:' + P.id, dev: ME.mode === 'developer', onChange: () => { ui.dirty = false; ui.conflict = null; openPlan(P.id); } }); }
    $('#app').appendChild(ui.histEl);
    if ($('#note')) $('#note').oninput = (e) => { ui.note = e.target.value; };
  }
  // The read view: every field shows its value as text (CSS #app.ro), none can be typed in
  function lock(el) {
    if (ui.edit || !el) return;
    el.querySelectorAll('input, select, textarea').forEach((x) => { if (x.closest('.hist, [data-hist]')) return;
      if (x.tagName === 'SELECT') x.disabled = true; else x.readOnly = true; x.tabIndex = -1; });
  }

  function renderDays() {
    $('#days').innerHTML = P.data.days.map((d, i) => `<button class="dbtn" data-day="${i}" aria-pressed="${i === ui.day}">
      <b>${esc(d.name || 'Day ' + (i + 1))}</b>${d.date ? `<span class="s">${esc(d.date)}</span>` : ''}<span class="s" id="ds-${i}"></span></button>`).join('');
  }
  function stepRow(st, i) {
    const pr = st.type === 'Inflate' || st.type === 'Deflate', f = (k, ph = '', cls = 'n') =>
      `<td class="${cls}"><input data-st="${i}" data-k="${k}" value="${esc(st[k] ?? '')}" placeholder="${ph}" aria-label="${k}"${cls === 'n' ? ' inputmode="decimal"' : ''}></td>`;
    return `<tr class="t-${esc(st.type || 'Idle')}"><td class="idx">${i + 1}</td>${f('name', 'step', 'w')}
      <td><select data-st="${i}" data-k="type" aria-label="type">${TYPES.map((t) => `<option${t === (st.type || 'Idle') ? ' selected' : ''}>${t}</option>`).join('')}</select></td>
      ${pr ? f('p0', 'PSI') + f('p1', 'PSI') : '<td class="na">—</td><td class="na">—</td>'}
      ${f('speed', 'km/h')}${f('load', 'kN')}
      <td class="n" id="tm-${i}"></td>${f('sec', 's')}<td class="n calc" id="ah-${i}"></td>${f('notes', '', 'w')}
      <td class="acts"><button class="ib" data-mv="${i}" data-d="-1" aria-label="Move up"${i ? '' : ' disabled'}>↑</button><button class="ib" data-mv="${i}" data-d="1" aria-label="Move down"${i < D().steps.length - 1 ? '' : ' disabled'}>↓</button><button class="ib x" data-rm="${i}" aria-label="Remove step">×</button></td></tr>`;
  }
  function renderDay() {
    const d = D(), i = ui.day, n = P.data.days.length;
    $('#day').innerHTML = `<div class="dhead"><button class="ib" data-go="${i - 1}"${i ? '' : ' disabled'} aria-label="Previous day">‹</button>
        <input data-dk="name" value="${esc(d.name || '')}" aria-label="Day name"><button class="ib" data-go="${i + 1}"${i < n - 1 ? '' : ' disabled'} aria-label="Next day">›</button></div>
      <div class="dinfo"><label>Date<input data-dk="date" value="${esc(d.date || '')}"></label><label>Audience<input data-dk="aud" value="${esc(d.aud || '')}"></label>
        <label>Tire &amp; wheel size<input data-dk="tire" value="${esc(d.tire || '')}"></label><label>Charge at day start (%)<input data-dk="soc" value="${esc(d.soc ?? '')}" placeholder="100" inputmode="decimal"></label>
        <label class="wide">Main events<textarea data-dk="events">${esc(d.events || '')}</textarea></label></div>
      <div class="twrap"><table class="st"><thead><tr><th></th><th>Step</th><th>Type</th><th>From</th><th>To</th><th>Speed</th><th>Load</th><th>Time</th><th>Typed s</th><th>Ah</th><th>Notes</th><th></th></tr></thead>
        <tbody>${d.steps.map(stepRow).join('') || `<tr><td colspan="12" class="empty">No steps yet${ui.edit ? ': add one below' : ''}.</td></tr>`}</tbody></table></div>
      <div class="addrow">${TYPES.map((t) => `<button class="btn" data-add="${t}">+ ${t}</button>`).join('')}</div>
      <div class="tiles" id="dsum"></div>
      <div class="sec2"><h3>Measured from the logs</h3><span>SoC at the start and end of each log, with its times: minutes, Ah drawn and the average current</span></div>
      <div class="twrap"><table class="st"><thead><tr><th></th><th>Log</th><th>Start</th><th>End</th><th>SoC start %</th><th>SoC end %</th><th>Minutes</th><th>Ah</th><th>Average A</th><th></th></tr></thead>
        <tbody>${d.runs.map((r, j) => `<tr><td class="idx">${j + 1}</td>${['name', 't0', 't1', 'soc0', 'soc1'].map((k) => `<td class="${k === 'name' ? 'w' : 'n'}"><input data-run="${j}" data-k="${k}" value="${esc(r[k] ?? '')}" placeholder="${k === 't0' || k === 't1' ? 'hh:mm' : ''}" aria-label="${k}"></td>`).join('')}
          <td class="n" id="rm-${j}"></td><td class="n" id="ra-${j}"></td><td class="n" id="rc-${j}"></td><td class="acts"><button class="ib x" data-rmrun="${j}" aria-label="Remove log">×</button></td></tr>`).join('')
          || '<tr><td colspan="10" class="empty">No logs yet.</td></tr>'}</tbody></table></div>
      <div class="addrow"><button class="btn" id="addRun">+ Log</button></div><div class="tiles" id="msum"></div>`;
    lock($('#day'));
  }

  // Every number on the page, from the model, in place (inputs keep their focus)
  function recalc() {
    const c = ctx(), all = E.plan(P.data, c), set = (id, h) => { const e = document.getElementById(id); if (e) e.innerHTML = h; };
    const S = P.data.settings, pack = num(S.pack_ah);
    set('tot', tile(dur(all.sec), 'the whole plan' + (all.missing ? ` · ${all.missing} step${all.missing > 1 ? 's' : ''} with no time` : ''), all.missing) +
      tile(fx(all.ah, 2) + ' Ah', pack > 0 ? fx(all.ah / pack * 100, 0) + ' % of a ' + fx(pack, 1) + ' Ah pack' : 'set the pack capacity for %') +
      tile(String(P.data.days.length), P.data.days.length === 1 ? 'day' : 'days') +
      tile(fx(all.sp, 0) + ' km/h', 'max speed') + tile(fx(all.ld, 1) + ' kN', 'max load'));
    all.days.forEach((x, i) => {
      set('ds-' + i, `${dur(x.sec)} · ${fx(x.ah, 2)} Ah${isFinite(x.left) ? ` · <span class="left">${fx(x.left, 0)} % left</span>` : ''}`);
      const b = document.querySelector(`.dbtn[data-day="${i}"]`); if (b) b.classList.toggle('low', x.low);
    });
    battery(all);
    const x = all.days[ui.day]; if (!x) return;
    x.steps.forEach((r, i) => {
      set('tm-' + i, `<span class="calc">${dur(r.sec)}</span>${r.how ? `<span class="how ${r.how}">${r.how === 'map' ? 'map' : 'typed'}</span>` : ''}${r.flag ? `<span class="flag">${esc(r.flag)}</span>` : ''}${r.note ? `<span class="flag">${esc(r.note)}</span>` : ''}`);
      set('ah-' + i, fx(r.ah, 3) + (isFinite(r.peak) ? `<div class="how" title="The system's peak current at the step's top pressure (the compressor's fit × count)">peak ${fx(r.peak, 1)} A</div>` : ''));
    });
    set('dsum', tile(dur(x.sec), 'this day') + tile(fx(x.ah, 2) + ' Ah', isFinite(x.used) ? fx(x.used, 0) + ' % of the pack' : 'set the pack capacity') +
      tile(isFinite(x.left) ? fx(x.left, 0) + ' %' : '—', 'charge left at the end' + (x.low ? ': below ' + fx(num(S.low) || 20, 0) + ' %' : ''), x.low) +
      tile(fx(x.sp, 0) + ' km/h', 'max speed') + tile(fx(x.ld, 1) + ' kN', 'max load'));
    let mm = 0, ma = 0, n = 0;
    D().runs.forEach((r, j) => { const y = E.run(r, S); set('rm-' + j, fx(y.min, 0)); set('ra-' + j, fx(y.ah, 2)); set('rc-' + j, fx(y.a, 2));
      if (isFinite(y.min) && isFinite(y.ah)) { mm += y.min; ma += y.ah; n++; } });
    set('msum', n ? tile(fx(ma, 2) + ' Ah', 'drawn in ' + fx(mm, 0) + ' min of logs') + tile(fx(mm ? ma / (mm / 60) : NaN, 2) + ' A', 'average current') +
      tile(fx(x.ah ? ma / x.ah * 100 : NaN, 0) + ' %', 'of the planned ' + fx(x.ah, 2) + ' Ah', x.ah && ma > x.ah) : '');
  }

  // What the plan asks of the battery, beside the packs already built and the 160 Wh flight limit
  function battery(all) {
    const S = P.data.settings, ah = num(S.pack_ah), v = num(S.pack_v), multi = P.data.days.length > 1;
    const wh = ah * v, dayMax = Math.max(0, ...all.days.map((d) => d.ah)), dayI = all.days.findIndex((d) => d.ah === dayMax);
    const flyAh = v > 0 ? FLY_WH / v : NaN, over = isFinite(wh) && wh > FLY_WH, dayOver = isFinite(flyAh) && dayMax > flyAh;
    const bars = REFS.map(([n, a]) => [n + ' (built)', a, 'ref']).concat([
      ['This plan’s pack', ah, over ? 'bad' : 'pack'], ['Largest day needs', dayMax, dayOver ? 'bad' : 'need'], ['Whole plan needs', all.ah, 'need']]);
    const top = Math.max(1, ...bars.map((b) => (isFinite(b[1]) ? b[1] : 0)), isFinite(flyAh) ? flyAh : 0) * 1.08;
    const pct = (a) => Math.max(0, Math.min(100, a / top * 100));
    const verdict = !(ah > 0) ? '<span class="chip warn">Set the pack capacity and voltage to check it</span>'
      : !(v > 0) ? '<span class="chip warn">Set the pack voltage: the flight check needs Wh = Ah × V</span>'
      : over ? `<span class="chip bad">${fx(wh, 0)} Wh: over the ${FLY_WH} Wh flight limit${multi ? ' — this multi-day plan can’t fly with it' : ''}</span>`
      : `<span class="chip ok">${fx(wh, 0)} Wh: can fly (≤ ${FLY_WH} Wh)</span>`;
    const notes = [];
    if (v > 0 && multi) notes.push(`A pack that can fly holds at most <b>${fx(flyAh, 1)} Ah</b> at ${fx(v, 1)} V.`);
    if (dayOver) notes.push(`<b class="bad">${esc(P.data.days[dayI].name || 'A day')}</b> needs ${fx(dayMax, 2)} Ah (${fx(dayMax * v, 0)} Wh): more than a pack that can fly holds. Charge during the day or split it.`);
    else if (ah > 0 && dayMax > ah) notes.push(`The largest day needs ${fx(dayMax, 2)} Ah, more than the ${fx(ah, 1)} Ah pack: it must be charged during that day.`);
    else if (ah > 0 && multi) notes.push(`Every day fits the pack; charge it between days.`);
    $('#bat').innerHTML = `<div class="bat-h"><h2>Battery</h2>${verdict}<span class="space"></span>
        <span class="muted">${ah > 0 ? fx(ah, 1) + ' Ah' : '? Ah'} × ${v > 0 ? fx(v, 1) + ' V' : '? V'}${multi ? ' · ' + P.data.days.length + ' days' : ''}</span></div>
      <div class="bars">${bars.map(([n, a, k]) => `<div class="bar ${k}"><span class="bl">${esc(n)}</span><span class="bt"><i style="width:${isFinite(a) ? pct(a) : 0}%"></i>
        ${isFinite(flyAh) ? `<em style="left:${pct(flyAh)}%" title="${FLY_WH} Wh at ${fx(v, 1)} V"></em>` : ''}</span><b>${isFinite(a) && a > 0 ? fx(a, a < 10 ? 2 : 1) + ' Ah' : '—'}</b></div>`).join('')}</div>
      ${isFinite(flyAh) ? `<p class="hint"><span class="fly"></span> the ${FLY_WH} Wh flight limit at ${fx(v, 1)} V = ${fx(flyAh, 1)} Ah. ${notes.join(' ')}</p>` : notes.length ? `<p class="hint">${notes.join(' ')}</p>` : ''}`;
  }

  function dirty() { ui.dirty = true; const s = $('#state'); if (s) { s.textContent = 'Unsaved changes'; s.classList.add('dirty'); } }

  function wire() {
    const app = $('#app');
    app.oninput = (e) => {
      const t = e.target, ds = t.dataset;
      if (t.id === 'title') P.title = t.value;
      else if (ds.set) P.data.settings[ds.set] = t.value;
      else if (ds.dk) { D()[ds.dk] = t.value; if (ds.dk === 'name' || ds.dk === 'date') { renderDays(); } }
      else if (ds.st != null && ds.k !== 'type') D().steps[+ds.st][ds.k] = t.value;
      else if (ds.run != null) D().runs[+ds.run][ds.k] = t.value;
      else return;
      dirty(); recalc();
    };
    app.onchange = (e) => {
      const t = e.target, ds = t.dataset;
      if (ds.st != null && ds.k === 'type') { D().steps[+ds.st].type = t.value; dirty(); renderDay(); recalc(); }
      else if (t.id === 'sys') { P.system = t.value; dirty(); render(); }
      else if (t.id === 'prj') { P.project = t.value; dirty(); }
    };
    app.onclick = async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      const ds = b.dataset, d = D();
      if (ds.day != null) { ui.day = +ds.day; sessionStorage.setItem('pl-day-' + P.id, ui.day); renderDays(); renderDay(); recalc(); return; }
      if (ds.go != null) { ui.day = +ds.go; sessionStorage.setItem('pl-day-' + P.id, ui.day); renderDays(); renderDay(); recalc(); return; }
      if (ds.add) { const last = d.steps[d.steps.length - 1] || {};
        d.steps.push({ name: ds.add === 'Drive' ? 'Drive' : ds.add, type: ds.add, speed: last.speed ?? '', load: last.load ?? '',
          p0: ds.add === 'Inflate' || ds.add === 'Deflate' ? (last.p1 ?? '') : '' });
        dirty(); renderDay(); recalc(); const ins = document.querySelectorAll(`[data-st="${d.steps.length - 1}"][data-k="name"]`); if (ins[0]) ins[0].select(); return; }
      if (ds.mv != null) { const i = +ds.mv, j = i + +ds.d; [d.steps[i], d.steps[j]] = [d.steps[j], d.steps[i]]; dirty(); renderDay(); recalc(); return; }
      if (ds.rm != null) { d.steps.splice(+ds.rm, 1); dirty(); renderDay(); recalc(); return; }
      if (ds.rmrun != null) { d.runs.splice(+ds.rmrun, 1); dirty(); renderDay(); recalc(); return; }
      switch (b.id) {
        case 'addRun': d.runs.push({}); dirty(); renderDay(); recalc(); break;
        case 'addDay': P.data.days.push({ name: 'Day ' + (P.data.days.length + 1), steps: [], runs: [] }); ui.day = P.data.days.length - 1; dirty(); render(); break;
        case 'rmDay': if (confirm(`Remove ${d.name || 'this day'} and its ${d.steps.length} steps?`)) { P.data.days.splice(ui.day, 1); ui.day = Math.max(0, ui.day - 1); dirty(); render(); } break;
        case 'save': save(P.edited_at); break;
        case 'edit': ui.edit = true; render(); break;
        case 'done': if (ui.dirty && !(await save(P.edited_at))) break; ui.edit = false; render(); break;
        case 'mine': save(ui.conflict.at); break;
        case 'theirs': ui.dirty = false; ui.conflict = null; openPlan(P.id); break;
        case 'csv': csv(); break;
        case 'copy': try { const r = await WX.api('/api/plans', { method: 'POST', body: JSON.stringify({ from: P.id }) }); location.href = '/planner.html?edit=1&id=' + r.id; } catch (err) { WX.toast(String(err.message || err)); } break;
        case 'del': if (confirm(`Delete the plan "${P.title}"? This can't be undone.`)) { await WX.api('/api/plans/' + P.id, { method: 'DELETE' }); ui.dirty = false; location.href = '/planner.html'; } break;
      }
    };
  }

  async function save(base) {
    const b = $('#save'); if (b) b.disabled = true;
    try {
      const r = await fetch('/api/plans/' + P.id, { method: 'PUT', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ title: P.title, system: P.system, project: P.project, data: P.data, base_at: base, note: ui.note || '' }) });
      const j = await r.json().catch(() => ({}));
      if (r.status === 409) { ui.conflict = j.last || {}; render(); return false; }
      if (!r.ok) throw new Error(j.error || r.statusText);
      P.edited_at = j.edited_at; P.edited_by = j.edited_by; ui.dirty = false; ui.conflict = null;
      ui.note = ''; const nt = $('#note'); if (nt) nt.value = ''; if (ui.hist) ui.hist.reload();
      const s = $('#state'); if (s) { s.innerHTML = stateText(); s.classList.remove('dirty'); }
      if ($('.banner')) render();
      WX.toast('Saved');
      return true;
    } catch (err) { WX.toast('Not saved: ' + (err.message || err)); return false; }
    finally { const b2 = $('#save'); if (b2) b2.disabled = false; }
  }

  function csv() {
    const c = ctx(), qv = (x) => { x = String(x ?? ''); return /[",\r\n;]/.test(x) ? '"' + x.replace(/"/g, '""') + '"' : x; };
    const L = [['Day', 'Date', 'Step', 'Type', 'From PSI', 'To PSI', 'Speed km/h', 'Load kN', 'Time s', 'How', 'Ah', 'Notes'].join(',')];
    P.data.days.forEach((d) => d.steps.forEach((st) => { const r = E.step(st, c);
      L.push([d.name, d.date, st.name, st.type, st.p0, st.p1, st.speed, st.load, isFinite(r.sec) ? r.sec.toFixed(1) : '', r.how, isFinite(r.ah) ? r.ah.toFixed(3) : '', st.notes].map(qv).join(',')); }));
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['﻿' + L.join('\r\n')], { type: 'text/csv' }));
    a.download = P.title.replace(/[\\/:*?"<>|]+/g, '_') + '.csv';
    document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }

  window.addEventListener('beforeunload', (e) => { if (ui.dirty) { e.preventDefault(); e.returnValue = ''; } });
  document.addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key === 's' && P) { e.preventDefault(); save(P.edited_at); } });
  boot().catch((e) => { if (String(e.message) !== '401') $('#app').innerHTML = `<div class="card empty">Could not load: ${esc(e.message || e)}</div>`; });
})();
