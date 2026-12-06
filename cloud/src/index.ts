/**
 * whilx-datacenter: the online Whilx Data Center (site in ../site, served by the ASSETS binding).
 *
 * Who is asking (Yuval 26.11: "sign in is just by name for now ... not actual mail, no real verifications")
 *   A person picks their name from the staff list (D1 people) on the sign-in page; a cookie (wx_who) remembers it.
 *   No password, no check: whoever knows the address can pick any name. Developer = people.developer; everyone
 *   else is a Viewer of their group (Engineering | Business). Developers edit the list on the Profile page.
 *   Laptops (the local Data Center, the release script) send Authorization: Bearer UPLOAD_TOKEN to /api/ingest and
 *   /api/package: only they can add data.
 *
 * Store
 *   R2  logs/<id>/{log.xlsx|log.xlsm|log.csv, view.html, record.json}, packages/<kind>-<version>.zip
 *   D1  profiles, logs (the local index row), runs (every inflate / deflate with its curve), systems, downloads,
 *       blobs (the tire shapes and performance maps the dashboards pull) (schema.sql)
 *   R2  also shapes/<id>.json and perf/rates.json (blobs)
 *   R2  projects/<id>/page.html: a project's System Architecture page (D1 projects), templates/blank.html (30.11)
 *   D1  eng_folders, eng_pages, eng_current: the Engineering database (src/eng.ts, 30.11)
 *   R2  reports/<id>.html + D1 reports: an analysis across logs, sent by a laptop (tools/Reports, 03.12)
 */
import { engineering } from "./eng";
import { plans } from "./plans";
import { perfmodel } from "./perfmodel";
import { history, record, systemSnap } from "./history";
import { ask, chats } from "./ask";

export interface Env {
  ASSETS: Fetcher;
  STORE: R2Bucket;
  DB: D1Database;
  UPLOAD_TOKEN?: string;
  ANTHROPIC_API_KEY?: string;      // the home page assistant (src/ask.ts), a Worker secret
  STORE_WARN_GB?: string;
  STORE_MAX_GB?: string;
}

// ------------------------------------------------------------------ store size (Yuval 26.11: alert, aim for up to 7 GB)
// R2 is free up to 10 GB. Developers see a warning from STORE_WARN_GB; above STORE_MAX_GB new logs and packages are
// refused (507), so the bill stays at 0. Size = every log file + record (logs.files) + every package (downloads.size).
const GB = 1024 ** 3;
async function storeBytes(env: Env): Promise<number> {
  const a: any = await env.DB.prepare("SELECT COALESCE(SUM(j.value), 0) AS b FROM logs, json_each(logs.files) AS j").first();
  const b: any = await env.DB.prepare("SELECT COALESCE(SUM(size), 0) AS b FROM downloads").first();
  const c: any = await env.DB.prepare("SELECT COALESCE(SUM(size), 0) AS b FROM blobs").first();
  const d: any = await env.DB.prepare("SELECT COALESCE(SUM(size + files_size), 0) AS b FROM projects").first();
  const e: any = await env.DB.prepare("SELECT COALESCE(SUM(size), 0) AS b FROM reports").first();
  return Number(a?.b || 0) + Number(b?.b || 0) + Number(c?.b || 0) + Number(d?.b || 0) + Number(e?.b || 0);
}
const limits = (env: Env) => ({ warn: Number(env.STORE_WARN_GB || 6) * GB, max: Number(env.STORE_MAX_GB || 7) * GB });
async function roomFor(env: Env, add: number, replaces: number): Promise<Response | null> {
  const used = await storeBytes(env), { max } = limits(env);
  if (used - replaces + add <= max) return null;
  return err(507, `store full: ${(used / GB).toFixed(2)} GB used, cap ${(max / GB).toFixed(1)} GB (STORE_MAX_GB). Delete old data or raise the cap.`);
}

const LOG_FILES = ["log.xlsx", "log.xlsm", "log.csv", "view.html"];
const SKINS = ["whilx", "dark", "light", "halva", "halva-night"];
const GROUPS = ["Engineering", "Business"];
const KINDS = ["dashboard", "full"];
const KEEP_PACKAGES = 3;                         // per kind; ~50 MB a pair, so pushes never fill the store
const GITHUB_REPO = "https://github.com/PeakyBlinder2/Whilx_Software";
const ID_RE = /^[0-9]{6}_[0-9]{6}_[a-z0-9]{1,40}$/;
const RID_RE = /^[0-9]{6}_[a-z0-9_]{1,60}$/;      // a report: yymmdd_<words>

type Me = { name: string; developer: boolean; mode: "developer" | "viewer"; grp: string; profile: any; isNew: boolean };

