/* perfmodel.js - Performance analysis: the rate and current models of a system, or of every system on a compressor
   (GET /api/systems/<id>/model, /api/compressors/<name>/model; src/perfmodel.ts).

     WXModel.load(opt)        the model: opt {system} | {compressor}
     WXModel.mount(el, opt)   the window: Inflate / Deflate, a tire picker, two turnable 3D graphs (Plotly, loaded from
                              cdnjs the first time) and their data tables

   Rates are kept in PSI*L/min, one point per whole PSI a logged run passed, at the temperature of that moment; the
   graph shows PSI/min on the tire picked (PSI*L/min / its volume). Current: the compressor's points from Engineering >
   Compressors; on a system, "Whole system" multiplies them by its compressor count.
   Campaigns: a chip per campaign turns its logs' points on and off; "Logs" opens each campaign's logs to toggle one by one.
   The median surface is worked out here from the points shown (same 1 PSI x 5 °C cells as src/perfmodel.ts grid).
   Analysis: the logged runs summed up for the campaigns and logs turned on - by campaign, by pressure (median PSI·L/min,
   whole system and per compressor), the times this gives on the tire picked, the runs over 7 PSI, and the temperature.
   The shape: the surface closest to the points shown, by least squares - rate = a + b·p, plus p² and T only where the
   points carry them (each kept when it is over 2 standard errors; T only over 5 °C of spread). One shape per system on a
   compressor's page. Drawn over the range measured only; the Analysis card gives its equation, fit, and the logs farthest from it.
   Formulas: a closed window with the Test Planner's own formulas (js/plan_engine.js) for time, current and Ah from p1 to
   p2, filled in with this system's map (perf/rates.json) and its compressor's current fit. */
