/* plan_engine.js - the Test Planner's numbers (30.11): how long a step takes and how many Ah it draws.

   Time: the system's measured map (perf/rates.json, made by perf_tool.py). A map holds the rate in PSI*L/min at knots
   kp/kr, straight between them, past the ends with the slope b_out, + c per °C from t_ref; for a tire of L litres
   PSI/min = PSI*L/min / L. Step time = resp_s + the flow time, integrated piece by piece between the knots. This is
   perf_tool.py's rate_at / _path / _piece_s / flow_s, line for line (tools/Perf/perf_verify.py checks they agree).
   Ah: Inflate = compressor count x the compressor's current at the pressure (Engineering > Compressors points, the
   temperature nearest the plan's; continuous, else peak), summed over the same pieces; the other steps draw the
   plan's own current for their type. Works in the browser (window.PlanEngine) and in node (require).
*/
(function (root) {
  function rateAt(m, p, T) {
    const kp = m.kp, kr = m.kr, n = kp.length;
    let r;
    if (p < kp[0]) r = kr[0] + m.b_out * (p - kp[0]);
    else if (p > kp[n - 1]) r = kr[n - 1] + m.b_out * (p - kp[n - 1]);
    else {
      let i = 0; while (i < n - 2 && kp[i + 1] < p) i++;
      r = n === 1 ? kr[0] : kr[i] + (kr[i + 1] - kr[i]) * (p - kp[i]) / (kp[i + 1] - kp[i]);
    }
    if (T != null && isFinite(T) && m.c) r += m.c * (T - m.t_ref);
    return r;
  }
  function path(m, p0, p1) {
    const lo = Math.min(p0, p1), hi = Math.max(p0, p1);
    const inner = m.kp.filter((k) => lo < k && k < hi);
    const ps = [p0].concat(p1 >= p0 ? inner : inner.slice().reverse(), [p1]);
    return ps.slice(0, -1).map((a, i) => [a, ps[i + 1]]);
  }
  function pieceS(ra, rb, pa, pb) {
    const x = (rb - ra) / ra;
    if (Math.abs(x) < 1e-9) return Math.abs(pb - pa) / ra * 60;
    return Math.abs(Math.log1p(x) * (pb - pa) / (rb - ra)) * 60;
  }
  // The flow pieces from p0 to p1 [{pa, pb, s}] in seconds for a tire of L litres; null where the rate reaches 0.
  function flow(m, p0, p1, T, L) {
    const out = [];
    for (const [pa, pb] of path(m, p0, p1)) {
      const ra = rateAt(m, pa, T), rb = rateAt(m, pb, T);
      if (ra <= 0 || rb <= 0) return null;
      out.push({ pa, pb, s: pieceS(ra, rb, pa, pb) * (L || 1) });
    }
    return out;
  }
  function flowS(m, p0, p1, T, L) { const f = flow(m, p0, p1, T, L); return f && f.reduce((a, x) => a + x.s, 0); }

  // A compressor's current [A] from its fit (Engineering's stats, src/eng.ts currentFit): A = a + b·PSI + c·°C, read at
  // any pressure and temperature, also past the points measured. kind 'cont' (else 'peak'). null when there is no fit.
  function fitAt(fit, kind, p, T) {
    const f = fit && (fit[kind] || (kind === 'cont' ? fit.peak : null));
    if (!f || !isFinite(p)) return null;
    const t = isFinite(T) ? T : (fit.temps && fit.temps.length ? fit.temps[0] : 0);
    return Math.max(0, f.a + f.b * p + (f.c || 0) * t);
  }
  // The continuous current at a pressure: the fit when there is one; else the points at the temperature nearest T,
  // straight between, held past the ends
  function currentOf(ctx, p, T) {
    const v = fitAt(ctx.fit, 'cont', p, T);
    return v != null ? v : currentAt(ctx.points, p, T);
  }
  // A compressor's current [A] at a pressure: its points at the temperature nearest T, straight between, held past the ends
  function currentAt(points, p, T) {
    const ok = (points || []).filter((x) => (x.cont_a ?? x.peak_a) != null);
    if (!ok.length) return null;
    const temps = [...new Set(ok.map((x) => x.temp_c))];
    const t = T == null || !isFinite(T) ? temps[0] : temps.reduce((a, b) => (Math.abs(b - T) < Math.abs(a - T) ? b : a));
    const pts = ok.filter((x) => x.temp_c === t).map((x) => [x.psi, x.cont_a ?? x.peak_a]).sort((a, b) => a[0] - b[0]);
    if (p <= pts[0][0]) return pts[0][1];
    if (p >= pts[pts.length - 1][0]) return pts[pts.length - 1][1];
    let i = 0; while (pts[i + 1][0] < p) i++;
    const [a, b] = [pts[i], pts[i + 1]];
    return a[1] + (b[1] - a[1]) * (p - a[0]) / (b[0] - a[0]);
  }

  const num = (x) => { if (x === null || x === undefined || x === '') return NaN; const n = Number(String(x).replace(',', '.')); return isFinite(n) ? n : NaN; };

  /* One step -> {sec, ah, how, flag}. ctx = {maps: {inflate, deflate} of the plan's system, set: {compressor, count},
     points: that compressor's current points, settings}. how: 'map' (from the map), 'typed', or '' (nothing to go on). */
  function step(st, ctx) {
    const S = ctx.settings || {}, L = num(S.tire_l), T = num(S.temp_c), type = st.type || 'Idle';
    const typed = num(st.sec), amp = (k, d) => (isFinite(num(S[k])) ? num(S[k]) : d);
    if (type === 'Inflate' || type === 'Deflate') {
      const p0 = num(st.p0), p1 = num(st.p1), m = ctx.maps && ctx.maps[type === 'Inflate' ? 'inflate' : 'deflate'];
      const dirOk = type === 'Inflate' ? p1 > p0 : p1 < p0;
      if (m && m.kp && isFinite(p0) && isFinite(p1) && dirOk && L > 0) {
        const f = flow(m, p0, p1, isFinite(T) ? T : null, L);
        if (f) {
          const sec = (m.resp_s || 0) + f.reduce((a, x) => a + x.s, 0);
          const sp = m.span || [m.kp[0], m.kp[m.kp.length - 1]];
          const flag = Math.min(p0, p1) < sp[0] - 0.5 || Math.max(p0, p1) > sp[1] + 0.5 ? 'outside the measured ' + sp[0].toFixed(1) + '–' + sp[1].toFixed(1) + ' PSI' : '';
          let ah, note = '';
          if (type === 'Inflate') {
            const n = (ctx.set && ctx.set.count) || 1, I0 = currentOf(ctx, p0, T);
            if (I0 != null) ah = n * ((m.resp_s || 0) * I0 + f.reduce((a, x) => a + x.s * currentOf(ctx, (x.pa + x.pb) / 2, T), 0)) / 3600;
            else { ah = amp('amp_inf', 6) * sec / 3600; note = 'no current points: the plan\'s inflate current'; }
          } else ah = amp('amp_def', 0.67) * sec / 3600;
          const pk = type === 'Inflate' ? fitAt(ctx.fit, 'peak', Math.max(p0, p1), T) : null;   // the system's peak draw, at the top pressure
          return { sec, ah, how: 'map', flag, note, peak: pk == null ? NaN : ((ctx.set && ctx.set.count) || 1) * pk };
        }
        return { sec: isFinite(typed) ? typed : NaN, ah: NaN, how: isFinite(typed) ? 'typed' : '', flag: 'the map\'s rate reaches 0 on the way' };
      }
      if (!isFinite(typed)) return { sec: NaN, ah: NaN, how: '', flag: !m ? 'no ' + type.toLowerCase() + ' map for this system' : !(L > 0) ? 'set the tire volume' : isFinite(p0) && isFinite(p1) && !dirOk ? 'the pressures go the wrong way' : '' };
      const n = (ctx.set && ctx.set.count) || 1, I = type === 'Inflate' ? currentOf(ctx, isFinite(p1) ? (p0 + p1) / 2 : NaN, T) : null;
      const a = type === 'Inflate' ? (I != null && isFinite(I) ? n * I : amp('amp_inf', 6)) : amp('amp_def', 0.67);
      return { sec: typed, ah: a * typed / 3600, how: 'typed', flag: '' };
    }
    const a = type === 'Drive' ? amp('amp_drive', 0.13) : amp('amp_idle', 0.13);
    return { sec: typed, ah: isFinite(typed) ? a * typed / 3600 : NaN, how: isFinite(typed) ? 'typed' : '', flag: '' };
  }

  // A day -> {sec, ah, sp, ld, used %, start %, left %, low}
  function day(d, ctx) {
    const S = ctx.settings || {}, r = { sec: 0, ah: 0, sp: 0, ld: 0, missing: 0, steps: [] };
    for (const st of d.steps || []) {
      const x = step(st, ctx); r.steps.push(x);
      if (isFinite(x.sec)) r.sec += x.sec; else r.missing++;
      if (isFinite(x.ah)) r.ah += x.ah;
      r.sp = Math.max(r.sp, num(st.speed) || 0); r.ld = Math.max(r.ld, num(st.load) || 0);
    }
    const pack = num(S.pack_ah), low = isFinite(num(S.low)) ? num(S.low) : 20;
    r.used = pack > 0 ? r.ah / pack * 100 : NaN; r.start = isFinite(num(d.soc)) ? num(d.soc) : 100;
    r.left = r.start - r.used; r.low = isFinite(r.left) && r.left < low;
    return r;
  }
  function plan(p, ctx) {
    const days = (p.days || []).map((d) => day(d, ctx));
    return { days, sec: days.reduce((a, x) => a + x.sec, 0), ah: days.reduce((a, x) => a + x.ah, 0),
      sp: Math.max(0, ...days.map((x) => x.sp)), ld: Math.max(0, ...days.map((x) => x.ld)), missing: days.reduce((a, x) => a + x.missing, 0) };
  }
  function hhmm(s) { const m = /^\s*(\d{1,2})[:.](\d{2})\s*$/.exec(s || ''); return m ? +m[1] * 60 + +m[2] : NaN; }
  // A measured log: minutes from its times, Ah from its SoC drop x the pack, the average current
  function run(r, settings) {
    let min = hhmm(r.t1) - hhmm(r.t0); if (min < 0) min += 1440;
    const ah = (num(r.soc0) - num(r.soc1)) / 100 * num(settings && settings.pack_ah);
    return { min, ah, a: min > 0 ? ah / (min / 60) : NaN };
  }

  const api = { rateAt, path, pieceS, flow, flowS, currentAt, fitAt, currentOf, step, day, plan, run, num };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.PlanEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
