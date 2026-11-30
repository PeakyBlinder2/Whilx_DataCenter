// eng.ts - the Engineering database (30.11): Electrical, Mechanical and Pneumatics, each with folders of pages.
// Electrical > Compressors holds a page per compressor (ARB-Single, BD-07 seeded) with its current [A], peak and
// continuous, at every pressure and temperature tested (eng_current). Any other folder holds free pages: notes and a
// small table. Everyone signed in reads; Developers and the Engineering group write; only Developers delete pages
// and folders (a folder must be empty first). schema.sql: eng_folders, eng_pages, eng_current.
//
//   GET    /api/eng                         the tree: sections > folders > pages (a compressor with its test points)
//   GET    /api/eng/pages/<id>              one page, its folder, its current rows, and a compressor's current fit
//   POST   /api/eng/folders                 {section, name, kind: compressors | pages}
//   PUT    /api/eng/folders/<id>            {name}
//   DELETE /api/eng/folders/<id>            Developers, an empty folder
//   POST   /api/eng/pages                   {folder_id, name}
//   PUT    /api/eng/pages/<id>              {name?, notes?, data?: {cols, rows}}
//   DELETE /api/eng/pages/<id>              Developers (its current rows go with it)
//   POST   /api/eng/pages/<id>/current      {rows: [{psi, temp_c, peak_a, cont_a, note}]}: one, or an import
//   PUT    /api/eng/current/<id>            {psi, temp_c, peak_a, cont_a, note}
//   DELETE /api/eng/current/<id>

export type EngMe = { name: string; developer: boolean; grp: string };
type Db = D1Database;

const SECTIONS = ["electrical", "mechanical", "pneumatics"];
const KINDS = ["compressors", "pages"];
const NAME_MAX = 80, NOTE_MAX = 500, NOTES_MAX = 20000, DATA_MAX = 200_000, ROWS_MAX = 2000;
const LIMITS: Record<string, [number, number, string]> = {   // field: [min, max, what]
  psi: [0, 300, "pressure, PSI"], temp_c: [-40, 150, "temperature, °C"], peak_a: [0, 500, "peak current, A"], cont_a: [0, 500, "continuous current, A"],
};

