// ask.ts - the home page's assistant (06.12, Yuval: "a place i can write free text, and AI assistant will guide me":
// questions about logs, a system or a project, and what changed lately). POST /api/ask {question, history}.
// The Data Center's own index (D1 only: logs, systems, projects, plans, reports, the last commits) goes to Claude as
// one cached block; the answer comes back as markdown with links to this site's pages. Needs the Worker secret
// ANTHROPIC_API_KEY (wrangler secret put ANTHROPIC_API_KEY); without it the box says so.
import Anthropic from "@anthropic-ai/sdk";

const MODEL = "claude-haiku-5-5";   // Yuval 06.12: Haiku, low effort only
const json = (o: unknown, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
const cut = (s: any, n: number) => { s = String(s ?? "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
const num = (x: any, d = 2) => (x == null || x === "" || !isFinite(Number(x)) ? "" : Number(x).toFixed(d));

const SYSTEM = `You are the assistant of the Whilx Data Center, the company's site for test logs of its tire inflation systems,
the systems and customer projects, test plans, reports and engineering data. People ask about logs (find, compare, analyze,
summarize into a short report), about a system or a project, and about what changed lately.

Answer only from the Data Center index given below. When the index does not hold what is asked, say so plainly and say where it
would be (for example the log's own page, or the laptop's Reports tool for an analysis that needs the full log data).
Numbers: inflate and deflate rates are PSI per minute. Dates are YYYY-MM-DD; times are UTC.

Write short, plain answers in markdown: a sentence or two first, then a list or a small table when it helps. Link every log,
system, project, plan or report you name, with these paths only:
  log: /log.html?id=<log id>   system: /system.html?id=<system id, URL-encoded>   project: /projects/<project id>/
  plan: /planner.html?id=<plan id>   report: /reports/<report id>   all logs: /logs.html
Do not sign answers with any name.`;

// The index, as text: one line per thing, newest first
async function context(db: D1Database): Promise<string> {
  const q = async (sql: string) => ((await db.prepare(sql).all()).results || []) as any[];
  const [total, logs, systems, projects, plans, reports, commits] = await Promise.all([
    q("SELECT COUNT(*) AS n FROM logs"),
    q("SELECT id, row, uploaded, by, systems FROM logs ORDER BY id DESC LIMIT 300"),
    q("SELECT id, kind, vehicle, updates, compressor, count FROM systems ORDER BY id"),
    q("SELECT id, title, system, head_msg, head_by, head_at, commits, reqs, budget FROM projects ORDER BY title"),
    q("SELECT id, title, system, project, edited_by, edited_at FROM test_plans ORDER BY edited_at DESC LIMIT 100"),
    q("SELECT id, title, campaign, system, summary, made FROM reports ORDER BY id DESC LIMIT 50"),
    q("SELECT page, at, by, msg FROM page_commits ORDER BY id DESC LIMIT 30"),
  ]);
  const L: string[] = [];
  const n = Number(total[0]?.n || 0);
  L.push(`The Data Center holds ${n} logs in all; ${logs.length === n ? "every one is listed below" : `the ${logs.length} newest are listed below`}.`);
  L.push(`## Logs (id | date start | name | type | campaign | systems | units | inflate PSI/min | deflate PSI/min | uploaded by | purpose)`);
  for (const x of logs) {
    let r: any = {};
    try { r = JSON.parse(x.row || "{}"); } catch { /* keep empty */ }
    const units = (r.units || []).map((u: any) => u.name || u.id).join(" ");
    L.push([x.id, `${r.date || ""} ${(r.start || "").slice(0, 5)}`, cut(r.name || r.title, 60), r.type || "", r.campaign || "", x.systems || "",
      units, num(r.inf_rate), num(r.def_rate), `${(x.uploaded || "").slice(0, 16)} ${x.by || ""}`, cut(r.purpose || r.sentence || r.notes, 120)].join(" | "));
  }
  L.push("", "## Systems (id | kind | vehicle | compressor; then its newest updates)");
  for (const s of systems) {
    L.push(`${s.id} | ${s.kind} | ${s.vehicle} | ${s.compressor ? `${s.compressor} x ${s.count || 1}` : "no compressor set"}`);
    let ups: any[] = [];
    try { ups = JSON.parse(s.updates || "[]"); } catch { /* none */ }
    for (const u of ups.slice(0, 10)) L.push(`  - ${(u.at || "").slice(0, 16)} ${u.by}: ${cut(u.text, 300)}`);
  }
  L.push("", "## Projects (id | title | system | last commit | by | at | commits; then requirements and budget)");
  for (const p of projects) {
    L.push(`${p.id} | ${p.title} | ${p.system || "no system"} | ${cut(p.head_msg, 120)} | ${p.head_by} | ${(p.head_at || "").slice(0, 16)} | ${p.commits}`);
    if (p.reqs) L.push(`  requirements: ${cut(p.reqs, 1500)}`);
    if (p.budget) L.push(`  budget: ${cut(p.budget, 800)}`);
  }
  L.push("", "## Test plans (id | title | system | project | saved by | at)");
  for (const p of plans) L.push([p.id, cut(p.title, 80), p.system, p.project, p.edited_by, (p.edited_at || "").slice(0, 16)].join(" | "));
  L.push("", "## Reports (id | title | campaign | system | made | summary)");
  for (const r of reports) L.push([r.id, cut(r.title, 80), r.campaign, r.system, (r.made || "").slice(0, 16), cut(r.summary, 300)].join(" | "));
  L.push("", "## Latest changes to system pages, test plans and project requirements (page | at | by | what)");
  for (const c of commits) L.push([c.page, (c.at || "").slice(0, 16), c.by, cut(c.msg, 160)].join(" | "));
  return L.join("\n");
}

export async function ask(req: Request, db: D1Database, key: string | undefined, who: string): Promise<Response> {
  if (!key) return json({ error: "The assistant is not switched on yet: it needs the ANTHROPIC_API_KEY secret (wrangler secret put ANTHROPIC_API_KEY)." }, 503);
  const b = (await req.json().catch(() => ({}))) as any;
  const question = String(b.question || "").trim().slice(0, 2000);
  if (!question) return json({ error: "Write a question first." }, 400);
  const history = (Array.isArray(b.history) ? b.history : []).slice(-6)
    .filter((h: any) => h && typeof h.q === "string" && typeof h.a === "string")
    .flatMap((h: any) => [{ role: "user" as const, content: h.q.slice(0, 2000) }, { role: "assistant" as const, content: h.a.slice(0, 8000) }]);

  const index = await context(db);
  const client = new Anthropic({ apiKey: key });
  try {
    const r = await client.messages.create({
      model: MODEL,
      max_tokens: 4000,
      output_config: { effort: "low" },           // always low (Yuval)
      system: [
        { type: "text", text: SYSTEM },
        { type: "text", text: "# Data Center index\n" + index, cache_control: { type: "ephemeral" } },   // follow-ups read it from the cache
      ],
      messages: [...history, { role: "user", content: `${question}\n\n(asked by ${who}, ${new Date().toISOString().slice(0, 16)} UTC)` }],
    } as any);
    if (r.stop_reason === "refusal") return json({ answer: "I can't help with that one. Try asking it another way." });
    const answer = r.content.map((c: any) => (c.type === "text" ? c.text : "")).join("").trim();
    return json({ answer: answer || "No answer came back. Try again." });
  } catch (e: any) {
    const status = e instanceof Anthropic.RateLimitError ? 429 : 502;
    const msg = e instanceof Anthropic.AuthenticationError ? "The assistant's API key was refused: check ANTHROPIC_API_KEY."
      : e instanceof Anthropic.RateLimitError ? "Too many questions right now: try again in a minute."
      : "The assistant could not answer: " + String(e?.message || e).slice(0, 200);
    return json({ error: msg }, status);
  }
}
