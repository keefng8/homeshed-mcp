/* The look: style, theme, colours and shape of the Control Panel, edited in Settings > Appearance > Look, with the
   original look always one click away. Two switches only:
   html[data-style] (classic | glass) times html[data-theme] (light, dark, or 'mavis' for Neon). Everything else is a few
   tokens: three colour seeds (accent, second colour, background tint), a named graph colour set, and steps for
   roundness, density, glass and background. Stored per browser in localStorage "cp-look"; the theme keeps its own key
   "cp-theme" (the sign-in page reads it). The head script in index.html applies the saved look before first paint with
   the same checks as read() here. Nothing is ever built into a style string from stored text: each value is checked
   against a list or ^#rrggbb$ and set with setProperty. Graph tones change only as a whole checked set, never per
   colour, so measured, estimated and live stay tellable apart; status colours never change. */
(function (root) {
  'use strict';
  const KEY = 'cp-look', SLOTS = 'cp-look-slots';
  const HEX = /^#[0-9a-f]{6}$/i;
  const CHOICES = {
    style: ['classic', 'glass'], round: ['round', 'soft', 'sharp'], density: ['comfortable', 'compact'],
    glass: ['frosted', 'solid', 'clear'], canvas: ['blooms', 'plain'], graphs: ['classic', 'neon', 'cool', 'contrast'],
  };
  const DEFAULT = { style: 'classic', round: 'round', density: 'comfortable', glass: 'frosted', canvas: 'blooms',
    graphs: 'classic', accent: '', second: '', bg: '' };
  const THEMES = ['light', 'dark', 'mavis'];
  // the surface words sit on, per theme and style: --accent-text is worked out against it (4.5:1)
  const SURFACE = { classic: { light: '#ffffff', dark: '#1c1c1e', 'mavis': '#09100b' },
                    glass: { light: '#eef3fb', dark: '#141b33', 'mavis': '#0a120c' } };  // glass light: a card over the canvas, not white
  const ACCENTS = [['#2f5fe3', 'Blue'], ['#6a45d6', 'Violet'], ['#0a84ff', 'Sky'], ['#0f9d8a', 'Teal'],
                   ['#39ff14', 'Neon green'], ['#ff8a1f', 'Orange'], ['#e0457b', 'Rose']];
  const PRESETS = {
    // the original look (classic, Neon): always restores it exactly (locked)
    neon: { name: 'Original neon', theme: 'mavis', look: { ...DEFAULT } },
    'glass-light': { name: 'Glass light', theme: 'light', look: { ...DEFAULT, style: 'glass' } },
    'glass-dark': { name: 'Glass dark', theme: 'dark', look: { ...DEFAULT, style: 'glass' } },
    'glass-neon': { name: 'Glass neon', theme: 'mavis', look: { ...DEFAULT, style: 'glass' } },
    classic: { name: 'Classic', theme: 'dark', look: { ...DEFAULT } },
  };

  // ------------------------------------------------------------------ colour sums (only when a colour is chosen)
  function rgb(hex) { const n = parseInt(hex.slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
  function hex([r, g, b]) { return '#' + [r, g, b].map(v => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join(''); }
  function lum(h) {
    return rgb(h).map(v => v / 255).map(v => v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4))
      .reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0);
  }
  function contrast(a, b) { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }
  function toHsl(h) {
    let [r, g, b] = rgb(h).map(v => v / 255); const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
    if (mx === mn) return [0, 0, l];
    const d = mx - mn, s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
    const hh = mx === r ? (g - b) / d + (g < b ? 6 : 0) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return [hh * 60, s, l];
  }
  function fromHsl([h, s, l]) {
    h = ((h % 360) + 360) % 360 / 360;
    if (!s) return hex([l * 255, l * 255, l * 255]);
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
    const f = t => { t = (t + 1) % 1; return t < 1 / 6 ? p + (q - p) * 6 * t : t < 1 / 2 ? q : t < 2 / 3 ? p + (q - p) * (2 / 3 - t) * 6 : p; };
    return hex([f(h + 1 / 3) * 255, f(h) * 255, f(h - 1 / 3) * 255]);
  }
  /** The second gradient stop worked out from the accent: the hue turned about 35 degrees, same lightness. */
  function autoSecond(accent) { const [h, s, l] = toHsl(accent); return fromHsl([h + 35, s, l]); }
  /** The accent made readable as words on `surface` (4.5:1), keeping its hue; and whether it had to move. */
  function readable(accent, surface) {
    if (contrast(accent, surface) >= 4.5) return { text: accent.toLowerCase(), moved: false };
    const [h, s, l0] = toHsl(accent), darker = lum(surface) > 0.4;
    for (let i = 1; i <= 40; i++) {
      const c = fromHsl([h, s, Math.max(0, Math.min(1, l0 + (darker ? -i : i) * 0.02))]);
      if (contrast(c, surface) >= 4.5) return { text: c, moved: true };
    }
    return { text: darker ? '#000000' : '#ffffff', moved: true };
  }
  /** Black or white on a fill of these colours (a gradient's two ends), whichever reads better at its weaker end. */
  function onColour(...fills) {
    const worst = c => Math.min(...fills.map(f => contrast(f, c)));
    return worst('#ffffff') >= worst('#000000') ? '#ffffff' : '#000000';
  }
  /** Everything worked out from the accent, for each theme and style, stored beside it so a page load does no sums. */
  function derive(accent, second) {
    const two = second || autoSecond(accent);
    const out = { on: onColour(accent, two), second: two, text: {} };
    Object.keys(SURFACE).forEach(st => THEMES.forEach(t => { out.text[st + '-' + t] = readable(accent, SURFACE[st][t]).text; }));
    return out;
  }

  // ------------------------------------------------------------------ read, check, apply
  function clean(o) {
    const look = { ...DEFAULT };
    if (!o || typeof o !== 'object') return look;
    Object.keys(CHOICES).forEach(k => { if (CHOICES[k].includes(o[k])) look[k] = o[k]; });
    ['accent', 'second', 'bg'].forEach(k => { if (HEX.test(o[k] || '')) look[k] = o[k].toLowerCase(); });
    if (look.accent && o.derived && HEX.test(o.derived.on || '') && o.derived.text && typeof o.derived.text === 'object') {
      const text = {};
      Object.keys(o.derived.text).forEach(k => { if (/^(classic|glass)-(light|dark|mavis)$/.test(k) && HEX.test(o.derived.text[k] || '')) text[k] = o.derived.text[k]; });
      const two = look.second || (HEX.test(o.derived.second || '') ? o.derived.second : '');
      look.derived = two ? { on: o.derived.on, second: two, text } : null;
    }
    if (look.accent && !look.derived) look.derived = derive(look.accent, look.second);
    return look;
  }
  function read() { try { return clean(JSON.parse(localStorage.getItem(KEY) || 'null')); } catch (e) { return { ...DEFAULT }; } }
  function save(look) { try { localStorage.setItem(KEY, JSON.stringify(look)); } catch (e) { /* private window: not remembered */ } }

  function apply(look) {
    const h = document.documentElement, st = h.style, theme = h.dataset.theme || 'dark';
    h.dataset.style = look.style;
    ['round', 'density', 'glass', 'canvas', 'graphs'].forEach(k => {
      if (look[k] === DEFAULT[k]) delete h.dataset[k]; else h.dataset[k] = look[k];
    });
    const set = (name, v) => { if (v) st.setProperty(name, v); else st.removeProperty(name); };
    if (look.accent) {
      h.dataset.seeded = '';
      const d = look.derived || derive(look.accent, look.second);
      set('--seed-accent', look.accent);
      set('--seed-2', look.second || d.second);
      set('--seed-on', d.on);
      set('--seed-text', d.text[look.style + '-' + theme] || readable(look.accent, SURFACE[look.style][theme] || '#ffffff').text);
    } else {
      delete h.dataset.seeded;
      ['--seed-accent', '--seed-2', '--seed-on', '--seed-text'].forEach(n => st.removeProperty(n));
    }
    if (look.bg) { h.dataset.tinted = ''; set('--seed-bg', look.bg); } else { delete h.dataset.tinted; st.removeProperty('--seed-bg'); }
  }

  let _redrawT = 0;
  /** The graphs re-read their colours when data-theme is set (telemetry.js, panel.js): set it again, once a change has
   *  settled, rather than on every frame of a picker drag. */
  function redraw(now) {
    clearTimeout(_redrawT);
    const go = () => {
      const h = document.documentElement;
      h.setAttribute('data-theme', h.dataset.theme || 'dark');
      try { if (root.Core && Core.recolor) Core.recolor(); if (typeof root.redrawSparks === 'function') root.redrawSparks(); } catch (e) { /* a page without them */ }
    };
    if (now) go(); else _redrawT = setTimeout(go, 160);
  }

  let _look = read(), _raf = 0;
  /** Change part of the look: applied on the next frame, saved, graphs redrawn once it settles. */
  function set(changes, opts) {
    const recolour = changes.accent !== undefined || changes.second !== undefined;
    _look = clean({ ..._look, ...changes, derived: recolour ? null : _look.derived });
    const dragging = !!(opts && opts.dragging);
    cancelAnimationFrame(_raf);
    // while a colour picker is dragged, only the page restyles: redrawing the editor would remove the open picker
    _raf = requestAnimationFrame(() => { apply(_look); if (!dragging) render(); });
    if (!opts || !opts.dragging) { save(_look); redraw(); }
  }

  function setThemeChoice(t) {
    const h = document.documentElement;
    if (t === 'system') {
      try { localStorage.removeItem('cp-theme'); } catch (e) { /* fine */ }
      const sys = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
      if (typeof root.setTheme === 'function') { root.setTheme(sys); try { localStorage.removeItem('cp-theme'); } catch (e) { /* fine */ } }
      else h.dataset.theme = sys;
    } else if (THEMES.includes(t)) {
      if (typeof root.setTheme === 'function') root.setTheme(t); else h.dataset.theme = t;
    }
    apply(_look);  // the accent's readable step depends on the theme
    render();
  }
  function themeChoice() { let t = null; try { t = localStorage.getItem('cp-theme'); } catch (e) { /* none */ } return THEMES.includes(t) ? t : 'system'; }

  function usePreset(id) {
    const p = PRESETS[id];
    if (!p) return;
    _look = clean(p.look);
    apply(_look); save(_look);
    setThemeChoice(p.theme);
    redraw();
  }

  // ------------------------------------------------------------------ my looks: three saved slots
  function slots() {
    try { const s = JSON.parse(localStorage.getItem(SLOTS) || '[]'); return Array.isArray(s) ? s.slice(0, 3) : []; } catch (e) { return []; }
  }
  function saveSlot(i) {
    const s = slots(); while (s.length < 3) s.push(null);
    s[i] = { look: _look, theme: document.documentElement.dataset.theme };
    try { localStorage.setItem(SLOTS, JSON.stringify(s)); } catch (e) { /* not remembered */ }
    render();
  }
  function loadSlot(i) {
    const x = slots()[i];
    if (!x) return;
    _look = clean(x.look); apply(_look); save(_look);
    if (THEMES.includes(x.theme)) setThemeChoice(x.theme);
    redraw();
  }

  // ------------------------------------------------------------------ the editor (Settings > Appearance > Look)
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  function seg(key, options, current, label) {
    return `<div class="look-seg" role="group" aria-label="${esc(label)}">${options.map(([v, t]) =>
      `<button type="button" data-look="${esc(key)}" data-v="${esc(v)}" aria-pressed="${v === current}">${esc(t)}</button>`).join('')}</div>`;
  }
  function row(label, html, note) {
    return `<div class="look-row"><span>${esc(label)}</span><div>${html}${note ? `<p class="look-note">${esc(note)}</p>` : ''}</div></div>`;
  }
  function picker(key, value, auto, title) {
    const swatches = key === 'accent'
      ? ACCENTS.map(([c, n]) => `<button type="button" class="look-sw" style="background:${c}" data-look="${key}" data-v="${c}" aria-pressed="${value === c}" title="${esc(n)}" aria-label="${esc(n)}"></button>`).join('')
      : '';
    return `<div class="look-swatches"><button type="button" class="look-sw auto" data-look="${key}" data-v="" aria-pressed="${!value}" title="${esc(auto)}" aria-label="${esc(auto)}"></button>${swatches}
      <input type="color" data-look-pick="${key}" value="${esc(value || '#2f5fe3')}" aria-label="${esc(title)}" title="${esc(title)}"></div>`;
  }
  function specimen() {
    return `<aside class="look-spec" aria-label="Preview of the look">
      <h4>Preview</h4>
      <div class="spec-row"><span class="spec-num">1,284</span><span class="spec-chip">Live</span></div>
      <p class="spec-muted">A line of muted text, as the page shows it.</p>
      <svg class="spec-plot" viewBox="0 0 300 64" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 50 C40 44 70 30 110 34 S170 18 210 22 280 10 300 12" stroke="var(--tm-measured)"/>
        <path d="M0 56 C50 52 90 46 130 48 S200 36 240 38 290 30 300 28" stroke="var(--tm-estimated)" stroke-dasharray="6 5"/>
        <path d="M0 40 C30 38 60 46 100 42 S160 30 200 36 260 26 300 30" stroke="var(--tm-live)"/>
      </svg>
      <div class="spec-legend"><span><i style="background:var(--tm-measured)"></i>measured</span><span><i style="background:var(--tm-estimated)"></i>estimated</span><span><i style="background:var(--tm-live)"></i>live</span></div>
      <div class="spec-row"><button type="button" class="spec-btn" tabindex="-1">Main button</button><button type="button" class="ghost" tabindex="-1">Other</button></div>
    </aside>`;
  }
  let _box = null;
  function render() {
    if (!_box || !document.body.contains(_box)) return;
    const L = _look, glass = L.style === 'glass', th = themeChoice();
    const theme = document.documentElement.dataset.theme;
    const moved = L.accent && contrast(L.accent, SURFACE[L.style][theme] || '#ffffff') < 4.5;
    const s = slots();
    _box.innerHTML = `<div class="look-ed"><div class="look-rows">
      ${row('Quick looks', `<div class="look-saved">${Object.entries(PRESETS).map(([id, p]) => `<button type="button" class="ghost" data-look-preset="${id}">${esc(p.name)}</button>`).join('')}</div>`,
        'Original neon always puts back the look as it was before Glass.')}
      ${row('Style', seg('style', [['classic', 'Classic'], ['glass', 'Glass']], L.style, 'Style'), glass ? 'Frosted glass over soft colour, round shapes.' : 'The original look.')}
      ${row('Theme', `<div class="look-seg" role="group" aria-label="Theme">${[['light', 'Light'], ['dark', 'Dark'], ['mavis', 'Neon'], ['system', 'Match my system']].map(([v, t]) =>
        `<button type="button" data-look-theme="${v}" aria-pressed="${v === th}">${esc(t)}</button>`).join('')}</div>`)}
      ${row('Accent colour', picker('accent', L.accent, "The theme's own", 'Pick any accent colour'),
        moved ? 'Words in this colour are made a little darker or lighter so they stay easy to read.' : 'Buttons, the selected menu item and links.')}
      ${row('Graph colours', seg('graphs', [['classic', 'Classic'], ['neon', 'Neon'], ['cool', 'Cool'], ['contrast', 'High contrast']], L.graphs, 'Graph colours'),
        'Measured, estimated and live always stay three different colours.')}
      ${row('Roundness', seg('round', [['round', 'Round'], ['soft', 'Soft'], ['sharp', 'Sharp']], L.round, 'Roundness'), glass ? '' : 'Glass style only.')}
      ${row('Glass', seg('glass', [['frosted', 'Frosted'], ['clear', 'Clear'], ['solid', 'Solid']], L.glass, 'Glass'), glass ? '' : 'Glass style only.')}
      ${row('Background', seg('canvas', [['blooms', 'Colour blooms'], ['plain', 'Plain']], L.canvas, 'Background'), glass ? 'A picture chosen under Background below replaces it.' : 'Glass style only.')}
      ${row('Density', seg('density', [['comfortable', 'Comfortable'], ['compact', 'Compact']], L.density, 'Density'))}
      <details class="set-adv"><summary>Advanced colours</summary>
        ${row('Second colour', picker('second', L.second, 'Worked out from the accent', 'Pick the gradient\'s second colour'), 'The other end of the gradient (Glass).')}
        ${row('Background tint', picker('bg', L.bg, "The theme's own", 'Pick the background colour'), 'The colour of the soft blooms behind the page (Glass).')}
      </details>
      ${row('My looks', `<div class="look-saved">${[0, 1, 2].map(i => s[i]
        ? `<button type="button" class="ghost" data-look-slot="${i}">Look ${i + 1}</button><button type="button" class="ghost" data-look-save="${i}" title="Replace look ${i + 1} with this one">Save over ${i + 1}</button>`
        : `<button type="button" class="ghost" data-look-save="${i}">Save as look ${i + 1}</button>`).join('')}</div>`, 'Kept on this browser.')}
      <div class="look-actions"><button type="button" class="ghost" data-look-reset>Reset to the original look</button></div>
    </div>${specimen()}</div>`;
  }
  function onClick(e) {
    const b = e.target.closest('button, input'); if (!b || !_box.contains(b)) return;
    if (b.dataset.look) set({ [b.dataset.look]: b.dataset.v });
    else if (b.dataset.lookTheme) setThemeChoice(b.dataset.lookTheme);
    else if (b.dataset.lookPreset) usePreset(b.dataset.lookPreset);
    else if (b.dataset.lookSave) saveSlot(+b.dataset.lookSave);
    else if (b.dataset.lookSlot) loadSlot(+b.dataset.lookSlot);
    else if (b.hasAttribute('data-look-reset')) usePreset('neon');
  }
  function onPick(e) {
    const k = e.target.dataset && e.target.dataset.lookPick; if (!k || !HEX.test(e.target.value)) return;
    set({ [k]: e.target.value.toLowerCase() }, { dragging: e.type === 'input' });
  }
  function renderEditor(box) {
    _box = box; if (!box) return;
    if (!box.dataset.wired) {
      box.dataset.wired = '1';
      box.addEventListener('click', onClick);
      box.addEventListener('input', onPick);
      box.addEventListener('change', onPick);
    }
    render();
  }

  // ------------------------------------------------------------------ the quick switch in the sidebar foot
  function cycleTheme() {
    const order = ['light', 'dark', 'mavis'], t = document.documentElement.dataset.theme;
    setThemeChoice(order[(order.indexOf(t) + 1) % order.length]);
    syncQuick();
  }
  function syncQuick() {
    const t = document.documentElement.dataset.theme, name = { light: 'Light', dark: 'Dark', 'mavis': 'Neon' }[t] || 'Theme';
    document.querySelectorAll('[data-look-quick-theme]').forEach(b => {
      b.title = `Theme: ${name}. Click for the next one.`;
      const l = b.querySelector('span'); if (l) l.textContent = name;
    });
  }
  function openEditor() {
    if (typeof root.switchTab === 'function') root.switchTab('settings');
    const go = () => { if (typeof root.showSetCat === 'function') root.showSetCat('Appearance');
      const el = document.getElementById('lookEditor'); if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' }); };
    setTimeout(go, 350);
  }

  apply(_look);
  // the theme can change from the quick switch, the editor or another tab: keep the button's word and the accent's
  // readable step in step with it (set before first paint for the saved theme; this covers changes after)
  let _lastTheme = document.documentElement.dataset.theme;
  new MutationObserver(() => {
    const t = document.documentElement.dataset.theme;
    if (t === _lastTheme) return;
    _lastTheme = t; apply(_look); syncQuick(); render();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', syncQuick); else syncQuick();
  root.Look = { read, clean, apply, set, derive, readable, autoSecond, contrast, usePreset, renderEditor, cycleTheme, openEditor,
    syncQuick, PRESETS, DEFAULT };
})(typeof window !== 'undefined' ? window : globalThis);
