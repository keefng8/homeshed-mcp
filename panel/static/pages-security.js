/* Settings > Account and sharing > Sign-in security (static/pages-security.js): the optional second sign-in step on top
of the password (an auth code app, phone or PC passkeys, recovery codes). Control Panel access only: the tool server
and its keys are separate. second_step.py is the server side and keeps every promise: off
until switched on, only switchable on once a method is proved and recovery codes exist, the last method can't go while
it's on, any one method is enough, and a server command switches it off. Every change asks for the password again. */
const SEC_KINDS = { phone: ['Phone passkey', 'Face, fingerprint or PIN on your phone'],
  pc: ['This PC passkey', 'Windows Hello: face, fingerprint or PIN'], key: ['Security key', 'A USB or NFC key'] };
let _sec = null;

async function loadSecurity() {
  const box = document.getElementById('secPanel');
  if (!box || _viewer) return;
  if (!box.dataset.wired) { box.dataset.wired = '1'; box.addEventListener('click', secClick); }
  if (!_sec) box.innerHTML = '<div class="loading">Checking sign-in security…</div>';
  try { _sec = await apiCall('GET', '/api/security'); }
  catch (e) { box.innerHTML = `<div class="empty">${escapeHtml(e.message)}</div>`; return; }
  UI.rerender(box, secHtml(_sec));
}
SET_LOADERS.push(loadSecurity);

