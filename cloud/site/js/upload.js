/* Upload a log on the site (Logs page): what goes up, and the preview before it does.
   - With the log viewer's page ("<log name> view.html", next to the log in LOGS): the page's own record gives the
     same id and table row a laptop would send (tools/DataCenter/data_center.py log_id + row_of, ported below), and
     the preview is that page.
   - With the log alone: a quick look read in the browser (SheetJS): per unit sheet, duration, pressure and
     temperature, a pressure chart; the row carries those, the id comes from the dashboard's file name. */
(function () {
  const SHEETJS = 'https://cdnjs.cloudflare.com/ajax/libs/xlsx/0.18.5/xlsx.full.min.js';
  const LOG_RE = /\.(xlsx|xlsm|csv)$/i;
  const MISMATCH_PCT = 10;

  const stemOf = (name) => name.replace(/\.[^.]+$/, '');
  const pageNameFor = (logName) => `${stemOf(logName)} view.html`;
  const pageStem = (htmlName) => htmlName.replace(/ view\.html$/i, '').replace(/\.html?$/i, '');
  const med = (xs) => { xs = xs.filter(x => x !== null && x !== undefined && !isNaN(x)).sort((a, b) => a - b); const n = xs.length;
    return n ? (n % 2 ? xs[(n - 1) / 2] : (xs[n / 2 - 1] + xs[n / 2]) / 2) : null; };

  // ---------------------------------------------------------------- the log viewer's page
  function recordOf(html) {                      // dash/data_center_client.record_of
    const m = html.match(/const D = (\{[\s\S]*?\});\r?\nconst \$ = /);   // pages made on Windows have \r\n
    if (!m) return null;
    try { return JSON.parse(m[1].replace(/<\\\//g, '</')).record || null; } catch (e) { return null; }
  }

  function logId(rec) {                          // data_center.log_id
    const [d, mo, y] = String(rec.date || '').split('.');
    const [h, mi, s] = String(rec.start || '00:00:00').split(':');
    const units = (rec.units || []).map(u => u.id).sort().join('-') || 'unit';
    return `${String(y).slice(2)}${mo}${d}_${h}${mi}${s}_${units.replace(/[^A-Za-z0-9]+/g, '').slice(0, 40).toLowerCase()}`;
  }

  function rowOf(rec) {                          // data_center.row_of (the columns the site shows)
    const U = rec.units || [], notes = rec.notes || {}, cond = rec.conditions || {};
    const gyro = med(U.map(u => (u.imu || {}).speed_gyro_kmh));
    const said = [];
    for (const u of U) {
      const imu = u.imu || {};
      for (const v of imu.speed_name_kmh || []) said.push(['name', v]);
      for (const v of imu.speed_notes_kmh || []) said.push(['notes', v]);
      for (const st of imu.speed_set_steps || []) said.push(['set', st.kmh]);
    }
    const flags = said.filter(([k, v]) => gyro !== null && v && Math.abs(gyro - v) / v * 100 > MISMATCH_PCT && k !== 'set').map(([k, v]) => `${k} ${v} km/h`);
    const shapes = U.map(u => u.tire_shape).filter(Boolean);
    const saved = shapes.flatMap(s => s.saved || []);
    return {
      date: rec.date, start: rec.start, file: rec.file, title: rec.title,
      type: notes.type || '', name: notes.name || '', purpose: notes.purpose || '', important: notes.important || '', tire: notes.tire || '',
      campaign: cond.campaign || 'Site uploads', rel: cond.rel || rec.file,
      units: U.map(u => ({ id: u.id, name: u.name || u.id, system: u.system, tire_l: u.tire_l, perf_system: u.perf_system })),
      tire_l: med(U.map(u => u.tire_l)), dur_s: Math.max(0, ...U.map(u => u.dur_s || 0)),
      n_inf: U.reduce((a, u) => a + ((u.inflate || {}).n || 0), 0), n_def: U.reduce((a, u) => a + ((u.deflate || {}).n || 0), 0),
      inf_rate: med(U.map(u => (u.inflate || {}).rate_med)), def_rate: med(U.map(u => (u.deflate || {}).rate_med)),
      heat: med(U.map(u => (u.inflate || {}).heat_med)),
      psi_noise: med(U.map(u => (u.pressure || {}).noise)), temp_noise: med(U.map(u => (u.temp || {}).noise)),
      shape: shapes.length > 0, shape_src: shapes.length ? shapes[0].src : null,
      shape_depth: med(shapes.map(s => s.depth)), shape_w: med(shapes.map(s => s.w)),
      shape_noise: med(saved.map(x => x.noise_mm)) ?? med(shapes.map(s => s.noise_mm ?? s.v_rms_mm)),
      saved: saved.length, speed_gyro: gyro, speed_said: said.slice(0, 6).map(([k, v]) => `${k} ${v}`), flags,
      rec_v: rec.version || 0,                   // below 2: a laptop Data Center analyzes it again (catch_up)
    };
  }

  function tOf(start, t) {                       // cloud_push._t_of: the log's start + the run's own t
    const m = String(start || '').match(/^(\d+):(\d+):(\d+)/);
    if (!m) return '';
    const x = ((+m[1] * 3600 + +m[2] * 60 + +m[3] + Math.round(+t || 0)) % 86400 + 86400) % 86400;
    return [Math.floor(x / 3600), Math.floor(x / 60) % 60, x % 60].map(v => String(v).padStart(2, '0')).join(':');
  }

  function runsOf(rec) {                         // cloud_push.runs_of: the runs table (a system's similar runs)
    const out = [], tire = String((rec.notes || {}).tire || '').trim().slice(0, 60);
    for (const u of rec.units || []) for (const kind of ['inflate', 'deflate']) for (const q of ((u[kind] || {}).runs || [])) {
      if (!q.curve || q.curve.length < 2 || q.n == null) continue;
      out.push({ unit: u.id, n: q.n, system: u.perf_system || '', kind, date: rec.date || '', at: tOf(rec.start, q.t), tire,
        tire_l: u.tire_l, p0: q.p0, p1: q.p1, temp: q.T0, temp1: q.T1, flow: q.flow, rate: q.rate, curve: q.curve });
    }
    return out;
  }

  // ---------------------------------------------------------------- the log alone: a quick look
  let sheetjs = null;
  function loadSheetJS() {
    if (window.XLSX) return Promise.resolve(window.XLSX);
    return sheetjs || (sheetjs = new Promise((ok, bad) => {
      const s = document.createElement('script'); s.src = SHEETJS; s.onload = () => ok(window.XLSX); s.onerror = () => bad(new Error('could not load the spreadsheet reader'));
      document.head.appendChild(s);
    }));
  }

  async function quickLook(file) {
    const X = await loadSheetJS();
    const wb = X.read(await file.arrayBuffer(), { type: 'array', dense: true });
    const units = [], notes = {};
    for (const sn of wb.SheetNames) {
      const rows = X.utils.sheet_to_json(wb.Sheets[sn], { header: 1, raw: true, blankrows: false });
      if (!rows.length) continue;
      if (sn.toLowerCase() === 'notes') { for (const r of rows) if (r[0]) notes[String(r[0]).toLowerCase()] = r[1] ?? ''; continue; }
      const hd = rows[0].map(x => String(x || '').trim());
      const it = hd.indexOf('time_ms'), ip = hd.indexOf('pressure_psi'), itc = hd.indexOf('temp_c');
      if (it < 0 || ip < 0) continue;
      const pts = [], temps = [];
      for (const r of rows.slice(1)) {
        const t = Number(r[it]), pv = Number(r[ip]);
        if (!isFinite(t) || !isFinite(pv) || r[ip] === null || r[ip] === '') continue;
        pts.push([t / 1000, pv]);
        if (itc >= 0 && r[itc] !== null && r[itc] !== '' && isFinite(Number(r[itc]))) temps.push(Number(r[itc]));
      }
      if (!pts.length) continue;
      const t0 = pts[0][0], ps = pts.map(p => p[1]);
      const step = Math.max(1, Math.floor(pts.length / 600));
      units.push({ id: sn, n: pts.length, dur_s: pts[pts.length - 1][0] - t0,
        p: { min: Math.min(...ps), max: Math.max(...ps), first: ps[0], last: ps[ps.length - 1] },
        t: temps.length ? { min: Math.min(...temps), max: Math.max(...temps) } : null,
        pts: pts.filter((_, i) => i % step === 0).map(([t, v]) => [t - t0, v]) });
    }
    return { units, notes };
  }

  function rawId(fileName) {                     // the dashboard names its logs ..._dd_mm_yyyy_HH_MM_SS
    const m = fileName.match(/(\d{2})[_.](\d{2})[_.](\d{4})[_ ](\d{2})[_.](\d{2})(?:[_.](\d{2}))?/);
    const n = new Date();
    const p2 = (x) => String(x).padStart(2, '0');
    const t = m ? { d: m[1], mo: m[2], y: m[3], h: m[4], mi: m[5], s: m[6] || '00' }
      : { d: p2(n.getDate()), mo: p2(n.getMonth() + 1), y: String(n.getFullYear()), h: p2(n.getHours()), mi: p2(n.getMinutes()), s: p2(n.getSeconds()) };
    return { id: `${t.y.slice(2)}${t.mo}${t.d}_${t.h}${t.mi}${t.s}_web`, date: `${t.d}.${t.mo}.${t.y}`, start: `${t.h}:${t.mi}:${t.s}` };
  }

  function rawRow(file, look) {
    const r = rawId(file.name), title = stemOf(file.name), nt = look.notes || {};
    return { id: r.id, row: {
      date: r.date, start: r.start, file: file.name, title, type: nt.type || nt['test type'] || 'Uploaded on the site',
      name: nt.name || title, purpose: nt.purpose || '', important: '', tire: nt.tire || '', campaign: 'Site uploads', rel: file.name,
      units: look.units.map(u => ({ id: u.id, name: u.id })), dur_s: Math.max(0, ...look.units.map(u => u.dur_s)),
      flags: [], speed_said: [] } };
  }

  // ---------------------------------------------------------------- the quick look's chart
  function chart(units) {
    const W = 760, H = 220, L = 44, R = 10, T = 10, B = 26;
    const all = units.flatMap(u => u.pts);
    if (!all.length) return '';
    const tMax = Math.max(...all.map(p => p[0])) || 1;
    let lo = Math.min(...all.map(p => p[1])), hi = Math.max(...all.map(p => p[1]));
    if (hi - lo < 1) { lo -= 0.5; hi += 0.5; }
    const x = (t) => L + t / tMax * (W - L - R), y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
    const inks = ['var(--accent)', '#e0531f', '#16a06e', '#7656b3', '#b9621a', '#2f74b0'];
    const lines = units.map((u, i) => `<polyline fill="none" stroke="${inks[i % inks.length]}" stroke-width="2" stroke-linejoin="round"
      points="${u.pts.map(([t, v]) => `${x(t).toFixed(1)},${y(v).toFixed(1)}`).join(' ')}"/>`).join('');
    const ticks = [lo, (lo + hi) / 2, hi].map(v => `<text x="${L - 6}" y="${y(v) + 4}" text-anchor="end" font-size="11" fill="var(--muted)">${v.toFixed(1)}</text>
      <line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/>`).join('');
    const mins = tMax / 60;
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto" role="img" aria-label="Pressure over time">${ticks}${lines}
      <text x="${L}" y="${H - 6}" font-size="11" fill="var(--muted)">0</text>
      <text x="${W - R}" y="${H - 6}" font-size="11" fill="var(--muted)" text-anchor="end">${mins >= 2 ? mins.toFixed(1) + ' min' : tMax.toFixed(0) + ' s'}</text>
      <text x="4" y="${T + 10}" font-size="11" fill="var(--muted)">PSI</text></svg>
      <div class="row" style="gap:12px;margin-top:4px">${units.map((u, i) => `<span class="muted"><b style="color:${inks[i % inks.length]}">━</b> ${WX.esc(u.id)}</span>`).join('')}</div>`;
  }

  window.WXUpload = { LOG_RE, stemOf, pageNameFor, pageStem, recordOf, logId, rowOf, runsOf, quickLook, rawRow, chart, sheet: loadSheetJS };
})();
