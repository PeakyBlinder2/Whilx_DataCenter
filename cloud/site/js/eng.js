/* eng.js - what the Engineering pages share (engineering.html, eng.html; the API is src/eng.ts).

     WXEng.SECTIONS          [{id, name, icon, about}]: Electrical, Mechanical, Pneumatics
     WXEng.canEdit(me)       Developers and the Engineering group write; everyone else reads
     WXEng.ask(title, fields, ok)   a small sheet: fields [{k, label, value, type, options}] -> ok(values) (a Promise;
                             it throws to keep the sheet open with the message)
     WXEng.css()             the sheet's look, once
*/
(function () {
  const SECTIONS = [
    { id: 'electrical', name: 'Electrical', icon: '⚡', about: 'Compressors, boards, wiring, power' },
    { id: 'mechanical', name: 'Mechanical', icon: '⚙', about: 'Tires, housings, mounts, parts' },
    { id: 'pneumatics', name: 'Pneumatics', icon: '◎', about: 'Valves, lines, fittings' },
  ];
  const canEdit = (me) => !!me && (me.developer || me.grp === 'Engineering');
  let styled = false;
  function css() {
    if (styled) return;
    styled = true;
    const s = document.createElement('style');
    s.textContent = `
dialog.wxe { border: 0; padding: 22px 24px; border-radius: 20px; width: min(420px, calc(100vw - 32px)); color: var(--text);
  background: var(--menu); box-shadow: var(--shadow), inset 0 0 0 1px var(--line); }
dialog.wxe::backdrop { background: rgba(0,0,0,.3); }
dialog.wxe[open] { animation: wxe-pop 200ms cubic-bezier(0.23, 1, 0.32, 1); }
@keyframes wxe-pop { from { opacity: 0; transform: scale(0.96); } }
@media (prefers-reduced-motion: reduce) { dialog.wxe[open] { animation: none; } }
.wxe h3 { margin: 0 0 14px; font-size: 17px; letter-spacing: -0.01em; }
.wxe label { display: flex; flex-direction: column; gap: 5px; font-size: 12px; font-weight: 600; color: var(--muted); margin-bottom: 12px; }
.wxe .row { justify-content: flex-end; gap: 8px; margin-top: 4px; }
.wxe .msg { color: #d13b52; font-size: 12px; min-height: 1em; margin-bottom: 6px; }`;
    document.head.appendChild(s);
  }
  function ask(title, fields, ok) {
    css();
    const d = document.createElement('dialog');
    d.className = 'wxe';
    d.innerHTML = `<form><h3>${WX.esc(title)}</h3>${fields.map(f => `<label>${WX.esc(f.label)}${f.options
      ? `<select data-k="${f.k}">${f.options.map(o => `<option value="${WX.esc(o[0])}"${o[0] === f.value ? ' selected' : ''}>${WX.esc(o[1])}</option>`).join('')}</select>`
      : `<input data-k="${f.k}" type="${f.type || 'text'}" value="${WX.esc(f.value ?? '')}" maxlength="80"${f.required !== false ? ' required' : ''}>`}</label>`).join('')}
      <div class="msg" data-k="msg"></div>
      <div class="row"><button class="btn" type="button" data-k="no">Cancel</button><button class="btn primary" type="submit">Save</button></div></form>`;
    document.body.appendChild(d);
    d.addEventListener('close', () => d.remove());
    d.querySelector('[data-k="no"]').onclick = () => d.close();
    d.querySelector('form').onsubmit = async (e) => {
      e.preventDefault();
      const v = {};
      d.querySelectorAll('[data-k]').forEach(i => { if (i.matches('input,select')) v[i.dataset.k] = i.value.trim(); });
      try { await ok(v); d.close(); } catch (x) { d.querySelector('[data-k="msg"]').textContent = x.message || String(x); }
    };
    d.showModal();
    const first = d.querySelector('input,select');
    if (first) { first.focus(); if (first.select) first.select(); }
  }
  window.WXEng = { SECTIONS, canEdit, ask, css };
})();