// ------------------------------------------------------------------------------------------------ drawing
function secOrbit(s) {
  // Rings: the password (always), the second step (three methods round it), and the outer ring lit while it's on.
  const pk = k => s.passkeys.some(p => p.kind === k);
  const arcs = [['code', !!s.code, 'Auth code'], ['phone', pk('phone'), 'Phone'], ['pc', pk('pc') || pk('key'), 'PC or key']];
  const R = 62, C = 2 * Math.PI * R, seg = C / 3, gap = 10;
  return `<svg class="sec-orbit${s.on ? ' on' : ''}" viewBox="0 0 200 200" role="img"
      aria-label="${s.on ? 'Two steps: password, then one of your methods' : 'One step: password only'}">
    <defs><linearGradient id="secGrad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="var(--g1, var(--accent))"/>
      <stop offset="1" stop-color="var(--g2, var(--accent))"/></linearGradient></defs>
    <circle class="o-guard" cx="100" cy="100" r="88"/>
    ${arcs.map(([k, lit], i) => `<circle class="o-arc${lit ? ' lit' : ''}" cx="100" cy="100" r="${R}"
      stroke-dasharray="${seg - gap} ${C - seg + gap}" stroke-dashoffset="${-i * seg}" transform="rotate(-90 100 100)"><title>${arcs[i][2]}${lit ? ': added' : ': not added'}</title></circle>`).join('')}
    <circle class="o-core" cx="100" cy="100" r="40"/>
    <path class="o-lock" d="M88 98v-7a12 12 0 0 1 24 0v7"/>
    <rect class="o-lock-body" x="83" y="97" width="34" height="25" rx="6"/>
    <circle class="o-keyhole" cx="100" cy="108" r="3.2"/>
  </svg>`;
}
function secMethod(kind, s) {
  if (kind === 'code') {
    const has = !!s.code;
    return `<article class="sec-m${has ? ' has' : ''}">
      <div class="sec-m-ic" aria-hidden="true"><svg viewBox="0 0 24 24"><rect x="6" y="2.5" width="12" height="19" rx="3"/><path d="M9.5 9h5M9.5 12.5h5M11 18h2"/></svg></div>
      <div class="sec-m-t"><h4>Auth code app</h4><p>${has ? `Added ${UI.ago(s.code.added)}. Six digits, new every 30 seconds.`
        : 'Google Authenticator, Microsoft Authenticator, 1Password and the like. Works on any address.'}</p></div>
      <div class="sec-m-a">${has ? '<button type="button" class="ghost" data-sec="code-remove">Remove</button>'
        : '<button type="button" class="ui-primary" data-sec="code-add">Add</button>'}</div></article>`;
  }
  const [title, what] = SEC_KINDS[kind];
  const mine = s.passkeys.filter(p => p.kind === kind);
  const rows = mine.map(p => `<li><span class="sec-dot${p.here ? ' ok' : ''}"></span><b>${escapeHtml(p.name)}</b>
      <small>${p.last_used ? 'used ' + UI.ago(p.last_used) : 'not used yet'} · ${escapeHtml(p.rp)}${p.synced ? ' · synced' : ''}</small>
      <button type="button" class="link" data-sec="pk-remove" data-id="${escapeHtml(p.id)}" aria-label="Remove ${escapeHtml(p.name)}">Remove</button></li>`).join('');
  const add = s.passkeys_here
    ? `<button type="button" class="${mine.length ? 'ghost' : 'ui-primary'}" data-sec="pk-add" data-kind="${kind}">${mine.length ? 'Add another' : 'Add'}</button>`
    : `<span class="sec-need" title="Browsers only offer passkeys on a secure page">Needs the https address</span>`;
  return `<article class="sec-m${mine.length ? ' has' : ''}">
    <div class="sec-m-ic" aria-hidden="true">${kind === 'phone'
      ? '<svg viewBox="0 0 24 24"><rect x="6" y="2.5" width="12" height="19" rx="3"/><circle cx="12" cy="11" r="3"/><path d="M12 14v3"/></svg>'
      : kind === 'pc' ? '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/><circle cx="12" cy="10" r="2.5"/></svg>'
      : '<svg viewBox="0 0 24 24"><circle cx="8" cy="12" r="4"/><path d="M12 12h9M18 12v3M21 12v2"/></svg>'}</div>
    <div class="sec-m-t"><h4>${title}</h4><p>${what}.</p>${rows ? `<ul class="sec-pk">${rows}</ul>` : ''}</div>
    <div class="sec-m-a">${add}</div></article>`;
}
function secHtml(s) {
  if (s.unreadable) {
    return `<div class="sec-alarm"><b>The sign-in security file can't be read.</b> Until it's fixed, finishing a sign-in
      needs the server command below, which switches the second step off safely.
      <code class="sec-cmd">${escapeHtml(s.off_command)}</code></div>`;
  }
  const r = s.recovery, pct = r.total ? Math.round(100 * r.left / r.total) : 0;
  const why = !s.methods.length ? 'Add an auth code app or a passkey first.'
    : !r.left ? 'Make your recovery codes first, so a lost phone can’t lock you out.' : '';
  const ev = (s.events || []).map(e => `<li><time>${UI.ago(e.t)}</time><span>${escapeHtml(e.what)}</span></li>`).join('');
  return `<div class="sec">
    <section class="sec-hero${s.on ? ' on' : ''}">
      ${secOrbit(s)}
      <div class="sec-hero-t">
        <span class="sec-eyebrow">Control Panel sign-in</span>
        <h3>${s.on ? 'Two steps' : 'Password only'}</h3>
        <p>${s.on ? 'Your password, then any one of your methods. The tool server is unaffected.'
          : 'Add a second step so a stolen password alone can’t open your panel. Nothing changes until you switch it on.'}</p>
        <div class="sec-switch">
          <button type="button" class="sec-toggle" role="switch" aria-checked="${s.on}" data-sec="switch" ${!s.on && !s.can_turn_on ? 'aria-disabled="true"' : ''}>
            <span class="knob" aria-hidden="true"></span><span>${s.on ? 'Second step on' : 'Second step off'}</span></button>
          ${why && !s.on ? `<small class="sec-why">${why}</small>` : ''}
        </div>
      </div>
    </section>
    <h4 class="sec-h">Your methods <small>any one is enough</small></h4>
    <div class="sec-methods">${secMethod('code', s)}${secMethod('phone', s)}${secMethod('pc', s)}${s.passkeys.some(p => p.kind === 'key') ? secMethod('key', s) : ''}</div>
    ${!s.passkeys_here ? `<p class="sec-note">Passkeys work only on a secure page. You're on <b>${escapeHtml(s.address || 'this address')}</b>;
      open the panel on its https address to add or use one. Auth codes work everywhere.</p>` : ''}
    <div class="sec-grid">
      <section class="sec-tile">
        <h4>Recovery codes</h4>
        <div class="sec-meter" role="meter" aria-valuemin="0" aria-valuemax="${r.total || 10}" aria-valuenow="${r.left}"
          aria-label="Recovery codes left"><i style="width:${pct}%"></i></div>
        <p>${r.total ? `<b>${r.left}</b> of ${r.total} left · made ${UI.ago(r.made)}` : 'None yet. Each one gets you in once if your phone is lost.'}</p>
        <button type="button" class="${r.total ? 'ghost' : 'ui-primary'}" data-sec="recovery">${r.total ? 'Make new codes' : 'Make recovery codes'}</button>
      </section>
      <section class="sec-tile">
        <h4>Scripts with the password</h4>
        <p>${s.basic_ok ? 'Allowed: a script that sends your password still gets in. The tool server never needs this.'
          : 'Off (the safe default): with the second step on, a script needs a signed-in session.'}</p>
        <button type="button" class="ghost" data-sec="basic">${s.basic_ok ? 'Switch off' : 'Allow'}</button>
      </section>
      <section class="sec-tile">
        <h4>Locked out?</h4>
        <p>A recovery code works at sign-in. With none left, this on the server switches the second step off:</p>
        <code class="sec-cmd">${escapeHtml(s.off_command)}</code>
        <button type="button" class="ghost" data-sec="copy-cmd">Copy command</button>
      </section>
    </div>
    ${ev ? `<details class="sec-log"><summary>Recent sign-in security events</summary><ol>${ev}</ol></details>` : ''}
  </div>`;
}

