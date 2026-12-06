// history.ts - every page's own version control (01.12, Yuval: "like git, just like the projects"): a system page and a
// test plan each keep their commits. A save that changes the page writes one commit: who, when, a message written
// from the change, the optional note typed with it, and the page as it stood after it (a snapshot). The first commit
// of a page that was there before this history is its base: the page as it was, by whoever edited it last.
// Projects keep their history inside their own page (the arch-ref tool) and are not here.
//
//   GET  /api/history?page=system:<id>|plan:<id>   the page's commits, newest first (no snapshots)
//   GET  /api/history/<n>                          one commit with its snapshot and its parent's (the diff is drawn on the page)
//   POST /api/history/<n>/revert  {mode, note}     Developers: mode "undo" takes back what that commit changed, as a new
//                                                  commit (refused for a field changed again since); "restore" puts the
//                                                  whole page back as it was at that commit

type Db = D1Database;
export type Snap = Record<string, any>;
export type HistMe = { name: string; developer: boolean };

const json = (o: unknown, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
const err = (status: number, msg: string) => json({ error: msg }, status);
const now = () => new Date().toISOString().slice(0, 19);
const same = (a: any, b: any) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
const cut = (s: any, n = 60) => { s = String(s ?? "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };

// ---- what a page is
const SYS_LABEL: Record<string, string> = { kind: "Kind", vehicle: "Vehicle", reqs: "Customer requirements", budget: "Budget",
  updates: "Updates", compressor: "Compressor" };
const PLAN_LABEL: Record<string, string> = { title: "Title", system: "System", project: "Project", data: "Plan" };

export function systemSnap(r: any): Snap {
  let updates: any[] = [];
  try { updates = JSON.parse(r.updates || "[]"); } catch { /* keep none */ }
  return { kind: r.kind || "", vehicle: r.vehicle || "", reqs: r.reqs || "", budget: r.budget || "", updates,
    compressor: r.compressor || null, count: r.compressor ? r.count || 1 : null };
}
export function planSnap(r: any): Snap {
  let data: any = {};
  try { data = JSON.parse(r.data || "{}"); } catch { /* keep empty */ }
  return { title: r.title || "", system: r.system || "", project: r.project || "", data };
}

// ---- the message, written from the change
function planMsg(a: any, b: any): string[] {
  const out: string[] = [];
  if (!same(a?.settings, b?.settings)) out.push("settings");
  const da: any[] = a?.days || [], db: any[] = b?.days || [];
  const n = Math.max(da.length, db.length);
  for (let i = 0; i < n; i++) {
    const x = da[i], y = db[i], name = (y || x)?.name || `Day ${i + 1}`;
    if (!x) { out.push(`${name} added`); continue; }
    if (!y) { out.push(`${name} removed`); continue; }
    if (same(x, y)) continue;
    const parts: string[] = [];
    const sa: any[] = x.steps || [], sb: any[] = y.steps || [];
    if (sb.length > sa.length) parts.push(`${sb.length - sa.length} step${sb.length - sa.length > 1 ? "s" : ""} added`);
    if (sb.length < sa.length) parts.push(`${sa.length - sb.length} step${sa.length - sb.length > 1 ? "s" : ""} removed`);
    const ch = sa.slice(0, Math.min(sa.length, sb.length)).filter((s, j) => !same(s, sb[j])).length;
    if (ch) parts.push(`${ch} step${ch > 1 ? "s" : ""} edited`);
    if (!same(x.runs, y.runs)) parts.push("tests edited");
    if (x.name !== y.name) parts.push(`renamed from ${x.name}`);
    if (x.date !== y.date) parts.push("date");
    out.push(`${name}: ${parts.length ? parts.join(", ") : "edited"}`);
  }
  return out;
}
export function message(kind: "system" | "plan", a: Snap | null, b: Snap): string {
  if (!a) return kind === "plan" ? `Created ${cut(b.title)}` : "Created";
  const out: string[] = [];
  if (kind === "system") {
    if (!same(a.updates, b.updates)) {
      const added = (b.updates || []).length - (a.updates || []).length;
      const gone = added < 0 ? (a.updates || []).find((u: any) => !(b.updates || []).some((v: any) => v.at === u.at && v.by === u.by)) : null;
      out.push(added > 0 ? `Update added: ${cut(b.updates[0]?.text)}` : gone ? `Update removed: ${cut(gone.text)}` : "Updates edited");
    }
    for (const k of ["reqs", "budget", "kind", "vehicle"]) if (!same(a[k], b[k])) out.push(`${SYS_LABEL[k]} edited`);
    if (!same(a.compressor, b.compressor) || !same(a.count, b.count))
      out.push(b.compressor ? `Compressor: ${b.compressor} × ${b.count}` : "Compressor removed");
  } else {
    if (a.title !== b.title) out.push(`Renamed to ${cut(b.title)}`);
    if (a.system !== b.system) out.push(b.system ? `System: ${b.system}` : "System removed");
    if (a.project !== b.project) out.push(b.project ? `Project: ${b.project}` : "Project removed");
    if (!same(a.data, b.data)) out.push(...planMsg(a.data, b.data));
  }
  return cut(out.join(" · ") || "Saved", 200);
}

// ---- writing commits
async function last(db: Db, page: string): Promise<any> {
  return db.prepare("SELECT * FROM page_commits WHERE page = ? ORDER BY id DESC LIMIT 1").bind(page).first();
}
// The commit for a save: call with the page as it was (null: new) and as it is now. A page with no commits yet gets its
// base first. Nothing changed -> no commit.
export async function record(db: Db, page: string, before: Snap | null, after: Snap, by: string, note?: string,
  base?: { by: string; at: string }, msg?: string): Promise<number | null> {
  if (before && same(before, after)) return null;
  const prev = await last(db, page);
  if (!prev && before) await db.prepare("INSERT INTO page_commits (page, at, by, msg, note, snap) VALUES (?,?,?,?,?,?)")
    .bind(page, base?.at || now(), base?.by || "", "As it was before the history began", "", JSON.stringify(before)).run();
  const kind = page.startsWith("plan:") ? "plan" : "system";
  const r = await db.prepare("INSERT INTO page_commits (page, at, by, msg, note, snap) VALUES (?,?,?,?,?,?)")
    .bind(page, now(), by, msg || message(kind, before, after), cut(note, 500), JSON.stringify(after)).run();
  return Number(r.meta.last_row_id);
}

// ---- reading the page now, and putting a snapshot back
async function current(db: Db, page: string): Promise<{ row: any; snap: Snap } | null> {
  const [kind, id] = [page.slice(0, page.indexOf(":")), page.slice(page.indexOf(":") + 1)];
  if (kind === "system") {
    const row: any = await db.prepare("SELECT * FROM systems WHERE id = ?").bind(id).first();
    return row ? { row, snap: systemSnap(row) } : null;
  }
  const row: any = await db.prepare("SELECT * FROM test_plans WHERE id = ?").bind(Number(id)).first();
  return row ? { row, snap: planSnap(row) } : null;
}
async function write(db: Db, page: string, s: Snap, by: string): Promise<void> {
  const id = page.slice(page.indexOf(":") + 1), t = now();
  if (page.startsWith("system:"))
    await db.prepare(`UPDATE systems SET kind = ?, vehicle = ?, reqs = ?, budget = ?, updates = ?, compressor = ?, count = ?,
      edited = ?, edited_by = ? WHERE id = ?`).bind(s.kind, s.vehicle, s.reqs, s.budget, JSON.stringify(s.updates || []),
      s.compressor || null, s.compressor ? s.count || 1 : null, t, by, id).run();
  else
    await db.prepare(`UPDATE test_plans SET title = ?, system = ?, project = ?, data = ?, edited_by = ?, edited_at = ? WHERE id = ?`)
      .bind(s.title, s.system, s.project, JSON.stringify(s.data ?? {}), by, t, Number(id)).run();
}

const PAGE_RE = /^(system:.{1,80}|plan:\d{1,9})$/;
const LABEL = (page: string, k: string) => (page.startsWith("plan:") ? PLAN_LABEL : SYS_LABEL)[k] || k;

export async function history(req: Request, db: Db, url: URL, me: HistMe): Promise<Response | null> {
  const p = url.pathname, m = req.method;
  if (!p.startsWith("/api/history")) return null;
  if (p === "/api/history" && m === "GET") {
    const page = url.searchParams.get("page") || "";
    if (!PAGE_RE.test(page)) return err(400, "page = system:<id> or plan:<id>");
    const { results } = await db.prepare("SELECT id, at, by, msg, note FROM page_commits WHERE page = ? ORDER BY id DESC LIMIT 500").bind(page).all();
    return json({ page, commits: (results as any[]).map((c) => ({ ...c, at: c.at + "Z" })) });
  }
  const x = p.match(/^\/api\/history\/(\d+)(\/revert)?$/);
  if (!x) return null;
  const c: any = await db.prepare("SELECT * FROM page_commits WHERE id = ?").bind(Number(x[1])).first();
  if (!c) return err(404, "no such commit");
  const parent: any = await db.prepare("SELECT snap FROM page_commits WHERE page = ? AND id < ? ORDER BY id DESC LIMIT 1").bind(c.page, c.id).first();
  if (!x[2] && m === "GET")
    return json({ commit: { id: c.id, page: c.page, at: c.at + "Z", by: c.by, msg: c.msg, note: c.note },
      snap: JSON.parse(c.snap), parent: parent ? JSON.parse(parent.snap) : null });
  if (!x[2] || m !== "POST") return err(405, "GET a commit, or POST /revert");
  if (!me.developer) return err(403, "developers only");
  const b = (await req.json().catch(() => ({}))) as any;
  const cur = await current(db, c.page);
  if (!cur) return err(404, "the page is gone");
  const at = c.at.slice(0, 16).replace("T", " ");
  let next: Snap, msg: string;
  if (b.mode === "restore") {
    next = JSON.parse(c.snap);
    msg = `Restored the version of ${at} (#${c.id})`;
  } else {
    if (!parent) return err(400, "the first commit has nothing before it to go back to");
    const was = JSON.parse(parent.snap), then = JSON.parse(c.snap);
    next = { ...cur.snap };
    const clash: string[] = [];
    for (const k of new Set([...Object.keys(was), ...Object.keys(then)])) {
      if (same(was[k], then[k])) continue;
      if (!same(cur.snap[k], then[k])) { clash.push(LABEL(c.page, k)); continue; }
      next[k] = was[k];
    }
    if (c.page.startsWith("system:") && (!same(was.compressor, then.compressor) || !same(was.count, then.count))) next.count = next.compressor ? next.count : null;
    if (clash.length) return json({ error: "changed", fields: clash,
      message: `${clash.join(", ")} changed again after this commit: restore a version instead.` }, 409);
    msg = `Reverted #${c.id}: ${cut(c.msg, 120)}`;
  }
  if (same(next, cur.snap)) return err(400, "the page is already like that");
  await write(db, c.page, next, me.name);
  const id = await record(db, c.page, cur.snap, next, me.name, b.note,
    { by: cur.row.edited_by || "", at: (cur.row.edited || cur.row.edited_at || now()).replace(/Z$/, "") }, msg);
  return json({ ok: true, commit: id });
}
