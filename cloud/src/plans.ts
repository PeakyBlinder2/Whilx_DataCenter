// plans.ts - the Test Planner's library (30.11): saved test plans, each on a system and maybe a project. The page
// (site/planner.html) works out time and Ah itself, from the system's maps (perf/rates.json) and the compressors'
// current points (Engineering > Compressors); here the plans are only kept. Anyone signed in makes and saves plans;
// A plan's owner (who made it) and Developers delete it. A save names the edited_at it started from: another save in between -> 409.
//
//   GET    /api/plans?system=&project=      the list (no data)
//   GET    /api/plans/currents              every compressor's current points and their fit (src/eng.ts currentFit):
//                                           {currents: {BD-07: [{psi, temp_c, peak_a, cont_a}]}, fits: {BD-07: {peak, cont, psi, temps}}}
//   GET    /api/plans/<id>                  one plan with its data
//   POST   /api/plans                       {title, system, project, data} or {from: <id>, title?}: a new plan / a copy
//   PUT    /api/plans/<id>                  {title?, system?, project?, data?, base_at}
//   DELETE /api/plans/<id>                  its owner (by) or Developers

import { currentFit } from "./eng";
import { record, planSnap } from "./history";

export type PlanMe = { name: string; developer: boolean };
type Db = D1Database;

const DATA_MAX = 400_000;
const json = (o: unknown, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
const err = (status: number, msg: string) => json({ error: msg }, status);
const now = () => new Date().toISOString().slice(0, 19);
const clean = (s: any, n = 120) => String(s ?? "").replace(/\s+/g, " ").trim().slice(0, n).trim();
const utc = (r: any) => r && ({ ...r, at: r.at ? r.at + "Z" : "", edited_at: r.edited_at ? r.edited_at + "Z" : "" });

function dataOf(d: any): string | null {
  const s = JSON.stringify(d ?? { settings: {}, days: [] });
  return s.length > DATA_MAX ? null : s;
}

export async function plans(req: Request, db: Db, url: URL, me: PlanMe): Promise<Response | null> {
  const p = url.pathname, m = req.method;
  if (!p.startsWith("/api/plans")) return null;

  if (p === "/api/plans" && m === "GET") {
    const sys = url.searchParams.get("system") || "", prj = url.searchParams.get("project") || "";
    const { results } = await db.prepare(
      `SELECT id, title, system, project, by, at, edited_by, edited_at FROM test_plans
       WHERE (? = '' OR system = ?) AND (? = '' OR project = ?) ORDER BY edited_at DESC`).bind(sys, sys, prj, prj).all();
    return json({ plans: (results as any[]).map(utc) });
  }
  if (p === "/api/plans/currents" && m === "GET") {
    const { results } = await db.prepare(
      `SELECT pg.name, c.psi, c.temp_c, c.peak_a, c.cont_a FROM eng_current c
       JOIN eng_pages pg ON pg.id = c.page_id JOIN eng_folders f ON f.id = pg.folder_id
       WHERE f.kind = 'compressors' ORDER BY pg.name, c.temp_c, c.psi`).all();
    const out: Record<string, any[]> = {};
    for (const r of results as any[]) (out[r.name] ||= []).push({ psi: r.psi, temp_c: r.temp_c, peak_a: r.peak_a, cont_a: r.cont_a });
    const fits: Record<string, any> = {};
    for (const [k, v] of Object.entries(out)) fits[k] = currentFit(v);
    return json({ currents: out, fits });
  }
  if (p === "/api/plans" && m === "POST") {
    const b = (await req.json().catch(() => ({}))) as any;
    let title = clean(b.title), system = clean(b.system, 80), project = clean(b.project, 40), data: string | null;
    if (b.from != null) {
      const src: any = await db.prepare("SELECT * FROM test_plans WHERE id = ?").bind(Number(b.from)).first();
      if (!src) return err(404, "no such plan to copy");
      title = title || `${src.title} (copy)`; system = system || src.system; project = b.project != null ? project : src.project; data = src.data;
    } else data = dataOf(b.data);
    if (!title) return err(400, "a title");
    if (!data) return err(413, "the plan is too big");
    if (system && !(await db.prepare("SELECT id FROM systems WHERE id = ?").bind(system).first())) return err(400, "no such system");
    const t = now();
    const r = await db.prepare(`INSERT INTO test_plans (title, system, project, by, at, edited_by, edited_at, data)
      VALUES (?,?,?,?,?,?,?,?)`).bind(title, system, project, me.name, t, me.name, t, data).run();
    await record(db, "plan:" + r.meta.last_row_id, null, planSnap({ title, system, project, data }), me.name, b.note, undefined,
      b.from != null ? `Copied from plan #${Number(b.from)}` : undefined);
    return json({ ok: true, id: r.meta.last_row_id });
  }
  const x = p.match(/^\/api\/plans\/(\d+)$/);
  if (!x) return null;
  const id = Number(x[1]);
  const row: any = await db.prepare("SELECT * FROM test_plans WHERE id = ?").bind(id).first();
  if (!row) return err(404, "no such plan");
  if (m === "GET") return json({ plan: { ...utc(row), data: JSON.parse(row.data || "{}") } });
  if (m === "DELETE") {
    if (!me.developer && row.by !== me.name) return err(403, "only who made the plan, or a developer");
    await db.prepare("DELETE FROM test_plans WHERE id = ?").bind(id).run();
    return json({ ok: true });
  }
  if (m === "PUT") {
    const b = (await req.json().catch(() => ({}))) as any;
    const data = b.data !== undefined ? dataOf(b.data) : row.data;
    if (!data) return err(413, "the plan is too big");
    const system = b.system !== undefined ? clean(b.system, 80) : row.system;
    if (system && system !== row.system && !(await db.prepare("SELECT id FROM systems WHERE id = ?").bind(system).first())) return err(400, "no such system");
    const base = String(b.base_at || "").replace(/Z$/, ""), t = now();
    const won = await db.prepare(`UPDATE test_plans SET title = ?, system = ?, project = ?, data = ?, edited_by = ?, edited_at = ?
      WHERE id = ? AND edited_at = ?`).bind(b.title !== undefined ? clean(b.title) || row.title : row.title, system,
      b.project !== undefined ? clean(b.project, 40) : row.project, data, me.name, t, id, base).run();
    if (!won.meta.changes) {
      const n: any = await db.prepare("SELECT edited_by, edited_at FROM test_plans WHERE id = ?").bind(id).first();
      return json({ error: "changed", last: { by: n?.edited_by, at: n?.edited_at ? n.edited_at + "Z" : "" } }, 409);
    }
    const after: any = await db.prepare("SELECT * FROM test_plans WHERE id = ?").bind(id).first();
    const commit = await record(db, "plan:" + id, planSnap(row), planSnap(after), me.name, b.note, { by: row.edited_by, at: row.edited_at });
    return json({ ok: true, edited_at: t + "Z", edited_by: me.name, commit });
  }
  return err(405, "GET, PUT or DELETE");
}