// ------------------------------------------------------------------------------------------------ actions
function secPasswordField() {
  return `<label class="sec-pw">Your Control Panel password<input type="password" id="secPw" autocomplete="current-password" required></label>`;
}
function secPw() { return (document.getElementById('secPw') || {}).value || ''; }
async function secAfter(d, text) {
  _sec = d && d.methods ? d : await apiCall('GET', '/api/security');
  UI.rerender(document.getElementById('secPanel'), secHtml(_sec));
  if (text) UI.toast(text);
}
async function secClick(e) {
  const b = e.target.closest('[data-sec]');
  if (!b || b.getAttribute('aria-disabled') === 'true') return;
  const s = _sec, act = b.dataset.sec;
  if (act === 'switch') {
    const on = !s.on;
    const d = await UI.confirm({ title: on ? 'Switch on the second step?' : 'Switch off the second step?', danger: !on,
      action: on ? 'Switch on' : 'Switch off',
      body: (on ? '<p>From your next sign-in, after your password you’ll use one of your methods. This browser stays signed in.</p>'
        + '<p>Browsers already signed in stay signed in until their sign-in runs out (up to 30 days); the second step applies when they sign in again.</p>'
        + '<label class="sec-pw"><input type="checkbox" id="secScripts"> Also let scripts sign in with the password alone</label>'
        + '<p class="muted">Not recommended: anyone who has only your password can then get in the way the second step is meant to stop. Leave this unticked unless a script of yours needs it.</p>'
        : '<p>Your password alone will open the panel again. Your methods and recovery codes are kept.</p>') + secPasswordField(),
      run: () => apiCall('POST', '/api/security/switch', on
        ? { password: secPw(), on, basic_ok: !!(document.getElementById('secScripts') || {}).checked }
        : { password: secPw(), on }) });
    if (d) secAfter(d, on ? 'Second step on' : 'Second step off');
  } else if (act === 'basic') {
    const d = await UI.confirm({ title: s.basic_ok ? 'Stop scripts using the password alone?' : 'Let scripts use the password alone?',
      action: s.basic_ok ? 'Switch off' : 'Allow', danger: false,
      body: (s.basic_ok ? '' : '<p><b>Warning:</b> a script (or anyone) with only your password could then get in without the second step.</p>') + '<p>This is only for scripts that sign in to the Control Panel with your password. The tool server (MCP) uses its own keys and isn’t affected.</p>' + secPasswordField(),
      run: () => apiCall('POST', '/api/security/switch', { password: secPw(), basic_ok: !s.basic_ok }) });
    if (d) secAfter(d, 'Saved');
  } else if (act === 'code-add') secAddCode();
  else if (act === 'code-remove') {
    const d = await UI.confirm({ title: 'Remove the auth code app?', action: 'Remove', permanent: true,
      body: '<p>Codes from that app stop working here. You can add it again later with a new scan.</p>' + secPasswordField(),
      run: () => apiCall('POST', '/api/security/code/remove', { password: secPw() }) });
    if (d) secAfter(d, 'Auth code app removed');
  } else if (act === 'pk-add') secAddPasskey(b.dataset.kind);
  else if (act === 'pk-remove') {
    const p = s.passkeys.find(x => x.id === b.dataset.id);
    const d = await UI.confirm({ title: `Remove “${p ? p.name : 'this passkey'}”?`, action: 'Remove', permanent: true,
      body: '<p>That device stops working as a second step here. It stays on the device until you delete it there.</p>' + secPasswordField(),
      run: () => apiCall('POST', '/api/security/passkey/remove', { password: secPw(), id: b.dataset.id }) });
    if (d) secAfter(d, 'Passkey removed');
  } else if (act === 'recovery') {
    const d = await UI.confirm({ title: s.recovery.total ? 'Make new recovery codes?' : 'Make recovery codes', danger: !!s.recovery.total,
      action: 'Make codes', permanent: !!s.recovery.total,
      body: (s.recovery.total ? '<p>Your old codes stop working.</p>' : '') + '<p>You’ll see ten codes once. Keep them somewhere safe, away from this PC.</p>' + secPasswordField(),
      run: () => apiCall('POST', '/api/security/recovery', { password: secPw() }) });
    if (d) { await secAfter(d); secShowCodes(d.codes); }
  } else if (act === 'copy-cmd') {
    try { await navigator.clipboard.writeText(s.off_command); UI.toast('Copied'); } catch (x) { UI.toast('Select the command and copy it', 'bad'); }
  }
}