(function () {
  const PLOTLY = 'https://cdnjs.cloudflare.com/ajax/libs/plotly.js/2.27.0/plotly.min.js';
  const PAL = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#6250d6', '#008300', '#e34948'];
  const E = (s) => WX.esc(s);
  const fx = (v, d = 1) => v == null ? '' : (+v).toFixed(d);
  let plotly = null, styled = false;

  function loadPlotly() {
    if (window.Plotly) return Promise.resolve(window.Plotly);
    return plotly || (plotly = new Promise((ok, bad) => {
      const s = document.createElement('script'); s.src = PLOTLY;
      s.onload = () => ok(window.Plotly); s.onerror = () => { plotly = null; bad(new Error('the 3D graph library did not load (no internet?)')); };
      document.head.appendChild(s);
    }));
  }
  const load = (opt) => WX.api(opt.system ? `/api/systems/${encodeURIComponent(opt.system)}/model` : `/api/compressors/${encodeURIComponent(opt.compressor)}/model`);

  function css() {
    if (styled) return;
    styled = true;
    const s = document.createElement('style');
    s.textContent = `
.wxm-bar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 4px 0 14px; }
.wxm-seg { display: inline-flex; padding: 3px; border-radius: 12px; background: var(--fill-2); }
.wxm-seg button { font: inherit; font-weight: 700; font-size: 13px; border: 0; background: transparent; color: var(--muted); padding: 7px 14px; border-radius: 9px; cursor: pointer; }
.wxm-seg button[aria-pressed="true"] { background: var(--card); color: var(--text); box-shadow: 0 1px 3px rgba(0,0,0,.12); }
.wxm-bar select { width: auto; max-width: 280px; }
.wxm-bar input { width: 7em; }
.wxm-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
@media (max-width: 1000px) { .wxm-grid { grid-template-columns: 1fr; } }
.wxm-p { border-radius: 16px; padding: 14px; box-shadow: inset 0 0 0 1px var(--line); min-width: 0; }
.wxm-p h3 { margin: 0; font-size: 15px; letter-spacing: -0.01em; }
.wxm-p .cap { color: var(--muted); font-size: 12px; margin: 2px 0 6px; }
.wxm-plot { height: 420px; }
.wxm-empty { height: 200px; display: grid; place-items: center; color: var(--muted); text-align: center; font-size: 13px; }
.wxm-p details { margin-top: 8px; } .wxm-p summary { cursor: pointer; color: var(--muted); font-size: 13px; font-weight: 600; }
.wxm-p .tablewrap { max-height: 320px; overflow: auto; margin-top: 8px; }
.wxm-p table.t td, .wxm-p table.t th { font-variant-numeric: tabular-nums; }
.wxm-p th[data-k] { cursor: pointer; }
.wxm-note { color: var(--text-3); font-size: 12px; margin-top: 12px; }
.wxm-camps { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-start; margin: -4px 0 14px; }
.wxm-camps > .lbl { color: var(--muted); font-size: 13px; padding: 6px 0; }
.wxm-camp { border-radius: 12px; box-shadow: inset 0 0 0 1px var(--line); padding: 4px 6px 4px 10px; font-size: 13px; }
.wxm-camp.off { opacity: .55; }
.wxm-camp label { display: inline-flex; gap: 6px; align-items: center; cursor: pointer; }
.wxm-camp .n { color: var(--muted); font-variant-numeric: tabular-nums; }
.wxm-camp button { font: inherit; font-size: 12px; border: 0; background: transparent; color: var(--muted); cursor: pointer; padding: 2px 6px; border-radius: 6px; }
.wxm-camp button:hover { background: var(--fill-2); }
.wxm-camp ul { list-style: none; margin: 6px 0 2px; padding: 6px 0 0; border-top: 1px solid var(--line); max-height: 220px; overflow: auto; }
.wxm-camp li { padding: 2px 4px 2px 0; }
.wxm-camp li label { font-size: 12px; }
.wxm-a { margin-top: 16px; border-radius: 16px; box-shadow: inset 0 0 0 1px var(--line); padding: 14px 16px; }
.wxm-a h3 { margin: 0 0 2px; font-size: 15px; letter-spacing: -0.01em; } .wxm-a h4 { margin: 16px 0 6px; font-size: 13px; }
.wxm-a .cap { color: var(--muted); font-size: 12px; }
.wxm-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; margin-top: 12px; }
.wxm-tile { border-radius: 12px; background: var(--fill-2); padding: 10px 12px; }
.wxm-tile .k { color: var(--muted); font-size: 12px; } .wxm-tile .v { font-size: 22px; font-weight: 800; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; }
.wxm-tile .s { color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.wxm-a table.t { font-size: 12.5px; } .wxm-a table.t td, .wxm-a table.t th { font-variant-numeric: tabular-nums; padding: 5px 10px; }
.wxm-a .tablewrap { max-height: 420px; overflow: auto; }
.wxm-f { margin-top: 16px; border-radius: 16px; box-shadow: inset 0 0 0 1px var(--line); padding: 4px 16px; }
.wxm-f > summary { cursor: pointer; font-weight: 700; font-size: 14px; padding: 10px 0; }
.wxm-f > summary .muted { font-weight: 500; font-size: 13px; }
.wxm-f h4 { margin: 18px 0 4px; font-size: 14px; letter-spacing: -0.01em; }
.wxm-f p { margin: 4px 0; font-size: 13px; line-height: 1.5; max-width: 80ch; color: var(--text-2, var(--text)); }
.wxm-eq { font-family: "Cambria Math", "STIX Two Math", Cambria, Georgia, serif; font-size: 16px; padding: 10px 14px; margin: 8px 0;
  border-radius: 10px; background: var(--fill-2); overflow-x: auto; white-space: nowrap; line-height: 1.7; }
.wxm-eq i { font-style: italic; }
.wxm-eq .num { font-family: inherit; font-variant-numeric: tabular-nums; font-style: normal; font-weight: 700; }
.wxm-f table.t { font-size: 12px; width: auto; } .wxm-f table.t td, .wxm-f table.t th { font-variant-numeric: tabular-nums; padding: 4px 10px; }
.wxm-f ul { margin: 4px 0; padding-left: 20px; font-size: 13px; line-height: 1.5; }`;
    document.head.appendChild(s);
  }

  function theme() {
    const c = getComputedStyle(document.documentElement), v = (k, d) => (c.getPropertyValue(k) || d).trim();
    const ax = (t) => ({ title: { text: t, font: { size: 11, color: v('--muted', '#888') } }, color: v('--muted', '#888'),
      gridcolor: v('--line-2', 'rgba(0,0,0,.15)'), zerolinecolor: v('--line-2', 'rgba(0,0,0,.15)'), backgroundcolor: 'rgba(0,0,0,0)', showbackground: false, tickfont: { size: 10 } });
    return { text: v('--text', '#222'), ax, menu: v('--menu', '#fff') };
  }

  // ---- the shape: least squares on [1, p, p², T] (centred), a term kept only when the points carry it
  function solve(X, y) {
    const k = X[0].length, A = Array.from({ length: k }, () => new Array(2 * k).fill(0)), b = new Array(k).fill(0);
    for (let r = 0; r < X.length; r++) for (let i = 0; i < k; i++) { b[i] += X[r][i] * y[r]; for (let j = 0; j < k; j++) A[i][j] += X[r][i] * X[r][j]; }
    for (let i = 0; i < k; i++) A[i][k + i] = 1;
    for (let c = 0; c < k; c++) {                                         // Gauss-Jordan: the inverse of XᵀX
      let m = c; for (let r = c + 1; r < k; r++) if (Math.abs(A[r][c]) > Math.abs(A[m][c])) m = r;
      [A[c], A[m]] = [A[m], A[c]];
      const d = A[c][c]; if (Math.abs(d) < 1e-12) return null;
      for (let j = 0; j < 2 * k; j++) A[c][j] /= d;
      for (let r = 0; r < k; r++) if (r !== c) { const f = A[r][c]; for (let j = 0; j < 2 * k; j++) A[r][j] -= f * A[c][j]; }
    }
    const inv = A.map(r => r.slice(k)), beta = inv.map(r => r.reduce((s, v, j) => s + v * b[j], 0));
    const rss = X.reduce((s, x, r) => s + (y[r] - x.reduce((t, v, j) => t + v * beta[j], 0)) ** 2, 0);
    const s2 = rss / Math.max(1, X.length - k);
    return { beta, se: inv.map((r, i) => Math.sqrt(Math.max(0, r[i] * s2))), rss };
  }
  function fitShape(pts) {
    const P = pts.filter(r => r.temp != null && isFinite(r.pslm));
    const psis = new Set(P.map(r => r.psi));
    if (P.length < 6 || psis.size < 2) return null;
    const n = P.length, p0 = P.reduce((s, r) => s + r.psi, 0) / n, T0 = P.reduce((s, r) => s + r.temp, 0) / n;
    const Ts = P.map(r => r.temp), tspan = Math.max(...Ts) - Math.min(...Ts), y = P.map(r => r.pslm);
    const TERM = { p: (r) => r.psi - p0, p2: (r) => (r.psi - p0) ** 2, T: (r) => r.temp - T0 };
    const run = (terms) => solve(P.map(r => [1, ...terms.map(t => TERM[t](r))]), y);
    const out = [], terms = ['p'];
    const tryAdd = (t, why) => { const f = run([...terms, t]); if (!f) return;
      const i = terms.length + 1, z = Math.abs(f.beta[i]) / (f.se[i] || Infinity);
      if (z > 2) terms.push(t); else out.push(`${why}: ${fx(z, 1)} standard errors, under 2`); };
    if (psis.size >= 4) tryAdd('p2', 'p² left out'); else out.push('p² left out: under 4 pressures');
    if (tspan >= 5) tryAdd('T', 'T left out'); else out.push(`T left out: ${fx(tspan, 1)} °C of spread, under 5`);
    const f = run(terms);
    if (!f) return null;
    const c = { 0: f.beta[0], p: 0, p2: 0, T: 0 }, s = { p: 0, p2: 0, T: 0 };
    terms.forEach((t, i) => { c[t] = f.beta[i + 1]; s[t] = f.se[i + 1]; });
    const at = (p, T) => c[0] + c.p * (p - p0) + c.p2 * (p - p0) ** 2 + c.T * ((T ?? T0) - T0);
    const raw = { a: c[0] - c.p * p0 + c.p2 * p0 * p0 - c.T * T0, b: c.p - 2 * c.p2 * p0, d: c.p2, cT: c.T };   // a + b·p + d·p² + cT·T
    const my = y.reduce((a, v) => a + v, 0) / n, tss = y.reduce((a, v) => a + (v - my) ** 2, 0);
    return { terms, out, raw, se: s, at, n, r2: tss ? 1 - f.rss / tss : null, rms: Math.sqrt(f.rss / n), mean: my,
      psi: [Math.min(...psis), Math.max(...psis)], temp: [Math.min(...Ts), Math.max(...Ts)], T0 };
  }
  function shapeEq(f, k = 1) {   // "412 − 14.1·p + 0.72·p² + 0.6·T", divided by k (per compressor)
    const sg = (v, d, x) => `${v < 0 ? ' − ' : ' + '}${fx(Math.abs(v) / k, d)}${x}`;
    return `${fx(f.raw.a / k, 0)}${sg(f.raw.b, 2, '·<i>p</i>')}${f.terms.includes('p2') ? sg(f.raw.d, 3, '·<i>p</i>²') : ''}${f.terms.includes('T') ? sg(f.raw.cT, 2, '·<i>T</i>') : ''}`;
  }

  function table(rows, cols, empty) {
    if (!rows.length) return `<div class="muted" style="font-size:13px;margin-top:8px">${empty}</div>`;
    return `<div class="tablewrap"><table class="t"><thead><tr>${cols.map(c => `<th class="${c.n ? 'n' : ''}" data-k="${c.k}">${c.t}</th>`).join('')}</tr></thead>
      <tbody>${rows.slice(0, 3000).map(r => `<tr>${cols.map(c => `<td class="${c.n ? 'n' : ''}">${c.f ? c.f(r) : E(r[c.k] ?? '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      ${rows.length > 3000 ? `<div class="muted" style="font-size:12px">The first 3000 of ${rows.length}.</div>` : ''}`;
  }

  async function mount(el, opt) {
    css();
    el.innerHTML = '<div class="muted">Loading the model…</div>';
    let M;
    try { M = await load(opt); } catch (x) { el.innerHTML = `<div class="muted">The model did not load: ${E(x.message || x)}</div>`; return; }
    let tireList = [];
    try { tireList = (await WX.api('/api/tires')).tires || []; } catch (x) { /* the model's own tires */ }
    const own = M.tires.filter(t => t.tire_l), seen = new Set(own.map(t => +t.tire_l));
    const choices = [...own.map(t => ({ L: +t.tire_l, label: `${t.size || 'Size not set'} · ${+t.tire_l} L · ${t.runs} run${t.runs === 1 ? '' : 's'}` })),
      ...tireList.filter(t => !seen.has(+t.tire_l) && seen.add(+t.tire_l)).map(t => ({ L: +t.tire_l, label: `${t.size} · ${+t.tire_l} L` }))];
    const S = { kind: 'inflate', L: choices.length ? choices[0].L : 140, whole: false, surf: 'fit', sort: { rate: ['psi', 1], cur: ['temp_c', 1] },
      hidden: new Set(), open: new Set() };                        // logs turned off; campaigns opened to their logs
    const campOf = (r) => r.campaign || '';
    const shown = (r) => !S.hidden.has(r.log_id);
    const sysNames = opt.compressor ? [...new Set(M.rates.map(r => r.system))] : [];
    const comp = M.compressor, count = M.count || 1;

    el.innerHTML = `<div class="wxm-bar">
        <div class="wxm-seg" role="group" aria-label="Inflate or deflate"><button aria-pressed="true" data-kind="inflate">Inflate</button><button aria-pressed="false" data-kind="deflate">Deflate</button></div>
        <label class="row" style="gap:6px"><span class="muted" style="font-size:13px">On the tire</span>
          <select data-k="tire" aria-label="The tire the rates are shown for">${choices.map((c, i) => `<option value="${c.L}"${i ? '' : ' selected'}>${E(c.label)}</option>`).join('')}<option value="other">Other volume…</option></select></label>
        <input data-k="L" type="number" min="1" max="2000" step="0.5" placeholder="Litres" aria-label="Tire volume in litres" hidden>
        <div class="wxm-seg" role="group" aria-label="The surface on the rate graph"><button aria-pressed="true" data-surf="fit" title="The shape closest to the points shown (least squares)">Shape</button>${opt.compressor ? '' : '<button aria-pressed="false" data-surf="median" title="The median of each 1 PSI × 5 °C cell">Median</button>'}<button aria-pressed="false" data-surf="off">No surface</button></div>
        <span class="space"></span>${opt.system && comp ? `<div class="wxm-seg" role="group" aria-label="Current of one compressor or the whole system">
          <button aria-pressed="true" data-whole="0">Per compressor</button><button aria-pressed="false" data-whole="1">Whole system ×${count}</button></div>` : ''}</div>
      <div class="wxm-camps" data-k="camps"></div>
      <div class="wxm-grid">
        <div class="wxm-p"><h3>Rate · PSI/min</h3><div class="cap" data-k="rcap"></div><div class="wxm-plot" data-k="rplot"></div>
          <details><summary data-k="rsum">Data</summary><div data-k="rtab"></div></details></div>
        <div class="wxm-p"><h3>Current · A</h3><div class="cap" data-k="ccap"></div><div class="wxm-plot" data-k="cplot"></div>
          <details><summary data-k="csum">Data</summary><div data-k="ctab"></div></details></div>
      </div>
      <div class="wxm-a" data-k="an"></div>
      <div class="wxm-note">One point at each whole PSI a logged run passed, at the unit temperature of that moment; kept in PSI·L/min and shown
        for the tire picked. The surface is the median of each 1 PSI × 5 °C cell, of the points shown.${M.skipped ? ` ${M.skipped} run(s) have no tire volume and are left out: set it with ✎ in Logs.` : ''}
        Model v${M.model_v} · <a href="${opt.system ? `/api/systems/${encodeURIComponent(opt.system)}/model` : `/api/compressors/${encodeURIComponent(opt.compressor)}/model`}" target="_blank" rel="noopener">its data (JSON)</a></div>
      <details class="wxm-f" data-k="fdet"><summary>Formulas <span class="muted">· time, current and Ah from <i>p</i><sub>1</sub> to <i>p</i><sub>2</sub></span></summary><div data-k="fbody"></div></details>`;
    const q = (k) => el.querySelector(`[data-k="${k}"]`);

    let P;
    try { P = await loadPlotly(); } catch (x) { q('rplot').innerHTML = q('cplot').innerHTML = `<div class="wxm-empty">${E(x.message)}</div>`; }

    function drawCamps() {
      const all = M.rates.filter(r => r.kind === S.kind && r.temp != null), camps = new Map();
      for (const r of all) {
        if (!camps.has(campOf(r))) camps.set(campOf(r), new Map());
        const c = camps.get(campOf(r));
        if (!c.has(r.log_id)) c.set(r.log_id, { id: r.log_id, date: r.date, title: r.title, runs: new Set() });
        c.get(r.log_id).runs.add(r.unit + '|' + r.n);
      }
      const names = [...camps.keys()].sort((a, b) => (a === '') - (b === '') || a.localeCompare(b));
      q('camps').innerHTML = !names.length ? '' : '<span class="lbl">Campaigns</span>' + names.map(name => {
        const logs = [...camps.get(name).values()].sort((a, b) => b.id.localeCompare(a.id)), on = logs.filter(l => !S.hidden.has(l.id)).length;
        const runs = logs.reduce((s, l) => s + l.runs.size, 0), open = S.open.has(name);
        return `<div class="wxm-camp${on ? '' : ' off'}" data-camp="${E(name)}">
          <label><input type="checkbox" data-camp-t${on === logs.length ? ' checked' : ''}${on && on < logs.length ? ' data-mixed' : ''}>
            <span>${name ? E(name) : '<i>No campaign</i>'}</span><span class="n">${on < logs.length ? `${on}/` : ''}${logs.length} log${logs.length === 1 ? '' : 's'} · ${runs} run${runs === 1 ? '' : 's'}</span></label>
          <button data-camp-x aria-expanded="${open}">${open ? 'Logs ▾' : 'Logs ▸'}</button>
          ${open ? `<ul>${logs.map(l => `<li><label><input type="checkbox" data-log="${E(l.id)}"${S.hidden.has(l.id) ? '' : ' checked'}>
            <span>${E(l.date || l.id)}${l.title ? ` · ${E(l.title)}` : ''}</span><span class="n">${l.runs.size} run${l.runs.size === 1 ? '' : 's'}</span></label></li>`).join('')}</ul>` : ''}</div>`;
      }).join('');
      q('camps').querySelectorAll('[data-mixed]').forEach(x => { x.indeterminate = true; });
    }
    // the median of each 1 PSI x 5 °C cell, of the points shown (as src/perfmodel.ts grid)
    function cellsOf(pts) {
      const m = {};
      for (const r of pts) { const k = `${Math.round(r.psi)}|${Math.round(r.temp / 5) * 5}`; (m[k] ||= []).push(r.pslm); }
      return Object.entries(m).map(([k, v]) => {
        const [psi, temp] = k.split('|').map(Number), s = v.sort((a, b) => a - b), n = s.length;
        return { psi, temp, pslm: n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2 };
      });
    }

    // ---- the analysis of the logged runs turned on (both kinds)
    const countOf = (sys) => opt.system ? count : ((M.systems || []).find(s => s.id === sys) || {}).count || 1;
    const med = (v) => { if (!v.length) return null; const s = v.slice().sort((a, b) => a - b), n = s.length; return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2; };
    const mmss = (s) => s == null || !isFinite(s) ? '—' : s < 90 ? `${fx(s, 0)} s` : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, '0')} s`;
    function drawAnalysis() {
      const L = S.L, runs = (M.runs || []).filter(r => shown(r) && r.tire_l > 0 && r.flow > 0);
      const real = runs.filter(r => Math.abs(r.p1 - r.p0) >= 1);                 // under 1 PSI: too short to time
      const pslm = (r) => Math.abs(r.p1 - r.p0) / r.flow * 60 * r.tire_l;
      const pts = M.rates.filter(shown);
      if (!real.length) { q('an').innerHTML = '<h3>Analysis</h3><div class="cap">No logged run over 1 PSI in the campaigns turned on.</div>'; return; }
      const per = (v, sys) => v == null ? null : v / countOf(sys);
      const one = new Set(real.map(r => countOf(r.system))).size === 1 ? countOf(real[0].system) : null;   // one compressor count: per compressor shown
      // by pressure: the median of the points at each whole PSI
      const by = {};
      for (const k of ['inflate', 'deflate']) {
        const m = {};
        for (const p of pts) if (p.kind === k) (m[p.psi] ||= []).push(p.pslm);
        by[k] = Object.keys(m).map(Number).sort((a, b) => a - b).map(psi => ({ psi, v: med(m[psi]), n: m[psi].length }));
      }
      // the time on the tire picked over the span measured: a 1 PSI step at a time, at that step's median
      const span = (k) => { const b = by[k].filter(x => x.n >= 2); if (b.length < 2) return null;
        const t = b.slice(1).reduce((s, x, i) => s + 60 * L / ((x.v + b[i].v) / 2) * (x.psi - b[i].psi), 0);
        return { from: k === 'inflate' ? b[0].psi : b[b.length - 1].psi, to: k === 'inflate' ? b[b.length - 1].psi : b[0].psi, t }; };
      const tile = (k, v, s) => `<div class="wxm-tile"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`;
      const inf = real.filter(r => r.kind === 'inflate'), def = real.filter(r => r.kind === 'deflate');
      const mi = med(inf.map(pslm)), md = med(def.map(pslm)), si = span('inflate'), sd = span('deflate');
      const temps = real.map(r => r.temp).filter(t => t != null);
      // temperature: inflate PSI·L/min against °C at the same pressures (a straight line through the points, with its standard error)
      const tp = pts.filter(p => p.kind === 'inflate' && p.temp != null);
      let tline = '';
      if (tp.length > 5) {
        const byP = {}; for (const p of tp) (byP[p.psi] ||= []).push(p);
        const xs = [], ys = [];                                                    // each point against its pressure's mean: pressure out of it
        for (const g of Object.values(byP)) if (g.length > 1) { const mx = g.reduce((s, p) => s + p.temp, 0) / g.length, my = g.reduce((s, p) => s + p.pslm, 0) / g.length;
          for (const p of g) { xs.push(p.temp - mx); ys.push(p.pslm - my); } }
        const sxx = xs.reduce((s, x) => s + x * x, 0);
        if (xs.length > 5 && sxx > 0) {
          const b = xs.reduce((s, x, i) => s + x * ys[i], 0) / sxx, res = ys.reduce((s, y, i) => s + (y - b * xs[i]) ** 2, 0), se = Math.sqrt(res / (xs.length - 1) / sxx);
          tline = `<h4>Temperature</h4><div class="cap" style="font-size:13px;color:var(--text)">Inflate: <b>${b >= 0 ? '+' : '−'}${fx(Math.abs(b), 1)} ± ${fx(se, 1)} PSI·L/min per °C</b>
            (${xs.length} points at the same pressures, ${fx(Math.min(...temps), 0)}–${fx(Math.max(...temps), 0)} °C) ·
            ${Math.abs(b) >= 2 * se ? `real: ${fx(Math.abs(b) * 10 / (mi || 1) * 100, 0)} % ${b > 0 ? 'faster' : 'slower'} per 10 °C at the median rate` : 'within its noise: no clear effect yet'}.</div>`;
        }
      }
      const camps = [...new Set(real.map(r => r.campaign))].sort();
      const row = (name, R) => { const a = R.filter(r => r.kind === 'inflate'), d = R.filter(r => r.kind === 'deflate'), T = R.map(r => r.temp).filter(t => t != null);
        const ma = med(a.map(pslm)), mdd = med(d.map(pslm));
        return `<tr><td>${name}</td><td class="n">${new Set(R.map(r => r.log_id)).size}</td><td class="n">${a.length}</td><td class="n">${d.length}</td>
          <td class="n">${T.length ? `${fx(Math.min(...T), 0)}–${fx(Math.max(...T), 0)}` : '—'}</td>
          <td class="n"><b>${fx(ma, 0)}</b></td><td class="n">${one ? fx(per(ma, R[0].system), 0) : ''}</td><td class="n">${fx(ma / L, 2)}</td>
          <td class="n"><b>${fx(mdd, 0)}</b></td><td class="n">${one ? fx(per(mdd, R[0].system), 0) : ''}</td><td class="n">${fx(mdd / L, 1)}</td></tr>`; };
      const psis = [...new Set([...by.inflate, ...by.deflate].map(x => x.psi))].sort((a, b) => a - b);
      const cell = (k, p) => { const x = by[k].find(x => x.psi === p); return !x ? '<td class="n">—</td><td class="n"></td><td class="n"></td><td class="n"></td>'
        : `<td class="n"><b>${fx(x.v, 0)}</b></td><td class="n">${one ? fx(x.v / one, 0) : ''}</td><td class="n">${fx(x.v / L, 2)}</td><td class="n muted">${x.n}</td>`; };
      const long = real.filter(r => Math.abs(r.p1 - r.p0) >= 7).sort((a, b) => a.kind.localeCompare(b.kind) || a.log_id.localeCompare(b.log_id));
      const pc = one ? `per compressor (÷${one})` : '';
      q('an').innerHTML = `<h3>Analysis · the logged runs turned on</h3>
        <div class="cap">${real.length} runs over 1 PSI (${inf.length} inflates, ${def.length} deflates) in ${new Set(real.map(r => r.log_id)).size} logs · ${camps.length} campaign${camps.length === 1 ? '' : 's'}
          · logged on ${[...new Set(real.map(r => +r.tire_l))].join(', ')} L · times and PSI/min on the ${L} L tire picked${runs.length > real.length ? ` · ${runs.length - real.length} runs under 1 PSI left out` : ''}</div>
        <div class="wxm-tiles">
          ${tile('Inflate · median', `${fx(mi, 0)} <small style="font-size:13px">PSI·L/min</small>`, `${one ? `${fx(mi / one, 0)} per compressor · ` : ''}${fx(mi / L, 2)} PSI/min on ${L} L`)}
          ${tile('Deflate · median', `${fx(md, 0)} <small style="font-size:13px">PSI·L/min</small>`, `${fx(md / L, 1)} PSI/min on ${L} L`)}
          ${si ? tile(`Inflate ${si.from} → ${si.to} PSI`, mmss(si.t), `on ${L} L, from the medians by pressure`) : ''}
          ${sd ? tile(`Deflate ${sd.from} → ${sd.to} PSI`, mmss(sd.t), `on ${L} L, from the medians by pressure`) : ''}
        </div>
        <h4>By campaign</h4>
        <div class="tablewrap"><table class="t"><thead><tr><th>Campaign</th><th class="n">Logs</th><th class="n">Inflates</th><th class="n">Deflates</th><th class="n">°C</th>
          <th class="n">Inflate PSI·L/min</th><th class="n">${pc}</th><th class="n">PSI/min on ${L} L</th><th class="n">Deflate PSI·L/min</th><th class="n">${pc}</th><th class="n">PSI/min on ${L} L</th></tr></thead>
          <tbody>${camps.map(c => row(c ? E(c) : '<i>No campaign</i>', real.filter(r => r.campaign === c))).join('')}${camps.length > 1 ? row('<b>All turned on</b>', real) : ''}</tbody></table></div>
        <div class="cap">A run's rate: its pressure change over its flow time × the volume it was logged on; the median of the runs.</div>
        <h4>By pressure · median of the points at each PSI</h4>
        <div class="tablewrap"><table class="t"><thead><tr><th class="n">PSI</th><th class="n">Inflate PSI·L/min</th><th class="n">${pc}</th><th class="n">PSI/min on ${L} L</th><th class="n">n</th>
          <th class="n">Deflate PSI·L/min</th><th class="n">${pc}</th><th class="n">PSI/min on ${L} L</th><th class="n">n</th></tr></thead>
          <tbody>${psis.map(p => `<tr><td class="n">${p}</td>${cell('inflate', p)}${cell('deflate', p)}</tr>`).join('')}</tbody></table></div>
        ${long.length ? `<h4>Runs over 7 PSI · as logged</h4><div class="tablewrap"><table class="t"><thead><tr><th>Log</th><th>Campaign</th><th></th><th class="n">PSI</th><th class="n">Time</th><th class="n">On</th><th class="n">°C</th><th class="n">PSI·L/min</th></tr></thead>
          <tbody>${long.map(r => `<tr><td><a href="/log.html?id=${encodeURIComponent(r.log_id)}">${E(r.title || r.log_id)}</a></td><td>${E(r.campaign || '—')}</td><td>${r.kind === 'inflate' ? 'Inflate' : 'Deflate'}</td>
            <td class="n">${fx(r.p0)} → ${fx(r.p1)}</td><td class="n"><b>${mmss(r.flow)}</b></td><td class="n">${+r.tire_l} L</td><td class="n">${fx(r.temp)}${r.temp1 != null ? `–${fx(r.temp1)}` : ''}</td><td class="n">${fx(pslm(r), 0)}</td></tr>`).join('')}</tbody></table></div>` : ''}
        ${shapes()}
        ${tline}`;
    }
    // the shape of each kind (and each system on a compressor), and the logs farthest from it
    function shapes() {
      const L = S.L, groups = opt.compressor ? sysNames : [M.system];
      let h = `<h4>The shape · the surface closest to the points shown</h4>
        <div class="cap" style="font-size:13px;color:var(--text);max-width:90ch">Least squares on <i>R</i> = <i>a</i> + <i>b</i>·<i>p</i>, with <i>p</i>² and <i>T</i> added only where the points carry them
          (over 2 standard errors; <i>T</i> only with 5 °C of spread or more). <i>R</i> in PSI·L/min, <i>p</i> in PSI, <i>T</i> the unit °C; PSI/min on a tire = <i>R</i> / its litres.
          A deflate is close to a straight line rising with pressure (the air leaves through a fixed opening, pushed by the tire);
          an inflate falls as the pressure the compressors push against rises. Logs that sit off the shape show how much one day differs from the next.</div>`;
      for (const sys of groups) for (const k of ['inflate', 'deflate']) {
        const g = M.rates.filter(r => shown(r) && r.kind === k && r.system === sys), f = fitShape(g), n = countOf(sys);
        if (!f) { h += `<p class="cap">${opt.compressor ? E(sys) + ' · ' : ''}${k === 'inflate' ? 'Inflate' : 'Deflate'}: too few points for a shape.</p>`; continue; }
        const byLog = {};
        for (const r of g) if (r.temp != null) (byLog[r.log_id] ||= { r, v: [] }).v.push(r.pslm / f.at(r.psi, r.temp) - 1);
        const logs = Object.values(byLog).map(x => ({ ...x, m: x.v.reduce((s, v) => s + v, 0) / x.v.length })).sort((a, b) => Math.abs(b.m) - Math.abs(a.m));
        const within = logs.filter(x => Math.abs(x.m) <= 0.1).length;
        h += `<div class="wxm-f" style="padding:10px 16px;margin-top:10px"><b>${opt.compressor ? E(sys) + ' · ' : ''}${k === 'inflate' ? 'Inflate' : 'Deflate'}</b>
          <div class="wxm-eq"><i>R</i> = ${shapeEq(f)} &nbsp;&nbsp;[PSI·L/min, the system]${n > 1 ? `<br><i>R</i><sub>1</sub> = ${shapeEq(f, n)} &nbsp;&nbsp;[one compressor, ÷${n}]` : ''}</div>
          <div class="cap" style="font-size:12.5px">R² <b>${fx(f.r2, 2)}</b> · typical miss ±${fx(f.rms, 0)} PSI·L/min (${fx(f.rms / f.mean * 100, 0)} % of the mean) · ${f.n} points ·
            measured ${fx(f.psi[0], 0)}–${fx(f.psi[1], 0)} PSI, ${fx(f.temp[0], 0)}–${fx(f.temp[1], 0)} °C · at ${fx(f.psi[0], 0)} PSI ${fx(f.at(f.psi[0]) / L, 2)}, at ${fx(f.psi[1], 0)} PSI ${fx(f.at(f.psi[1]) / L, 2)} PSI/min on ${L} L
            ${f.out.length ? `<br>${f.out.join(' · ')}` : ''}<br>${within} of ${logs.length} logs sit within ±10 % of the shape on average.</div>
          <div class="tablewrap" style="max-height:220px;margin-top:6px"><table class="t"><thead><tr><th>Farthest logs</th><th>Campaign</th><th class="n">Points</th><th class="n">Off the shape</th></tr></thead>
            <tbody>${logs.slice(0, 5).map(x => `<tr><td><a href="/log.html?id=${encodeURIComponent(x.r.log_id)}">${E(x.r.title || x.r.log_id)}</a></td><td>${E(x.r.campaign || '—')}</td>
              <td class="n">${x.v.length}</td><td class="n"><b>${x.m >= 0 ? '+' : '−'}${fx(Math.abs(x.m) * 100, 0)} %</b></td></tr>`).join('')}</tbody></table></div></div>`;
      }
      return h;
    }

    function drawRate() {
      drawCamps(); drawAnalysis();
      const kindPts = M.rates.filter(r => r.kind === S.kind && r.temp != null), pts = kindPts.filter(shown);
      const L = S.L;
      q('rcap').textContent = `${pts.length} points from ${new Set(pts.map(r => r.log_id + r.unit + r.n)).size} runs · on a ${L} L tire`
        + (pts.length < kindPts.length ? ` · ${kindPts.length - pts.length} points hidden` : '');
      const rows = pts.map(r => ({ ...r, rate: r.pslm / L }));
      const [sk, sd] = S.sort.rate;
      rows.sort((a, b) => ((a[sk] ?? 0) > (b[sk] ?? 0) ? 1 : (a[sk] ?? 0) < (b[sk] ?? 0) ? -1 : 0) * sd);
      q('rsum').textContent = `Data · ${rows.length} points`;
      q('rtab').innerHTML = table(rows, [
        { k: 'psi', t: 'PSI', n: 1 }, { k: 'temp', t: '°C', n: 1, f: r => fx(r.temp) }, { k: 'rate', t: 'PSI/min', n: 1, f: r => `<b>${fx(r.rate, 2)}</b>` },
        { k: 'pslm', t: 'PSI·L/min', n: 1, f: r => fx(r.pslm, 0) }, { k: 'tire_l', t: 'Logged on', n: 1, f: r => `${E(r.tire || '')} ${+r.tire_l} L` },
        { k: 'campaign', t: 'Campaign', f: r => E(r.campaign || '—') },
        ...(opt.compressor ? [{ k: 'system', t: 'System' }] : []),
        { k: 'log_id', t: 'Log', f: r => `<a href="/log.html?id=${encodeURIComponent(r.log_id)}">${E(r.date || r.log_id)}</a> · ${E(r.unit)}` },
      ], 'No logged run on a tire with a volume yet.');
      if (!P) return;
      if (!pts.length) { P.purge(q('rplot')); q('rplot').innerHTML = `<div class="wxm-empty">${kindPts.length ? 'Every campaign is turned off.' : `No ${S.kind} logged on a tire with a volume yet.`}</div>`; return; }
      const T = theme(), traces = [];
      const groups = opt.compressor ? sysNames.map((s, i) => [s, pts.filter(r => r.system === s), PAL[i % PAL.length]]) : [[M.system, pts, null]];
      for (const [name, g, col] of groups) {
        const sh = S.surf === 'fit' ? fitShape(g) : null;
        traces.push({ type: 'scatter3d', mode: 'markers', name,
          x: g.map(r => r.psi), y: g.map(r => r.temp), z: g.map(r => r.pslm / L),
          customdata: g.map(r => [fx(r.pslm, 0), `${r.date || ''} · ${r.unit}${r.campaign ? ` · ${r.campaign}` : ''}`, r.log_id, r.system,
            sh && r.temp != null ? `<br>shape ${fx(sh.at(r.psi, r.temp) / L, 2)} · off by ${fx((r.pslm / sh.at(r.psi, r.temp) - 1) * 100, 0)} %` : '']),
          hovertemplate: `%{x} PSI · %{y:.1f} °C<br><b>%{z:.2f} PSI/min</b>%{customdata[4]}<br>%{customdata[0]} PSI·L/min${opt.compressor ? ' · %{customdata[3]}' : ''}<br>%{customdata[1]}<extra></extra>`,
          marker: col ? { size: 3, color: col, opacity: 0.85 } : { size: 3, color: g.map(r => r.temp), colorscale: 'Turbo', opacity: 0.85, showscale: false } });
        if (sh) {                                                           // over the range measured only
          const xs = [], ys = [];
          for (let i = 0; i <= 16; i++) xs.push(+(sh.psi[0] + (sh.psi[1] - sh.psi[0]) * i / 16).toFixed(2));
          for (let i = 0; i <= 6; i++) ys.push(+(sh.temp[0] + (sh.temp[1] - sh.temp[0]) * i / 6).toFixed(1));
          traces.push({ type: 'surface', name: `Shape${opt.compressor ? ' · ' + name : ''}`, x: xs, y: ys, z: ys.map(t => xs.map(p => Math.max(0, sh.at(p, t)) / L)),
            opacity: 0.5, showscale: false, colorscale: col ? [[0, col], [1, col]] : 'Teal',
            hovertemplate: `%{x:.1f} PSI · %{y:.1f} °C<br>shape %{z:.2f} PSI/min<extra></extra>` });
        }
      }
      const cells = S.surf === 'median' ? cellsOf(pts) : [];
      const xs = [...new Set(cells.map(c => c.psi))].sort((a, b) => a - b), ys = [...new Set(cells.map(c => c.temp))].sort((a, b) => a - b);
      if (!opt.compressor && xs.length > 1 && ys.length > 1) {
        const z = ys.map(t => xs.map(p => { const c = cells.find(c => c.psi === p && c.temp === t); return c ? c.pslm / L : null; }));
        traces.push({ type: 'surface', name: 'Median', x: xs, y: ys, z, opacity: 0.55, showscale: false, colorscale: 'Teal', hovertemplate: '%{x} PSI · %{y} °C<br>median %{z:.2f} PSI/min<extra></extra>' });
      }
      P.react(q('rplot'), traces, {
        margin: { l: 0, r: 0, t: 0, b: 0 }, paper_bgcolor: 'rgba(0,0,0,0)', font: { color: T.text, size: 11 }, showlegend: !!opt.compressor,
        legend: { orientation: 'h', y: 1 }, hoverlabel: { bgcolor: T.menu, font: { color: T.text } },
        scene: { xaxis: T.ax('PSI'), yaxis: T.ax('°C'), zaxis: T.ax('PSI/min'), camera: { eye: { x: 1.6, y: -1.6, z: 0.9 } } },
      }, { displaylogo: false, responsive: true, modeBarButtonsToRemove: ['toImage'] });
      q('rplot').removeAllListeners && q('rplot').removeAllListeners('plotly_click');
      q('rplot').on && q('rplot').on('plotly_click', (e) => { const d = e.points && e.points[0] && e.points[0].customdata; if (d && d[2]) window.open('/log.html?id=' + encodeURIComponent(d[2]), '_blank', 'noopener'); });
    }

    function drawCurrent() {
      const k = S.whole ? count : 1, pts = M.current.map(c => ({ ...c, peak: c.peak_a == null ? null : c.peak_a * k, cont: c.cont_a == null ? null : c.cont_a * k }));
      const link = M.compressor_page ? `/eng.html?id=${M.compressor_page}` : '/engineering.html';
      q('ccap').innerHTML = !comp && opt.system ? 'No compressor set for this system yet.'
        : `${pts.length} test points · ${E(comp || opt.compressor)}${S.whole ? ` × ${count} (the whole system)` : ' (one compressor)'} · <a href="${link}">its page</a>`;
      const [sk, sd] = S.sort.cur;
      const rows = pts.slice().sort((a, b) => ((a[sk] ?? 0) > (b[sk] ?? 0) ? 1 : (a[sk] ?? 0) < (b[sk] ?? 0) ? -1 : 0) * sd);
      q('csum').textContent = `Data · ${rows.length} points`;
      q('ctab').innerHTML = table(rows, [{ k: 'psi', t: 'PSI', n: 1 }, { k: 'temp_c', t: '°C', n: 1 },
        { k: 'peak', t: 'Peak A', n: 1, f: r => `<b>${fx(r.peak, 2)}</b>` }, { k: 'cont', t: 'Continuous A', n: 1, f: r => fx(r.cont, 2) }],
        `No current measured yet: add it on <a href="${link}">the compressor's page</a>.`);
      if (!P) return;
      if (!pts.length) { P.purge(q('cplot')); q('cplot').innerHTML = `<div class="wxm-empty"><div>No current measured for ${E(comp || opt.compressor || 'its compressor')} yet.<br><a href="${link}">Add it on its page</a></div></div>`; return; }
      const T = theme(), temps = [...new Set(pts.map(c => c.temp_c))].sort((a, b) => a - b), traces = [];
      temps.forEach((t, i) => {
        const g = pts.filter(c => c.temp_c === t).sort((a, b) => a.psi - b.psi), col = PAL[i % PAL.length];
        for (const [key, name, dash] of [['peak', 'Peak', 'solid'], ['cont', 'Continuous', 'dash']]) {
          const h = g.filter(c => c[key] != null);
          if (h.length) traces.push({ type: 'scatter3d', mode: h.length > 1 ? 'lines+markers' : 'markers', name: `${name} · ${t} °C`, legendgroup: String(t),
            x: h.map(c => c.psi), y: h.map(c => c.temp_c), z: h.map(c => c[key]),
            line: { color: col, width: 4, dash }, marker: { size: key === 'peak' ? 4 : 3, color: col, symbol: key === 'peak' ? 'circle' : 'diamond' },
            hovertemplate: `%{x} PSI · %{y} °C<br><b>${name} %{z:.2f} A</b><extra></extra>` });
        }
      });
      // the fit (src/eng.ts currentFit), as a surface each: past the points measured too (30 PSI and 10 °C each side)
      const FT = M.current_fit;
      if (FT && FT.psi) {
        const ps = [], ts = [], p0 = Math.max(0, FT.psi[0] - 30), p1 = FT.psi[1] + 30;
        for (let i = 0; i <= 12; i++) ps.push(Math.round(p0 + (p1 - p0) * i / 12));
        const t0 = Math.min(...temps) - 10, t1 = Math.max(...temps) + 10;
        for (let i = 0; i <= 6; i++) ts.push(Math.round(t0 + (t1 - t0) * i / 6));
        for (const [key, name, cs] of [['peak', 'Peak fit', 'Oranges'], ['cont', 'Continuous fit', 'Blues']]) {
          const f = FT[key];
          if (!f) continue;
          traces.push({ type: 'surface', name, x: ps, y: ts, opacity: 0.35, showscale: false, colorscale: cs,
            z: ts.map(t => ps.map(p => k * Math.max(0, f.a + f.b * p + (f.c || 0) * t))),
            hovertemplate: `%{x} PSI · %{y} °C<br>${name} %{z:.2f} A<extra></extra>` });
        }
      }
      P.react(q('cplot'), traces, {
        margin: { l: 0, r: 0, t: 0, b: 0 }, paper_bgcolor: 'rgba(0,0,0,0)', font: { color: T.text, size: 11 }, showlegend: true,
        legend: { orientation: 'h', y: 1, font: { size: 10 } }, hoverlabel: { bgcolor: T.menu, font: { color: T.text } },
        scene: { xaxis: T.ax('PSI'), yaxis: T.ax('°C'), zaxis: T.ax('A'), camera: { eye: { x: 1.6, y: -1.6, z: 0.9 } } },
      }, { displaylogo: false, responsive: true, modeBarButtonsToRemove: ['toImage'] });
    }

    q('camps').addEventListener('change', (e) => {
      const x = e.target, card = x.closest('[data-camp]');
      if (!card) return;
      if (x.dataset.log) { if (x.checked) S.hidden.delete(x.dataset.log); else S.hidden.add(x.dataset.log); }
      else if (x.hasAttribute('data-camp-t')) {
        const ids = new Set(M.rates.filter(r => campOf(r) === card.dataset.camp).map(r => r.log_id));
        ids.forEach(id => { if (x.checked) S.hidden.delete(id); else S.hidden.add(id); });
      }
      drawRate();
    });
    q('camps').addEventListener('click', (e) => {
      const b = e.target.closest('[data-camp-x]');
      if (!b) return;
      const n = b.closest('[data-camp]').dataset.camp;
      if (S.open.has(n)) S.open.delete(n); else S.open.add(n);
      drawCamps();
    });
    el.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-kind],button[data-whole],button[data-surf],th[data-k]');
      if (!b) return;
      if (b.dataset.surf) { S.surf = b.dataset.surf; el.querySelectorAll('[data-surf]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); drawRate(); return; }
      if (b.dataset.kind) { S.kind = b.dataset.kind; el.querySelectorAll('[data-kind]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); drawRate(); }
      else if (b.dataset.whole) { S.whole = b.dataset.whole === '1'; el.querySelectorAll('[data-whole]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); drawCurrent(); }
      else {
        const which = b.closest('[data-k="rtab"]') ? 'rate' : 'cur', s = S.sort[which];
        S.sort[which] = [b.dataset.k, s[0] === b.dataset.k ? -s[1] : 1];
        which === 'rate' ? drawRate() : drawCurrent();
      }
    });
    q('tire').onchange = () => {
      const v = q('tire').value;
      q('L').hidden = v !== 'other';
      if (v === 'other') { q('L').focus(); return; }
      S.L = +v; drawRate();
    };
    q('L').oninput = () => { const L = +q('L').value; if (L >= 1 && L <= 2000) { S.L = L; drawRate(); } };
    drawRate(); drawCurrent();
    q('fdet').addEventListener('toggle', () => { if (q('fdet').open && !q('fbody').dataset.done) { q('fbody').dataset.done = '1'; formulas(); } });

    // The Test Planner's formulas (js/plan_engine.js step), with this system's numbers in them
    async function formulas() {
      q('fbody').innerHTML = '<p class="muted">Loading the maps…</p>';
      let RATES = null;
      try { const r = await fetch('/api/blob/perf/rates.json'); RATES = r.ok ? await r.json() : null; } catch (x) { /* no maps */ }
      const maps = opt.system && RATES && RATES.systems ? RATES.systems[opt.system] : null;
      const N = opt.system ? count : 1, FT = M.current_fit, sg = (v, d) => `${v < 0 ? '−' : '+'} <span class="num">${fx(Math.abs(v), d)}</span>`;
      const iEq = (f) => !f ? '<span class="muted">no current measured yet</span>'
        : `<span class="num">${fx(f.a, 2)}</span> ${sg(f.b, 4)}·<i>p</i>${f.form === 'psi_temp' ? ` ${sg(f.c, 4)}·<i>T</i>` : ''}`;
      const mapTable = (m, name) => !m || !m.kp ? `<p class="muted">No ${name} map for this system yet.</p>` : `
        <div class="tablewrap" style="max-height:none"><table class="t"><thead><tr><th>${name}</th>${m.kp.map(k => `<th class="n">${fx(k, 1)} PSI</th>`).join('')}</tr></thead>
        <tbody><tr><td><i>R</i> [PSI·L/min]</td>${m.kr.map(r => `<td class="n">${fx(r, 0)}</td>`).join('')}</tr>
        <tr><td>on ${S.L} L [PSI/min]</td>${m.kr.map(r => `<td class="n">${fx(r / S.L, 2)}</td>`).join('')}</tr></tbody></table></div>
        <p class="muted" style="font-size:12px"><i>c</i> = ${fx(m.c || 0, 2)} PSI·L/min per °C from <i>T</i><sub>ref</sub> = ${fx(m.t_ref, 1)} °C ·
          past the ends the slope is ${fx(m.b_out || 0, 2)} per PSI · <i>t</i><sub>resp</sub> = ${fx(m.resp_s || 0, 1)} s ·
          measured ${m.span ? `${fx(m.span[0], 1)}–${fx(m.span[1], 1)}` : `${fx(m.kp[0], 1)}–${fx(m.kp[m.kp.length - 1], 1)}`} PSI</p>`;
      q('fbody').innerHTML = `
        <p>These are the formulas the Test Planner runs (the same code), with this ${opt.system ? 'system' : 'compressor'}'s numbers filled in where the Data Center has them.</p>
        <h4>What goes in</h4>
        <ul><li><i>p</i><sub>1</sub>, <i>p</i><sub>2</sub>: start and end pressure [PSI, gauge] · <i>T</i>: unit temperature [°C] · <i>V</i>: tire volume [L]</li>
          <li><i>R</i>(<i>p</i>, <i>T</i>): the system's rate [PSI·L/min], from its measured map · <i>N</i>: compressors in the system${opt.system ? ` (<b>${N}</b> here)` : ''}</li>
          <li><i>I</i>(<i>p</i>, <i>T</i>): one compressor's current [A], from its fit in Engineering</li></ul>

        <h4>1 · The rate on a tire</h4>
        <div class="wxm-eq"><i>R</i>(<i>p</i>, <i>T</i>) = <i>R</i><sub>map</sub>(<i>p</i>) + <i>c</i>·(<i>T</i> − <i>T</i><sub>ref</sub>) &nbsp;&nbsp;[PSI·L/min]
          &nbsp;&nbsp;&nbsp;&nbsp; <i>dp</i>/<i>dt</i> = <i>R</i>(<i>p</i>, <i>T</i>) / <i>V</i> &nbsp;&nbsp;[PSI/min]</div>
        <p>The rate is kept per system, not per tire: <i>R</i> is close to the compressors' free-air flow × 14.7 PSI, so it does not
          depend on the tire. Divided by the tire's volume it gives the PSI/min on that tire. <i>R</i><sub>map</sub> is a straight line between
          the map's knots; <i>c</i> moves it with temperature.</p>
        ${opt.system ? mapTable(maps && maps.inflate, 'Inflate') + mapTable(maps && maps.deflate, 'Deflate') : '<p class="muted">Each system on this compressor has its own map: open the system to see it.</p>'}

        <h4>2 · Time from <i>p</i><sub>1</sub> to <i>p</i><sub>2</sub></h4>
        <div class="wxm-eq"><i>t</i> = <i>t</i><sub>resp</sub> + <i>V</i> · ∫<sub><i>p</i><sub>1</sub></sub><sup><i>p</i><sub>2</sub></sup> <i>dp</i> / <i>R</i>(<i>p</i>, <i>T</i>)</div>
        <p>From <i>dt</i> = <i>V</i>·<i>dp</i> / <i>R</i>. The way is cut at the map's knots; on each piece from <i>p</i><sub>a</sub> to <i>p</i><sub>b</sub>
          <i>R</i> is a straight line from <i>R</i><sub>a</sub> to <i>R</i><sub>b</sub>, so the integral is exact:</p>
        <div class="wxm-eq"><i>t</i><sub>piece</sub> = 60 · <i>V</i> · (<i>p</i><sub>b</sub> − <i>p</i><sub>a</sub>) / (<i>R</i><sub>b</sub> − <i>R</i><sub>a</sub>) · ln(<i>R</i><sub>b</sub> / <i>R</i><sub>a</sub>) &nbsp;&nbsp;[s]
          &nbsp;&nbsp;&nbsp;&nbsp; and when <i>R</i><sub>a</sub> = <i>R</i><sub>b</sub>: &nbsp; 60 · <i>V</i> · (<i>p</i><sub>b</sub> − <i>p</i><sub>a</sub>) / <i>R</i><sub>a</sub></div>
        <p><i>t</i><sub>resp</sub> is the system's response time before the air starts to flow. A deflate is the same with the deflate map,
          <i>p</i><sub>2</sub> &lt; <i>p</i><sub>1</sub>. If the rate reaches 0 on the way, there is no time: the system cannot get there.</p>

        <h4>3 · Current at a pressure</h4>
        <div class="wxm-eq"><i>I</i><sub>cont</sub>(<i>p</i>, <i>T</i>) = <i>N</i> · ( ${iEq(FT && FT.cont)} ) &nbsp;&nbsp;[A]</div>
        <div class="wxm-eq"><i>I</i><sub>peak</sub>(<i>p</i>, <i>T</i>) = <i>N</i> · ( ${iEq(FT && FT.peak)} ) &nbsp;&nbsp;[A]</div>
        <p>A straight-line fit of the points measured on ${E(comp || opt.compressor || 'the compressor')}${FT && FT.psi ? `, over ${fx(FT.psi[0], 0)}–${fx(FT.psi[1], 0)} PSI` : ''}${FT && FT.cont && FT.cont.r2 != null ? ` (continuous R² ${fx(FT.cont.r2, 3)})` : ''}.
          Past those points it is an extrapolation. The peak of an inflate is <i>I</i><sub>peak</sub> at <i>p</i><sub>2</sub>, the highest pressure;
          use it for fuses, wiring and the BMS limit.</p>

        <h4>4 · Ah from <i>p</i><sub>1</sub> to <i>p</i><sub>2</sub></h4>
        <div class="wxm-eq">Ah = ∫ <i>I</i><sub>cont</sub> <i>dt</i> / 3600 = <i>N</i> / 3600 · [ <i>t</i><sub>resp</sub>·<i>I</i>(<i>p</i><sub>1</sub>) + Σ<sub>pieces</sub> <i>t</i><sub>piece</sub>·<i>I</i>((<i>p</i><sub>a</sub> + <i>p</i><sub>b</sub>)/2) ]</div>
        <p>Each piece of time from step 2 is charged at the continuous current of its middle pressure, and the response time at the start
          pressure. With the current a straight line in pressure this is very close to the exact integral
          <i>N</i>·<i>V</i>/60 · ∫ <i>I</i>/<i>R</i> <i>dp</i> [Ah]. For Wh, multiply by the pack voltage.</p>

        <h4>How these formulas were designed</h4>
        <p><b>Start from the physics.</b> At a fixed volume and temperature, the pressure in a tire rises in step with the air pushed into it
          (ideal gas). A compressor delivering <i>Q</i> litres of free air a minute raises a <i>V</i> litre tire by
          <i>dp</i>/<i>dt</i> = 14.7·<i>Q</i>/<i>V</i> PSI/min. So <i>R</i> = (PSI/min) × <i>V</i> belongs to the system, not the tire. That is why every
          logged run is stored in PSI·L/min: runs on different tires land on one map, and any tire is read off it by dividing by its volume.</p>
        <p><b>Let the logs give the shape, not a guess.</b> <i>Q</i> falls as the pressure rises, and how it falls depends on the compressor,
          hoses and valves. So no curve is assumed. The logged runs are cut into pressure steps. Each step becomes one knot: the median pressure
          and the median rate of every run that passed it. Medians, so one odd run does not pull the map. Between knots the rate is a
          straight line.</p>
        <p><b>Temperature only when the data shows it.</b> Each run's distance from the map is set against its unit temperature, one point a run.
          A straight line through those gives <i>c</i>, per °C from <i>T</i><sub>ref</sub> (the runs' median temperature). It is used only when
          it is at least 2 standard errors from 0 and there are 5 or more runs over 2 °C or more; otherwise <i>c</i> = 0. With <i>c</i> in, the
          knots are worked out again at <i>T</i><sub>ref</sub>.</p>
        <p><b>Past the measured pressures, only a clear slope.</b> Beyond the end knots the map goes on with the slope of a straight line through
          the knots (weighted by runs), only when there are 5 or more knots and the slope is 2 standard errors from 0. Otherwise the end
          rate is held flat.</p>
        <p><b>Integrate exactly, not in small time steps.</b> With <i>R</i> a straight line on each piece, ∫ <i>dp</i>/<i>R</i> has a closed form,
          the logarithm in step 2. The time is exact for the map, however long the step, and the Python tool (perf_tool.py) and this page give
          the same seconds (perf_verify.py checks them against each other). <i>t</i><sub>resp</sub> is the median time from the command to the
          air flowing, over the system's runs.</p>
        <p><b>Current: as simple as the points allow.</b> Compressor current rises close to straight with the pressure it pushes against, so
          <i>I</i> is a least-squares plane <i>a</i> + <i>b</i>·<i>p</i> + <i>c</i>·<i>T</i>. With points at one temperature only it is a line in <i>p</i>,
          and with a single point a constant. Peak and continuous are fitted separately. A straight line keeps the extrapolation past the
          measured pressures sane, where a higher-order curve would bend away.</p>
        <p><b>Ah reuses the time pieces.</b> Charge is current × time. The time is already cut into pieces, so each piece is charged at the
          current of its middle pressure. With <i>I</i> straight in <i>p</i> and pieces a few PSI wide this is within a fraction of a percent of the
          exact integral.</p>

        <h4>What it leaves out</h4>
        <ul><li><i>T</i> is one number for the whole inflate; the unit warms as it works, so a long inflate reads a little optimistic.</li>
          <li>The tire's volume is taken as fixed and its air at constant temperature.</li>
          <li>Hoses and valves are already in <i>R</i>, since it is measured on the whole system.</li></ul>`;
    }
  }

  window.WXModel = { load, mount };
})();
