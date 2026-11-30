/* The online Data Center's shared page code: who is signed in, their skin, the header, small helpers.
   Every page: <script src="/js/wx.js"></script> then WX.start('logs').then(me => ...). */
(function () {
  const SKIN_KEY = 'wx-dc-skin';
  // The skin before first paint (the last one this browser saw); the profile's skin wins once /api/me answers.
  try { document.documentElement.dataset.theme = localStorage.getItem(SKIN_KEY) || 'whilx'; } catch (e) { document.documentElement.dataset.theme = 'whilx'; }

  const NAV = [
    ['home', '/', 'Home'], ['logs', '/logs.html', 'Logs'], ['systems', '/systems.html', 'Systems'],
    ['engineering', '/engineering.html', 'Engineering'], ['planner', '/planner.html', 'Test Planner'],
    ['downloads', '/downloads.html', 'Downloads'], ['profile', '/profile.html', 'Profile'],
  ];
  const LOGO = `<svg viewBox="0 0 32 32" aria-hidden="true"><defs><linearGradient id="wxg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="var(--accent-hi)"/><stop offset="1" stop-color="var(--accent-lo)"/></linearGradient></defs>
    <circle cx="16" cy="16" r="13" fill="none" stroke="url(#wxg)" stroke-width="5"/><circle cx="16" cy="16" r="4.5" fill="url(#wxg)"/></svg>`;

  // The real Whilx logo (site/img): the dark-lettered one, and a light-lettered one for the dark skins (css/wx.css)
  const BRAND = '<img class="wx-logo dk" src="/img/whilx-logo.png" alt="Whilx"><img class="wx-logo lt" src="/img/whilx-logo-light.png" alt="Whilx">';
  const REPO = 'https://github.com/PeakyBlinder2/Whilx_Software';   // the Whilx software (the downloads are made from it)
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // A stored UTC time ("2026-11-26T08:37:16") as local "26.11 10:37 (2 h ago)"
  function when(utc) {
    if (!utc) return '';
    const d = new Date(String(utc).replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(utc) ? '' : 'Z'));
    if (isNaN(d)) return esc(utc);
    const p2 = (x) => String(x).padStart(2, '0'), s = (Date.now() - d) / 1000;
    const ago = s < 90 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
    return `${p2(d.getDate())}.${p2(d.getMonth() + 1)}${d.getFullYear() !== new Date().getFullYear() ? '.' + d.getFullYear() : ''} ${p2(d.getHours())}:${p2(d.getMinutes())} (${ago})`;
  }
  const num = (x, d = 1) => (x === null || x === undefined || x === '' || isNaN(x)) ? '' : Number(x).toFixed(d);

  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ headers: { 'content-type': 'application/json' }, credentials: 'same-origin' }, opts || {}));
    if (r.status === 401) { await signIn(); throw new Error('401'); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || r.statusText);
    return j;
  }

  // Sign-in: pick your name from the staff list (no password, Yuval 26.11). The Worker sets a cookie.
  async function signIn() {
    const r = await fetch('/api/people');
    const { people } = await r.json().catch(() => ({ people: [] }));
    document.body.innerHTML = `<main style="max-width:460px;margin-top:12vh">
      <div class="card" style="padding:28px"><div class="row" style="gap:12px;margin-bottom:18px"><span class="brand" style="display:flex">${BRAND}</span>
      <h1 style="margin:0;font-size:24px;font-weight:600">Data Center</h1></div>
      ${people.length ? `<label class="f"><span>Who are you?</span><select id="wxWho"><option value="">Pick your name…</option>
        ${people.map(p => `<option>${esc(p.name)}</option>`).join('')}</select></label>
        <button class="btn primary" id="wxGo" style="width:100%;justify-content:center" disabled>Sign in</button>`
      : '<p class="muted">The staff list is empty. A Whilx developer adds the names.</p>'}</div></main>`;
    const sel = document.getElementById('wxWho'), go = document.getElementById('wxGo');
    if (!sel) return;
    sel.onchange = () => { go.disabled = !sel.value; };
    go.onclick = async () => {
      go.disabled = true;
      const x = await fetch('/api/signin', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ name: sel.value }) });
      if (x.ok) location.reload(); else { go.disabled = false; toast('Not on the list'); }
    };
  }

  async function signOut() { await fetch('/api/signout', { method: 'POST' }); location.href = '/'; }

  function setSkin(s) {
    document.documentElement.dataset.theme = s;
    try { localStorage.setItem(SKIN_KEY, s); } catch (e) {}
  }

  function toast(msg) {
    let t = document.getElementById('wxToast');
    if (!t) { t = document.createElement('div'); t.id = 'wxToast'; t.className = 'toast'; document.body.appendChild(t); }
    t.textContent = msg; t.classList.add('on'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), 1800);
  }

  async function start(active) {
    const me = await api('/api/me');
    setSkin(me.skin || 'whilx');
    if (me.isNew && active !== 'profile') { location.href = '/profile.html?first=1'; return new Promise(() => {}); }
    const h = document.createElement('header');
    h.className = 'wx';
    h.innerHTML = `<a class="brand" href="/">${BRAND}<span>Data Center</span></a>
      <nav>${NAV.map(([k, href, t]) => `<a href="${href}" class="${k === active ? 'on' : ''}">${t}</a>`).join('')}<a href="${REPO}" target="_blank" rel="noopener" title="The Whilx software on GitHub">GitHub ↗</a></nav>
      <span class="badge ${me.mode === 'developer' ? 'dev' : ''}" title="${me.developer && me.mode === 'viewer' ? 'Previewing the viewer site (Profile to switch back)' : ''}">
        ${me.mode === 'developer' ? 'Developer' : 'Viewer · ' + esc(me.grp)}</span>
      <span class="me">${esc(me.name)}</span><a href="#" id="wxOut" class="me">Sign out</a>`;
    document.body.prepend(h);
    h.querySelector('#wxOut').onclick = (e) => { e.preventDefault(); signOut(); };
    // The store-size alert (developers): a bar under the header from STORE_WARN_GB, red at the cap
    const st = me.store;
    if (st && st.bytes >= st.warn) {
      const gb = (b) => (b / 1073741824).toFixed(2);
      const full = st.bytes >= st.max;
      const a = document.createElement('div');
      a.className = 'card'; a.setAttribute('role', 'alert');
      a.style.cssText = `max-width:1240px;width:calc(100% - 32px);margin:12px auto 0;padding:12px 18px;font-weight:700;color:${full ? 'var(--bad)' : 'var(--warn)'}`;
      a.textContent = full
        ? `Store full: ${gb(st.bytes)} of ${gb(st.max)} GB. New logs and packages are refused until old data is removed or the cap is raised.`
        : `Store at ${gb(st.bytes)} GB of the ${gb(st.max)} GB cap (R2 is free to 10 GB). Time to clear old packages or logs.`;
      h.after(a);
    }
    return me;
  }

  // The Test Planner's mark (css/wx.css .wxpl): a tire with a pressure gauge, drawn in once, alive on hover
  const PLAN_LOGO = (size = 64) => `<svg class="wxpl" viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true">
    <defs><linearGradient id="wxplg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="var(--accent-hi)"/><stop offset="1" stop-color="var(--accent-lo)"/></linearGradient></defs>
    <circle class="tire" cx="32" cy="32" r="26"/><circle class="tread" cx="32" cy="32" r="26"/>
    <circle class="gauge" cx="32" cy="32" r="14"/><circle class="fillarc" cx="32" cy="32" r="14"/>
    <line class="needle" x1="32" y1="32" x2="32" y2="21"/><circle class="hub" cx="32" cy="32" r="3.2"/></svg>`;

  window.WX = { start, api, esc, num, when, setSkin, toast, signOut, LOGO, REPO, PLAN_LOGO };
})();
