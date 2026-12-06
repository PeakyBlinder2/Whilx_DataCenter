// ask.ts - the home page's assistant (06.12, Yuval: "a place i can write free text, and AI assistant will guide me":
// questions about logs, a system or a project, and what changed lately). POST /api/ask {question, history}.
// The Data Center's own index (D1 only: logs, systems, projects, plans, reports, the last commits) goes to Claude as
// one cached block; the answer comes back as markdown with links to this site's pages. Needs the Worker secret
// ANTHROPIC_API_KEY (wrangler secret put ANTHROPIC_API_KEY); without it the box says so.
import Anthropic from "@anthropic-ai/sdk";

const MODEL = "claude-haiku-5-5";          // Yuval 06.12: questions on Haiku, low effort only
const REPORT_MODEL = "claude-sonnet-5-5";  // Yuval 06.12: a report or an analysis on Sonnet 5.5, medium effort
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

// Haiku's chat: an analysis or report request is handed over, not answered
const ROUTE = `

If the person asks for a report or an analysis that needs computing across logs or runs (trends, correlations, comparisons,
"make a report about ..."), do not answer it: reply with exactly the one word REPORT and nothing else.`;

// Sonnet's report chat: guided questions first, then the report
const REPORT = `

You are in report mode: the person wants an analysis or a report. Work in two steps.
1. Before writing anything, ask guided questions in one short message: 2 to 5 numbered questions, each with suggested answers
   in brackets and your default marked, about what is still open: which logs (campaign, system, dates, units), which runs
   (inflate, deflate, pressure range), which variables and how to group them, what to leave out, and how the result should look.
   End with: "Answer what you like, or say go to use the defaults."
2. Once the person has answered (or said go), write the report in markdown: a title; Scope (the logs and runs used, with links);
   Method (what was computed and how); Results (tables with the numbers, computed from the rows in the index; give counts and
   ranges, and a simple linear fit with its slope and R squared when asking how one value changes with another); Findings
   (short, numbered); Limits (too few points, missing values, outliers); Next steps. Use only the data in the index and say
   when it is too thin to conclude. No person's name anywhere in the report; end with the line
   "Whilx Inc. · Data Center report · <today's date>".
After the report, answer follow-ups in the same way (a new report: guided questions first).`;

// The index, as text: one line per thing, newest first
async function context(db: D1Database, runs = false): Promise<string> {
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
  if (runs) {   // report mode: every inflate and deflate measured (src/index.ts ingest), without its curve
    const rr = await q("SELECT log_id, unit, n, system, kind, date, at, tire, tire_l, p0, p1, temp, temp1, flow, rate FROM runs ORDER BY log_id DESC, unit, n");
    L.push("", `## Runs (${rr.length}: every inflate and deflate; log id | unit | n | system | kind | date | time | tire | tire L | PSI start | PSI end | unit °C start | unit °C end | flow s | PSI/min)`);
    for (const r of rr) L.push([r.log_id, r.unit, r.n, r.system, r.kind, r.date, r.at, r.tire, num(r.tire_l, 0), num(r.p0, 1), num(r.p1, 1),
      num(r.temp, 1), num(r.temp1, 1), num(r.flow, 1), num(r.rate, 3)].join(" | "));
  }
  L.push("", "## Latest changes to system pages, test plans and project requirements (page | at | by | what)");
  for (const c of commits) L.push([c.page, (c.at || "").slice(0, 16), c.by, cut(c.msg, 160)].join(" | "));
  return L.join("\n");
}

type Turn = { q: string; a: string; mode: "chat" | "report"; at: string };