function secShowCodes(codes) {
  const text = 'HomeShed Control Panel recovery codes\nEach works once, after your password.\n\n' + codes.join('\n') + '\n';
  UI.confirm({ title: 'Your recovery codes', action: 'I’ve saved them', danger: false,
    body: `<p>Shown this once. Each gets you in once if your phone is lost.</p>
      <ol class="sec-codes">${codes.map(c => `<li><code>${escapeHtml(c)}</code></li>`).join('')}</ol>
      <div class="sec-code-actions"><button type="button" class="ghost" id="secCopyCodes">Copy</button>
        <button type="button" class="ghost" id="secSaveCodes">Download .txt</button></div>`,
    run: () => true });
  document.getElementById('secCopyCodes').onclick = async () => {
    try { await navigator.clipboard.writeText(text); UI.toast('Copied'); } catch (x) { UI.toast('Copy failed: select them instead', 'bad'); }
  };
  document.getElementById('secSaveCodes').onclick = () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
    a.download = 'control-panel-recovery-codes.txt'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  };
}

async function secAddCode() {
  let setup = null;
  const ok = await UI.confirm({ title: 'Add an auth code app', action: 'Next', danger: false,
    body: '<p>First, confirm it’s you.</p>' + secPasswordField(),
    run: async () => { setup = await apiCall('POST', '/api/security/code/start', { password: secPw() }); return true; } });
  if (!ok || !setup) return;
  const d = await UI.confirm({ title: 'Scan this with your auth app', action: 'Confirm', danger: false,
    body: `<div class="sec-scan"><div class="sec-qr" aria-label="QR code for your auth app">${setup.qr || ''}</div>
      <div><p>Open your auth app, add an account and scan the code. Can’t scan? Type this key:</p>
        <code class="sec-key">${escapeHtml(setup.secret)}</code>
        <label class="sec-pw">Then type the six digits it shows<input id="secCode" inputmode="numeric" autocomplete="one-time-code" maxlength="7" required placeholder="000000"></label>
        <p class="hint">Nothing changes until this code matches.</p></div></div>`,
    run: () => apiCall('POST', '/api/security/code/confirm', { setup: setup.setup, code: document.getElementById('secCode').value }) });
  if (d) secAfter(d, 'Auth code app added');
}