const json = (o: unknown, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
const err = (status: number, msg: string) => json({ error: msg }, status);
const now = () => new Date().toISOString().slice(0, 19);
const clean = (s: any, n = NAME_MAX) => String(s ?? "").replace(/\s+/g, " ").trim().slice(0, n).trim();
const canEdit = (me: EngMe) => me.developer || me.grp === "Engineering";

// A current row as kept, or the reason it is not one.
function row(r: any): { ok: true; v: any } | { ok: false; why: string } {
  const v: any = { note: clean(r?.note, NOTE_MAX) };
  for (const [k, [lo, hi, what]] of Object.entries(LIMITS)) {
    const x = r?.[k];
    if (x === null || x === undefined || x === "") {
      if (k === "peak_a" || k === "cont_a") { v[k] = null; continue; }   // one of the two currents may be missing
      return { ok: false, why: `no ${what}` };
    }
    const n = Number(x);
    if (!isFinite(n) || n < lo || n > hi) return { ok: false, why: `${what} ${x} is not ${lo} to ${hi}` };
    v[k] = Math.round(n * 1000) / 1000;
  }
  if (v.peak_a == null && v.cont_a == null) return { ok: false, why: "no current (peak or continuous)" };
  if (v.peak_a != null && v.cont_a != null && v.peak_a < v.cont_a) return { ok: false, why: `peak ${v.peak_a} A is below continuous ${v.cont_a} A` };
  return { ok: true, v };
}

function tableData(d: any): any {
  if (d == null) return null;
  const cols = Array.isArray(d.cols) ? d.cols.slice(0, 30).map((c: any) => clean(c, 60)) : [];
  const rows = Array.isArray(d.rows) ? d.rows.slice(0, 500).map((r: any) => (Array.isArray(r) ? r : []).slice(0, cols.length)
    .map((c: any) => clean(c, 300))) : [];
  return { cols, rows };
}

// ---- the current fit (30.11): a straight-line model of a compressor's current, peak and continuous apart, so it can
// be read at any pressure and temperature, also past the points measured (extrapolated). The best form the points allow:
//   psi_temp  A = a + b·PSI + c·°C   3+ points over 2+ temperatures (least squares)
//   psi       A = a + b·PSI          2+ pressures (one temperature, or the temperatures make no plane)
//   constant  A = a                  one point
// r2: how much of the spread the fit explains (1 = all; null when there is nothing to explain).
export type Fit = { form: "psi_temp" | "psi" | "constant"; a: number; b: number; c: number; n: number; r2: number | null };
export type CurrentFit = { peak: Fit | null; cont: Fit | null; psi: [number, number] | null; temps: number[] };

function solve3(m: number[][], v: number[]): number[] | null {           // Gaussian elimination, 3x3
  const A = m.map((r, i) => [...r, v[i]]);
  for (let i = 0; i < 3; i++) {
    let p = i;
    for (let k = i + 1; k < 3; k++) if (Math.abs(A[k][i]) > Math.abs(A[p][i])) p = k;
    if (Math.abs(A[p][i]) < 1e-9) return null;
    [A[i], A[p]] = [A[p], A[i]];
    for (let k = 0; k < 3; k++) if (k !== i) { const f = A[k][i] / A[i][i]; for (let j = i; j < 4; j++) A[k][j] -= f * A[i][j]; }
  }
  return [A[0][3] / A[0][0], A[1][3] / A[1][1], A[2][3] / A[2][2]];
}

function fitOne(pts: { p: number; t: number; y: number }[]): Fit | null {
  const n = pts.length;
  if (!n) return null;
  const my = pts.reduce((s, q) => s + q.y, 0) / n;
  const r2 = (f: (q: any) => number) => { const st = pts.reduce((s, q) => s + (q.y - my) ** 2, 0);
    return st < 1e-12 ? null : Math.round((1 - pts.reduce((s, q) => s + (q.y - f(q)) ** 2, 0) / st) * 1000) / 1000; };
  const R = (x: number) => Math.round(x * 1e5) / 1e5;
  const temps = new Set(pts.map((q) => q.t)), ps = new Set(pts.map((q) => q.p));
  if (n >= 3 && temps.size >= 2 && ps.size >= 2) {
    const S = (f: (q: any) => number) => pts.reduce((s, q) => s + f(q), 0);
    const m = [[n, S((q) => q.p), S((q) => q.t)], [S((q) => q.p), S((q) => q.p * q.p), S((q) => q.p * q.t)], [S((q) => q.t), S((q) => q.p * q.t), S((q) => q.t * q.t)]];
    const x = solve3(m, [S((q) => q.y), S((q) => q.p * q.y), S((q) => q.t * q.y)]);
    if (x) return { form: "psi_temp", a: R(x[0]), b: R(x[1]), c: R(x[2]), n, r2: r2((q) => x[0] + x[1] * q.p + x[2] * q.t) };
  }
  if (ps.size >= 2) {
    const mp = pts.reduce((s, q) => s + q.p, 0) / n;
    const b = pts.reduce((s, q) => s + (q.p - mp) * (q.y - my), 0) / pts.reduce((s, q) => s + (q.p - mp) ** 2, 0), a = my - b * mp;
    return { form: "psi", a: R(a), b: R(b), c: 0, n, r2: r2((q) => a + b * q.p) };
  }
  return { form: "constant", a: R(my), b: 0, c: 0, n, r2: null };
}

export function currentFit(rows: any[]): CurrentFit {
  const pick = (k: string) => rows.filter((r) => r[k] != null && r.psi != null && r.temp_c != null).map((r) => ({ p: +r.psi, t: +r.temp_c, y: +r[k] }));
  const ps = rows.map((r) => +r.psi).filter((x) => isFinite(x));
  return { peak: fitOne(pick("peak_a")), cont: fitOne(pick("cont_a")), psi: ps.length ? [Math.min(...ps), Math.max(...ps)] : null,
    temps: [...new Set(rows.map((r) => +r.temp_c).filter((x) => isFinite(x)))].sort((a, b) => a - b) };
}

async function tree(db: Db): Promise<Response> {
  const { results: fs } = await db.prepare("SELECT id, section, name, kind, by, at FROM eng_folders ORDER BY name COLLATE NOCASE").all();
  const { results: ps } = await db.prepare(
    `SELECT p.id, p.folder_id, p.name, p.edited_at, p.at, (SELECT COUNT(*) FROM eng_current c WHERE c.page_id = p.id) AS points
     FROM eng_pages p ORDER BY p.name COLLATE NOCASE`).all();
  const sections = SECTIONS.map((s) => ({
    id: s, folders: (fs as any[]).filter((f) => f.section === s).map((f) => ({ ...f, pages: (ps as any[]).filter((p) => p.folder_id === f.id) })),
  }));
  return json({ sections });
}

async function page(db: Db, id: number): Promise<Response> {
  const p: any = await db.prepare("SELECT * FROM eng_pages WHERE id = ?").bind(id).first();
  if (!p) return err(404, "no such page");
  const f: any = await db.prepare("SELECT id, section, name, kind FROM eng_folders WHERE id = ?").bind(p.folder_id).first();
  const { results: cur } = await db.prepare("SELECT * FROM eng_current WHERE page_id = ? ORDER BY temp_c, psi, id").bind(id).all();
  return json({ page: { ...p, data: p.data ? JSON.parse(p.data) : null }, folder: f, current: cur,
    fit: f && f.kind === "compressors" ? currentFit(cur as any[]) : null });
}

export async function engineering(req: Request, db: Db, p: string, me: EngMe): Promise<Response | null> {
  if (!p.startsWith("/api/eng")) return null;
  const m = req.method;
  if (p === "/api/eng" && m === "GET") return tree(db);
  let x = p.match(/^\/api\/eng\/pages\/(\d+)$/);
  if (x && m === "GET") return page(db, +x[1]);
  if (m === "GET") return null;
  if (!canEdit(me)) return err(403, "Developers and Engineering edit the engineering database");
  const b = (await req.json().catch(() => ({}))) as any;
  const by = me.name, at = now();

  if (p === "/api/eng/folders" && m === "POST") {
    const name = clean(b.name);
    if (!SECTIONS.includes(b.section)) return err(400, "no such section");
    if (!name) return err(400, "a folder needs a name");
    const kind = KINDS.includes(b.kind) ? b.kind : "pages";
    const r = await db.prepare("INSERT INTO eng_folders (section, name, kind, by, at) VALUES (?,?,?,?,?)").bind(b.section, name, kind, by, at).run();
    return json({ ok: true, id: r.meta.last_row_id, name });
  }
  x = p.match(/^\/api\/eng\/folders\/(\d+)$/);
  if (x && m === "PUT") {
    const name = clean(b.name);
    if (!name) return err(400, "a folder needs a name");
    const r = await db.prepare("UPDATE eng_folders SET name = ? WHERE id = ?").bind(name, +x[1]).run();
    return r.meta.changes ? json({ ok: true, name }) : err(404, "no such folder");
  }
  if (x && m === "DELETE") {
    if (!me.developer) return err(403, "only Developers delete folders");
    const n: any = await db.prepare("SELECT COUNT(*) AS n FROM eng_pages WHERE folder_id = ?").bind(+x[1]).first();
    if (n.n) return err(409, `the folder still has ${n.n} page(s): delete or move them first`);
    await db.prepare("DELETE FROM eng_folders WHERE id = ?").bind(+x[1]).run();
    return json({ ok: true });
  }

  if (p === "/api/eng/pages" && m === "POST") {
    const name = clean(b.name);
    if (!name) return err(400, "a page needs a name");
    const f: any = await db.prepare("SELECT id FROM eng_folders WHERE id = ?").bind(Number(b.folder_id) || 0).first();
    if (!f) return err(400, "no such folder");
    const dup = await db.prepare("SELECT id FROM eng_pages WHERE folder_id = ? AND name = ? COLLATE NOCASE").bind(f.id, name).first();
    if (dup) return err(409, `${name} is already in this folder`);
    const r = await db.prepare("INSERT INTO eng_pages (folder_id, name, notes, data, by, at, edited_by, edited_at) VALUES (?,?,?,?,?,?,?,?)")
      .bind(f.id, name, "", null, by, at, by, at).run();
    return json({ ok: true, id: r.meta.last_row_id, name });
  }
  x = p.match(/^\/api\/eng\/pages\/(\d+)$/);
  if (x && m === "PUT") {
    const cur: any = await db.prepare("SELECT * FROM eng_pages WHERE id = ?").bind(+x[1]).first();
    if (!cur) return err(404, "no such page");
    const name = b.name !== undefined ? clean(b.name) : cur.name;
    if (!name) return err(400, "a page needs a name");
    const notes = b.notes !== undefined ? String(b.notes ?? "").slice(0, NOTES_MAX) : cur.notes;
    let data = cur.data;
    if (b.data !== undefined) {
      data = JSON.stringify(tableData(b.data));
      if (data.length > DATA_MAX) return err(413, "the table is too big");
    }
    await db.prepare("UPDATE eng_pages SET name = ?, notes = ?, data = ?, edited_by = ?, edited_at = ? WHERE id = ?")
      .bind(name, notes, data, by, at, +x[1]).run();
    return json({ ok: true });
  }
  if (x && m === "DELETE") {
    if (!me.developer) return err(403, "only Developers delete pages");
    await db.batch([db.prepare("DELETE FROM eng_current WHERE page_id = ?").bind(+x[1]), db.prepare("DELETE FROM eng_pages WHERE id = ?").bind(+x[1])]);
    return json({ ok: true });
  }

  x = p.match(/^\/api\/eng\/pages\/(\d+)\/current$/);
  if (x && m === "POST") {
    const pg = await db.prepare("SELECT id FROM eng_pages WHERE id = ?").bind(+x[1]).first();
    if (!pg) return err(404, "no such page");
    const rows = Array.isArray(b.rows) ? b.rows : [];
    if (!rows.length) return err(400, "no rows");
    if (rows.length > ROWS_MAX) return err(413, `at most ${ROWS_MAX} rows at a time`);
    const ok: any[] = [];
    for (let i = 0; i < rows.length; i++) {
      const r = row(rows[i]);
      if (!r.ok) return err(400, rows.length > 1 ? `row ${i + 1}: ${r.why}` : r.why);
      ok.push(r.v);
    }
    const ins = db.prepare("INSERT INTO eng_current (page_id, psi, temp_c, peak_a, cont_a, note, by, at) VALUES (?,?,?,?,?,?,?,?)");
    const st = ok.map((v) => ins.bind(+x![1], v.psi, v.temp_c, v.peak_a, v.cont_a, v.note, by, at));
    st.push(db.prepare("UPDATE eng_pages SET edited_by = ?, edited_at = ? WHERE id = ?").bind(by, at, +x[1]));
    for (let i = 0; i < st.length; i += 90) await db.batch(st.slice(i, i + 90));
    return json({ ok: true, added: ok.length });
  }
  x = p.match(/^\/api\/eng\/current\/(\d+)$/);
  if (x && m === "PUT") {
    const r = row(b);
    if (!r.ok) return err(400, r.why);
    const v = r.v;
    const u = await db.prepare("UPDATE eng_current SET psi = ?, temp_c = ?, peak_a = ?, cont_a = ?, note = ?, by = ?, at = ? WHERE id = ?")
      .bind(v.psi, v.temp_c, v.peak_a, v.cont_a, v.note, by, at, +x[1]).run();
    return u.meta.changes ? json({ ok: true }) : err(404, "no such row");
  }
  if (x && m === "DELETE") {
    const u = await db.prepare("DELETE FROM eng_current WHERE id = ?").bind(+x[1]).run();
    return u.meta.changes ? json({ ok: true }) : err(404, "no such row");
  }
  return err(404, "not found");
}