// One call to Claude: the mode's model and effort, the mode's instructions, the index as one cached block
async function call(client: Anthropic, mode: "chat" | "report", index: string, turns: Turn[], question: string, who: string): Promise<string> {
  const history = turns.slice(mode === "report" ? -10 : -6)
    .flatMap((t) => [{ role: "user" as const, content: t.q }, { role: "assistant" as const, content: t.a }]);
  const params: any = {
    model: mode === "report" ? REPORT_MODEL : MODEL,
    max_tokens: mode === "report" ? 16000 : 4000,
    output_config: { effort: mode === "report" ? "medium" : "low" },
    system: [
      { type: "text", text: SYSTEM + (mode === "report" ? REPORT : ROUTE) },
      { type: "text", text: "# Data Center index\n" + index, cache_control: { type: "ephemeral" } },   // follow-ups read it from the cache
    ],
    messages: [...history, { role: "user", content: `${question}\n\n(asked by ${who}, ${new Date().toISOString().slice(0, 16)} UTC)` }],
  };
  const r: any = mode === "report"
    // Sonnet 5.5: a declined request is re-run on a fallback model the API picks
    ? await client.beta.messages.create({ ...params, betas: ["server-side-fallback-2026-07-01"], fallbacks: "default" })
    : await client.messages.create(params);
  if (r.stop_reason === "refusal") return "I can't help with that one. Try asking it another way.";
  return r.content.map((c: any) => (c.type === "text" ? c.text : "")).join("").trim() || "No answer came back. Try again.";
}

export async function ask(req: Request, db: D1Database, key: string | undefined, who: string): Promise<Response> {
  if (!key) return json({ error: "The assistant is not switched on yet: it needs the ANTHROPIC_API_KEY secret (wrangler secret put ANTHROPIC_API_KEY)." }, 503);
  const b = (await req.json().catch(() => ({}))) as any;
  const question = String(b.question || "").trim().slice(0, 2000);
  if (!question) return json({ error: "Write a question first." }, 400);
  // the chat it belongs to (the asker's own), or a new one
  const row: any = b.chat ? await db.prepare("SELECT * FROM chats WHERE id = ? AND name = ?").bind(Number(b.chat), who).first() : null;
  const turns: Turn[] = row ? JSON.parse(row.turns || "[]") : [];
  let mode: "chat" | "report" = row?.mode === "report" ? "report" : "chat";

  const client = new Anthropic({ apiKey: key });
  try {
    let answer = await call(client, mode, await context(db, mode === "report"), turns, question, who);
    if (mode === "chat" && /^\W*REPORT\W*$/.test(answer)) {   // Haiku saw an analysis request: Sonnet takes the chat from here
      mode = "report";
      answer = await call(client, mode, await context(db, true), turns, question, who);
    }
    turns.push({ q: question, a: answer, mode, at: new Date().toISOString().slice(0, 19) });
    const t = new Date().toISOString().slice(0, 19);
    let id = row?.id;
    if (row) await db.prepare("UPDATE chats SET mode = ?, turns = ?, updated = ? WHERE id = ?").bind(mode, JSON.stringify(turns.slice(-40)), t, row.id).run();
    else id = Number((await db.prepare("INSERT INTO chats (name, title, mode, turns, created, updated) VALUES (?,?,?,?,?,?)")
      .bind(who, question.replace(/\s+/g, " ").slice(0, 100), mode, JSON.stringify(turns), t, t).run()).meta.last_row_id);
    return json({ answer, chat: id, mode });
  } catch (e: any) {
    const status = e instanceof Anthropic.RateLimitError ? 429 : 502;
    const msg = e instanceof Anthropic.AuthenticationError ? "The assistant's API key was refused: check ANTHROPIC_API_KEY."
      : e instanceof Anthropic.RateLimitError ? "Too many questions right now: try again in a minute."
      : "The assistant could not answer: " + String(e?.message || e).slice(0, 200);
    return json({ error: msg }, status);
  }
}

// GET /api/chats: the asker's last chats, newest first (the home page shows them folded)
export async function chats(db: D1Database, who: string): Promise<Response> {
  const { results } = await db.prepare("SELECT id, title, mode, turns, created, updated FROM chats WHERE name = ? ORDER BY updated DESC LIMIT 8").bind(who).all();
  return json({ chats: (results as any[]).map((c) => ({ ...c, turns: JSON.parse(c.turns || "[]"), updated: c.updated + "Z", created: c.created + "Z" })) });
}
