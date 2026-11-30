/* perfmodel.js - Performance analysis: the rate and current models of a system, or of every system on a compressor
   (GET /api/systems/<id>/model, /api/compressors/<name>/model; src/perfmodel.ts).

     WXModel.load(opt)        the model: opt {system} | {compressor}
     WXModel.mount(el, opt)   the window: Inflate / Deflate, a tire picker, two turnable 3D graphs (Plotly, loaded from
                              cdnjs the first time) and their data tables

   Rates are kept in PSI*L/min, one point per whole PSI a logged run passed, at the temperature of that moment; the
   graph shows PSI/min on the tire picked (PSI*L/min / its volume). Current: the compressor's points from Engineering >
   Compressors; on a system, "Whole system" multiplies them by its compressor count.
   Campaigns: a chip per campaign turns its logs' points on and off; "Logs" opens each campaign's logs to toggle one by one.
   The median surface is worked out here from the points shown (same 1 PSI x 5 °C cells as src/perfmodel.ts grid). */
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
.wxm-camp li label { font-size: 12px; }`;
    document.head.appendChild(s);
  }

  function theme() {
    const c = getComputedStyle(document.documentElement), v = (k, d) => (c.getPropertyValue(k) || d).trim();
    const ax = (t) => ({ title: { text: t, font: { size: 11, color: v('--muted', '#888') } }, color: v('--muted', '#888'),
      gridcolor: v('--line-2', 'rgba(0,0,0,.15)'), zerolinecolor: v('--line-2', 'rgba(0,0,0,.15)'), backgroundcolor: 'rgba(0,0,0,0)', showbackground: false, tickfont: { size: 10 } });
    return { text: v('--text', '#222'), ax, menu: v('--menu', '#fff') };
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
    const S = { kind: 'inflate', L: choices.length ? choices[0].L : 140, whole: false, sort: { rate: ['psi', 1], cur: ['temp_c', 1] },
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
        <span class="space"></span>${opt.system && comp ? `<div class="wxm-seg" role="group" aria-label="Current of one compressor or the whole system">
          <button aria-pressed="true" data-whole="0">Per compressor</button><button aria-pressed="false" data-whole="1">Whole system ×${count}</button></div>` : ''}</div>
      <div class="wxm-camps" data-k="camps"></div>
      <div class="wxm-grid">
        <div class="wxm-p"><h3>Rate · PSI/min</h3><div class="cap" data-k="rcap"></div><div class="wxm-plot" data-k="rplot"></div>
          <details><summary data-k="rsum">Data</summary><div data-k="rtab"></div></details></div>
        <div class="wxm-p"><h3>Current · A</h3><div class="cap" data-k="ccap"></div><div class="wxm-plot" data-k="cplot"></div>
          <details><summary data-k="csum">Data</summary><div data-k="ctab"></div></details></div>
      </div>
      <div class="wxm-note">One point at each whole PSI a logged run passed, at the unit temperature of that moment; kept in PSI·L/min and shown
        for the tire picked. The surface is the median of each 1 PSI × 5 °C cell, of the points shown.${M.skipped ? ` ${M.skipped} run(s) have no tire volume and are left out: set it with ✎ in Logs.` : ''}
        Model v${M.model_v} · <a href="${opt.system ? `/api/systems/${encodeURIComponent(opt.system)}/model` : `/api/compressors/${encodeURIComponent(opt.compressor)}/model`}" target="_blank" rel="noopener">its data (JSON)</a></div>`;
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

    function drawRate() {
      drawCamps();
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
      for (const [name, g, col] of groups) traces.push({ type: 'scatter3d', mode: 'markers', name,
        x: g.map(r => r.psi), y: g.map(r => r.temp), z: g.map(r => r.pslm / L),
        customdata: g.map(r => [fx(r.pslm, 0), `${r.date || ''} · ${r.unit}${r.campaign ? ` · ${r.campaign}` : ''}`, r.log_id, r.system]),
        hovertemplate: `%{x} PSI · %{y:.1f} °C<br><b>%{z:.2f} PSI/min</b><br>%{customdata[0]} PSI·L/min${opt.compressor ? ' · %{customdata[3]}' : ''}<br>%{customdata[1]}<extra></extra>`,
        marker: col ? { size: 3, color: col, opacity: 0.85 } : { size: 3, color: g.map(r => r.temp), colorscale: 'Turbo', opacity: 0.85, showscale: false } });
      const cells = cellsOf(pts);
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
      const b = e.target.closest('button[data-kind],button[data-whole],th[data-k]');
      if (!b) return;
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
  }

  window.WXModel = { load, mount };
})();
