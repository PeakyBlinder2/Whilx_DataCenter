// project_info.js (06.12): a project's customer requirements and budget, on its System Architecture page.
// The Worker adds this script to every /projects/<id>/ page it serves (the saved page is not changed). One button in the
// bottom corner opens a side sheet: Developers edit (PUT /api/projects/<id>), everyone else reads.
// Self-contained: the project page has its own styles, so this one carries its own (prefixed .wxpi).
(function () {
  const m = location.pathname.match(/^\/projects\/([a-z][a-z0-9_]{1,30})\//);
  if (!m || document.getElementById('wxpi-btn')) return;
  const id = m[1];
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

  const css = document.createElement('style');
  css.textContent = `
  #wxpi-btn { position: fixed; right: 18px; bottom: 18px; z-index: 2147483000; display: inline-flex; align-items: center; gap: 8px;
    font: 700 14px/1 system-ui, -apple-system, "Segoe UI", sans-serif; color: #fff; background: linear-gradient(160deg, #1fb5c9, #1468a8);
    border: 0; border-radius: 999px; padding: 11px 16px; cursor: pointer; box-shadow: 0 10px 26px -10px rgba(20, 104, 168, .7);
    transition: transform 160ms cubic-bezier(.2, .8, .2, 1); }
  #wxpi-btn:hover { transform: translateY(-2px); } #wxpi-btn:active { transform: scale(.97); }
  #wxpi-btn svg { width: 16px; height: 16px; }
  .wxpi { position: fixed; inset: 0; z-index: 2147483001; display: none; font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; color: #10212f; }
  .wxpi.open { display: block; }
  .wxpi .bd { position: absolute; inset: 0; background: rgba(8, 20, 30, .38); }
  .wxpi .sh { position: absolute; top: 0; right: 0; bottom: 0; width: min(560px, 100vw); background: #fff; box-shadow: -18px 0 40px -20px rgba(0, 0, 0, .4);
    display: flex; flex-direction: column; animation: wxpiIn 220ms cubic-bezier(.2, .8, .2, 1); }
  @keyframes wxpiIn { from { transform: translateX(24px); opacity: 0; } }
  .wxpi header { display: flex; align-items: center; gap: 10px; padding: 18px 22px; border-bottom: 1px solid #e3e9ee; }
  .wxpi header b { font-size: 19px; letter-spacing: -.01em; flex: 1; }
  .wxpi .x { border: 0; background: #eef3f6; color: #10212f; width: 32px; height: 32px; border-radius: 9px; cursor: pointer; font-size: 18px; }
  .wxpi .body { padding: 18px 22px; overflow: auto; flex: 1; display: grid; gap: 18px; align-content: start; }
  .wxpi h3 { margin: 0 0 6px; font-size: 12px; text-transform: uppercase; letter-spacing: .06em; color: #5b6b78; }
  .wxpi .txt { white-space: pre-wrap; background: #f5f8fa; border-radius: 12px; padding: 12px 14px; min-height: 2.5em; }
  .wxpi .muted { color: #8796a2; }
  .wxpi textarea, .wxpi input { width: 100%; box-sizing: border-box; font: inherit; color: inherit; border: 1px solid #d5dee5; border-radius: 12px; padding: 10px 12px; background: #fff; }
  .wxpi textarea { min-height: 180px; resize: vertical; }
  .wxpi textarea:focus, .wxpi input:focus { outline: 2px solid #1fb5c9; outline-offset: 0; border-color: transparent; }
  .wxpi footer { display: flex; gap: 10px; align-items: center; padding: 14px 22px; border-top: 1px solid #e3e9ee; }
  .wxpi footer input { flex: 1; }
  .wxpi .go { border: 0; border-radius: 12px; padding: 10px 18px; font: inherit; font-weight: 700; color: #fff; background: #1468a8; cursor: pointer; }
  .wxpi .go:disabled { opacity: .6; cursor: default; }
  .wxpi .msg { font-size: 13px; color: #b42d22; }
  @media (prefers-reduced-motion: reduce) { .wxpi .sh { animation: none; } #wxpi-btn { transition: none; } }`;
  document.head.appendChild(css);

  const btn = document.createElement('button');
  btn.id = 'wxpi-btn'; btn.type = 'button';
  btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4h6l1 2h3v15H5V6h3z"/><path d="M9 12h6M9 16h4"/></svg>Requirements · Budget';
  const box = document.createElement('div');
  box.className = 'wxpi'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-label', 'Requirements and budget');
  document.body.append(btn, box);

  let D = null;
  function close() { box.classList.remove('open'); btn.focus(); }
  function draw() {
    const dev = !!D.developer;
    const field = (k, label, ph) => `<section><h3>${label}</h3>${dev ? `<textarea data-k="${k}" placeholder="${ph}">${esc(D[k])}</textarea>`
      : D[k] ? `<div class="txt">${esc(D[k])}</div>` : '<div class="txt muted">Not filled in yet.</div>'}</section>`;
    box.innerHTML = `<div class="bd"></div><div class="sh"><header><b>Requirements · Budget</b><button class="x" type="button" aria-label="Close">×</button></header>
      <div class="body">${field('reqs', 'Customer requirements', 'From the SoW: what the customer asks for')}${field('budget', 'Budget', 'Budget lines, spent, left')}</div>
      ${dev ? '<footer><input data-k="note" placeholder="Note (optional)" maxlength="500"><span class="msg"></span><button class="go" type="button">Save</button></footer>' : ''}</div>`;
    box.querySelector('.bd').onclick = close; box.querySelector('.x').onclick = close;
    const go = box.querySelector('.go');
    if (go) go.onclick = async () => {
      const v = (k) => box.querySelector(`[data-k="${k}"]`).value;
      go.disabled = true; box.querySelector('.msg').textContent = '';
      try {
        const r = await fetch(`/api/projects/${id}`, { method: 'PUT', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ reqs: v('reqs'), budget: v('budget'), note: v('note') }) });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(j.error || r.statusText);
        D.reqs = v('reqs'); D.budget = v('budget'); go.textContent = 'Saved';
        setTimeout(() => { go.textContent = 'Save'; go.disabled = false; }, 1200);
      } catch (e) { go.disabled = false; box.querySelector('.msg').textContent = 'Not saved: ' + (e.message || e); }
    };
  }
  btn.onclick = async () => {
    try {
      const r = await fetch(`/api/projects/${id}/info`);
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
      D = await r.json();
    } catch (e) { D = { reqs: '', budget: '', developer: false, err: String(e.message || e) }; }
    draw(); box.classList.add('open');
    if (D.err) box.querySelector('.body').insertAdjacentHTML('afterbegin', `<div class="msg">Could not load: ${esc(D.err)}</div>`);
    const f = box.querySelector('textarea, .x'); if (f) f.focus();
  };
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && box.classList.contains('open')) close(); });
})();
