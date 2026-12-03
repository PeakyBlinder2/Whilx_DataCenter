// perfmodel.ts - Performance analysis (30.11): the rate and current models of a system, the Data Center's entity
// for the test planner. Computed from the stored data on each call, so a log's edit (its system, tire) shows at once.
//
// Rate: every logged run (the runs table, the same runs as "how long did it take?") gives a point at each whole PSI
// it passes: the rate over the PSI around it, from the run's own curve, at the temperature of that moment (T0 to T1
// over the run). An inflate 90 -> 100 PSI gives 11 points. Points are kept in PSI*L/min (rate x the tire's volume),
// so any tire is read off them: PSI/min = PSI*L/min / L.
// Current: the compressor's points of the Engineering database (Electrical > Compressors), one compressor; the system
// draws count x that.
//
//   GET  /api/systems/<id>/model             {model_v, system, compressor, count, rates, grid, current, tires, skipped}
//   GET  /api/compressors/<name>/model       every system on the compressor: its rate points (tagged), the current
//   PUT  /api/systems/<id>/compressor        {compressor, count}: Developers
//   POST /api/perf/backfill?after=&limit=    Developers, once: runs.temp1 from each log's record (in pages)

import { currentFit } from "./eng";
import { record, systemSnap } from "./history";

export type ModelMe = { name: string; developer: boolean };
type Env = { DB: D1Database; STORE: R2Bucket };