// passkeys: the server's JSON as the browser wants it, and back (the newer built-ins where they exist)
const SEC_B64 = { dec: s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4)), c => c.charCodeAt(0)).buffer,
  enc: b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '') };
function secCreateOptions(o) {
  if (PublicKeyCredential.parseCreationOptionsFromJSON) return PublicKeyCredential.parseCreationOptionsFromJSON(o);
  return { ...o, challenge: SEC_B64.dec(o.challenge), user: { ...o.user, id: SEC_B64.dec(o.user.id) },
    excludeCredentials: (o.excludeCredentials || []).map(c => ({ ...c, id: SEC_B64.dec(c.id) })) };
}
function secCredJson(c) {
  if (c.toJSON) try { return c.toJSON(); } catch (e) { /* by hand below */ }
  return { id: c.id, rawId: SEC_B64.enc(c.rawId), type: c.type, clientExtensionResults: c.getClientExtensionResults(),
    authenticatorAttachment: c.authenticatorAttachment, response: { clientDataJSON: SEC_B64.enc(c.response.clientDataJSON),
      attestationObject: SEC_B64.enc(c.response.attestationObject),
      transports: c.response.getTransports ? c.response.getTransports() : [] } };
}
async function secAddPasskey(kind) {
  if (!window.PublicKeyCredential) { UI.toast('This browser can’t make passkeys', 'bad'); return; }
  const [title] = SEC_KINDS[kind];
  let start = null;
  const ok = await UI.confirm({ title: `Add a ${title.toLowerCase()}`, action: 'Next', danger: false,
    body: `<p>${kind === 'phone' ? 'Your browser shows a QR code: scan it with your phone’s camera and confirm there.'
      : kind === 'pc' ? 'Windows asks for your face, fingerprint or PIN.' : 'Plug in or tap your key when asked.'}</p>
      <label class="sec-pw">A name you’ll recognise<input id="secPkName" maxlength="40" value="${escapeHtml(kind === 'phone' ? 'My phone' : kind === 'pc' ? 'This PC' : 'Security key')}"></label>
      ${secPasswordField()}`,
    run: async () => { start = await apiCall('POST', '/api/security/passkey/start', { password: secPw(), kind });
      start.name = document.getElementById('secPkName').value; return true; } });
  if (!ok || !start) return;
  try {
    const cred = await navigator.credentials.create({ publicKey: secCreateOptions(start.options) });
    const d = await apiCall('POST', '/api/security/passkey/finish', { setup: start.setup, name: start.name, credential: secCredJson(cred) });
    secAfter(d, 'Passkey added');
  } catch (x) {
    UI.toast(x && x.name === 'NotAllowedError' ? 'The passkey was cancelled or timed out' : (x.message || 'The passkey wasn’t added'), 'bad');
  }
}