const json = (o: unknown, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
const err = (status: number, msg: string) => json({ error: msg }, status);
const now = () => new Date().toISOString().slice(0, 19);

// ------------------------------------------------------------------ sign-in by name
const COOKIE = "wx_who";
const nameOf = (req: Request): string => {
  const m = (req.headers.get("cookie") || "").match(/(?:^|;\s*)wx_who=([^;]*)/);
  try { return m ? decodeURIComponent(m[1]).trim() : ""; } catch { return ""; }
};
const cookie = (v: string, maxAge: number) =>
  `${COOKIE}=${encodeURIComponent(v)}; Path=/; Max-Age=${maxAge}; SameSite=Lax; Secure; HttpOnly`;

async function who(req: Request, env: Env): Promise<Me | null> {
  const name = nameOf(req);
  if (!name) return null;
  const person: any = await env.DB.prepare("SELECT * FROM people WHERE name = ?").bind(name).first();
  if (!person) return null;                         // taken off the list: signed out
  let profile: any = await env.DB.prepare("SELECT * FROM profiles WHERE name = ?").bind(name).first();
  const isNew = !profile;
  if (isNew) {
    profile = { name, skin: "whilx", layout: "{}", view_as: "", created: now(), seen: now() };
    await env.DB.prepare("INSERT INTO profiles (name, skin, layout, view_as, created, seen) VALUES (?,?,?,?,?,?)")
      .bind(name, "whilx", "{}", "", profile.created, profile.seen).run();
  }
  const developer = !!person.developer;
  const mode = developer && profile.view_as !== "viewer" ? "developer" : "viewer";
  return { name, developer, mode, grp: person.grp, profile, isNew };
}

async function people(req: Request, env: Env, p: string): Promise<Response | null> {
  if (p === "/api/people" && req.method === "GET") {           // the sign-in drop-down (names only)
    const { results } = await env.DB.prepare("SELECT name, grp FROM people ORDER BY name").all();
    return json({ people: results });
  }
  if (p === "/api/signin" && req.method === "POST") {
    const b = (await req.json().catch(() => ({}))) as any;
    const name = String(b.name || "").trim();
    const person = await env.DB.prepare("SELECT name FROM people WHERE name = ?").bind(name).first();
    if (!person) return err(404, "not on the list");
    return new Response(JSON.stringify({ ok: true }), { headers: { "content-type": "application/json", "set-cookie": cookie(name, 31536000) } });
  }
  if (p === "/api/signout" && req.method === "POST")
    return new Response(JSON.stringify({ ok: true }), { headers: { "content-type": "application/json", "set-cookie": cookie("", 0) } });
  return null;
}

function tokenOk(req: Request, env: Env): boolean {
  const t = (req.headers.get("authorization") || "").replace(/^Bearer\s+/i, "");
  if (!env.UPLOAD_TOKEN || t.length !== env.UPLOAD_TOKEN.length) return false;
  let d = 0;
  for (let i = 0; i < t.length; i++) d |= t.charCodeAt(i) ^ env.UPLOAD_TOKEN.charCodeAt(i);
  return d === 0;
}

// ------------------------------------------------------------------ laptops: logs and packages in
// Files go in raw, one PUT each, streamed straight into R2: the free plan's ~10 ms CPU per request can't afford
// decoding base64 or parsing big JSON (26.11: "Worker exceeded CPU time limit" on base64 logs). Then one small POST
// with the index row and the file sizes writes D1.
const INGEST_FILES = [...LOG_FILES, "record.json"];
const typeOf = (n: string) => n.endsWith(".html") ? "text/html; charset=utf-8" : n.endsWith(".csv") ? "text/csv"
  : n.endsWith(".json") ? "application/json" : "application/octet-stream";

async function ingestFile(req: Request, env: Env, id: string, name: string): Promise<Response> {
  if (!ID_RE.test(id) || !INGEST_FILES.includes(name)) return err(400, "bad id or file name");
  const len = Number(req.headers.get("content-length") || "-1");
  if (!(len >= 0) || !req.body) return err(411, "content-length needed");
  const prev: any = await env.DB.prepare("SELECT files FROM logs WHERE id = ?").bind(id).first();
  const old = prev ? Number(JSON.parse(prev.files)[name] || 0) : 0;
  const full = await roomFor(env, len, old);
  if (full) return full;
  await env.STORE.put(`logs/${id}/${name}`, req.body, { httpMetadata: { contentType: typeOf(name) } });
  return json({ ok: true, id, name, size: len });
}

// ------------------------------------------------------------------ runs: every inflate / deflate with its curve (29.11)
// One row a run (cloud_push.runs_of on a laptop, runsOf in site/js/upload.js), so a system page can ask "which runs went
// through 110 -> 100 PSI, and how long did that part take" without opening any record.
const KINDS_RUN = ["inflate", "deflate"];
const MAX_RUNS = 2000, MAX_CURVE = 800;
const numOr = (v: any) => (typeof v === "number" && isFinite(v) ? v : null);

async function saveRuns(env: Env, id: string, runs: any): Promise<number> {
  if (!Array.isArray(runs)) return -1;                       // an older client: the log's runs are left as they are
  const st: D1PreparedStatement[] = [env.DB.prepare("DELETE FROM runs WHERE log_id = ?").bind(id)];
  const ins = env.DB.prepare(`INSERT OR REPLACE INTO runs (log_id, unit, n, system, kind, date, at, tire, tire_l, p0, p1, temp, flow, rate, curve, temp1)
    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`);
  for (const r of runs.slice(0, MAX_RUNS)) {
    const c = Array.isArray(r?.curve) ? r.curve.slice(0, MAX_CURVE).filter((x: any) => Array.isArray(x) && x.length === 2
      && isFinite(x[0]) && isFinite(x[1])).map((x: any) => [Number(x[0]), Number(x[1])]) : [];
    if (!KINDS_RUN.includes(r?.kind) || c.length < 2 || !Number.isInteger(r?.n)) continue;
    st.push(ins.bind(id, String(r.unit || "").slice(0, 20), r.n, String(r.system || "").slice(0, 80), r.kind,
      String(r.date || "").slice(0, 10), String(r.at || "").slice(0, 8), String(r.tire || "").slice(0, 60), numOr(r.tire_l),
      numOr(r.p0), numOr(r.p1), numOr(r.temp), numOr(r.flow), numOr(r.rate), JSON.stringify(c), numOr(r.temp1)));
  }
  await env.DB.batch(st);
  return st.length - 1;
}

// The time a one-way curve [[PSI, s], ...] was at pressure p: straight between its points; null outside it.
function timeAt(c: number[][], p: number): number | null {
  for (let i = 1; i < c.length; i++) {
    const [pa, ta] = c[i - 1], [pb, tb] = c[i];
    if ((pa <= p && p <= pb) || (pb <= p && p <= pa)) return pa === pb ? ta : ta + (tb - ta) * (p - pa) / (pb - pa);
  }
  return null;
}

const SLACK_PSI = 0.25;                         // a run that stopped this close to an asked level still passed it (first guess)
const PART_MIN_PSI = 1, PART_MIN_FRAC = 0.25;   // a partial run covers at least this much of the range (first guesses)

async function similarRuns(env: Env, system: string, url: URL): Promise<Response> {
  const kind = url.searchParams.get("kind") || "";
  const from = Number(url.searchParams.get("from")), to = Number(url.searchParams.get("to"));
  if (!KINDS_RUN.includes(kind) || !isFinite(from) || !isFinite(to) || url.searchParams.get("from") === null || url.searchParams.get("to") === null)
    return err(400, "kind (inflate | deflate), from and to [PSI] needed");
  if (kind === "inflate" ? !(to > from) : !(to < from))
    return err(400, kind === "inflate" ? "an inflate goes up: To must be above From" : "a deflate goes down: To must be below From");
  const lo = Math.min(from, to), hi = Math.max(from, to), span = hi - lo;
  const { results } = await env.DB.prepare(
    `SELECT r.*, json_extract(l.row, '$.name') AS lname, json_extract(l.row, '$.title') AS ltitle, json_extract(l.row, '$.units') AS lunits
     FROM runs r LEFT JOIN logs l ON l.id = r.log_id
     WHERE r.system = ? AND r.kind = ? AND MIN(r.p0, r.p1) <= ? AND MAX(r.p0, r.p1) >= ? ORDER BY r.log_id DESC, r.unit, r.n LIMIT 1500`)
    .bind(system, kind, hi, lo).all();
  const full: any[] = [], partial: any[] = [];
  for (const r of results as any[]) {
    const c: number[][] = JSON.parse(r.curve);
    const ps = c.map((x) => x[0]), cmin = Math.min(...ps), cmax = Math.max(...ps);
    const isFull = cmin <= lo + SLACK_PSI && cmax >= hi - SLACK_PSI;
    const a = Math.max(lo, cmin), b = Math.min(hi, cmax);     // the part of the range this run covers
    if (!isFull && b - a < Math.max(PART_MIN_PSI, PART_MIN_FRAC * span)) continue;
    const [pf, pt] = kind === "inflate" ? [a, b] : [b, a];
    const tf = timeAt(c, pf), tt = timeAt(c, pt);
    if (tf === null || tt === null || tt <= tf) continue;
    let unitName = r.unit;
    try { const u = (JSON.parse(r.lunits || "[]") as any[]).find((x) => x.id === r.unit); if (u?.name) unitName = u.name; } catch { /* the id */ }
    const row = { log_id: r.log_id, log: r.lname || r.ltitle || r.log_id, unit: r.unit, unit_name: unitName, n: r.n,
      date: r.date, at: r.at, tire: r.tire, tire_l: r.tire_l, p0: r.p0, p1: r.p1, temp: r.temp, flow: r.flow, rate: r.rate,
      from: Math.round(pf * 100) / 100, to: Math.round(pt * 100) / 100, secs: Math.round((tt - tf) * 10) / 10,
      psi_min: Math.round(Math.abs(pt - pf) / (tt - tf) * 60 * 100) / 100 };
    (isFull ? full : partial).push(row);
  }
  partial.sort((x, y) => Math.abs(y.to - y.from) - Math.abs(x.to - x.from));
  const secs = full.map((x) => x.secs).sort((x, y) => x - y);
  const median = secs.length ? (secs.length % 2 ? secs[(secs.length - 1) / 2] : (secs[secs.length / 2 - 1] + secs[secs.length / 2]) / 2) : null;
  return json({ system, kind, from, to, slack_psi: SLACK_PSI, partial_min: { psi: PART_MIN_PSI, frac: PART_MIN_FRAC },
    full, partial: partial.slice(0, 200),
    summary: { runs: full.length, logs: new Set(full.map((x) => x.log_id)).size, median_s: median,
      min_s: secs.length ? secs[0] : null, max_s: secs.length ? secs[secs.length - 1] : null } });
}

// ------------------------------------------------------------------ blobs: tire shapes and performance maps (29.11)
// The laptop Data Center sends them (cloud_push.push_blobs); every dashboard pulls the new ones at its start
// (Whilx_Software dash/dc_pull.py: GET /api/pull, then GET /api/blob/<key>).
const BLOB_RE = /^(shapes\/[A-Za-z0-9_-]{1,80}\.json|perf\/rates\.json)$/;

async function putBlob(req: Request, env: Env, key: string): Promise<Response> {
  if (!BLOB_RE.test(key)) return err(400, "bad key");
  if (req.method === "DELETE") {
    await env.STORE.delete(key);
    await env.DB.prepare("DELETE FROM blobs WHERE key = ?").bind(key).run();
    return json({ ok: true, key });
  }
  const len = Number(req.headers.get("content-length") || "-1");
  if (!(len > 0) || !req.body) return err(411, "content-length needed");
  if (len > 20 * 1024 * 1024) return err(413, "larger than 20 MB");
  const prev: any = await env.DB.prepare("SELECT size FROM blobs WHERE key = ?").bind(key).first();
  const full = await roomFor(env, len, Number(prev?.size || 0));
  if (full) return full;
  await env.STORE.put(key, req.body, { httpMetadata: { contentType: "application/json" } });
  await env.DB.prepare("INSERT OR REPLACE INTO blobs (key, updated, size) VALUES (?,?,?)").bind(key, now(), len).run();
  return json({ ok: true, key, size: len });
}

async function pull(env: Env, p: string): Promise<Response | null> {
  if (p === "/api/pull") {
    const { results } = await env.DB.prepare("SELECT key, updated, size FROM blobs ORDER BY key").all();
    return json({ blobs: results, at: now() });
  }
  const m = p.match(/^\/api\/blob\/(.+)$/);
  if (m && BLOB_RE.test(m[1])) {
    const o = await env.STORE.get(m[1]);
    if (!o) return err(404, "no such file");
    return new Response(o.body, { headers: { "content-type": "application/json", "cache-control": "no-store" } });
  }
  return null;
}

// ------------------------------------------------------------------ a log's specs edited on the site (29.11)
// Name, purpose, tire size, tire volume [L], system, campaign: anyone signed in. log_edits keeps them, so a laptop
// sending the log again never undoes them: every ingest lays them over the incoming row (the volume and system on
// every unit of the log) and over its runs. The campaign and the tire are the exceptions: a laptop sets them too (the
// dashboard's pop-up, the log viewer: the row's campaign_at / tire_at), and the newer of the two stands.
const SPECS: Record<string, number> = { name: 120, purpose: 2000, tire: 60 };
const CAMPAIGN_MAX = 80;                        // campaigns.py MAX
type Edit = { name: string | null; purpose: string | null; tire: string | null; tire_l: number | null; perf_system: string | null;
  campaign: string | null; campaign_at: string | null; tire_at: string | null };
const EDIT_COLS = "name, purpose, tire, tire_l, perf_system, campaign, campaign_at, tire_at";
const campaignWins = (row: any, e: Edit) => e.campaign != null && (e.campaign_at || "") >= (row.campaign_at || "");
const tireWins = (row: any, e: Edit) => (e.tire != null || e.tire_l != null) && (e.tire_at || "") >= (row.tire_at || "");

function lay(row: any, e: Edit): any {
  const out = { ...row };
  const tw = tireWins(row, e);
  for (const k of Object.keys(SPECS)) if ((e as any)[k] != null && (k !== "tire" || tw)) out[k] = (e as any)[k];
  if (campaignWins(row, e)) { out.campaign = e.campaign; out.campaign_at = e.campaign_at; }
  if (tw && e.tire_at) out.tire_at = e.tire_at;
  const L = tw ? e.tire_l : null;
  if (L != null || e.perf_system != null) {
    out.units = (out.units || []).map((u: any) => ({ ...u, ...(L != null ? { tire_l: L } : {}),
      ...(e.perf_system != null ? { perf_system: e.perf_system } : {}) }));
    if (L != null) out.tire_l = L;
  }
  return out;
}
const systemsOf = (r: any) => [...new Set((r.units || []).map((u: any) => u.perf_system || u.system).filter(Boolean))].join(",");
const fixRuns = (env: Env, id: string, e: Edit) => env.DB.prepare(
  "UPDATE runs SET tire = COALESCE(?, tire), tire_l = COALESCE(?, tire_l), system = COALESCE(?, system) WHERE log_id = ?")
  .bind(e.tire, e.tire_l, e.perf_system, id);

async function withEdits(env: Env, id: string, row: any): Promise<{ row: any; edit: Edit | null }> {
  row = await tireNow(env, row);                             // a merged tire size reads as the one it became
  const e: any = await env.DB.prepare(`SELECT ${EDIT_COLS} FROM log_edits WHERE id = ?`).bind(id).first();
  if (e && e.campaign != null && !campaignWins(row, e)) {    // the laptop moved it since: its campaign stands
    await env.DB.prepare("UPDATE log_edits SET campaign = NULL, campaign_at = NULL WHERE id = ?").bind(id).run();
    e.campaign = e.campaign_at = null;
  }
  if (e && (e.tire != null || e.tire_l != null) && !tireWins(row, e)) {   // the laptop set its tire since: it stands
    await env.DB.prepare("UPDATE log_edits SET tire = NULL, tire_l = NULL, tire_at = NULL WHERE id = ?").bind(id).run();
    e.tire = e.tire_l = e.tire_at = null;
  }
  return e ? { row: lay(row, e), edit: e } : { row, edit: null };
}

async function editSpecs(req: Request, env: Env, id: string, me: Me): Promise<Response> {
  const x: any = await env.DB.prepare("SELECT row FROM logs WHERE id = ?").bind(id).first();
  if (!x) return err(404, "no such log");
  const b = (await req.json().catch(() => ({}))) as any;
  const v: Edit = { name: null, purpose: null, tire: null, tire_l: null, perf_system: null, campaign: null, campaign_at: null, tire_at: null };
  for (const [k, n] of Object.entries(SPECS)) (v as any)[k] = typeof b[k] === "string" ? b[k].trim().slice(0, n) : null;
  if (typeof b.campaign === "string" && b.campaign.trim()) {        // an existing campaign or a new name
    v.campaign = b.campaign.replace(/\s+/g, " ").trim().slice(0, CAMPAIGN_MAX).trim();
    v.campaign_at = now();
  }
  if (b.tire_l !== undefined && b.tire_l !== null && b.tire_l !== "") {
    const L = Number(b.tire_l);
    if (!(L >= 1 && L <= 2000)) return err(400, "the tire volume is in litres, 1 to 2000");
    v.tire_l = Math.round(L * 10) / 10;
  }
  if (typeof b.perf_system === "string" && b.perf_system) {
    const s = await env.DB.prepare("SELECT id FROM systems WHERE id = ?").bind(b.perf_system).first();
    if (!s) return err(400, "no such system");
    v.perf_system = b.perf_system;
  }
  if (Object.values(v).every((s) => s === null)) return err(400, "nothing to change");
  if (v.tire) v.tire = (await mergedMap(env))[tkey(v.tire)] || cleanSize(v.tire);
  if (v.tire != null || v.tire_l != null) v.tire_at = now();
  const prev: any = await env.DB.prepare(`SELECT ${EDIT_COLS} FROM log_edits WHERE id = ?`).bind(id).first();
  for (const k of Object.keys(v)) if ((v as any)[k] === null && prev) (v as any)[k] = prev[k];
  const old = JSON.parse(x.row);
  if (v.campaign != null && v.campaign_at === prev?.campaign_at && !campaignWins(old, v)) { v.campaign = v.campaign_at = null; }
  if ((v.tire != null || v.tire_l != null) && v.tire_at === prev?.tire_at && !tireWins(old, v)) { v.tire = v.tire_l = v.tire_at = null; }
  const row = lay(old, v);
  await env.DB.batch([
    env.DB.prepare(`INSERT INTO log_edits (id, ${EDIT_COLS}, by, at) VALUES (?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(id) DO UPDATE SET name=excluded.name, purpose=excluded.purpose, tire=excluded.tire, tire_l=excluded.tire_l,
        perf_system=excluded.perf_system, campaign=excluded.campaign, campaign_at=excluded.campaign_at, tire_at=excluded.tire_at,
        by=excluded.by, at=excluded.at`)
      .bind(id, v.name, v.purpose, v.tire, v.tire_l, v.perf_system, v.campaign, v.campaign_at, v.tire_at, me.name, now()),
    env.DB.prepare("UPDATE logs SET row = ?, systems = ?, campaign = ? WHERE id = ?").bind(JSON.stringify(row), systemsOf(row), row.campaign || "", id),
    fixRuns(env, id, v),
  ]);
  return json({ ok: true, id, name: row.name, purpose: row.purpose, tire: row.tire, tire_l: row.tire_l, perf_system: v.perf_system,
    campaign: row.campaign });
}

// ------------------------------------------------------------------ tires (29.11)
// The tires listed so far: a size and its volume [L]. The list is the tires table and every size a log carries (its
// most common volume), less the sizes merged into others. Anyone adds a tire (a laptop with its token: tires.py's
// waiting ones); developers rename one, change its volume or merge it into another, and every log with it follows.
// A size is matched without case and spaces (tkey, tires.py norm).
const TIRE_MAX = 60;
const tkey = (s: any) => String(s || "").replace(/\s+/g, "").toUpperCase();
const cleanSize = (s: any) => String(s || "").replace(/\s+/g, " ").trim().slice(0, TIRE_MAX).trim();
const litres = (v: any) => { const L = Number(v); return v !== null && v !== "" && L >= 1 && L <= 2000 ? Math.round(L * 10) / 10 : null; };

async function mergedMap(env: Env): Promise<Record<string, string>> {    // tkey(old size) -> the size it became
  const { results } = await env.DB.prepare("SELECT src_key, dst FROM tire_merged").all();
  return Object.fromEntries((results as any[]).map((m) => [m.src_key, m.dst]));
}

async function tireNow(env: Env, row: any): Promise<any> {
  if (!row || !row.tire) return row;
  const into = (await mergedMap(env))[tkey(row.tire)];
  return into ? { ...row, tire: into } : row;
}

async function tireList(env: Env): Promise<{ tires: any[]; merged: Record<string, string> }> {
  const { results: listed } = await env.DB.prepare("SELECT key, size, tire_l, by, at FROM tires").all();
  const { results: onLogs } = await env.DB.prepare(
    "SELECT json_extract(row, '$.tire') AS size, json_extract(row, '$.tire_l') AS L FROM logs WHERE COALESCE(json_extract(row, '$.tire'), '') != ''").all();
  const { results: m } = await env.DB.prepare("SELECT src, src_key, dst FROM tire_merged").all();
  const mk = Object.fromEntries((m as any[]).map((x) => [x.src_key, x.dst]));
  const by: Record<string, any> = {};
  for (const t of listed as any[]) by[t.key] = { size: t.size, tire_l: t.tire_l, logs: 0, by: t.by, at: t.at, vols: {} };
  for (const l of onLogs as any[]) {
    const size = mk[tkey(l.size)] || cleanSize(l.size), k = tkey(size);
    const t = by[k] || (by[k] = { size, tire_l: null, logs: 0, by: "", at: "", vols: {} });
    t.logs++;
    const L = litres(l.L);
    if (L != null) t.vols[L] = (t.vols[L] || 0) + 1;
  }
  const tires = Object.values(by).map((t: any) => {
    const mode = Object.entries(t.vols).sort((a: any, b: any) => b[1] - a[1])[0];
    return { size: t.size, tire_l: t.tire_l ?? (mode ? Number(mode[0]) : null), logs: t.logs, by: t.by, at: t.at };
  }).filter((t) => t.tire_l != null).sort((a, b) => a.size.localeCompare(b.size));
  return { tires, merged: Object.fromEntries((m as any[]).map((x) => [x.src, x.dst])) };
}

async function addTire(req: Request, env: Env, by: string): Promise<Response> {
  const b = (await req.json().catch(() => ({}))) as any;
  let size = cleanSize(b.size);
  const L = litres(b.tire_l);
  if (!size) return err(400, "a tire needs its size");
  if (L == null) return err(400, "the tire volume is in litres, 1 to 2000");
  size = (await mergedMap(env))[tkey(size)] || size;
  const have = (await tireList(env)).tires.find((t) => tkey(t.size) === tkey(size));
  if (have && Math.abs(have.tire_l - L) > 0.05) return err(409, `${have.size} is already listed at ${have.tire_l} L`);
  if (have) return json({ ok: true, size: have.size, tire_l: have.tire_l, added: false });
  await env.DB.prepare("INSERT OR IGNORE INTO tires (key, size, tire_l, by, at) VALUES (?,?,?,?,?)").bind(tkey(size), size, L, by, now()).run();
  return json({ ok: true, size, tire_l: L, added: true });
}

// Every log whose tire is `from` gets `to` (size and volume) as a site edit, now: rows, runs and log_edits together.
async function moveLogsTire(env: Env, from: string, to: string, L: number, me: Me): Promise<number> {
  const { results } = await env.DB.prepare(
    "SELECT id, row FROM logs WHERE UPPER(REPLACE(COALESCE(json_extract(row, '$.tire'), ''), ' ', '')) = ?").bind(tkey(from)).all();
  const at = now(), st: D1PreparedStatement[] = [];
  for (const x of results as any[]) {
    const e: Edit = { name: null, purpose: null, tire: to, tire_l: L, perf_system: null, campaign: null, campaign_at: null, tire_at: at };
    const row = lay(JSON.parse(x.row), e);
    st.push(env.DB.prepare(`INSERT INTO log_edits (id, tire, tire_l, tire_at, by, at) VALUES (?,?,?,?,?,?)
      ON CONFLICT(id) DO UPDATE SET tire=excluded.tire, tire_l=excluded.tire_l, tire_at=excluded.tire_at, by=excluded.by, at=excluded.at`)
      .bind(x.id, to, L, at, me.name, at));
    st.push(env.DB.prepare("UPDATE logs SET row = ? WHERE id = ?").bind(JSON.stringify(row), x.id));
    st.push(fixRuns(env, x.id, e));
  }
  for (let i = 0; i < st.length; i += 90) await env.DB.batch(st.slice(i, i + 90));
  return (results as any[]).length;
}

// Developers: {size, new_size?, tire_l?} renames a tire or changes its volume; {from, into} merges one into another.
async function editTire(req: Request, env: Env, me: Me, merge: boolean): Promise<Response> {
  if (me.mode !== "developer") return err(403, "only developers change the tire list");
  const b = (await req.json().catch(() => ({}))) as any;
  const { tires } = await tireList(env);
  const find = (s: any) => tires.find((t) => tkey(t.size) === tkey(s));
  const old = find(merge ? b.from : b.size);
  if (!old) return err(404, "no such tire in the list");
  let to: string, L: number | null;
  if (merge) {
    const into = find(b.into);
    if (!into || tkey(into.size) === tkey(old.size)) return err(400, "merge it into another tire of the list");
    to = into.size; L = into.tire_l;
  } else {
    to = cleanSize(b.new_size || old.size); L = b.tire_l === undefined || b.tire_l === "" ? old.tire_l : litres(b.tire_l);
    if (!to) return err(400, "a tire needs its size");
    if (L == null) return err(400, "the tire volume is in litres, 1 to 2000");
    const clash = find(to);
    if (clash && tkey(clash.size) !== tkey(old.size)) return err(409, `${clash.size} is already in the list: merge into it instead`);
  }
  const st = [env.DB.prepare("DELETE FROM tires WHERE key = ?").bind(tkey(old.size)),
    env.DB.prepare("INSERT OR REPLACE INTO tires (key, size, tire_l, by, at) VALUES (?,?,?,?,?)").bind(tkey(to), to, L, me.name, now())];
  if (merge || tkey(to) !== tkey(old.size)) {               // the old size reads as the new one, also on a laptop's re-send
    st.push(env.DB.prepare("UPDATE tire_merged SET dst = ? WHERE dst = ?").bind(to, old.size));
    st.push(env.DB.prepare("INSERT OR REPLACE INTO tire_merged (src_key, src, dst, by, at) VALUES (?,?,?,?,?)")
      .bind(tkey(old.size), old.size, to, me.name, now()));
    st.push(env.DB.prepare("DELETE FROM tire_merged WHERE src_key = ?").bind(tkey(to)));
  }
  await env.DB.batch(st);
  const logs = await moveLogsTire(env, old.size, to, L as number, me);
  return json({ ok: true, from: old.size, size: to, tire_l: L, logs });
}

// ------------------------------------------------------------------ campaigns (29.11)
// Every campaign a log is in (a new one is just a new name on a log), and the logs moved to one, by their path in
// LOGS, for the laptops' pickers (dash/dc_pull.py, campaigns.merge). ?log=<id>: that log's campaign now.
async function campaigns(env: Env, url: URL): Promise<Response> {
  const { results: cs } = await env.DB.prepare(
    "SELECT campaign AS name, COUNT(*) AS logs, MAX(id) AS last FROM logs WHERE campaign != '' GROUP BY campaign ORDER BY name COLLATE NOCASE").all();
  const { results: moved } = await env.DB.prepare(
    "SELECT json_extract(row, '$.rel') AS rel, campaign, json_extract(row, '$.campaign_at') AS at FROM logs WHERE json_extract(row, '$.campaign_at') IS NOT NULL").all();
  const assigned: Record<string, [string, string]> = {};
  for (const m of moved as any[]) if (m.rel && m.campaign) assigned[m.rel] = [m.campaign, m.at];
  let current = null;
  const id = url.searchParams.get("log");
  if (id && ID_RE.test(id)) {
    const x: any = await env.DB.prepare("SELECT campaign, json_extract(row, '$.campaign_at') AS at FROM logs WHERE id = ?").bind(id).first();
    if (x) current = { campaign: x.campaign, at: x.at };
  }
  return json({ campaigns: cs, assigned, current });
}

async function ingest(req: Request, env: Env): Promise<Response> {
  const b = (await req.json()) as { id: string; row: any; files: Record<string, number>; runs?: any[]; by?: string };
  if (!b || !ID_RE.test(b.id || "") || !b.row || !b.files) return err(400, "id, row and files needed");
  const sizes: Record<string, number> = {};
  for (const [n, v] of Object.entries(b.files)) if (INGEST_FILES.includes(n)) sizes[n] = Number(v) || 0;
  const prev: any = await env.DB.prepare("SELECT files FROM logs WHERE id = ?").bind(b.id).first();
  const files = { ...(prev ? JSON.parse(prev.files) : {}), ...sizes };
  const { row: r, edit } = await withEdits(env, b.id, b.row);   // the site's edits stand
  const units = (r.units || []).map((u: any) => u.id).join(",");
  const systems = systemsOf(r);
  await env.DB.prepare(
    `INSERT INTO logs (id, date, start, title, campaign, type, units, systems, row, files, uploaded, by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
     ON CONFLICT(id) DO UPDATE SET date=excluded.date, start=excluded.start, title=excluded.title, campaign=excluded.campaign,
       type=excluded.type, units=excluded.units, systems=excluded.systems, row=excluded.row, files=excluded.files,
       uploaded=excluded.uploaded, by=CASE WHEN logs.by != '' THEN logs.by ELSE excluded.by END`)
    .bind(b.id, r.date || "", r.start || "", r.title || "", r.campaign || "", r.type || "", units, systems,
      JSON.stringify(r), JSON.stringify(files), now(), String(b.by || "").slice(0, 60)).run();
  const runs = await saveRuns(env, b.id, b.runs);
  if (edit) await fixRuns(env, b.id, edit).run();
  return json({ ok: true, id: b.id, files, runs });
}

async function putPackage(req: Request, env: Env, url: URL): Promise<Response> {
  const kind = url.searchParams.get("kind") || "";
  const version = (url.searchParams.get("version") || "").replace(/[^A-Za-z0-9._-]/g, "").slice(0, 40);
  const commit = (url.searchParams.get("commit") || "").replace(/[^0-9a-f]/g, "").slice(0, 40);
  if (!KINDS.includes(kind) || !version || !commit) return err(400, "kind, version and commit needed");
  const len = Number(req.headers.get("content-length") || "-1");
  if (!(len >= 0) || !req.body) return err(411, "content-length needed");
  const id = `${kind}-${version}`;
  const prev: any = await env.DB.prepare("SELECT size FROM downloads WHERE id = ?").bind(id).first();
  const full = await roomFor(env, len, Number(prev?.size || 0));
  if (full) return full;
  await env.STORE.put(`packages/${id}.zip`, req.body, { httpMetadata: { contentType: "application/zip" } });   // streamed
  await env.DB.prepare("INSERT OR REPLACE INTO downloads (id, kind, version, commit_, made, size, note) VALUES (?,?,?,?,?,?,?)")
    .bind(id, kind, version, commit, now(), len, (url.searchParams.get("note") || "").slice(0, 200)).run();
  // Every push to main makes a pair (.github/workflows/datacenter-packages.yml): keep the latest KEEP of each kind
  const { results: old } = await env.DB.prepare("SELECT id FROM downloads WHERE kind = ? ORDER BY made DESC LIMIT -1 OFFSET ?")
    .bind(kind, KEEP_PACKAGES).all();
  for (const o of old as any[]) {
    await env.STORE.delete(`packages/${o.id}.zip`);
    await env.DB.prepare("DELETE FROM downloads WHERE id = ?").bind(o.id).run();
  }
  return json({ ok: true, id, size: len, removed: (old as any[]).map((o) => o.id) });
}

// ------------------------------------------------------------------ laptops: a report in (03.12)
// A report is one self-contained HTML page (tools/Reports/*.py): body = the page, raw, streamed into R2; its row
// (title, campaign, system, summary, logs, made) travels URI-encoded JSON in X-Report. Sending it again replaces it.
async function putReport(req: Request, env: Env, id: string): Promise<Response> {
  if (!RID_RE.test(id)) return err(400, "bad report id");
  const len = Number(req.headers.get("content-length") || "-1");
  if (!(len > 0) || !req.body) return err(411, "content-length needed");
  if (len > PAGE_MAX) return err(413, "page too big");
  let m: any = {};
  try { m = JSON.parse(hdr(req, "x-report") || "{}"); } catch { return err(400, "X-Report: not JSON"); }
  const prev: any = await env.DB.prepare("SELECT size FROM reports WHERE id = ?").bind(id).first();
  const full = await roomFor(env, len, Number(prev?.size || 0));
  if (full) return full;
  await env.STORE.put(`reports/${id}.html`, req.body, { httpMetadata: { contentType: "text/html; charset=utf-8" } });
  const s = (v: any, n: number) => String(v ?? "").slice(0, n);
  const logs = Array.isArray(m.logs) ? m.logs.filter((x: any) => ID_RE.test(String(x))).slice(0, 500) : [];
  await env.DB.prepare(`INSERT INTO reports (id, title, campaign, system, summary, logs, made, uploaded, size) VALUES (?,?,?,?,?,?,?,?,?)
    ON CONFLICT(id) DO UPDATE SET title=excluded.title, campaign=excluded.campaign, system=excluded.system, summary=excluded.summary,
      logs=excluded.logs, made=excluded.made, uploaded=excluded.uploaded, size=excluded.size`)
    .bind(id, s(m.title, 160) || id, s(m.campaign, 160), s(m.system, 80), s(m.summary, 2000), JSON.stringify(logs), s(m.made, 25), now(), len).run();
  return json({ ok: true, id, size: len });
}

// ------------------------------------------------------------------ people: the site's API
// A log as the site shows it: its row, its files, when it came and who sent it, who last edited its specs.
const rowOf = (x: any) => ({ ...JSON.parse(x.row), files: JSON.parse(x.files), uploaded_cloud: x.uploaded,
  uploaded_by: x.by || "", edited_by: x.eby || "", edited_at: x.eat || "" });
const LOG_COLS = "l.row, l.files, l.uploaded, l.by, e.by AS eby, e.at AS eat FROM logs l LEFT JOIN log_edits e ON e.id = l.id";

async function api(req: Request, env: Env, url: URL, me: Me): Promise<Response> {
  const p = url.pathname;
  const dev = me.mode === "developer";
  const eng = await engineering(req, env.DB, p, me);   // the Engineering database (src/eng.ts)
  if (eng) return eng;
  const pl = await plans(req, env.DB, url, { name: me.name, developer: dev });   // the Test Planner's library (src/plans.ts)
  if (pl) return pl;
  const pmodel = await perfmodel(req, env, url, { name: me.name, developer: me.developer });   // Performance analysis (src/perfmodel.ts)
  if (pmodel) return pmodel;
  const hist = await history(req, env.DB, url, { name: me.name, developer: dev });   // every page's commits (src/history.ts)
  if (hist) return hist;

  if (p === "/api/chats" && req.method === "GET") return chats(env.DB, me.name);                                   // 06.12: one's last chats
  if (p === "/api/ask" && req.method === "POST") return ask(req, env.DB, env.ANTHROPIC_API_KEY, me.name);   // 06.12: the home page assistant
  if (p === "/api/me" && req.method === "GET") {
    const { skin, layout, view_as } = me.profile;
    const store = dev ? { bytes: await storeBytes(env), ...limits(env) } : null;   // the size alert, developers only
    // Visits (home page: "logs added since your last visit"): a page opened 30 min or more after the last one starts a
    // new visit, and the one before becomes prev_seen. Times are UTC, as logs.uploaded.
    const t = now(), seen = me.profile.seen || t;
    let prev = me.profile.prev_seen || me.profile.created || t;
    if (Date.parse(t + "Z") - Date.parse(seen + "Z") >= 30 * 60_000) prev = seen;
    await env.DB.prepare("UPDATE profiles SET seen=?, prev_seen=? WHERE name=?").bind(t, prev, me.name).run();
    const since: any = await env.DB.prepare("SELECT COUNT(*) AS n FROM logs WHERE uploaded > ?").bind(prev).first();
    const mine: any = await env.DB.prepare("SELECT id, row, uploaded FROM logs WHERE by = ? ORDER BY uploaded DESC LIMIT 1").bind(me.name).first();
    const my_last = mine ? { id: mine.id, name: (JSON.parse(mine.row).name || JSON.parse(mine.row).title || mine.id), uploaded: mine.uploaded } : null;
    return json({ name: me.name, grp: me.grp, skin, layout: JSON.parse(layout || "{}"), view_as, mode: me.mode, developer: me.developer,
      isNew: me.isNew, skins: SKINS, groups: GROUPS, store, visit: { prev, new_logs: Number(since?.n || 0) }, my_last });
  }
  if (p === "/api/me" && req.method === "PUT") {
    const b = (await req.json()) as any;
    const f = me.profile;
    const skin = SKINS.includes(b.skin) ? b.skin : f.skin;
    const view_as = me.developer && (b.view_as === "viewer" || b.view_as === "") ? b.view_as : f.view_as;
    const layout = b.layout && typeof b.layout === "object" ? JSON.stringify(b.layout).slice(0, 50_000) : f.layout;
    await env.DB.prepare("UPDATE profiles SET skin=?, view_as=?, layout=?, seen=? WHERE name=?")
      .bind(skin, view_as, layout, now(), me.name).run();
    return json({ ok: true });
  }

  // Logs uploaded on the site by whoever is signed in (Yuval 26.11: users upload too, with the log viewer's page when
  // they have it). The page works out id and row (site/js/upload.js: the same id and row as a laptop would send, from
  // the page's record; or a quick look from the log alone). Files go in raw, one PUT each, then one POST with the row.
  let um = p.match(/^\/api\/upload\/([^/]+)\/([^/]+)$/);
  if (um && req.method === "PUT") {
    const [, id, name] = um;
    if (!ID_RE.test(id) || !INGEST_FILES.includes(name)) return err(400, "bad id or file name");
    const len = Number(req.headers.get("content-length") || "-1");
    if (!(len > 0) || !req.body) return err(411, "content-length needed");
    if (len > 90 * 1024 * 1024) return err(413, "larger than 90 MB");
    const prev: any = await env.DB.prepare("SELECT files FROM logs WHERE id = ?").bind(id).first();
    const full = await roomFor(env, len, prev ? Number(JSON.parse(prev.files)[name] || 0) : 0);
    if (full) return full;
    await env.STORE.put(`logs/${id}/${name}`, req.body, { httpMetadata: { contentType: typeOf(name) } });
    return json({ ok: true, id, name, size: len });
  }
  um = p.match(/^\/api\/upload\/([^/]+)$/);
  if (um && req.method === "POST") {
    const id = um[1];
    if (!ID_RE.test(id)) return err(400, "bad id");
    const text = await req.text();
    if (text.length > 600_000) return err(413, "row too large");
    const b = JSON.parse(text) as { row: any; files: Record<string, number>; runs?: any[] };
    if (!b || !b.row || !b.files) return err(400, "row and files needed");
    const sizes: Record<string, number> = {};
    for (const n of Object.keys(b.files)) {                       // sizes as R2 holds them (they count toward the cap)
      if (!INGEST_FILES.includes(n)) continue;
      const h = await env.STORE.head(`logs/${id}/${n}`);
      if (h) sizes[n] = h.size;
    }
    if (!Object.keys(sizes).length) return err(400, "upload the files first");
    const prev: any = await env.DB.prepare("SELECT files FROM logs WHERE id = ?").bind(id).first();
    const files = { ...(prev ? JSON.parse(prev.files) : {}), ...sizes };
    const { row: r0, edit } = await withEdits(env, id, b.row);   // the site's edits stand
    const r = { ...r0, id, uploaded: now() };
    const units = (r.units || []).map((u: any) => String(u.id)).join(",");
    const systems = systemsOf(r);
    await env.DB.prepare(
      `INSERT INTO logs (id, date, start, title, campaign, type, units, systems, row, files, uploaded, by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
       ON CONFLICT(id) DO UPDATE SET date=excluded.date, start=excluded.start, title=excluded.title, campaign=excluded.campaign,
         type=excluded.type, units=excluded.units, systems=excluded.systems, row=excluded.row, files=excluded.files,
         uploaded=excluded.uploaded, by=CASE WHEN logs.by != '' THEN logs.by ELSE excluded.by END`)
      .bind(id, String(r.date || ""), String(r.start || ""), String(r.title || ""), String(r.campaign || ""), String(r.type || ""),
        units, systems, JSON.stringify(r), JSON.stringify(files), now(), me.name).run();
    const runs = await saveRuns(env, id, b.runs);
    if (edit) await fixRuns(env, id, edit).run();
    return json({ ok: true, id, files, runs });
  }

  // The staff list (developers): name, group, developer or not
  if (p === "/api/people/all" && req.method === "GET") {
    if (!me.developer) return err(403, "developers only");
    const { results } = await env.DB.prepare("SELECT name, grp, developer FROM people ORDER BY name").all();
    return json({ people: results });
  }
  if (p === "/api/people" && req.method === "PUT") {
    if (!me.developer) return err(403, "developers only");
    const b = (await req.json()) as any;
    const name = String(b.name || "").trim().slice(0, 60);
    if (!name) return err(400, "a name is needed");
    await env.DB.prepare(`INSERT INTO people (name, grp, developer, added) VALUES (?,?,?,?)
      ON CONFLICT(name) DO UPDATE SET grp=excluded.grp, developer=excluded.developer`)
      .bind(name, GROUPS.includes(b.grp) ? b.grp : "Engineering", b.developer ? 1 : 0, now()).run();
    return json({ ok: true });
  }
  const pm = p.match(/^\/api\/people\/(.+)$/);
  if (pm && req.method === "DELETE") {
    if (!me.developer) return err(403, "developers only");
    const name = decodeURIComponent(pm[1]);
    if (name === me.name) return err(400, "you can't remove yourself");
    await env.DB.prepare("DELETE FROM people WHERE name = ?").bind(name).run();
    return json({ ok: true });
  }

  if (p === "/api/campaigns" && req.method === "GET") return campaigns(env, url);
  if (p === "/api/tires" && req.method === "GET") return json(await tireList(env));
  if (p === "/api/tires" && req.method === "POST") return addTire(req, env, me.name);
  if (p === "/api/tires/edit" && req.method === "POST") return editTire(req, env, me, false);
  if (p === "/api/tires/merge" && req.method === "POST") return editTire(req, env, me, true);
  if (p === "/api/logs") {
    const { results } = await env.DB.prepare(`SELECT ${LOG_COLS} ORDER BY l.id DESC LIMIT 2000`).all();
    return json({ logs: results.map(rowOf) });
  }
  let m = p.match(/^\/api\/logs\/([^/]+)\/specs$/);
  if (m && req.method === "PUT") return ID_RE.test(m[1]) ? editSpecs(req, env, m[1], me) : err(400, "bad id");
  m = p.match(/^\/api\/logs\/([^/]+)$/);
  if (m) {
    const x: any = await env.DB.prepare(`SELECT ${LOG_COLS} WHERE l.id = ?`).bind(m[1]).first();
    if (!x) return err(404, "no such log");
    const rec = await env.STORE.get(`logs/${m[1]}/record.json`);
    return json({ row: rowOf(x), record: rec ? await rec.json() : null });
  }

  if (p === "/api/systems" && req.method === "GET") {
    const { results } = await env.DB.prepare("SELECT * FROM systems ORDER BY kind, id").all();
    const { results: counts } = await env.DB.prepare("SELECT systems FROM logs WHERE systems != ''").all();
    const n: Record<string, number> = {};
    for (const c of counts as any[]) for (const s of String(c.systems).split(",")) n[s] = (n[s] || 0) + 1;
    return json({ systems: results.map((s: any) => ({ ...s, updates: JSON.parse(s.updates), logs: n[s.id] || 0 })) });
  }
  m = p.match(/^\/api\/systems\/(.+)\/runs$/);
  if (m && req.method === "GET") return similarRuns(env, decodeURIComponent(m[1]), url);
  m = p.match(/^\/api\/systems\/(.+)$/);
  if (m) {
    const id = decodeURIComponent(m[1]);
    const s: any = await env.DB.prepare("SELECT * FROM systems WHERE id = ?").bind(id).first();
    if (req.method === "PUT") {
      if (!dev) return err(403, "developers only");
      const b = (await req.json()) as any;
      const cur = s || { kind: "Private", vehicle: "", reqs: "", updates: "[]", budget: "" };
      const ups = JSON.parse(cur.updates || "[]");
      if (typeof b.update === "string" && b.update.trim())
        ups.unshift({ at: now(), by: me.name, text: b.update.trim().slice(0, 4000) });
      if (b.remove_update && typeof b.remove_update.at === "string") {   // 06.12: an update taken off (the history keeps it)
        const i = ups.findIndex((u: any) => u.at === b.remove_update.at && u.by === String(b.remove_update.by ?? ""));
        if (i < 0) return err(404, "no such update (changed since the page opened?)");
        ups.splice(i, 1);
      }
      await env.DB.prepare(
        `INSERT INTO systems (id, kind, vehicle, reqs, updates, budget, edited, edited_by) VALUES (?,?,?,?,?,?,?,?)
         ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, vehicle=excluded.vehicle, reqs=excluded.reqs, updates=excluded.updates,
           budget=excluded.budget, edited=excluded.edited, edited_by=excluded.edited_by`)
        .bind(id.slice(0, 80), ["Private", "Heavy"].includes(b.kind) ? b.kind : cur.kind,
          typeof b.vehicle === "string" ? b.vehicle.slice(0, 60) : cur.vehicle,
          typeof b.reqs === "string" ? b.reqs.slice(0, 20000) : cur.reqs, JSON.stringify(ups.slice(0, 200)),
          typeof b.budget === "string" ? b.budget.slice(0, 20000) : cur.budget, now(), me.name).run();
      const after: any = await env.DB.prepare("SELECT * FROM systems WHERE id = ?").bind(id.slice(0, 80)).first();
      const commit = await record(env.DB, "system:" + id.slice(0, 80), s ? systemSnap(s) : null, systemSnap(after), me.name, b.note,
        s ? { by: s.edited_by || "", at: s.edited || "" } : undefined);
      return json({ ok: true, commit });
    }
    if (!s) return err(404, "no such system");
    const { results } = await env.DB.prepare(`SELECT ${LOG_COLS} WHERE (',' || l.systems || ',') LIKE ? ORDER BY l.id DESC`)
      .bind(`%,${id},%`).all();
    return json({ system: { ...s, updates: JSON.parse(s.updates) }, logs: results.map(rowOf) });
  }

  const pulled = req.method === "GET" ? await pull(env, p) : null;   // the shapes and maps, for a signed-in person too
  if (pulled) return pulled;

  if (p === "/api/reports" && req.method === "GET") {
    const { results } = await env.DB.prepare("SELECT * FROM reports ORDER BY id DESC").all();
    return json({ reports: (results as any[]).map((r) => ({ ...r, logs: JSON.parse(r.logs || "[]") })) });
  }

  if (p === "/api/downloads") {
    const { results } = await env.DB.prepare("SELECT * FROM downloads ORDER BY made DESC").all();
    const mayFull = dev || me.grp === "Engineering";
    return json({ downloads: results.filter((d: any) => d.kind === "dashboard" || mayFull), mayFull, repo: GITHUB_REPO });
  }
  return err(404, "no such API");
}

// ------------------------------------------------------------------ projects: the System Architecture pages (30.11)
// A project's page is one self-saving HTML file (the arch-ref tool builds it). It is kept in R2 as it is, never parsed
// here (the free plan's ~10 ms CPU): its head (the last commit id inside it) travels in X-SAR-* headers. A save names
// the head it started from; another save in between -> 409, and the page reloads and offers the change back.
// Anyone signed in saves (with their name on the change); developers make projects; the laptop tool (token) pulls,
// merges the deck and the workbook, and pushes.
const PID_RE = /^[a-z][a-z0-9_]{1,30}$/;
const PAGE_MAX = 8 * 1024 * 1024;
const FILE_MAX = 20 * 1024 * 1024, LOGO_MAX = 1024 * 1024;
const FILE_TYPES: Record<string, string> = { pdf: "application/pdf", png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg",
  webp: "image/webp", svg: "image/svg+xml", gif: "image/gif", txt: "text/plain", md: "text/markdown", csv: "text/csv",
  json: "application/json", xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation", zip: "application/zip" };
const LOGO_TYPES = ["png", "jpg", "jpeg", "webp", "svg", "gif"];
const extOf = (n: string) => (n.split(".").pop() || "").toLowerCase();
const safeName = (n: string) => n.replace(/[^\w.\- ()]+/g, "_").replace(/^[.\s]+/, "").slice(-80) || "file";
const rand = () => Array.from(crypto.getRandomValues(new Uint8Array(5)), (b) => b.toString(16).padStart(2, "0")).join("");
// An uploaded file or logo: an SVG gets a no-script sandbox (opened on its own it can't run anything here).
function served(o: R2ObjectBody, name: string, inline: boolean): Response {
  const h = new Headers();
  o.writeHttpMetadata(h);
  h.set("cache-control", "private, max-age=3600");
  if (/svg/.test(o.httpMetadata?.contentType || "")) h.set("content-security-policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox");
  h.set("x-content-type-options", "nosniff");
  h.set("content-disposition", `${inline ? "inline" : "attachment"}; filename="${name.replace(/[^\w.\- ()]/g, "_")}"`);
  return new Response(o.body, { headers: h });
}
// A raw upload (body = the file, X-File-Name = its name): checked, counted, stored under key; its name and size when it went in.
async function putUpload(req: Request, env: Env, id: string, key: string, max: number, types: string[]): Promise<Response | { name: string; size: number }> {
  const name = safeName(hdr(req, "x-file-name")), ext = extOf(name), len = Number(req.headers.get("content-length") || "-1");
  if (!types.includes(ext)) return err(415, `not a ${types.join(" / ")} file`);
  if (!(len > 0) || !req.body) return err(411, "content-length needed");
  if (len > max) return err(413, `over ${Math.round(max / 1048576)} MB`);
  const full = await roomFor(env, len, 0);
  if (full) return full;
  await env.STORE.put(key, req.body, { httpMetadata: { contentType: FILE_TYPES[ext] || "application/octet-stream" }, customMetadata: { name } });
  await env.DB.prepare("UPDATE projects SET files_size = files_size + ? WHERE id = ?").bind(len, id).run();
  return { name, size: len };
}
const pageKey = (id: string) => `projects/${id}/page.html`;
const hdr = (req: Request, n: string) => { try { return decodeURIComponent(req.headers.get(n) || "").trim(); } catch { return ""; } };

// Write a page: claim the head first (only one of two saves wins), then the file; a day's first save keeps the old one.
async function putPage(req: Request, env: Env, id: string, by: string, create?: { title: string; system: string }): Promise<Response> {
  const len = Number(req.headers.get("content-length") || "-1");
  if (!(len > 0) || !req.body) return err(411, "content-length needed");
  if (len > PAGE_MAX) return err(413, "page too big");
  const base = hdr(req, "x-sar-base"), head = hdr(req, "x-sar-head"), msg = hdr(req, "x-sar-msg").slice(0, 200);
  const count = Math.max(0, Number(hdr(req, "x-sar-commits")) || 0);
  if (!head) return err(400, "x-sar-head needed");
  const row: any = await env.DB.prepare("SELECT * FROM projects WHERE id = ?").bind(id).first();
  const full = await roomFor(env, len, row ? Number(row.size || 0) : 0);
  if (full) return full;
  if (!row) {
    if (!create || base) return err(404, "no such project");
    await env.DB.prepare(`INSERT INTO projects (id, title, system, created_by, created_at, head, head_by, head_at, size, head_msg, commits)
      VALUES (?,?,?,?,?,?,?,?,?,?,?)`).bind(id, create.title || id, create.system, by, now(), head, by, now(), len, msg, count).run();
  } else {
    const won = await env.DB.prepare(`UPDATE projects SET head = ?, head_by = ?, head_at = ?, size = ?, fresh = 0, head_msg = ?, commits = ?
      WHERE id = ? AND head = ?`).bind(head, by, now(), len, msg, count, id, base).run();
    if (!won.meta.changes) {   // re-read: the row above may be older than the save that won
      const n: any = await env.DB.prepare("SELECT head, head_by, head_at FROM projects WHERE id = ?").bind(id).first();
      return json({ error: "changed", last: { id: n?.head, by: n?.head_by, at: n?.head_at ? n.head_at + "Z" : "" } }, 409);   // now() is UTC
    }
    const day = `projects/${id}/old/${now().slice(0, 10)}.html`;
    if (!(await env.STORE.head(day))) {
      const cur = await env.STORE.get(pageKey(id));
      if (cur) await env.STORE.put(day, cur.body, { httpMetadata: { contentType: "text/html; charset=utf-8" }, customMetadata: cur.customMetadata });
    }
  }
  try {
    await env.STORE.put(pageKey(id), req.body, { httpMetadata: { contentType: "text/html; charset=utf-8" }, customMetadata: { head } });
  } catch (e) {        // the file did not go in: give the head back, so the page can save again
    if (row) await env.DB.prepare("UPDATE projects SET head = ?, head_by = ?, head_at = ?, size = ?, head_msg = ?, commits = ? WHERE id = ? AND head = ?")
      .bind(row.head, row.head_by, row.head_at, row.size, row.head_msg, row.commits, id, head).run();
    else await env.DB.prepare("DELETE FROM projects WHERE id = ? AND head = ?").bind(id, head).run();
    throw e;
  }
  return json({ ok: true, id, head, file: row?.title || create?.title || id });
}

async function projectsApi(req: Request, env: Env, p: string, me: Me): Promise<Response | null> {
  if (p === "/api/projects" && req.method === "GET") {
    const { results } = await env.DB.prepare("SELECT id, title, system, created_by, created_at, head_by, head_at, head_msg, commits, size, fresh, logos FROM projects ORDER BY title").all();
    return json({ projects: (results as any[]).map((r) => ({ ...r, head_at: r.head_at ? r.head_at + "Z" : "", logos: JSON.parse(r.logos || "[]") })) });
  }
  if (p === "/api/projects" && req.method === "POST") {      // a new project: a copy of the blank page or of another project
    if (me.mode !== "developer") return err(403, "developers only");
    const b = (await req.json().catch(() => ({}))) as any;
    const id = String(b.id || "").trim().toLowerCase(), title = String(b.title || "").trim().slice(0, 80), system = String(b.system || "").trim().slice(0, 80);
    if (!PID_RE.test(id) || !title) return err(400, "an id (lower case letters, digits, _) and a title");
    if (await env.DB.prepare("SELECT id FROM projects WHERE id = ?").bind(id).first()) return err(409, "that id is taken");
    if (system && !(await env.DB.prepare("SELECT id FROM systems WHERE id = ?").bind(system).first())) return err(400, "no such system");
    const from = String(b.from || "blank");
    const src = await env.STORE.get(from === "blank" ? "templates/blank.html" : PID_RE.test(from) ? pageKey(from) : "-");
    if (!src) return err(404, from === "blank" ? "no blank page yet: run the arch-ref tool once" : "no such project to copy");
    const head = src.customMetadata?.head || "";
    const full = await roomFor(env, src.size, 0);
    if (full) return full;
    await env.STORE.put(pageKey(id), src.body, { httpMetadata: { contentType: "text/html; charset=utf-8" }, customMetadata: { head } });
    await env.DB.prepare(`INSERT INTO projects (id, title, system, created_by, created_at, head, head_by, head_at, size, fresh)
      VALUES (?,?,?,?,?,?,?,?,?,1)`).bind(id, title, system, me.name, now(), head, me.name, now(), src.size).run();
    if (from !== "blank") await env.DB.prepare("UPDATE projects SET commits = (SELECT commits FROM projects WHERE id = ?), head_msg = 'Copied from ' || (SELECT title FROM projects WHERE id = ?) WHERE id = ?").bind(from, from, id).run();
    else await env.DB.prepare("UPDATE projects SET head_msg = 'Started from the blank page' WHERE id = ?").bind(id).run();
    return json({ ok: true, id });
  }
  const lg = p.match(/^\/api\/projects\/([^/]+)\/logos(?:\/([0-9a-f]{10}\.[a-z]{3,4}))?$/);
  if (lg) {
    if (me.mode !== "developer") return err(403, "developers only");
    const row: any = await env.DB.prepare("SELECT logos FROM projects WHERE id = ?").bind(lg[1]).first();
    if (!row) return err(404, "no such project");
    const logos: any[] = JSON.parse(row.logos || "[]");
    if (req.method === "POST" && !lg[2]) {
      if (logos.length >= 8) return err(400, "8 logos at most");
      const k = rand() + "." + (extOf(hdr(req, "x-file-name")) === "jpeg" ? "jpg" : extOf(hdr(req, "x-file-name")));
      const r = await putUpload(req, env, lg[1], `projects/${lg[1]}/logos/${k}`, LOGO_MAX, LOGO_TYPES);
      if (r instanceof Response) return r;
      logos.push({ k, name: r.name.replace(/\.[^.]+$/, ""), size: r.size });
    } else if (req.method === "DELETE" && lg[2]) {
      const i = logos.findIndex((x) => x.k === lg[2]);
      if (i < 0) return err(404, "no such logo");
      await env.STORE.delete(`projects/${lg[1]}/logos/${lg[2]}`);
      await env.DB.prepare("UPDATE projects SET files_size = MAX(0, files_size - ?) WHERE id = ?").bind(Number(logos[i].size || 0), lg[1]).run();
      logos.splice(i, 1);
    } else return err(405, "POST a logo or DELETE one");
    await env.DB.prepare("UPDATE projects SET logos = ? WHERE id = ?").bind(JSON.stringify(logos), lg[1]).run();
    return json({ ok: true, logos });
  }
  const inf = p.match(/^\/api\/projects\/([^/]+)\/info$/);      // 06.12: the customer requirements and budget (project_info.js)
  if (inf && req.method === "GET") {
    const row: any = await env.DB.prepare("SELECT reqs, budget FROM projects WHERE id = ?").bind(inf[1]).first();
    return row ? json({ reqs: row.reqs || "", budget: row.budget || "", developer: me.mode === "developer" }) : err(404, "no such project");
  }
  const m = p.match(/^\/api\/projects\/([^/]+)$/);
  if (m && req.method === "PUT") {
    if (me.mode !== "developer") return err(403, "developers only");
    const b = (await req.json().catch(() => ({}))) as any;
    const row: any = await env.DB.prepare("SELECT * FROM projects WHERE id = ?").bind(m[1]).first();
    if (!row) return err(404, "no such project");
    const system = typeof b.system === "string" ? b.system.trim().slice(0, 80) : row.system;
    if (system && !(await env.DB.prepare("SELECT id FROM systems WHERE id = ?").bind(system).first())) return err(400, "no such system");
    const reqs = typeof b.reqs === "string" ? b.reqs.slice(0, 20000) : row.reqs || "";
    const budget = typeof b.budget === "string" ? b.budget.slice(0, 20000) : row.budget || "";
    await env.DB.prepare("UPDATE projects SET title = ?, system = ?, reqs = ?, budget = ? WHERE id = ?")
      .bind(typeof b.title === "string" && b.title.trim() ? b.title.trim().slice(0, 80) : row.title, system, reqs, budget, m[1]).run();
    // the requirements and budget keep their commits like a system page (page_commits, page project:<id>)
    const commit = await record(env.DB, "project:" + m[1], { reqs: row.reqs || "", budget: row.budget || "" }, { reqs, budget }, me.name, b.note,
      { by: row.head_by || "", at: row.head_at || now() });
    return json({ ok: true, commit });
  }
  return null;
}

// /projects/<id>/ (the page), /projects/<id>/sar/ping (who, the staff, the system's logs), /projects/<id>/sar/save
async function projectPage(req: Request, env: Env, url: URL, me: Me): Promise<Response | null> {
  const m = url.pathname.match(/^\/projects\/([^/]+)(\/.*)?$/);
  if (!m || !PID_RE.test(m[1])) return null;
  const id = m[1], rest = m[2] || "";
  if (!rest) return Response.redirect(`${url.origin}/projects/${id}/`, 301);
  const row: any = await env.DB.prepare("SELECT * FROM projects WHERE id = ?").bind(id).first();
  if (!row) return new Response("No such project", { status: 404 });
  if (rest === "/" && req.method === "GET") {
    const o = await env.STORE.get(pageKey(id));
    if (!o) return new Response("No page yet", { status: 404 });
    const page = new Response(o.body, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    // 06.12: the customer requirements and budget, on every project page without touching the saved page
    return new HTMLRewriter().on("body", { element(e) { e.append('<script src="/js/project_info.js" defer></script>', { html: true }); } }).transform(page);
  }
  if (rest === "/sar/ping" && req.method === "GET") {
    const { results: staff } = await env.DB.prepare("SELECT name FROM people ORDER BY name").all();
    const { results: logs } = row.system ? await env.DB.prepare(
      "SELECT id, date, start, title, type, campaign, units FROM logs WHERE (',' || systems || ',') LIKE ? ORDER BY id DESC LIMIT 300")
      .bind(`%,${row.system},%`).all() : { results: [] as any[] };
    return json({ ok: true, dc: true, file: row.title, who: me.name, staff: (staff as any[]).map((x) => x.name),
      project: { id, title: row.title, system: row.system, logos: JSON.parse(row.logos || "[]"), reqs: row.reqs || "", budget: row.budget || "" }, fresh: !!row.fresh, logs,
      developer: me.mode === "developer", home: "/systems.html?view=projects" });
  }
  if (rest === "/sar/file" && req.method === "POST") {      // a file added with a commit (the save that names it follows)
    const k = rand() + "-" + safeName(hdr(req, "x-file-name"));
    const r = await putUpload(req, env, id, `projects/${id}/files/${k}`, FILE_MAX, Object.keys(FILE_TYPES));
    if (r instanceof Response) return r;
    return json({ ok: true, url: "files/" + encodeURIComponent(k), name: r.name, size: r.size });
  }
  const fm = rest.match(/^\/(files|logos)\/([^/]+)$/);
  if (fm && req.method === "GET") {
    let k = "";
    try { k = decodeURIComponent(fm[2]); } catch { return new Response("Not found", { status: 404 }); }
    if (k.includes("/") || k.startsWith(".")) return new Response("Not found", { status: 404 });
    const o = await env.STORE.get(`projects/${id}/${fm[1]}/${k}`);
    if (!o) return new Response("Not found", { status: 404 });
    const name = o.customMetadata?.name || k.replace(/^[0-9a-f]{10}-/, "");
    return served(o, name, fm[1] === "logos" || /^(image|text)\/|pdf/.test(o.httpMetadata?.contentType || ""));
  }
  if (rest === "/sar/save" && req.method === "POST") return putPage(req, env, id, me.name);
  return new Response("Not found", { status: 404 });
}

async function file(env: Env, key: string, name: string, inline: boolean): Promise<Response> {
  const o = await env.STORE.get(key);
  if (!o) return new Response("Not found", { status: 404 });
  const h = new Headers();
  o.writeHttpMetadata(h);
  h.set("cache-control", "private, max-age=300");
  if (!inline) h.set("content-disposition", `attachment; filename="${name.replace(/"/g, "")}"`);
  return new Response(o.body, { headers: h });
}

export default {
  async fetch(req: Request, env: Env): Promise<Response> {
    const url = new URL(req.url);
    const p = url.pathname;
    try {
      if (p === "/api/ingest" && req.method === "POST") return tokenOk(req, env) ? ingest(req, env) : err(401, "bad token");
      // the arch-ref tool: pull a project's page, push it back (merged with the deck + workbook), push the blank page
      const pj = p.match(/^\/api\/ingest-project\/([^/]+)$/);
      if (pj) {
        if (!tokenOk(req, env)) return err(401, "bad token");
        if (!PID_RE.test(pj[1])) return err(400, "bad project id");
        if (req.method === "GET") {
          const row: any = await env.DB.prepare("SELECT title, system, head FROM projects WHERE id = ?").bind(pj[1]).first();
          const o = row ? await env.STORE.get(pageKey(pj[1])) : null;
          if (!o) return err(404, "no such project");
          return new Response(o.body, { headers: { "content-type": "text/html; charset=utf-8", "x-sar-head": encodeURIComponent(row.head),
            "x-sar-title": encodeURIComponent(row.title), "x-sar-system": encodeURIComponent(row.system), "cache-control": "no-store" } });
        }
        if (req.method === "PUT") return putPage(req, env, pj[1], "Import", { title: hdr(req, "x-sar-title"), system: hdr(req, "x-sar-system") });
      }
      if (p === "/api/ingest-projects" && req.method === "GET") {     // the tool's build --all: every project here
        if (!tokenOk(req, env)) return err(401, "bad token");
        const { results } = await env.DB.prepare("SELECT id, title, system FROM projects ORDER BY id").all();
        return json({ projects: results });
      }
      if (p === "/api/ingest-template" && req.method === "PUT") {
        if (!tokenOk(req, env)) return err(401, "bad token");
        const len = Number(req.headers.get("content-length") || "-1");
        if (!(len > 0) || len > PAGE_MAX || !req.body) return err(411, "content-length needed (up to 8 MB)");
        await env.STORE.put("templates/blank.html", req.body, { httpMetadata: { contentType: "text/html; charset=utf-8" }, customMetadata: { head: hdr(req, "x-sar-head") } });
        return json({ ok: true });
      }
      const rp = p.match(/^\/api\/ingest-report\/([^/]+)$/);
      if (rp && req.method === "PUT") return tokenOk(req, env) ? putReport(req, env, rp[1]) : err(401, "bad token");
      const fm = p.match(/^\/api\/ingest\/([^/]+)\/([^/]+)$/);
      if (fm && req.method === "PUT") return tokenOk(req, env) ? ingestFile(req, env, fm[1], fm[2]) : err(401, "bad token");
      if (p === "/api/package" && req.method === "PUT") return tokenOk(req, env) ? putPackage(req, env, url) : err(401, "bad token");
      if (p === "/api/tires" && req.method === "POST" && tokenOk(req, env)) return addTire(req, env, "laptop");   // tires.py's waiting ones
      const bm = p.match(/^\/api\/blob\/(.+)$/);
      if (bm && (req.method === "PUT" || req.method === "DELETE")) return tokenOk(req, env) ? putBlob(req, env, bm[1]) : err(401, "bad token");
      if (req.method === "GET" && tokenOk(req, env)) {      // a laptop Data Center: the logs it should analyze, and their files
        if (p === "/api/campaigns") return campaigns(env, url);   // the laptops' campaign pickers (dc_pull)
        if (p === "/api/tires") return json(await tireList(env));  // the laptops' tire pickers (dc_pull)
        if (p === "/api/catchup") {
          const { results } = await env.DB.prepare(
            "SELECT id, files, row FROM logs WHERE COALESCE(json_extract(row, '$.rec_v'), 0) < 2 ORDER BY id DESC LIMIT 200").all();
          return json({ logs: (results as any[]).map((x) => ({ id: x.id, files: JSON.parse(x.files), row: JSON.parse(x.row) })) });
        }
        const lf = p.match(/^\/logs\/([^/]+)\/file$/);
        if (lf && ID_RE.test(lf[1])) {
          const x: any = await env.DB.prepare("SELECT files FROM logs WHERE id = ?").bind(lf[1]).first();
          const name = x ? Object.keys(JSON.parse(x.files)).find((n) => n.startsWith("log.")) : null;
          if (!name) return new Response("Not found", { status: 404 });
          return file(env, `logs/${lf[1]}/${name}`, name, false);
        }
      }
      if ((p === "/api/pull" || bm) && req.method === "GET" && tokenOk(req, env)) {   // a laptop: its token is enough
        const r = await pull(env, p);
        if (r) return r;
      }

      const isDyn = p.startsWith("/api/") || p.startsWith("/logs/") || p.startsWith("/dl/") || p.startsWith("/projects/") || p.startsWith("/reports/");
      if (!isDyn) return env.ASSETS.fetch(req);
      const open = await people(req, env, p);          // the sign-in list, sign in, sign out: no sign-in needed
      if (open) return open;
      const me = await who(req, env);
      if (!me) {   // a project page opened signed out: the sign-in comes first, then back here
        if (p.startsWith("/projects/") && req.method === "GET" && !p.includes("/sar/"))
          return Response.redirect(`${url.origin}/systems.html?view=projects&next=${encodeURIComponent(p)}`, 302);
        return err(401, "pick your name to sign in");
      }

      if (p.startsWith("/projects/")) {
        const r = await projectPage(req, env, url, me);
        if (r) return r;
      }
      if (p.startsWith("/api/projects")) {
        const r = await projectsApi(req, env, p, me);
        if (r) return r;
      }
      if (p.startsWith("/api/")) return await api(req, env, url, me);

      let m = p.match(/^\/reports\/([^/]+)$/);
      if (m && RID_RE.test(m[1])) return file(env, `reports/${m[1]}.html`, `${m[1]}.html`, true);
      m = p.match(/^\/logs\/([^/]+)\/view$/);
      if (m && ID_RE.test(m[1])) return file(env, `logs/${m[1]}/view.html`, "view.html", true);
      m = p.match(/^\/logs\/([^/]+)\/file$/);
      if (m && ID_RE.test(m[1])) {
        const x: any = await env.DB.prepare("SELECT row, files FROM logs WHERE id = ?").bind(m[1]).first();
        if (!x) return new Response("Not found", { status: 404 });
        const name = Object.keys(JSON.parse(x.files)).find((n) => n.startsWith("log.")) || "log.xlsx";
        const title = JSON.parse(x.row).file || `${m[1]}${name.slice(3)}`;
        return file(env, `logs/${m[1]}/${name}`, title, false);
      }
      m = p.match(/^\/dl\/([a-z]+-[A-Za-z0-9._-]+)$/);
      if (m) {
        const d: any = await env.DB.prepare("SELECT * FROM downloads WHERE id = ?").bind(m[1]).first();
        if (!d) return new Response("Not found", { status: 404 });
        if (d.kind === "full" && me.mode !== "developer" && me.grp !== "Engineering") return new Response("Not for this group", { status: 403 });
        return file(env, `packages/${d.id}.zip`, `Whilx_${d.kind === "full" ? "Full" : "Dashboard"}_${d.version}.zip`, false);
      }
      return new Response("Not found", { status: 404 });
    } catch (e: any) {
      return err(500, String(e?.message || e));
    }
  },
};