export const MODEL_V = 1;
const GRID_PSI = 1, GRID_TEMP = 5;          // the grid's cell: 1 PSI x 5 °C (median of the points in it)
const MIN_STEP_S = 0.5;                     // a half-PSI step faster than this is noise at 2 Hz: no point
const json = (o: unknown, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
const err = (status: number, msg: string) => json({ error: msg }, status);
const r2 = (v: number, d = 2) => Math.round(v * 10 ** d) / 10 ** d;

// The time [s] a curve [[psi, s]] passed p (between the two points around it), or null.
function timeAt(c: number[][], p: number): number | null {
  for (let i = 1; i < c.length; i++) {
    const [pa, ta] = c[i - 1], [pb, tb] = c[i];
    if ((pa <= p && p <= pb) || (pb <= p && p <= pa)) return pa === pb ? ta : ta + (tb - ta) * (p - pa) / (pb - pa);
  }
  return null;
}

// One run -> its points: {psi, temp, psi_min} at each whole PSI it passes.
export function runPoints(curve: number[][], t0: number | null, t1: number | null): { psi: number; temp: number | null; psi_min: number }[] {
  if (!Array.isArray(curve) || curve.length < 2) return [];
  const lo = Math.min(...curve.map((x) => x[0])), hi = Math.max(...curve.map((x) => x[0]));
  const end = curve[curve.length - 1][1] || 0;
  const out = [];
  for (let p = Math.ceil(lo); p <= Math.floor(hi); p++) {
    const a = Math.max(lo, p - 0.5), b = Math.min(hi, p + 0.5);   // at the run's ends the half step stays on its side
    if (b - a < 0.25) continue;
    const ta = timeAt(curve, a), tb = timeAt(curve, b), tp = timeAt(curve, p);
    if (ta == null || tb == null || tp == null) continue;
    const dt = Math.abs(tb - ta);
    if (dt < MIN_STEP_S * (b - a)) continue;          // over 120 PSI/min: noise
    const temp = t0 == null ? null : t1 == null || !end ? t0 : t0 + (t1 - t0) * Math.min(1, Math.max(0, tp / end));
    out.push({ psi: p, temp: temp == null ? null : r2(temp, 1), psi_min: r2((b - a) / dt * 60) });
  }
  return out;
}

const median = (xs: number[]) => { const s = xs.slice().sort((a, b) => a - b), n = s.length; return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2; };

function grid(points: any[]): Record<string, any[]> {
  const out: Record<string, any[]> = { inflate: [], deflate: [] };
  for (const kind of ["inflate", "deflate"]) {
    const cells: Record<string, number[]> = {};
    for (const q of points) if (q.kind === kind && q.temp != null) {
      const k = `${Math.round(q.psi / GRID_PSI) * GRID_PSI}|${Math.round(q.temp / GRID_TEMP) * GRID_TEMP}`;
      (cells[k] ||= []).push(q.pslm);
    }
    out[kind] = Object.entries(cells).map(([k, v]) => { const [psi, temp] = k.split("|").map(Number); return { psi, temp, pslm: r2(median(v), 1), n: v.length }; })
      .sort((a, b) => a.temp - b.temp || a.psi - b.psi);
  }
  return out;
}

async function ratePoints(env: Env, systems: string[]): Promise<{ points: any[]; skipped: number; tires: any[]; runs: any[] }> {
  if (!systems.length) return { points: [], skipped: 0, tires: [], runs: [] };
  const { results } = await env.DB.prepare(
    `SELECT r.log_id, r.unit, r.n, r.system, r.kind, r.date, r.tire, r.tire_l, r.temp, r.temp1, r.p0, r.p1, r.flow, r.curve, l.campaign, l.title
       FROM runs r LEFT JOIN logs l ON l.id = r.log_id WHERE r.system IN (${systems.map(() => "?").join(",")})`)
    .bind(...systems).all();
  const points: any[] = [], runs: any[] = [], tires: Record<string, any> = {};
  let skipped = 0;
  for (const r of results as any[]) {
    if (!(r.tire_l > 0)) { skipped++; continue; }
    const t = `${r.tire || ""}|${r.tire_l}`;
    (tires[t] ||= { size: r.tire || "", tire_l: r.tire_l, runs: 0 }).runs++;
    let c: number[][];
    try { c = JSON.parse(r.curve); } catch { continue; }
    runs.push({ log_id: r.log_id, unit: r.unit, n: r.n, system: r.system, kind: r.kind, date: r.date, tire: r.tire || "", tire_l: r.tire_l,
      p0: r.p0, p1: r.p1, flow: r.flow, temp: r.temp, temp1: r.temp1, campaign: r.campaign || "", title: r.title || "" });
    for (const q of runPoints(c, r.temp, r.temp1))
      points.push({ kind: r.kind, psi: q.psi, temp: q.temp, pslm: r2(q.psi_min * r.tire_l, 1), tire_l: r.tire_l, psi_min: q.psi_min,
        system: r.system, log_id: r.log_id, unit: r.unit, n: r.n, date: r.date, tire: r.tire || "",
        campaign: r.campaign || "", title: r.title || "" });
  }
  return { points, skipped, runs, tires: Object.values(tires).sort((a: any, b: any) => b.runs - a.runs) };
}

async function currentOf(env: Env, compressor: string | null): Promise<{ page_id: number | null; current: any[] }> {
  if (!compressor) return { page_id: null, current: [] };
  const pg: any = await env.DB.prepare(
    `SELECT p.id FROM eng_pages p JOIN eng_folders f ON f.id = p.folder_id WHERE f.kind = 'compressors' AND p.name = ? COLLATE NOCASE`).bind(compressor).first();
  if (!pg) return { page_id: null, current: [] };
  const { results } = await env.DB.prepare("SELECT psi, temp_c, peak_a, cont_a, note FROM eng_current WHERE page_id = ? ORDER BY temp_c, psi").bind(pg.id).all();
  return { page_id: pg.id, current: results as any[] };   // (its fit: currentFit, in the models)
}

async function systemModel(env: Env, id: string): Promise<Response> {
  const s: any = await env.DB.prepare("SELECT id, compressor, count FROM systems WHERE id = ?").bind(id).first();
  if (!s) return err(404, "no such system");
  const { points, skipped, tires, runs } = await ratePoints(env, [s.id]);
  const cur = await currentOf(env, s.compressor);
  return json({ model_v: MODEL_V, system: s.id, compressor: s.compressor || null, count: s.count || 1, compressor_page: cur.page_id,
    made: new Date().toISOString().slice(0, 19), units: { rate: "PSI*L/min", current: "A (one compressor)", psi: "PSI", temp: "°C" },
    rates: points, grid: grid(points), current: cur.current, current_fit: currentFit(cur.current), tires, skipped, runs });
}

async function compressorModel(env: Env, name: string): Promise<Response> {
  const { results } = await env.DB.prepare("SELECT id, count FROM systems WHERE compressor = ? COLLATE NOCASE ORDER BY id").bind(name).all();
  const systems = (results as any[]).map((s) => ({ id: s.id, count: s.count || 1 }));
  const { points, skipped, tires, runs } = await ratePoints(env, systems.map((s) => s.id));
  const cur = await currentOf(env, name);
  return json({ model_v: MODEL_V, compressor: name, compressor_page: cur.page_id, systems, made: new Date().toISOString().slice(0, 19),
    units: { rate: "PSI*L/min", current: "A (one compressor)", psi: "PSI", temp: "°C" },
    rates: points, grid: grid(points), current: cur.current, current_fit: currentFit(cur.current), tires, skipped, runs });
}

// Developers, once: the end temperature of every stored run, from its log's record (R2). In pages, so each call
// stays short: ?after=<log id>&limit=<n> -> {done, next}.
async function backfill(env: Env, url: URL): Promise<Response> {
  const after = url.searchParams.get("after") || "", limit = Math.min(25, Number(url.searchParams.get("limit")) || 10);
  const { results } = await env.DB.prepare("SELECT DISTINCT log_id FROM runs WHERE log_id > ? ORDER BY log_id LIMIT ?").bind(after, limit).all();
  let set = 0;
  for (const { log_id } of results as any[]) {
    const o = await env.STORE.get(`logs/${log_id}/record.json`);
    if (!o) continue;
    let rec: any;
    try { rec = await o.json(); } catch { continue; }
    const st: D1PreparedStatement[] = [];
    for (const u of rec.units || []) for (const kind of ["inflate", "deflate"])
      for (const q of (u[kind] || {}).runs || []) if (q.T1 != null && q.n != null)
        st.push(env.DB.prepare("UPDATE runs SET temp1 = ? WHERE log_id = ? AND unit = ? AND n = ?").bind(q.T1, log_id, String(u.id), q.n));
    for (let i = 0; i < st.length; i += 90) { const r = await env.DB.batch(st.slice(i, i + 90)); set += r.reduce((a, x) => a + (x.meta.changes || 0), 0); }
  }
  const last = (results as any[]).length ? (results as any[])[(results as any[]).length - 1].log_id : null;
  return json({ ok: true, logs: (results as any[]).length, set, next: (results as any[]).length === limit ? last : null });
}

export async function perfmodel(req: Request, env: Env, url: URL, me: ModelMe): Promise<Response | null> {
  const p = url.pathname, m = req.method;
  let x = p.match(/^\/api\/systems\/(.+)\/model$/);
  if (x && m === "GET") return systemModel(env, decodeURIComponent(x[1]));
  x = p.match(/^\/api\/compressors\/(.+)\/model$/);
  if (x && m === "GET") return compressorModel(env, decodeURIComponent(x[1]));
  x = p.match(/^\/api\/systems\/(.+)\/compressor$/);
  if (x && m === "PUT") {
    if (!me.developer) return err(403, "developers only");
    const b = (await req.json().catch(() => ({}))) as any;
    const name = String(b.compressor ?? "").replace(/\s+/g, " ").trim().slice(0, 80) || null;
    const count = Math.round(Number(b.count));
    if (name && !(count >= 1 && count <= 12)) return err(400, "the compressor count is 1 to 12");
    const sid = decodeURIComponent(x[1]);
    const was: any = await env.DB.prepare("SELECT * FROM systems WHERE id = ?").bind(sid).first();
    const r = await env.DB.prepare("UPDATE systems SET compressor = ?, count = ? WHERE id = ?").bind(name, name ? count : null, sid).run();
    if (r.meta.changes) await record(env.DB, "system:" + sid, systemSnap(was), systemSnap({ ...was, compressor: name, count: name ? count : null }),
      me.name, b.note, { by: was.edited_by || "", at: was.edited || "" });
    return r.meta.changes ? json({ ok: true, compressor: name, count: name ? count : null }) : err(404, "no such system");
  }
  if (p === "/api/perf/backfill" && m === "POST") return me.developer ? backfill(env, url) : err(403, "developers only");
  return null;
}
